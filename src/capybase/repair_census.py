"""CX4 (S29-313e): the durable REPAIR CENSUS — the Gate B/C analyses
as a COMMAND, not an ad-hoc script per measurement round.

Reads session journals (one path, several, or a directory tree to
rglob), counts the causal-repair funnel end to end — diagnostics to
clusters to rounds to outcomes to experience to the promoted-registry
loop — and renders the headline metrics. The harvest's post-run
analysis runs this over the flights tree; a single session's journal
works the same way.

Tolerant by design: a corrupt line skips, a missing path is the empty
census (never an error — the census runs over PARTIAL states too).
"""

from __future__ import annotations

from pathlib import Path
from typing import Iterable


def _journal_files(paths: Iterable[Path | str]) -> list[Path]:
    """Expand inputs (a single path, several, or directories) into the
    EXISTING journal set, deterministic order — a missing path
    contributes nothing (the empty census, never an error)."""
    if isinstance(paths, (str, Path)):
        paths = [paths]
    out: list[Path] = []
    for raw in paths:
        p = Path(raw)
        if p.is_dir():
            out.extend(sorted(p.rglob("journal.jsonl")))
        elif p.is_file():
            out.append(p)
    seen: set[Path] = set()
    unique: list[Path] = []
    for p in out:
        r = p.resolve()
        if r in seen:
            continue
        seen.add(r)
        unique.append(p)
    return unique


def iter_events(paths: Iterable[Path | str]):
    """Every journal event as (session_id, event_type, payload) —
    the CANONICAL tolerant reader's projection (EF-M: one parser,
    journal.iter_journal_events; a second tolerant parser is a
    defect)."""
    from capybase.journal import iter_journal_events

    for journal in _journal_files(paths):
        yield from iter_journal_events(journal)


def _bucket(reason: str) -> str:
    """A decline reason's bucket: the first clause, trimmed — the
    census stays readable without losing the classes."""
    return (reason or "?").split("(")[0].strip()[:48] or "?"


def _inc(table: dict, key, amount: int = 1) -> None:
    table[str(key)] = table.get(str(key), 0) + amount




def _safe_int(val, default: int = 0) -> int:
    """RR25-19: a corrupt payload field skips, never crashes —
    the module's own tolerance contract ('a corrupt line
    skips'). _safe_int(p.get(...)) raised ValueError/TypeError on
    non-numeric garbage.
    RR41-13 (RF-848): the wall is TYPE and DOMAIN — a NEGATIVE
    count is a torn write (no producer emits one) and reads as the
    default, never a net-negative sum ('roots covered -5') or an
    affirmative gate (negative in, affirmative out was the
    disease)."""
    if isinstance(val, bool) or val is None:
        return default
    try:
        n = int(val)
    except (TypeError, ValueError, OverflowError):
        # the review pass: int(inf) raises OverflowError — a torn
        # journal's bare Infinity (json.loads accepts it) crashed the
        # whole sweep out of the wall that claims "never crashes"
        return default
    if n != n:                       # NaN — int(nan) is fine but the
        return default               # value is not a measurement
    return n if n >= 0 else default

def census(paths: Iterable[Path | str]) -> dict:
    """The full repair census over the journals — the funnel, the
    mechanism histograms, the registry loop, and the headline
    metrics. JSON-ready (the report is the machine surface; render()
    is the human one)."""
    # RR16-62: materialize ONCE (a single path keeps its scalar
    # shape) — _journal_files consumed the iterable on the first
    # pass and iter_events' second pass saw an exhausted generator:
    # a valid journal tree census'd to zero events.
    path_list = [paths] if isinstance(paths, (str, Path)) \
        else tuple(paths)
    journals = _journal_files(path_list)
    sessions: set[str] = set()
    events = 0
    funnel = {
        "regressions_detected": {"events": 0, "roots": 0},
        "diagnostic_families": {"events": 0, "families": 0},
        "repair_clusters": {"events": 0, "roots": 0, "coalesced": 0,
                            "files": 0, "edits": 0, "symbols": 0},
        "rounds": {"events": 0, "by_origin": {}, "applications": 0},
        "authority_mechanisms": {},
        "declines": {"obligation_guard": 0, "deferred": 0,
                     "declined": 0, "by_reason": {},
                     "plan_rejected": 0, "stalled": 0,
                     "model_declined": 0, "rung_error": 0,
                     "rolled_back": 0, "errors": 0},
        "outcomes": {"succeeded": 0, "rounds_histogram": {},
                     "third_round_granted": 0},
        "lineage": {"eliminated": 0, "unmasked": 0, "persistent": 0,
                    "unrelated_new": 0},
        "obligations": {"preserved": 0, "regressed": 0},
        "experience": {"recorded": 0, "failed": 0},
        "registry": {"loads": 0, "entries_last": 0, "load_errors": 0,
                     "stages": 0, "hypotheses": 0, "applied": 0,
                     "applied_by_mechanism": {}, "sites": 0,
                     "authoritative_applications": 0,
                     "promotions": 0, "records_mined": 0,
                     "candidates": 0, "promoted": 0,
                     "promotions_declined": 0,
                     "promotion_errors": 0},
        "model": {"rungs": {}, "freeform_rungs": 0, "fillins": 0,
                  "errors": 0, "declines": 0,
                  "prompt_chars_max": 0},
    }
    rounds_sessions: set[str] = set()
    succeeded_sessions: set[str] = set()
    for session_id, et, p in iter_events(path_list):
        events += 1
        if session_id:
            sessions.add(session_id)
        if not isinstance(p, dict):
            continue
        if et == "regressions_detected":
            funnel["regressions_detected"]["events"] += 1
            funnel["regressions_detected"]["roots"] += \
                _safe_int(p.get("roots"))
        elif et == "diagnostic_families":
            funnel["diagnostic_families"]["events"] += 1
            funnel["diagnostic_families"]["families"] += \
                _safe_int(p.get("count"))
        elif et == "repair_clusters":
            c = funnel["repair_clusters"]
            c["events"] += 1
            c["roots"] += _safe_int(p.get("roots"))
            c["files"] += _safe_int(p.get("files"))
            c["edits"] += _safe_int(p.get("edits"))
            c["symbols"] += _safe_int(p.get("symbols"))
            # RR41-13: the truthiness gates route through the wall —
            # a torn negative int is truthy in Python and counted as
            # coalesced/granted; the fields are BOOLS in production
            # (is True), and nothing else fires
            if p.get("coalesced") is True:
                c["coalesced"] += 1
        elif et == "causal_repair_round":
            r = funnel["rounds"]
            r["events"] += 1
            _inc(r["by_origin"], p.get("origin") or "?")
            _apps = p.get("applications")
            r["applications"] += (
                len(_apps) if isinstance(_apps, list) else 0)
            if session_id:
                rounds_sessions.add(session_id)
        elif et == "repair_authority":
            _ops = p.get("operations")
            for op in (_ops if isinstance(_ops, list) else []):
                if not isinstance(op, dict):
                    continue
                _inc(funnel["authority_mechanisms"],
                     op.get("mechanism") or "?")
                # the registry repair rides the RULE's mechanism (the
                # loop reinforces), so the registry provenance is the
                # evidence marker — this is the AUTHORITY-level count
                # (registry_rule_applied is the proposal-level one)
                if any(str(e).startswith("promoted registry rule")
                       for e in (op.get("evidence") or [])):
                    funnel["registry"]["authoritative_applications"] \
                        += 1
        elif et == "causal_repair_obligation_guard":
            funnel["declines"]["obligation_guard"] += 1
        elif et == "causal_repair_deferred":
            funnel["declines"]["deferred"] += 1
        elif et == "causal_repair_declined":
            funnel["declines"]["declined"] += 1
            _inc(funnel["declines"]["by_reason"],
                 _bucket(str(p.get("reason") or "")))
        elif et == "causal_repair_plan_rejected":
            funnel["declines"]["plan_rejected"] += 1
        elif et == "causal_repair_stalled":
            funnel["declines"]["stalled"] += 1
        elif et == "causal_repair_model_declined":
            funnel["declines"]["model_declined"] += 1
            funnel["model"]["declines"] += 1
            # RR35-15: S29-302 added prompt_chars to BOTH emits "so
            # the census can correlate endpoint rejections with ask
            # sizes" — the census consumed the error feed only, so a
            # declined-only oversized-prompt session rendered
            # 'prompt chars max: 0' and the analysis concluded
            # prompts were small (the exact misdiagnosis the
            # telemetry was built to prevent).
            pc = _safe_int(p.get("prompt_chars"))
            funnel["model"]["prompt_chars_max"] = max(
                funnel["model"]["prompt_chars_max"], pc)
        elif et == "repair_rung_error":
            funnel["declines"]["rung_error"] += 1
        elif et == "causal_repair_rolled_back":
            funnel["declines"]["rolled_back"] += 1
        elif et == "causal_repair_error":
            funnel["declines"]["errors"] += 1
        elif et == "causal_repair_succeeded":
            funnel["outcomes"]["succeeded"] += 1
            _inc(funnel["outcomes"]["rounds_histogram"],
                 p.get("rounds") or "?")
            if session_id:
                succeeded_sessions.add(session_id)
        elif et == "causal_repair_third_round":
            if p.get("granted") is True:
                funnel["outcomes"]["third_round_granted"] += 1
        elif et == "root_lineage":
            ln = funnel["lineage"]
            ln["eliminated"] += _safe_int(p.get("eliminated"))
            ln["unmasked"] += _safe_int(p.get("unmasked"))
            ln["persistent"] += _safe_int(p.get("persistent"))
            ln["unrelated_new"] += \
                _safe_int(p.get("unrelated_introduced"))
        elif et == "obligations_accounting":
            funnel["obligations"]["preserved"] += \
                _safe_int(p.get("preserved"))
            funnel["obligations"]["regressed"] += \
                _safe_int(p.get("regressed"))
        elif et == "causal_repair_experience":
            funnel["experience"]["recorded"] += 1
        elif et == "causal_repair_experience_failed":
            funnel["experience"]["failed"] += 1
        elif et == "repair_registry_load":
            reg = funnel["registry"]
            reg["loads"] += 1
            reg["entries_last"] = _safe_int(p.get("entries"))
            if p.get("error"):
                reg["load_errors"] += 1
        elif et == "registry_rule_stage":
            funnel["registry"]["stages"] += 1
            funnel["registry"]["hypotheses"] += \
                _safe_int(p.get("hypotheses"))
        elif et == "registry_rule_applied":
            reg = funnel["registry"]
            reg["applied"] += 1
            reg["sites"] += _safe_int(p.get("sites"))
            _inc(reg["applied_by_mechanism"],
                 p.get("mechanism") or "?")
        elif et == "repair_rules_promoted":
            reg = funnel["registry"]
            if p.get("error"):
                reg["promotion_errors"] += 1
                continue
            reg["promotions"] += 1
            reg["records_mined"] += _safe_int(p.get("records"))
            reg["candidates"] += _safe_int(p.get("candidates"))
            reg["promoted"] += _safe_int(p.get("promoted"))
            reg["promotions_declined"] += \
                _safe_int(p.get("declined"))
        elif et == "causal_repair_model_rung":
            _inc(funnel["model"]["rungs"],
                 f"{p.get('rung')}:{p.get('name') or '?'}")
            if p.get("name") == "freeform":
                funnel["model"]["freeform_rungs"] += 1
        elif et == "causal_repair_fillin":
            funnel["model"]["fillins"] += 1
        elif et == "causal_repair_model_error":
            funnel["model"]["errors"] += 1
            pc = _safe_int(p.get("prompt_chars"))
            funnel["model"]["prompt_chars_max"] = max(
                funnel["model"]["prompt_chars_max"], pc)


    # RR25-19: the denominator is every session with ANY repair
    # event — a partial journal (or an authority repair) that
    # emits succeeded without a recorded round made succeeded
    # EXCEED the denominator and the rate read 300.0%
    all_repair_sessions = rounds_sessions | succeeded_sessions
    with_repairs = len(all_repair_sessions)
    succeeded = len(succeeded_sessions)
    reg = funnel["registry"]
    headline = {
        "journals": len(journals),
        "sessions": len(sessions),
        "events": events,
        "sessions_with_repairs": with_repairs,
        "repair_success_rate": (round(succeeded / with_repairs, 4)
                                if with_repairs else None),
        "deterministic_rounds":
            funnel["rounds"]["by_origin"].get("deterministic", 0),
        "model_rounds": funnel["rounds"]["by_origin"].get("model", 0),
        "registry_hit_rate": (round(reg["applied"] / reg["stages"], 4)
                              if reg["stages"] else None),
        "registry_authoritative_repairs":
            reg["authoritative_applications"],
        "obligation_regressions": funnel["obligations"]["regressed"],
        "whole_file_fallbacks":
            funnel["model"]["freeform_rungs"],
    }
    return {"headline": headline, "funnel": funnel}


def _row(key: str, value) -> str:
    return f"  {key:<34} {value}"


def render(report: dict) -> str:
    """The human surface — headline first, then the funnel sections."""
    h = report["headline"]
    f = report["funnel"]
    out: list[str] = ["repair census"]
    out.append(_row("journals", h["journals"]))
    out.append(_row("sessions", h["sessions"]))
    out.append(_row("sessions with repair rounds",
                    h["sessions_with_repairs"]))
    rate = h["repair_success_rate"]
    out.append(_row("repair success rate",
                    f"{rate:.1%}" if rate is not None else "—"))
    out.append(_row("rounds deterministic/model",
                    f"{h['deterministic_rounds']}/"
                    f"{h['model_rounds']}"))
    hit = h["registry_hit_rate"]
    out.append(_row("registry hit rate",
                    f"{hit:.1%}" if hit is not None else "—"))
    out.append(_row("registry authoritative repairs",
                    h["registry_authoritative_repairs"]))
    out.append(_row("obligation regressions",
                    h["obligation_regressions"]))
    out.append(_row("whole-file fallbacks",
                    h["whole_file_fallbacks"]))

    def _section(title: str, rows: list[str]) -> None:
        out.append("")
        out.append(title)
        out.extend(rows)

    rd = f["regressions_detected"]
    _section("diagnostics", [
        _row("regressions detected",
             f"{rd['events']} evt / {rd['roots']} roots"),
        _row("diagnostic families",
             f"{f['diagnostic_families']['events']} evt / "
             f"{f['diagnostic_families']['families']} families")])
    cl = f["repair_clusters"]
    _section("clusters", [
        _row("clusters", cl["events"]),
        _row("roots covered", cl["roots"]),
        _row("coalesced", cl["coalesced"]),
        _row("files / edits / symbols",
             f"{cl['files']} / {cl['edits']} / {cl['symbols']}")])
    _section("rounds + authority", [
        _row("repair rounds", f["rounds"]["events"]),
        _row("applications", f["rounds"]["applications"])] + [
        _row(f"mechanism {k}", v) for k, v in sorted(
            f["authority_mechanisms"].items(),
            key=lambda kv: (-kv[1], kv[0]))])
    d = f["declines"]
    _section("declines", [
        _row("obligation guard", d["obligation_guard"]),
        _row("deferred (one op per file)", d["deferred"]),
        _row("declined", d["declined"]),
        _row("plan rejected", d["plan_rejected"]),
        _row("stalled", d["stalled"]),
        _row("model declined", d["model_declined"]),
        _row("rung errors", d["rung_error"]),
        _row("rolled back", d["rolled_back"]),
        _row("internal errors", d["errors"])] + [
        _row(f"reason {k}", v) for k, v in sorted(
            d["by_reason"].items(), key=lambda kv: (-kv[1], kv[0]))])
    o = f["outcomes"]
    _section("outcomes + lineage", [
        _row("succeeded", o["succeeded"]),
        _row("third round granted", o["third_round_granted"]),
        _row("rounds at success", dict(sorted(
            o["rounds_histogram"].items(),
            key=lambda kv: (
                (0, int(kv[0]), "") if str(kv[0]).isdigit()
                else (1, 0, str(kv[0])))))),
        _row("lineage elim/unmask/persist/unrel",
             f"{f['lineage']['eliminated']}/"
             f"{f['lineage']['unmasked']}/"
             f"{f['lineage']['persistent']}/"
             f"{f['lineage']['unrelated_new']}"),
        _row("obligations preserved/regressed",
             f"{f['obligations']['preserved']}/"
             f"{f['obligations']['regressed']}")])
    e = f["experience"]
    reg = f["registry"]
    _section("the flywheel (experience -> registry)", [
        _row("experience recorded", e["recorded"]),
        _row("experience store failures", e["failed"]),
        _row("registry loads (entries last)", 
             f"{reg['loads']} ({reg['entries_last']})"),
        _row("registry load errors", reg["load_errors"]),
        _row("registry stages (hypotheses)",
             f"{reg['stages']} ({reg['hypotheses']})"),
        _row("registry applications (sites)",
             f"{reg['applied']} ({reg['sites']})"),
        _row("registry AUTHORITATIVE repairs",
             reg["authoritative_applications"]),
        _row("promotions (records -> candidates -> "
             f"promoted/declined)",
             f"{reg['promotions']}: {reg['records_mined']} -> "
             f"{reg['candidates']} -> {reg['promoted']}/"
             f"{reg['promotions_declined']}"),
        _row("promotion errors", reg["promotion_errors"])] + [
        _row(f"rule mechanism {k}", v) for k, v in sorted(
            reg["applied_by_mechanism"].items(),
            key=lambda kv: (-kv[1], kv[0]))])
    m = f["model"]
    _section("model ladder", [
        _row("rungs", dict(sorted(m["rungs"].items()))),
        _row("fill-ins", m["fillins"]),
        _row("errors / declines",
             f"{m['errors']} / {m['declines']}"),
        _row("prompt chars max", m["prompt_chars_max"])])
    return "\n".join(out)
