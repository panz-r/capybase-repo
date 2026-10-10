"""M10-1 (S29-355's registration, released): JOURNAL EVERY
MECHANISM ATTEMPT in the existing, UNCHANGED fixed pipeline —
one ``mechanism_attempt`` event per actual invocation, with
the mechanism id, a routing-state fingerprint, the outcome in
the six-value vocabulary, before/after residual and obligation
counts, wall time, model calls, and validation calls.

ROUTING IS NOT CHANGED (the task's own law): the bracket
observes and journals; the cascade's order, its falls-through,
and its outcomes are byte-identical. THE SEAMS v1 instruments:
the deterministic cascade (``_cascade_mechanism`` — the fixed
pipeline's dispatcher, one bracket for every cascade
mechanism) and the model loop (a baseline stash before the
LLM/CEGIS loop; the attempt journals at the recorder sites
where the LLM path records its outcome). The repair-loop
mechanisms (cluster repair, the causal ladder) already journal
their own rich events and get the unified bracket when
re-routing needs them (M10-6's territory).

THE FINGERPRINT (v1's input set): the routing-relevant state
visible at the seam — the step, the unit's identity and its
three conflict sides' content digests, the resolved-so-far
count, and the attempted mechanism. M10-2 formalizes the full
input set (residuals, causal roots, semantic counterexamples,
evolution relations, attempted set) and proves the stability
properties; v1 computes it deterministically, which is all
M10-1's reconstruction needs.
"""

from __future__ import annotations

import hashlib
import json

#: the outcome vocabulary (the registration's, verbatim)
OUTCOME_SOLVED = "solved"
OUTCOME_PROGRESS = "progress"
OUTCOME_NO_EFFECT = "no_effect"
OUTCOME_DECLINED = "declined"
OUTCOME_ERROR = "error"
OUTCOME_TIMEOUT = "timeout"

OUTCOMES = frozenset({
    OUTCOME_SOLVED, OUTCOME_PROGRESS, OUTCOME_NO_EFFECT,
    OUTCOME_DECLINED, OUTCOME_ERROR, OUTCOME_TIMEOUT,
})


def state_fingerprint(*, step: int, unit_id: str, path: str,
                      sides_digest: str, resolved_so_far: int,
                      mechanism: str) -> str:
    """The deterministic routing-state digest at one attempt.
    Content-derived inputs only — journal timestamps and
    session ids never enter (the S29-315x law: identity is
    content, not chronology)."""
    blob = json.dumps({
        "step": step, "unit_id": unit_id, "path": path,
        "sides": sides_digest, "resolved": resolved_so_far,
        "mechanism": mechanism,
    }, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


def sides_digest(unit) -> str:
    """The unit's three conflict sides' content digest (the
    routing-relevant text state at the seam). ConflictUnit
    carries base/current/replayed as ConflictSide objects
    (``.text``) — the review's find: the first cut read
    nonexistent ``*_text`` attrs and every digest silently
    collapsed to '-.-.-' (content-blind fingerprints; the
    sides MUST enter or M10-2's identical-state law is
    vacuous)."""
    import hashlib
    parts = []
    for side in (getattr(unit, "base", None),
                 getattr(unit, "current", None),
                 getattr(unit, "replayed", None)):
        text = getattr(side, "text", None)
        if isinstance(text, str):
            parts.append(hashlib.sha256(
                text.encode("utf-8")).hexdigest()[:12])
        else:
            parts.append("-")
    return ".".join(parts)


def attempt_payload(*, mechanism: str, fingerprint: str,
                    outcome: str,
                    residuals_before: int, residuals_after: int,
                    obligations_before: int, obligations_after: int,
                    wall_ms: int, model_calls: int,
                    validation_calls: int) -> dict:
    """The mechanism_attempt payload. The outcome MUST be in
    the vocabulary — an attempt outside it is a caller bug."""
    if outcome not in OUTCOMES:
        raise ValueError(
            f"mechanism attempt outcome {outcome!r} is outside "
            f"the vocabulary {sorted(OUTCOMES)}")
    for name, value in (
            ("residuals_before", residuals_before),
            ("residuals_after", residuals_after),
            ("obligations_before", obligations_before),
            ("obligations_after", obligations_after),
            ("wall_ms", wall_ms),
            ("model_calls", model_calls),
            ("validation_calls", validation_calls)):
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError(
                f"mechanism attempt {name} must be an int, got "
                f"{type(value).__name__}")
    return {
        "mechanism": mechanism,
        "fingerprint": fingerprint,
        "outcome": outcome,
        "residuals_before": residuals_before,
        "residuals_after": residuals_after,
        "obligations_before": obligations_before,
        "obligations_after": obligations_after,
        "wall_ms": wall_ms,
        "model_calls": model_calls,
        "validation_calls": validation_calls,
    }
