"""UnitOutcome and StepResult: the unit/step result records (RF-811 first leaf — every concern module and ~25 test files need the types).

Moved VERBATIM from orchestrator.py (byte-identical
bodies; the 2,000,000-byte tracked-file cap forced the split).
Extraction only — no behavior, contract, or journaling change.
The names stay re-importable from capybase.orchestrator (the
compatibility surface for the test suite's imports and the
monkeypatch seams that resolve through orchestrator's globals).
"""

from __future__ import annotations

from capybase.conflict_extractor import SkippedPath
from capybase.conflict_model import CandidateResolution, ConflictUnit, RiskDecision, VerificationResult
from dataclasses import dataclass, field

# Sentinel for "not in cache" (distinguishes a cached None from a cache miss).
_MISSING = object()

# A unit is "resolved" once a candidate is accepted.
@dataclass
class UnitOutcome:
    unit: ConflictUnit
    accepted: CandidateResolution | None = None
    decision: RiskDecision | None = None
    validation: VerificationResult | None = None
    attempts: list[CandidateResolution] = field(default_factory=list)
    # Carries the consensus report (if self-consistency was used) so the
    # step-level escalation can render alternate cluster representatives.
    consensus: object | None = None
    # Difficulty class assigned by the router ("simple" | "complex"), recorded
    # so the calibration model can learn that complex conflicts fail more often.
    difficulty: str | None = None
    # The full ConflictClassification (band + reasons) when routing ran. Typed
    # loosely to avoid an import cycle; it's a capybase.classifier.ConflictClassification.
    # None when routing is disabled (difficulty defaults to "complex").
    classification: object | None = None
    # Number of attempts made (0 on first-pass accept). Recorded so calibration
    # learns that retries correlate with risk. (= len(attempts) - 1 on accept,
    # or the count at escalation.)
    retry_count: int = 0
    # Escalation state for this unit. The run() loop infers escalation from
    # ``accepted is None``, but carrying the explicit reason lets a specific
    # escalation path (e.g. the wall-time budget) surface WHY it bailed, instead
    # of the caller overwriting it with a generic "could not resolve" message.
    # None/False on accept; set together on an escalation return.
    escalated: bool = False
    reason: str | None = None
    # S28-337/339 defer-to-ladder (flag-gated): the unit escalated at the
    # SECOND header-cap hit (recovery already spent) — run()'s per-unit
    # loop routes this marker into the file-level deterministic ladder
    # (whose rungs, incl. the side-consistency repair, get their chance)
    # BEFORE the escalation is accepted. The escalation itself is
    # unchanged — this is a carried second chance, not a verdict change.
    deferred_to_ladder: bool = False
    # Oscillation detection (CEGIS resilience): hashes of resolved_text seen
    # across retries for this unit, mapped to how many times each was seen.
    # If the same candidate appears 3+ times, the model is cycling (producing
    # the same code every retry) and the loop escalates instead of burning
    # more API tokens on a known-stuck state. Per-unit (not session-wide) so
    # it resets for each conflict. The threshold of 3 allows: (1) the initial
    # attempt, (2) one repair retry that legitimately confirms the same code
    # (the model was right and the validator was wrong), (3) a third identical
    # attempt = genuine stuck loop.
    _seen_candidate_hashes: dict[str, int] = field(default_factory=dict)
    # Normalized-form hashes (comments stripped + whitespace collapsed + lines
    # sorted) for the convergence check (Issue 4). Catches cosmetic-variation
    # cycling the exact-hash oscillation backstop misses.
    _seen_normalized_hashes: dict[str, int] = field(default_factory=dict)
    # Recent hard-failure signatures (Fix C: no-progress guard). Each entry is a
    # frozenset of (validator, message) tuples from one attempt's hard_failures.
    # When the last N signatures are identical, the loop is producing zero new
    # information → escalate. Keys on FAILURE shape (not candidate hashes) so it
    # catches the empty-output transport loop AND genuine stuck-on-one-error
    # cycling that the content-hash backstops structurally cannot reach.
    _recent_hard_failure_sigs: list = field(default_factory=list)
    # C12 (sprint-26): the empty-oscillation band — attempts alternate between
    # empty responses (no repairable text) and non-empty candidates rejected
    # for concrete parse defects (stray '@', missing terminator, expected
    # unqualified-id). One kind string per RETRY-rejected attempt. The
    # alternation starves the CEGIS loop: every empty retry discards the
    # defect candidate's progress, and the loop eventually dies on an empty
    # candidate — exactly when the shattered rescue needs non-empty text.
    _osc_attempt_kinds: list = field(default_factory=list)
    # The most recent (candidate, ValidationResult) pair whose resolved_text
    # was non-empty and rejected — the shattered-rescue retarget when the
    # no-progress guard fires on an empty candidate.
    _osc_last_defect: tuple | None = None
    # No-op cache (the analysis's "eliminate avoidable slow retries"): maps a
    # candidate's resolved_text hash → its VerificationResult. When the model
    # re-proposes the same candidate (common after a preservation-heuristic
    # retry), the validation is reused instead of re-running compilation/tests.
    _candidate_validation_cache: dict[str, object] = field(default_factory=dict)
    # Explainable-retrieval reasons (#9 step 5): one human-readable string per
    # retrieved few-shot example used in the prompt, recording WHY each was
    # chosen (same path/region kind/conflict shape, score, prior outcome). Empty
    # when no retrieval ran. Surfaced in accept reports for debuggability.
    retrieval_explanations: list[str] = field(default_factory=list)
    # Uniform resolution-attempt records (#idea 6 cohesion): one per mechanism
    # tried (exact_reuse, structural, sbcr, block_capture, each LLM iteration),
    # carrying (mechanism, candidate, validation, decision, reason). Parallel to
    # ``attempts`` (the bare candidate list, kept for backward compat) — this is
    # the structured record reports/metrics/dry-run read.
    resolution_attempts: list = field(default_factory=list)
    # s27-63: True when a whole-file mechanism (true_side_portfolio swap,
    # phase1 fast path, deletion-respect swap, midband takeover) later
    # replaced this path's resolution — the per-unit candidates here were
    # DISCARDED, so bucket classification must skip them (otherwise the
    # case is attributed to the stale per-unit mechanism instead of the
    # whole-file swap that actually produced the file).
    superseded: bool = False
    tests_passed: bool | None = None
    future_apply_probe_probed: bool | None = None
    future_apply_probe_applies: bool | None = None

@dataclass
class StepResult:
    step_index: int
    units_by_path: dict[str, list[ConflictUnit]] = field(default_factory=dict)
    skipped: list[SkippedPath] = field(default_factory=list)
    outcomes: list[UnitOutcome] = field(default_factory=list)
    escalated: bool = False
    reason: str | None = None
    # The step-level test gate: True / False when it gave a verdict, None
    # when no command is configured or it did not finish (then
    # tests_timed_out says which).
    tests_passed: bool | None = None
    # The gate ran past its budget and was killed: it gave no verdict.
    tests_timed_out: bool = False
    continued: bool = False
