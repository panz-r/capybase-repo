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

import math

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


def routing_state_key(*, step: int, unit_id: str, path: str,
                      sides_digest: str,
                      residual_set_digest: str,
                      obligations_digest: str,
                      failures_digest: str) -> str:
    """The STATE's identity at one selection point (M10-2):
    content-derived inputs ONLY — the unit and its three
    sides, the residual set's identity, the obligations'
    content, the unit's CEGIS seed failures (the semantic-
    counterexample input in its present form). Journal
    timestamps, wall clocks, and session ids NEVER enter
    (the S29-315x law: identity is content, not chronology).
    The ATTEMPTED MECHANISM is deliberately NOT part of the
    state key — it rides attempt_fingerprint(), so the
    once-per-state registry can key on the state alone.

    SCOPE (recorded): causal roots and evolution relations do
    not exist at the cascade seam (a fresh unit resolve); they
    enter the key at the routing points where they exist —
    M10-6's re-route-after-progress. The registration's full
    input set is honored where the inputs are real."""
    from capybase.carrier import carrier_key
    blob = json.dumps({
        "step": step, "unit_id": unit_id, "path": path,
        "sides": sides_digest, "residuals": residual_set_digest,
        "obligations": obligations_digest,
        "failures": failures_digest,
    }, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(carrier_key(blob)).hexdigest()[:16]


def attempt_fingerprint(state_key: str, mechanism: str) -> str:
    """One ATTEMPT's fingerprint: the state's identity plus
    the mechanism attempted against it (the M10-1 event's
    fingerprint — same state, different mechanism, different
    attempt)."""
    from capybase.carrier import carrier_key
    blob = json.dumps({"state": state_key,
                       "mechanism": mechanism},
                      sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(carrier_key(blob)).hexdigest()[:16]


def digest_of_strings(parts) -> str:
    """A deterministic digest over an iterable of strings
    (sorted, order-independent): the residual set's identity,
    the obligations' content, the failures' content."""
    # RR27-10: None reads as no parts — the sorted() over None
    # crashed callers passing an absent set
    from capybase.carrier import carrier_key
    blob = json.dumps(sorted(str(p) for p in (parts or ())),
                      separators=(",", ":"))
    return hashlib.sha256(carrier_key(blob)).hexdigest()[:12]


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

    def _digest(text):
        # RR60-04: surrogatepass — the R66-IC1 injective-on-text hash
        # law (journal.store_gate_buffer's own precedent). The sides
        # ride RR57-29 surrogateescape carriers for any unit whose
        # text carries non-UTF-8 bytes (a whole_file unit's sides are
        # the entire file); the strict seat raised UnicodeEncodeError
        # and — at _cascade_mechanism's unguarded state_key bracket —
        # killed the whole case through the containment seam's own
        # instrumentation.
        return hashlib.sha256(
            text.encode("utf-8", "surrogatepass")).hexdigest()[:12]

    # RR24-84: the HUNK-LEVEL view when the refiner ran — the
    # whole-file sides hashed identical-hunk units differently
    # whenever unrelated lines differed (and M10-2's
    # identical-state law is about the routing-relevant hunk
    # state, the same view routing_features reads).
    refined = getattr(unit, "refined_sides", None)
    if refined is not None and len(refined) == 3:
        # RR27-10: the refined branch applies the SAME duck-typed
        # tolerance the raw branch below has had since RR24-84 — a
        # ConflictSide (or any .text carrier) is its text; the old
        # str-only test collapsed every side object to '-' and the
        # digest went content-blind ('-.-.-'), colliding distinct
        # units in M10-2's identical-state law.
        def _side_text(x) -> str:
            if isinstance(x, str):
                return x
            text = getattr(x, "text", None)
            return text if isinstance(text, str) else "-"
        return ".".join(_digest(_side_text(x)) for x in refined)
    parts = []
    for side in (getattr(unit, "base", None),
                 getattr(unit, "current", None),
                 getattr(unit, "replayed", None)):
        # RR24-84: a RAW-STRING side (duck-typed units, replay
        # fixtures) is the text itself — getattr(side, "text")
        # hashed '-.-.-' for every one (content-blind).
        if isinstance(side, str):
            parts.append(_digest(side))
            continue
        text = getattr(side, "text", None)
        if isinstance(text, str):
            parts.append(_digest(text))
        else:
            parts.append("-")
    return ".".join(parts)


#: the suppression reason (M10-3's mechanism_considered
#: vocabulary adopts this spelling)
ALREADY_ATTEMPTED_SAME_STATE = "already_attempted_same_state"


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
    # RR27-10: wall_ms legitimately arrives as FLOAT milliseconds
    # (perf_counter()*1000) — round to the int the schema wants
    # instead of refusing the whole attempt
    if isinstance(wall_ms, float) and not isinstance(wall_ms, bool):
        if not math.isfinite(wall_ms):
            raise ValueError(
                "mechanism attempt wall_ms must be a non-negative "
                f"int, got {wall_ms!r}")
        wall_ms = int(round(wall_ms))
    for name, value in (
            ("residuals_before", residuals_before),
            ("residuals_after", residuals_after),
            ("obligations_before", obligations_before),
            ("obligations_after", obligations_after),
            ("wall_ms", wall_ms),
            ("model_calls", model_calls),
            ("validation_calls", validation_calls)):
        # RR27-10: and a negative count is a caller bug at every
        # counter
        if (isinstance(value, bool) or not isinstance(value, int)
                or value < 0):
            raise ValueError(
                f"mechanism attempt {name} must be a non-negative "
                f"int, got {value!r}")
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


#: M10-3: the mechanism_considered vocabulary — "either
#: eligible or a concrete reason"; the registration's examples
#: are the load-bearing spellings, the set is OPEN (a gate's
#: real reason rides verbatim — never laundered into a wrong
#: bucket)
ELIGIBLE = "eligible"
REASON_WRONG_PHASE = "wrong_phase"
REASON_UNSUPPORTED_LANGUAGE = "unsupported_language"
REASON_BUDGET_EXHAUSTED = "budget_exhausted"


def considered_payload(*, mechanism: str, eligibility: str,
                       state_key: str = "") -> dict:
    """The mechanism_considered payload: what was evaluated at
    a selection point and why it did or did not proceed."""
    if not isinstance(eligibility, str) or not eligibility:
        raise ValueError(
            "a considered event names its eligibility "
            "(eligible or a concrete reason), got "
            f"{eligibility!r}")
    return {"mechanism": mechanism,
            "eligibility": eligibility,
            "state_key": state_key}
