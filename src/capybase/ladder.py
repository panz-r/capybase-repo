"""M9 / SA16 (S29-313f, M9-U + M9-V): THE CHEAP-TO-EXPENSIVE
SEMANTIC LADDER — which assurance levels a candidate deserves,
decided as a PURE POLICY from the candidate's risk and the
budget: Level 0 existing tests -> 1 transplanted -> 2 cheap
probes -> 3 differential fuzzing -> 4 model-proposed -> 5
symbolic/bounded. Not every trivial merge deserves ten
minutes; not every free-form synthesis deserves less.

THE RUNGS ARE BUILT (SA1-SA15): Level 0 is the trees' own
tests, Level 1 is SA5's transplantation, Level 2 is SA8's
ranked generated probes, Level 3 is SA9's differential stream,
Level 4 is SA14's model-proposed inputs. Level 5
(symbolic/bounded) is REGISTERED and NEVER SELECTED in v1 —
no executor exists; the policy refuses to promise a rung it
cannot run.

THE RISK TABLE (the registration's vocabulary, closed):
deepening — FREEFORM_SYNTHESIS and MULTI_FILE_REPAIR target
Level 4 (the model wrote code wholesale); WEAK_MAPPING,
BEHAVIORAL_CONFLICT_SUSPECTED, and CPP_API_EVOLUTION target
Level 3. Lightening — EXACT_TRANSPORT, STRONG_PROOF, and
CLEAN_GIT_EQUIVALENT target Level 1 (cheap to verify). The
depth is the MAXIMUM over deepening factors when any are
present (deepening wins over contradiction), the Level 1 cap
when only lightening factors are present, and Level 2 (cheap
probes) for a neutral candidate.

THE BUDGET (units the caller maps from the existing
case-timeout machinery): the ladder is walked IN ORDER — no
level is skipped to reach a deeper one — and levels are kept
while the cumulative cost fits the budget. LEVEL 0 ALWAYS
RUNS: the trees already carry their tests, and a candidate
too cheap for even that is a candidate nobody looked at.
THE STOP CONDITIONS are the run loop's contract (SA21's
wiring): stop on SUFFICIENTLY_EVIDENCED or
COUNTEREXAMPLE_FOUND — a level that already found a witness
never invites a more expensive one; BUDGET_EXHAUSTED when the
trim bit; ALL_LEVELS_RAN otherwise.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class LadderLevel(Enum):
    """The six rungs, cheap to expensive."""

    EXISTING_TESTS = 0
    TRANSPLANTED = 1
    CHEAP_PROBES = 2
    DIFFERENTIAL_FUZZING = 3
    MODEL_PROPOSED = 4
    SYMBOLIC_BOUNDED = 5


#: the per-level budget costs (roughly doubling — each rung
#: costs what the two below it cost together)
LEVEL_COSTS = {
    LadderLevel.EXISTING_TESTS: 1,
    LadderLevel.TRANSPLANTED: 2,
    LadderLevel.CHEAP_PROBES: 4,
    LadderLevel.DIFFERENTIAL_FUZZING: 8,
    LadderLevel.MODEL_PROPOSED: 16,
    LadderLevel.SYMBOLIC_BOUNDED: 32,
}

#: v1: no symbolic executor exists — the level is registered
#: and never selected (a policy must not promise a rung it
#: cannot run)
_UNSELECTABLE = frozenset({LadderLevel.SYMBOLIC_BOUNDED})


class RiskFactor(Enum):
    """The registration's risk vocabulary, closed: deepening
    factors (the candidate was expensive to produce or the
    mapping is weak) and lightening factors (the candidate is
    cheap to verify)."""

    FREEFORM_SYNTHESIS = "freeform_synthesis"
    MULTI_FILE_REPAIR = "multi_file_repair"
    WEAK_MAPPING = "weak_mapping"
    BEHAVIORAL_CONFLICT_SUSPECTED = "behavioral_conflict_suspected"
    CPP_API_EVOLUTION = "cpp_api_evolution"
    EXACT_TRANSPORT = "exact_transport"
    STRONG_PROOF = "strong_proof"
    CLEAN_GIT_EQUIVALENT = "clean_git_equivalent"


#: what each factor targets (the depth table)
_FACTOR_DEPTH = {
    RiskFactor.FREEFORM_SYNTHESIS: 4,
    RiskFactor.MULTI_FILE_REPAIR: 4,
    RiskFactor.WEAK_MAPPING: 3,
    RiskFactor.BEHAVIORAL_CONFLICT_SUSPECTED: 3,
    RiskFactor.CPP_API_EVOLUTION: 3,
    RiskFactor.EXACT_TRANSPORT: 1,
    RiskFactor.STRONG_PROOF: 1,
    RiskFactor.CLEAN_GIT_EQUIVALENT: 1,
}

#: the run loop's stop vocabulary (SA21's wiring consumes it)
STOP_SUFFICIENTLY_EVIDENCED = "sufficiently_evidenced"
STOP_COUNTEREXAMPLE_FOUND = "counterexample_found"
STOP_BUDGET_EXHAUSTED = "budget_exhausted"
STOP_ALL_LEVELS_RAN = "all_levels_ran"


@dataclass(frozen=True)
class LadderPlan:
    """The policy's answer: the ordered levels to run, their
    costs, whether the budget trimmed the list, and the
    deterministic reason the depth is what it is."""

    levels: tuple                 # LadderLevel, ascending
    costs: tuple                  # aligned ints
    total_cost: int
    capped_by_budget: bool
    depth_reason: str

    def to_dict(self) -> dict:
        return {
            "levels": [level.value for level in self.levels],
            "costs": list(self.costs),
            "total_cost": self.total_cost,
            "capped_by_budget": self.capped_by_budget,
            "depth_reason": self.depth_reason,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "LadderPlan":
        if not isinstance(d, dict):
            raise ValueError(
                f"ladder plan must be a dict, got "
                f"{type(d).__name__}")
        levels_raw = d.get("levels")
        if not isinstance(levels_raw, list) or not levels_raw:
            raise ValueError(
                "a ladder plan with no levels is not a plan")
        levels = []
        for raw in levels_raw:
            if isinstance(raw, bool) or not isinstance(raw, int):
                raise ValueError(
                    f"ladder level {raw!r} must be an integer")
            try:
                levels.append(LadderLevel(raw))
            except ValueError:
                raise ValueError(
                    f"ladder level {raw!r} is not a LadderLevel "
                    f"value")
        if any(level in _UNSELECTABLE for level in levels):
            raise ValueError(
                "ladder plan carries an unselectable level "
                "(symbolic/bounded has no executor in v1 — the "
                "policy never promises a rung it cannot run)")
        if levels != sorted(levels, key=lambda level:
                            level.value):
            raise ValueError(
                "ladder plan levels must be ascending — the "
                "ladder is walked in order, never scrambled")
        # RR29-90: a JSON-null costs must fail as the family's
        # narrated ValueError, not tuple(None)'s TypeError — every
        # other malformed-field branch speaks.
        _raw_costs = d.get("costs", ())
        if not isinstance(_raw_costs, (list, tuple)):
            raise ValueError(
                "ladder plan costs must be a list of the canonical "
                f"per-level costs (got {type(_raw_costs).__name__})")
        costs = tuple(_raw_costs)
        if len(costs) != len(levels) \
                or any(isinstance(c, bool)
                       or not isinstance(c, int)
                       or c != LEVEL_COSTS[level]
                       for c, level in zip(costs, levels)):
            raise ValueError(
                "ladder plan costs must align with the levels "
                "and carry the canonical per-level costs")
        for field in ("total_cost",):
            if isinstance(d.get(field), bool) \
                    or not isinstance(d.get(field), int):
                raise ValueError(
                    f"ladder plan {field} must be an integer")
        if d["total_cost"] != sum(costs):
            raise ValueError(
                f"ladder plan total_cost {d['total_cost']} does "
                f"not equal the sum of its costs {sum(costs)} — "
                f"a plan reports what it incurs")
        if not isinstance(d.get("capped_by_budget", False), bool):
            raise ValueError(
                "ladder plan capped_by_budget must be a bool")
        if not isinstance(d.get("depth_reason", ""), str):
            raise ValueError(
                "ladder plan depth_reason must be a string")
        return cls(levels=tuple(levels), costs=costs,
                   total_cost=d["total_cost"],
                   capped_by_budget=d["capped_by_budget"],
                   depth_reason=d["depth_reason"])


class SemanticLadder:
    """The pure policy: which levels a candidate deserves."""

    def level_for(self, candidate_risk, budget: int) \
            -> LadderPlan:
        """The ordered level list for a candidate's risk factors
        under a budget. The depth comes from the risk table
        (deepening wins; lightening only in the absence of
        deepening; neutral is cheap probes); the walk never
        skips a level; Level 0 always runs; the budget trims
        from the top with ``capped_by_budget`` naming it."""
        if isinstance(budget, bool) \
                or not isinstance(budget, int) or budget < 1:
            raise ValueError(
                f"the ladder budget must be an integer >= 1 "
                f"(Level 0 alone costs 1), got {budget!r}")
        deepening = []
        lightening = []
        for factor in candidate_risk:
            if not isinstance(factor, RiskFactor):
                raise ValueError(
                    f"unknown risk factor {factor!r} — the "
                    f"vocabulary is closed "
                    f"({', '.join(f.value for f in RiskFactor)})")
            depth = _FACTOR_DEPTH[factor]
            if depth >= 3:
                deepening.append(factor)
            else:
                lightening.append(factor)
        if deepening:
            depth = max(_FACTOR_DEPTH[f] for f in deepening)
            depth_reason = (
                f"deepening: max of "
                f"{', '.join(sorted({f.value for f in deepening}))}")
        elif lightening:
            depth = 1
            depth_reason = (
                f"lightening: "
                f"{', '.join(sorted({f.value for f in lightening}))}")
        else:
            depth = 2
            depth_reason = "neutral: cheap probes"
        target = LadderLevel(depth)
        if target in _UNSELECTABLE:       # v1 guard, unreachable
            target = LadderLevel.MODEL_PROPOSED

        levels: list = []
        costs: list = []
        total = 0
        capped = False
        for level in LadderLevel:
            if level.value > target.value:
                break
            cost = LEVEL_COSTS[level]
            if level is not LadderLevel.EXISTING_TESTS \
                    and total + cost > budget:
                capped = True
                break
            levels.append(level)
            costs.append(cost)
            total += cost
        return LadderPlan(levels=tuple(levels),
                          costs=tuple(costs), total_cost=total,
                          capped_by_budget=capped,
                          depth_reason=depth_reason)

    #: the class is ABOUT ladders, not a pytest test
    __test__ = False
