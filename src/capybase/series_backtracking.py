"""M13-20 (S30-71): EVALUATION AND THE TEN PERMANENT FIXTURES —
the session driver composing the registered state machine
(escalation -> snapshot -> attribution -> origin selection ->
speculative branches -> adoption / the exact original), plus the
closed METRICS vocabulary and the PAIRED-run hygiene rule.

THE STATE MACHINE (the registration, verbatim order): ordinary
replay exhausts Cj -> the eligibility gate (environment/toolchain/
budget/unsupported-todo -> NO backtrack, the original reported;
no interaction evidence -> suppressed_no_interaction) ->
attribution over the prior choice points -> origin selection
within the walk, never across a barrier -> speculative branches
(genuinely novel, currently valid; the visited-state machinery;
the under-budget) -> a passing branch rescues (past Cj); every
branch failing -> the EXACT original escalation + the audit. No
speculative "better failure" ever escapes: a branch that fails
BEFORE the original point counts and terminates (no recursion —
select_origin runs ONCE per session, structurally).

THE METRICS (closed): the registration's seventeen, with
SPECULATION_COST_PER_RESCUE derived (total speculative cost /
series completed — None when nothing completed, never a fake 0)
and SERIES RESCUED reserved for completing the ENTIRE rebase
(C4 rescued then C5 permanently escalating is never a rescued
series).

THE PAIRED-RUN HYGIENE RULE: rescue claims require ON/OFF runs
under IDENTICAL correctness policy — OFF escalates at Cj while ON
gets past Cj (rescued), and ON subsequently finishing the whole
series is its own, stronger metric.
"""

from __future__ import annotations

from dataclasses import dataclass, field, fields

from capybase.attribution import (
    NO_KNOWN,
    backtracking_eligible,
)
from capybase.backtrack import select_origin
from capybase.search_history import (
    Budget,
    BudgetExhausted,
    SeriesSearchHistory,
    branch_key,
)
from capybase.speculative import (
    BRANCH_PASSED,
    FLOOR_REFUSED as BRANCH_FLOOR_REFUSED,
    NO_DISTINCT_ALTERNATIVE,
    SpeculativeBranch,
)

#: the outcome vocabulary (closed)
ORIGINAL_ESCALATION = "original_escalation"
RESCUED = "rescued"


@dataclass
class BacktrackingMetrics:
    """The closed metric vocabulary — every field defaults to a
    real zero (nothing happened), never a missing None."""

    interaction_attributions: int = 0
    choice_points_considered: int = 0
    implicit_git_points_expanded: int = 0
    backtracks_attempted: int = 0
    backtracks_succeeded: int = 0
    escalations_rescued_by_backtracking: int = 0
    series_completed_after_backtracking: int = 0
    backtrack_depth: int = 0
    commits_replayed: int = 0
    extra_wall_time: float = 0.0
    extra_model_calls: int = 0
    negative_interaction_findings: int = 0
    backtrack_suppressed_no_interaction: int = 0
    backtrack_suppressed_barrier: int = 0
    alternatives_rejected_current_policy: int = 0
    speculative_branches_failed_before_original_point: int = 0
    total_speculative_cost: float = 0.0

    def as_dict(self) -> dict:
        # RR24-04: the DERIVED ratio rides the export — fields(self)
        # cannot see methods, and every telemetry sink serializing
        # as_dict() dropped the too-expensive detector entirely (the
        # one number the vocabulary exists to feed). None when
        # nothing completed, per the method's own honest-None law.
        d = {f.name: getattr(self, f.name) for f in fields(self)}
        d["speculation_cost_per_rescue"] = \
            self.speculation_cost_per_rescue()
        return d

    def speculation_cost_per_rescue(self) -> "float | None":
        """The too-expensive detector: total speculative cost /
        series completed. None when nothing completed — a fake 0.0
        would read as free."""
        if self.series_completed_after_backtracking == 0:
            return None
        return (self.total_speculative_cost
                / self.series_completed_after_backtracking)


@dataclass
class SessionReport:
    outcome: str                    # ORIGINAL_ESCALATION | RESCUED
    reason: str = ""
    metrics: BacktrackingMetrics = field(
        default_factory=BacktrackingMetrics)
    selected_origin: object = None


def run_backtracking_session(
        plan, escalation_position: int, disposition: str,
        interaction_evidence: bool = False,
        records=(), choice_points=(), barriers=(),
        alternatives_for=None, generated_alternative=None,
        branch_runner=None, budget: "Budget | None" = None,
        history: "SeriesSearchHistory | None" = None,
        counterexample_fingerprint: str = ""
        ) -> SessionReport:
    """The registered state machine over the seeded modules.
    alternatives_for(origin_sha) -> [(fingerprint, tree, floor)];
    generated_alternative is the ON-DEMAND realization for an
    implicit (git-clean) origin; branch_runner(origin_position,
    fingerprint, tree) -> SpeculativeBranch."""
    m = BacktrackingMetrics()
    eligible, reason = backtracking_eligible(
        disposition, interaction_evidence)
    if not eligible:
        if "interaction gate" in reason:
            m.backtrack_suppressed_no_interaction = 1
        return SessionReport(
            outcome=ORIGINAL_ESCALATION, reason=reason, metrics=m)
    m.interaction_attributions = len(records)
    m.choice_points_considered = len(choice_points)
    m.negative_interaction_findings = sum(
        1 for r in records if r.level == NO_KNOWN)
    selection = select_origin(
        plan, list(records), escalation_position,
        choice_points=choice_points, barriers=barriers)
    if any("barrier" in why for _, why in selection.refused):
        m.backtrack_suppressed_barrier = 1
    if selection.selected is None:
        return SessionReport(
            outcome=ORIGINAL_ESCALATION,
            reason="no eligible origin within the walk",
            metrics=m)
    origin = selection.selected
    m.backtrack_depth = selection.distance
    alts = list((alternatives_for or
                 (lambda sha: []))(origin.replay_item))
    if not alts and generated_alternative is not None:
        m.implicit_git_points_expanded = 1   # git-clean origin,
        alts = [generated_alternative]       # on-demand generation
    if alts and branch_runner is None:
        # loud and BEFORE any budget spends — a mid-loop
        # NoneType-not-callable would burn the budget first
        raise ValueError(
            "alternatives exist but no branch_runner was "
            "supplied — refusing before spending")
    hist = history if history is not None else SeriesSearchHistory()
    bud = budget if budget is not None else Budget(64)
    for fingerprint, tree, floor in alts:
        key = branch_key(origin.replay_item, fingerprint,
                         escalation_position,
                         counterexample_fingerprint)
        if hist.seen(key):
            continue
        try:
            bud.spend()
        except BudgetExhausted:
            return SessionReport(
                outcome=ORIGINAL_ESCALATION, reason="budget "
                "exhausted — the original escalation, never "
                "partial adoption", metrics=m)
        m.backtracks_attempted += 1
        branch = branch_runner(
            escalation_position - selection.distance,
            fingerprint, tree)
        # RR33-28 (leg 1): NO_DISTINCT_ALTERNATIVE replayed nothing
        # and failed nothing (the novelty gate refused BEFORE any
        # work) — the flat path below counted it a failure-before-
        # original-point, a counter asserting a failure that never
        # ran, and charged the too-expensive detector a unit.
        if branch.outcome == NO_DISTINCT_ALTERNATIVE:
            continue
        # RR-F-37: EVERY executed branch records — the session-wide
        # memory's contract (the sibling loop run_speculative_search
        # records; without this, a later session reconsidering the
        # origin re-ran the disproven alternative — budget burned on
        # the already-refuted). PASSED branches record too: after an
        # adoption, a later failure at a NEW position (a new key) may
        # legitimately reconsider, but the prior attempt stays
        # VISIBLE for duplicate/loop detection. RR24-05: the record
        # is seen-gated — the loop-top check does NOT cover a runner
        # that records ITS OWN attempt mid-flight through the public
        # observe_failure seat (the exact scenario RR20-40 fixed in
        # the sibling loop; probe pre-fix: the unconditional record
        # raised ValueError and killed the whole session).
        if not hist.seen(key):
            hist.record(key, origin.replay_item, branch.outcome)
        m.commits_replayed += len(branch.steps)
        # RR33-28 (leg 2): the cost is the branch's OWN work — the
        # commits it actually replayed, floored at one for the
        # replayed-but-empty shapes. The flat 1.0 fed the
        # too-expensive detector branch COUNT, not cost ("a fake
        # zero for work that ran is a lie the ledger must not
        # hold" — the symmetric lie: fake units for work that
        # didn't).
        m.total_speculative_cost += max(1.0, float(len(branch.steps)))
        if branch.outcome == BRANCH_FLOOR_REFUSED:
            m.alternatives_rejected_current_policy += 1
            continue
        if branch.outcome == BRANCH_PASSED:
            m.backtracks_succeeded += 1
            # RR5-30: the closed-vocabulary rescue metric — defined
            # since the metrics class, never incremented (telemetry
            # permanently read 0 for rescued backtracking sessions).
            m.escalations_rescued_by_backtracking += 1
            return SessionReport(
                outcome=RESCUED, reason="past Cj under normal "
                "policy", metrics=m, selected_origin=origin)
        m.speculative_branches_failed_before_original_point += 1
        # NO recursion: the loop continues to the next ALTERNATIVE
        # only — select_origin already ran, once, structurally
    # RR19-04: the reason names WHAT HAPPENED — reaching here with
    # zero attempts means every alternative was dedup-skipped (any
    # executed alternative either increments or returns early:
    # PASSED, or the budget-exhausted exit), and 'every branch
    # failed' for a pass that RAN NOTHING falsifies the audit.
    if not alts:
        reason = "no candidate alternatives generated for origin"
    elif m.backtracks_attempted == 0:
        reason = ("all candidate alternatives previously evaluated "
                  "in search history")
    else:
        reason = ("every branch failed — the exact original "
                  "escalation + the audit")
    return SessionReport(
        outcome=ORIGINAL_ESCALATION,
        reason=reason,
        metrics=m, selected_origin=origin)


def run_paired(policy, run_on, run_off) -> dict:
    """THE HYGIENE RULE: rescue claims require paired runs under
    IDENTICAL correctness policy — the harness hands the ONE
    policy object to both runners (structural: there is nothing
    to "measure" about identity, so no identity key is reported).
    Each runner returns (escalated_at, completed, cost): OFF
    escalates at Cj while ON gets past Cj -> rescued; ON
    subsequently finishing the WHOLE series -> series_completed
    (the stronger, reserved meaning)."""
    off_at, off_done, _ = run_off(policy)
    on_at, on_done, on_cost = run_on(policy)
    # RR15-23: past Cj means past Cj — ON completing the whole series
    # (on_at None) OR escalating strictly LATER than OFF both got past
    # Cj; the old `on_at is None` alone read a later-escalation rescue
    # as a false negative, corrupting the backtracking telemetry.
    rescued = off_at is not None and (on_at is None or on_at > off_at)
    return {
        "rescued": rescued,
        "series_completed_after_backtracking":
            1 if (rescued and on_done) else 0,
        "speculation_cost": on_cost,
    }
