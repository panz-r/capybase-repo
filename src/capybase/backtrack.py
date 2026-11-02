"""M13-13 (S30-64): SELECT BACKTRACK ORIGINS — the operational
walk and the origin ranking.

THE WALK: backward from the failing replay item, collecting
commit-bearing items — FIVE, or up to the FIRST speculation
barrier, whichever comes first (a barrier is any todo operation
that cannot be safely and deterministically reproduced inside the
isolated speculative environment; the caller supplies them; an
origin beyond the barrier is ineligible however strongly
implicated).

THE RANKING (the registration's order): interaction evidence
first (PROVEN outranks PLAUSIBLE), then proximity (nearer the
failure replays cheaper), then expected replay cost (the count of
intervening retained choice points — each is a re-resolution
seat), then the stored-alternative preference (an existing unused
EXPLICIT alternative beats on-demand generation), then input
order (stable). NO_KNOWN is SKIPPED — examined, no path, no
origin. UNKNOWN is skipped too: undecidable evidence opens no
backtracking effort (the interaction gate's spirit).

RR21-29 OBSERVATION (registered, behavior unchanged): proximity
over DISTINCT commits is injective (each commit holds one plan
position), so comparisons always resolve on evidence or proximity
and the cost / stored-alternative legs are computed but never
decisive — deliberately kept: proximity-first is the PINNED law
(the stored-alternative pin's docstring says so verbatim), and the
later criteria await a non-injective ranking shape (multiple
records per commit, or horizon bucketing) — an owner decision,
not a silent reorder.

THE PROBE DISPOSITION: a PROVEN selection's counterfactual already
held ("counterfactual_held"); a PLAUSIBLE selection whose
implicated relationship is testable within the bounded dry-replay
horizon (path length <= 2, M13-5's bound) gets the CHEAP
counterfactual probe ("within_horizon"); anything deeper enters
ONE budgeted linear speculative replay directly
("direct_linear_speculation") — an invented five-commit probe
duplicating M13-B is unrepresentable here.

An origin without a stored unused alternative is marked for
ON-DEMAND generation (git-clean/single-result origins).
"""

from __future__ import annotations

from dataclasses import dataclass, field

from capybase.attribution import (
    NO_KNOWN,
    PLAUSIBLE_INTERACTION,
    PROVEN_INTERACTION,
    UNKNOWN_LEVEL,
)

#: the operational walk's depth cap: five commit-bearing items
MAX_DEPTH = 5

#: the dry-replay horizon (M13-5's two-commit bound)
_PROBE_HORIZON = 2

#: the probe dispositions (closed)
COUNTERFACTUAL_HELD = "counterfactual_held"
WITHIN_HORIZON = "within_horizon"
DIRECT_LINEAR_SPECULATION = "direct_linear_speculation"


def eligible_suffix(plan, escalation_position: int, barriers=()
                    ) -> tuple:
    """The operational walk: (suffix shas, stopped_by) — stopped_by
    is 'depth_cap' | 'barrier' | 'exhausted'. The suffix is
    NEAREST-FIRST (escalation-1, escalation-2, ...): consumers
    computing replay distance should use positions, not list
    order."""
    # RR26-28: the position is an INDEX — a bool is an int in Python
    # and True silently read as position 1
    if (isinstance(escalation_position, bool)
            or not isinstance(escalation_position, int)):
        raise TypeError(
            f"replay position must be an integer index, got "
            f"{escalation_position!r}")
    if not 0 <= escalation_position < len(plan.commits):
        raise ValueError(
            f"replay position {escalation_position} outside the "
            "series")
    barrier_set = set(barriers)
    suffix: list = []
    i = escalation_position - 1
    while i >= 0 and len(suffix) < MAX_DEPTH:
        sha = plan.commits[i].sha
        if sha in barrier_set:
            return tuple(suffix), "barrier"
        suffix.append(sha)
        i -= 1
    if len(suffix) == MAX_DEPTH and i >= 0:
        return tuple(suffix), "depth_cap"
    return tuple(suffix), "exhausted"


@dataclass
class OriginSelection:
    """The walk's outcome and the chosen origin."""

    selected: object = None         # the AttributionRecord, or None
    stopped_by: str = ""            # depth_cap | barrier | exhausted
    skipped: list = field(default_factory=list)   # (record, reason)
    refused: list = field(default_factory=list)   # (record, reason)
    probe: str = ""                 # the closed disposition set
    on_demand: bool = False         # no stored unused alternative
    distance: int = 0               # replay distance to the failure


def select_origin(plan, records, escalation_position: int,
                  choice_points=(), barriers=()) -> OriginSelection:
    """Walk, filter, rank — and name the probe disposition."""
    pos = {c.sha: i for i, c in enumerate(plan.commits)}
    # RR26-28: both iterables materialize ONCE — the barriers feed
    # eligible_suffix AND the barrier_pos walk below (a generator
    # exhausted by the first read left barrier_pos None and refusals
    # misattributed "outside the eligible suffix" where the honest
    # reason names the barrier); the choice_points feed alt_items AND
    # the cost term of the ranking key (an exhausted stream read as
    # cost 0 for EVERY candidate, nullifying the criterion).
    barriers = tuple(barriers)
    choice_points = tuple(choice_points)
    suffix, stopped_by = eligible_suffix(
        plan, escalation_position, barriers)
    eligible = set(suffix)
    # the FIRST barrier backward (largest position below the
    # escalation), for honest refusal reasons
    barrier_pos = max((pos[b] for b in barriers
                       if b in pos and pos[b] < escalation_position),
                      default=None)

    skipped, refused, pool = [], [], []
    for rec in records:
        rpos = pos.get(rec.replay_item)
        if rpos is None or rpos >= escalation_position:
            refused.append((rec, "not an earlier replay item"))
            continue
        if rec.replay_item not in eligible:
            # RR17-52: a record AT the barrier is excluded BY the
            # barrier (the walk stops before appending it) — its
            # honest reason names the barrier, not the depth cap it
            # never hit; and the depth-cap parenthetical renders
            # only when the walk actually stopped by the cap
            if barrier_pos is not None and rpos <= barrier_pos:
                refused.append((rec, "beyond the first speculation "
                                      "barrier"))
            else:
                cap = (f" (depth cap {MAX_DEPTH})"
                       if stopped_by == "depth_cap" else "")
                refused.append(
                    (rec, f"outside the eligible suffix — the "
                          f"operational walk stopped by "
                          f"{stopped_by}{cap}"))
            continue
        if rec.level == NO_KNOWN:
            skipped.append((rec, "NO_KNOWN — examined, no path"))
            continue
        if rec.level == UNKNOWN_LEVEL:
            skipped.append((rec, "UNKNOWN — undecidable evidence "
                                 "opens no backtracking effort"))
            continue
        if rec.level not in (PROVEN_INTERACTION,
                             PLAUSIBLE_INTERACTION):
            # WHITELIST admission, never blacklist fall-through: a
            # garbage or future attribution level must not silently
            # rank as PLAUSIBLE-equivalent
            skipped.append((rec, f"unrecognized attribution level "
                                 f"{rec.level!r} — the closed "
                                 f"vocabulary"))
            continue
        pool.append(rec)

    alt_items = {p.replay_item for p in choice_points
                 if getattr(p, "alternatives", None)}

    def _key(rec):
        evidence = 0 if rec.level == PROVEN_INTERACTION else 1
        proximity = escalation_position - pos[rec.replay_item]
        cost = sum(
            1 for p in choice_points
            if pos.get(p.replay_item, -1) > pos[rec.replay_item]
            and pos.get(p.replay_item, -1) < escalation_position)
        return (evidence, proximity, cost,
                0 if rec.replay_item in alt_items else 1)

    pool.sort(key=_key)            # stable: input order last
    result = OriginSelection(stopped_by=stopped_by,
                             skipped=skipped, refused=refused)
    if not pool:
        return result
    selected = pool[0]
    result.selected = selected
    result.distance = (
        escalation_position - pos[selected.replay_item])
    result.on_demand = selected.replay_item not in alt_items
    if selected.level == PROVEN_INTERACTION:
        result.probe = COUNTERFACTUAL_HELD
    else:
        # the horizon is measured in REPLAY DISTANCE (commits the
        # speculative replay must cross), not dependency-path hops
        # — a direct edge across four commits is still four commits
        # of replay
        result.probe = (WITHIN_HORIZON
                        if result.distance <= _PROBE_HORIZON
                        else DIRECT_LINEAR_SPECULATION)
    return result
