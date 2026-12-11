"""M7 / EF6 (S29-255): the typed domain policies — the four live
decisions over their adapters' fabrics, the registration's
same-evidence-different-threshold demonstration on the live repair
seam, and replay determinism.
"""

from __future__ import annotations

from capybase.causal_fabric_adapter import adapt_delta_report
from capybase.causal_validation import (
    DiagnosticDelta,
    DiagnosticFingerprint,
    Relation,
)
from capybase.cluster_repair import (
    RepairApplication,
    build_repair_plan,
)
from capybase.evidence_fabric import EntityRef, Fabric
from capybase.patch_map.fabric_adapter import adapt_partial_ledger
from capybase.patch_map.partial import (
    ObligationState,
    PatchObligation,
)
from capybase.policies import (
    AcceptancePolicy,
    CausalPolicy,
    ObligationPolicy,
    RepairPolicy,
    ReviewContextPolicy,
)
from capybase.repair_fabric_adapter import adapt_repair_plan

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


def _ledger():
    return [PatchObligation(
        obligation_id="C17", path="a.rs", operation="APPLY",
        source_span=(1, 2), target_span=(1, 2),
        preimage=("x",), postimage=("y",),
        state=ObligationState.TRANSPORTED, replacement=("y",))]


def test_repair_policy_thresholds():
    """The ACTION threshold: all established -> VERIFIED_APPLY; any
    refuted -> DECLINED; unknown -> UNVERIFIED (never authorizes,
    never silently blocks — the rule_path tells them apart)."""
    verified = adapt_repair_plan(_plan(), candidate_texts=TEXTS,
                                 candidate_ref=CAND,
                                 plan_reasons=[])
    d = RepairPolicy().decide(verified, _plan(), CAND)
    assert d.result == "VERIFIED_APPLY"
    assert d.rule_path == "v1:all-established"
    assert d.policy_name == "RepairPolicy" and \
        d.policy_version == "1"
    rejected = adapt_repair_plan(_plan(), candidate_texts=TEXTS,
                                 candidate_ref=CAND,
                                 plan_reasons=["scope"])
    assert RepairPolicy().decide(
        rejected, _plan(), CAND).result == "DECLINED"
    bare = Fabric()   # claims declared, no evidence at all
    from capybase.repair_fabric_adapter import plan_claim_keys
    for key in plan_claim_keys(_plan(), CAND):
        bare.declare(*key)
    d3 = RepairPolicy().decide(bare, _plan(), CAND)
    assert d3.result == "UNVERIFIED"
    assert d3.rule_path == "v1:unknown-or-contested"


def test_same_evidence_different_threshold():
    """THE registration's demonstration, on the live seam: over the
    SAME claims and the SAME evidence, RepairPolicy (action) says
    UNVERIFIED while ReviewContextPolicy (context) says
    REVIEW_CONTEXT_AVAILABLE — and the context result grants NO
    action authority (a different question, never a weaker yes to
    the same question)."""
    bare = Fabric()
    from capybase.repair_fabric_adapter import plan_claim_keys
    for key in plan_claim_keys(_plan(), CAND):
        bare.declare(*key)
    from capybase.evidence_fabric import (
        CLASS_MODEL_PROPOSAL, POLARITY_SUPPORT, EvidenceRecord,
    )
    for key in plan_claim_keys(_plan(), CAND):
        bare.observe(EvidenceRecord(
            id=f"prop:{key[0]}", producer="model",
            assertion="the model proposes", polarity=POLARITY_SUPPORT,
            evidence_class=CLASS_MODEL_PROPOSAL,
            subjects=(EntityRef.parse(key[1]),)), claims=[key])
    action = RepairPolicy().decide(bare, _plan(), CAND)
    context = ReviewContextPolicy().decide(bare, _plan(), CAND)
    assert action.result == "UNVERIFIED"
    assert context.result == "REVIEW_CONTEXT_AVAILABLE"
    assert context.rule_path == "v1:any-support-witness"
    # nothing to show: no witnesses at all
    empty = Fabric()
    for key in plan_claim_keys(_plan(), CAND):
        empty.declare(*key)
    assert ReviewContextPolicy().decide(
        empty, _plan(), CAND).result == "NO_CONTEXT"


def test_obligation_and_causal_policies():
    fab = adapt_partial_ledger(_ledger(), stopped_oid="o1",
                               candidate_ref=CAND)
    d = ObligationPolicy().decide(fab, _ledger(), CAND)
    assert d.result == "PARTIAL_TRANSPORT_ALLOWED"
    assert d.rule_path == "v1:all-accounted"
    declined = Fabric()
    assert ObligationPolicy().decide(
        declined, _ledger(), CAND).result == "UNVERIFIED"

    from capybase.causal_validation import DeltaReport
    report = DeltaReport(conclusion=None, deltas=[
        DiagnosticDelta(Relation.NEW, DiagnosticFingerprint(
            tool="rustc", code=None, failure_class=None,
            symbol="x", message="m", path="p"), 1, 0)])
    cfab = adapt_delta_report(report, validator="cargo",
                              command="cargo check",
                              candidate_ref=CAND,
                              baseline_tree_oid="t1")
    cd = CausalPolicy().decide(cfab, report, CAND)
    assert cd.result == "ASSERTIONS_STAND"
    assert CausalPolicy().decide(
        Fabric(), report, CAND).result == "ASSERTIONS_MISMATCH"


def test_acceptance_policy_delegates_to_the_proven_tier():
    """AcceptancePolicy wraps fabric_tier — the EF-H-proven
    derivation, domain tightening included."""
    from capybase.acceptance import AUTO_APPLY
    from capybase.acceptance_fabric_adapter import fabric_tier
    from tests.test_acceptance_fabric_adapter import _tier_a_outcomes
    from capybase.acceptance_fabric_adapter import adapt_acceptance
    fab, _ev = adapt_acceptance(_tier_a_outcomes(), step=1,
                                candidate_ref=CAND)
    d = AcceptancePolicy().decide(fab, ["u1"], CAND)
    assert d.result == AUTO_APPLY
    assert d.rule_path == "tier-A"
    assert d.policy_name == "AcceptancePolicy"
    assert fabric_tier(fab, ["u1"], CAND) == ("A", AUTO_APPLY)


def test_acceptance_decide_names_an_unparseable_ref_loudly():
    """(fails pre-fix): decide() re-spelled the unit claim key inline
    and dereferenced EntityRef.coerce(...).text — an unparseable
    candidate_ref crashed with a bare AttributeError while the
    adapter's unit_claim_key, the spelling every other face of the
    module shares, refuses with a ValueError naming the value (the
    tolerant candidate:unknown wrap stays declined: a fabricated key
    matches nothing on the fabric and the parity gate would report
    discrepancies born from a typo'd ref)."""
    import pytest
    with pytest.raises(ValueError, match="parseable ref"):
        AcceptancePolicy().decide(Fabric(), ["u1"], "f0a1b2c3")
    with pytest.raises(ValueError, match="parseable ref"):
        AcceptancePolicy().decide(Fabric(), ["u1"], None)


def test_acceptance_policy_empty_keys_take_the_vacuous_tier_b_arm():
    """(fails pre-fix): a step whose accepted units were all
    superseded hands decide() an empty key set — the derivation below
    read "" as the candidate ref and fabric_tier's named refusal
    raised, where the sibling policies each answer an empty key set
    with a vacuous decision (NO_CLAIMS / NO_OBLIGATIONS /
    NO_ASSERTIONS). Nothing is left to judge; the legacy policy's own
    answer is tier B — the same tier fabric_tier returns over an
    empty unit list."""
    from capybase.acceptance import PROPOSE_FOR_REVIEW
    d = AcceptancePolicy().decide(Fabric(), [], CAND)
    assert d.result == PROPOSE_FOR_REVIEW
    assert d.rule_path == "tier-B"
    assert d.input_claims == () and d.evidence_ids == ()


def test_replay_determinism_of_the_decisions():
    """Same evidence + same policy version => the identical decision
    trace — EF9's replay contract at the policy layer."""
    fab = adapt_repair_plan(_plan(), candidate_texts=TEXTS,
                            candidate_ref=CAND, plan_reasons=[])
    d1 = RepairPolicy().decide(fab, _plan(), CAND)
    d2 = RepairPolicy().decide(fab, _plan(), CAND)
    assert d1 == d2
    assert d1.to_dict() == d2.to_dict()


def test_the_vacuous_report_never_reads_as_disagreement():
    """The review's catch: an all-UNKNOWN report (the classifier
    asserted nothing) agreed vacuously in the parity gate while the
    policy said ASSERTIONS_MISMATCH — contradictory telemetry in one
    journal. The distinct result: NO_ASSERTIONS."""
    from capybase.causal_fabric_adapter import (
        adapt_delta_report,
        shadow_parity,
    )
    from capybase.causal_validation import DeltaReport
    fp = DiagnosticFingerprint(
        tool="rustc", code=None, failure_class=None,
        symbol="x", message="m", path="p")
    empty = DeltaReport(conclusion=None, deltas=[
        DiagnosticDelta(Relation.UNKNOWN_RELATION, fp, 1, 0)])
    fab = adapt_delta_report(
        empty, validator="cargo", command="cargo check",
        candidate_ref=CAND, baseline_tree_oid="t1")
    assert shadow_parity(empty, fab, candidate_ref=CAND) == (True, [])
    d = CausalPolicy().decide(fab, empty, CAND)
    assert d.result == "NO_ASSERTIONS"
    assert d.rule_path == "v1:no-assertions"
    assert d.evidence_ids == ()


def test_rr16_40_the_empty_ledger_is_vacuous_not_unknown():
    """RR16-40: a commit with ZERO partial obligations fell through
    ObligationPolicy's ladder to UNVERIFIED/v1:unknown — all-of-
    nothing read as an authority failure a clean commit could never
    clear (probe pre-fix: decide_keys(fab, []) -> UNVERIFIED). The
    empty ledger is NO_OBLIGATIONS, CausalPolicy's own empty-keys
    precedent (NO_ASSERTIONS) applied to the obligation seat."""
    from capybase.patch_map.fabric_adapter import adapt_partial_ledger

    fab = adapt_partial_ledger(_ledger(), stopped_oid="o1",
                               candidate_ref=CAND)
    d = ObligationPolicy().decide(fab, [], CAND)
    assert d.result == "NO_OBLIGATIONS"
    assert d.rule_path == "v1:no-obligations"
    assert d.input_claims == () and d.evidence_ids == ()
    # the populated ladder is unchanged: all-accounted still allows,
    # the unestablished fabric still falls to UNVERIFIED
    assert ObligationPolicy().decide(
        fab, _ledger(), CAND).result == "PARTIAL_TRANSPORT_ALLOWED"
    assert ObligationPolicy().decide(
        Fabric(), _ledger(), CAND).result == "UNVERIFIED"
