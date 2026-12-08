#!/usr/bin/env python3
"""The attribution funnel (S30-4c) — offline journal mining, zero side
effects.

For each flight session, reconstruct WHERE a gate-failed case stopped in
the repair funnel:

    detected -> localized -> deterministic repair attempted
            -> model repair attempted -> full gate (re-gate)

capturing what the registration demanded: root counts before/after each
repair, the exact decline reason per rung, cluster size, and whether the
candidate actually changed (otherwise "model attempted -> gate failed"
cannot distinguish progress from noise).

Reads only journal.jsonl files (tolerant: missing events degrade to
nulls, never raise). No git, no models, no compilers — the offline-
replay doctrine. Usage:

    python scripts/attribution_funnel.py FLIGHTS_DIR/CASE_ID [more...]
        [--results results.json] [--json]

FLIGHTS_DIR/CASE_ID is a flight directory containing one or more session
subdirs (the newest session wins; --all-sessions fans out). With
--results, the case's verdict/similarity/escalation reason joins onto
the funnel.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

#: Event types that mark funnel stages. Tolerant reads: anything absent
#: from a journal simply reports as not-reached. The terminal-rescue
#: family (arms/beam/rungs) is first-class since S30-12: a beam
#: conversion is a DETERMINISTIC-RESCUE attribution — neither model
#: variance nor drift — and the paired comparison must split it.
#: RR43-49: a RESULT-pattern event name (the vocabulary pin's own
#: classes) — an unknown name matching this stages into the quarantine
#: bucket instead of vanishing.
_RESULT_NAME_RE = re.compile(
    r"_(?:applied|declined|rescued|engaged|injected|retargeted|"
    r"succeeded|error|failed_revalidation|revalidation_error)$")


_FUNNEL_EVENTS = {
    "tests_started", "tests_finished", "compiler_authority_override",
    "causal_validation", "causal_authority_override", "causal_gate_continue",
    "micro_cegis_started", "micro_cegis_declined",
    # RR31-18: the zero-budget escape's proof-class decline — a
    # funnel-visible result event (the census's every-outcome law)
    "zero_budget_escape_declined",
    "micro_cegis_stage_rollback",
    "repair_clusters", "causal_repair_coalesced",
    "causal_repair_fillin", "causal_repair_model_rung",
    "causal_repair_model_declined", "causal_repair_round",
    "causal_repair_progress", "causal_repair_stalled",
    "causal_repair_rolled_back", "causal_repair_declined",
    "causal_repair_deferred", "same_signature_stop", "stop_decision",
    "gate_infra_abstain",
    "terminal_arms_engaged", "terminal_arms_declined", "terminal_arm_applied",
    "terminal_path_rescued",
    "terminal_beam_engaged", "terminal_beam_rescued", "terminal_beam_declined",
    "terminal_beam_error",
    "side_pick_applied", "mismatch_closer_applied", "mismatch_closer_declined",
    "mismatch_closer_retargeted",
    "hunk_substitution_applied", "hunk_substitution_declined",
    "unit_variant_injected", "unit_variant_freeze_declined",
    "beam_fallthrough_round",
    "string_close_applied", "string_close_declined",
    "seam_delimiter_applied", "seam_delimiter_declined",
    "beam_assembly_pass", "beam_assembly_gate_declined",
    "typed_plan_engaged", "typed_plan_applied", "typed_plan_declined",
    "dup_eradication_declined",
    "whole_file_fragment_declined",
    "triple_quote_applied", "triple_quote_declined",
    "rename_rung_applied", "rename_rung_declined",
    "expected_token_applied", "exptok_declined",
    "indblock_declined", "indented_block_applied",
    "paren_closer_applied", "parenclose_declined",
    "tree_absent_deletion_applied", "symbol_inject_applied",
    "signature_injection_applied", "signature_injection_declined",
    "exact_reuse_applied", "micro_cegis_succeeded",
    "causal_repair_succeeded", "causal_repair_error",
    "causal_repair_model_error", "repair_rung_error",
    "gate_pass_cache_rescued", "gate_pass_cache_declined",
    # the intent-coverage restoration as a candidate: the unit
    # validation's refusal of a restored text, and the model's answer
    # declined when it is given its turn at a failed gate — the generic
    # rung capture carries each with its reason
    "intent_coverage_repair_declined",  # a restored text the unit
    # validation refused (orchestrator._try_intent_coverage_repair)
    "restoration_reverted",  # written while the whole-file gate handed
    # the answers straight back; no emitter since
    "answer_line_declined",  # the answers' turn at a failed gate
    # (orchestrator._try_answer_line): every decline is journaled with
    # its stage and reason; the landing shows as answer_line_landed
}


def _load_journal(session_dir: Path) -> list[dict]:
    events = []
    jp = session_dir / "journal.jsonl"
    if not jp.exists():
        return events
    # RR41-29 (RF-862): the shared physical-line reader
    from capybase.journal import journal_lines
    for line in (journal_lines(jp) or []):
        try:
            d = json.loads(line)
        except json.JSONDecodeError:
            continue  # tolerant: a torn tail line never aborts the funnel
        # RR45-03 (RF-916, the JSON-lines shape sweep): a VALID-JSON
        # NON-object line (null, 42 — proc-macro/build-script prints)
        # parsed fine and the sort's e.get raised AttributeError — one
        # hostile line killed the whole funnel CLI sweep. Counted-skip,
        # the canonical reader's law (RF-911/RR44-14's).
        if not isinstance(d, dict):
            continue
        events.append(d)
    return sorted(events, key=lambda e: e.get("seq", 0))


def _payload(e: dict) -> dict:
    return e.get("payload") or {}


def build_funnel(case_id: str, events: list[dict]) -> dict:
    """One session's funnel as a plain dict (JSON-stable)."""
    fun = {
        "case_id": case_id,
        "events": len(events),
        "gate_failures": [],
        "infra_abstentions": [],
        "deterministic_repair": None,
        "clusters": [],
        "model_repair": {
            "rungs": [], "declines": [], "deferrals": {},
            "rounds": [], "regate": None, "progress": None,
            "stalled": False, "rolled_back_files": [],
        },
        "terminal_rescue": {
            "arms_declined": [], "rescued_by": "",
            "rungs_applied": [], "rungs_declined": [],
            "retargets": [], "assembly_pass": False,
        },
        "unit_variants": {"injected": [], "freeze_declined": []},
        "typed_plan": {"engaged": [], "applied": [], "declined": []},
        "rung_events": [],
        # RR43-49: the NAMED quarantine — an event whose name carries
        # a result pattern but is unknown to the vocabulary (an
        # alias-forwarded decline, an f-string-derived rung name, a
        # new mechanism) stages HERE instead of silently unstaged (the
        # funnel went blind to new mechanisms' events three times).
        "quarantine": [],
        "candidate_changed": False,
        "terminal_stage": "",
        "terminal_reason": "",
        "repaired": False,
    }
    last_regate_seq = -1
    for e in events:
        # RR44-12: a non-string event_type (None/int — torn or
        # hand-written journals) coerces to the unknown string; the
        # old code fell through, RR43-49's bucket raised TypeError.
        et = e.get("event_type", "")
        if not isinstance(et, str):
            et = str(et)
        p = _payload(e)
        seq = e.get("seq", 0)
        if et == "tests_finished":
            gf = {
                "seq": seq,
                "passed": bool(p.get("passed")),
                "build_gate": bool(p.get("build_gate")),
                "verdict": p.get("verdict"),
                # RR41-34: intake caps are banned — the full list
                # rides the row (the renderer caps); the old 5-entry
                # slice made legacy_attr=N unrecoverable beyond 5
                "legacy_attributed": (p.get("attributed_merge_errors")
                                      or []),
            }
            fun["gate_failures"].append(gf)
            if gf["passed"]:
                # the last PASSING gate's seq — the repair-success marker
                # (a pass after the last repair round = the funnel closed)
                last_regate_seq = seq
        elif et == "causal_validation":
            if fun["gate_failures"]:
                fun["gate_failures"][-1]["causal"] = {
                    "interpretation": p.get("causal_interpretation"),
                    "candidate_diagnostics": (p.get("candidate") or {}).get(
                        "diagnostics"),
                    "baseline_diagnostics": (p.get("baseline") or {}).get(
                        "diagnostics"),
                    "new": p.get("new"), "root_new": p.get("root_new"),
                    "families": p.get("families"),
                    "confirmation_run": bool(p.get("confirmation_run")),
                }
        elif et == "causal_authority_override":
            if fun["gate_failures"]:
                fun["gate_failures"][-1]["authority_override"] = True
                # RR41-34 (RF-867): the full list — intake caps are banned
                fun["gate_failures"][-1]["new_diagnostics"] = (
                    p.get("new_diagnostics") or [])
        elif et == "gate_infra_abstain":
            fun["infra_abstentions"].append({
                "seq": seq, "site": p.get("site"),
                "signature": p.get("signature")})
        elif et == "terminal_arms_declined":
            fun["terminal_rescue"]["arms_declined"].append({
                "arm": p.get("arm"), "reason": (p.get("reason") or "")[:80]})
        elif et == "terminal_path_rescued":
            fun["terminal_rescue"]["rescued_by"] = "arms"
        elif et == "beam_assembly_gate_declined":
            # S30-21: the beyond-syntax rejection of a parsing assembly
            # — the failure heads carry (the rungs' declines say nothing
            # about the gate's own bar).
            fun["terminal_rescue"]["rungs_declined"].append({
                "rung": "assembly_pass_gate",
                "reason": "; ".join(
                    f"{v}:{m[:40]}" for v, m in (p.get("failures") or [])
                )[:80] or "gate_rejects"})
        elif et == "beam_assembly_pass":
            # S30-20: the assembly-pass rescue — the substrate itself
            # passed the gate (skeleton-noise per-unit failures); the
            # caller still emits terminal_beam_rescued, so rescued_by
            # stays "beam" — this records WHICH beam path rescued.
            fun["terminal_rescue"]["assembly_pass"] = True
        elif et == "terminal_beam_rescued":
            fun["terminal_rescue"]["rescued_by"] = "beam"
        elif et in ("side_pick_applied", "mismatch_closer_applied",
                    "hunk_substitution_applied"):
            fun["terminal_rescue"]["rungs_applied"].append(et)
        elif et in ("mismatch_closer_declined", "hunk_substitution_declined"):
            fun["terminal_rescue"]["rungs_declined"].append({
                "rung": et.replace("_declined", ""),
                "reason": (p.get("reason")
                           or ("gate_still_fails" if p.get("gate_still_fails")
                               else ""))[:80]})
        elif et == "unit_variant_injected":
            fun["unit_variants"]["injected"].append({
                "provenance": p.get("provenance"),
                "candidate_id": p.get("candidate_id")})
        elif et == "unit_variant_freeze_declined":
            fun["unit_variants"]["freeze_declined"].append({
                "family": p.get("family"),
                "changed_lines": p.get("changed_lines"),
                "region": p.get("region")})
        elif et == "typed_plan_engaged":
            fun["typed_plan"]["engaged"].append({
                "family": p.get("family"),
                "own_line": p.get("own_line"),
                "retry_count": p.get("retry_count")})
        elif et == "typed_plan_applied":
            fun["typed_plan"]["applied"].append({
                "candidate_id": p.get("candidate_id"),
                "family": p.get("family")})
        elif et == "typed_plan_declined":
            fun["typed_plan"]["declined"].append({
                "reason": (p.get("reason") or "")[:60]})
        elif et == "mismatch_closer_retargeted":
            # S30-14: the diagnostic's line number belonged to a
            # different buffer — the repair acted on the scan's line.
            fun["terminal_rescue"]["retargets"].append({
                "from_line": p.get("from_line"),
                "to_line": p.get("to_line")})
        elif et == "terminal_beam_declined":
            fun["terminal_rescue"]["rungs_declined"].append({
                "rung": "beam", "reason": (p.get("reason") or "")[:80]})
        elif et == "micro_cegis_started":
            fun["deterministic_repair"] = {
                "attempted": True,
                "errors": (p.get("errors") or []),
                "stage1_repaired": None, "stage2_patched": None,
                "declined": False}
        elif et == "micro_cegis_declined":
            if fun["deterministic_repair"] is None:
                fun["deterministic_repair"] = {"attempted": True}
            fun["deterministic_repair"].update({
                "stage1_repaired": bool(p.get("stage1_repaired")),
                "stage2_patched": bool(p.get("stage2_patched")),
                "declined": not (p.get("stage1_repaired")
                                 or p.get("stage2_patched"))})
        elif et == "micro_cegis_stage_rollback":
            # RR-F-04: a stage's un-shipped edits were rolled back (the
            # pre-seam tree restored before the next stage / the decline)
            # — the observable trace of the seam's tree-integrity fix.
            if fun["deterministic_repair"] is None:
                fun["deterministic_repair"] = {"attempted": True}
            _dr = fun["deterministic_repair"]
            _dr["rollbacks"] = _dr.get("rollbacks", 0) + 1
            _dr["rollback_paths"] = len(p.get("paths") or [])
        elif et == "repair_clusters":
            fun["clusters"].append({
                "seq": seq, "roots": p.get("roots"), "files": p.get("files"),
                "edits": p.get("edits"), "symbols": p.get("symbols"),
                "coalesced": bool(p.get("coalesced"))})
        elif et == "causal_repair_model_rung":
            fun["model_repair"]["rungs"].append({
                "seq": seq, "rung": p.get("rung"), "name": p.get("name"),
                "accepted": bool(p.get("accepted")),
                "operations": p.get("operations")})
        elif et == "causal_repair_model_declined":
            fun["model_repair"]["declines"].append({
                "seq": seq, "rung": p.get("rung"),
                "reason": (p.get("reason") or "")[:160]})
        elif et == "causal_repair_deferred":
            reason = (p.get("reason") or "")[:80]
            fun["model_repair"]["deferrals"][reason] = (
                fun["model_repair"]["deferrals"].get(reason, 0) + 1)
        elif et == "causal_repair_round":
            apps = p.get("applications") or []
            fun["model_repair"]["rounds"].append({
                "seq": seq, "round": p.get("round"),
                "plan_id": p.get("plan_id"), "origin": p.get("origin"),
                "expected_effect": (p.get("expected_effect") or "")[:160],
                # RR41-34 (the review pass): this fourth intake cap
                # survived the sweep — the full list rides the row
                "applications": [
                    {"file": a.get("file"),
                     "mechanism": a.get("mechanism")} for a in apps]})
            if apps:
                fun["candidate_changed"] = True
        elif et == "causal_repair_progress":
            fun["model_repair"]["progress"] = p.get("progress")
        elif et == "causal_repair_stalled":
            fun["model_repair"]["stalled"] = True
        elif et == "causal_repair_rolled_back":
            fun["model_repair"]["rolled_back_files"] = p.get("touched") or []
        elif et in ("causal_repair_declined", "same_signature_stop",
                    "stop_decision"):
            if not fun["terminal_reason"]:
                fun["terminal_reason"] = (
                    f"{et}: " + json.dumps(p)[:160])
        else:
            # S30-17b: the GENERIC rung capture — any vocabulary member
            # not specially handled above still shows (the funnel never
            # again goes blind to a repair attempt it knows by name).
            if et in _FUNNEL_EVENTS:
                fun["rung_events"].append(
                    {"event": et,
                     "head": (p.get("reason") or p.get("line")
                              or p.get("cmd") or "")})
            elif _RESULT_NAME_RE.search(et):
                # RR43-49: the quarantine bucket — visible (the census
                # reads it as "the vocabulary owes a ruling on this
                # name"), never a silent drop.
                # RR44-12 (RF-867/887's law): DEDUP+COUNT, not a bare
                # cap — 40 foo_declined events filled the 32-slot list
                # and the 41st DISTINCT name (bar_rescued) never landed:
                # cap-without-flag, the exact disease the bucket was
                # built to catch. Distinct names carry first-seen seq
                # and a count.
                for q in fun["quarantine"]:
                    if q["event"] == et:
                        q["n"] += 1
                        break
                else:
                    fun["quarantine"].append(
                        {"event": et, "seq": seq, "n": 1})
        # a re-gate is any tests_finished AFTER a repair round began
        if (et == "tests_finished" and fun["model_repair"]["rounds"]
                and not p.get("passed")):
            fun["model_repair"]["regate"] = {
                "seq": seq, "passed": False,
                "attributed_n": len(p.get("attributed_merge_errors") or [])}

    # A passing gate AFTER the last repair round closed the funnel —
    # model_repair_applied alone would read a success as an ambiguity.
    if (fun["model_repair"]["rounds"] and last_regate_seq >= 0
            and last_regate_seq > fun["model_repair"]["rounds"][-1]["seq"]):
        fun["repaired"] = True
    _derive_terminal_stage(fun)
    return fun


def _derive_terminal_stage(fun: dict) -> None:
    """The coarse stop stage, derived only from recorded evidence."""
    # The terminal rescue outranks everything: a rescued case often has
    # NO gate failure at all, and the no_gate_failure early-return would
    # otherwise swallow the beam/arms attribution.
    if fun["terminal_rescue"]["rescued_by"]:
        # A DETERMINISTIC-RESCUE attribution, split from model variance.
        fun["terminal_stage"] = (
            f"terminal_{fun['terminal_rescue']['rescued_by']}_rescued")
        return
    failures = [g for g in fun["gate_failures"] if not g["passed"]]
    if not failures:
        fun["terminal_stage"] = "no_gate_failure"
        return
    mr = fun["model_repair"]
    if fun.get("repaired"):
        fun["terminal_stage"] = "model_repair_succeeded"
        return
    if not mr["rungs"] and not mr["declines"] and not mr["rounds"]:
        det = fun["deterministic_repair"] or {}
        if det.get("attempted"):
            fun["terminal_stage"] = "deterministic_repair_only"
        else:
            fun["terminal_stage"] = "gate_detected_only"
        return
    if mr["rounds"]:
        if mr["stalled"] or mr["rolled_back_files"]:
            fun["terminal_stage"] = "model_repair_regressed_or_stalled"
            return
        if mr["regate"] is not None:
            fun["terminal_stage"] = "model_repair_regate_failed"
            return
        fun["terminal_stage"] = "model_repair_applied"
        return
    if mr["deferrals"]:
        fun["terminal_stage"] = "model_plan_scope_declined"
        return
    unparseable = [d for d in mr["declines"]
                   if "unparseable" in (d["reason"] or "").lower()
                   or "out-of-vocabulary" in (d["reason"] or "").lower()]
    if unparseable and len(unparseable) == len(mr["declines"]):
        fun["terminal_stage"] = "model_plan_unparseable"
        return
    fun["terminal_stage"] = "model_plan_declined"


def _row_lookup(results_path: Path) -> dict:
    rows = {}
    try:
        for r in json.loads(results_path.read_text()):
            cid = r.get("case_id") or r.get("id") or ""
            rows[cid] = r
    except Exception as exc:  # noqa: BLE001 — the join is best-effort
        print(f"attribution_funnel: results join failed: {exc}",
              file=sys.stderr)
    return rows


def _render(fun: dict, row: dict | None) -> str:
    out = [f"== {fun['case_id']} ({fun['events']} journal events)"]
    if row:
        out.append(f"   verdict={row.get('verdict')} "
                   f"sim={row.get('matches_oracle')} "
                   f"reason={(row.get('reason') or '')[:100]}")
    for g in fun["gate_failures"]:
        if g["passed"]:
            continue
        cv = g.get("causal") or {}
        out.append(
            f"   [detect @{g['seq']}] legacy_attr={len(g['legacy_attributed'])}"
            + (f" causal={cv.get('interpretation')}"
               f" (new={cv.get('new')} root_new={cv.get('root_new')})"
               if cv else "")
            + (" +AUTHORITY" if g.get("authority_override") else ""))
        for a in g["legacy_attributed"][:1]:
            out.append(f"      first: {a[:120]}")
    for ia in fun["infra_abstentions"]:
        out.append(f"   [infra-abstain @{ia['seq']}] {ia['site']}: "
                   f"{ia['signature']}")
    det = fun["deterministic_repair"]
    if det:
        out.append(f"   [deterministic] attempted={det.get('attempted')} "
                   f"stage1={det.get('stage1_repaired')} "
                   f"stage2={det.get('stage2_patched')} "
                   f"declined={det.get('declined')}")
    tr = fun["terminal_rescue"]
    if (tr["arms_declined"] or tr["rungs_applied"] or tr["rungs_declined"]
            or tr["retargets"] or tr["assembly_pass"]):
        arms = ", ".join(f"{a['arm']}:{a['reason']}"
                         for a in tr["arms_declined"][:3])
        out.append(f"   [terminal-rescue] arms_declined=[{arms}] "
                   f"rungs_applied={tr['rungs_applied'] or '-'}"
                   + (" assembly_pass=1" if tr["assembly_pass"] else ""))
        for rt in tr["retargets"][:2]:
            out.append(f"      retarget {rt['from_line']} -> {rt['to_line']}")
        for rd in tr["rungs_declined"][:3]:
            out.append(f"      rung {rd['rung']}: {rd['reason']}")
    for c in fun["clusters"][:3]:
        out.append(f"   [cluster @{c['seq']}] roots={c['roots']} "
                   f"files={c['files']} edits={c['edits']} "
                   f"symbols={c['symbols']} coalesced={c['coalesced']}")
    if fun["rung_events"]:
        heads = ", ".join(f"{r['event']}:{r['head']}" for r in
                          fun["rung_events"][:4])
        out.append(f"   [rung-events] {heads}"
                   + (" ..." if len(fun["rung_events"]) > 4 else ""))
    uv = fun["unit_variants"]
    if uv["injected"] or uv["freeze_declined"]:
        out.append(f"   [unit-variants] injected={len(uv['injected'])} "
                   f"freeze_declined={len(uv['freeze_declined'])}")
        for inj in uv["injected"][:2]:
            out.append(f"      injected: {inj['provenance']} "
                       f"({inj['candidate_id']})")
    tp = fun["typed_plan"]
    if tp["engaged"] or tp["applied"] or tp["declined"]:
        out.append(f"   [typed-plan] engaged={len(tp['engaged'])} "
                   f"applied={len(tp['applied'])} "
                   f"declined={len(tp['declined'])}")
        for en in tp["engaged"][:2]:
            out.append(f"      engaged: {en['family']} "
                       f"own_line={en['own_line']}")
        for de in tp["declined"][:3]:
            out.append(f"      declined: {de['reason']}")
    mr = fun["model_repair"]
    accepted = [r for r in mr["rungs"] if r["accepted"]]
    out.append(f"   [model] rungs_tried={len(mr['rungs'])} "
               f"accepted={len(accepted)} declines={len(mr['declines'])} "
               f"rounds={len(mr['rounds'])}")
    for d in mr["declines"][:4]:
        out.append(f"      decline r{d['rung']}: {d['reason'][:110]}")
    for reason, n in sorted(mr["deferrals"].items(),
                            key=lambda kv: -kv[1])[:3]:
        out.append(f"      deferred x{n}: {reason}")
    for r in mr["rounds"]:
        files = sorted({a["file"] for a in r["applications"]
                        if a.get("file")})
        out.append(f"   [round {r['round']}] {r['origin']} "
                   f"{r['plan_id']} -> {files} "
                   f"(expect: {r['expected_effect'][:80]})")
    if mr["regate"]:
        out.append(f"   [re-gate @{mr['regate']['seq']}] still failing "
                   f"(attr={mr['regate']['attributed_n']})")
    if mr["progress"]:
        out.append(f"   [progress] {mr['progress']}")
    if mr["stalled"] or mr["rolled_back_files"]:
        out.append(f"   [stall] stalled={mr['stalled']} "
                   f"rolled_back={mr['rolled_back_files']}")
    if fun["quarantine"]:
        out.append("   [quarantine] " + ", ".join(
            f"{q['event']}x{q['n']}" for q in fun["quarantine"]))
    out.append(f"   candidate_changed={fun['candidate_changed']}")
    out.append(f"   TERMINAL: {fun['terminal_stage']}"
               + (f" — {fun['terminal_reason'][:120]}"
                  if fun["terminal_reason"] else ""))
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("case_dirs", nargs="+",
                    help="flight case dirs (each containing session subdir(s))")
    ap.add_argument("--results", type=Path, default=None,
                    help="results.json to join verdict/sim/reason")
    ap.add_argument("--json", action="store_true",
                    help="emit the raw funnel dicts as JSON")
    ap.add_argument("--all-sessions", action="store_true",
                    help="fan out over every session (default: newest)")
    args = ap.parse_args(argv)

    rows = _row_lookup(args.results) if args.results else {}
    funnels = []
    for cd in args.case_dirs:
        case_dir = Path(cd)
        if not case_dir.is_dir():
            print(f"attribution_funnel: not a dir: {case_dir}",
                  file=sys.stderr)
            continue
        sessions = sorted(
            (d for d in case_dir.iterdir() if d.is_dir()
             and (d / "journal.jsonl").exists()),
            key=lambda d: d.stat().st_mtime)
        if not sessions:
            print(f"attribution_funnel: no journal under {case_dir}",
                  file=sys.stderr)
            continue
        picked = sessions if args.all_sessions else sessions[-1:]
        for s in picked:
            fun = build_funnel(case_dir.name, _load_journal(s))
            funnels.append(fun)
    if args.json:
        print(json.dumps(funnels, indent=1))
        return 0
    for fun in funnels:
        print(_render(fun, rows.get(fun["case_id"])))
        print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
