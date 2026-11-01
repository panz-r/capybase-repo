"""M7 / EF-F (S29-255): the repair adapter — EF7's invariant live
(the model proposes, the deterministic verifier establishes), the
candidate-content freshness (the instance EF-D's review named), and
the parity gate over accepted/rejected plans.
"""

from __future__ import annotations

from capybase.cluster_repair import (
    RepairApplication,
    build_repair_plan,
)
from capybase.evidence_fabric import (
    CLASS_MODEL_PROPOSAL,
    ClaimState,
    EntityRef,
    Fabric,
    freshness,
)
from capybase.fingerprints import candidate_fingerprint
from capybase.repair_fabric_adapter import (
    PLAN_PREDICATES,
    adapt_repair_plan,
    plan_claim_keys,
    shadow_parity,
)

CAND = EntityRef("candidate", "sess-4:step3")
TEXTS = {"caller.py": "def f():\n    return compute(cfg)\n"}


def _plan(origin="model"):
    app = RepairApplication(
        file="caller.py",
        new_text=TEXTS["caller.py"].replace("compute(cfg)",
                                            "compute_fast(cfg)"),
        mechanism="model_operations", evidence=("e",),
        changed_lines=(2,),
        rewrites=(("compute(cfg)", "compute_fast(cfg)"),))
    return build_repair_plan(
        [app], origin=origin, scope=("caller.py",),
        expected_effect="eliminate D0:caller.py:compute")


def _adapt(plan=None, reasons=(), texts=None, recorder=None):
    return adapt_repair_plan(
        plan if plan is not None else _plan(),
        candidate_texts=texts if texts is not None else TEXTS,
        candidate_ref=CAND, plan_reasons=list(reasons),
        recorder=recorder)


def test_ef7_the_model_proposes_the_verifier_establishes():
    """THE invariant, live: a model-origin plan's three claims
    (applicable / obligation-preserving / in-scope) are ESTABLISHED
    — by the PROOF record, never by the MODEL_PROPOSAL that also
    rides (context, counted as a witness, structurally unable to
    establish)."""
    events: list[tuple[str, dict]] = []
    _adapt(recorder=lambda et, p: events.append((et, p)))
    fab = Fabric.from_events(events)    # the journal replay
    keys = plan_claim_keys(_plan(), CAND)
    assert [k[0] for k in keys] == list(PLAN_PREDICATES)
    pid = f"{_plan().plan_id}:{candidate_fingerprint(TEXTS)[:12]}"
    for key in keys:
        assert fab.claim_state(key) == ClaimState.ESTABLISHED
        assert fab.witnesses(key) == (
            f"model:{pid}", f"verify-plan:{pid}")
    kinds = [e for e, _p in events]
    assert kinds.count("claim_created") == 3
    assert kinds.count("evidence_observed") == 2   # proposal + proof
    # the deterministic-origin plan: no proposal record at all
    det = _adapt(plan=_plan(origin="deterministic"))
    det_pid = (f"{_plan(origin='deterministic').plan_id}:"
               f"{candidate_fingerprint(TEXTS)[:12]}")
    for key in plan_claim_keys(_plan(origin="deterministic"), CAND):
        assert det.claim_state(key) == ClaimState.ESTABLISHED
        assert det.witnesses(key) == (f"verify-plan:{det_pid}",)
    assert not any(
        r.evidence_class == CLASS_MODEL_PROPOSAL for r in det.records)


def test_the_rejected_plan_is_refuted_not_unestablished():
    """The guards SPOKE: a rejected plan's claims are REFUTED (the
    verifier's contradiction is proof-class), the reasons carried;
    parity agrees with the legacy plan_rejected."""
    fab = _adapt(reasons=["operation outside plan scope",
                          "preimage mismatch"])
    for key in plan_claim_keys(_plan(), CAND):
        assert fab.claim_state(key) == ClaimState.REFUTED
    rec = fab.records[-1]
    assert rec.raw_details["verdict"] == "rejected"
    assert "outside plan scope" in rec.raw_details["reasons"][0]
    agrees, discrepancies = shadow_parity(
        _plan(), fab, candidate_ref=CAND,
        plan_reasons=["x"])
    assert agrees and discrepancies == []


def test_candidate_content_freshness():
    """THE instance EF-D's review named: the verification is scoped
    to the CANDIDATE CONTENT (the fingerprint service's
    candidate_fingerprint) — the next repair round mutates the
    candidate and a replay stales the claims out of authority."""
    fab = _adapt()
    fp = candidate_fingerprint(TEXTS)
    same = {CAND.text: fp}
    mutated = dict(TEXTS, **{"caller.py": "def f():\n    return 9\n"})
    moved = {CAND.text: candidate_fingerprint(mutated)}
    key = plan_claim_keys(_plan(), CAND)[0]
    assert fab.claim_state(key, current=same) == \
        ClaimState.ESTABLISHED
    assert fab.claim_state(key, current=moved) == ClaimState.UNKNOWN
    assert all(freshness(r, moved) == "STALE" for r in fab.records)
    # and the mutation itself flips the fingerprint
    assert candidate_fingerprint(mutated) != fp


def test_parity_tamper_names_every_predicate():
    fab = _adapt()
    empty = Fabric()
    agrees, discrepancies = shadow_parity(
        _plan(), empty, candidate_ref=CAND, plan_reasons=())
    assert not agrees
    assert discrepancies == [
        f"{p}: fabric UNKNOWN != legacy ESTABLISHED"
        for p in PLAN_PREDICATES]
    # a rejected-legacy vs an established-fabric is caught too
    agrees2, discrepancies2 = shadow_parity(
        _plan(), fab, candidate_ref=CAND, plan_reasons=["x"])
    assert not agrees2 and len(discrepancies2) == 3


def test_the_retry_against_a_mutated_candidate_is_a_new_pass():
    """The review's catch (the EF-E lesson generalized): the SAME
    plan retried after the candidate mutated elsewhere is a NEW
    verification — the acceptance must LAND (never swallowed by
    first-wins onto the earlier rejection), and the freshness law
    arbitrates: no world -> CONTESTED (the honest history of both
    verdicts); the round-2 world -> the stale rejection filters and
    the fresh acceptance establishes."""
    texts_v1 = dict(TEXTS, **{"other.py": "a = 1\n"})
    texts_v2 = dict(TEXTS, **{"other.py": "a = 2\n"})
    events: list[tuple[str, dict]] = []
    adapt_repair_plan(
        _plan(), candidate_texts=texts_v1, candidate_ref=CAND,
        plan_reasons=["preimage mismatch"],
        recorder=lambda et, p: events.append((et, p)))
    adapt_repair_plan(
        _plan(), candidate_texts=texts_v2, candidate_ref=CAND,
        plan_reasons=[],
        recorder=lambda et, p: events.append((et, p)))
    fab = Fabric.from_events(events)
    verdicts = sorted(r.raw_details["verdict"] for r in fab.records
                      if r.raw_details.get("verdict"))
    assert verdicts == ["established", "rejected"]   # both landed
    key = plan_claim_keys(_plan(), CAND)[0]
    assert fab.claim_state(key) == ClaimState.CONTESTED   # history
    assert fab.claim_state(key, current={
        CAND.text: candidate_fingerprint(texts_v2)}) == \
        ClaimState.ESTABLISHED        # the fresh world arbitrates
    assert fab.claim_state(key, current={
        CAND.text: candidate_fingerprint(texts_v1)}) == \
        ClaimState.REFUTED            # and so does the stale one


def test_rr19_69_malformed_candidate_ref_raises_valueerror():
    """RR19-69 (fails pre-fix): plan_claim_keys coerced the candidate ref
    inline and dereferenced .text — an unparseable ref (None from coerce)
    crashed with a bare AttributeError while the sibling adapter
    (adapt_repair_plan) validates the same coerce with a named
    ValueError; both faces of the module now speak the same contract."""
    import pytest
    from types import SimpleNamespace as NS
    from capybase.repair_fabric_adapter import plan_claim_keys
    plan = NS(plan_id="p1")
    keys = plan_claim_keys(plan, "candidate:c1")
    assert len(keys) == 3 and all(k[2] == "candidate:c1" for k in keys)
    with pytest.raises(ValueError, match="parseable ref"):
        plan_claim_keys(plan, "not-a-ref")
    with pytest.raises(ValueError, match="parseable ref"):
        plan_claim_keys(plan, "")
