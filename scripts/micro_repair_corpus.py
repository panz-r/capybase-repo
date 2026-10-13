#!/usr/bin/env python3
"""The M12-2 micro-repair corpus miner (S30-23) — offline journal
mining, zero model calls, zero side effects.

Walks trial flight dirs (the same shape attribution_funnel takes) and
emits ONE CORPUS ENTRY PER (session, unit) — ALL repair-rung families
for that unit land in the single ``attempts`` ledger, exactly as the
registration demands ("ALL repair attempts with decline reasons") — in
the registered M12-2 schema:

  - source/base/target identifiers (case, session, dataset, path, unit)
  - the localized editable unit (marker_span, escalated, reason — the
    debug dir's metadata.json)
  - the read-only repair context (bounded heads + content hashes of the
    base/current/replayed/refined texts — the entry is an INDEX, not a
    copy; per-entry minimization is a later step)
  - candidate-before-repair (last_attempt head + hash)
  - the root diagnostic + family (the unit's nearest preceding failed
    validation)
  - ALL repair attempts with outcomes and decline reasons
  - the successful repair if any (the applied event)
  - the validator/toolchain fingerprint (the policy head + version)

NON-CONVERTING ENTRIES ARE GOLD REGRESSION FIXTURES (outcome="declined"
with every reason recorded) — the corpus tests BOTH directions: the
positive (a repair succeeded and its shape is replayable) and the
negative (the repair must safely decline, for the recorded reason).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

# The repair-rung families the corpus tracks (the M12-1 arc's events;
# vocabulary-mirrored with attribution_funnel's _FUNNEL_EVENTS).
_RUNG_OUTCOMES = {
    "unit_variant_freeze_declined": ("unit_variant", "declined"),
    "unit_variant_injected": ("unit_variant", "applied"),
    "string_close_applied": ("string_close", "applied"),
    "string_close_declined": ("string_close", "declined"),
    "seam_delimiter_applied": ("seam_delimiter", "applied"),
    "seam_delimiter_declined": ("seam_delimiter", "declined"),
    "mismatch_closer_applied": ("mismatch_closer", "applied"),
    "mismatch_closer_declined": ("mismatch_closer", "declined"),
    "mismatch_closer_retargeted": ("mismatch_closer", "retargeted"),
    "dup_eradication_declined": ("dup_eradication", "declined"),
    "typed_plan_engaged": ("typed_plan", "engaged"),
    "typed_plan_applied": ("typed_plan", "applied"),
    "typed_plan_declined": ("typed_plan", "declined"),
    "beam_assembly_pass": ("assembly_pass", "applied"),
    "beam_assembly_gate_declined": ("assembly_pass", "declined"),
    "terminal_beam_rescued": ("terminal_beam", "applied"),
    "terminal_beam_declined": ("terminal_beam", "declined"),
    "terminal_arms_declined": ("terminal_arms", "declined"),
    "terminal_path_rescued": ("terminal_arms", "applied"),
}

_HEAD_LINES = 40
_REASONS = ("reason", "family", "changed_lines", "region", "own_line",
            "empty_returns", "reroll_returns", "variants_tried",
            "failures", "note")


def _head(text: str, n: int = _HEAD_LINES) -> list[str]:
    return text.split("\n")[:n]


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()[:16]


def _payload(e: dict) -> dict:
    return e.get("payload") or {}


def _ctx_ref(debug_dir: Path, name: str) -> dict | None:
    p = debug_dir / f"{name}.txt"
    if not p.exists():
        return None
    try:
        text = p.read_text(errors="replace")
    except OSError:
        return None
    return {"head": _head(text), "n_lines": text.count("\n") + 1,
            "sha": _sha(text)}


def _session_entries(case_id: str, session_dir: Path) -> list[dict]:
    jpath = session_dir / "journal.jsonl"
    if not jpath.exists():
        return []
    events = []
    for line in jpath.read_text(errors="replace").splitlines():
        try:
            events.append(json.loads(line))
        except json.JSONDecodeError:
            continue

    policy_head = ""
    version = ""
    for e in events:
        et = e.get("event_type", "")
        if et == "policy_v1_load" and not policy_head:
            policy_head = str(_payload(e).get("path", ""))
        elif et == "session_started" and not version:
            version = str(_payload(e).get("capybase_version", ""))
    fingerprint = {"policy_head": policy_head, "capybase_version": version}

    # the debug dirs' unit metadata (the localized editable unit)
    unit_meta: dict[str, dict] = {}
    debug_root = session_dir / "final" / "debug"
    if debug_root.is_dir():
        for meta_path in debug_root.rglob("metadata.json"):
            try:
                meta = json.loads(meta_path.read_text(errors="replace"))
            except (json.JSONDecodeError, OSError):
                continue
            uid = meta.get("unit_id") or ""
            if uid:
                unit_meta[uid] = {
                    "meta": meta, "debug_dir": meta_path.parent}

    # group the rung events by (path, unit) — the attempts ledger
    attempts: dict[tuple, list[dict]] = {}
    last_diag: dict[tuple, str] = {}
    for e in events:
        et = e.get("event_type", "")
        p = _payload(e)
        key = (e.get("path") or "", e.get("unit_id") or "")
        if et == "candidate_validated" and not p.get("passed"):
            fails = p.get("hard_failures") or []
            if fails:
                last_diag[key] = str(fails[0])[:200]
            continue
        if et not in _RUNG_OUTCOMES:
            continue
        rung, outcome = _RUNG_OUTCOMES[et]
        att = {"seq": e.get("seq", 0), "rung": rung, "outcome": outcome}
        for r in _REASONS:
            if r in p:
                att[r] = p[r]
        attempts.setdefault(key, []).append(att)

    entries = []
    for (path, unit_id), atts in sorted(attempts.items()):
        # unit keying: journal events carry unit_id when unit-scoped.
        # FILE-scoped rungs (the beam/arms/assembly_pass — unit_id
        # empty) repair the whole file: NO single unit's metadata may
        # be borrowed for them (an arbitrary sibling unit's span would
        # misdescribe the edit scope) — they carry scope=file and the
        # per-unit contexts stay on the unit-scoped entries.
        if unit_id:
            meta = unit_meta.get(unit_id)
        else:
            meta = None
        entry = {
            "entry_id": None,  # filled by the caller (case/session)
            "scope": "unit" if unit_id else "file",
            "case_id": case_id,
            "session": session_dir.name,
            "path": path,
            "unit_id": unit_id or None,
            "language": (meta or {}).get("meta", {}).get("language"),
            "editable_unit": ({"scope": "file"} if not unit_id
                              else None),
            "repair_context": None,
            "candidate_before_repair": None,
            "root_diagnostic": last_diag.get((path, unit_id), ""),
            "attempts": atts,
            "successful_repair": next(
                (a for a in atts if a["outcome"] == "applied"), None),
            "fingerprint": fingerprint,
            "outcome": ("converted"
                        if any(a["outcome"] == "applied" for a in atts)
                        else "declined"),
        }
        if unit_id and meta is not None:
            m = meta["meta"]
            dd = meta["debug_dir"]
            entry["editable_unit"] = {
                "marker_span": m.get("marker_span"),
                "escalated": m.get("escalated"),
                "escalation_reason": (m.get("reason") or "")[:120],
            }
            ctx = {}
            for nm in ("base", "current", "replayed", "refined_base",
                       "refined_current", "refined_replayed",
                       "last_attempt"):
                ref = _ctx_ref(dd, nm)
                if ref is not None:
                    ctx[nm] = ref
            entry["repair_context"] = ctx or None
            entry["candidate_before_repair"] = ctx.get("last_attempt")
        entries.append(entry)
    return entries


def build_corpus(roots: list[Path]) -> list[dict]:
    """Every corpus entry under the given roots.

    Discovery is journal-driven (rglob journal.jsonl) so both flight
    layouts parse — the harness's ``flights/<case>/<session>`` and the
    --preserve-flights doubled ``flights/flights/<case>/<session>``
    (the S30-20+ trial shape)."""
    sessions: list[tuple[str, Path]] = []
    for root in roots:
        if not root.is_dir():
            continue
        for jpath in sorted(root.rglob("journal.jsonl")):
            sd = jpath.parent
            sessions.append((sd.parent.name, sd))
    out: list[dict] = []
    for case_id, sd in sessions:
        for e in _session_entries(case_id, sd):
            e["entry_id"] = (
                f"{case_id}/{sd.name}/{(e['unit_id'] or e['path'])}"
                .replace("/", ":")[:120])
            out.append(e)
    return out


_REPLAY_ORCH = None


def _replay_orch():
    """The replay harness: ONE real Orchestrator over a throwaway repo
    per process (the unit-variant tests' construction). A per-entry
    orch leaked one tmp repo per replay — the S30-24b review fix; the
    singleton's journal is read via a per-replay EVENT OFFSET below, so
    replays stay isolated without new repos."""
    global _REPLAY_ORCH
    if _REPLAY_ORCH is not None:
        return _REPLAY_ORCH
    import tempfile
    from capybase.config import Config
    from capybase.orchestrator import Orchestrator
    td = tempfile.mkdtemp(prefix="m12-2-replay-")
    repo = Path(td) / "r"
    repo.mkdir()
    import subprocess as _sp
    _sp.run(["git", "init", "-q", "-b", "main"], cwd=repo, check=True)
    (repo / "k.txt").write_text("x\n")
    _sp.run(["git", "add", "-A"], cwd=repo, check=True)
    _sp.run(["git", "-c", "user.email=t@t", "-c", "user.name=t",
             "commit", "-qm", "b"], cwd=repo, check=True)
    cfg = Config()
    cfg.model.model = "fake"
    _REPLAY_ORCH = Orchestrator(cfg, repo=str(repo),
                                resolution_engine=None)
    import atexit
    import shutil as _shUtil
    atexit.register(_shUtil.rmtree, td, ignore_errors=True)
    return _REPLAY_ORCH


def replay_entry(entry: dict, session_dir: Path) -> dict:
    """THE REPLAY VERIFIER (S30-24): reconstruct the recorded repair
    from the flight's own materials (zero model calls) and re-run the
    rung offline — the corpus-derived regression suite's engine.

    UNIT-VARIANT entries this round (the deterministic family with all
    materials present): the escalated worktree (final/resolved-<path>,
    the loop-time buffer state for a stalled unit — the buffer
    provenance rule) is the original; the debug dir's metadata gives
    the editable unit; last_attempt is the failing candidate; the
    recorded root diagnostic is the validation. The replay must
    reproduce the recorded freeze decline (same changed_lines, same
    region) — the negative entry's regression contract."""
    atts = [a for a in entry["attempts"] if a["rung"] == "unit_variant"]
    if not atts:
        # S30-25: the file-scoped beam family replays from the
        # substrate snapshot; anything else is honestly out of scope
        if any(a["rung"] in ("terminal_beam", "assembly_pass")
               for a in entry["attempts"]):
            return replay_beam_entry(entry, session_dir)
        return {"entry": entry["entry_id"], "verdict": "unreplayable_family"}
    resolved = (session_dir / "final"
                / ("resolved-" + entry["path"].replace("/", "__")))
    if not resolved.exists() or not entry.get("unit_id"):
        return {"entry": entry["entry_id"],
                "verdict": "missing_material"}
    try:
        original = resolved.read_text(errors="replace")
    except OSError:
        return {"entry": entry["entry_id"], "verdict": "missing_material"}
    dd = None
    meta = None
    debug_root = session_dir / "final" / "debug"
    if debug_root.is_dir():
        for mp in debug_root.rglob("metadata.json"):
            try:
                m = json.loads(mp.read_text(errors="replace"))
            except (json.JSONDecodeError, OSError):
                continue
            if m.get("unit_id") == entry["unit_id"]:
                dd, meta = mp.parent, m
                break
    if dd is None:
        return {"entry": entry["entry_id"], "verdict": "missing_material"}
    try:
        cand_text = (dd / "last_attempt.txt").read_text(errors="replace")
    except OSError:
        return {"entry": entry["entry_id"], "verdict": "missing_material"}

    from capybase.conflict_model import (
        CandidateResolution as _CR,
        ConflictSide as _CS,
        ConflictUnit as _CU,
    )
    from types import SimpleNamespace as _NS
    from capybase.verification import VerificationFailure as _VF

    _side_labels = {"base": "BASE", "current": "CURRENT_UPSTREAM_SIDE",
                   "replayed": "REPLAYED_COMMIT_SIDE"}

    def _side(name):
        try:
            text = (dd / f"{name}.txt").read_text(errors="replace")
        except OSError:
            text = ""
        return _CS(label=_side_labels[name], text=text)

    unit = _CU(
        session_id="replay", step_index=1, path=entry["path"],
        language=meta.get("language") or "python",
        unit_id=entry["unit_id"], unit_kind="text_marker_block",
        marker_span=tuple(meta.get("marker_span") or (0, 0)),
        base=_side("base"),
        current=_side("current"),
        replayed=_side("replayed"),
        original_worktree_text=original)
    cand = _CR(
        candidate_id="replay-cand", unit_id=unit.unit_id,
        model_name="replay", prompt_version="replay",
        resolved_text=cand_text)
    validation = _NS(hard_failures=[_VF(
        validator="syntax", severity="error",
        message=entry.get("root_diagnostic") or "", detail={})])

    orch = _replay_orch()
    _ev_before = len(orch.journal.read_events())
    got = orch._try_unit_deterministic_variant(unit, cand, validation)
    observed = [
        e.payload for e in orch.journal.read_events()[_ev_before:]
        if e.event_type == "unit_variant_freeze_declined"]
    recorded = [a for a in atts if a["outcome"] == "declined"]

    def _shape(rows):
        return [{"changed_lines": r.get("changed_lines"),
                 "region": r.get("region")} for r in rows]

    if got is None and observed and recorded:
        # S30-24b: the COUNT is part of the contract — zip alone would
        # report "reproduced" through a count drift (2 observed vs 1
        # recorded matched pairwise).
        ok = (len(observed) == len(recorded)
              and all(
                  o.get("changed_lines") == r.get("changed_lines")
                  and o.get("region") == r.get("region")
                  for o, r in zip(observed, recorded)))
        return {"entry": entry["entry_id"],
                "verdict": "reproduced" if ok else "diverged",
                "recorded": _shape(recorded),
                "observed": _shape(observed)}
    return {"entry": entry["entry_id"], "verdict": "diverged",
            "recorded": _shape(recorded),
            "observed": _shape(observed)}


def replay_beam_entry(entry: dict, session_dir: Path) -> dict:
    """THE FILE-SCOPED REPLAY (S30-25): the beam family, from the
    SUBSTRATE SNAPSHOT persisted at engagement. The reconstruction is
    the snapshot's own record (the (unit, candidate-text) pairs, the
    original worktree text, the escalated failures, the stage sides
    the side-pick rung saw — replayed via a recorded-sides shim on
    `_micro_stage_sides`, since the throwaway repo carries no
    conflict); the re-run is the REAL `_terminal_beam_rescue` (the
    full chain: the assembly-pass pre-check, the two rounds, the
    gate). THE CONTRACT: the terminal outcome reproduces (rescued, or
    declined for the recorded reason) AND the rung decline reasons
    match as a multiset."""
    snap_path = (session_dir / "final" / "debug"
                 / ("beam_" + entry["path"].replace("/", "_"))
                 / "substrate.json")
    if not snap_path.exists():
        return {"entry": entry["entry_id"],
                "verdict": "missing_material"}
    try:
        snap = json.loads(snap_path.read_text(errors="replace"))
    except (json.JSONDecodeError, OSError):
        return {"entry": entry["entry_id"],
                "verdict": "missing_material"}

    from capybase.conflict_model import (
        CandidateResolution as _CR,
        ConflictSide as _CS,
        ConflictUnit as _CU,
    )
    from capybase.verification import VerificationFailure as _VF

    substrate = []
    for pair in snap.get("substrate") or []:
        u = _CU(
            session_id="replay", step_index=1, path=entry["path"],
            language=snap.get("language") or "python",
            unit_id=pair.get("unit_id") or (entry["path"] + ":0"),
            unit_kind=("text_marker_block" if pair.get("marker_span")
                       else "whole_file"),
            marker_span=tuple(pair["marker_span"])
            if pair.get("marker_span") else None,
            base=_CS(label="BASE", text=""),
            current=_CS(label="CURRENT_UPSTREAM_SIDE", text=""),
            replayed=_CS(label="REPLAYED_COMMIT_SIDE", text=""),
            original_worktree_text=snap.get(
                "original_worktree_text") or "")
        c = _CR(
            candidate_id=(pair.get("unit_id") or "u") + ":replay",
            unit_id=u.unit_id,
            model_name=pair.get("model_name") or "replay",
            prompt_version="replay",
            resolved_text=pair.get("candidate_text") or "")
        substrate.append((u, c))
    if not substrate:
        return {"entry": entry["entry_id"],
                "verdict": "missing_material"}
    failures = [
        _VF(validator=f.get("validator", "") or "syntax",
            severity="error", message=f.get("message", "") or "",
            detail={})
        for f in (snap.get("escalated_failures") or []) if f.get("message")]

    orch = _replay_orch()
    _sides = snap.get("micro_stage_sides") or {}
    _rec_sides = ({
        k: v for k, v in (("current", _sides.get("current", "")),
                          ("replayed", _sides.get("replayed", "")))
        if v}, _sides.get("base", ""))

    def _shimmed_sides(_path, _s=_rec_sides):
        return _s

    _orig_sides = orch._micro_stage_sides
    orch._micro_stage_sides = _shimmed_sides
    _ev_before = len(orch.journal.read_events())
    try:
        got = orch._terminal_beam_rescue(
            entry["path"], substrate, failures)
    finally:
        orch._micro_stage_sides = _orig_sides
    new_events = orch.journal.read_events()[_ev_before:]
    beam_events = [
        e for e in new_events
        if e.event_type in ("terminal_beam_declined",
                            "terminal_beam_rescued",
                            "seam_delimiter_declined",
                            "mismatch_closer_declined",
                            "string_close_declined",
                            "dup_eradication_declined",
                            "beam_assembly_gate_declined",
                            "beam_assembly_pass")]
    observed_final = next(
        (e.payload.get("reason") for e in reversed(beam_events)
         if e.event_type == "terminal_beam_declined"), None)
    # the caller (not the rescue itself) emits terminal_beam_rescued in
    # production — the replay calls the rescue directly, so the RETURN
    # is the rescue signal here
    observed_rescued = (got is not None) or any(
        e.event_type in ("terminal_beam_rescued", "beam_assembly_pass")
        for e in beam_events)
    recorded_final = next(
        (a.get("reason") for a in reversed(entry["attempts"])
         if a["rung"] == "terminal_beam" and a["outcome"] == "declined"),
        None)
    recorded_rescued = any(
        a["outcome"] == "applied" and a["rung"] in ("terminal_beam",
                                                    "assembly_pass")
        for a in entry["attempts"])
    # the rung-reason multiset: the PER-RUNG declines only (the
    # terminal outcome compares separately as the final)
    observed_reasons = sorted(
        f"{e.event_type}:{(e.payload.get('reason') or '')}"
        for e in beam_events
        if e.event_type != "terminal_beam_declined")
    recorded_reasons = sorted(
        f"{_rung_event_name(a['rung'], a['outcome'])}:{a.get('reason', '')}"
        for a in entry["attempts"]
        if a["rung"] in ("seam_delimiter", "mismatch_closer",
                         "string_close", "dup_eradication",
                         "assembly_pass")
        and a["outcome"] == "declined")
    ok = (got is not None) == recorded_rescued and (
        observed_rescued == recorded_rescued
        and (recorded_rescued or observed_final == recorded_final))
    return {"entry": entry["entry_id"],
            "verdict": "reproduced" if ok else "diverged",
            "recorded_final": recorded_final,
            "observed_final": observed_final,
            "recorded_rescued": recorded_rescued,
            "observed_rescued": observed_rescued,
            "rung_reasons_match": (
                observed_reasons == recorded_reasons)}


def _rung_event_name(rung: str, outcome: str) -> str:
    name = f"{rung}_{'applied' if outcome == 'applied' else 'declined'}"
    return {"assembly_pass_declined": "beam_assembly_gate_declined",
            "assembly_pass_applied": "beam_assembly_pass"}.get(name, name)


def _render_summary(entries: list[dict]) -> str:
    by: dict[tuple, int] = {}
    for e in entries:
        for a in e["attempts"]:
            reason = str(
                a.get("reason") or a.get("family")
                or (f"{a['failures'][0][0]}:{a['failures'][0][1][:30]}"
                    if a.get("failures") else "")
                or a.get("outcome"))
            by[(a["rung"], a["outcome"], reason)] = (
                by.get((a["rung"], a["outcome"], reason), 0) + 1)
    lines = [f"micro-repair corpus: {len(entries)} entries "
             f"({sum(1 for e in entries if e['outcome'] == 'declined')} "
             f"declined / "
             f"{sum(1 for e in entries if e['outcome'] == 'converted')} "
             f"converted)"]
    for (rung, outcome, reason), n in sorted(by.items()):
        lines.append(f"   {rung:<18} {outcome:<9} x{n:<3} {reason[:60]}")
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("case_dirs", nargs="+", type=Path,
                    help="flight case dirs (each with session subdir(s))")
    ap.add_argument("--out", default=None,
                    help="write the JSONL corpus here (default: stdout "
                         "summary only)")
    ap.add_argument("--json", action="store_true",
                    help="dump the entries as JSON to stdout")
    ap.add_argument("--replay", action="store_true",
                    help="run the REPLAY VERIFIER over the rebuildable "
                         "entries (the unit-variant family this round; "
                         "zero model calls)")
    args = ap.parse_args()

    sessions_by_key: dict[tuple, Path] = {}
    for d in args.case_dirs:
        if not d.is_dir():
            continue
        for jpath in sorted(d.rglob("journal.jsonl")):
            sd = jpath.parent
            sessions_by_key[(sd.parent.name, sd.name)] = sd
    entries = build_corpus([d for d in args.case_dirs if d.is_dir()])
    if args.replay:
        replays = []
        for e in entries:
            sd = sessions_by_key.get((e["case_id"], e["session"]))
            if sd is None:
                continue
            try:
                replays.append(replay_entry(e, sd))
            except Exception as exc:  # noqa: BLE001 — one bad entry
                replays.append({
                    "entry": e["entry_id"],
                    "verdict": "replay_error",
                    "error": f"{type(exc).__name__}: {exc}"[:160]})
        by_verdict: dict[str, int] = {}
        for r in replays:
            by_verdict[r["verdict"]] = by_verdict.get(r["verdict"], 0) + 1
        print(f"replay verifier: {len(replays)} entries -> "
              + " ".join(f"{k}={v}" for k, v in sorted(by_verdict.items())))
        for r in replays:
            if r["verdict"] == "diverged":
                print(f"   DIVERGED {r['entry']}: recorded="
                      f"{r.get('recorded')} observed={r.get('observed')}")
    if args.json:
        json.dump(entries, sys.stdout, indent=1)
        print()
    print(_render_summary(entries), file=sys.stderr if args.json
          else sys.stdout)
    if args.out:
        Path(args.out).write_text(
            "\n".join(json.dumps(e) for e in entries) + "\n")
        print(f"corpus written: {args.out}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
