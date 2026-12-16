"""TRIAL-R94 M+D: the blame screen (M) and the blame adjudication
seat (D) — the WALL-TIME arm. VERDICT-NEUTRAL by commission: the
cases this touches escalate either way; what it stops is the repair
ladder grinding on a gate failure it cannot touch.

Why these go together (the R85-R93 economics): the ESCALATE-with-
sim>=0.987 class is metrically inseparable from the R43 wrong-merges
(0127/0130: matches_oracle 0.966/0.953, above the PASS floor) — no
row scalar splits the populations, so no policy can; the only
instrument is per-case judgment over the presented evidence. M is
the judgment's deterministic core (free, certain); D is ONE
SystemOne ask for the residue band M cannot certify (the 0501
header-vs-impl shape, the 0326 template chain). The user's law
rides both: THE RESOLVER NEVER SEES THE ORACLE — every presented
digest is seam diagnostics, authored content, or a parent's
content, nothing else.

Zero-regression core (verified in code, TRIAL-R93 planning): every
repair rung's edit surface is confined to merged files — micro-CEGIS
patches conflict files, causal repairs merged clusters, the
context-fault round's surface is the composed file (and it fires
only on composed-coordinate, ATTRIBUTED errors — disjoint from this
band), the stall fork takes conflict-path frames. A failure in a
file no rung can edit cannot be repaired by the rungs; skipping
them cannot change what they would have produced.

Module placement law (RF-811): orchestrator.py sits near its size
tripwire (the RF-811 headroom pin in tests/test_orchestrator_split.py)
— the bodies live here and in verification.py
(the screen core, beside the diagnostic family); the orchestrator
carries only the call site. decision_seats stays the PURE layer per
its own module law; the D question builder lives there.
"""

from __future__ import annotations

from capybase.config import SystemOneConfig
from capybase.decision_seats import _digest

#: TRIAL-R94: bounded digests for the D presentation (the stall
#: seat's scale — whole files elide, error lines ride truncated).
_REGION_DIGEST_CHARS = 900

#: TRIAL-R100-b: the decision seat's transport caps a question's
#: context at ``max_context_items``, a field of the system-one config.
#: The template-chain class blew the cap (24 items: 12 diag lines +
#: digests) and D ABSTAINED with too_many_context_items on exactly the
#: band it judges — both career hits. The builder FOLLOWS the config's
#: own value now: blame_ladder_skip passes systemone.max_context_items
#: in, floored at 5 so the five fixed items (framing, verdict, ladder)
#: always fit and the rest of the budget carries digests and diag
#: lines. The class default below is only the fallback for a caller
#: that passes no cap.
_MAX_CONTEXT_ITEMS = SystemOneConfig().max_context_items

_M_REASON = (
    "blame screen (M): unattributed gate failure — every error file "
    "outside this step's merged paths and every named symbol absent "
    "from the authored content and both parents' content; the repair "
    "rungs (merged-file edits only) cannot touch it; ladder skipped")

_D_REASON = (
    "blame adjudicated (D): the gate failure judged independent of "
    "the merged content (files outside the merged paths; decision "
    "margin met); ladder skipped")


def _authored_texts(orch, merged_paths) -> list:
    """The staged (stage-0) content of the merged paths — what this
    step actually authored, the exact bytes the ladder's rungs would
    edit. Fail-open: unreadable paths contribute nothing (the screen
    declines on missing evidence, never skips)."""
    texts: list = []
    for p in merged_paths or []:
        try:
            raw = orch.git.read_stage_blob(p, 0)
        except Exception:  # noqa: BLE001 — advisory read
            continue
        if raw:
            texts.append(raw.decode("utf-8", errors="replace"))
    return texts


def _parent_texts(both_sides) -> list:
    """The stage-2/3 capture's sides — the two parents' whole files
    for every both-sided merged path (0127's law: a symbol a parent
    carries and the merge dropped is IN the merge's power to
    restore)."""
    texts: list = []
    for sides in (both_sides or {}).values():
        for t in sides:
            if t:
                texts.append(t.decode("utf-8", "replace")
                             if isinstance(t, bytes) else t)
    return texts


def _build_question(diag, merged, authored, parents, verdict,
                    max_items=None):
    """The D question (decision_seats stays pure; this assembles the
    seat's evidence into its ONE choice question). Returns the
    DecisionQuestion.

    TRIAL-R100-b: the context is built TO FIT the decision seat's
    transport cap (``max_context_items``, 12 by default —
    duckdb-0497/R99 and once more on R100: the template-chain class
    carried 24 items and D ABSTAINED with too_many_context_items on
    exactly the band it judges; fail-open held both times). The
    framing (3), the screen's verdict (1), and the ladder line (1)
    are load-bearing; the diag lines trim from the tail (the
    chain's errors repeat); the digests cap at one merged + two
    parents, and their unused slots return to the diag budget. The
    trim count rides the verdict line — the note never costs an
    item. Under-filling a raised cap is the safe direction."""
    from capybase.decisions import DecisionQuestion
    skip_key = "failure_independent_of_merge"
    run_key = "failure_may_trace_to_merge"
    cap = max(5, int(max_items) if max_items is not None else _MAX_CONTEXT_ITEMS)
    diag_lines = [f"  {ln[:200]}" for ln in (list(diag or [])[:12])]
    merged_digests = [
        f"  merged[{i}] (the authored content's digest): "
        f"{_digest(t, _REGION_DIGEST_CHARS)}"
        for i, t in enumerate(authored or [])]
    parent_digests = [
        f"  parent[{i}] (a parent's whole-file digest): "
        f"{_digest(t, _REGION_DIGEST_CHARS)}"
        for i, t in enumerate(parents or [])]
    # framing(3) + verdict(1) + ladder(1) = 5 fixed items; fit digests
    # (up to 1 merged + 2 parent) and give remaining slots to diag lines,
    # keeping len(state) <= cap even when cap is configured below default.
    avail = cap - 5
    # Reserve at least 1 diag slot when diag_lines is non-empty and avail >= 1
    # so tight caps still carry an error line.
    diag_floor = 1 if (diag_lines and avail >= 1) else 0
    digest_budget = max(0, avail - diag_floor)
    keep_md = merged_digests[:min(1, digest_budget)]
    keep_pd = parent_digests[:min(2, max(0, digest_budget - len(keep_md)))]
    n_diag = max(0, avail - len(keep_md) - len(keep_pd))
    keep_diag = diag_lines[:n_diag]
    dropped = ((len(diag_lines) - len(keep_diag))
               + (len(merged_digests) - len(keep_md))
               + (len(parent_digests) - len(keep_pd)))
    trim_note = (f" [{dropped} context line(s) trimmed to the seat cap]"
                 if dropped else "")
    state = [
        "fork: a rebase step's gate failed and the repair ladder is "
        "about to run; you are asked ONE question first — whether "
        "that ladder could plausibly clear this failure at all",
        f"files this step merged (the ladder's ONLY edit surface): "
        f"{', '.join(merged) if merged else '(none)'}",
        "the gate's error lines (verbatim, bounded):",
    ]
    state.extend(keep_diag)
    state.append(
        f"the deterministic screen checked every symbol these errors "
        f"name ({', '.join(verdict['symbols']) or 'none parsed'}) "
        f"against the authored and parent content and DECLINED: "
        f"{verdict['why']}{trim_note}")
    state.extend(keep_md)
    state.extend(keep_pd)
    state.append(
        "what the ladder would try: micro-CEGIS and the causal loop "
        "patch the MERGED files only; the stall fork takes whole "
        "merged-file frames — none of them edits a file outside the "
        "merged paths")
    return DecisionQuestion(
        text=(
            "A rebase step's build gate failed with the errors shown. "
            "The failing files are outside the files this step merged "
            "— the repair ladder can only edit the merged files. "
            "Judging from the error lines, the authored content, and "
            "both parents' content: could changes to the MERGED "
            "files' content plausibly clear this failure (for "
            "example, an error names a symbol a parent's version "
            "defines and the merge dropped or misplaced it) — or is "
            "the failure independent of anything the merge authored "
            "(an API-era gap, a stale sibling, a tree defect)? If in "
            "doubt, answer that it may trace to the merge — the "
            "ladder then runs exactly as it would without this "
            "question."),
        options=[skip_key, run_key],
        criteria_descriptions={
            skip_key: (
                "skip the repair ladder and escalate at once: the "
                "failure cannot be repaired by merged-file edits "
                "and does not implicate the merge's content; the "
                "case escalates immediately with a stamped reason "
                "(the verdict is unchanged — only the wall time is)"),
            run_key: (
                "let the repair ladder run exactly as it would "
                "without this question: the failure may trace to "
                "content the merge authored or dropped, and the "
                "ladder's merged-file edits may clear it"),
        },
        context=state,
        allow_none=True,
        key="blame_adjudication",
    )


def blame_ladder_skip(orch, result, both_sides) -> "str | None":
    """The orchestrator call site's whole body (RF-811: the
    orchestrator stays thin). Returns the stamped escalation reason
    when the ladder is SKIPPED, None when the ladder runs as today.

    Order: M (deterministic, no wire) first; D (ONE ask) only on M's
    residue band — the screen passed the file checks and found
    evidence, but a named symbol sits inside the merge's power
    (that is precisely the judgment M cannot make). Every D decline
    — flag off, no client, transport error, abstention, malformed
    echo, probability-margin failure — leaves the ladder running,
    byte-identical to today."""
    from capybase.verification import blame_screen_verdict
    feats = getattr(getattr(orch, "config", None), "features", None)
    if feats is None or not getattr(feats, "blame_screen", False):
        return None
    diag = list(getattr(orch, "_seam_entry_diagnostics", None) or [])
    if not diag:
        # TRIAL-R95-a: the RAW-gate fallback. The seam capture reads the
        # attributed list, and for sibling-only failures that list is
        # empty: the capture is EMPTY and the screen starved
        # (duckdb-0204: the V1_4_5 era pocket, six gate
        # rounds, the first live contact declined at
        # no_parseable_error_files). Baseline-era errors are the
        # STRONGEST M case — their symbols predate the merge — so the
        # screen falls back to the gate's raw error lines. Safety is
        # unchanged: the band checks (files outside merged paths,
        # symbol absence) gate the skip exactly as before; a raw line
        # naming a merged file declines to the ladder. This fallback
        # is M+D's input ALONE — the seam's other consumers never see
        # it.
        diag = list(getattr(orch, "_last_gate_error_lines", None) or [])
    if not diag:
        return None
    # A line passed on unread names no location: the suite failed in a
    # format its reader knows not, and the output's failure-shaped lines
    # ride the record for a repair to read — never this screen.
    from capybase.suite_output import UNREAD_SUITE_PREFIX
    diag = [d for d in diag if not str(getattr(d, "message", d)).startswith(
        UNREAD_SUITE_PREFIX)]
    if not diag:
        return None
    # An error the gate itself attributed to a merged path is a
    # merged-file error whatever path it prints. A build that compiles a
    # generated amalgamation reports the artifact's name, and the gate's
    # attribution localizes the error to the merged source (FU-PH15-1b: the
    # repair ladder runs). The screen read the printed path, called the
    # error outside the merge, and the adjudication skipped a ladder that
    # edits that source (sqlite-history-0025: errors in sqlite3.c,
    # attributed to src/main.c). The screen declines; the ladder runs.
    _attributed = {str(getattr(d, "message", d)) for d in
                   (getattr(orch, "_last_attributed_merge_errors", None)
                    or [])}
    if _attributed and any(str(getattr(d, "message", d)) in _attributed
                           for d in diag):
        try:
            orch.journal.emit("blame_screen", {
                "outcome": "declined",
                "why": "error_attributed_to_merged_path",
                "files": [], "symbols": [],
            }, step_index=getattr(orch, "step", None))
        except Exception:  # noqa: BLE001 — journaling is advisory
            pass
        return None
    merged = orch._step_merged_paths(result)
    authored = _authored_texts(orch, merged)
    parents = _parent_texts(both_sides)
    verdict = blame_screen_verdict(diag, merged, authored, parents)
    try:
        orch.journal.emit("blame_screen", {
            "outcome": "skip" if verdict["skip"] else "declined",
            "why": verdict["why"],
            "files": verdict["files"][:8],
            "symbols": verdict["symbols"][:12],
        }, step_index=getattr(orch, "step", None))
    except Exception:  # noqa: BLE001 — journaling is advisory
        pass
    if verdict["skip"]:
        return _M_REASON
    # D's band: exactly M's residue — the file checks held (no
    # merged-file error, evidence present) and EITHER a symbol parsed
    # inside the merge's power (the 0501 shape) OR no quoted symbol
    # parsed at all (TRIAL-R94-a: the template-instantiation chain —
    # stl_construct-rooted backtraces, 0316/0326's class; M has no
    # absence proof to make, but the files are provably outside the
    # merged paths and the raw lines ride the question verbatim). Any
    # other decline is not D's to adjudicate (no evidence to present,
    # or the failure names a merged file outright — the ladder's own
    # territory).
    if not getattr(feats, "blame_adjudication_decision", False):
        return None
    if not (verdict["why"].startswith("symbol_in_merge_power:")
            or verdict["why"] == "files_outside_no_symbols"):
        return None
    sig = (getattr(orch, "step", None),
           tuple(verdict["files"]), tuple(verdict["symbols"]))
    latch = getattr(orch, "_blame_asked", None)
    if latch is None:
        latch = orch._blame_asked = set()
    if sig in latch:
        return None
    _so_cfg = getattr(getattr(orch, "config", None), "systemone", None)
    _cap = getattr(_so_cfg, "max_context_items", None)
    question = _build_question(
        diag, merged, authored, parents, verdict, max_items=_cap)
    outcome = None
    choice = None
    try:
        from capybase.decisions import ask_question
        # the session's ONE client (the shared budget/cache) — never a
        # private build (a per-seat client split the session ceiling
        # and the replay cache sevenfold)
        client = getattr(orch, "_decision_client", None)
        outcome = ask_question(
            client, question, unit_key=f"blame:step{sig[0]}")
        if (outcome is not None and outcome.ok
                and outcome.answer is not None
                and outcome.answer.choice in question.allowed_answers()):
            choice = outcome.answer.choice
            from capybase.decision_seats import boundary_margin_ok
            probs = getattr(outcome.answer, "probabilities", None)
            if choice == "failure_independent_of_merge" and not (
                    boundary_margin_ok(probs, chosen_key=choice)):
                choice = None  # RR56-07: a near-tie never skips
        latch.add(sig)
    except Exception:  # noqa: BLE001 — the seat is fail-open
        choice = None
    try:
        orch.journal.emit("blame_adjudication", {
            "outcome": ("skipped_ladder" if choice
                        == "failure_independent_of_merge"
                        else "ladder_runs"),
            "choice": choice,
            "error": (getattr(outcome, "error", None)
                      if outcome is not None and not outcome.ok else None),
        }, step_index=getattr(orch, "step", None))
    except Exception:  # noqa: BLE001 — journaling is advisory
        pass
    if choice == "failure_independent_of_merge":
        return _D_REASON
    return None
