"""M7 / EF-D (S29-255): the PATCH-MAP ADAPTER — the first domain
adapter. The fabric meets a live subsystem: an accepted partial
transport's obligation ledger (P18) becomes fabric acts — one claim
per obligation (its terminal state, predicated by state), one
observation from the WRITER's own account, and one PROOF from the
accounting verifier that is deliberately INDEPENDENT of the writer
(the P18 doctrine — which is exactly the fabric's independence-
group discipline: two genuinely different mechanisms, two groups).

THE MIGRATION GATE (shadow parity): the legacy decision (the
install was accepted: every obligation accounted and the rebuild
verified) and the fabric's derived view (every claim ESTABLISHED)
MUST AGREE. The orchestrator journals the verdict — a disagreement
is OBSERVED, never a gate (fail-open, the S29-297 doctrine); when
the domain reaches sustained parity, the fabric becomes
authoritative (the migration plan's cutover, a later deliberate
act).

SCOPE HONESTY: this adapts the OBLIGATION LEDGER (the M3 arc's most
structured product). The mapping triples' evidence (P16's
mapped_evidence) and the compose verdicts are the adapter's next
instants — same seam, later round, when their claims are named.
"""

from __future__ import annotations

from capybase.evidence_fabric import (
    CLASS_DIRECT_OBSERVATION,
    CLASS_PROOF,
    POLARITY_SUPPORT,
    ClaimState,
    EntityRef,
    EvidenceRecord,
    Fabric,
)
from capybase.patch_map.partial import ObligationState
from capybase.plan_fabric_adapter import record_id

#: The ledger's three terminal states as claim predicates.
PREDICATE_FOR_STATE = {
    ObligationState.TRANSPORTED: "TRANSPORTED_BY",
    ObligationState.SATISFIED: "SATISFIED_BY",
    ObligationState.RESOLVED_RESIDUAL: "RESOLVED_IN",
}


def obligation_claim_key(obligation, candidate_ref) \
        -> tuple[str, str, str]:
    """The claim key for one obligation's terminal state under a
    candidate. ``candidate_ref`` takes the tolerant intake every
    adapter stands on (an EntityRef or its key text — the same
    forms adapt_partial_ledger accepts)."""
    cand = EntityRef.coerce(candidate_ref)
    if cand is None:
        raise ValueError("candidate_ref must be a parseable ref")
    predicate = PREDICATE_FOR_STATE[obligation.state]
    return (predicate,
            f"patch_obligation:{obligation.obligation_id}",
            cand.text)


def adapt_partial_ledger(ledger, *, stopped_oid: str,
                         candidate_ref,
                         verify_ok: bool = True,
                         recorder=None) -> Fabric:
    """One accepted partial transport's obligation ledger as fabric
    acts (declare + observe, recorder optional).

    Evidence, two independence groups by CONSTRUCTION:
    - the WRITER'S ACCOUNT per obligation (obligations_from_plan's
      row: spans, operation, pre/postimage) — DIRECT_OBSERVATION,
      group ``ledger:<pass>`` (RF-755/RR38-25: the pass identity
      ``{stopped_oid}:{candidate stable_id}`` — the same stopped
      commit rescued under two candidates is TWO witnesses, never
      one): the mapping pass's own saying.
    - THE INDEPENDENT VERIFIER (verify_accounting's whole-commit
      rebuild) — PROOF, group ``verify:<pass>``, ONE record
      attached to EVERY obligation's claim: one verification run is
      ONE witness no matter how many obligations it covers (the
      correlation law; the rebuild proves the construction whole,
      not per-primitive).

    Freshness (EF12): every record scopes to the stopped commit —
    the composite single-entry form; the commit oid IS the tree's
    fingerprint, so a replay against a different stop STALES the
    evidence correctly. ``verify_ok=False`` observes the ledger
    without the proof (the writer's word alone leaves every claim
    UNKNOWN — the honest shape of a declined install).
    """
    cand = EntityRef.coerce(candidate_ref)
    if cand is None:
        raise ValueError("candidate_ref must be a parseable ref")
    # ONE materialization for the three passes below (declare,
    # ledger evidence, verify proof): a single-pass iterator handed
    # in by a caller would be exhausted by the declare loop and
    # every claim would sit at zero evidence — UNKNOWN — while the
    # parity gate reads the legacy ledger and reports a divergence
    # that is pure adapter artifact.
    ledger = tuple(ledger)
    stop_ref = EntityRef("commit", stopped_oid)
    fab = Fabric(recorder=recorder)
    # RF-755/RR38-25: the evidence-identity law, the plan adapter's
    # own constructor — every record id and independence group
    # carries the PASS identity (stopped commit + candidate): the
    # same stopped commit rescued under two candidates is TWO
    # witnesses, never one (Fabric's observe is first-wins on id;
    # the old ids dropped step 2's records and merged the passes
    # into one independence group).
    _pass = f"{stopped_oid}:{cand.stable_id}"
    for o in ledger:
        fab.declare(PREDICATE_FOR_STATE[o.state],
                    EntityRef("patch_obligation",
                              o.obligation_id), cand)
    for o in ledger:
        key = obligation_claim_key(o, cand)
        fab.observe(EvidenceRecord(
            id=record_id("ledger", _pass, o.obligation_id),
            producer="patch-map/obligations_from_plan",
            producer_version="p18",
            subjects=(EntityRef("patch_obligation",
                                o.obligation_id),),
            assertion=(f"the mapping pass accounted the primitive "
                       f"as {o.state.value} at {o.path} "
                       f"{o.target_span[0]}-{o.target_span[1]}"),
            polarity=POLARITY_SUPPORT,
            evidence_class=CLASS_DIRECT_OBSERVATION,
            independence_group=f"ledger:{_pass}",
            scope=(stop_ref,), source_fingerprint=stopped_oid,
            raw_details={
                "path": o.path, "operation": o.operation,
                "source_span": list(o.source_span),
                "target_span": list(o.target_span),
                "preimage_lines": len(o.preimage),
                "postimage_lines": len(o.postimage),
                "state": o.state.value,
            }), claims=[key])
    if verify_ok:
        for o in ledger:
            key = obligation_claim_key(o, cand)
            fab.observe(EvidenceRecord(
                id=record_id("verify", _pass, o.obligation_id),
                producer="patch-map/verify_accounting",
                producer_version="p18",
                subjects=(EntityRef("patch_obligation",
                                    o.obligation_id),),
                assertion=("the independent whole-commit rebuild "
                           "reproduces the installed candidate and "
                           "preserves T outside the declared "
                           "regions"),
                polarity=POLARITY_SUPPORT,
                evidence_class=CLASS_PROOF,
                independence_group=f"verify:{_pass}",
                scope=(stop_ref,), source_fingerprint=stopped_oid,
                raw_details={"state": o.state.value}), claims=[key])
    return fab


def shadow_parity(ledger, fabric: Fabric, *,
                  candidate_ref, verify_ok: bool = True) \
        -> tuple[bool, list]:
    """The migration gate: (agrees, discrepancies). The legacy
    decision — every obligation accounted, the construction
    verified, the install accepted — must read as every claim
    ESTABLISHED on the fabric. Any other state (UNKNOWN, CONTESTED,
    a missing claim) is a DISCREPANCY: named, journaled, never a
    gate — the disagreement is the signal the migration consumes,
    not a failure to hide."""
    cand = EntityRef.coerce(candidate_ref)
    if cand is None:
        return False, ["candidate_ref unparseable"]
    discrepancies: list[str] = []
    for o in ledger:
        key = obligation_claim_key(o, cand)
        state = fabric.claim_state(key)
        expected = ClaimState.ESTABLISHED if verify_ok else ClaimState.UNKNOWN
        if state != expected:
            discrepancies.append(
                f"{o.obligation_id}: fabric {state} != "
                f"legacy {expected} ({PREDICATE_FOR_STATE[o.state]})")
    return (not discrepancies), discrepancies
