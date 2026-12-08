"""M7 / EF-J (S29-255): shadow policy evaluation — the candidate
registry (empty by default, zero cost), the live comparison over
the same claims the active policy decided, difference journaling,
and the fail-open around a raising candidate.
"""

from __future__ import annotations

import pytest

from capybase.cluster_repair import (
    RepairApplication,
    build_repair_plan,
)
from capybase.evidence_fabric import EntityRef
from capybase.policies import (
    SHADOW_POLICIES,
    RepairPolicy,
    run_policy_shadows,
)
from capybase.repair_fabric_adapter import (
    adapt_repair_plan,
    plan_claim_keys,
)

CAND = EntityRef("candidate", "s:step1")
TEXTS = {"caller.py": "def f():\n    return compute(cfg)\n"}


def _plan():
    app = RepairApplication(
        file="caller.py",
        new_text=TEXTS["caller.py"].replace("compute(cfg)",
                                            "compute_fast(cfg)"),
        mechanism="model_operations", evidence=("e",),
        changed_lines=(2,),
        rewrites=(("compute(cfg)", "compute_fast(cfg)"),))
    return build_repair_plan([app], origin="model",
                             scope=("caller.py",),
                             expected_effect="eliminate D0:x")


@pytest.fixture(autouse=True)
def _clean_registry():
    SHADOW_POLICIES.clear()
    yield
    SHADOW_POLICIES.clear()


def _fab_and_decision():
    fab = adapt_repair_plan(_plan(), candidate_texts=TEXTS,
                            candidate_ref=CAND, plan_reasons=[])
    active = RepairPolicy().decide(fab, _plan(), CAND)
    return fab, active


def test_the_registry_is_empty_by_default_zero_cost():
    fab, active = _fab_and_decision()
    events: list[tuple[str, dict]] = []
    assert run_policy_shadows(
        fab, list(active.input_claims), active,
        emit=lambda et, p: events.append((et, p))) == []
    assert events == []       # no candidate: no work, no noise


def test_an_agreeing_candidate_journals_nothing():
    class SameRepair(RepairPolicy):
        name = "RepairPolicy"

    SHADOW_POLICIES[SameRepair.name] = SameRepair
    fab, active = _fab_and_decision()
    events: list[tuple[str, dict]] = []
    assert run_policy_shadows(
        fab, list(active.input_claims), active,
        emit=lambda et, p: events.append((et, p))) == []
    assert events == []


def test_a_disagreeing_candidate_journals_the_difference():
    class StrictRepair(RepairPolicy):
        name = "RepairPolicy"

        def decide_keys(self, fabric, keys, *, current=None):
            d = super().decide_keys(fabric, keys, current=current)
            if d.result == "VERIFIED_APPLY":
                return self._decision("DECLINED", keys, (),
                                      "v2:strict-refused")
            return d

    SHADOW_POLICIES[StrictRepair.name] = StrictRepair
    fab, active = _fab_and_decision()
    events: list[tuple[str, dict]] = []
    diffs = run_policy_shadows(
        fab, list(active.input_claims), active,
        emit=lambda et, p: events.append((et, p)))
    assert len(diffs) == 1
    assert diffs[0] == {"policy": "RepairPolicy",
                        "active_result": "VERIFIED_APPLY",
                        "active_rule": "v1:all-established",
                        "shadow_result": "DECLINED",
                        "shadow_rule": "v2:strict-refused"}
    assert events == [("policy_shadow_difference", diffs[0])]
    SHADOW_POLICIES.pop("RepairPolicy", None)


def test_a_raising_candidate_never_breaks_the_run():
    """The registry is NAME-KEYED — one candidate per policy (one
    proposal at a time). A raising candidate journals its error and
    the ACTIVE decision is untouched; a healthy replacement then
    journals its difference — the shadow machinery itself never
    breaks the run."""
    class Broken(RepairPolicy):
        name = "RepairPolicy"

        def decide_keys(self, fabric, keys, *, current=None):
            raise RuntimeError("candidate bug")

    class Healthy(RepairPolicy):
        name = "RepairPolicy"

        def decide_keys(self, fabric, keys, *, current=None):
            return self._decision("DECLINED", keys, (),
                                  "v2:also-strict")

    fab, active = _fab_and_decision()
    events: list[tuple[str, dict]] = []
    SHADOW_POLICIES[Broken.name] = Broken
    diffs = run_policy_shadows(
        fab, list(active.input_claims), active,
        emit=lambda et, p: events.append((et, p)))
    assert diffs == []          # the broken candidate yields nothing
    errs = [p for e, p in events if e == "policy_shadow_error"]
    assert len(errs) == 1 and "candidate bug" in errs[0]["error"]
    # the healthy replacement (the same name, re-registered)
    SHADOW_POLICIES[Healthy.name] = Healthy
    diffs2 = run_policy_shadows(
        fab, list(active.input_claims), active,
        emit=lambda et, p: events.append((et, p)))
    assert len(diffs2) == 1
    assert diffs2[0]["shadow_rule"] == "v2:also-strict"
    assert [e for e, _p in events].count(
        "policy_shadow_difference") == 1


def test_a_candidate_never_runs_over_another_policys_decision():
    """The review's catch, pinned: a candidate registered under
    AcceptancePolicy must not run over a REPAIR decision — the
    cross-policy leak produced a PHANTOM difference (an acceptance
    candidate parsing unit ids out of repair_plan refs)."""
    from capybase.policies import AcceptancePolicy

    class AcceptV2(AcceptancePolicy):
        name = "AcceptancePolicy"

    SHADOW_POLICIES[AcceptV2.name] = AcceptV2
    fab, active = _fab_and_decision()   # a REPAIR decision
    events: list[tuple[str, dict]] = []
    assert run_policy_shadows(
        fab, list(active.input_claims), active,
        emit=lambda et, p: events.append((et, p))) == []
    assert events == []
