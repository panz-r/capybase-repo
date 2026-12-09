"""Risk policy: turn a VerificationResult into an accept/retry/escalate action.

Implemented as a deterministic rules engine. The orchestrator consumes only the
``action`` — never how it was derived — so a calibrated classifier or conformal
predictor producing the same ``RiskDecision`` shape could drop in here.
"""

from __future__ import annotations

from capybase.conflict_model import RiskDecision, VerificationResult

# The severity axis: a ConflictUnit's ``severity`` string graded onto the
# numeric low=0/med=1/high=2 the recorded features carry. One table for the
# risk bump and the outcome recording, so the two gradings cannot drift.
CONFLICT_SEVERITY_WEIGHTS = {"low": 0.0, "medium": 1.0, "high": 2.0}


class RiskEngine:
    def __init__(
        self,
        *,
        max_retries_per_unit: int = 2,
        entropy_escalate_threshold: float = 0.6,
        min_agreement: float = 0.0,
        max_critic_retries_per_unit: int = 0,
        critic_confidence_escalate_threshold: float = 0.8,
        max_recovery_retries_per_unit: int = 2,
        enable_recovery_retry: bool = True,
    ) -> None:
        self.max_retries_per_unit = max_retries_per_unit
        self.entropy_escalate_threshold = entropy_escalate_threshold
        # Plurality floor for self-consistency on the accept path: if the
        # winner cluster holds less than this fraction of samples, the merge is
        # too uncertain to accept and is escalated. More interpretable than
        # entropy for small N (where even a 2-of-3 majority reads as ~0.92
        # entropy). 0.0 disables the check.
        self.min_agreement = min_agreement
        # Separate budget for verifier-critic disagreements (see config docs):
        # 0 = mirror the main budget so the critic gets as many chances as the
        # resolver. The orchestrator tracks critic-driven retries in a separate
        # counter (critic_retry_count) so they can't starve syntactic retries.
        self.max_critic_retries_per_unit = (
            max_critic_retries_per_unit or max_retries_per_unit
        )
        # When the critic budget is exhausted, escalate only if the critic's
        # verdict was high-confidence; otherwise accept-with-warning. 0.0 means
        # never confidence-escalate (the conservative default).
        self.critic_confidence_escalate_threshold = critic_confidence_escalate_threshold
        # Recovery retry budget for model self-refusals (needs_human). A model
        # that says "I can't" gets up to two recovery retries with a reframed
        # prompt before escalating — a struggling model often succeeds with
        # better scaffolding.
        # The orchestrator tracks these in a separate counter so they can't
        # starve syntactic/critic retries. Disabled by enable_recovery_retry=False.
        self.max_recovery_retries_per_unit = max_recovery_retries_per_unit
        self.enable_recovery_retry = enable_recovery_retry

    def _critic_budget(self, feats: dict) -> int:
        """The effective critic retry budget, scaled by intent coverage.

        A low-coverage merge (the model dropped a whole side's worth of units)
        is fundamentally wrong — the retry almost never converges, just loops.
        A high-coverage merge that the critic flagged is a subtle, fixable
        failure worth more retries. So scale the budget DOWN for low coverage
        and keep it at the configured ceiling for high:

          coverage >= 0.9  →  full budget
          0.5 <= coverage < 0.9  →  ceil/2 (rounded up)
          coverage < 0.5  →  1 (one shot, then escalate)

        Coverage comes from the IntentCoverageValidator's per-side ratios; we
        take the MIN of the two sides (the worse-preserved side governs). When
        coverage wasn't computed (validator inert / no entities added), fall
        back to the full configured budget.
        """
        base = self.max_critic_retries_per_unit
        cur = feats.get("current_preservation_ratio")
        rep = feats.get("replayed_preservation_ratio")
        ratios = [r for r in (cur, rep) if isinstance(r, (int, float))]
        if not ratios:
            return base
        cov = min(ratios)
        if cov >= 0.9:
            return base
        if cov >= 0.5:
            return max(1, (base + 1) // 2)  # ceil(base/2)
        return 1

    def _change_type_budget_factor(self, feats: dict) -> float:
        """Scale the retry budget by the replayed commit's semantic ROLE.

        Survey §5.2: grounds the budget in WHAT the commit is doing, not just
        coverage ratios. The factors are conservative — they MULTIPLY the base
        budget and only refactor drops below 1.0, so correctness-critical cases
        are never weakened:

          bugfix    → 1.5  (correctness-critical — give the model more chances)
          feature   → 1.0  (default; new behavior is acceptable)
          refactor  → 0.75 (behavior-preserving — should converge fast or escalate;
                            a refactor flailing across retries is a strong escalate
                            signal, so reclaim those wasted retries)
          test_only / config_update → 1.0 (these rarely need many retries; leave
                            the base budget intact rather than cutting — per the
                            "don't cut mechanisms for speed" directive)
          unknown   → 1.0  (neutral default when the role can't be classified)

        Returns 1.0 for any unrecognized/absent role. The factor is applied on
        top of the coverage-based ``_critic_budget`` for critic retries too.
        """
        role = feats.get("commit_change_type")
        if role == "bugfix":
            return 1.5
        if role == "refactor":
            return 0.75
        return 1.0

    def _effective_budget(self, feats: dict) -> int:
        """The main retry budget, scaled by the commit's change-type factor.

        The base ``max_retries_per_unit`` multiplied by the role factor (bugfix
        gets more, refactor gets fewer), floored at 1 and capped at 2× base so a
        bugfix can't unboundedly extend the loop. The cap protects latency while
        still giving correctness-critical fixes meaningful extra room.
        """
        factor = self._change_type_budget_factor(feats)
        scaled = self.max_retries_per_unit * factor
        # RR52-12: the zero floor is PINNED DESIGN (test_rr19_13 — the
        # gate-19b catch that REJECTED the honor-0 removal once
        # already): config 0 buys one repair retry per unit, it is not
        # a fail-fast switch; the documented fail-fast channel is the
        # per-unit max_retries OVERRIDE (many-unit files). The finding
        # lands as the config-surface annotation (config.py).
        return max(1, min(int(scaled), self.max_retries_per_unit * 2))

    def decide(
        self,
        result: VerificationResult,
        *,
        retry_count: int,
        failure_kind: str = "",
        consensus_entropy: float | None = None,
        consensus_agreement: float | None = None,
        critic_retry_count: int = 0,
        recovery_retry_count: int = 0,
        suspected_validator_error: bool = False,
        samples_ceiling_retries: int | None = None,
    ) -> RiskDecision:
        """Apply MVP rules in priority order.

        A candidate's ``failure_kind`` distinguishes genuine model refusals
        (escalate immediately) from transient/technical failures — request
        errors, parse failures, and token truncation — which are retried up to
        ``max_retries_per_unit`` before escalating. Other hard failures
        (markers, syntax, scope) are likewise retryable.

        When consensus signals are provided (from self-consistency voting),
        a passing candidate is escalated if the samples are too split — high
        entropy OR low agreement means no candidate is trustworthy even if one
        passed validators. Both must clear for accept.
        """
        feats = result.features
        # Change-type-aware budget: scale the retry ceiling by the
        # replayed commit's semantic role (bugfix → more, refactor → fewer).
        # Used for every retryable branch below; the critic budget applies the
        # same role factor on top of its coverage scaling (see _critic_budget).
        budget = self._effective_budget(feats)
        # S28-129: the samples/samples_complex ceiling (N - 1 retries) RAISES
        # the change-type-scaled budget — it is an upper limit on iterations,
        # never a reduction of it. None (default samples=1) keeps the
        # change-type scaling exactly as before.
        if samples_ceiling_retries is not None:
            budget = max(budget, samples_ceiling_retries)
        # Effective total retries: the orchestrator routes verifier_model
        # warnings to critic_retry_count and content-loss warnings to
        # retry_count. When BOTH co-occur, retry_count alone doesn't reflect
        # the total model calls. Use the combined count for the content-loss
        # budget gates so the loop terminates (fixes infinite retry when
        # content-loss + verifier_model co-occur).
        _total_retries = retry_count + critic_retry_count

        # --- immediate-escalate signals (CEGIS resilience) ---
        # no_op_repair: the model's SEARCH/REPLACE was a no-op (search ==
        # replace) — it's signaling it can't find anything to fix. Retrying
        # with the identical candidate is a guaranteed infinite loop.
        # suspected_validator_error: the model believes its code is correct
        # and the validator error is a false positive (e.g. from an unresolved
        # sibling hunk). Escalate immediately, preserving the candidate for
        # human review. no_op_repair bypasses the retry budget unconditionally.
        #
        # Monotonic pass-state: suspicion is a *request to investigate a
        # validator error*, and a candidate that passed ALL hard checks has no
        # error to investigate. Gating on ``not result.passed`` preserves the
        # escape hatch's purpose (escalate a genuinely-failing candidate the
        # model believes is misdiagnosed) while preventing a model assertion
        # from overriding a proven-correct candidate. (The flag previously fired
        # often, but flight-data audits showed it over-rode passing candidates
        # far more often than it rescued a true false positive.)
        # s27-82: gate on the candidate NOT passing — a verify-time repair
        # rung (delimiter/brace) can legitimately flip a no-op-edit
        # candidate to passing, and escalating a passing candidate was the
        # asymmetry the suspected_validator_error arm already avoids.
        if failure_kind == "no_op_repair" and not result.passed:
            return _escalate(result, [
                "repair was a no-op (search == replace) — model sees nothing to fix",
                "retrying would produce the identical candidate (infinite loop)",
            ])
        if suspected_validator_error and not result.passed:
            return _escalate(result, [
                "model suspects the validator error is a false positive",
                "candidate preserved for human review (suspected_validator_error=True)",
            ])

        # --- recovery retry for empty resolutions (sprint-20 S20.4) ---
        # flask-0006 class: the model returns empty text (often WITH a
        # needs_human self-report that surfaces as failure_kind=parse_failed,
        # not model_refusal — so the needs_human recovery branch below never
        # matches). NonEmptyResolutionValidator flags it
        # (features.empty_resolution); the technical/retryable branches would
        # re-ask the IDENTICAL prompt shape and get the identical empty back
        # (observed 3×, unanimously). Route the first such failure into the
        # same reframed recovery prompt the needs_human path uses
        # (build_recovery_prompt: escape hatch stripped, highly constrained
        # output contract) — the SAME separate budget and switch, so it is
        # bounded by the same recovery budget (two per unit by default) and
        # escalates unchanged when the reframed asks also come back empty.
        # Scope: CONTENT empties only (parse_failed / no failure kind).
        # Transport failures (request_failed, truncated) also produce
        # empty candidates, but there was no content to reframe — a
        # recovery prompt can't fix a transport error, and stealing them
        # from the technical branch broke its retry_count contract (the
        # V8 CASE_TIMEOUT invariant, pinned by
        # test_run_escalates_fast_on_repeated_transient_failures).
        # (RR57-69: an "lsp_failed" kind lived here with NO emitter
        # anywhere — the LSP technical-retry arm was dead vocabulary.)
        if (
            feats.get("empty_resolution")
            and failure_kind not in ("request_failed", "truncated")
            and self.enable_recovery_retry
            and recovery_retry_count < self.max_recovery_retries_per_unit
        ):
            return RiskDecision(
                action="retry",
                reasons=["empty resolution; recovery retry with reframed prompt"],
                required_followups=["__recovery_retry__"],
                risk_score=None,
            )

        # --- technical failures: retry, then escalate ---
        # Includes LSP/type-check failures: a candidate that introduces new
        # type errors is almost always a small localized mistake the model can
        # fix on retry with the diagnostic feedback.
        if failure_kind in ("request_failed", "parse_failed", "truncated"):
            reason = (
                result.hard_failures[0].message
                if result.hard_failures
                else f"{failure_kind}: no usable resolution"
            )
            if retry_count < budget:
                return RiskDecision(
                    action="retry",
                    reasons=[reason],
                    required_followups=[reason],
                )
            return _escalate(result, [reason, "max retries exhausted"])

        # --- recovery retry for model self-refusals (needs_human) ---
        # Before the absolute escalate: a model that self-reported needs_human
        # gets up to TWO recovery retries with a reframed prompt
        # (build_recovery_prompt). A struggling model often succeeds with
        # better scaffolding; a model that refuses three times is genuinely
        # stuck. The orchestrator detects the recovery-retry reason marker and
        # selects the recovery prompt. Bounded by
        # max_recovery_retries_per_unit (default 2); disabled by
        # enable_recovery_retry=False. Uses a SEPARATE counter so it can't starve
        # the syntactic or critic budgets.
        if (
            (failure_kind == "model_refusal" or feats.get("model_needs_human"))
            and self.enable_recovery_retry
            and recovery_retry_count < self.max_recovery_retries_per_unit
        ):
            return RiskDecision(
                action="retry",
                reasons=["model self-reported needs_human; recovery retry with reframed prompt"],
                required_followups=["__recovery_retry__"],
                risk_score=None,
            )

        # --- absolute escalation: genuine model refusal ---
        if failure_kind == "model_refusal" or feats.get("model_needs_human"):
            return _escalate(result, ["model self-reported needs_human"])

        # --- hard scope violations: escalate immediately ---
        if not result.passed:
            for hf in result.hard_failures:
                if hf.validator == "exact_splice_scope":
                    return _escalate(
                        result, [f"scope violation: {hf.message}"]
                    )

        # --- retryable failures ---
        if not result.passed:
            reasons = [f"{hf.validator}: {hf.message}" for hf in result.hard_failures]
            if retry_count < budget:
                return RiskDecision(
                    action="retry",
                    reasons=reasons,
                    required_followups=reasons,
                )
            return _escalate(result, reasons + ["max retries exhausted"])

        # --- soft signals (warnings) ---
        soft: list[str] = [f"{w.validator}: {w.message}" for w in result.warnings]
        # Check the WARNING list (not raw features) for these soft-retry signals:
        # features are always recorded, but a warning only exists when the
        # validator is enabled (gated by config). So gating a validator off also
        # disables its retry behavior — turning off reject_if_drops_a_side means
        # the risk engine won't retry on it either.
        warning_names = {w.validator for w in result.warnings}
        # PoLL jury (§2.1): any verifier_model* critic (the preservation judge
        # "verifier_model" OR a jury member "verifier_model_<focus>") counts as a
        # critic disagreement — the union of the jury's flags.
        critic_flagged = any(
            n == "verifier_model" or n.startswith("verifier_model_")
            for n in warning_names
        )
        # Copying one side verbatim is a warning; treat as retryable then escalate.
        # RR21-11: the combined budget, like every sibling content-loss
        # gate below — the orchestrator's text-based retry routing can
        # bucket this retry under critic_retry_count, and the bare
        # retry_count check stayed 0 < budget forever (the loop the
        # _total_retries law exists to prevent).
        if "preservation_heuristic" in warning_names and _total_retries < budget:
            return RiskDecision(
                action="retry",
                reasons=soft or ["copied one side verbatim"],
                required_followups=soft,
            )
        # Dropping a side's additions is the same class
        # of "didn't actually merge" signal as copying one side — the candidate
        # silently lost a branch's change. Retry so the model gets another chance
        # to represent both sides; escalate if it keeps happening.
        # BUT: for exclusive choices (SAFE_SCALAR, GENERIC_EXCLUSIVE), picking
        # one side is defensible — retrying just oscillates between sides.
        # RR-F-26: the proof class and the warning come from TWO DIFFERENT
        # validators — exclusive_proof_class rides result.features from the
        # preservation heuristic's PASS, while both_sides_represented is the
        # token-set validator's INDEPENDENT fail (an exclusive choice drops
        # the loser side's tokens by construction, so the warning is present
        # whenever the class is set — the old comment's "its warning is
        # absent" confused the two validators). Discard it up front,
        # UNCONDITIONALLY: the old flow skipped only the retry (inside this
        # budget-gated branch), then fell into the content-loss escalation
        # below — escalating on attempt 0 with "persisted past the retry
        # budget" (false on attempt 0), and again at every exhausted budget
        # (the pass branch was never even reached past the gate). For this
        # class the warning is EXPECTED, not loss.
        proof_class = result.features.get("exclusive_proof_class")
        if proof_class in ("SAFE_SCALAR", "GENERIC_EXCLUSIVE"):
            warning_names.discard("both_sides_represented")
        if "both_sides_represented" in warning_names and _total_retries < budget:
            return RiskDecision(
                action="retry",
                reasons=soft or ["dropped a side's additions"],
                required_followups=soft,
            )
        # Intent-coverage floor: the deterministic
        # coverage check found a side's added structural units were dropped
        # below the configured fraction — a hard, quantitative backstop that
        # fires even when the LLM critic is uncertain or skipped. Same retry
        # contract as the other soft drops.
        if "intent_coverage" in warning_names and _total_retries < budget:
            return RiskDecision(
                action="retry",
                reasons=soft or ["intent coverage below floor"],
                required_followups=soft,
            )
        # Unattributed code: the merge
        # contains a unit present in NONE of the three sides — a hallucinated
        # helper/branch the model invented. The inverse failure mode of the
        # coverage drops above. Retry so the model removes or justifies it.
        if "unattributed_code" in warning_names and _total_retries < budget:
            return RiskDecision(
                action="retry",
                reasons=soft or ["unattributed code (unit in neither side)"],
                required_followups=soft,
            )
        # Dropping a base-referenced dependency (SafeMerge necessary
        # condition): the merge silently removed a symbol base + both sides kept
        # — a semantic regression the syntactic checks miss. Retry so the model
        # re-includes it; escalate if it persists.
        if "referenced_symbol_dropped" in warning_names and _total_retries < budget:
            return RiskDecision(
                action="retry",
                reasons=soft or ["dropped a base-referenced dependency"],
                required_followups=soft,
            )
        # Dropping a symbol a LATER source commit depends on: the
        # FutureObligationValidator flags this as a warning. Retry so the model
        # re-includes the symbol; escalate if it persists (same class as the
        # side-obligation + dependency drops above — "didn't preserve what the
        # branch needs").
        if "future_obligation" in warning_names and _total_retries < budget:
            return RiskDecision(
                action="retry",
                reasons=soft or ["dropped a symbol a later commit needs"],
                required_followups=soft,
            )
        # Content-loss warnings that persisted past the retry budget must
        # ESCALATE, not silently accept. The retry branches above only fire
        # while ``retry_count < budget``; once exhausted they fall through, and
        # without this guard the merge was accepted-with-warning — a silent
        # wrong accept (data loss: a dropped safety check, import, function, or
        # later-commit dependency). The docstrings above promise "escalate if
        # it persists"; this delivers that. The more-heuristic warnings
        # (``preservation_heuristic`` copy-one-side, ``unattributed_code``) are
        # NOT here — a verbatim copy of one side can be a valid merge for a
        # trivial conflict, so they accept-with-warning when exhausted.
        _content_loss = {
            "both_sides_represented", "intent_coverage",
            "referenced_symbol_dropped", "future_obligation",
        }
        if warning_names & _content_loss:
            return _escalate(
                result,
                [
                    "content-loss warning persisted past the retry budget",
                    *soft,
                ],
            )
        # Verifier-model critic disagreement (Proposer-Critic): the
        # LLM judge flagged the resolution as dropping a side's INTENT — the one
        # semantic signal no syntactic validator can make. The critic gets its
        # OWN retry budget (max_critic_retries_per_unit, default = mirror the
        # main budget) tracked separately by the orchestrator, so a stubborn
        # dropped-intent case can't starve the syntactic-CEGIS retries.
        #
        # When the critic budget still has room → retry. The orchestrator seeds
        # the critic's verdict into the repair prompt (as a synthesized failure),
        # so the retry is grounded in concrete feedback ("may drop replayed side
        # intent") rather than a feedback-free regeneration.
        #
        # When the critic budget is exhausted → escalate iff the critic was
        # HIGH-confidence (verifier_confidence >= threshold); otherwise fall
        # through to accept-with-warning (the conservative default — a soft
        # signal biases toward retry but doesn't hard-block a structurally-valid
        # merge the judge was merely unsure about).
        if critic_flagged:
            # Coverage-aligned budget: scale the critic retry ceiling by how
            # much of each side's intent survived. A fundamentally-wrong (low-
            # coverage) merge gets few retries; a subtle high-coverage failure
            # gets the full budget. Bounds the latency of the deep-retry stall.
            critic_budget = max(
                1, int(self._critic_budget(feats) * self._change_type_budget_factor(feats))
            )
            if critic_retry_count < critic_budget:
                return RiskDecision(
                    action="retry",
                    reasons=soft or ["verifier flagged dropped intent"],
                    required_followups=soft,
                )
            if (
                self.critic_confidence_escalate_threshold > 0.0
                and float(feats.get("verifier_confidence", 0.0))
                >= self.critic_confidence_escalate_threshold
            ):
                return _escalate(
                    result,
                    [
                        f"verifier flagged dropped intent with confidence "
                        f">= {self.critic_confidence_escalate_threshold:.2f} after "
                        f"{critic_retry_count} critic retries",
                        *soft,
                    ],
                )
            # Low-confidence flag, budget exhausted → fall through to accept.

        # Passed with no hard signals: accept — unless consensus shows no
        # reliable majority. Two complementary signals for small N:
        #   * entropy: escalate when samples are maximally split (≥ threshold);
        #   * agreement: escalate when the winner holds < min_agreement of
        #     samples (more interpretable than entropy for N=3, where even a
        #     2-of-3 majority reads as ~0.92 entropy). Both must clear for
        #     accept. This is the conformal-escalation signal for genuinely
        #     uncertain merges.
        if consensus_entropy is not None and consensus_entropy >= self.entropy_escalate_threshold:
            return _escalate(
                result,
                [
                    f"consensus entropy {consensus_entropy:.2f} >= "
                    f"threshold {self.entropy_escalate_threshold:.2f}",
                    *soft,
                ],
            )
        if (
            self.min_agreement > 0.0
            and consensus_agreement is not None
            and consensus_agreement < self.min_agreement
        ):
            return _escalate(
                result,
                [
                    f"consensus agreement {consensus_agreement:.2f} < "
                    f"min_agreement {self.min_agreement:.2f}",
                    *soft,
                ],
            )
        score = _risk_score(feats)
        return RiskDecision(
            action="accept",
            reasons=soft or ["all hard checks passed"],
            risk_score=score,
        )


def _escalate(result: VerificationResult, reasons: list[str]) -> RiskDecision:
    return RiskDecision(
        action="escalate",
        reasons=reasons,
        risk_score=1.0,
        required_followups=reasons,
    )


def _risk_score(feats: dict) -> float:
    """A crude 0..1 risk score for journaling/future calibration.

    Not used for decisions in the MVP; recorded so a calibrated model can
    later learn from it. Lower is safer.
    """
    score = 0.0
    if feats.get("model_needs_human"):
        score += 0.5
    if feats.get("copied_one_side"):
        score += 0.2
    if feats.get("markers_remaining") or feats.get("whole_file_markers_remaining"):
        score += 0.3
    if not feats.get("syntax_passed", True):
        score += 0.3
    # Candidate-ref design P3 (s27): UNKNOWN is not pass — an oracle that
    # could not run must raise risk, just less than a failure it would have
    # caught. (syntax_passed is ABSENT on the unknown paths — the default
    # True would otherwise silently skip this.)
    if feats.get("syntax_outcome") == "unknown":
        score += 0.2
    # Pre-resolution conflict severity: high-severity conflicts
    # (large + definition-touching) get a small risk bump. The feature map
    # carries the unit's severity STRING (the spine's "severity" key, seeded
    # before decide() runs) — the numeric conflict_severity is minted later,
    # at outcome recording, after decide() ran, so reading it here always
    # took the medium default and the high bump never fired.
    severity = CONFLICT_SEVERITY_WEIGHTS.get(feats.get("severity"), 1.0)
    score += 0.1 * severity  # up to +0.2 for high
    return min(1.0, score)
