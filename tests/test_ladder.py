"""M9 / SA16 (S29-313f, M9-U + M9-V): the cheap-to-expensive
semantic ladder — the pure policy deciding which assurance
levels a candidate deserves from its risk and the budget.
"""

from __future__ import annotations

import json

import pytest

from capybase.ladder import (
    LEVEL_COSTS,
    LadderLevel,
    LadderPlan,
    RiskFactor,
    SemanticLadder,
)

RF = RiskFactor


def _levels(plan):
    return [level.value for level in plan.levels]


def test_the_depth_table():
    """The registration's risk vocabulary: deepening factors
    deepen (freeform/multi-file -> 4; weak mapping / suspected
    conflict / C-C++ API evolution -> 3, max wins), lightening
    factors cap at 1 only when NOTHING deepens, neutral is the
    cheap probes; symbolic/bounded is registered and never
    selected."""
    lad = SemanticLadder()
    assert _levels(lad.level_for([], 64)) == [0, 1, 2]
    assert "neutral: cheap probes" in \
        lad.level_for([], 64).depth_reason

    assert _levels(lad.level_for([RF.EXACT_TRANSPORT], 64)) \
        == [0, 1]
    assert _levels(lad.level_for(
        [RF.STRONG_PROOF, RF.CLEAN_GIT_EQUIVALENT], 64)) == \
        [0, 1]

    assert _levels(lad.level_for([RF.WEAK_MAPPING], 64)) == \
        [0, 1, 2, 3]
    assert _levels(lad.level_for([RF.CPP_API_EVOLUTION], 64)) \
        == [0, 1, 2, 3]

    assert _levels(lad.level_for([RF.FREEFORM_SYNTHESIS], 64))\
        == [0, 1, 2, 3, 4]
    assert _levels(lad.level_for(
        [RF.MULTI_FILE_REPAIR], 64)) == [0, 1, 2, 3, 4]

    # deepening wins over contradiction; max of deepening wins
    assert _levels(lad.level_for(
        [RF.FREEFORM_SYNTHESIS, RF.CLEAN_GIT_EQUIVALENT], 64)) \
        == [0, 1, 2, 3, 4]
    assert _levels(lad.level_for(
        [RF.WEAK_MAPPING, RF.MULTI_FILE_REPAIR], 64)) == \
        [0, 1, 2, 3, 4]
    assert "multi_file_repair" in lad.level_for(
        [RF.WEAK_MAPPING, RF.MULTI_FILE_REPAIR], 64) \
        .depth_reason
    # duplicate factors print once in the reason (the audit
    # reads these)
    assert lad.level_for(
        [RF.STRONG_PROOF, RF.STRONG_PROOF], 64).depth_reason \
        == "lightening: strong_proof"

    # never a skipped level, never symbolic/bounded
    for risks in ([], [RF.EXACT_TRANSPORT], [RF.WEAK_MAPPING],
                  [RF.MULTI_FILE_REPAIR]):
        levels = _levels(lad.level_for(risks, 10 ** 6))
        assert levels == list(range(len(levels)))
        assert LadderLevel.SYMBOLIC_BOUNDED.value \
            not in levels


def test_the_budget_trims():
    """The walk is ordered and the budget trims from the top
    with the flag naming it — but 'capped' means the budget cut
    BELOW THE RISK-DESERVED DEPTH, not 'budget remained': a
    neutral plan under budget 7 is complete, not capped."""
    lad = SemanticLadder()
    one = lad.level_for([], 1)
    assert _levels(one) == [0] and one.capped_by_budget \
        is True        # Level 0 always runs; the rest was cut

    three = lad.level_for([], 3)
    assert _levels(three) == [0, 1] \
        and three.capped_by_budget is True

    exact = lad.level_for([], 7)
    assert _levels(exact) == [0, 1, 2] \
        and exact.capped_by_budget is False

    eight = lad.level_for([], 8)     # 8 < 7 + 8: L3 does not fit
    assert _levels(eight) == [0, 1, 2] \
        and eight.capped_by_budget is False   # depth 2 complete

    deep = lad.level_for([RF.MULTI_FILE_REPAIR], 31)
    assert _levels(deep) == [0, 1, 2, 3, 4] \
        and deep.total_cost == 31 \
        and deep.capped_by_budget is False

    starved = lad.level_for([RF.FREEFORM_SYNTHESIS], 2)
    assert _levels(starved) == [0] \
        and starved.capped_by_budget is True
    assert "freeform_synthesis" in starved.depth_reason

    for bad in (0, -1, True, "8", 8.0):
        with pytest.raises(ValueError, match=">= 1"):
            lad.level_for([], bad)
    with pytest.raises(ValueError, match="closed"):
        lad.level_for(["vibes"], 8)


def test_store_roundtrip():
    """The P73 roundtrip, strict: ascending levels, canonical
    costs, no unselectable rung, typed fields."""
    lad = SemanticLadder()
    plan = lad.level_for([RF.CPP_API_EVOLUTION], 64)
    rt = LadderPlan.from_dict(
        json.loads(json.dumps(plan.to_dict())))
    assert rt == plan

    d = plan.to_dict()
    d["levels"] = [2, 0, 1]
    with pytest.raises(ValueError, match="ascending"):
        LadderPlan.from_dict(d)
    d = plan.to_dict()
    d["costs"] = [1, 2, 4, 99]
    with pytest.raises(ValueError, match="align"):
        LadderPlan.from_dict(d)
    d = plan.to_dict()
    d["levels"] = []
    with pytest.raises(ValueError, match="no levels"):
        LadderPlan.from_dict(d)
    # a CONSISTENT forgery promising symbolic/bounded is
    # rejected by name, not by alignment luck
    d = {"levels": [0, 5], "costs": [
        LEVEL_COSTS[LadderLevel.EXISTING_TESTS],
        LEVEL_COSTS[LadderLevel.SYMBOLIC_BOUNDED]],
        "total_cost": 33, "capped_by_budget": False,
        "depth_reason": "forged"}
    with pytest.raises(ValueError, match="unselectable"):
        LadderPlan.from_dict(d)
    d = plan.to_dict()
    d["capped_by_budget"] = "yes"
    with pytest.raises(ValueError, match="bool"):
        LadderPlan.from_dict(d)
    # a plan reports what it incurs: a forged total_cost is
    # rejected against the sum of its costs
    d = plan.to_dict()
    d["total_cost"] = 999
    with pytest.raises(ValueError, match="sum of its costs"):
        LadderPlan.from_dict(d)
    d = plan.to_dict()
    d["levels"] = [True, 1, 2, 3]
    with pytest.raises(ValueError, match="integer"):
        LadderPlan.from_dict(d)
