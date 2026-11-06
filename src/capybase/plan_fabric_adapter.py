"""M8 / RP12 (S29-313b/c's corrected label, M8-K): the PLANNER
FABRIC ADAPTER — the Claim+Evidence+Policy+Decision records ride
every planner rescue decision (the M7 EF shape), so the offline
replayer (evidence_replay) can re-run POLICY against recorded
EVIDENCE: "would planner vN have transported O17" with no model
call and no recompile.

EVIDENCE, TWO INDEPENDENCE GROUPS BY CONSTRUCTION (the patch-map
adapter's discipline, mirrored):
- the WRITER'S ACCOUNT per obligation (build_replay_plan's own
  classification row: state, reason, via) — DIRECT_OBSERVATION,
  group ``plan:<stopped>``;
- RP2's WHOLE-PLAN VERIFIER — PROOF, group ``verify:<stopped>``,
  ONE record attached to EVERY claim (one verification run is one
  witness — the correlation law);
- RP6's UPSTREAM CHECK for every satisfied obligation — PROOF,
  group ``upstream:<stopped>`` (the level and location carried in
  raw_details; the strict shadow demands this record).

THE PROVIDER AXIS (the registration's correction 8): every record
carries ``raw_details["provider"]`` — the model profile the run
used. The offline question's provider dimension ("which new
provider enabled it") reads the axis across replays via
:func:`provider_axis`.

SHADOW PARITY: the legacy decision (the hook's fully-verified bar
=> rescue; anything less => the resolver) must read as the fabric
derives it. A disagreement is OBSERVED, never a gate.
"""

from __future__ import annotations

from capybase.evidence_fabric import (
    CLASS_DIRECT_OBSERVATION,
    CLASS_PROOF,
    POLARITY_SUPPORT,
    EntityRef,
    EvidenceRecord,
    Fabric,
)
from capybase.replay_plan import ReplayObligationState

#: The seven terminal states as claim predicates.
PREDICATE_FOR_PLAN_STATE = {
    ReplayObligationState.DIRECT_TRANSPORT:
        "DIRECTLY_TRANSPORTED_BY",
    ReplayObligationState.ALREADY_SATISFIED:
        "SATISFIED_UPSTREAM_BY",
    ReplayObligationState.TRANSFORMED: "TRANSFORMED_BY",
    ReplayObligationState.RESOLVED: "RESOLVED_BY",
    ReplayObligationState.OBSOLETE_WITH_PROOF: "OBSOLETE_BY",
    ReplayObligationState.RESIDUAL: "RESIDUAL_IN",
    ReplayObligationState.UNSUPPORTED: "UNSUPPORTED_AS",
}

#: the states that carry the commit WITHOUT the resolver — the
#: rescue family; anything else defers (the fully-verified bar)
RESCUE_FAMILY = frozenset({
    ReplayObligationState.DIRECT_TRANSPORT,
    ReplayObligationState.ALREADY_SATISFIED,
    ReplayObligationState.TRANSFORMED,
    ReplayObligationState.RESOLVED,
    ReplayObligationState.OBSOLETE_WITH_PROOF,
})


def plan_claim_key(obligation_id: str, state, candidate_ref) \
        -> tuple[str, str, str]:
    """The claim key for one obligation's planned terminal state
    under a candidate."""
    # RR21-33: RR19-75's law (unit_claim_key) — the inline coerce
    # crashed with a bare AttributeError on an unparseable ref; the
    # tolerant fallback stays DECLINED (a fabricated key matches
    # nothing and the parity gate reports phantom discrepancies) —
    # loud and named, matching adapt_plan's own intake validation.
    ref = EntityRef.coerce(candidate_ref)
    if ref is None:
        raise ValueError(
            f"candidate_ref must be a parseable ref, "
            f"got {candidate_ref!r}")
    return (PREDICATE_FOR_PLAN_STATE[state],
            f"plan_obligation:{obligation_id}", ref.text)


def plan_claim_keys(plan, candidate_ref) -> list[tuple]:
    return [plan_claim_key(oid, state, candidate_ref)
            for oid, state in sorted(
                plan.obligation_states.items())]


def record_id(kind: str, pass_id: str, oid: str) -> str:
    """RF-708 (RR34-32): the evidence-identity law, one constructor —
    every replay-plan record id carries the PASS identity
    (``{stopped_oid}:{candidate stable_id}``) inside the kind
    namespace: the same stopped commit rescued under two candidates
    is TWO witnesses, never one (Fabric's observe is first-wins on
    id — an id without the candidate axis dropped step 2's records
    and merged the two passes into one independence group)."""
    return f"{kind}:{pass_id}:{oid}"


def adapt_replay_plan(plan, *, stopped_oid: str, candidate_ref,
                      upstream_verdicts=(), verify_reasons=(),
                      provider: str = "", recorder=None) -> Fabric:
    """One planner decision's evidence as fabric acts (declare +
    observe; the recorder journals the fabric events).

    ``upstream_verdicts`` are RP6's (satisfied obligations get
    their PROOF record — the strict shadow's demand); a plan the
    verifier REJECTED (non-empty ``verify_reasons``) is observed
    without the proof record — the writer's word alone leaves the
    claims UNKNOWN (the honest shape of a rejected plan).
    """
    cand = EntityRef.coerce(candidate_ref)
    if cand is None:
        raise ValueError("candidate_ref must be a parseable ref")
    stop_ref = EntityRef("commit", stopped_oid)
    fab = Fabric(recorder=recorder)
    reasons = {r.obligation_id: r.reason for r in plan.residuals}
    for oid, state in sorted(plan.obligation_states.items()):
        fab.declare(PREDICATE_FOR_PLAN_STATE[state],
                    EntityRef("plan_obligation", oid), cand)
    # RR19-53: every claim the adapter OBSERVES must be declared first
    # (Fabric's contract) — an advisory upstream verdict can name an
    # obligation whose plan state is something else (the planner
    # transformed it; the check ran before/independently), and the
    # upstream loop below builds its key with ALREADY_SATISFIED
    # unconditionally. declare is idempotent, so the matching case is a
    # no-op.
    for v in upstream_verdicts:
        if v.satisfied:
            fab.declare(
                PREDICATE_FOR_PLAN_STATE[
                    ReplayObligationState.ALREADY_SATISFIED],
                EntityRef("plan_obligation", v.obligation_id), cand)
    # RR34-32: the pass identity — the record ids and independence
    # groups carry CANDIDATE identity (the causal adapter's
    # cmd_fp:{cand.stable_id} law): the same stopped commit rescued
    # at two steps dropped step 2's records under Fabric's
    # first-wins observe and attached step 2's claims to step 1's
    # evidence.
    _pass = f"{stopped_oid}:{cand.stable_id}"
    for oid, state in sorted(plan.obligation_states.items()):
        key = plan_claim_key(oid, state, cand)
        fab.observe(EvidenceRecord(
            id=record_id("plan", _pass, oid),
            producer="replay-plan/build_replay_plan",
            producer_version="rp2",
            subjects=(EntityRef("plan_obligation", oid),),
            assertion=(f"the planner classified the obligation "
                       f"{state.value}"
                       + (f" ({reasons[oid]})"
                          if oid in reasons else "")),
            polarity=POLARITY_SUPPORT,
            evidence_class=CLASS_DIRECT_OBSERVATION,
            independence_group=f"plan:{_pass}",
            scope=(stop_ref,), source_fingerprint=stopped_oid,
            raw_details={"state": state.value,
                         "provider": provider}), claims=[key])
    if not verify_reasons:
        for oid, state in sorted(plan.obligation_states.items()):
            key = plan_claim_key(oid, state, cand)
            fab.observe(EvidenceRecord(
                id=record_id("verify", _pass, oid),
                producer="replay-plan/verify_replay_plan",
                producer_version="rp2",
                subjects=(EntityRef("plan_obligation", oid),),
                assertion=("the whole-plan judge re-checked "
                           "coverage exactly-once, the strong-"
                           "evidence bar, and span non-overlap"),
                polarity=POLARITY_SUPPORT,
                evidence_class=CLASS_PROOF,
                independence_group=f"verify:{_pass}",
                scope=(stop_ref,), source_fingerprint=stopped_oid,
                raw_details={"state": state.value,
                             "provider": provider}), claims=[key])
    for v in upstream_verdicts:
        if not v.satisfied:
            continue
        key = plan_claim_key(v.obligation_id,
                             ReplayObligationState.
                             ALREADY_SATISFIED, cand)
        fab.observe(EvidenceRecord(
            id=record_id(
                    "upstream", _pass, v.obligation_id),
            producer="upstream-check/check_commit_upstream",
            producer_version="rp6",
            subjects=(EntityRef("plan_obligation",
                                v.obligation_id),),
            assertion="; ".join(v.evidence) or (
                f"level {v.level.value if v.level else '?'}"),
            polarity=POLARITY_SUPPORT,
            evidence_class=CLASS_PROOF,
            independence_group=f"upstream:{_pass}",
            scope=(stop_ref,), source_fingerprint=stopped_oid,
            raw_details={
                "level": v.level.value if v.level else "",
                "where": list(v.where) if v.where else [],
                "provider": provider}), claims=[key])
    return fab


def plan_shadow_parity(plan, fabric: Fabric, *, candidate_ref,
                       legacy_rescued: bool) -> tuple[bool, list]:
    """The migration gate: the legacy decision (the hook's
    fully-verified bar) vs the fabric's derived view (every claim
    ESTABLISHED). Discrepancies are named, never a gate."""
    from capybase.policies import PlannerPolicy
    cand = EntityRef.coerce(candidate_ref)
    if cand is None:
        return False, ["candidate_ref unparseable"]
    decision = PlannerPolicy().decide_keys(
        fabric, plan_claim_keys(plan, cand))
    derived = decision.result == "RESCUE_ALLOWED"
    if derived != legacy_rescued:
        return False, [f"fabric {decision.result} "
                       f"(rule {decision.rule_path}) != legacy "
                       f"{'rescued' if legacy_rescued else 'deferred'}"]
    return True, []


def provider_axis(records) -> dict[str, int]:
    """The provider dimension of the offline question: the distinct
    ``provider`` labels among a replay's planner records and their
    counts — 'which new provider enabled it' reads this across
    runs."""
    out: dict[str, int] = {}
    for r in records:
        label = (getattr(r, "raw_details", None) or {}).get(
            "provider") or "?"
        out[label] = out.get(label, 0) + 1
    return out
