"""M13-10 (S30-61): ATTRIBUTE ESCALATIONS TO EARLIER REPLAY CHOICES
— on an ordinary escalation, AFTER current resolution/repair
genuinely exhausts itself, two questions in order:

(1) IS BACKTRACKING ATTRIBUTION EVEN ELIGIBLE? per the disposition
table: RESOLUTION_EXHAUSTED / VALIDATION_FAILURE / SEMANTIC_FAILURE
-> eligible ONLY WITH interaction evidence; ENVIRONMENT / TOOLCHAIN
-> never; BUDGET -> NEVER (a hard budget failure must never initiate
a mechanism whose purpose is to spend more budget); UNSUPPORTED
todo/execution semantics -> a speculation barrier, never;
UNSUPPORTED content/resolution shapes -> optionally eligible with
interaction evidence. An unrecognized disposition fails closed.

(2) THE FOUR ATTRIBUTION LEVELS per relevant prior choice point —
PROVEN_INTERACTION: a counterfactual replay ROOTED AT the choice
point materially changed the downstream failure; PLAUSIBLE_
INTERACTION: an evidence-backed dependency path connects the
earlier realization to the later failure; NO_KNOWN: examined, no
path; UNKNOWN: insufficient evidence.

THE ATTRIBUTION SEMANTICS (path-scoped, never sole causation):
PROVEN_INTERACTION proves the choice point's RELEVANCE TO AN
ALTERNATIVE SERIES PATH, not sole causation by that individual
resolution (M13-14 re-resolves intervening commits; C1=B with
C2'/C3' rescuing C4 proves the path-from-C1 matters, NOT that A
caused C4). True causal language is reserved for controlled
interventions holding intermediates equivalent — the learner never
trains on "C1=A caused C4". Every record carries scope=
"path_scoped" to make that structural.

Static attribution usually yields PLAUSIBLE even on strong
dependency evidence; only a materially changed failure upgrades it
to PROVEN (upgrade-only by counterfactual). An UNCHANGED
counterfactual is the strongest negative evidence — examined, the
alternative path did not change the failure — and reads NO_KNOWN.
A connection that exists only THROUGH an extraction-UNKNOWN edge
is undecidable, not absent: UNKNOWN, never NO_KNOWN.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field

from capybase.series_plan import DEPENDENT, UNKNOWN

#: the disposition classes (the eligibility table's rows, closed)
RESOLUTION_EXHAUSTED = "RESOLUTION_EXHAUSTED"
VALIDATION_FAILURE = "VALIDATION_FAILURE"
SEMANTIC_FAILURE = "SEMANTIC_FAILURE"
ENVIRONMENT = "ENVIRONMENT"
TOOLCHAIN = "TOOLCHAIN"
BUDGET = "BUDGET"
UNSUPPORTED_TODO = "UNSUPPORTED_TODO"        # speculation barrier
UNSUPPORTED_CONTENT = "UNSUPPORTED_CONTENT"  # optionally eligible

#: the four attribution levels (closed)
PROVEN_INTERACTION = "PROVEN_INTERACTION"
PLAUSIBLE_INTERACTION = "PLAUSIBLE_INTERACTION"
NO_KNOWN = "NO_KNOWN"
UNKNOWN_LEVEL = "UNKNOWN"

#: the counterfactual outcomes (caller-supplied, closed)
CHANGED = "changed"
UNCHANGED = "unchanged"
_COUNTERFACTUALS = (CHANGED, UNCHANGED)

#: THE ELIGIBILITY TABLE (closed): disposition -> rule
_ELIGIBILITY = {
    RESOLUTION_EXHAUSTED: "requires_interaction_evidence",
    VALIDATION_FAILURE: "requires_interaction_evidence",
    SEMANTIC_FAILURE: "requires_interaction_evidence",
    ENVIRONMENT: "never",
    TOOLCHAIN: "never",
    BUDGET: "never",
    UNSUPPORTED_TODO: "barrier",
    UNSUPPORTED_CONTENT: "optionally_with_interaction_evidence",
}


def backtracking_eligible(disposition: str,
                          interaction_evidence: bool = False
                          ) -> tuple:
    """The gate BEFORE any attribution effort: (eligible, reason).
    The interaction gate: no interaction evidence -> no
    backtracking effort, for every eligible row."""
    # RR26-27: the table's rows are UPPER constants by convention —
    # the disposition normalizes ONCE (strip + upper) so a
    # telemetry-cased variant reads its RULE, not 'unrecognized', and
    # the budget special-case below sees the normalized token too
    disposition = str(disposition).strip().upper()
    rule = _ELIGIBILITY.get(disposition)
    if rule is None:
        return False, (f"unrecognized disposition {disposition!r} "
                       "fails closed")
    if rule == "never":
        if disposition == BUDGET:
            return False, ("a hard budget failure must never "
                           "initiate a mechanism whose purpose is "
                           "to spend more budget")
        return False, f"{disposition} is never backtracking-eligible"
    if rule == "barrier":
        return False, ("unsupported todo/execution semantics are a "
                       "speculation barrier")
    # requires / optionally-with interaction evidence
    if not interaction_evidence:
        return False, ("the interaction gate: no interaction "
                       "evidence -> no backtracking effort")
    return True, "eligible"


def _backward_path(plan, from_sha: str, to_sha: str, kinds):
    """BFS backward over dependency edges whose kind is in `kinds`;
    returns the path [(later, earlier, evidence), ...] or None."""
    prev = {from_sha: None}
    queue = deque([from_sha])
    while queue:
        cur = queue.popleft()
        if cur == to_sha:
            break
        for cf in plan.commits:
            if cf.sha == cur or cf.sha in prev:
                continue
            edge = plan.dependencies.get((cur, cf.sha))
            if edge is not None and edge.kind in kinds:
                prev[cf.sha] = (cur, edge)
                queue.append(cf.sha)
    if to_sha not in prev:
        return None
    path, cur = [], to_sha
    while prev[cur] is not None:
        later, edge = prev[cur]
        # RR26-27: a lightweight/inferred edge may carry evidence=None
        # — list(None) crashed the whole attribution pass
        path.append((later, cur, list(edge.evidence or ())))
        cur = later
    return list(reversed(path))


def backward_dependency_path(plan, from_sha: str, to_sha: str):
    """The evidence-backed DEPENDENT-edge path (public wrapper —
    M13-11's counterexamples trace through it)."""
    return _backward_path(plan, from_sha, to_sha, {DEPENDENT})


@dataclass
class AttributionRecord:
    """One prior choice point's attribution for one escalation —
    path-scoped by construction (never sole causation)."""

    choice_point_key: tuple
    replay_item: str            # the earlier choice's item
    escalation_item: str
    level: str = UNKNOWN_LEVEL  # the four, closed — UNKNOWN until
    #                           # evidence says otherwise
    evidence: list = field(default_factory=list)
    counterfactual: str = ""    # "changed" | "unchanged" | "" (not run)
    scope: str = "path_scoped"

    def relevant(self) -> bool:
        """The selection rule: only PROVEN/PLAUSIBLE points are
        backtracking-relevant; NO_KNOWN points are ignored,
        UNKNOWN points are not guessed at."""
        return self.level in (PROVEN_INTERACTION,
                              PLAUSIBLE_INTERACTION)


def attribute_escalation(point, plan=None, escalation_item: str = "",
                         counterfactual: "str | None" = None,
                         extra_evidence=None) -> AttributionRecord:
    """Attribute one escalation to one prior choice point. The
    counterfactual outcome is caller-supplied (M13-14's speculative
    replay produces it); extra_evidence carries the seed-external
    kinds (diagnostic->candidate-edit paths, declaration/caller/
    include relationships, failed later preimages, behavioral
    counterexamples) as label strings."""
    rec = AttributionRecord(
        choice_point_key=point.key(), replay_item=point.replay_item,
        escalation_item=escalation_item)
    extra = list(extra_evidence or [])
    # RR26-27: the closed vocabulary normalizes (strip + lower) —
    # casing is not a typo; a genuine typo still refuses below
    cf = (str(counterfactual).strip().lower()
          if counterfactual is not None else None)
    if cf is not None and cf not in _COUNTERFACTUALS:
        # closed vocabulary, CHECKED not fallen through: a typo'd or
        # future outcome token must never silently read as not-run
        raise ValueError(
            f"unrecognized counterfactual outcome "
            f"{counterfactual!r} (closed set: {_COUNTERFACTUALS})")
    # the counterfactual outranks everything (upgrade-only by
    # counterfactual; unchanged is the strongest negative evidence)
    if cf == CHANGED:
        rec.level = PROVEN_INTERACTION
        rec.counterfactual = counterfactual
        rec.evidence = extra + [
            "counterfactual replay rooted at this choice point "
            "materially changed the downstream failure — relevance "
            "to an ALTERNATIVE SERIES PATH, never sole causation "
            "(the learner never trains on 'caused')"]
        return rec
    if cf == UNCHANGED:
        rec.level = NO_KNOWN
        rec.counterfactual = counterfactual
        rec.evidence = extra + [
            "counterfactual replay did not materially change the "
            "failure — examined, no interaction path"]
        return rec
    if plan is None:
        rec.level = UNKNOWN_LEVEL
        rec.evidence = ["insufficient evidence: no plan to examine"]
        return rec
    if escalation_item == point.replay_item:
        # the escalation is AT this item — its own realization is
        # the choice (maximally related, explicitly; not an
        # empty-path artifact)
        rec.level = PLAUSIBLE_INTERACTION
        rec.evidence = extra + [
            "the escalation is at this item — its own realization "
            "is the choice"]
        return rec
    path = _backward_path(plan, escalation_item,
                          point.replay_item, {DEPENDENT})
    if path is not None:
        rec.level = PLAUSIBLE_INTERACTION
        # RR26-27: the render guards the EMPTY path before path[0] —
        # the old ternary considered it one clause too late (path[0]
        # had already indexed). Unreachable through THIS function today
        # (the item-equality arm returns earlier), but the public
        # backward_dependency_path(plan, x, x) yields [] and this
        # render must honor its own defensive clause.
        chain = ([path[0][0][:8]] + [p[1][:8] for p in path]
                 if path else [])
        rec.evidence = extra + [
            # RR16-09: the path's terminal node (each edge's EARLIER
            # commit — the choice point being attributed) was dropped:
            # joining only the first element printed "C2" for the
            # single-edge path C2 -> C1.
            f"dependency path {' -> '.join(chain)}"
            + ("" if not path else
               f" (first edge evidence: "
               f"{'; '.join(path[0][2])})")]
        return rec
    # no evidence-backed path: undecidable if a connection exists
    # only THROUGH an extraction-UNKNOWN edge — never silently NO_KNOWN
    maybe = _backward_path(plan, escalation_item,
                           point.replay_item, {DEPENDENT, UNKNOWN})
    if maybe is not None:
        rec.level = UNKNOWN_LEVEL
        rec.evidence = extra + [
            "connection exists only through an extraction-UNKNOWN "
            "dependency edge — undecidable, not absent"]
        return rec
    rec.level = NO_KNOWN
    rec.evidence = extra + ["examined: no dependency path"]
    return rec


def attribute_escalation_over_points(
        disposition: str, interaction_evidence: bool,
        points, plan=None, escalation_item: str = "",
        counterfactuals=None) -> tuple:
    """THE COMPOSITION (the registration's multiplication: the
    disposition table x series interaction): the eligibility gate
    runs FIRST — an ineligible escalation yields NO records and the
    gate's reason (never a silently-empty list) — otherwise one
    AttributionRecord per prior choice point. counterfactuals maps
    a point's key to its outcome; points without one attribute
    statically."""
    ok, reason = backtracking_eligible(disposition,
                                       interaction_evidence)
    if not ok:
        return [], reason
    cf = counterfactuals or {}
    records = []
    for point in points:
        records.append(attribute_escalation(
            point, plan=plan, escalation_item=escalation_item,
            counterfactual=cf.get(point.key())))
    return records, "eligible"
