"""M13-8 (S30-59): ROUTING FEATURES WITH EXPLICIT PHASE NAMING —
the feature vocabulary for routing decisions, phase-tagged so the
offline learner cannot mis-pair.

THE PHASE LAW: PRE-CANDIDATE features reference ORIGINAL-SERIES
relationships only — later_commit_touches_topic_region,
later_commit_touches_topic_entity, topic_dependency,
lineage_strength — never candidate-tree mappings (no candidate
exists yet at a pre-candidate decision point; the extractor's
signature takes only plan/map/lineage inputs, so a candidate-
relative value is UNREPRESENTABLE in this phase). POST-CANDIDATE
features — next_commit_clean_under_candidate,
candidate_downstream_preserved, candidate_continuity_unknown_count
— are candidate-relative and may only affect LATER decisions.

THE REMAINING-STACK NOTE (the registration's anti-overcaution
clause): the whole remaining series is KNOWN at rebase time — a
pre-candidate feature counting touches from ALL later commits
(deep ones included) is legitimate series evidence, NOT future
leakage; leakage would be using information produced AFTER the
routing decision being trained (a candidate's outcome, a replay's
result). The phase tag is exactly that boundary.

topic_dependency's value is the TRICHOTOMY KIND STRING, never a
flattened number — UNKNOWN is its own value, not a midpoint.
projected_residual_count is deliberately ABSENT from this seed: it
arrives with orchestrator adoption (the residual vocabulary lives
in the acceptance funnel), and a permanently-None feature would be
noise. require_phase() is the mis-pair guard: a decision point
declares its phase and any feature from another phase refuses
loudly.
"""

from __future__ import annotations

from dataclasses import dataclass

from capybase.continuity import ContinuityAssessment
from capybase.lookahead import (
    ALREADY_SATISFIED,
    AMBIGUOUS,
    BUDGET_EXHAUSTED,
    CLEAN,
    CONFLICT,
)
from capybase.series_plan import (
    AUTHORITATIVE,
    DEPENDENT,
    NO_KNOWN_DEPENDENCY,
    SENSITIVE,
    UNKNOWN,
)

#: the phase vocabulary (closed)
PRE_CANDIDATE = "pre_candidate"
POST_CANDIDATE = "post_candidate"

#: the no-next-commit boundary value for topic_dependency (known
#: absence — deliberately not None, which means unknown)
NO_LATER_COMMIT = "NO_LATER_COMMIT"

_PHASES = (PRE_CANDIDATE, POST_CANDIDATE)


class PhaseViolation(ValueError):
    """A feature from another phase reached a decision point."""


@dataclass
class RoutingFeature:
    """One routing feature: name, value (None = unknown), phase,
    and provenance — the audit trail naming the artifact and
    evidence that produced it."""

    name: str
    value: object
    phase: str                  # PRE_CANDIDATE | POST_CANDIDATE
    provenance: str


def pre_candidate_features(plan, dmap, i,
                           lineage=None, tree_oid: str = ""
                           ) -> list[RoutingFeature]:
    """ORIGINAL-SERIES features for the routing decision at replay
    position i. The signature carries no candidate artifact — a
    candidate-relative value is unrepresentable in this phase."""
    if not 0 <= i < len(plan.commits):
        raise ValueError(f"replay position {i} outside the series")
    if dmap.commit_sha != plan.commits[i].sha:
        raise ValueError(
            "the map was built at a different position than i")
    sensitive = [r for r in dmap.regions
                 if dmap.sensitivity(r) == SENSITIVE]
    unknown_n = len([r for r in dmap.regions
                     if dmap.sensitivity(r) == UNKNOWN])
    features = [
        RoutingFeature(
            name="later_commit_touches_topic_region",
            value=len(sensitive),
            phase=PRE_CANDIDATE,
            provenance=(f"downstream_map:SENSITIVE_regions="
                        f"{len(sensitive)}"
                        + (" (LOWER BOUND — sensitivity gaps exist)"
                           if unknown_n else "")
                        + " (touches from ALL later commits — the "
                          "stack is known at rebase time)")),
        RoutingFeature(
            name="later_commit_touches_topic_entity",
            value=len([r for r in sensitive if r.startswith("sym:")]),
            phase=PRE_CANDIDATE,
            provenance="downstream_map:SENSITIVE_symbol_regions"),
        # the gap is its own signal: sensitivity-UNKNOWN regions
        # (a hidden toucher may exist) never silently vanish from
        # the feature vector — the learner sees the lower-bound
        # condition explicitly
        RoutingFeature(
            name="region_sensitivity_unknown_count",
            value=unknown_n,
            phase=PRE_CANDIDATE,
            provenance=("downstream_map:sensitivity_unknown_regions"
                        " (the touch counts above are lower bounds"
                        " when this is > 0)")),
    ]
    if i + 1 < len(plan.commits):
        edge = plan.dependency(plan.commits[i + 1].sha,
                               plan.commits[i].sha)
        kind = edge.kind
        if kind not in (DEPENDENT, NO_KNOWN_DEPENDENCY, UNKNOWN):
            kind = UNKNOWN   # the value domain stays closed — a
                             # drifted kind reads UNKNOWN, loudly
                             # conservatively, never an open value
        features.append(RoutingFeature(
            name="topic_dependency",
            value=kind,       # the trichotomy string — UNKNOWN is
                              # its own value, never a midpoint
            phase=PRE_CANDIDATE,
            provenance=(f"series_plan:dependency("
                        f"{plan.commits[i + 1].sha[:8]}->"
                        f"{plan.commits[i].sha[:8]}):"
                        f"{len(edge.evidence)}_evidence")))
    else:
        features.append(RoutingFeature(
            name="topic_dependency",
            value=NO_LATER_COMMIT,   # known absence, not unknown
            phase=PRE_CANDIDATE,
            provenance="series_plan:series_end"))
    # RR29-89: the vector is FIXED per phase (the module's own
    # RR23-33 law; the post-candidate phase already emits sentinels
    # instead of dropping) — lineage_strength always emits, with
    # None as the documented UNDECIDABLE encoding when the store,
    # the tree anchor, or the entries are absent (a ragged 3-or-4
    # row crashes or mis-aligns the M13-8 learner's batches).
    if lineage is not None and tree_oid:
        entries = lineage.entries()
        if entries:
            # no tree anchor -> the strength is UNDECIDABLE, not
            # zero: every proven entry would read STALE against ""
            # and the feature would emit a confident fake 0.0 (the
            # falsy-trap law, feature edition).
            proven_n = sum(
                1 for e in entries
                if lineage.authority(e, tree_oid) == AUTHORITATIVE)
            features.append(RoutingFeature(
                name="lineage_strength",
                value=proven_n / len(entries),
                phase=PRE_CANDIDATE,
                provenance=(f"lineage_store:proven={proven_n}/"
                            f"total={len(entries)}@tree")))
        else:
            features.append(RoutingFeature(
                name="lineage_strength", value=None,
                phase=PRE_CANDIDATE,
                provenance="lineage_store:empty"))
    else:
        features.append(RoutingFeature(
            name="lineage_strength", value=None,
            phase=PRE_CANDIDATE,
            provenance="lineage_store:undecidable"
                       f"({'store' if lineage is None else 'anchor'})"))
    return features


def post_candidate_features(
        continuity: ContinuityAssessment,
        lookahead=None) -> list[RoutingFeature]:
    """CANDIDATE-RELATIVE features — for LATER decisions only (the
    candidate exists; the dry run ran under it)."""
    features = [
        RoutingFeature(
            name="candidate_downstream_preserved",
            value=continuity.rung_value(),
            phase=POST_CANDIDATE,
            provenance="continuity:preserved_count"),
        RoutingFeature(
            name="candidate_continuity_unknown_count",
            value=len(continuity.unknown),
            phase=POST_CANDIDATE,
            provenance="continuity:unknown_count"),
    ]
    if lookahead:
        first = lookahead[0].classification
        if first in (CLEAN, ALREADY_SATISFIED):
            clean = True
        elif first == CONFLICT:
            clean = False
        else:   # AMBIGUOUS | BUDGET_EXHAUSTED — undecidable
            clean = None
        features.append(RoutingFeature(
            name="next_commit_clean_under_candidate",
            value=clean,
            phase=POST_CANDIDATE,
            provenance=(f"lookahead:{first}@"
                        f"{lookahead[0].commit[:8]}")))
    else:
        # RR23-33: the feature space is FIXED per phase — dropping
        # it at the series tail made terminal commits emit 2
        # post-candidate features where intermediate emit 3, and
        # any batched consumer (the offline learner, the routing
        # table) met a ragged column set. Known absence carries the
        # NO_LATER_COMMIT sentinel (the topic_dependency series-end
        # law: known absence, not unknown — None already means
        # UNDECIDABLE via the AMBIGUOUS/BUDGET leg above).
        features.append(RoutingFeature(
            name="next_commit_clean_under_candidate",
            value=NO_LATER_COMMIT,
            phase=POST_CANDIDATE,
            provenance="series_plan:series_end"))
    return features


def require_phase(features: list[RoutingFeature],
                  phase: str) -> list[RoutingFeature]:
    """The mis-pair guard: a decision point declares its phase; any
    feature from another phase refuses loudly (the offline learner
    cannot train across the boundary by accident)."""
    if phase not in _PHASES:
        raise ValueError(f"unknown phase {phase!r}")
    for f in features:
        if f.phase != phase:
            raise PhaseViolation(
                f"feature {f.name!r} is {f.phase} but the decision "
                f"point requires {phase}")
    return features
