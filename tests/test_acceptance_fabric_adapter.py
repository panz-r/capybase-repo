"""M7 / EF-H (S29-255): the acceptance adapter — the oracle envelope
as fabric records, the per-unit ACCEPTABLE claims (unknown-is-not-
pass VISIBLE), the tier re-derivation parity gate over all three
tiers, and the Decision trace.
"""

from __future__ import annotations

from capybase.acceptance import (
    AUTO_APPLY,
    PROPOSE_FOR_REVIEW,
    STOP,
    PolicyDecision,
    decide,
)
from capybase.acceptance_fabric_adapter import (
    adapt_acceptance,
    fabric_tier,
    shadow_parity,
    unit_claim_key,
)
from capybase.evidence_fabric import (
    ClaimState,
    EntityRef,
    Fabric,
)

CAND = EntityRef("candidate", "sess-2:step1")


class _Unit:
    def __init__(self, unit_id):
        self.unit_id = unit_id


class _Cand:
    def __init__(self, provenance, suspect=False):
        self.provenance = provenance
        self.suspected_validator_error = suspect


class _Val:
    def __init__(self, features, warnings=()):
        self.features = features
        self.warnings = list(warnings)


class _Outcome:
    def __init__(self, unit_id, provenance, features,
                 suspect=False, warnings=()):
        self.unit = _Unit(unit_id)
        self.accepted = _Cand(provenance, suspect)
        self.validation = _Val(features, warnings)
        self.superseded = False


def _tier_a_outcomes():
    # RR28-14: the marker-oracle key completes the fixture (the
    # marker census presence the tier always implicitly assumed)
    return [_Outcome("u1", "exact_history_reuse",
                     {"syntax_passed": True,
                      "syntax_checked": True,
                      "syntax_tool": "py 3.11",
                      "syntax_scope": "unit",
                      "markers_remaining": False})]


def _adapt(outcomes, tests_passed=None, recorder=None):
    fab, ev = adapt_acceptance(
        outcomes, step=1, candidate_ref=CAND, recorder=recorder)
    policy = decide(outcomes, tests_passed)
    return fab, ev, policy


def test_tier_a_all_established_and_parity():
    events: list[tuple[str, dict]] = []
    fab, ev, policy = _adapt(
        _tier_a_outcomes(), recorder=lambda et, p: events.append(
            (et, p)))
    assert (policy.tier, policy.decision) == ("A", AUTO_APPLY)
    key = unit_claim_key("u1", CAND)
    assert fab.claim_state(key) == ClaimState.ESTABLISHED
    assert fab.witnesses(key) == ("oracle:1:u1:syntax",
                                  "unit-class:1:u1")
    agrees, disc = shadow_parity(policy, fab, ["u1"], CAND)
    assert agrees and disc == []
    rebuilt = Fabric.from_events(events)   # the journal replay
    assert rebuilt.claim_state(key) == ClaimState.ESTABLISHED
    assert fabric_tier(rebuilt, ["u1"], CAND) == ("A", AUTO_APPLY)


def test_unknown_oracle_is_not_pass_visible():
    """The unit whose oracle could not run records NOTHING for the
    oracle — the claim reads UNKNOWN and the step degrades to B:
    the s27 law rendered in the fabric."""
    outcomes = [_Outcome("u1", "model_synthesis",
                         {"syntax_outcome": "unknown"})]
    fab, ev, policy = _adapt(outcomes)
    assert (policy.tier, policy.decision) == ("B", PROPOSE_FOR_REVIEW)
    key = unit_claim_key("u1", CAND)
    assert fab.claim_state(key) == ClaimState.UNKNOWN
    # the class record exists but never establishes
    assert [r.id for r in fab.evidence_for(key)] == \
        ["sess-2:step1:unit-class:1:u1"]
    agrees, disc = shadow_parity(policy, fab, ["u1"], CAND)
    assert agrees and disc == []


def test_record_ids_carry_the_candidate_session_namespace():
    """(fails pre-fix): the record ids were bare step:unit — two
    sessions' journals folded into one fabric minted the SAME id and
    first-wins kept only the earlier session's record (the later
    session's refuting oracle vanished). The ids now prefix the
    candidate ref's stable_id — the session namespace the candidate
    subject itself carries (reporting names the candidate
    session_id:stepN)."""
    fab_a, _ev_a = adapt_acceptance(_tier_a_outcomes(), step=1,
                                    candidate_ref=EntityRef(
                                        "candidate", "sess-a:step1"))
    fab_b, _ev_b = adapt_acceptance(_tier_a_outcomes(), step=1,
                                    candidate_ref=EntityRef(
                                        "candidate", "sess-b:step1"))
    ids_a = {r.id for r in fab_a.records}
    ids_b = {r.id for r in fab_b.records}
    assert ids_a and ids_b
    for r in fab_a.records:
        assert r.id.startswith("sess-a:step1:")
    for r in fab_b.records:
        assert r.id.startswith("sess-b:step1:")
    assert not ids_a & ids_b


def test_tier_c_both_faces():
    """The STOP tier's two faces: FAILING evidence refutes (the
    syntax oracle's proof-class contradiction, and the marker check
    — which the envelope does NOT carry, the adapter's parity-
    critical catch), and verifier disagreement contests (proof
    passed against the verifier's self-doubt: CONTESTED is exactly
    what stop-and-review means)."""
    broken = [_Outcome("u1", "exact_history_reuse",
                       {"syntax_passed": False,
                        "syntax_checked": True})]
    fab, _ev, policy = _adapt(broken)
    assert (policy.tier, policy.decision) == ("C", STOP)
    key = unit_claim_key("u1", CAND)
    assert fab.claim_state(key) == ClaimState.REFUTED
    assert shadow_parity(policy, fab, ["u1"], CAND) == (True, [])

    markers = [_Outcome("u2", "exact_history_reuse",
                        {"syntax_passed": True,
                         "syntax_checked": True,
                         "markers_remaining": True})]
    fab2, _ev2, policy2 = _adapt(markers)
    assert (policy2.tier, policy2.decision) == ("C", STOP)
    key2 = unit_claim_key("u2", CAND)
    # the passing syntax oracle beside the failing marker check:
    # proof against proof -> CONTESTED (the floor's
    # never-silently-pick), which still derives tier C
    assert fab2.claim_state(key2) == ClaimState.CONTESTED
    assert shadow_parity(policy2, fab2, ["u2"], CAND) == (True, [])

    suspect = [_Outcome("u3", "exact_history_reuse",
                        {"syntax_passed": True,
                         "syntax_checked": True}, suspect=True)]
    fab3, _ev3, policy3 = _adapt(suspect)
    assert (policy3.tier, policy3.decision) == ("C", STOP)
    key3 = unit_claim_key("u3", CAND)
    # the floor lets the proof stand over the observation-level
    # contradiction (ESTABLISHED, contradiction attached and
    # countable) — and the DOMAIN tightens: any attached
    # contradiction stops (the EF6 seam, live)
    assert fab3.claim_state(key3) == ClaimState.ESTABLISHED
    contra = fab3.witnesses(key3, polarity="CONTRADICT")
    assert contra == ("disagreement:1:u3",)
    assert fabric_tier(fab3, ["u3"], CAND) == ("C", STOP)
    assert shadow_parity(policy3, fab3, ["u3"], CAND) == (True, [])


def test_mixed_step_degrades_to_the_worst_unit_b():
    """One clean deterministic unit + one unknown-oracle unit: the
    step is B (the unknown unit's claim is UNKNOWN), and the parity
    holds — the fabric re-derives the same degradation."""
    outcomes = _tier_a_outcomes() + [
        _Outcome("u2", "model_synthesis",
                 {"syntax_outcome": "unknown"})]
    fab, ev, policy = _adapt(outcomes)
    assert (policy.tier, policy.decision) == ("B", PROPOSE_FOR_REVIEW)
    ids = [e.unit_id for e in ev]
    assert fabric_tier(fab, ids, CAND) == ("B", PROPOSE_FOR_REVIEW)
    assert shadow_parity(policy, fab, ids, CAND) == (True, [])
    assert fab.claim_state(unit_claim_key("u1", CAND)) == \
        ClaimState.ESTABLISHED


def test_parity_catches_a_fabric_that_lost_its_proofs():
    """The tamper: an empty fabric (or one with only class records)
    re-derives B where the legacy said A — named, never hidden."""
    policy = PolicyDecision("A", AUTO_APPLY, ["clean"])
    agrees, disc = shadow_parity(policy, Fabric(), ["u1"], CAND)
    assert not agrees
    assert disc == ["fabric ('B', 'PROPOSE_FOR_REVIEW') != "
                    "legacy ('A', 'AUTO_APPLY')"]


def test_the_unit_kind_is_registered_deliberately():
    """EF1's doctrine: the FIRST kind registration since EF-A — the
    accepted unit is acceptance's subject."""
    from capybase.evidence_fabric import ENTITY_KINDS
    assert "unit" in ENTITY_KINDS
    assert EntityRef.parse("unit:cfg.py:10-20").text == \
        "unit:cfg.py:10-20"


def test_rr16_17_tier_a_demands_d0_d1_determinism():
    """RR16-17: fabric_tier awarded Tier A on ESTABLISHED alone — a
    model-assisted unit (plain_llm) whose syntax oracle passed carries
    PROOF-level support, so the fabric AUTO_APPLIED it while the
    authoritative policy (acceptance.py: 'deterministic AND safety in
    (exact, structural)') held it at Tier B — parity failed on EVERY
    model-assisted step (probe pre-fix: fabric ('A', 'AUTO_APPLY') !=
    legacy ('B', 'PROPOSE_FOR_REVIEW')). The fabric consults the
    unit-class record's raw_details for the mechanism class now."""
    from capybase.acceptance_fabric_adapter import (
        fabric_tier, shadow_parity,
    )

    passing = {"syntax_passed": True, "syntax_checked": True,
               "syntax_tool": "t", "syntax_scope": "unit"}
    # victim: model-assisted + passing syntax -> Tier B, parity agrees
    fab, ev, policy = _adapt([_Outcome("u1", "plain_llm", passing)])
    assert (policy.tier, policy.decision) == ("B", PROPOSE_FOR_REVIEW)
    assert fabric_tier(fab, ["u1"], CAND) == ("B", PROPOSE_FOR_REVIEW)
    agrees, disc = shadow_parity(policy, fab, ["u1"], CAND)
    assert agrees and disc == []

    # control: genuine D0/D1 (deterministic_exact_reuse) -> Tier A
    fab2, ev2, policy2 = _adapt(_tier_a_outcomes())
    assert (policy2.tier, policy2.decision) == ("A", AUTO_APPLY)
    assert fabric_tier(fab2, ["u1"], CAND) == ("A", AUTO_APPLY)
    agrees2, disc2 = shadow_parity(policy2, fab2, ["u1"], CAND)
    assert agrees2 and disc2 == []


def test_rr19_75_unparseable_candidate_ref_raises_named_valueerror():
    """RR19-75 (fails pre-fix): unit_claim_key coerced inline and
    dereferenced .text — an unparseable ref (a raw sha, None) crashed
    with a bare AttributeError while the SAME module's adapt_acceptance
    validates the identical coerce with a named ValueError. The
    blueprint's tolerant wrap (fabricating candidate:unknown) was
    declined: a fabricated key matches nothing on the fabric and the
    parity gate would report discrepancies born from a typo'd ref."""
    import pytest
    from capybase.acceptance_fabric_adapter import unit_claim_key
    assert unit_claim_key("u1", "candidate:c1") == (
        "ACCEPTABLE", "unit:u1", "candidate:c1")
    with pytest.raises(ValueError, match="parseable ref"):
        unit_claim_key("u1", "f0a1b2c3")
    with pytest.raises(ValueError, match="parseable ref"):
        unit_claim_key("u1", None)


def test_rr24_23_dropped_obligations_stop_the_fabric_too():
    """RR24-23 (fails pre-fix; the report's PoC CALIBRATED — it
    mutated the UnitEvidence AFTER adapt_acceptance ran, so its
    probe never exercised the adapter; driven through the real
    outcome shape — a validation warning naming an obligation, the
    formula _unit_evidence actually applies — the pre-fix fabric
    read B/PROPOSE_FOR_REVIEW where the legacy decider stops at C):
    the legacy tier-C verdict for obligations_dropped had NO fabric
    observation, so the claim stayed supported-only and fabric_tier
    re-derived a tier ABOVE the legacy verdict — a permanent
    shadow-parity divergence, and a PROPOSE/AUTO verdict on
    candidates that deleted required downstream symbols if fabric
    authority were enabled. The dropped-obligation contradiction is
    observed now (PROOF-class, its own independence group, mirroring
    the markers-remaining shape); fabric_tier's any-contradiction
    rule does the rest."""
    from types import SimpleNamespace as NS

    from capybase.acceptance_fabric_adapter import (adapt_acceptance,
                                                    fabric_tier)

    class Outcome:
        accepted = NS(provenance="deterministic/exact",
                      suspected_validator_error=False)
        unit_id = "u1"
        unit = None
        validation = NS(
            features={"syntax_outcome": "pass",
                      "syntax_passed": True,
                      "markers_remaining": False,
                      "dropped_obligation": True},
            # RR37-55: producer identity + features (the prose shape
            # below modeled the old substring formula)
            warnings=[NS(validator="obligation",
                        message="resolved text drops a side "
                                "obligation")],
        )

    fab, uev = adapt_acceptance([Outcome()], step=1,
                                candidate_ref="candidate:tree:abc")
    assert uev[0].obligations_dropped is True   # the formula fired
    assert fabric_tier(fab, ["u1"], "candidate:tree:abc") == \
        ("C", "STOP")                # pre-fix: ('B', 'PROPOSE_...')

    # the clean control keeps its tier (no stray contradictions)
    class Clean(Outcome):
        validation = NS(
            features={"syntax_outcome": "pass",
                      "syntax_passed": True,
                      "markers_remaining": False},
            warnings=[])

    fab2, _ = adapt_acceptance([Clean()], step=1,
                               candidate_ref="candidate:tree:abc")
    assert fabric_tier(fab2, ["u1"], "candidate:tree:abc") == \
        ("B", "PROPOSE_FOR_REVIEW")
