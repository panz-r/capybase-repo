"""Critic-warning dedup (RF-811): cosine-similarity deduplication of critic warnings with the equivalent/different thresholds.

Moved VERBATIM from orchestrator.py (byte-identical
bodies; the 2,000,000-byte tracked-file cap forced the split).
Extraction only — no behavior, contract, or journaling change.
The names stay re-importable from capybase.orchestrator (the
compatibility surface for the test suite's imports and the
monkeypatch seams that resolve through orchestrator's globals).
"""

from __future__ import annotations

from capybase.conflict_model import VerificationFailure, VerificationResult, VerificationWarning

def _critic_warning(validation: VerificationResult) -> VerificationWarning | None:
    """The verifier-critic's warning on this candidate, if it flagged one.

    Returns the (single) ``verifier_model`` ``VerificationWarning`` from the
    validation, or None when the critic didn't flag (confirmed both sides,
    skipped, or the critic wasn't enabled). Used to (a) route the retry to the
    separate critic budget and (b) seed the critic's verdict into the repair
    prompt as actionable feedback.

    PoLL jury (§2.1): matches ANY ``verifier_model*`` warning (the preservation
    critic ``verifier_model`` OR a jury member like ``verifier_model_conflict``)
    — the union of the jury's flags. Returns the first found.
    """
    for w in validation.warnings:
        if w.validator == "verifier_model" or w.validator.startswith("verifier_model_"):
            return w
    return None

def _critic_failure(
    warning: VerificationWarning, dropped_units: list | None = None
) -> VerificationFailure:
    """Synthesize a hard-failure-shaped object from a critic warning.

    The CEGIS repair-prompt renderer (``_render_failure``) consumes
    ``VerificationFailure`` objects; the critic emits a ``VerificationWarning``
    (no severity). This lifts the critic's verdict into the failure shape so its
    message ("may drop replayed side intent") reaches the model on retry as
    concrete counterexample feedback — instead of a feedback-free regeneration.
    Marked ``severity="warning"`` so it's distinguishable from a real hard
    failure in the prompt, and the renderer surfaces it the same way.

    ``dropped_units`` (when non-empty) names the SPECIFIC entities (functions/
    classes) the resolution dropped, appended to the message so the retry prompt
    gives the model exact targets ("reintroduce function `foo`") — the
    quantitative per-side preservation signal that converges faster than a vague
    "you dropped a side".
    """
    message = warning.message
    detail = dict(warning.detail)
    if dropped_units:
        names = ", ".join(f"{kind} '{name}'" for kind, name in dropped_units)
        message = f"{message}; reintroduce: {names}"
        detail["dropped_units"] = list(dropped_units)
    return VerificationFailure(
        validator=warning.validator,
        severity="warning",
        message=message,
        detail=detail,
    )

# Cosine similarity floor : above this, two critic flags
# are treated as semantically EQUIVALENT (one is dropped, the more specific
# kept). 0.90 is prior work's "same issue, different wording" threshold.
_CRITIC_DEDUP_EQUIVALENT = 0.90
# Below this, two flags address DIFFERENT failure modes (keep both). The band
# 0.60–0.90 is "related but distinct" (keep both, specificity-ordered).
_CRITIC_DEDUP_DIFFERENT = 0.60

def _all_critic_warnings(validation: VerificationResult) -> list[VerificationWarning]:
    """Every ``verifier_model*`` warning (the full PoLL jury output).

    PoLL jury (§2.1) emits up to N ``verifier_model*`` warnings — one per jury
    member. ``_critic_warning`` returns only the FIRST; this returns the full
    list so :func:`_dedupe_critic_warnings` can merge equivalent flags before
    they dilute the plan-first step's attention.
    """
    return [
        w for w in validation.warnings
        if w.validator == "verifier_model" or w.validator.startswith("verifier_model_")
    ]

def _critic_warning_text(w: VerificationWarning) -> str:
    """A single string fingerprint of a critic warning for embedding comparison.

    Concatenates the message + the dropped_units detail (the most specific
    signal), so two flags naming the same dropped entity under different wording
    embed as equivalent. Pure; no network.
    """
    parts = [w.message]
    du = w.detail.get("dropped_units") if w.detail else None
    if du:
        parts.append(", ".join(f"{k} {n}" for k, n in du))
    return " ".join(parts)

def _dedupe_critic_warnings(
    warnings: list[VerificationWarning], embedder: object | None,
) -> list[VerificationWarning]:
    """Deduplicate PoLL-jury critic flags by embedding similarity.

    The dual-critic jury may emit two flags for the SAME issue with different
    wording — feeding both to the plan-first step dilutes the model's attention
    across two semantically-identical instructions. This merges them:

    - cosine ≥ 0.90 → equivalent: keep the MORE SPECIFIC one (longer detail /
      more dropped_units), drop the other.
    - 0.60–0.90 → related-but-distinct: keep both, order by specificity.
    - < 0.60 → different: keep both in original order.

    A single batch embed of the (≤ handful of) short flag texts. ``embedder=None``
    returns the list unchanged (the prior behavior — first-found only via
    ``_critic_warning``). Never raises; a failed embed returns the input list.
    Survivors are ordered by specificity (most specific first) so the plan-first
    step sees the most actionable flag before the supporting ones.
    """
    if len(warnings) < 2 or embedder is None:
        return list(warnings)
    texts = [_critic_warning_text(w) for w in warnings]
    try:
        vecs = embedder.embed(texts)  # type: ignore[attr-defined]
        if len(vecs) != len(warnings):
            return list(warnings)
    except Exception:  # noqa: BLE001 - dedup is best-effort
        return list(warnings)

    def _specificity(w: VerificationWarning) -> int:
        du = w.detail.get("dropped_units") if w.detail else None
        # RR43-50: the structured `dropped_units` carrier DOMINATES the
        # merge — pure length arithmetic let longer PROSE displace the
        # entity list ("may drop side intent foo" at 24 chars beat
        # "dropped foo function" + dropped_units=[("function", "foo")]
        # at 21+1), discarding exactly the structured evidence the
        # retry prompt most needs. K=1000: any carrier with entities
        # outranks any prose-only warning; message length breaks ties
        # within each class.
        # RR44-15: the prose term is CAPPED at the carrier constant —
        # VerificationWarning.message has no length bound, and prose
        # past ~1,000 characters out-weighed the K=1000 carrier head
        # start (probed: 1500-char prose displaced the entity list).
        # min() makes the carrier STRICTLY dominant, as K intended.
        return ((len(du) * 1000) if du else 0) + min(len(w.message), 1000)

    # Greedy equivalence merge: for each pair at cosine ≥ 0.90, drop the less
    # specific. Survivors are those never dropped.
    dropped: set[int] = set()
    for i in range(len(warnings)):
        if i in dropped:
            continue
        for j in range(i + 1, len(warnings)):
            if j in dropped:
                continue
            if _critic_cosine(vecs[i], vecs[j]) >= _CRITIC_DEDUP_EQUIVALENT:
                if _specificity(warnings[j]) > _specificity(warnings[i]):
                    dropped.add(i)
                    break
                else:
                    dropped.add(j)
    survivors = [i for i in range(len(warnings)) if i not in dropped]
    # Order by specificity descending (stable for ties) so the most actionable
    # flag leads the plan-first feedback.
    survivors.sort(key=lambda i: -_specificity(warnings[i]))
    return [warnings[i] for i in survivors]

def _critic_cosine(a: list[float], b: list[float]) -> float:
    """Cosine similarity of two equal-length vectors.

    Thin delegate to the canonical ``diff.cosine_similarity``. (The prior
    "local; never imports" rationale was stale — the orchestrator already
    lazy-imports from memory.retriever and elsewhere.)
    """
    from capybase.diff import cosine_similarity
    return cosine_similarity(a, b)
