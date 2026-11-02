"""M7 / EF-G (S29-255): the MODEL-PROPOSAL ADAPTER — every model
invocation the repair ladder accepts becomes a fabric record with
its calibration context. EF7's calibration home: evidence carries
model / task_family / routing / prompt size — context for routing
and attribution, never proof.

THE CLAIM'S PERMANENT UNKNOWN IS EF7 RENDERED VISIBLE: the claim
``model_invocation:<pass> PROPOSED_REPAIR candidate:<ref>`` carries
a MODEL_PROPOSAL-class record (EF7's definition of what a model
proposal IS), so under the floor it can never establish — the
fabric says, structurally, "a proposal, not a fact." The audit
value is the RECORD (the invocation with its context — what EF16's
counterfactual attribution will consume), not the state.

THE PASS-IDENTITY LAW (twice-caught in EF-E/EF-F reviews, applied
here from the first line): the invocation identity is
(rung, CANDIDATE CONTENT) — the same rung against a mutated
candidate is a new invocation; the same rung retried against an
unchanged candidate collapses idempotently. The record is the
PROPOSAL ARTIFACT (identical proposal = one artifact); the CALL
census stays the journal's (the errors/declines the repair census
already counts).

NO PARITY GATE, DELIBERATELY: EF-G adds visibility where the
legacy had no corresponding decision to agree with — the acts are
the value; there is nothing to shadow-compare. Scope honesty: the
ACCEPTED rungs are adapted here (the invocations that proposed
something); the declined/errored calls stay the journal+census's
(their records would be claims-less audit lines — a later instant
if the counterfactual work wants them).
"""

from __future__ import annotations

from capybase.evidence_fabric import (
    CLASS_MODEL_PROPOSAL,
    POLARITY_SUPPORT,
    EntityRef,
    EvidenceRecord,
    Fabric,
)
from capybase.fingerprints import candidate_fingerprint


def invocation_pass_id(*, rung: int, name: str,
                       candidate_texts: dict) -> str:
    """The pass identity: (rung, name, candidate content).

    RR26-02: the id rides EntityRef.text, where ':' is the KIND
    delimiter — a name carrying colons ("provider:model-v1", a
    "qwen:32b" config) injected extra segments into every
    downstream split; the rung validates (bool is an int subclass
    — True read as 'rungTrue') and the name's colons fold to
    underscores."""
    if (not isinstance(rung, int) or isinstance(rung, bool)
            or rung < 0):
        raise ValueError(
            f"rung must be a non-negative int, got {rung!r}")
    if not isinstance(name, str) or not name.strip():
        raise ValueError(
            f"name must be a non-empty string, got {name!r}")
    if not isinstance(candidate_texts, dict):
        raise ValueError(
            "candidate_texts must be a dict, got "
            f"{type(candidate_texts).__name__}")
    clean_name = name.strip().replace(":", "_")
    fp = candidate_fingerprint(candidate_texts)[:12]
    return f"rung{rung}:{clean_name}:{fp}"


def adapt_model_invocation(*, rung: int, name: str,
                           candidate_texts: dict,
                           candidate_ref, operations: int,
                           model: str = "", task_family: str = "",
                           routing_enabled: bool | None = None,
                           prompt_chars: int = 0, fillin: str = "",
                           recorder=None) -> Fabric:
    """One accepted ladder rung's model invocation as fabric acts
    (see the module docstring for the claim, the law, and the
    calibration home)."""
    cand = EntityRef.coerce(candidate_ref)
    if cand is None:
        raise ValueError("candidate_ref must be a parseable ref")
    # RR26-02: the telemetry counts validate — a None mapping
    # crashed candidate_fingerprint with a bare TypeError at the
    # END of model execution (discarding the run's work), and
    # boolean/negative counts polluted the fabric record
    if not isinstance(candidate_texts, dict):
        raise ValueError(
            "candidate_texts must be a dict, got "
            f"{type(candidate_texts).__name__}")
    if (not isinstance(operations, int)
            or isinstance(operations, bool) or operations < 0):
        raise ValueError(
            f"operations must be a non-negative int, got "
            f"{operations!r}")
    if (not isinstance(prompt_chars, int)
            or isinstance(prompt_chars, bool) or prompt_chars < 0):
        raise ValueError(
            f"prompt_chars must be a non-negative int, got "
            f"{prompt_chars!r}")
    fp = candidate_fingerprint(candidate_texts)
    pass_id = invocation_pass_id(rung=rung, name=name,
                                 candidate_texts=candidate_texts)
    inv_ref = EntityRef("model_invocation", pass_id)
    key = ("PROPOSED_REPAIR", inv_ref.text, cand.text)
    fab = Fabric(recorder=recorder)
    fab.declare(*key)
    fab.observe(EvidenceRecord(
        id=f"model-invocation:{pass_id}",
        producer=f"repair/model_ladder/{name}",
        producer_version="p68",
        subjects=(inv_ref,),
        assertion=(f"the model's {name} rung (#{rung}) proposed a "
                   f"{operations}-operation repair"),
        polarity=POLARITY_SUPPORT,
        evidence_class=CLASS_MODEL_PROPOSAL,
        independence_group=f"invocation:{pass_id}",
        scope=(cand,),
        raw_details={
            "scope_fingerprints": {cand.text: fp},
            "model": model, "task_family": task_family,
            "routing_enabled": routing_enabled,
            "prompt_chars": prompt_chars,
            "operations": operations, "fillin": fillin,
        }), claims=[key])
    return fab
