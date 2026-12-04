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
_REASONS = ("retry_count",  # RR46-43: the minted key its own verifier consumes
            "reason", "family", "changed_lines", "region", "own_line",
            "empty_returns", "reroll_returns", "variants_tried",
            "failures", "note", "arm")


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
    # RR41-29 (RF-862): the shared physical-line reader
    from capybase.journal import journal_lines
    for line in (journal_lines(jpath) or []):
        try:
            _e = json.loads(line)
            if not isinstance(_e, dict):       # RR46-42: a bare `5` line
                continue                        # killed the whole build
            events.append(_e)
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
            # RR47-05 (RR46-42's third seat): a LIST metadata.json
            # parses clean and then dies at .get() — the finding's
            # exact probed AttributeError on the primary build_corpus
            # intake ('list' object has no attribute 'get'); the same
            # isinstance belt the journal seat (:103) and the
            # _gather_uv_materials seat (:340) already carry.
            if not isinstance(meta, dict):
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
    from capybase.process_hygiene import scratch_dir
    td = tempfile.mkdtemp(dir=scratch_dir(), prefix="m12-2-replay-")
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

    UNIT-VARIANT entries: the escalated worktree (final/resolved-<path>,
    the loop-time buffer state for a stalled unit — the buffer
    provenance rule) is the original; the debug dir's metadata gives
    the editable unit; last_attempt is the failing candidate; the
    recorded root diagnostic is the validation. The replay must
    reproduce the recorded freeze decline (same changed_lines, same
    region) — the negative entry's regression contract. S30-26: the
    engine is the materials-level `_replay_uv_core` (the minimizer
    re-runs it on windowed fixtures)."""
    # S30-27: an entry may carry SEVERAL replayable families (the
    # sklearn unit entries carry unit_variant AND typed_plan) — every
    # present family replays; the verdict aggregates (reproduced iff
    # ALL reproduce).
    subs = []
    if any(a["rung"] == "unit_variant" for a in entry["attempts"]):
        mats = _gather_uv_materials(entry, session_dir)
        if mats is None:
            subs.append({"entry": entry["entry_id"],
                         "verdict": "missing_material"})
        else:
            subs.append(_replay_uv_core(
                entry["entry_id"], mats["path"], mats["language"],
                mats["unit_id"], mats["original"], mats["span"],
                mats["cand_text"], mats["diagnostic"],
                [a for a in entry["attempts"]
                 if a["rung"] == "unit_variant"
                 and a["outcome"] == "declined"]))
    if any(a["rung"] == "typed_plan" for a in entry["attempts"]):
        subs.append(replay_typed_plan_entry(entry, session_dir))
    if any(a["rung"] == "terminal_arms" for a in entry["attempts"]):
        arms_snap = (session_dir / "final" / "debug"
                     / ("arms_" + entry["path"].replace("/", "_"))
                     / "substrate.json")
        if arms_snap.exists():
            subs.append(replay_arms_entry(entry, session_dir))
    if not subs:
        if any(a["rung"] in ("terminal_beam", "assembly_pass")
               for a in entry["attempts"]):
            return replay_beam_entry(entry, session_dir)
        return {"entry": entry["entry_id"], "verdict": "unreplayable_family"}
    verdicts = [s.get("verdict") for s in subs]
    agg = ("reproduced" if all(v == "reproduced" for v in verdicts)
           else "diverged" if any(v == "diverged" for v in verdicts)
           else next(v for v in verdicts if v != "reproduced"))
    out = dict(subs[0])
    out["verdict"] = agg
    out["sub_verdicts"] = verdicts
    return out


def _gather_uv_materials(entry: dict, session_dir: Path) -> dict | None:
    """The unit-variant replay's materials from the flight: the
    escalated worktree (the loop-time buffer), the debug metadata's
    editable unit, the failing candidate, the recorded diagnostic."""
    resolved = (session_dir / "final"
                / ("resolved-" + entry["path"].replace("/", "__")))
    if not resolved.exists() or not entry.get("unit_id"):
        return None
    try:
        original = resolved.read_text(errors="replace")
    except OSError:
        return None
    dd = None
    meta = None
    debug_root = session_dir / "final" / "debug"
    if debug_root.is_dir():
        for mp in debug_root.rglob("metadata.json"):
            try:
                m = json.loads(mp.read_text(errors="replace"))
                if not isinstance(m, dict):     # RR46-42: a list metadata
                    continue                    # killed the whole build
            except (json.JSONDecodeError, OSError):
                continue
            if m.get("unit_id") == entry["unit_id"]:
                dd, meta = mp.parent, m
                break
    if dd is None:
        return None
    try:
        cand_text = (dd / "last_attempt.txt").read_text(errors="replace")
    except OSError:
        return None
    return {"path": entry["path"],
            "language": (meta or {}).get("language") or "python",
            "unit_id": entry["unit_id"],
            "original": original,
            "span": tuple((meta or {}).get("marker_span") or (0, 0)),
            "cand_text": cand_text,
            "diagnostic": entry.get("root_diagnostic") or "",
            "debug_dir": dd}


def _replay_uv_core(entry_id, path, language, unit_id, original, span,
                    cand_text, diagnostic, recorded, offset=0):
    """The unit-variant replay on IN-MEMORY materials (S30-26: the
    minimizer's engine). ``offset`` remaps the RECORDED coordinates
    into the (possibly windowed) fixture's frame — a windowed original
    shifts every line, and the contract compares in the fixture's
    frame; the minimized fixture stores the remapped expectation."""
    from capybase.conflict_model import (
        CandidateResolution as _CR,
        ConflictSide as _CS,
        ConflictUnit as _CU,
    )
    from types import SimpleNamespace as _NS
    from capybase.verification import VerificationFailure as _VF

    unit = _CU(
        session_id="replay", step_index=1, path=path,
        language=language, unit_id=unit_id,
        unit_kind="text_marker_block", marker_span=tuple(span),
        base=_CS(label="BASE", text=""),
        current=_CS(label="CURRENT_UPSTREAM_SIDE", text=""),
        replayed=_CS(label="REPLAYED_COMMIT_SIDE", text=""),
        original_worktree_text=original)
    cand = _CR(
        candidate_id="replay-cand", unit_id=unit.unit_id,
        model_name="replay", prompt_version="replay",
        resolved_text=cand_text)
    validation = _NS(hard_failures=[_VF(
        validator="syntax", severity="error",
        message=diagnostic, detail={})])

    orch = _replay_orch()
    _ev_before = len(orch.journal.read_events())
    got = orch._try_unit_deterministic_variant(unit, cand, validation)
    observed = [
        e.payload for e in orch.journal.read_events()[_ev_before:]
        if e.event_type == "unit_variant_freeze_declined"]

    def _remap(rows):
        out = []
        for r in rows:
            cl = r.get("changed_lines")
            rg = r.get("region")
            out.append({
                "changed_lines": ([l - offset for l in cl]
                                  if isinstance(cl, list) and offset
                                  else cl),
                "region": ([rg[0] - offset, rg[1] - offset]
                           if isinstance(rg, list) and offset else rg)})
        return out

    def _shape(rows):
        return [{"changed_lines": r.get("changed_lines"),
                 "region": r.get("region")} for r in rows]

    recorded_r = _remap(recorded)
    if got is None and observed and recorded:
        # S30-24b: the COUNT is part of the contract — zip alone would
        # report "reproduced" through a count drift (2 observed vs 1
        # recorded matched pairwise).
        ok = (len(observed) == len(recorded_r)
              and all(
                  o.get("changed_lines") == r.get("changed_lines")
                  and o.get("region") == r.get("region")
                  for o, r in zip(observed, recorded_r)))
        return {"entry": entry_id,
                "verdict": "reproduced" if ok else "diverged",
                "recorded": _shape(recorded_r),
                "observed": _shape(observed)}
    return {"entry": entry_id, "verdict": "diverged",
            "recorded": _shape(recorded_r),
            "observed": _shape(observed)}


def minimize_uv_entry(entry: dict, session_dir: Path) -> dict:
    """THE MINIMIZER (S30-26): shrink the fixture's window around the
    unit's region until the replay stops reproducing; keep the
    smallest window that still reproduces. The fixture is
    SELF-CONTAINED (the windowed original, the remapped span, the
    candidate, the diagnostic, and the REMAPPED expectation — the
    flight is no longer needed to replay it).

    The window must contain the marker block (the unit's region) and
    every recorded changed line (the defect the freeze refused); the
    search runs K (the lines of context on each side) ASCENDING from
    the defect-guided floor — the first K that reproduces wins."""
    mats = _gather_uv_materials(entry, session_dir)
    if mats is None:
        return {"entry": entry["entry_id"], "verdict": "missing_material"}
    recorded = [a for a in entry["attempts"]
                if a["rung"] == "unit_variant" and a["outcome"] == "declined"]
    base = _replay_uv_core(
        entry["entry_id"], mats["path"], mats["language"],
        mats["unit_id"], mats["original"], mats["span"],
        mats["cand_text"], mats["diagnostic"], recorded)
    if base["verdict"] != "reproduced":
        return {"entry": entry["entry_id"],
                "verdict": "not_reproducing", "replay": base["verdict"]}

    lines = mats["original"].split("\n")
    span = list(mats["span"])
    if not (0 <= span[0] <= span[1] < len(lines)):
        return {"entry": entry["entry_id"],
                "verdict": "not_minimizable",
                "why": "span_out_of_range"}
    defect = sorted({l for r in recorded
                     for l in (r.get("changed_lines") or [])})
    if not defect:
        return {"entry": entry["entry_id"],
                "verdict": "not_minimizable", "why": "no_defect_lines"}
    need_lo = min([span[0]] + defect)
    need_hi = max([span[1]] + defect)
    floor_lo = span[0] - need_lo
    floor_hi = need_hi - span[1]
    for k in range(max(floor_lo, floor_hi), max(floor_lo, floor_hi) + 12):
        lo = span[0] - k
        hi = span[1] + k
        if lo < 0 or hi >= len(lines):
            continue
        new_original = "\n".join(lines[lo:hi + 1])
        new_span = (span[0] - lo, span[1] - lo)
        v = _replay_uv_core(
            entry["entry_id"], mats["path"], mats["language"],
            mats["unit_id"], new_original, new_span,
            mats["cand_text"], mats["diagnostic"], recorded,
            offset=lo)
        if v["verdict"] == "reproduced":
            return {
                "entry": entry["entry_id"], "verdict": "minimized",
                "window_k": k,
                "original_lines": len(lines),
                "fixture_lines": new_original.count("\n") + 1,
                "fixture": {
                    "path": mats["path"],
                    "language": mats["language"],
                    "unit_id": mats["unit_id"],
                    "original": new_original,
                    "marker_span": list(new_span),
                    "candidate_text": mats["cand_text"],
                    "diagnostic": mats["diagnostic"],
                    "expected_freeze_declines": v["recorded"],
                }}
    return {"entry": entry["entry_id"], "verdict": "not_minimizable",
            "why": "no_window_reproduced"}


def replay_typed_plan_entry(entry: dict, session_dir: Path) -> dict:
    """THE TYPED-PLAN DECLINE-SIDE REPLAY (S30-27): the deterministic
    gates re-derive from the flight materials (the prior candidate's
    own-defect verdict via the probes; the engaged family via the
    scanners on its own text), and the ENGINE is a fake scripted to
    the recorded decline shape — the model's response itself is not
    offline-replayable by design. Replayable declines:
    no_fresh_candidate (empty/reroll returns per the recorded counts),
    own_text_still_defective (a defective non-reroll text), engine_error
    (the fake raises). verify_failed is honestly NOT replayable (the
    fresh candidate's text is not recorded)."""
    atts = [a for a in entry["attempts"] if a["rung"] == "typed_plan"]
    declined = next((a for a in atts if a["outcome"] == "declined"), None)
    engaged = next((a for a in atts if a["outcome"] == "engaged"), None)
    if declined is None or engaged is None:
        return {"entry": entry["entry_id"],
                "verdict": "unreplayable_family"}
    mats = _gather_uv_materials(entry, session_dir)
    if mats is None:
        return {"entry": entry["entry_id"],
                "verdict": "missing_material"}
    reason = declined.get("reason")
    if reason == "verify_failed":
        return {"entry": entry["entry_id"],
                "verdict": "not_replayable",
                "why": "the fresh candidate's text is unrecorded — "
                       "verify_failed depends on it"}

    from capybase.conflict_model import CandidateResolution as _CR

    cand_text = mats["cand_text"]

    class _ScriptedEngine:
        def propose(self, unit, context, *, failures=None,
                    prev_candidate=None, n_samples=1, attempt=0, **kw):
            if reason == "engine_error":
                raise RuntimeError("replay-scripted engine_error")
            if reason == "own_text_still_defective":
                return [_CR(
                    candidate_id="replay-fresh",
                    unit_id=unit.unit_id, model_name="replay",
                    prompt_version="replay",
                    resolved_text=cand_text + "  # replay defect")]
            # no_fresh_candidate: the recorded empty/reroll counts
            out = []
            for _i in range(declined.get("empty_returns") or 0):
                out.append(_CR(candidate_id=f"replay-empty-{_i}",
                               unit_id=unit.unit_id,
                               model_name="replay",
                               prompt_version="replay",
                               resolved_text=""))
            for _i in range(declined.get("reroll_returns") or 0):
                out.append(_CR(candidate_id=f"replay-reroll-{_i}",
                               unit_id=unit.unit_id,
                               model_name="replay",
                               prompt_version="replay",
                               resolved_text=cand_text + "\n"))
            return out

    from types import SimpleNamespace as _NS
    from capybase.conflict_model import (
        ConflictSide as _CS,
        ConflictUnit as _CU,
    )
    from capybase.verification import VerificationFailure as _VF

    unit = _CU(
        session_id="replay", step_index=1, path=mats["path"],
        language=mats["language"], unit_id=mats["unit_id"],
        unit_kind="text_marker_block", marker_span=tuple(mats["span"]),
        base=_CS(label="BASE", text=""),
        current=_CS(label="CURRENT_UPSTREAM_SIDE", text=""),
        replayed=_CS(label="REPLAYED_COMMIT_SIDE", text=""),
        original_worktree_text=mats["original"])
    cand = _CR(candidate_id="replay-cand", unit_id=unit.unit_id,
               model_name="replay", prompt_version="replay",
               resolved_text=cand_text)
    validation = _NS(hard_failures=[_VF(
        validator="syntax", severity="error",
        message=mats["diagnostic"], detail={})])

    orch = _replay_orch()
    _orig_engine = orch.resolution_engine
    orch.resolution_engine = _ScriptedEngine()
    _ev_before = len(orch.journal.read_events())
    try:
        outcome_stub = _NS(_typed_plan_tried=False)
        got = orch._try_model_typed_plan(
            unit, None, outcome_stub, cand, validation,
            engaged.get("retry_count") or 2)
    finally:
        orch.resolution_engine = _orig_engine
    new_events = orch.journal.read_events()[_ev_before:]
    obs_engaged = next(
        (e.payload.get("family") for e in new_events
         if e.event_type == "typed_plan_engaged"), None)
    obs_declined = next(
        (e.payload.get("reason") for e in new_events
         if e.event_type == "typed_plan_declined"), None)
    ok = (obs_engaged == engaged.get("family")
          and obs_declined == reason
          and got is None)
    return {"entry": entry["entry_id"],
            "verdict": "reproduced" if ok else "diverged",
            "recorded": {"family": engaged.get("family"),
                         "reason": reason},
            "observed": {"family": obs_engaged,
                         "reason": obs_declined}}


def _reconstruct_from_snapshot(session_dir: Path, path: str,
                               prefix: str):
    """The terminal-substrate reconstruction (S30-28: extracted — the
    arms engine and the beam minimizer share it). Returns
    (substrate, failures, sides_record) or None when the snapshot is
    absent/unreadable/empty."""
    snap_path = (session_dir / "final" / "debug"
                 / (prefix + path.replace("/", "_"))
                 / "substrate.json")
    if not snap_path.exists():
        return None
    try:
        snap = json.loads(snap_path.read_text(errors="replace"))
    except (json.JSONDecodeError, OSError):
        return None

    from capybase.conflict_model import (
        CandidateResolution as _CR,
        ConflictSide as _CS,
        ConflictUnit as _CU,
    )
    from capybase.verification import VerificationFailure as _VF

    substrate = []
    for pair in snap.get("substrate") or []:
        u = _CU(
            session_id="replay", step_index=1, path=path,
            language=snap.get("language") or "python",
            unit_id=pair.get("unit_id") or (path + ":0"),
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
        return None
    failures = [
        _VF(validator=f.get("validator", "") or "syntax",
            severity="error", message=f.get("message", "") or "",
            detail={})
        for f in (snap.get("escalated_failures") or []) if f.get("message")]
    return substrate, failures, snap


def _run_terminal_replay(orch, fn, path, substrate, failures, sides):
    """Run a terminal replay (the arms or the beam) on the harness
    orch with the recorded-sides shim; returns (got, new_events)."""
    _rec_sides = ({
        k: v for k, v in (("current", (sides or {}).get("current", "")),
                          ("replayed", (sides or {}).get("replayed", "")))
        if v}, (sides or {}).get("base", ""))

    def _shimmed_sides(_path, _s=_rec_sides):
        return _s

    _orig_sides = orch._micro_stage_sides
    orch._micro_stage_sides = _shimmed_sides
    _ev_before = len(orch.journal.read_events())
    try:
        got = fn(path, substrate, failures)
    finally:
        orch._micro_stage_sides = _orig_sides
    return got, orch.journal.read_events()[_ev_before:]


def replay_arms_entry(entry: dict, session_dir: Path) -> dict:
    """THE ARMS REPLAY (S30-28): the terminal arms from their own
    substrate snapshot (the shared writer's record). The arms are
    deterministic (the pystring closer, the boundary glue — zero model
    requests); the re-run is the REAL `_terminal_path_arms`. THE
    CONTRACT: the declined (arm, reason) pairs match as a multiset
    (or the rescue reproduces)."""
    rec = _reconstruct_from_snapshot(
        session_dir, entry["path"], "arms_")
    if rec is None:
        return {"entry": entry["entry_id"],
                "verdict": "missing_material"}
    substrate, failures, snap = rec
    orch = _replay_orch()
    got, new_events = _run_terminal_replay(
        orch, orch._terminal_path_arms, entry["path"], substrate,
        failures, snap.get("micro_stage_sides"))
    observed = sorted(
        f"{e.payload.get('arm')}:{e.payload.get('reason')}"
        for e in new_events
        if e.event_type == "terminal_arms_declined")
    observed_rescued = (got is not None) or any(
        e.event_type == "terminal_path_rescued" for e in new_events)
    recorded = sorted(
        f"{a.get('arm')}:{a.get('reason')}"
        for a in entry["attempts"]
        if a["rung"] == "terminal_arms" and a["outcome"] == "declined")
    recorded_rescued = any(
        a["rung"] == "terminal_arms" and a["outcome"] == "applied"
        for a in entry["attempts"])
    ok = (observed == recorded
          and observed_rescued == recorded_rescued)
    return {"entry": entry["entry_id"],
            "verdict": "reproduced" if ok else "diverged",
            "recorded": recorded, "observed": observed,
            "recorded_rescued": recorded_rescued,
            "observed_rescued": observed_rescued}


def _replay_beam_core(entry_id, path, attempts, substrate, failures,
                     sides):
    """The beam replay on IN-MEMORY materials (S30-28: the beam
    minimizer's engine). The contract is COORDINATE-FREE — the
    terminal outcome (rescued, or declined for the recorded reason);
    the per-rung decline-reason multiset is REPORTED
    (`rung_reasons_match`) but not part of the verdict (the S30-25
    semantics, unchanged by the extraction) — so a windowed fixture
    needs no remap."""
    orch = _replay_orch()
    got, new_events = _run_terminal_replay(
        orch, orch._terminal_beam_rescue, path, substrate, failures,
        sides)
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
    observed_rescued = (got is not None) or any(
        e.event_type in ("terminal_beam_rescued", "beam_assembly_pass")
        for e in beam_events)
    recorded_final = next(
        (a.get("reason") for a in reversed(attempts)
         if a["rung"] == "terminal_beam" and a["outcome"] == "declined"),
        None)
    recorded_rescued = any(
        a["outcome"] == "applied" and a["rung"] in ("terminal_beam",
                                                    "assembly_pass")
        for a in attempts)
    observed_reasons = sorted(
        f"{e.event_type}:{(e.payload.get('reason') or '')}"
        for e in beam_events
        if e.event_type != "terminal_beam_declined")
    recorded_reasons = sorted(
        f"{_rung_event_name(a['rung'], a['outcome'])}:{a.get('reason', '')}"
        for a in attempts
        if a["rung"] in ("seam_delimiter", "mismatch_closer",
                         "string_close", "dup_eradication",
                         "assembly_pass")
        and a["outcome"] == "declined")
    ok = (observed_rescued == recorded_rescued
          and (recorded_rescued or observed_final == recorded_final))
    return {"entry": entry_id,
            "verdict": "reproduced" if ok else "diverged",
            "recorded_final": recorded_final,
            "observed_final": observed_final,
            "recorded_rescued": recorded_rescued,
            "observed_rescued": observed_rescued,
            "rung_reasons_match": (observed_reasons == recorded_reasons),
            "_expected": {"rescued": recorded_rescued,
                          "final_reason": recorded_final}}


def replay_beam_entry(entry: dict, session_dir: Path) -> dict:
    """THE FILE-SCOPED REPLAY (S30-25): the beam family, from the
    SUBSTRATE SNAPSHOT persisted at engagement (S30-28: the verdict
    core is `_replay_beam_core`; this gather feeds it)."""
    rec = _reconstruct_from_snapshot(
        session_dir, entry["path"], "beam_")
    if rec is None:
        return {"entry": entry["entry_id"],
                "verdict": "missing_material"}
    substrate, failures, snap = rec
    return _replay_beam_core(
        entry["entry_id"], entry["path"], entry["attempts"], substrate,
        failures, snap.get("micro_stage_sides"))


def replay_beam_fixture(fixture: dict) -> dict:
    """Standalone replay of a MINIMIZED beam fixture (S30-28): the
    fixture carries its own substrate, failures, sides, and the
    expected outcome — no flight needed. Reconstructs and runs the
    core, comparing against the fixture's embedded expectation."""
    from capybase.conflict_model import (
        CandidateResolution as _CR,
        ConflictSide as _CS,
        ConflictUnit as _CU,
    )
    from capybase.verification import VerificationFailure as _VF
    substrate = []
    for pair in fixture["substrate"]:
        u = _CU(
            session_id="replay", step_index=1, path=fixture["path"],
            language=fixture["language"],
            unit_id=pair.get("unit_id") or (fixture["path"] + ":0"),
            unit_kind="whole_file", marker_span=None,
            base=_CS(label="BASE", text=""),
            current=_CS(label="CURRENT_UPSTREAM_SIDE", text=""),
            replayed=_CS(label="REPLAYED_COMMIT_SIDE", text=""),
            original_worktree_text=fixture["original"])
        c = _CR(
            candidate_id=u.unit_id + ":replayfx", unit_id=u.unit_id,
            model_name="replay", prompt_version="replay",
            resolved_text=pair["candidate_text"])
        substrate.append((u, c))
    failures = [
        _VF(validator=f.get("validator", "") or "syntax",
            severity="error", message=f.get("message", "") or "",
            detail={})
        for f in fixture.get("escalated_failures") or []
        if f.get("message")]
    expected = fixture["expected"]
    orch = _replay_orch()
    got, new_events = _run_terminal_replay(
        orch, orch._terminal_beam_rescue, fixture["path"], substrate,
        failures, fixture.get("micro_stage_sides"))
    obs_rescued = (got is not None) or any(
        e.event_type in ("terminal_beam_rescued", "beam_assembly_pass")
        for e in new_events)
    obs_final = next(
        (e.payload.get("reason") for e in reversed(new_events)
         if e.event_type == "terminal_beam_declined"), None)
    ok = (obs_rescued == expected.get("rescued")
          and (expected.get("rescued")
               or obs_final == expected.get("final_reason")))
    return {"verdict": "reproduced" if ok else "diverged",
            "observed_rescued": obs_rescued,
            "observed_final": obs_final}


def minimize_beam_entry(entry: dict, session_dir: Path) -> dict:
    """THE BEAM MINIMIZER (S30-28): window the original and every
    WHOLE-FILE substrate candidate at the same [lo, hi]; K ASCENDING
    from the defect-guided floor (the recorded assembly-gate failure
    heads' own `line N:` — the gate's authoritative defect lines; the
    negative verdicts are coordinate-free, so advisory lines from
    other rungs would only over-widen). The contract is
    coordinate-free — no remap. The fixture embeds its expectation
    (rescued / final reason) and replays standalone via
    `replay_beam_fixture`. Marker-span substrates decline honestly
    (their windows would need span remaps — not built)."""
    rec = _reconstruct_from_snapshot(
        session_dir, entry["path"], "beam_")
    if rec is None:
        return {"entry": entry["entry_id"],
                "verdict": "missing_material"}
    substrate, failures, snap = rec
    if any(u.marker_span for u, _c in substrate):
        return {"entry": entry["entry_id"],
                "verdict": "not_minimizable",
                "why": "marker_span substrate needs span remaps"}
    base = _replay_beam_core(
        entry["entry_id"], entry["path"], entry["attempts"], substrate,
        failures, snap.get("micro_stage_sides"))
    if base["verdict"] != "reproduced":
        return {"entry": entry["entry_id"],
                "verdict": "not_reproducing",
                "replay": base["verdict"]}

    import re as _re_bm
    lines = substrate[0][0].original_worktree_text.split("\n")
    defect = set()
    for a in entry["attempts"]:
        if a["rung"] == "assembly_pass" and a.get("failures"):
            for _v, msg in a["failures"]:
                m = _re_bm.search(r"line (\d+)", str(msg))
                if m:
                    defect.add(int(m.group(1)) - 1)
    if not defect:
        return {"entry": entry["entry_id"],
                "verdict": "not_minimizable",
                "why": "no_defect_lines_in_record"}
    anchor = (min(defect) + max(defect)) // 2
    half = max(max(defect) - anchor, anchor - min(defect))
    for k in range(half, half + 24):
        lo = max(0, anchor - k)
        hi = min(len(lines) - 1, anchor + k)
        def _w(text):
            # window UNCONDITIONALLY: slicing clamps hi per text; the
            # old `else text` branch left a SHORTER candidate unwindowed
            # while the original was cut — an asymmetric assembly
            # (S30-28b).
            return "\n".join(text.split("\n")[lo:hi + 1])
        new_substrate = [
            (u, c.model_copy(update={"resolved_text": _w(
                c.resolved_text or "")}))
            for u, c in substrate]
        new_original = "\n".join(lines[lo:hi + 1])
        new_substrate = [
            (u.model_copy(update={"original_worktree_text": new_original}),
             c) for u, c in new_substrate]
        v = _replay_beam_core(
            entry["entry_id"], entry["path"], entry["attempts"],
            new_substrate, failures, snap.get("micro_stage_sides"))
        if v["verdict"] == "reproduced":
            fixture = {
                "path": entry["path"],
                "language": substrate[0][0].language,
                "original": new_original,
                "substrate": [
                    {"unit_id": u.unit_id,
                     "candidate_text": c.resolved_text}
                    for u, c in new_substrate],
                "escalated_failures": [
                    {"validator": getattr(f, "validator", ""),
                     "message": getattr(f, "message", "")}
                    for f in failures],
                "micro_stage_sides": snap.get("micro_stage_sides"),
                "expected": v["_expected"],
            }
            standalone = replay_beam_fixture(fixture)
            return {
                "entry": entry["entry_id"], "verdict": "minimized",
                "window_k": k,
                "original_lines": len(lines),
                "fixture_lines": new_original.count("\n") + 1,
                "standalone": standalone["verdict"],
                "fixture": fixture}
    return {"entry": entry["entry_id"], "verdict": "not_minimizable",
            "why": "no_window_reproduced"}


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
    ap.add_argument("--minimize", action="store_true",
                    help="run THE MINIMIZER over the unit-variant "
                         "entries (self-contained fixtures; the replay "
                         "engine decides when a window stops "
                         "reproducing)")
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
    if args.minimize:
        mins = []
        for e in entries:
            sd = sessions_by_key.get((e["case_id"], e["session"]))
            if sd is None:
                continue
            is_uv = any(a["rung"] == "unit_variant"
                        for a in e["attempts"])
            is_beam = any(a["rung"] in ("terminal_beam", "assembly_pass")
                          for a in e["attempts"])
            if not (is_uv or is_beam):
                continue
            try:
                if is_beam and not is_uv:
                    m = minimize_beam_entry(e, sd)
                else:
                    m = minimize_uv_entry(e, sd)
            except Exception as exc:  # noqa: BLE001
                m = {"entry": e["entry_id"],
                     "verdict": "minimize_error",
                     "error": f"{type(exc).__name__}: {exc}"[:160]}
            if m.get("verdict") == "minimized":
                e["minimized_fixture"] = m["fixture"]
            mins.append(m)
        by_v = {}
        for m in mins:
            by_v[m["verdict"]] = by_v.get(m["verdict"], 0) + 1
        print(f"minimizer: {len(mins)} entries -> "
              + " ".join(f"{k}={v}" for k, v in sorted(by_v.items())))
        for m in mins:
            if m["verdict"] == "minimized":
                print(f"   {m['entry'][:64]}: window_k={m['window_k']} "
                      f"{m['original_lines']} -> {m['fixture_lines']} lines")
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
