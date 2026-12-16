"""Core data model for capybase.

Every downstream subsystem (context building, resolution, verification,
risk, journal) consumes these types. They are intentionally richer than the
MVP needs so that structural merge, RAG, verifier models, and calibrated
risk can be added later without changing the orchestrator's contracts.

The cardinal invariant::

    A ConflictUnit becomes one or more CandidateResolutions;
    validators produce VerificationResults;
    risk policy chooses accept/retry/escalate;
    only the orchestrator mutates Git.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, Field, PrivateAttr, field_validator

# ---------------------------------------------------------------------------
# Conflict domain
# ---------------------------------------------------------------------------

SideLabel = Literal[
    "BASE",
    "CURRENT_UPSTREAM_SIDE",
    "REPLAYED_COMMIT_SIDE",
]
# The labels' one spelling. A typo in a re-typed literal survives a
# renderer (the bare string is interpolated straight into the prompt)
# where a ConflictSide constructor would reject it, so every seat names
# its constant instead of spelling the string again.
SIDE_LABEL_BASE: SideLabel = "BASE"
SIDE_LABEL_CURRENT_UPSTREAM: SideLabel = "CURRENT_UPSTREAM_SIDE"
SIDE_LABEL_REPLAYED: SideLabel = "REPLAYED_COMMIT_SIDE"

# The short side name's label; one spelling for the pick-a-side ternaries.
_SIDE_BY_NAME = {
    "base": SIDE_LABEL_BASE,
    "current": SIDE_LABEL_CURRENT_UPSTREAM,
    "replayed": SIDE_LABEL_REPLAYED,
}


def _side_label(side: str) -> SideLabel:
    """The model-facing label of a short side name (base/current/replayed)."""
    return _SIDE_BY_NAME[side]


UnitKind = Literal[
    "text_marker_block",
    "ast_region",
    "config_key",
    "import_block",
    "generated_file",
    "lockfile",
    "whole_file",
]


class ConflictSide(BaseModel):
    """One side of a three-way merge: base, current (upstream), or replayed."""

    label: SideLabel
    text: str
    blob_oid: str | None = None


class RelatedSnippet(BaseModel):
    path: str
    text: str
    reason: str = ""


class HistoricalExample(BaseModel):
    """A previously journaled resolution, usable as a retrieved example."""

    summary: str
    base: str
    current: str
    replayed: str
    resolved: str
    source: str = ""


class ConflictUnit(BaseModel):
    """A single resolvable conflict.

    In the MVP ``unit_kind`` is always ``text_marker_block`` and the unit
    corresponds to one ``<<<<<<< ... >>>>>>>`` block in the worktree file.
    Later it may originate from an AST region, a config key, an import block,
    a generated file, or a whole-file conflict — the downstream pipeline does
    not care.
    """

    session_id: str
    step_index: int
    path: str
    language: str | None = None
    conflict_type: str = "UU"  # git unmerged mode

    unit_id: str
    unit_kind: UnitKind = "text_marker_block"

    base: ConflictSide
    current: ConflictSide
    replayed: ConflictSide

    original_worktree_text: str
    # Inclusive 0-based [start_line, end_line] span of the marker block within
    # ``original_worktree_text`` (lines). None for non-marker units.
    marker_span: tuple[int, int] | None = None

    enclosing_symbol: str | None = None
    structural_metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("structural_metadata", mode="before")
    @classmethod
    def _metadata_none_to_dict(cls, v):
        # RR15-16: deserialized payloads can carry an explicit null —
        # normalize to {} so the field's dict contract holds for every
        # validating path (construction, model_validate_json); the
        # model_copy/assignment bypass stays covered by the `or {}`
        # guards at the read sites.
        return {} if v is None else v
    risk_tags: list[str] = Field(default_factory=list)
    # Graded severity computed at extraction from cheap pre-LLM
    # signals (hunk size, definition-touching, both-sides-changed-same-lines).
    # Distinct from risk_tags (validator-added violation names): this is a
    # pre-resolution triage signal for routing/escalation/attribution. Computed
    # by ``compute_severity`` so it's a pure function of already-extracted data.
    severity: Literal["low", "medium", "high"] = "medium"
    # RF-760/RR38-32: the marker block's OWN base interior (the diff3
    # ||||||| section) — the exact-scope base for a marker unit whose
    # ``base`` is the shared WHOLE stage-1 blob. Empty for merge-style
    # markers (extraction then declines to region-scoped obligations).
    marker_base_text: str = ""

    # The composed file as the whole-file gate last judged it: the original
    # with every accepted unit spliced in. The orchestrator's whole-file
    # repair puts it on the unit it seeds, for that one call alone, and a
    # prompt that speaks of the file's OTHER conflict blocks reads it while
    # it is there. Private: never dumped, never compared.
    _composed_worktree_text: str | None = PrivateAttr(default=None)

    @property
    def refined_sides(self) -> tuple[str, str, str] | None:
        """The diff3-minimized conflict sides, if available.

        ``_refine_with_diff3`` (conflict_extractor) runs ``git merge-file
        --diff3`` on the stage blobs to find the tightest possible conflict
        boundaries — adjacent non-conflicting lines that the worktree markers
        still include are stripped. When that tighter view exists, prompt
        builders should prefer it over the raw marker sides so a small model
        sees a minimal conflict window. Returns ``(current, base, replayed)``
        or None when no refinement is recorded (the raw sides are the truth).

        S30-161a: a refined hunk NARROWER than the worktree marker block is
        recorded together with ``refined_placement`` (the common-ground frame
        it was stripped to) — any resolution built from these sides MUST be
        re-embedded in that frame before splicing into the full
        ``marker_span``, or the stripped common lines drop (redis-0049's
        assembly line loss). ``resolve_structurally`` enforces this; other
        consumers must too.
        """
        refined = (self.structural_metadata or {}).get("diff3_refined")
        if not refined:
            return None
        # RR35-14: a refinement dict MISSING side keys is NOT three
        # empty refined sides — the old .get(""...) defaults read a
        # placement-only dict (prefix/suffix without the sides) as
        # "the refined truth is empty", and consumers spliced from
        # empties (the redis-0049 dropped-line class). Unjudgeable
        # falls back to the raw truth (None), per the doctrine.
        try:
            if not all(k in refined for k in
                       ("current", "base", "replayed")):
                return None
            return (
                refined["current"],
                refined["base"],
                refined["replayed"],
            )
        except (AttributeError, TypeError):
            return None


# ---------------------------------------------------------------------------
# Context
# ---------------------------------------------------------------------------


class TokenBudget(BaseModel):
    """The input-token budget for one LLM resolve prompt.

    ``total`` is the model's context window (0 = disabled → no enforcement,
    the historical default). ``reserved_for_completion`` is held back for the
    model's answer. :attr:`available` is what the prompt's INPUT must fit in;
    the prompt builder trims augmentation sections (few-shot, deps, surrounding
    context) to stay within it, always protecting the conflict sides + JSON
    contract.

    Built via :meth:`from_config` from a ``ModelConfig`` (whose
    ``context_window``/``completion_reserve`` fields), or constructed directly
    for tests.
    """

    total: int = 0
    reserved_for_completion: int = 1024

    @property
    def available(self) -> int:
        # total == 0 means "no window configured" → available 0 signals "do not
        # enforce" to the prompt builder (it short-circuits, current behavior).
        if self.total <= 0:
            return 0
        return max(0, self.total - self.reserved_for_completion)

    @property
    def enabled(self) -> bool:
        """True iff a context window is configured and enforcement is active."""
        return self.total > 0

    @classmethod
    def from_config(cls, model_cfg: Any) -> "TokenBudget":
        """Build a budget from a ``ModelConfig``'s window/reserve fields."""
        # RR35-13: a NEGATIVE completion_reserve is nonsense-but-
        # unvalidated TOML — the `or` replaced only falsy values, so
        # -500 survived and `available = window - (-500)` EXCEEDED
        # the window: every trim gate under-trimmed into server-side
        # truncation, the exact failure the field exists to prevent.
        # Clamped to 0 (the whole window for prompts — honest, never
        # over-admitting). RR39-26: the `or` also ate the one
        # LEGITIMATE falsy value — an explicit completion_reserve = 0
        # became 1024 and every trim gate over-trimmed by 1024 tokens
        # the user budgeted to keep (silent config non-fidelity, the
        # RR38-09 shape's surviving half).
        _reserve = max(0, int(getattr(model_cfg, "completion_reserve", 1024)))
        # RR57-68: a NEGATIVE configured context_window (the unclamped
        # twin of the RR35-13 reserve fix) silently disabled window
        # enforcement — every `total - reserve` check underflowed and
        # passed. max(0, ...) keeps the misconfiguration honest (an
        # unusable 0, never a negative free-for-all).
        return cls(
            total=max(0, int(getattr(model_cfg, "context_window", 0) or 0)),
            reserved_for_completion=max(0, _reserve),
        )


#: RF-964 / RR57-15/47: the estimator's identity, journaled at every
#: pre-call size guard so a journaled estimate reads against the
#: arithmetic that produced it (a two-bucket script-aware heuristic,
#: NOT a tokenizer).
ESTIMATOR_CLASS = "chars//3+dense//1-v1"

# The dense bucket: scripts a mainstream tokenizer cannot compress —
# CJK ideographs/kana/punctuation, Hangul, and the fullwidth forms
# have no whitespace for BPE to merge across, so a codepoint is ~1
# token each. Everything else keeps the //3 conservative bucket (code
# runs 3-4 chars/token; //3 errs HIGH, the safe direction for guards).
_DENSE_RE = re.compile(
    "[\u1100-\u115f\u2e80-\u303f\u3041-\u33ff\u3400-\u4dbf"
    "\u4e00-\u9fff\ua960-\ua97f\uac00-\ud7ff\uf900-\ufaff"
    "\ufe30-\ufe4f\uff00-\uff60\uffe0-\uffe6"
    "\U00020000-\U0002a6df]+")


def estimate_tokens(text: str) -> int:
    """Rough token estimate, minimum 1 for any non-empty text.

    A conservative heuristic, TWO buckets (RR57-15/47, RF-964): dense
    codepoints — CJK/Hangul/fullwidth — count ~1 token EACH (the old
    single len//3 bucket measured them ~3x under and the pre-call
    size guards passed exactly the doomed HTTP-400 calls they exist
    to stop), and everything else keeps the //3 chars-per-token law:
    real tokenizers run 3-4 chars/token by language and CODE sits at
    the low end — the old //4 measured 15-25% UNDER for source text,
    so budgets silently overfilled and server-side truncation hit the
    output contract. //3 errs high instead: we trim a touch more than
    strictly necessary, which is the safe direction (an over-long
    prompt truncates silently on the server side; a slightly-trimmed
    prompt just loses a little augmentation). s27-83; the dense bucket
    is RR57-15's fix.
    """
    if not text:
        return 0
    dense = len(text) - len(_DENSE_RE.sub("", text))
    return max(1, dense + (len(text) - dense) // 3)


#: What an ask's pre-flight keeps between the ask and the window's edge:
#: the estimator errs high, and a server counts the prompt its own way.
WINDOW_MARGIN = 256


def window_fits(prompt_tokens: int, output_tokens: int, window: int) -> bool:
    """Whether an ask of ``prompt_tokens`` can stand beside ``output_tokens``
    inside ``window``, less the drift margin.

    A window of 0 is none configured, and no ask is over it."""
    if window <= 0:
        return True
    return prompt_tokens + output_tokens <= window - WINDOW_MARGIN


def reply_budget(prompt_tokens: int, *, output_tokens: int, window: int,
                 model_max: int = 0) -> int:
    """The completion budget for one ask: the larger of the seat's output
    estimate and the model's configured maximum, capped by what the window
    leaves the reply, and never under 256.

    The estimate is a floor for the budget, never a ceiling on the reply: a
    fitting prompt is asked with whatever the window leaves. A window of 0
    is none configured, and it caps nothing: the budget is the larger of the
    two, whole. Every seat that asks a model reads this — the run loop's
    through ``window_ask``, the reopen rungs and the region merge through
    their own guards, the verifier critics through their own call — so the
    law has one spelling."""
    budget = max(output_tokens, int(model_max or 0))
    if window <= 0:
        return budget
    return max(256, min(budget, window - prompt_tokens))


class ContextBundle(BaseModel):
    """Everything a resolver sees about a conflict.

    The MVP fills only ``primary_text`` and ``token_estimate``; the other
    fields exist so program slicing, RAG, and AST views can be added without
    changing the resolver signature.
    """

    primary_text: str
    related_snippets: list[RelatedSnippet] = Field(default_factory=list)
    retrieved_examples: list[HistoricalExample] = Field(default_factory=list)
    # Repair-path few-shot : a STRICTLY-filtered subset of
    # retrieved_examples for the CEGIS repair/retry prompt. The repair path is the
    # A/B failure site; a single high-trust anchor there closes the loop where the
    # model reproduces the same dropped-side merge. Populated by the context
    # builder via a QualityFilteredRetriever (retry-count + higher score floor);
    # empty when no retriever, the corpus is too small, or nothing clears the
    # stricter filter. Top-1 (not top-k) to preserve the surgical-fix signal.
    repair_retrieved_examples: list[HistoricalExample] = Field(default_factory=list)
    # Confidence scores of the retrieved examples (cosine for embedding
    # retrieval, BM25 for lexical), parallel to ``retrieved_examples``. Empty
    # when no retrieval ran or the retriever doesn't expose scores. Surfaced so
    # the orchestrator can journal retrieval confidence (the diagnostic data for
    # validating the calibrated min_similarity threshold in production).
    retrieval_scores: list[float] = Field(default_factory=list)
    # Explainable-retrieval reasons (#9 step 5): one human-readable string per
    # retrieved example, parallel to ``retrieved_examples``/``retrieval_scores``,
    # recording WHY each was chosen (same path/region kind/conflict shape, score,
    # prior outcome). Empty when retrieval didn't run. Surfaced in accept reports
    # so misleading few-shot examples are debuggable.
    retrieval_explanations: list[str] = Field(default_factory=list)
    structural_view: dict[str, Any] = Field(default_factory=dict)
    # History-aware context (#history step 7): a compact summary of where this
    # conflict sits in the replay sequence + what later commits touch the same
    # region. Empty string when no history is available (non-rebase sessions);
    # populated by the context builder from the HistoryQueryService. The replay
    # facts here are the LOWEST-priority budget section (trimmed first).
    history_context: str = ""
    # High-priority history-derived context (#idea 9): future obligations + branch
    # intent. Lifted OUT of history_context into a first-class budget section that
    # trims AFTER structural context (not first, like the replay facts). Populated
    # by the context builder from its future_obligations_block + branch_intent_block.
    # Empty when neither applies.
    obligations_context: str = ""
    # S28-138 Fix B: the replaying commit's non-conflicting hunks for this file
    # ("what was this edit trying to accomplish", from the commit's own diff).
    # Budget-trimmed between the structural anchor and the near-miss draft —
    # conflict-specific content outranks generic context. Empty when the flag
    # is off, no replayed commit, or the commit's only hunks ARE the conflict.
    commit_intent_block: str = ""
    # M15-5 first live milestone: the rendered semantic-investigation
    # brief (objective + proposed adaptation + evidence verbatim +
    # unresolveds) from the InvestigationLoop over this worktree —
    # ADVISORY repo-derived data rendered beside the commit-intent
    # section (same budget section, trimmed with it). Empty when the
    # feature flag is off, no seed symbol is detectable, or the
    # investigation declined (fail-open: the prompt is unchanged).
    investigation_brief: str = ""
    # High-trust deferred comments (Part J2, design §4): invariant-bearing
    # comments (MUST/NEVER/atomic/thread-safe/...) that were masked from the
    # code-resolution model on the first attempt. Revealed as a structured
    # ``## TRUSTED INVARIANTS`` block on the REPAIR prompt (attempt >= 1) when
    # the CEGIS loop is fixing a specific failure — the model needs the invariant
    # to avoid reintroducing the same defect. Treated as UNTRUSTED DATA (a
    # labeled field, never concatenated into the system prompt as instructions).
    # Empty on the first attempt (the design's "first code attempt can omit
    # these hints" rule).
    high_trust_constraints: list[str] = Field(default_factory=list)
    token_estimate: int = 0


# ---------------------------------------------------------------------------
# Resolution
# ---------------------------------------------------------------------------


class CandidateResolution(BaseModel):
    """A proposed resolution for one ConflictUnit.

    ``ResolutionEngine.propose`` returns a *list* of these even in the MVP
    (length 1) so that self-consistency (multiple samples + clustering) is a
    parameter change, not an architectural one.
    """

    candidate_id: str
    unit_id: str
    model_name: str
    prompt_version: str
    # Explicit "how was this resolved?" enum (#9 step 8). Stamped at every
    # construction site (structural/sbcr/block_capture/manual/LLM/exact-reuse).
    # Empty string = a candidate built before provenance existed; consumers fall
    # back to inferring from prompt_version/model_name. See capybase.provenance.
    provenance: str = ""

    current_side_intent: list[str] = Field(default_factory=list)
    replayed_commit_intent: list[str] = Field(default_factory=list)
    resolved_text: str
    explanation: str = ""
    # Self-correction plan: on a repair retry, the model's stated
    # reasoning about WHY each failure happened + the fix it will make, emitted
    # BEFORE the resolved_text to force internalization of the critic feedback.
    # Empty on fresh resolves (no plan step there). Auditable but not acted on.
    repair_plan: str = ""

    preserved_current_side: bool = True
    preserved_replayed_commit_side: bool = True
    dropped_current_side_details: list[str] = Field(default_factory=list)
    dropped_replayed_commit_details: list[str] = Field(default_factory=list)

    assumptions: list[str] = Field(default_factory=list)
    needs_human: bool = False
    # Escape hatch (CEGIS resilience): the model signals it believes its code is
    # correct and the validator error is a false positive (e.g. an error from an
    # unresolved sibling hunk in a multi-unit file). When True, the risk engine
    # escalates immediately instead of retrying — preserving the candidate as
    # the "last valid" resolution for human review. The justification (stored in
    # ``explanation`` / ``repair_plan``) explains why the snippet is correct.
    suspected_validator_error: bool = False
    self_reported_confidence: float = 0.0

    # TECP token-entropy: the mean negative log-probability of the
    # generated content tokens, reduced from the API's per-token logprobs. This
    # is the logit-free, black-box uncertainty signal the conformal "flywheel"
    # consumes. ``None`` when logprobs weren't captured (default config) or the
    # server didn't emit them.
    mean_token_entropy: float | None = None

    raw_response: str = ""
    parse_warnings: list[str] = Field(default_factory=list)
    # Degradation telemetry (surfaced into candidate_generated journal
    # events): why the model stopped (stop/length/content_filter...) and how
    # long the call took. Diagnoses empty-response pathology — "stop" with
    # empty text is a prompt-shape refusal; "length" is truncation; high
    # latency with no finish_reason is transport trouble.
    finish_reason: str = ""
    llm_latency_ms: float | None = None
    # Distinguishes a genuine model refusal (``"model_refusal"``) from a
    # transient/technical failure (``"request_failed"``, ``"parse_failed"``,
    # ``"truncated"``). Risk policy retries technical failures but
    # escalates genuine refusals. (RR57-69: an ``"lsp_failed"`` member
    # lived here with no emitter anywhere — dead vocabulary, dropped.)
    # ``"no_op_repair"`` = the model's SEARCH/REPLACE was a no-op (search ==
    # replace), producing a candidate identical to the previous one — an
    # immediate-escalate signal (the loop is stuck). Empty when well-formed.
    failure_kind: Literal[
        "", "model_refusal", "request_failed", "parse_failed", "truncated",
        "no_op_repair", "empty",
    ] = ""
    # Token-window trims applied to the prompt that produced this candidate
    # (e.g. few-shot/deps/anchor dropped to fit the context window). Empty when
    # no budget was configured or nothing was trimmed. Carried on the candidate
    # so the orchestrator can journal per-resolution trimming (observability).
    prompt_trims: list[dict[str, Any]] = Field(default_factory=list)
    # Sprint-19 P2 (R1 metadata tagging): set when the preservation
    # heuristic rejected this otherwise-validation-passing candidate and
    # the Best-of-N recovery later restored it (every heuristic-forced
    # retry validated strictly worse). The file-level side-collapse
    # guard's journal and post-hoc analysis read this to know the unit's
    # verbatim-side acceptance went against the unit-level heuristic's
    # judgment.
    flagged_by_preservation_heuristic: bool = False


@dataclass
class ResolutionAttempt:
    """One mechanism's attempt to resolve a unit (#idea 6 cohesion).

    Normalizes the 5 resolution mechanisms (exact reuse, structural, combination
    search, block capture, plain/history-augmented LLM) into a uniform record so
    reports, metrics, tests, and retry behavior are consistent. Provenance (the
    mechanism) is assigned by the dispatch, not inferred or restamped afterward
    except in the clearly-named history-augmentation compat path.

    - ``mechanism``: the provenance value (e.g. ``"deterministic_structural"``).
    - ``candidate``: the candidate produced (None for a mechanism that declined
      before producing one, e.g. reuse found no match).
    - ``validation``: the verification result (None if not yet validated).
    - ``decision``: ``"accept"`` | ``"retry"`` | ``"escalate"`` | ``"skip"``
      (skip = the mechanism declined, falling through to the next).
    - ``reason``: human-readable why (e.g. ``"structural resolver declined:
      contradictory edits"`` or ``"accepted via insertion_union rule"``).
    """

    mechanism: str
    candidate: "CandidateResolution | None" = None
    validation: "VerificationResult | None" = None
    decision: str = "skip"
    reason: str = ""


# ---------------------------------------------------------------------------
# Verification
# ---------------------------------------------------------------------------

FailureSeverity = Literal["error", "warning"]


class VerificationFailure(BaseModel):
    validator: str
    severity: FailureSeverity = "error"
    message: str
    detail: dict[str, Any] = Field(default_factory=dict)


class VerificationWarning(BaseModel):
    validator: str
    message: str
    detail: dict[str, Any] = Field(default_factory=dict)


class VerificationResult(BaseModel):
    """Structured facts about a candidate produced by validators.

    ``features`` is the future training/calibration spine: every validator
    records machine-learnable features here so a later risk classifier or
    conformal model can consume them without validator rewrites.
    """

    candidate_id: str
    unit_id: str
    passed: bool
    hard_failures: list[VerificationFailure] = Field(default_factory=list)
    warnings: list[VerificationWarning] = Field(default_factory=list)
    features: dict[str, float | int | str | bool] = Field(default_factory=dict)
    # R1 (s22): when a deterministic repair rung (coherence brace/literal/
    # preprocessor) modified the text inside verify_file, the REPAIRED text
    # lives here — callers must write this text, not their pre-repair buffer.
    # Root cause of the tokio-0026/clickhouse-0049 false accepts: the rung
    # validated a repaired local copy while the caller wrote the unrepaired
    # buffer to disk. None when no repair fired.
    resolved_text: str | None = None


# ---------------------------------------------------------------------------
# Risk
# ---------------------------------------------------------------------------

RiskAction = Literal["accept", "retry", "escalate"]


class RiskDecision(BaseModel):
    """The orchestrator only consumes ``action``; it never knows how the
    decision was derived. In the MVP this is a rules engine; later it may be a
    calibrated classifier or conformal predictor producing the same shape."""

    action: RiskAction
    reasons: list[str] = Field(default_factory=list)
    risk_score: float | None = None
    required_followups: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Journal
# ---------------------------------------------------------------------------


class JournalEvent(BaseModel):
    """An append-only event in a session's journal.

    Rich enough to later become RAG index entries, LoRA training rows, offline
    eval fixtures, and risk-calibration data — without re-journaling."""

    seq: int
    timestamp: datetime
    session_id: str
    event_type: str

    git_head_before: str | None = None
    git_head_after: str | None = None

    step_index: int | None = None
    path: str | None = None
    unit_id: str | None = None

    payload: dict[str, Any] = Field(default_factory=dict)

    @staticmethod
    def now() -> datetime:
        return datetime.now(timezone.utc)


def reembed_in_placement(text: str, placement: "dict | None") -> str:
    """RF-15 / RR14-32: the S30-161a WIDTH CONTRACT, one law.

    A resolution built from the diff3-refined sides must be re-embedded
    in the ``refined_placement`` frame (the common-ground flanks the
    refinement stripped) before it is spliced into the full
    ``marker_span``, or every stripped common line drops from the file
    (redis-0049's assembly line loss). The deterministic seat wrapped
    in structural_resolver from S30-161a; the LLM seat joined at
    RR14-32; this helper is the ONE implementation both call.

    The RR3-12 trailing-"" law rides inside: exactly ONE trailing
    empty element is dropped after the split (NOT splitlines — its
    wider boundary class splits \\x0c/\\x0b/\\u2028 inside string
    literals; and NOT rstrip — a genuinely blank final line above the
    frame must survive). A placement with
    no common ground on EITHER flank (no prefix, no suffix) returns
    the text raw; an empty prefix with a suffix embeds the suffix
    (RR20-65 — suffix-only refinement is a real frame shape).
    """
    if not isinstance(placement, dict) or not placement:
        return text
    # RR20-65: an EMPTY prefix is not "nothing was stripped" — the
    # refinement may have stripped common ground from the SUFFIX
    # only, and the old prefix-None early return dropped those lines
    # from the file entirely (the producer always writes the key,
    # but the placement is a hand/journal-reachable seam). Only a
    # placement with NO common ground on either flank returns raw.
    # RR57-68: the journal/hand seam (RR20-65) can deliver a frame as
    # a STRING — list() would char-split it into one-character
    # "lines". A string frame is ONE line, never its characters.
    def _frame(v) -> list:
        if isinstance(v, str):
            return [v] if v else []
        return v or []

    prefix = _frame(placement.get("prefix"))
    suffix = _frame(placement.get("suffix"))
    if not prefix and not suffix:
        return text
    core = text.split("\n")
    if core and core[-1] == "":
        core.pop()
    return "\n".join(list(prefix) + core + list(suffix))
