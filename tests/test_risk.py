from capybase.conflict_model import (
    VerificationFailure,
    VerificationResult,
    VerificationWarning,
)
from capybase.risk import RiskEngine


def _result(passed, features, failures=None, warnings=None):
    return VerificationResult(
        candidate_id="c", unit_id="u", passed=passed,
        features=features,
        hard_failures=failures or [], warnings=warnings or [],
    )


def test_accept_on_pass():
    eng = RiskEngine(max_retries_per_unit=2)
    d = eng.decide(_result(True, {"syntax_passed": True}), retry_count=0)
    assert d.action == "accept"


def test_escalate_on_needs_human():
    # Recovery retry disabled → needs_human escalates immediately (the legacy
    # behavior; with recovery on, a refusal gets one reframed retry first).
    eng = RiskEngine(enable_recovery_retry=False)
    d = eng.decide(_result(False, {"model_needs_human": True}), retry_count=0)
    assert d.action == "escalate"


def test_escalate_on_scope_violation():
    eng = RiskEngine()
    res = _result(
        False, {"splice_scope_ok": False},
        failures=[VerificationFailure(validator="exact_splice_scope", message="touched outside")],
    )
    d = eng.decide(res, retry_count=0)
    assert d.action == "escalate"


def test_passing_candidate_not_escalated_by_suspicion():
    """V8 regression (sea-orm-history-0016): the model set
    suspected_validator_error=true on a candidate that PASSED all hard checks.
    Pre-fix this unconditionally escalated (the suspicion check ran before the
    passed/hard_failures logic), wasting a proven-correct resolution. Monotonic
    pass-state: a passing candidate has no validator error to be suspicious OF,
    so suspicion cannot override a hard pass. It is accepted instead.

    Flight-data audit (V7+V8): the flag fired 21 times, rescued a true
    false-positive zero times, over-rode a passing candidate 9 times — so gating
    on ``not passed`` breaks no legitimate escape-hatch path."""
    eng = RiskEngine()
    res = _result(True, {"syntax_passed": True})  # passed, no hard failures
    d = eng.decide(res, retry_count=0, suspected_validator_error=True)
    assert d.action == "accept", (
        f"a passing candidate must not be escalated by model suspicion alone, "
        f"got {d.action}: {d.reasons}"
    )


def test_retry_then_escalate_on_failures():
    eng = RiskEngine(max_retries_per_unit=2)
    res = _result(
        False, {"markers_remaining": True},
        failures=[VerificationFailure(validator="no_conflict_markers", message="leaked")],
    )
    assert eng.decide(res, retry_count=0).action == "retry"
    assert eng.decide(res, retry_count=1).action == "retry"
    assert eng.decide(res, retry_count=2).action == "escalate"


def test_copied_one_side_retries():
    eng = RiskEngine(max_retries_per_unit=2)
    res = _result(
        True, {"copied_one_side": True},
        warnings=[VerificationWarning(validator="preservation_heuristic", message="copied")],
    )
    assert eng.decide(res, retry_count=0).action == "retry"


def test_dropped_a_side_retries():
    """Survey §5.1: silently dropping a side's additions is the same class of
    'didn't actually merge' signal as copying one side → retry, not accept.
    (Like copied_one_side, this is a soft signal: it retries while budget
    remains; once exhausted the merge is accepted-with-warning, matching the
    existing copied_one_side semantics.)"""
    eng = RiskEngine(max_retries_per_unit=2)
    res = _result(
        True, {"dropped_a_side": True},
        warnings=[VerificationWarning(validator="both_sides_represented", message="dropped")],
    )
    assert eng.decide(res, retry_count=0).action == "retry"


def test_verifier_critic_disagreement_retries():
    """The LLM critic flagged the resolution as dropping a side's intent — the
    one semantic signal no syntactic validator can make. Retry while the critic
    budget remains so the model gets another chance to preserve the dropped
    intent (the critic's verdict is seeded into the repair prompt so the retry
    is grounded in concrete feedback)."""
    eng = RiskEngine(max_retries_per_unit=2)
    res = _result(
        True, {"verifier_checked": True, "verifier_preserves_replayed": False,
               "verifier_confidence": 0.5},
        warnings=[VerificationWarning(
            validator="verifier_model", message="may drop replayed side intent",
        )],
    )
    assert eng.decide(res, retry_count=0, critic_retry_count=0).action == "retry"
    assert eng.decide(res, retry_count=0, critic_retry_count=1).action == "retry"


def test_verifier_critic_disagreement_accepts_when_budget_exhausted():
    """A persistent LOW-CONFIDENCE critic disagreement (critic budget exhausted,
    confidence below the escalation threshold) is accepted-with-warning — a soft
    signal biases toward retry but, once the budget is gone, does not hard-block
    a structurally-valid merge the judge was merely unsure about."""
    eng = RiskEngine(max_retries_per_unit=2, critic_confidence_escalate_threshold=0.8)
    res = _result(
        True, {"verifier_checked": True, "verifier_preserves_replayed": False,
               "verifier_confidence": 0.3},
        warnings=[VerificationWarning(
            validator="verifier_model", message="may drop replayed side intent",
        )],
    )
    # critic_retry_count == max_critic_retries_per_unit (mirrors 2) + low conf
    # → no more retries, no confidence escalation → accept-with-warning.
    assert eng.decide(res, retry_count=0, critic_retry_count=2).action == "accept"


def test_verifier_critic_budget_is_separate_from_main():
    """The critic gets its OWN budget: a critic-driven retry does NOT consume the
    syntactic retry_count, and vice versa. So a stubborn dropped-intent case
    can't starve the syntactic-CEGIS retries (and the resolver keeps its full
    budget for hard failures even after several critic retries)."""
    eng = RiskEngine(max_retries_per_unit=2, max_critic_retries_per_unit=3)
    wres = _result(
        True, {"verifier_confidence": 0.5},
        warnings=[VerificationWarning(
            validator="verifier_model", message="may drop replayed side intent",
        )],
    )
    # Main budget fully exhausted (retry_count=2) but critic budget has room → retry.
    assert eng.decide(wres, retry_count=2, critic_retry_count=0).action == "retry"
    assert eng.decide(wres, retry_count=2, critic_retry_count=2).action == "retry"
    # Critic budget exhausted (3) → falls through (accept/escalate by confidence).
    assert eng.decide(wres, retry_count=0, critic_retry_count=3).action == "accept"


def test_critic_budget_scales_down_for_low_coverage():
    """A low-coverage merge (the model dropped a whole side's worth of units) is
    fundamentally wrong — retrying rarely converges, just loops (the A/B's stall).
    So the critic retry budget scales DOWN with coverage: low coverage → 1 retry
    max, then escalate. Bounds latency without sacrificing the high-coverage
    cases that ARE worth retrying."""
    eng = RiskEngine(max_retries_per_unit=4, max_critic_retries_per_unit=4)
    wres = _result(
        True, {"verifier_confidence": 0.5, "replayed_preservation_ratio": 0.3},
        warnings=[VerificationWarning(
            validator="verifier_model", message="may drop replayed side intent",
        )],
    )
    # Low coverage (0.3 < 0.5) → budget 1: one retry, then escalate/accept.
    assert eng.decide(wres, retry_count=0, critic_retry_count=0).action == "retry"
    assert eng.decide(wres, retry_count=0, critic_retry_count=1).action != "retry"


def test_critic_budget_keeps_full_for_high_coverage():
    """A high-coverage merge the critic flagged is a subtle, fixable failure —
    worth the full retry budget (coverage >= 0.9 → no scaling)."""
    eng = RiskEngine(max_retries_per_unit=4, max_critic_retries_per_unit=4)
    wres = _result(
        True, {"verifier_confidence": 0.5,
               "current_preservation_ratio": 1.0,
               "replayed_preservation_ratio": 0.95},
        warnings=[VerificationWarning(
            validator="verifier_model", message="may drop replayed side intent",
        )],
    )
    # High coverage → full budget (4): retries through critic_retry_count=3.
    for i in range(4):
        assert eng.decide(wres, retry_count=0, critic_retry_count=i).action == "retry", i
    assert eng.decide(wres, retry_count=0, critic_retry_count=4).action != "retry"


def test_critic_budget_no_coverage_falls_back_to_full():
    """When coverage wasn't computed (validator inert / no entities added), the
    budget is the full configured ceiling — coverage-alignment is opt-in via the
    IntentCoverageValidator having run, not a hard requirement."""
    eng = RiskEngine(max_retries_per_unit=3, max_critic_retries_per_unit=3)
    assert eng._critic_budget({}) == 3
    assert eng._critic_budget({"replayed_preservation_ratio": None}) == 3


def test_jury_union_any_critic_member_routes_to_retry():
    """PoLL jury (§2.1): ANY verifier_model* critic member's warning triggers the
    critic retry path — the preservation judge (verifier_model) OR a jury member
    (verifier_model_conflict). Union of findings, not voting: a flag from EITHER
    judge is enough to retry (coverage > voting for merge correctness)."""
    eng = RiskEngine(max_retries_per_unit=2, max_critic_retries_per_unit=2)
    # The conflict critic flags it (not the preservation critic) → still retries.
    res = _result(
        True, {"verifier_confidence": 0.5},
        warnings=[VerificationWarning(
            validator="verifier_model_conflict", message="semantic contradiction",
        )],
    )
    assert eng.decide(res, retry_count=0, critic_retry_count=0).action == "retry"


def test_unattributed_code_warning_retries():
    """The spurious-addition guard: a merge containing a unit in
    NEITHER side triggers a retry so the model removes or justifies it."""
    eng = RiskEngine(max_retries_per_unit=2)
    res = _result(
        True, {"unattributed_code_checked": True, "unattributed_code_count": 1},
        warnings=[VerificationWarning(
            validator="unattributed_code",
            message="unattributed code: function 'ghost' appears in neither side",
        )],
    )
    assert eng.decide(res, retry_count=0).action == "retry"
    assert eng.decide(res, retry_count=1).action == "retry"
    # Budget exhausted → accept-with-warning (soft signal, like the coverage drops).
    assert eng.decide(res, retry_count=2).action == "accept"



def test_verifier_critic_high_confidence_escalates_when_budget_exhausted():
    """When the critic budget is exhausted AND the critic was high-confidence,
    escalate instead of accepting — merge correctness is essential, so a judge
    that's quite sure a side was dropped must not let the merge through. Uses the
    previously-ignored verifier_confidence field."""
    eng = RiskEngine(max_retries_per_unit=2, critic_confidence_escalate_threshold=0.8)
    res = _result(
        True, {"verifier_checked": True, "verifier_preserves_replayed": False,
               "verifier_confidence": 0.9},
        warnings=[VerificationWarning(
            validator="verifier_model", message="may drop replayed side intent",
        )],
    )
    assert eng.decide(res, retry_count=0, critic_retry_count=2).action == "escalate"


def test_verifier_critic_confidence_gate_disabled_never_escalates():
    """critic_confidence_escalate_threshold=0.0 disables confidence escalation —
    a high-confidence flag still accepts-with-warning when the budget is gone
    (the conservative default, never hard-blocking on the critic alone)."""
    eng = RiskEngine(max_retries_per_unit=2, critic_confidence_escalate_threshold=0.0)
    res = _result(
        True, {"verifier_confidence": 0.99},
        warnings=[VerificationWarning(
            validator="verifier_model", message="may drop replayed side intent",
        )],
    )
    assert eng.decide(res, retry_count=0, critic_retry_count=2).action == "accept"


def test_verifier_critic_pass_does_not_retry():
    """A critic that CONFIRMS both sides preserved is not a retry signal — the
    candidate is accepted (subject to the other checks)."""
    eng = RiskEngine(max_retries_per_unit=2)
    res = _result(
        True, {"verifier_checked": True, "verifier_preserves_current": True,
               "verifier_preserves_replayed": True},
    )
    assert eng.decide(res, retry_count=0).action == "accept"


# --- failure_kind: retry technical failures, escalate genuine refusals ---


def test_request_failed_retries_then_escalates():
    eng = RiskEngine(max_retries_per_unit=2)
    res = _result(False, {})
    assert eng.decide(res, retry_count=0, failure_kind="request_failed").action == "retry"
    assert eng.decide(res, retry_count=1, failure_kind="request_failed").action == "retry"
    assert eng.decide(res, retry_count=2, failure_kind="request_failed").action == "escalate"


def test_parse_failed_retries():
    eng = RiskEngine(max_retries_per_unit=2)
    res = _result(False, {})
    assert eng.decide(res, retry_count=0, failure_kind="parse_failed").action == "retry"


def test_truncated_retries():
    eng = RiskEngine(max_retries_per_unit=2)
    res = _result(False, {})
    assert eng.decide(res, retry_count=0, failure_kind="truncated").action == "retry"


def test_model_refusal_escalates_immediately():
    # Recovery retry disabled → genuine refusal escalates even on retry 0 (the
    # legacy behavior; with recovery on, a refusal gets one reframed retry first).
    eng = RiskEngine(max_retries_per_unit=2, enable_recovery_retry=False)
    res = _result(False, {"model_needs_human": True})
    # genuine refusal: escalate even on retry 0
    assert eng.decide(res, retry_count=0, failure_kind="model_refusal").action == "escalate"


# --- consensus agreement (Step 5 wiring): min_agreement on the accept path ---


def test_low_agreement_escalates_on_accept_path():
    # A passing candidate whose consensus winner holds < min_agreement of
    # samples is too uncertain to accept → escalate. min_agreement is more
    # interpretable than entropy for small N.
    eng = RiskEngine(max_retries_per_unit=2, min_agreement=0.5)
    res = _result(True, {"syntax_passed": True})
    d = eng.decide(res, retry_count=0, consensus_agreement=0.34)
    assert d.action == "escalate"


def test_high_agreement_accepts():
    eng = RiskEngine(max_retries_per_unit=2, min_agreement=0.5)
    res = _result(True, {"syntax_passed": True})
    d = eng.decide(res, retry_count=0, consensus_agreement=0.67)
    assert d.action == "accept"


def test_min_agreement_zero_disables_check():
    # Default: no agreement floor → agreement signal is ignored.
    eng = RiskEngine(max_retries_per_unit=2, min_agreement=0.0)
    res = _result(True, {"syntax_passed": True})
    d = eng.decide(res, retry_count=0, consensus_agreement=0.1)
    assert d.action == "accept"


def test_agreement_escalate_reason_is_interpretable():
    eng = RiskEngine(max_retries_per_unit=2, min_agreement=0.5)
    res = _result(True, {"syntax_passed": True})
    d = eng.decide(res, retry_count=0, consensus_agreement=0.33)
    assert d.action == "escalate"
    assert any("agreement" in r and "0.33" in r for r in d.reasons)


def test_agreement_and_entropy_both_gate_accept():
    # Both signals must clear. Low agreement escalates even with low entropy.
    eng = RiskEngine(
        max_retries_per_unit=2, min_agreement=0.6, entropy_escalate_threshold=0.95,
    )
    res = _result(True, {"syntax_passed": True})
    assert eng.decide(
        res, retry_count=0, consensus_agreement=0.4, consensus_entropy=0.5,
    ).action == "escalate"


# ---------------------------------------------------------------------------
# Round 43 — content-loss soft warnings escalate when budget exhausted
# ---------------------------------------------------------------------------


def test_r43_content_loss_warning_escalates_when_budget_exhausted():
    """r43 (HIGH): a content-loss soft warning (dropped side, dropped dependency,
    intent coverage) that persists past the retry budget must ESCALATE, not
    silently accept. The surrounding docstrings promised 'escalate if it
    persists' but the code fell through to accept when the budget ran out — a
    silent wrong accept (data loss: a dropped safety check, import, or function).
    Only the more-heuristic warnings (copy-one-side, unattributed) accept-with-
    warning when exhausted; a definitive content drop escalates."""
    eng = RiskEngine(max_retries_per_unit=2)
    # referenced_symbol_dropped — a base-referenced dependency the merge removed.
    res = _result(
        True, {"dropped_referenced_symbol": True},
        warnings=[VerificationWarning(
            validator="referenced_symbol_dropped", message="dropped validate")],
    )
    # Budget exhausted (retry_count past the ceiling).
    assert eng.decide(res, retry_count=99).action == "escalate", (
        "content-loss warning silently accepted after budget exhausted"
    )


def test_r43_dropped_side_escalates_when_budget_exhausted():
    """r43: same escalation contract for both_sides_represented (a side's
    additions definitively dropped)."""
    eng = RiskEngine(max_retries_per_unit=2)
    res = _result(
        True, {"dropped_a_side": True},
        warnings=[VerificationWarning(
            validator="both_sides_represented", message="dropped")],
    )
    assert eng.decide(res, retry_count=99).action == "escalate"


def test_r43_intent_coverage_escalates_when_budget_exhausted():
    """r43: same escalation contract for intent_coverage (structural coverage
    below floor)."""
    eng = RiskEngine(max_retries_per_unit=2)
    res = _result(
        True, {"intent_coverage_min": 0.3},
        warnings=[VerificationWarning(
            validator="intent_coverage", message="below floor")],
    )
    assert eng.decide(res, retry_count=99).action == "escalate"


def test_r43_copy_one_side_still_accepts_when_exhausted():
    """r43 REGRESSION: the copy-one-side heuristic warning (preservation_
    heuristic) is a weaker, more-ambiguous signal than a definitive content
    drop — it still accepts-with-warning when the budget is exhausted (a
    verbatim copy of one side is a valid merge for a trivial/value-resolution
    conflict, just suboptimal). The escalation applies only to content-loss
    warnings, not this heuristic."""
    eng = RiskEngine(max_retries_per_unit=2)
    res = _result(
        True, {"copied_one_side": True},
        warnings=[VerificationWarning(
            validator="preservation_heuristic", message="copied")],
    )
    assert eng.decide(res, retry_count=99).action == "accept"



# ---------------------------------------------------------------------------
# RR-F-26: the exclusive-choice class accepts instead of escalating via
# the content-loss fallthrough
# ---------------------------------------------------------------------------


def test_rr_f26_safe_exclusive_accepts_on_attempt_zero():
    """RR-F-26: an exclusive scalar choice (SAFE_SCALAR proof) ALWAYS
    drops the loser side's tokens, so the token-set warning is present
    BY CONSTRUCTION (two independent validators: the proof rides
    features from the preservation heuristic's PASS, the warning from
    the token-set check's fail). The engine must ACCEPT the defensible
    choice — the old flow skipped only the RETRY, then fell into the
    content-loss escalation: 'persisted past the retry budget' on
    attempt 0, a false message for a first-try correct resolution."""
    eng = RiskEngine(max_retries_per_unit=2)
    res = _result(
        True,
        {"exclusive_proof_class": "SAFE_SCALAR", "copied_one_side": True,
         "dropped_a_side": True},
        warnings=[VerificationWarning(
            validator="both_sides_represented", message="drops 1.0.1")],
    )
    assert eng.decide(res, retry_count=0).action == "accept"


def test_rr_f26_safe_exclusive_accepts_when_budget_exhausted():
    """RR-F-26's second shape: past the retry budget the old outer
    branch (warning in names AND retries < budget) was never entered,
    so the proof-class pass never ran and the content-loss escalation
    fired regardless — the discard is unconditional now, and the class
    still accepts when exhausted."""
    eng = RiskEngine(max_retries_per_unit=2)
    res = _result(
        True,
        {"exclusive_proof_class": "GENERIC_EXCLUSIVE"},
        warnings=[VerificationWarning(
            validator="both_sides_represented", message="dropped")],
    )
    assert eng.decide(res, retry_count=99).action == "accept"


def test_rr_f26_unsafe_exclusive_still_retries():
    """The unsafe exclusive classes (DELETE_MODIFY, STRUCTURAL_CODE)
    keep the warning — the retry contract for genuinely-dangerous
    exclusive choices stands, and the r43 exhausted-budget escalation
    for the UNCLASSIFIED class is pinned separately."""
    eng = RiskEngine(max_retries_per_unit=2)
    res = _result(
        True,
        {"exclusive_proof_class": "DELETE_MODIFY"},
        warnings=[VerificationWarning(
            validator="both_sides_represented", message="dropped")],
    )
    assert eng.decide(res, retry_count=0).action == "retry"


def test_rr21_11_preservation_gate_uses_the_combined_budget():
    """RR21-11 (fails pre-fix): the preservation_heuristic gate was
    the ONE content-loss leg still checking bare retry_count while
    its five siblings (both_sides_represented, intent_coverage,
    unattributed_code, referenced_symbol_dropped, future_obligation)
    check _total_retries — and the orchestrator's text-based retry
    routing buckets retries by reason text, so a preservation retry
    whose soft text misses the content-loss terms increments
    critic_retry_count, retry_count stays 0, and the gate read
    0 < budget forever (probed pre-fix at critic=5/budget=2:
    preservation -> retry while both siblings -> escalate)."""
    eng = RiskEngine(max_retries_per_unit=2)
    res = _result(
        True, {"copied_one_side": True},
        warnings=[VerificationWarning(
            validator="preservation_heuristic", message="copied")])
    # retries routed to the critic bucket, past the budget: NOT a
    # retry — the exhausted fallthrough accepts-with-warning (the
    # copied_one_side semantics the suite freezes at retry_count=99)
    assert eng.decide(res, retry_count=0,
                      critic_retry_count=5).action == "accept"
    # the budget still buys retries when the total is under it
    assert eng.decide(res, retry_count=1,
                      critic_retry_count=0).action == "retry"
    assert eng.decide(res, retry_count=0,
                      critic_retry_count=1).action == "retry"
    # the exhausted fallthrough still accepts-with-warning (the
    # copied_one_side semantics the suite freezes)
    assert eng.decide(res, retry_count=99,
                      critic_retry_count=0).action == "accept"
