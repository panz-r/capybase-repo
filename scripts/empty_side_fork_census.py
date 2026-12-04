#!/usr/bin/env python3
"""S31-CENSUS (the S31-DESIGN fork's calibration contract; S31T2-
FORENSICS #1's census): the empty_side ambiguous-arm class over the
realworld corpus, OFFLINE — no repos, no model calls.

For every case JSON: re-derive the conflict regions exactly the way
``_try_empty_side_fragment`` does (``git merge-file --diff3`` over the
case's whole-file base/current/replayed), then for each region with
exactly one empty side measure the fork's own facts — the light-edit
jaccard (survivor vs the region's diff3 base), the file-level kind of
the deleting side (classify_side) — and record which disposition the
HUMAN oracle took (the share of the survivor's lines that survive in
``expected_resolved``).

Output: the calibration table — how often the shape arises, and when
it does, how often the oracle honored the deletion vs kept the
survivor vs merged. The registered contract: the decision fork (and
the deterministic stacked-evidence take) must beat the base rate this
table establishes before either earns a wire.
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path

TESTDATA = Path(__file__).resolve().parent.parent / "extracted-testdata" / "realworld"


def _merge_file_diff3(cur: str, base: str, rep: str) -> str | None:
    """The mechanism's own re-derivation: git merge-file --diff3."""
    from capybase.process_hygiene import scratch_dir
    with tempfile.TemporaryDirectory(dir=scratch_dir(), prefix="census-") as td:
        d = Path(td)
        for name, text in (("c", cur), ("b", base), ("r", rep)):
            (d / name).write_text(text, encoding="utf-8")
        # RR47-40 (RF-938): the production twin's TWO belts — the
        # 30s timeout and the stdout guard (rc>0 WITH stdout parses;
        # a usage/internal error rides rc 129/255 with EMPTY stdout —
        # the old copy folded those into the "conflict count" arm and
        # misattributed them as "not conflicted")
        try:
            out = subprocess.run(
                ["git", "merge-file", "--diff3", "-p",
                 "-L", "current", "-L", "base", "-L", "replayed",
                 str(d / "c"), str(d / "b"), str(d / "r")],
                capture_output=True, text=True, timeout=30)
        except subprocess.TimeoutExpired:
            return None
        if out.returncode < 0 or (out.returncode > 0
                                  and not out.stdout.strip()):
            return None  # usage/internal error — not a conflict count
        return out.stdout


def _toks(text: str) -> set:
    return set((text or "").split())


def _jaccard(a: set, b: set) -> float | None:
    if not (a | b):
        return 1.0
    return len(a & b) / len(a | b)


def _norm_lines(text: str) -> set:
    return {" ".join(ln.split()) for ln in (text or "").splitlines()
            if ln.strip()}


def _disposition(survivor: str, oracle: str) -> tuple[str, float]:
    """kept / deleted / partial by the survivor's line survival."""
    want = _norm_lines(survivor)
    if not want:
        return "empty", 0.0
    got = _norm_lines(oracle)
    share = len(want & got) / len(want)
    if share >= 0.8:
        return "kept", share
    if share <= 0.2:
        return "deleted", share
    return "partial", share


def main() -> int:
    from capybase.adapters.parsers import parse_marker_blocks
    from capybase.merge_intent import classify_side

    rows: list[dict] = []
    n_cases = n_conflicted = n_oneside = 0
    errors = 0
    for f in sorted(TESTDATA.glob("*.json")):
        try:
            case = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            errors += 1
            continue
        n_cases += 1
        cur = case.get("current") or ""
        base = case.get("base") or ""
        rep = case.get("replayed") or ""
        oracle = case.get("expected_resolved") or ""
        merged = _merge_file_diff3(cur, base, rep)
        if merged is None or "<<<<<<<" not in merged:
            continue
        n_conflicted += 1
        try:
            blocks = parse_marker_blocks(merged)
        except Exception:
            errors += 1
            continue
        for b in blocks:
            c = (b.current_text or "").strip()
            r = (b.replayed_text or "").strip()
            bt = (b.base_text or "").strip()
            if bool(c) == bool(r):          # both or neither — not the fork
                continue
            if not bt:                       # no re-derivable base
                continue
            n_oneside += 1
            deleting_is_current = not c
            survivor = r if deleting_is_current else c
            deleting_file = cur if deleting_is_current else rep
            best_j = _jaccard(_toks(survivor), _toks(bt))
            kind = classify_side(base, deleting_file)
            fork = (kind == "modified" and best_j is not None
                    and best_j >= 0.6)
            disp, share = _disposition(survivor, oracle)
            # FU-1 (S31-IMPROVE-R): the REAL per-region changed lines
            # (both directions, the fork's own measure) — β3's honest
            # window-fit gate and the shape guards' boundary re-check.
            import difflib as _dl
            _mm = _dl.SequenceMatcher(
                None, bt.splitlines(), survivor.splitlines())
            changed = sum((i2 - i1) + (j2 - j1)
                          for tag, i1, i2, j1, j2 in _mm.get_opcodes()
                          if tag != "equal")
            rows.append({
                "case": case.get("id", f.stem), "dataset": case.get("dataset"),
                "language": case.get("language"),
                "deleting_side": "current" if deleting_is_current else "replayed",
                "kind": kind, "best_j": round(best_j or 0.0, 3),
                "base_lines": len(bt.splitlines()),
                "survivor_lines": len(survivor.splitlines()),
                "changed_lines": changed,
                "fork": fork, "oracle": disp, "survivor_share": round(share, 3),
            })

    forks = [r for r in rows if r["fork"]]
    print(f"cases={n_cases} conflicted={n_conflicted} "
          f"one_side_regions={n_oneside} rows={len(rows)} errors={errors}")
    print(f"FORK-SHAPED (kind=modified & j>=0.6): {len(forks)} "
          f"({len({r['case'] for r in forks})} cases)")
    if forks:
        print("\ndisposition:", dict(Counter(r["oracle"] for r in forks)))
        print("by deleting side:",
              {side: dict(Counter(r["oracle"] for r in forks
                                  if r["deleting_side"] == side))
               for side in ("current", "replayed")})
        print("by best_j band:",
              {band: dict(Counter(r["oracle"] for r in forks
                                  if band[0] <= r["best_j"] < band[1]))
               for band in ((0.6, 0.7), (0.7, 0.8), (0.8, 0.9),
                            (0.9, 1.01))})
        by_ds = Counter(r["dataset"] for r in forks)
        print("datasets:", dict(by_ds.most_common(10)))
        # RR47-40: flag-configured + atomic (the fixed /tmp path was
        # clobber-prone and non-atomic)
        import os as _os_f
        out = Path(os.environ.get("CAPYBASE_FORK_CENSUS_OUT",
                                  "/var/tmp/s31-fork-census.json"))
        _tmp_f = out.with_suffix(".json.tmp")
        _tmp_f.write_text(json.dumps(rows, indent=1), encoding="utf-8")
        _os_f.replace(_tmp_f, out)
        print(f"rows -> {out}")
    # the near-miss bands for context: shapes the gate excludes
    near = [r for r in rows if not r["fork"]
            and r["kind"] == "modified" and (r["best_j"] or 0) >= 0.4]
    print(f"\nnear-miss (kind=modified, 0.4<=j<0.6): {len(near)}; "
          f"disposition: {dict(Counter(r['oracle'] for r in near))}")
    other = [r for r in rows if r["kind"] != "modified"]
    print(f"non-modified one-side regions: {len(other)}; "
          f"kinds: {dict(Counter(r['kind'] for r in other))}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
