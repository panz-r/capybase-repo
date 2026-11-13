"""S29-388: THE HARVEST FREEZE — the one-time provenance
artifact for the 30-hour evaluation. Trains v1-harvest-final
ONCE from all pre-harvest flights, hashes everything the
harvest's interpretation depends on, and freezes the
manifest; --verify recomputes every hash and refuses any
drift. The harvest then runs against the FROZEN snapshot
with no within-run retraining; every flight references the
manifest id via CAPYBASE_HARVEST_MANIFEST (the
session_started stamp).

Usage:
  python scripts/harvest_freeze.py <flights_root> [--verify]
"""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _file_sha(path: Path) -> str:
    return _sha(path.read_bytes())


def _git(args: list) -> str:
    return subprocess.run(
        ["git", "-C", str(REPO), *args],
        capture_output=True, text=True, check=True,
        stdin=subprocess.DEVNULL, timeout=120,          # RR46-81
        errors="replace").stdout.strip()


def _corpus_fingerprint(root: Path) -> dict:
    """The corpus revision: the sorted case dirs + the sha of
    every flight journal (content-derived — a re-preserved
    session changes the fingerprint honestly)."""
    cases = sorted(d.name for d in root.glob("flights/*")
                   if d.is_dir())
    journals = sorted(root.glob("flights/*/*/journal.jsonl"))
    h = hashlib.sha256()
    for j in journals:
        h.update(j.relative_to(root).as_posix().encode())
        h.update(_file_sha(j).encode())
    return {"case_dirs": len(cases),
            "case_list_sha": _sha("\n".join(cases).encode()),
            "journals_sha": h.hexdigest()}


def _training_dataset(root: Path) -> tuple:
    """The deterministic training inputs (dataset + labels),
    canonically rendered then hashed — the exact rows the
    frozen snapshot was trained on."""
    from capybase.contribution_labels import fold_contributions
    from capybase.routing_dataset import (
        fold_routing_dataset, render_jsonl)
    ds = fold_routing_dataset([root])
    labels = fold_contributions([root])
    ds_render = render_jsonl(
        {"rows": sorted(ds["rows"],
                        key=lambda r: json.dumps(r,
                                                 sort_keys=True))})
    lab_render = json.dumps(
        sorted(labels["rows"],
               key=lambda r: json.dumps(r, sort_keys=True)),
        sort_keys=True, separators=(",", ":"))
    return ds_render, lab_render, len(ds["rows"]), \
        len(labels["rows"])


def build_manifest(root: Path, provider_name: str) -> dict:
    from capybase.policy_v1 import train_snapshot, \
        render_snapshot

    snap, audit = train_snapshot([root])
    snap_render = render_snapshot(snap)
    ds_render, lab_render, n_rows, n_labels = \
        _training_dataset(root)
    provider = json.loads(subprocess.run(
        [sys.executable, "-m", "capybase", "provider", "show",
         provider_name],
        capture_output=True, text=True, check=True,
        cwd=str(REPO)).stdout)
    manifest = {
        "frozen_at": None,  # stamped below the id fold
        "code_commit": _git(["rev-parse", "HEAD"]),
        "code_dirty": bool(_git(["status", "--porcelain"])),
        "corpus": _corpus_fingerprint(root),
        "v0_policy_sha": _file_sha(
            REPO / "src/capybase/policy_v0.py"),
        "v1_snapshot_sha": _sha(snap_render.encode()),
        "v1_training_dataset": {
            "rows": audit["rows"],
            "labeled": audit["labeled"],
            "dataset_sha": _sha(ds_render.encode()),
            "labels_sha": _sha(lab_render.encode()),
        },
        "mechanism_vocabulary_sha": _sha(
            b"".join(_file_sha(REPO / f"src/capybase/{m}")
                     .encode() for m in
                     ("mechanism_attempt.py",
                      "stop_policy.py"))),
        "feature_schema_sha": _file_sha(
            REPO / "src/capybase/routing_dataset.py"),
        "calibration": {
            "provider": provider_name,
            "profile": provider.get("profile", ""),
            "model": provider.get("model", ""),
        },
        "posture": {
            # M11-1: the switch is RETIRED — the learned tier
            # dispatches when a valid snapshot is loaded (the
            # shipped artifact is the zero-env default; the
            # CAPYBASE_POLICY_V1_SNAPSHOT override is the experiment
            # posture); v0 is the degradation tier
            "adaptive_routing": "PROMOTED (the switch retired; "
                                "learned dispatch on a valid "
                                "snapshot, v0 the degradation tier)",
            "authoritative_policy": "learned tier (dispatched); "
                                    "v0 the degradation tier",
            "v1": "AUTHORITATIVE (this snapshot; NO "
                  "within-run retraining)",
            "counterfactual_exploration":
                "ON (CAPYBASE_COUNTERFACTUAL_SHADOW=1; "
                "M10-14 selection, knobs default "
                "exhaustive)",
            "online_learning": "OFF (none exists; the "
                               "lifecycle forbids it "
                               "within-run)",
            "legacy_fallback": "ON",
            "telemetry": "all attempt/cost/evidence "
                         "journaling ON",
        },
    }
    manifest["manifest_id"] = "hm-" + _sha(json.dumps(
        manifest, sort_keys=True,
        separators=(",", ":")).encode())[:16]
    return manifest, snap_render



def _corpus_drift(old_corpus: dict, new_corpus: dict) -> "tuple[bool, str]":
    """RR41-30: case_dirs GROWTH is the one expected corpus change
    during a harvest; ANY other corpus field moving (journals_sha,
    case_list_sha — an existing flight's journal rewritten post-freeze)
    is DRIFT, exactly the tamper the content-derived hash exists to
    catch. The old whole-dict inequality branch folded both into the
    growth message with an empty problems list and the false identity
    asserted afterwards."""
    if new_corpus.get("case_dirs", 0) < old_corpus.get("case_dirs", 0):
        return True, "the case-dir count FELL"
    moved = [k for k in old_corpus
             if k != "case_dirs" and new_corpus.get(k) != old_corpus.get(k)]
    if moved:
        return True, f"{moved} moved (only case_dirs growth is expected)"
    return False, ""


def _td_problems(old_td: dict, new_td: dict) -> list:
    """RR47-02 (RR46-76's re-defeat, the growth-tolerance law): the
    verify loop compared every training-dataset key except `rows` for
    EXACT equality — but `labeled` is a row count and
    `dataset_sha`/`labels_sha` are shas of the full row renders, so
    any row-adding growth moved all three -> DRIFT -> exit 1 while the
    same run printed "corpus grew (expected during the harvest)" —
    the 30-hour-harvest spurious drift the fix existed to kill (the
    tolerance branch reachable only for row-free growth). The law
    here: the counts may only GROW (each FELL is drift), and the
    row-set shas may move ONLY when their OWN population grew
    (RR50's tightening — dataset_sha keys to rows, labels_sha to
    labeled; a sha that moves at flat counts, or while only the
    OTHER population grew, is a silent content mutation) —
    growth-era tamper stays covered by the frozen-file sha check and
    _corpus_drift's journals_sha law. The key SET is held too (a
    schema change never rides silently)."""
    problems: list = []
    if set(old_td) != set(new_td):
        problems.append("v1_training_dataset (schema)")
        return problems
    if new_td.get("rows", 0) < old_td.get("rows", 0):
        problems.append("v1_training_dataset.rows (FELL)")
    if new_td.get("labeled", 0) < old_td.get("labeled", 0):
        problems.append("v1_training_dataset.labeled (FELL)")
    # RR50 (the register's _grew tightening): each sha is keyed to
    # its OWN population now — the old count-lumped _grew (either
    # growth forgives BOTH shas) let a labels-only growth forgive a
    # dataset_sha movement and vice versa; the tight law flags a sha
    # whose own population did not grow (the lumped local removed).
    for _k, _pop in (("dataset_sha", "rows"), ("labels_sha", "labeled")):
        if (new_td.get(_k) != old_td.get(_k)
                and not new_td.get(_pop, 0) > old_td.get(_pop, 0)):
            problems.append(
                f"v1_training_dataset.{_k} "
                f"(moved without {_pop} growth)")
    return problems


def main() -> int:
    root = Path(sys.argv[1] if len(sys.argv) > 1 else
                "/var/tmp/capybase-flights-m9-smoke")
    verify = "--verify" in sys.argv
    import os as _os
    provider_name = ""
    if "--provider" in sys.argv:
        _pi = sys.argv.index("--provider") + 1
        if _pi >= len(sys.argv):            # RR46-81: no IndexError
            print("--provider requires a value")
            return 2
        provider_name = sys.argv[_pi]
    provider_name = (provider_name
                     or _os.environ.get("CAPYBASE_PROVIDER", ""))
    if not provider_name:
        print("the provider name is required (--provider or "
              "CAPYBASE_PROVIDER) — the manifest records the "
              "calibration fingerprint it ran under")
        return 2
    manifest, snap_render = build_manifest(root, provider_name)
    snap_path = root / "v1-harvest-final.json"
    man_path = root / "harvest-manifest.json"
    if verify:
        try:
            old_man = json.loads(man_path.read_text())
        except FileNotFoundError:
            print("  DRIFT: no frozen manifest — nothing to verify")
            return 1
        except json.JSONDecodeError as exc:
            print(f"  DRIFT: corrupt manifest ({exc})")
            return 1
        # RR47-19 (RR46-81's unclaimed leg): the SNAPSHOT read — a
        # tamper detector must not crash on tampered input; a missing
        # frozen snapshot is a NAMED drift verdict (the manifest's
        # recorded sha has nothing to match against), never a raw
        # FileNotFoundError.
        try:
            old_snap_sha = _sha(snap_path.read_bytes())
        except OSError as exc:
            print(f"  DRIFT: frozen snapshot unreadable "
                  f"({type(exc).__name__}: {str(exc)[:100]})")
            return 1
        problems = []
        # the FROZEN artifacts must hold; the corpus
        # legitimately GROWS during the harvest (new flights
        # accumulate under the same root) — reported, never
        # counted as drift
        for k in ("code_commit", "v0_policy_sha",
                  "mechanism_vocabulary_sha",
                  "feature_schema_sha", "calibration",
                  "posture"):
            if manifest[k] != old_man.get(k):
                problems.append(k)
        # RR46-76: the snapshot and the training dataset are
        # GROWTH-TOLERANT under verify — the old loop compared the
        # LIVE-RETRAINED values (any row-adding growth moved
        # v1_snapshot_sha AND v1_training_dataset -> DRIFT -> exit 1,
        # while the same run printed "corpus grew (expected during the
        # harvest)"; the tolerance branch was reachable only for
        # row-free growth). The tamper law: the FROZEN MANIFEST's
        # recorded sha must match the FROZEN FILE's bytes (below), and
        # the training dataset's counts may only GROW with the row-set
        # shas moving ONLY on growth (RR47-02's law — the first
        # repair re-demanded exact equality on the row-derived shas
        # and re-defeated itself).
        _old_td = old_man.get("v1_training_dataset") or {}
        _new_td = manifest.get("v1_training_dataset") or {}
        # RR47-02: the extraction of the growth-tolerant law above —
        # counts grow, shas move only on growth, schema held
        problems.extend(_td_problems(_old_td, _new_td))
        if manifest["corpus"] != old_man.get("corpus"):
            # RR47-19 (the KeyError shape, caught in the review pass):
            # a frozen manifest WITHOUT the corpus key crashed the
            # tamper detector at old_man["corpus"] — a named drift
            # instead, never a raw KeyError
            _old_corpus = old_man.get("corpus")
            if _old_corpus is None:
                problems.append("corpus (absent in the frozen "
                                "manifest — schema drift)")
            else:
                _drift, _why = _corpus_drift(_old_corpus,
                                             manifest["corpus"])
                if _drift:
                    problems.append("corpus")
                    print(f"  DRIFT in: corpus — {_why}")
                else:
                    print(f"  corpus grew: "
                          f"{_old_corpus['case_dirs']} -> "
                          f"{manifest['corpus']['case_dirs']} case "
                          f"dirs (expected during the harvest)")
        print(f"VERIFY manifest_id={manifest['manifest_id']}"
              f" (frozen {old_man['manifest_id']})")
        print(f"  snapshot sha: {old_snap_sha[:16]} vs "
              f"recomputed "
              f"{manifest['v1_snapshot_sha'][:16]}")
        if problems:
            print(f"  DRIFT in: {problems}")
            return 1
        if old_man.get("v1_snapshot_sha") != old_snap_sha:
            print("  DRIFT: the frozen snapshot bytes differ from the "
                  "frozen manifest's recorded sha (tamper)")
            return 1
        print("  all hashes identical — the freeze holds")
        return 0
    import datetime as _dt
    manifest["frozen_at"] = _dt.datetime.now(
        _dt.timezone.utc).isoformat(
        timespec="seconds")
    import os as _os2
    _st = snap_path.with_suffix(".json.tmp")
    _st.write_text(snap_render, encoding="utf-8")
    _os2.replace(_st, snap_path)             # RR46-81: atomic
    _mt = man_path.with_suffix(".json.tmp")
    _mt.write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n",
        encoding="utf-8")
    _os2.replace(_mt, man_path)              # RR46-81: atomic
    print(f"FROZEN manifest_id={manifest['manifest_id']}")
    print(f"  code: {manifest['code_commit'][:12]}"
          f"{' (DIRTY)' if manifest['code_dirty'] else ''}")
    print(f"  corpus: {manifest['corpus']['case_dirs']} case"
          f" dirs; journals sha "
          f"{manifest['corpus']['journals_sha'][:16]}")
    print(f"  v1 snapshot sha "
          f"{manifest['v1_snapshot_sha'][:16]} over "
          f"{manifest['v1_training_dataset']['rows']} rows")
    print(f"  written: {snap_path} + {man_path}")
    print("run the harvest with:")
    print("  CAPYBASE_POLICY_V1_SNAPSHOT=" + str(snap_path))
    print("  CAPYBASE_HARVEST_MANIFEST="
          + manifest["manifest_id"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
