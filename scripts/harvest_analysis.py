"""s29-closeout: THE HARVEST ANALYSIS — the full post-harvest
fold over a completed harvest root (flights/ + results.json +
v2-snapshot.json + the recorded SA22 decision), answering the
one question the M10 arc was built for: THE PROMOTION GATE.

THE GATE'S QUESTION, decomposed honestly per selection point:
the runtime shadow journaled what v1 (the frozen snapshot)
would rank first beside what the pipeline was about to run.
Where the two differ, the HARVEST itself supplies the evidence
— the ladder's fall-through re-attempts the same state-key
until something solves, so the alternative's outcome is KNOWN
whenever it actually ran against that same state (the
attempt-fingerprint join, session-scoped). The four-way
classification (V1_BETTER / V0_BETTER / EQUIVALENT / UNKNOWN)
is computed over BOTH sides' recorded outcomes, never guessed:
UNKNOWN means the alternative never ran against that state —
named, with its directional decomposition (the running choice
solved first vs the flow stopped before the alternative), but
never promoted to evidence.

THE ALIAS LAW (this fold's own find, measured not assumed): the
snapshot is keyed by ATTEMPT names (source_candidate_portfolio)
while the shadow's eligible set spells the cascade FN name
(source_portfolio) — so the runtime rank fell to the GLOBAL
prior for v1's own choice (every recorded reason says "no
observations (prior)"). This fold joins through the alias and
VERIFIES the recorded choice coincides with the correctly-keyed
ranking at every point (the coincidence is measured, not
presumed), and re-counts the recorded disagreements minus the
portfolio-vs-portfolio spelling agreements (the same mechanism
under two names is not a disagreement).

THE HINDSIGHT NOTE (policy_replay's, inherited verbatim): a
paired same-state outcome is observational evidence — both
mechanisms really ran against identical content in the same
session — but it is not a causal counterfactual over the whole
ladder. The per-point walls are paired; the downstream ladder
consequences of reordering are named, not simulated.

Everything else is census: verdicts (overall and per dataset),
the stop-decision census, the resolution-universe partition and
waste block (harvest_metrics' fold, reused verbatim so the two
reports can never disagree about what a session IS), waste by
mechanism (which mechanisms carry the waste ratio), the v2
table, SA22's witnesses identified by case and rung, and the
shadow data-quality counters.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import sys as _sys0
from pathlib import Path as _P0
_sp0 = _P0(__file__).resolve().parent
if str(_sp0) not in _sys0.path:
    _sys0.path.insert(0, str(_sp0))
from harvest_infra import INFRA_TERMINAL_REASONS  # RR46-66
from live_eval_realworld import (  # RR47-18: minted beside their mints
    _CLASSIFIER_INFRA_CLASSES, _SETUP_FAILED_REASON_PREFIXES)
from capybase.harvest_metrics import fold_harvest_report  # noqa: E402
from capybase.mechanism_attempt import attempt_fingerprint  # noqa: E402
from capybase.policy_v1 import rank  # noqa: E402

#: choice-name -> the attempt-name spellings the same mechanism
#: journals under (the snapshot and the attempts are attempt-
#: named; the shadow's eligible set is fn-named)
ALIAS = {
    "source_portfolio": ("source_portfolio",
                         "source_candidate_portfolio"),
    "llm": ("llm", "model", "plain_llm"),
}
#: the eligible-set spelling fix (fn name -> attempt name)
ELIGIBLE_ALIAS = {"source_portfolio": "source_candidate_portfolio"}

SOLVED = "solved"
PROGRESS = "progress"


def _finite(v) -> bool:
    return (isinstance(v, (int, float)) and not isinstance(v, bool)
            and math.isfinite(v))


def measured_rows(results) -> list:
    """RR47-11 (RF-936): the RR46-54 fold extracted to its drivable
    form — the headline pass_rate's denominator takes the two belts:
    infra rows (harvest_infra's shared predicate, never a hand-rolled
    vocabulary) and verdict-less rows leave BOTH the numerator and the
    denominator. The probed disease table: 5 raw rows / naive 0.2
    where the law scores 1/2 = 0.5."""
    from harvest_infra import is_infra_row
    return [r for r in results
            if not is_infra_row(r) and (r.get("verdict") or "")]


def _scan(root: Path, wanted: set) -> "tuple[list, int, dict]":
    """The tolerant event scan (the house pattern): dedup on
    (session_id, seq) — the journal-copies law; garbled lines
    counted, never fatal. Returns (events, unreadable,
    session_to_case)."""
    events: list = []
    unreadable = 0
    seen_dirs: set = set()
    seen_keys: set = set()
    session_to_case: dict = {}
    for journal in sorted(root.glob("**/journal.jsonl")):
        if not journal.is_file():
            continue
        session_dir = journal.parent
        if session_dir in seen_dirs:
            continue
        seen_dirs.add(session_dir)
        # RR41-29 (RF-862): the shared physical-line reader — the
        # canonical writer emits U+2028 raw inside payload strings and
        # splitlines() tore one event into an unreadable + a bogus one
        from capybase.journal import journal_lines
        for line in (journal_lines(journal) or []):
            try:
                ev = json.loads(line)
                if not isinstance(ev, dict) \
                        or isinstance(ev.get("seq"), bool) \
                        or not isinstance(ev.get("seq"), int):
                    unreadable += 1
                    continue
            except json.JSONDecodeError:
                unreadable += 1
                continue
            key = (str(ev.get("session_id") or ""), ev["seq"])
            if key in seen_keys:
                continue
            seen_keys.add(key)
            if ev.get("event_type") in wanted:
                events.append(ev)
            sid = str(ev.get("session_id") or "")
            if sid and sid not in session_to_case:
                session_to_case[sid] = session_dir.parent.name
    return events, unreadable, session_to_case


def _classify(alt_out: str, run_out: str) -> str:
    """The four-way gate over BOTH sides' recorded outcomes.
    Neither solved -> progress is the tiebreak; both useless is
    EQUIVALENT (the waste block carries that cost story)."""
    alt_s = alt_out == SOLVED
    run_s = run_out == SOLVED
    if alt_s != run_s:
        return "V1_BETTER" if alt_s else "V0_BETTER"
    if alt_s and run_s:
        return "EQUIVALENT"
    alt_p = alt_out == PROGRESS
    run_p = run_out == PROGRESS
    if alt_p != run_p:
        return "V1_BETTER" if alt_p else "V0_BETTER"
    return "EQUIVALENT"


def fold_promotion_gate(events: list, snapshot: dict) -> dict:
    """The gate over the recorded v1 shadow rows: the alias
    join, the both-sides outcomes, the four-way classification,
    the per-running-choice breakdown, the paired cost deltas,
    and the correctly-keyed replay validation."""
    attempts: dict = {}   # (sid, fingerprint) -> (mech, out, wall)
    v1_rows: list = []
    for ev in events:
        et = ev.get("event_type")
        p = ev.get("payload") or {}
        if not isinstance(p, dict):
            continue
        sid = str(ev.get("session_id") or "")
        if et == "mechanism_attempt":
            attempts.setdefault(
                (sid, str(p.get("fingerprint") or "")),
                (str(p.get("mechanism") or ""),
                 str(p.get("outcome") or ""), p.get("wall_ms")))
        elif et == "routing_v1_shadow":
            v1_rows.append({
                "sid": sid, "seq": ev.get("seq"),
                "state": str(p.get("state_key") or ""),
                "run": str(p.get("running_choice") or ""),
                "alt": str(p.get("v1_choice") or ""),
                "agree": bool(p.get("agree")),
                "reason": str(p.get("v1_reason") or ""),
                "eligible": [str(m) for m in (p.get("eligible")
                              or []) if isinstance(m, str)],
                # M11-4: the decision provenance (the authoritative
                # record's own fields — absent on pre-promotion
                # journals, where the fold falls back to the legacy
                # agree computation)
                "tier": p.get("tier"),
                "dispatched": (str(p["dispatched"])
                               if p.get("dispatched") else None),
                "doctrine_skipped": (str(p["doctrine_skipped"])
                                     if p.get("doctrine_skipped")
                                     else None),
            })
    v1_rows.sort(key=lambda r: (r["sid"], r["seq"] or 0))

    def _join(sid: str, state: str, mech: str):
        for name in ALIAS.get(mech, (mech,)):
            a = attempts.get((sid, attempt_fingerprint(state, name)))
            if a is not None:
                return name, a
        return None, None

    # the alias-blindness measurement: the recorded reasons +
    # the correctly-keyed replay over the aliased eligible set
    reasons: dict = {}
    keyed_match = 0
    keyed_total = 0
    spelling_agree = 0
    classes: dict = {c: 0 for c in ("V1_BETTER", "V0_BETTER",
                                    "EQUIVALENT")}
    equiv_sub: dict = {"both_solved": 0, "both_failed": 0}
    unknown = {"run_solved": 0, "run_failed": 0, "run_unknown": 0}
    delta_ms = {"V1_BETTER": 0, "V0_BETTER": 0, "EQUIVALENT": 0}
    paired_rows = 0
    per_run: dict = {}
    llm_lever = {"n": 0, "run_wall": 0, "alt_wall": 0,
                 "alt_solved": 0, "run_solved": 0}
    for r in v1_rows:
        reasons[r["reason"]] = reasons.get(r["reason"], 0) + 1
        if r["eligible"]:
            keyed = [ELIGIBLE_ALIAS.get(m, m)
                     for m in r["eligible"]]
            order = rank(keyed, snapshot)
            if order:
                keyed_total += 1
                if ELIGIBLE_ALIAS.get(r["alt"], r["alt"]) \
                        == order[0]:
                    keyed_match += 1
        alt_names = set(ALIAS.get(r["alt"], (r["alt"],)))
        if r["run"] in alt_names:
            spelling_agree += 1
            continue          # the same mechanism, two spellings
        _, alt_a = _join(r["sid"], r["state"], r["alt"])
        _, run_a = _join(r["sid"], r["state"], r["run"])
        cell = per_run.setdefault(
            r["run"], {"n": 0, "classifiable": 0, "V1_BETTER": 0,
                       "V0_BETTER": 0, "EQUIVALENT": 0,
                       "unknown": 0, "run_solved": 0,
                       "alt_solved": 0})
        cell["n"] += 1
        if r["run"] == "llm":
            llm_lever["n"] += 1
        if alt_a is not None and run_a is not None:
            cls = _classify(alt_a[1], run_a[1])
            classes[cls] += 1
            cell["classifiable"] += 1
            cell[cls] += 1
            paired_rows += 1
            if alt_a[1] == SOLVED:
                cell["alt_solved"] += 1
            if run_a[1] == SOLVED:
                cell["run_solved"] += 1
            if alt_a[1] == SOLVED and run_a[1] == SOLVED:
                equiv_sub["both_solved"] += 1
            if alt_a[1] not in (SOLVED, PROGRESS) \
                    and run_a[1] not in (SOLVED, PROGRESS):
                equiv_sub["both_failed"] += 1
            if _finite(alt_a[2]) and _finite(run_a[2]):
                delta_ms[cls] += alt_a[2] - run_a[2]
            if r["run"] == "llm":
                if _finite(run_a[2]):
                    llm_lever["run_wall"] += run_a[2]
                if _finite(alt_a[2]):
                    llm_lever["alt_wall"] += alt_a[2]
                if alt_a[1] == SOLVED:
                    llm_lever["alt_solved"] += 1
                if run_a[1] == SOLVED:
                    llm_lever["run_solved"] += 1
        else:
            cell["unknown"] += 1
            if run_a is None:
                unknown["run_unknown"] += 1
            elif run_a[1] in (SOLVED, PROGRESS):
                unknown["run_solved"] += 1
                cell["run_solved"] += 1
            else:
                unknown["run_failed"] += 1
            if r["run"] == "llm" and run_a is not None \
                    and run_a[1] == SOLVED:
                llm_lever["run_solved"] += 1
    total = len(v1_rows)
    recorded_agree = sum(1 for r in v1_rows if r["agree"])
    semantic = total - spelling_agree
    # M11-4: the DOCTRINE SKIPS — promoted-posture rows whose
    # rank-first was the portfolio the conservative doctrine
    # refused (the dispatched specialist is the decision; the rank
    # is the counterfactual). Legacy agreement counting read these
    # as disagreements; they are a third category.
    doctrine_skips = sum(
        1 for r in v1_rows
        if r.get("doctrine_skipped") and r.get("dispatched")
        and r["doctrine_skipped"] == r["alt"]
        and r["dispatched"] != r["alt"])
    return {
        "selection_points": total,
        "recorded_agreements": recorded_agree,
        "recorded_disagreements": total - recorded_agree,
        "doctrine_skips": doctrine_skips,
        "spelling_agreements": spelling_agree,
        "semantic_disagreements": semantic,
        "v1_choice_census": _census(r["alt"] for r in v1_rows),
        "v1_reason_census": reasons,
        "correctly_keyed_replay": {
            "points": keyed_total, "matches": keyed_match},
        "classification": {
            **classes,
            "EQUIVALENT_both_solved": equiv_sub["both_solved"],
            "EQUIVALENT_both_failed": equiv_sub["both_failed"],
            "UNKNOWN": semantic - paired_rows,
            "unknown_decomposition": unknown,
            "paired_wall_delta_ms": {
                k: round(v) for k, v in delta_ms.items()},
        },
        "llm_lever": {k: (round(v) if isinstance(v, float) else v)
                      for k, v in llm_lever.items()
                      if not k.startswith("_")},
        "per_running_choice": {
            k: v for k, v in sorted(per_run.items())},
    }


def _census(values) -> dict:
    out: dict = {}
    for v in values:
        out[v] = out.get(v, 0) + 1
    return dict(sorted(out.items(),
                       key=lambda kv: -kv[1]))


PORTFOLIO_NAMES = ("source_portfolio",
                   "source_candidate_portfolio")
MODEL_NAMES = ("llm", "model", "plain_llm")


def fold_state_view(events: list, session_to_case: dict,
                    case_verdicts: dict) -> dict:
    """The per-STATE decomposition (the row counts are ladder-
    correlated — one state contributes one row per declined
    rung, so the gate's honest unit is the state). Per (session,
    state_key): reconstruct the attempts that ran against that
    state via the fingerprint join over the full attempt
    vocabulary, then classify the ladder's outcome and what
    portfolio-first would have changed."""
    attempts: dict = {}   # (sid, fp) -> (mech, out, wall, seq)
    states: dict = {}     # (sid, state) -> {rows, rungs}
    vocab: set = set()
    for ev in events:
        et = ev.get("event_type")
        p = ev.get("payload") or {}
        if not isinstance(p, dict):
            continue
        sid = str(ev.get("session_id") or "")
        if et == "mechanism_attempt":
            mech = str(p.get("mechanism") or "")
            vocab.add(mech)
            attempts.setdefault(
                (sid, str(p.get("fingerprint") or "")),
                (mech, str(p.get("outcome") or ""),
                 p.get("wall_ms"), ev.get("seq") or 0))
        elif et == "routing_v1_shadow":
            states.setdefault(
                (sid, str(p.get("state_key") or "")),
                {"rows": 0})["rows"] += 1
    out = {
        "states": len(states),
        "portfolio_solved": {"states": 0, "prefix_wall_ms": 0,
                             "prefix_wall_median_ms": 0},
        "portfolio_declined": {"states": 0,
                               "model_solved_same_state": 0,
                               "other_solved_same_state": 0,
                               "nothing_solved": 0},
        "portfolio_never_ran": {"states": 0, "solved_by_other": 0,
                                "solvers": {}, "nothing_solved": 0,
                                "unsolved_session_verdicts": {}},
    }
    solved_prfx: list = []
    for (sid, state), info in states.items():
        found = []
        for mech in sorted(vocab):
            a = attempts.get((sid, attempt_fingerprint(
                state, mech)))
            if a is not None:
                found.append(a)
        found.sort(key=lambda a: a[3])
        outs = {a[1] for a in found}
        port = [a for a in found
                if a[0] in PORTFOLIO_NAMES]
        solver = next((a[0] for a in found
                       if a[1] == SOLVED), None)
        if port:
            if any(a[1] == SOLVED for a in port):
                cell = out["portfolio_solved"]
                cell["states"] += 1
                prfx = sum(a[2] for a in found
                           if a[3] < port[0][3]
                           and _finite(a[2]))
                cell["prefix_wall_ms"] += prfx
                solved_prfx.append(prfx)
            else:
                cell = out["portfolio_declined"]
                cell["states"] += 1
                if any(a[0] in MODEL_NAMES
                       and a[1] == SOLVED for a in found):
                    cell["model_solved_same_state"] += 1
                elif solver:
                    cell["other_solved_same_state"] += 1
                else:
                    cell["nothing_solved"] += 1
        else:
            cell = out["portfolio_never_ran"]
            cell["states"] += 1
            if solver:
                cell["solved_by_other"] += 1
                cell["solvers"][solver] = \
                    cell["solvers"].get(solver, 0) + 1
            else:
                cell["nothing_solved"] += 1
                verdict = case_verdicts.get(
                    session_to_case.get(sid, "?"), "?")
                key = f"{verdict}"
                cell["unsolved_session_verdicts"][key] = \
                    cell["unsolved_session_verdicts"].get(
                        key, 0) + 1
    if solved_prfx:
        solved_prfx.sort()
        out["portfolio_solved"]["prefix_wall_median_ms"] = \
            round(solved_prfx[len(solved_prfx) // 2])
    out["portfolio_solved"]["prefix_wall_ms"] = \
        round(out["portfolio_solved"]["prefix_wall_ms"])
    cell = out["portfolio_never_ran"]
    cell["solvers"] = dict(sorted(cell["solvers"].items(),
                                  key=lambda kv: -kv[1]))
    cell["unsolved_session_verdicts"] = dict(
        sorted(cell["unsolved_session_verdicts"].items(),
               key=lambda kv: -kv[1]))
    return out


# ---------------------------------------------------------------------------
# M12-3: RESOLUTION-DISTANCE CLASSIFICATION — two axes, never one
# scalar. The DISTANCE axis is computed from deterministic observable
# state (the escalation reasons' unit ids and paths) — never oracle
# similarity; the STATUS axis is orthogonal (a non-actionable class
# never counts as "farther"). A classification, deliberately not a
# metric.
# ---------------------------------------------------------------------------

import re as _re_dist

#: The unit-id grammar inside escalation reasons. Real ids observed in
#: the m9 flights: ``path:1:2``, ``path:1:0:core``, ``path:1:1:core:core``
#: (kind tags), and NAMED file-level ids (``path:wholesale_winner_floor``)
#: with no line:col at all. The digit requirement of the span IS the
#: bounded-ness test: a named file-level unit deliberately does not
#: parse — it classifies R4 (no bounded unit) by design. The anchor
#: accepts the "(" detail suffix, a "; " separator (multi-phrase
#: reasons), and end-of-string.
_UNIT_ID = _re_dist.compile(
    r"could not resolve ([^:(]+?):(\d+:\d+(?::[a-z_]+)*?)"
    r"(?:\s*\(|\s*;|$)")

#: The journal-side id grammar (the same bounded-ness test, anchored)
#: for ids sourced from stop_decision events rather than the reason.
_JOURNAL_UNIT = _re_dist.compile(
    r"^(.+?):(\d+:\d+(?::[a-z_]+)*)$")


def classify_resolution_distance(row: dict, *,
                                 runner_class: str | None = None,
                                 journal_units: "list[str] | None" = None,
                                 ) -> dict:
    """One case's (distance, status) classification.

    The distance axis: R1 one localized failing unit; R2 multiple
    failures in one bounded cluster (one path); R3 coupled
    multi-file/cross-unit; R4 unresolved semantic/global (no bounded
    unit — the whole-file/oversize shapes). RESOLVED for passes (no
    distance). The status axis: ACTIONABLE | GATE_UNAVAILABLE |
    ERA_DEAD | OTHER_ENVIRONMENT (the runner's infrastructure
    classes — read from the row's own flags: ``era_header_dead`` /
    ``toolchain_dead``, which are finer than the verdicts they map
    to). ``journal_units`` (the session's stop=True stop_decision
    unit ids) rescues the budget-stop shapes whose reason names a
    bounded unit without its id — the auditable layer carries what
    the reason omitted; the source is recorded, never blended."""
    verdict = str(row.get("verdict") or "?")
    # RR48-15: the mint (_classify_terminal_reason) lowercases its
    # input before every prefix match — the consumer didn't, so a
    # mixed-case mint read ACTIONABLE at the work list. The
    # normalization single-sources here.
    reason = str(row.get("reason") or "").lower()
    out = {"distance": None, "status": "ACTIONABLE",
           "verdict": verdict, "reasons": [],
           "id": row.get("id"), "dataset": row.get("dataset")}

    # -- the status axis (orthogonal; distance N/A when not
    #    actionable) --
    cls = str(runner_class or row.get("class") or "")
    if (row.get("era_header_dead")
            or "era_dead" in cls or "era_header_dead" in cls):
        out["status"] = "ERA_DEAD"
    elif (row.get("toolchain_dead")
          or verdict in ("SETUP_FAILED", "ESCALATE_TOOLCHAIN")
          # RR44-08 (RF-907, the terminal_reason consumer law): the
          # verdict/reason prefixes never matched RR43-22's INFRA_LOST
          # row (verdict=ESCALATE, reason "case child died before
          # writing a result (…)") — every OOM, parent-wall, and
          # spawn-failure row landed ACTIONABLE at the worst distance,
          # filling the work list with infrastructure. terminal_reason
          # is the row's own infra vocabulary — read it directly.
          # RR46-66: the shared vocabulary (the hand-copied tuple
          # matched its mint only by accident — RF-917 built
          # harvest_infra for exactly this)
          or str(row.get("terminal_reason") or "") in INFRA_TERMINAL_REASONS
          # RR47-18: the cls names and reason prefixes are IMPORTED
          # from their mint beside _classify_case — the hand-copied
          # snapshots had already drifted (the copy demanded
          # "harness error:" WITH colon where the mint matches the
          # colon-less form: a colon-less reason minted SETUP_FAILED
          # there but read ACTIONABLE here)
          or cls in _CLASSIFIER_INFRA_CLASSES
          # the runner's own infrastructure prefixes (its reason
          # classifier: the harness-crash and git-lock shapes sat in
          # the ESCALATE column for weeks — and the no-conflict skip
          # is a corpus non-case, not a resolver outcome)
          or reason.startswith(_SETUP_FAILED_REASON_PREFIXES
                               + ("skipped (no conflict)",))):
        out["status"] = "OTHER_ENVIRONMENT"
    elif verdict == "GATE_UNAVAILABLE":
        out["status"] = "GATE_UNAVAILABLE"
    elif verdict == "CASE_TIMEOUT":
        # S30-241: the single user-set case budget expired — its own
        # event, never folded into GATE_UNAVAILABLE or ESCALATE
        out["status"] = "CASE_TIMEOUT"

    # NEAR_MATCH/ORACLE_DIVERGENT RESOLVED (below the bar or
    # diverged — the distance axis is UNRESOLVED failure structure,
    # not resolution quality)
    if verdict in ("PASS", "WORKING", "NEAR_MATCH",
                   "ORACLE_DIVERGENT"):
        out["distance"] = "RESOLVED"
        return out
    if out["status"] != "ACTIONABLE":
        out["distance"] = "N/A"
        out["reasons"].append(f"status={out['status']}")
        return out

    # -- the distance axis (deterministic observables only) --
    units = list(dict.fromkeys(
        (m.group(1).strip(), m.group(2))
        for m in _UNIT_ID.finditer(reason)))
    source = "reason"
    if not units and journal_units:
        units = list(dict.fromkeys(
            m.groups()
            for m in (_JOURNAL_UNIT.fullmatch(str(u).strip())
                      for u in journal_units)
            if m is not None))
        source = "journal (stop_decision)"
    if not units:
        out["distance"] = ("R4" if reason.strip() else "UNKNOWN")
        out["reasons"].append(
            "no bounded unit in the escalation reason")
        return out
    paths = {u[0] for u in units}
    if len(units) == 1:
        out["distance"] = "R1"
        out["reasons"].append(f"one unit {units[0][0]}:{units[0][1]}")
    elif len(paths) == 1:
        out["distance"] = "R2"
        out["reasons"].append(
            f"{len(units)} units in one path {next(iter(paths))}")
    else:
        out["distance"] = "R3"
        out["reasons"].append(
            f"{len(units)} units across {len(paths)} paths")
    if source != "reason":
        out["reasons"].append(f"units from {source}")
    return out


def fold_analysis(root: Path, *,
                  keyed_snapshot: "tuple[dict, str] | None" = None
                  ) -> dict:
    flights = root / "flights"
    events, unreadable, session_to_case = _scan(
        flights, {"routing_v1_shadow", "mechanism_attempt",
                  "stop_decision", "session_started",
                  "semantic_assurance_shadow",
                  "counterfactual_shadow",
                  "minimal_change_shadow"})

    # -- verdicts (results.json; the runner's own census) --
    results = json.loads((root / "results.json").read_text())
    # RR46-64: the shape wall — a non-list results file raised a raw
    # AttributeError at the element access
    if not isinstance(results, list):
        print(f"results.json is not a list ({type(results).__name__}) — "
              "no verdict fold", file=sys.stderr)
        results = []
    case_verdicts = {str(r.get("id")): str(r.get("verdict") or "?")
                     for r in results if isinstance(r, dict)}
    verdicts = _census(str(r.get("verdict") or "?")
                       for r in results if isinstance(r, dict))
    by_dataset: dict = {}
    for r in results:
        d = str(r.get("dataset") or "?")
        by_dataset.setdefault(d, {})
        v = str(r.get("verdict") or "?")
        by_dataset[d][v] = by_dataset[d].get(v, 0) + 1
    passes = verdicts.get("PASS", 0)
    # RR46-54 (RF-922), drivable since RR47-11: the measured fold —
    # infra rows (the shared predicate; the file used to hand-roll its
    # own vocabulary and never imported harvest_infra) and verdict-less
    # rows leave BOTH numerator and denominator (the probed disease:
    # total 5 / pass_rate 0.2 where the law scores 1/2)
    _measured = measured_rows(results)
    _passes_m = sum(1 for r in _measured if r.get("verdict") == "PASS")

    # -- posture stamps --
    manifests: dict = {}
    sessions = 0
    for ev in events:
        if ev.get("event_type") != "session_started":
            continue
        sessions += 1
        p = ev.get("payload") or {}
        m = str(p.get("harvest_manifest") or "(none)")
        manifests[m] = manifests.get(m, 0) + 1

    # -- stop census --
    stops: dict = {}
    continued = 0
    for ev in events:
        if ev.get("event_type") != "stop_decision":
            continue
        p = ev.get("payload") or {}
        if p.get("stop"):
            reason = str(p.get("reason") or "?")
            stops[reason] = stops.get(reason, 0) + 1
        else:
            continued += 1

    # -- SA22: the witnesses, identified --
    from capybase.semantic_enforcement import shadow_rows_from_roots
    from capybase.semantic_shadow import dedup_verdicts
    sa_rows, sa_unreadable = shadow_rows_from_roots([flights])
    corpus = dedup_verdicts(sa_rows)
    witnesses = []
    for row in corpus:
        if row.would_reject:
            sid = row.subject.split("/", 1)[0]
            witnesses.append({
                "subject": row.subject,
                "case": session_to_case.get(sid, "?"),
                "levels_run": list(row.levels_run),
                "counterexamples": list(getattr(
                    row, "counterexample_ids", ()) or ()),
            })

    # -- counterfactual shadow quality --
    cf = {"rows": 0}
    for ev in events:
        if ev.get("event_type") != "counterfactual_shadow":
            continue
        p = ev.get("payload") or {}
        for a in (p.get("alternatives") or []):
            if isinstance(a, dict):
                cf["rows"] += 1
                o = str(a.get("proposal_outcome") or "?")
                cf[o] = cf.get(o, 0) + 1

    # -- v2 table --
    v2 = json.loads((root / "v2-snapshot.json").read_text())
    table = [{"mechanism": m, "n": e["n"],
              "solve_rate": e["solve_rate"],
              "median_wall_ms": e.get("median_wall_ms"),
              "p90_wall_ms": e.get("p90_wall_ms")}
             for m, e in v2["mechanisms"].items()]
    table.sort(key=lambda r: -r["solve_rate"])

    gate_snapshot = keyed_snapshot or (v2, "v2-snapshot.json")
    gate = fold_promotion_gate(events, gate_snapshot[0])
    gate["correctly_keyed_replay"]["snapshot"] = gate_snapshot[1]
    state_view = fold_state_view(events, session_to_case,
                                 case_verdicts)

    # -- the shared partition/waste fold (reused verbatim) --
    harvest = fold_harvest_report([flights])

    # M12-4 step 2: the minimal-change shadow census (the offline
    # tie-break evaluation's instrument — reuse/unsupported/lean over
    # the accepted buffers; NEVER a runtime ranking).
    mc_rows = [e.get("payload") or {} for e in events
               if e.get("event_type") == "minimal_change_shadow"]
    mc_reuse = sorted(r["source_reuse"] for r in mc_rows
                      if isinstance(r.get("source_reuse"), (int, float)))
    mc_unsup = sorted(r["unsupported"] for r in mc_rows
                      if isinstance(r.get("unsupported"), (int, float)))
    _med = lambda xs: (xs[len(xs) // 2]
                       if xs else None)
    mc_lean = {"current": 0, "replayed": 0, "mixed": 0}
    mc_lean_by_verdict: dict = {}
    for ev in events:
        if ev.get("event_type") != "minimal_change_shadow":
            continue
        r = ev.get("payload") or {}
        c, p = r.get("reuse_current"), r.get("reuse_replayed")
        if not isinstance(c, (int, float)) or \
                not isinstance(p, (int, float)):
            continue
        if c >= 0.9 and c - p >= 0.5:
            lean = "current"
        elif p >= 0.9 and p - c >= 0.5:
            lean = "replayed"
        else:
            lean = "mixed"
        mc_lean[lean] += 1
        # the evaluative join (S30-44b): the lean of the ACCEPTED
        # buffer per verdict band — the offline tie-break evaluation's
        # question (does the NEAR band lean differently than PASS?).
        cid = session_to_case.get(str(ev.get("session_id") or ""))
        if cid and cid in case_verdicts:
            band = mc_lean_by_verdict.setdefault(
                case_verdicts[cid],
                {"current": 0, "replayed": 0, "mixed": 0})
            band[lean] += 1

    # M12-3: the resolution-distance census (the two-axis table).
    # The budget-stop shapes name a bounded unit only in the journal
    # (the stop_decision event carries path + unit_id at the event
    # level) — the join feeds those ids to the classifier when the
    # reason string carries none, so a wall-time stop reads its true
    # structural class instead of R4.
    stop_units: dict = {}
    for ev in events:
        if ev.get("event_type") != "stop_decision":
            continue
        p = ev.get("payload") or {}
        uid = str(ev.get("unit_id") or "")
        if not uid or not isinstance(p, dict) or not p.get("stop"):
            continue
        sid = str(ev.get("session_id") or "")
        lst = stop_units.setdefault(sid, [])
        if uid not in lst:
            lst.append(uid)
    distance_rows = [
        classify_resolution_distance(
            r, journal_units=stop_units.get(
                str(r.get("session_id") or "")))
        for r in results]
    distance_census: dict = {}
    for c in distance_rows:
        key = f"{c['distance']}/{c['status']}"
        distance_census[key] = distance_census.get(key, 0) + 1
    return {
        "resolution_distance": {
            "census": dict(sorted(distance_census.items())),
            "rows": distance_rows,
        },
        "minimal_change": {
            "events": len(mc_rows),
            "median_reuse": _med(mc_reuse),
            "median_unsupported": _med(mc_unsup),
            "unsupported_over_20pct": sum(1 for x in mc_unsup
                                          if x > 0.2),
            "lean": mc_lean,
            "lean_by_verdict": dict(sorted(
                mc_lean_by_verdict.items())),
        },
        "verdicts": {
            "total": len(_measured), "census": verdicts,
            "pass_rate": round(_passes_m / len(_measured), 4)
            if _measured else None,
            "by_dataset": {d: dict(sorted(c.items(),
                                          key=lambda kv: -kv[1]))
                           for d, c in sorted(by_dataset.items())},
        },
        "sessions": {
            "journals": sessions,
            "manifest_stamps": manifests,
            "unreadable_events": unreadable,
        },
        "stops": {"routed_stops": dict(sorted(stops.items(),
                                              key=lambda kv: -kv[1])),
                  "considered_continued": continued},
        "sa22": {
            "shadowed": len(corpus),
            "would_reject": len(witnesses),
            "witnesses": witnesses,
            "unreadable": sa_unreadable,
        },
        "counterfactual_shadow": dict(sorted(cf.items())),
        "v2_table": table,
        "promotion_gate": gate,
        "state_view": state_view,
        "harvest_metrics": harvest,
    }


def render_report(a: dict) -> str:
    """The human-readable closeout report (canonical numbers;
    the JSON render is the machine copy)."""
    L = []
    v = a["verdicts"]
    L.append("== VERDICTS ==")
    L.append(f"total {v['total']}  pass_rate {v['pass_rate']}")
    for k, n in v["census"].items():
        L.append(f"  {k:20s} {n}")
    L.append("== SESSIONS ==")
    s = a["sessions"]
    L.append(f"journals {s['journals']}  stamps {s['manifest_stamps']}"
             f"  unreadable {s['unreadable_events']}")
    L.append("== STOPS ==")
    L.append(f"routed {a['stops']['routed_stops']}  "
             f"continued {a['stops']['considered_continued']}")
    L.append("== SA22 ==")
    sa = a["sa22"]
    L.append(f"shadowed {sa['shadowed']}  would_reject "
             f"{sa['would_reject']}")
    for w in sa["witnesses"]:
        L.append(f"  witness {w['case']}  levels {w['levels_run']}"
                 f"  cx {w['counterexamples']}")
    L.append("== COUNTERFACTUAL SHADOW ==")
    L.append(json.dumps(a["counterfactual_shadow"],
                        sort_keys=True))
    L.append("== V2 TABLE ==")
    for r in a["v2_table"]:
        L.append(f"  {r['mechanism']:28s} rate={r['solve_rate']:.4f}"
                 f" n={r['n']:5d} med={r['median_wall_ms']}"
                 f" p90={r['p90_wall_ms']}")
    dist = a.get("resolution_distance") or {}
    if dist.get("census"):
        L.append("== RESOLUTION DISTANCE (M12-3) ==")
        for k, n in dist["census"].items():
            L.append(f"   {k:<28} {n}")
    mc = a.get("minimal_change") or {}
    if mc.get("events"):
        L.append("== MINIMAL-CHANGE SHADOW (M12-4) ==")
        L.append(f"   events {mc['events']}  median reuse "
                 f"{mc['median_reuse']}  median unsupported "
                 f"{mc['median_unsupported']}  "
                 f"unsupported>20% {mc['unsupported_over_20pct']}")
        L.append(f"   lean {mc['lean']}")
    g = a["promotion_gate"]
    L.append("== PROMOTION GATE ==")
    L.append(f"selection points {g['selection_points']}  "
             f"recorded agree {g['recorded_agreements']} / "
             f"disagree {g['recorded_disagreements']}  "
             f"spelling-agreements {g['spelling_agreements']}  "
             f"semantic disagreements {g['semantic_disagreements']} "
        f"doctrine skips {g.get('doctrine_skips', 0)}")
    L.append(f"v1_choice census {g['v1_choice_census']}")
    L.append(f"reason census {g['v1_reason_census']}")
    L.append(f"correctly-keyed replay matches "
             f"{g['correctly_keyed_replay']['matches']}/"
             f"{g['correctly_keyed_replay']['points']}")
    c = g["classification"]
    L.append(f"V1_BETTER {c['V1_BETTER']}  V0_BETTER "
             f"{c['V0_BETTER']}  EQUIVALENT "
             f"{c['EQUIVALENT']} (both_solved "
             f"{c['EQUIVALENT_both_solved']}, both_failed "
             f"{c['EQUIVALENT_both_failed']})  UNKNOWN {c['UNKNOWN']}")
    L.append(f"unknown decomposition {c['unknown_decomposition']}")
    L.append(f"paired wall delta ms {c['paired_wall_delta_ms']}")
    L.append(f"llm lever {g['llm_lever']}")
    L.append("per running choice:")
    for name, cell in g["per_running_choice"].items():
        L.append(f"  {name:28s} n={cell['n']:5d} V1+{cell['V1_BETTER']:4d}"
                 f" V0+{cell['V0_BETTER']:4d} eq={cell['EQUIVALENT']:4d}"
                 f" unk={cell['unknown']:4d}"
                 f" run_solved={cell['run_solved']:4d}"
                 f" alt_solved={cell['alt_solved']:4d}")
    sv = a["state_view"]
    L.append("== STATE VIEW (the gate's honest unit) ==")
    L.append(f"states {sv['states']}")
    ps = sv["portfolio_solved"]
    L.append(f"portfolio SOLVED: {ps['states']} states  "
             f"declined-prefix wall total {ps['prefix_wall_ms']}ms"
             f" median {ps['prefix_wall_median_ms']}ms")
    pd_ = sv["portfolio_declined"]
    L.append(f"portfolio DECLINED: {pd_['states']} states  "
             f"(model solved same state {pd_['model_solved_same_state']},"
             f" other solved {pd_['other_solved_same_state']},"
             f" nothing solved {pd_['nothing_solved']})")
    pn = sv["portfolio_never_ran"]
    L.append(f"portfolio NEVER RAN: {pn['states']} states  "
             f"solved-by-other {pn['solved_by_other']}  "
             f"nothing-solved {pn['nothing_solved']}")
    L.append(f"  never-ran solvers {pn['solvers']}")
    L.append(f"  never-ran unsolved session verdicts "
             f"{pn['unsolved_session_verdicts']}")
    hm = a["harvest_metrics"]
    L.append("== HARVEST METRICS (the shared fold) ==")
    L.append(f"sessions {hm['sessions']}  "
             f"unreadable {hm['unreadable']}")
    ru = hm["resolution_universe"]
    L.append(f"universe: pre-cascade {ru['entry_pre_cascade']}"
             f" / cascade {ru['entry_cascade']}"
             f" / other {ru['entry_other']}  "
             f"pre-cascade provenance "
             f"{ru['pre_cascade_provenance']}")
    w = hm["waste"]
    L.append(f"waste ratio {w['waste_ratio']}  wasted "
             f"{w['wasted_cost_wall_ms']:.0f}ms of "
             f"{w['total_mechanism_cost_wall_ms']:.0f}ms"
             f"  useful {w['useful_cost_wall_ms']:.0f}ms"
             f"  unknown {w['unknown_cost_wall_ms']:.0f}ms")
    sq = hm["shadow_data_quality"]
    L.append(f"shadow rows {sq['shadow_rows']} declined "
             f"{sq['shadow_declined']} solved "
             f"{sq['shadow_solved']} differs "
             f"{sq['shadow_differs']}  "
             f"authoritative_effect {sq['authoritative_effect']}")
    return "\n".join(L) + "\n"


def fold_s30_paired(pa, s29_rows, s30_rows, corpus_dir) -> dict:
    """S30-131: THE S30-SIDE PAIRED FOLD (the analysis tooling's
    last half): the fresh run's rows joined against the s29
    baseline over the intersection — FINGERPRINT-VERIFIED (each
    row's case_fingerprint must equal the corpus manifest's for
    its id; a row stamped with a DIFFERENT corpus manifest is
    named and excluded, never mixed), the VERDICT-SHIFT TABLE
    (s29 -> s30 over the intersection), the mean similarity
    delta, and the FIRST-EXPOSURE stratum's s30 outcomes counted
    separately (the contract's law: never folded into the paired
    numbers)."""
    from corpus_manifest import build_corpus_manifest
    v2_fps = {c["id"]: c["fingerprint"]
              for c in build_corpus_manifest(corpus_dir)["cases"]}
    first_exposure = set(pa.get("first_exposure_ids") or ())
    stamp_mismatch = []
    fingerprint_mismatch = []
    unverified = []       # S30-131b: NO fingerprint at all (the
    #                     # pre-S30-127 row shape) — cannot be
    #                     # verified, named and excluded, never
    #                     # silently folded on trust
    not_in_corpus = []    # S30-131b: the row's case no longer
    #                     # exists in the CURRENT corpus (it ran
    #                     # a v2.x that later moved) — no
    #                     # denominator holds it
    s30 = {}
    for row in s30_rows or []:
        cid = row.get("case_id") or row.get("id")
        if not cid:
            continue
        row_stamp = row.get("corpus_manifest") or ""
        if row_stamp and pa.get("corpus_manifest") \
                and row_stamp != pa["corpus_manifest"]:
            stamp_mismatch.append(cid)
            continue
        fp = row.get("case_fingerprint") or ""
        want = v2_fps.get(cid)
        if want is None:
            not_in_corpus.append(cid)
            continue
        if not fp:
            unverified.append(cid)
            continue
        if fp != want:
            fingerprint_mismatch.append(cid)
            continue
        s30[cid] = row
    s29 = {r.get("case_id") or r.get("id"): r
           for r in s29_rows or []
           if (r.get("case_id") or r.get("id"))}
    shifts = {}
    sim_deltas = []
    for cid, row30 in s30.items():
        if cid in first_exposure:
            continue          # the separate stratum, never folded
        row29 = s29.get(cid)
        if row29 is None:
            continue          # no s29 baseline: not a paired row
        v29 = row29.get("verdict") or "MISSING"
        v30 = row30.get("verdict") or "MISSING"
        key = f"{v29}->{v30}"
        shifts[key] = shifts.get(key, 0) + 1
        m29 = row29.get("matches_oracle")
        m30 = row30.get("matches_oracle")
        if isinstance(m29, (int, float)) \
                and isinstance(m30, (int, float)):
            sim_deltas.append(float(m30) - float(m29))
    return {
        "mode": "s30_paired_fold",
        "s30_rows": len(s30_rows or []),
        "verified": len(s30),
        "stamp_mismatch": sorted(set(stamp_mismatch)),
        "fingerprint_mismatch": sorted(set(fingerprint_mismatch)),
        "unverified": sorted(set(unverified)),
        "not_in_corpus": sorted(set(not_in_corpus)),
        "paired_rows": sum(shifts.values()),
        "verdict_shifts": dict(sorted(shifts.items())),
        "mean_similarity_delta": (
            round(sum(sim_deltas) / len(sim_deltas), 4)
            if sim_deltas else None),
        "first_exposure_s30": sum(
            1 for cid in s30 if cid in first_exposure),
    }


def fold_paired_intersection(s29_rows, corpus_dir) -> dict:
    """S30-9's THE PAIRED-INTERSECTION MODE (S30-125, built ahead
    of the harvest): the s29 run's case set vs the CURRENT v2
    corpus over STABLE IDS — the three named denominators (the
    s29 run | the intersection | the v2 total), every v2 case's
    STRATUM (paired | first_exposure — the v2-only cases are a
    SEPARATE first-exposure stratum, never folded into the paired
    verdicts), the paired stratum's s29 BASELINE joined (verdict
    and similarity distributions — the numbers the eventual s30
    results compare against on the same keys), and the s29-only
    cases named (the corpus evolved between snapshots — they
    leave every denominator, never silently)."""
    s29 = {}
    duplicates = 0
    for row in s29_rows or []:
        cid = row.get("case_id") or row.get("id")
        if cid:
            if cid in s29:
                duplicates += 1    # the LAST row wins; counted,
                #                   # never silent (S30-125b)
            s29[cid] = row
    # the case-shape guard (S30-125b): only <dataset>-<digits>
    # stems count — a stray index/manifest json in the corpus dir
    # must never inflate the v2 denominator
    import re as _re
    v2 = sorted(
        p.stem for p in Path(corpus_dir).glob("*.json")
        if _re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*-\d+", p.stem))
    inter = sorted(set(s29) & set(v2))
    s29_only = sorted(set(s29) - set(v2))
    first_exposure = sorted(set(v2) - set(s29))

    def _ds(cid: str) -> str:
        return cid.rsplit("-", 1)[0]

    def _per_ds(ids):
        out = {}
        for cid in ids:
            out[_ds(cid)] = out.get(_ds(cid), 0) + 1
        return dict(sorted(out.items()))

    verdicts = {}
    sims = []
    for cid in inter:
        row = s29[cid]
        v = row.get("verdict") or "MISSING"
        verdicts[v] = verdicts.get(v, 0) + 1
        mo = row.get("matches_oracle")
        # RR46-64: _finite, not bare isinstance — NaN rendered into the
        # text report ('mean matches_oracle: nan') and made --json raise
        # ValueError AFTER printing
        if _finite(mo):
            sims.append(float(mo))
    return {
        "mode": "paired_intersection",
        "denominators": {
            "s29_run": len(s29),
            "intersection": len(inter),
            "v2_total": len(v2),
            "s29_only": len(s29_only),
            "s29_duplicate_rows": duplicates,
        },
        "strata_counts": {
            "paired": len(inter),
            "first_exposure": len(first_exposure),
        },
        "strata_per_dataset": {
            "paired": _per_ds(inter),
            "first_exposure": _per_ds(first_exposure),
        },
        "paired_baseline": {
            "n": len(inter),
            "verdicts": dict(sorted(verdicts.items())),
            "mean_matches_oracle": (
                round(sum(sims) / len(sims), 4) if sims else None),
        },
        "s29_only_ids": s29_only,
        "first_exposure_ids": first_exposure,
    }


def render_paired_intersection(pa: dict) -> str:
    d = pa["denominators"]
    lines = [
        "THE PAIRED-INTERSECTION MODE (S30-9's measurement "
        "contract, S30-125)",
    ]
    if pa.get("corpus_manifest"):
        lines.append(
            f"  corpus manifest  {pa['corpus_manifest']}"
            "   (verified against the corpus — no drift)")
    lines += [
        f"  s29-run        {d['s29_run']:6}",
        f"  intersection   {d['intersection']:6}"
        "   (the PAIRED stratum — the only comparable rows)",
        f"  v2-total       {d['v2_total']:6}"
        "   (the next harvest's denominator)",
        f"  s29-only       {d['s29_only']:6}"
        "   (left the corpus — named below, never silently)",
        "",
        "THE FIRST-EXPOSURE STRATUM (v2-only — never folded into"
        " the paired verdicts):",
    ]
    for ds, n in pa["strata_per_dataset"][
            "first_exposure"].items():
        lines.append(f"  {ds:28} {n:5}")
    b = pa["paired_baseline"]
    lines += [
        "",
        f"THE PAIRED BASELINE (s29 over the intersection, n="
        f"{b['n']}):",
        f"  verdicts: {b['verdicts']}",
        f"  mean matches_oracle: {b['mean_matches_oracle']}",
    ]
    if pa["s29_only_ids"]:
        shown = ", ".join(pa["s29_only_ids"][:12])
        more = "" if len(pa["s29_only_ids"]) <= 12 else \
            f" (+{len(pa['s29_only_ids']) - 12} more)"
        lines.append(
            f"  s29-only cases: {shown}{more}")
    fold = pa.get("s30_fold")
    if fold:
        lines += [
            "",
            "THE S30 PAIRED FOLD (fingerprint-verified; every"
            " fold failure named):",
            f"  rows {fold['s30_rows']} -> verified"
            f" {fold['verified']}, paired"
            f" {fold['paired_rows']}, first-exposure"
            f" {fold['first_exposure_s30']}",
        ]
        for k in ("stamp_mismatch", "fingerprint_mismatch",
                  "unverified", "not_in_corpus"):
            if fold[k]:
                lines.append(
                    f"  {k}: {len(fold[k])}"
                    f" ({', '.join(fold[k][:6])})")
        if fold["verdict_shifts"]:
            for shift, n in fold["verdict_shifts"].items():
                lines.append(f"  shift {shift:28} {n:5}")
        if fold["mean_similarity_delta"] is not None:
            lines.append(
                "  mean similarity delta:"
                f" {fold['mean_similarity_delta']:+.4f}")
    return "\n".join(lines) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser(
        description="the s29-closeout harvest analysis fold")
    ap.add_argument("root", type=Path, nargs="?", default=None,
                    help="the harvest root (flights/, results.json, "
                         "v2-snapshot.json)")
    ap.add_argument("--json", type=Path, default=None,
                    help="also write the canonical JSON here")
    ap.add_argument("--snapshot", type=Path, default=None,
                    help="the snapshot for the correctly-keyed "
                         "replay check (default: the root's "
                         "v2-snapshot.json)")
    ap.add_argument("--paired-intersection", type=Path,
                    default=None,
                    help="S30-9's measurement contract: an s29 "
                         "results manifest; computes the three "
                         "denominators (s29-run | intersection | "
                         "v2-total) and the strata over the "
                         "current v2 corpus instead of the "
                         "closeout fold")
    ap.add_argument("--corpus-dir", type=Path,
                    default=Path(__file__).resolve().parents[1]
                    / "extracted-testdata" / "realworld",
                    help="the v2 corpus dir (stable-ID json "
                         "stems)")
    ap.add_argument("--s30-results", type=Path, default=None,
                    help="S30-131: the fresh run's results json —"
                         " the fingerprint-verified paired fold "
                         "against the s29 baseline (verdict "
                         "shifts over the intersection; the "
                         "first-exposure stratum separate)")
    ap.add_argument("--v2-manifest", type=Path, default=None,
                    help="S30-126: the corpus manifest — verifies "
                         "the on-disk corpus against it (drift is "
                         "a NAMED refusal) and carries the STAMP "
                         "on the report")
    args = ap.parse_args()
    if args.paired_intersection is not None:
        rows = json.loads(
            args.paired_intersection.read_text())
        stamp = ""
        if args.v2_manifest is not None:
            from corpus_manifest import (
                manifest_stamp as _stamp,
                verify_corpus_manifest as _verify,
            )
            saved = json.loads(
                args.v2_manifest.read_text())
            drift = _verify(saved, args.corpus_dir)
            if drift:
                sys.stderr.write(
                    f"corpus DRIFT vs the manifest "
                    f"({len(drift)}):\n  "
                    + "\n  ".join(drift[:20]) + "\n")
                return 1
            stamp = _stamp(saved)
        pa = fold_paired_intersection(rows, args.corpus_dir)
        pa["corpus_manifest"] = stamp
        if args.s30_results is not None:
            s30_rows = json.loads(
                args.s30_results.read_text())
            pa["s30_fold"] = fold_s30_paired(
                pa, rows, s30_rows, args.corpus_dir)
        if args.json:
            args.json.write_text(json.dumps(
                pa, sort_keys=True, separators=(",", ":"),
                allow_nan=False) + "\n")
        sys.stdout.write(render_paired_intersection(pa))
        return 0
    if args.root is None:
        ap.error("either a harvest root or "
                 "--paired-intersection is required")
    keyed = None
    if args.snapshot is not None:
        keyed = (json.loads(args.snapshot.read_text()),
                 str(args.snapshot))
    analysis = fold_analysis(args.root, keyed_snapshot=keyed)
    report = render_report(analysis)
    if args.json:
        args.json.write_text(json.dumps(
            analysis, sort_keys=True, separators=(",", ":"),
            allow_nan=False) + "\n")
    sys.stdout.write(report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
