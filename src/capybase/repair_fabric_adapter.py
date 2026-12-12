"""M7 / EF-F (S29-255): the OBLIGATIONS+REPAIR ADAPTER — EF7's
invariant made real: "a proposed RepairPlan is established
applicable / obligation-preserving / in-scope by deterministic
guards." The model PROPOSES the plan (a MODEL_PROPOSAL record —
context, never authority, per the law the substrate already holds
structurally); the plan verifier (P57's one pre-apply enforcement
point) ESTABLISHES the three claims with one PROOF record, or
REFUTES them with its rejection reasons.

THE FRESHNESS INSTANCE EF-D'S REVIEW NAMED: the records scope to
the CANDIDATE CONTENT — the fingerprints service's
candidate_fingerprint over the texts the plan was verified against.
The next repair round MUTATES the candidate; a replay supplying the
new fingerprint STALES the verification and the claims lose
authority — exactly the candidate-side freshness that was trivial
over an immutable commit.

THE MIGRATION GATE: shadow_parity — the legacy verdict (plan
applied vs plan_rejected) must read ESTABLISHED vs REFUTED on the
fabric; anything else is a named discrepancy, journaled, never a
gate.

SCOPE HONESTY: this adapts the PLAN + VERIFICATION (EF7's
sentence). The obligation guard's per-application erasure checks
(P39(b)) already ride verify_plan's obligation component; the
successful-repair EXPERIENCE records (P73) and the M5 registry's
applications are later instants at this seam.
"""

from __future__ import annotations

from capybase.evidence_fabric import (
    CLASS_MODEL_PROPOSAL,
    CLASS_PROOF,
    POLARITY_CONTRADICT,
    POLARITY_SUPPORT,
    ClaimState,
    EntityRef,
    EvidenceRecord,
    Fabric,
)
from capybase.fingerprints import candidate_fingerprint

#: EF7's sentence as predicates — the three properties the
#: deterministic guards establish.
PLAN_PREDICATES = ("APPLICABLE", "OBLIGATION_PRESERVING", "IN_SCOPE")


def _plan_ref(plan) -> "EntityRef":
    """The plan's entity ref — RR25-28: plan_id must be a real
    non-empty string ("" built the degenerate ref
    'repair_plan:'), refused loudly at the door both faces share."""
    pid = getattr(plan, "plan_id", "")
    if not isinstance(pid, str) or not pid:
        raise ValueError(
            f"plan_id must be a non-empty string, got {pid!r}")
    return EntityRef("repair_plan", pid)


def plan_claim_keys(plan, candidate_ref) \
        -> list[tuple[str, str, str]]:
    ref = _plan_ref(plan)
    # RR19-69: the sibling adapter validates its coerce (a ValueError
    # with the ref named); the helper crashed with a bare AttributeError
    # on .text — the same contract on both faces of the module.
    cand = EntityRef.coerce(candidate_ref)
    if cand is None:
        raise ValueError(
            f"candidate_ref must be a parseable ref, "
            f"got {candidate_ref!r}")
    return [(p, ref.text, cand.text)
            for p in PLAN_PREDICATES]


def adapt_repair_plan(plan, *, candidate_texts: dict,
                      candidate_ref, plan_reasons,
                      recorder=None) -> Fabric:
    """One built plan + its verify verdict as fabric acts.

    Claims: the three EF7 properties of repair_plan:<plan_id> under
    the candidate. Evidence, per the law:
    - origin == "model": ONE MODEL_PROPOSAL record (the plan's
      proposal — attached to every claim as context; it establishes
      NOTHING, whatever its number).
    - plan_reasons empty: ONE PROOF record (the verifier's pass)
      establishing all three claims; group = the verify pass.
    - plan_reasons non-empty: ONE PROOF CONTRADICT record (the
      verifier's rejection, first reasons carried) refuting the
      claims — a rejected plan is not merely unestablished, the
      guards SPOKE.
    Freshness: scope = the candidate ref with
    candidate_fingerprint(candidate_texts) — the content the
    verification actually saw.
    """
    cand = EntityRef.coerce(candidate_ref)
    if cand is None:
        raise ValueError("candidate_ref must be a parseable ref")
    # RR25-28: materialized ONCE — every generator is truthy in
    # Python, so an EMPTY reasons generator read 'rejected' and
    # refuted a valid plan's claims, and the first list() drained a
    # non-empty one so raw_details carried reasons: []
    plan_reasons = list(plan_reasons or [])
    fp = candidate_fingerprint(candidate_texts)
    plan_ref = _plan_ref(plan)
    keys = plan_claim_keys(plan, cand)
    # the pass identity is (plan, CANDIDATE CONTENT): a retry of the
    # SAME plan against a MUTATED candidate is a NEW verification
    # (the EF-E lesson generalized — what x against-what). Without
    # this, first-wins swallows the retry's verdict and the stale
    # rejection shadows the fresh acceptance; WITH it, the freshness
    # law arbitrates exactly right (stale rejection filtered, the
    # fresh acceptance establishes; no world supplied -> CONTESTED,
    # the honest history of both).
    pass_id = f"{plan.plan_id}:{fp[:12]}"
    fab = Fabric(recorder=recorder)
    for key in keys:
        fab.declare(*key)
    if (getattr(plan, "origin", "") or "") == "model":
        fab.observe(EvidenceRecord(
            id=f"model-plan:{pass_id}",
            producer="repair/model_ladder",
            producer_version="p68",
            subjects=(plan_ref,),
            assertion="the model proposed this repair plan",
            polarity=POLARITY_SUPPORT,
            evidence_class=CLASS_MODEL_PROPOSAL,
            independence_group=f"model:{pass_id}",
            scope=(cand,),
            raw_details={"scope_fingerprints": {cand.text: fp},
                         "origin": plan.origin}), claims=keys)
    verdict = "established" if not plan_reasons else "rejected"
    fab.observe(EvidenceRecord(
        id=f"verify-plan:{pass_id}",
        producer="cluster_repair/verify_plan",
        producer_version="p57",
        subjects=(plan_ref,),
        assertion=(
            "the plan verifier passed: scope, preimage, spans, "
            "obligations, budgets, paths — one enforcement point"
            if not plan_reasons else
            "the plan verifier rejected the plan: "
            + "; ".join(str(r) for r in plan_reasons[:3])),
        polarity=POLARITY_SUPPORT if not plan_reasons
        else POLARITY_CONTRADICT,
        evidence_class=CLASS_PROOF,
        independence_group=f"verify-plan:{pass_id}",
        scope=(cand,),
        raw_details={"scope_fingerprints": {cand.text: fp},
                     "verdict": verdict,
                     "reasons": [str(r)[:120]
                                 for r in plan_reasons[:5]]}),
        claims=keys)
    return fab


def shadow_parity(plan, fabric: Fabric, *,
                  candidate_ref, plan_reasons,
                  current: dict | None = None) -> tuple[bool, list]:
    """The migration gate: the legacy verdict must read on the
    fabric — plan applied (no reasons) == every claim ESTABLISHED;
    plan_rejected == every claim REFUTED. ``current`` is the
    EF12 freshness world ({EntityRef.text: fingerprint}) — with it,
    the gate verifies FRESHNESS-FILTERED parity (the retry shape:
    a stale rejection filtered out, the fresh acceptance
    established); without it the plain states, exactly as before.
    RR25-28: plan_reasons materializes once (an empty generator is
    truthy — the gate expected REFUTED on a PASSED plan)."""
    cand = EntityRef.coerce(candidate_ref)
    if cand is None:
        return False, ["candidate_ref unparseable"]
    plan_reasons = list(plan_reasons or [])
    expected = (ClaimState.ESTABLISHED if not plan_reasons
                else ClaimState.REFUTED)
    discrepancies: list[str] = []
    for key in plan_claim_keys(plan, cand):
        state = fabric.claim_state(key, current=current)
        if state != expected:
            discrepancies.append(
                f"{key[0]}: fabric {state} != legacy {expected}")
    return (not discrepancies), discrepancies
