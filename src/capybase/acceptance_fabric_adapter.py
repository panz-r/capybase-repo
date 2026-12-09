"""M7 / EF-H (S29-255): the ACCEPTANCE ADAPTER — the registration's
convergence point: acceptance.py (the acceptance domain's policy,
already the sole decider) JOINS the fabric rather than being
rewritten. Its per-unit oracle evidence becomes fabric records; the
per-unit ACCEPTABLE claims make the tier table's laws VISIBLE (an
oracle that could not run records NOTHING — "unknown is not pass"
reads as UNKNOWN in the fabric); and the step-level policy rides as
EF8's Decision trace — emit_decision's first production use.

THE TIER RE-DERIVATION (the parity gate): from the fabric's per-
unit claim states alone, the same tier the policy computed must
follow — all ESTABLISHED -> A/AUTO_APPLY; any REFUTED or CONTESTED
-> C/STOP; else (an UNKNOWN among established others) ->
B/PROPOSE_FOR_REVIEW. Same evidence, different representation,
one answer — or a named discrepancy, journaled, never a gate.

EVIDENCE CLASSES: a PASSING deterministic oracle (the syntax check)
is PROOF — it establishes the unit's ACCEPTABLE claim; a FAILING
one is PROOF CONTRADICT (refutes); an UNKNOWN oracle records
NOTHING (absence never becomes evidence, the house law since s27);
the suspected-validator-error disagreement is a CONTRADICT
DIRECT_OBSERVATION — under the FLOOR the claim may still read
ESTABLISHED (an observation does not contest a proof, the class
hierarchy), and the ACCEPTANCE DOMAIN tightens beyond the floor:
its tier derivation stops on ANY attached contradiction (the EF6
seam, live — the domain's own authority threshold). The unit's
mechanism class
(D0..D3) rides as a DIRECT_OBSERVATION record — the tier-A
requirement's input, context not proof.

THE PASS-IDENTITY LAW (the written rule): the oracle record id is
(unit, step, oracle, TOOL FINGERPRINT) — the same oracle re-run
under a different tool version is a new pass.
"""

from __future__ import annotations

from capybase.acceptance import (
    TIER_DECISIONS,
    UnitEvidence,
    evidence_envelope,
    unit_evidence,
)
from capybase.evidence_fabric import (
    CLASS_ADVISORY,
    CLASS_DIRECT_OBSERVATION,
    CLASS_PROOF,
    POLARITY_CONTRADICT,
    POLARITY_SUPPORT,
    EntityRef,
    EvidenceRecord,
    Fabric,
)

TIER_A = "A"
TIER_B = "B"
TIER_C = "C"


def unit_claim_key(unit_id: str, candidate_ref) \
        -> tuple[str, str, str]:
    # RR19-75: the module's own intake contract (adapt_acceptance
    # validates the same coerce three lines into its body) — the inline
    # coerce dereferenced .text and crashed with a bare AttributeError
    # on an unparseable ref. The blueprint's tolerant wrap (fabricating
    # candidate:unknown) was declined: a fabricated key matches nothing
    # on the fabric and the parity gate would report discrepancies born
    # from a typo'd ref — loud and named, per the house law.
    ref = EntityRef.coerce(candidate_ref)
    if ref is None:
        raise ValueError(
            f"candidate_ref must be a parseable ref, "
            f"got {candidate_ref!r}")
    return ("ACCEPTABLE", f"unit:{unit_id}", ref.text)


def _relevant_outcomes(outcomes):
    """The policy's own filter: accepted, not superseded."""
    return [o for o in outcomes
            if getattr(o, "accepted", None) is not None
            and not getattr(o, "superseded", False)]


def _unit_id(outcome) -> str:
    return str(getattr(outcome, "unit", None)
               and outcome.unit.unit_id
               or getattr(outcome, "unit_id", "") or "?")


def _digest12(text: str) -> str:
    import hashlib
    return hashlib.sha256(
        text.encode("utf-8", "surrogatepass")).hexdigest()[:12]


def _oracle_record_id(step, unit_id, oe, outcome, ns: str) -> str:
    """THE PASS-IDENTITY LAW, complete (RR42-09, RF-872): (step, unit,
    oracle, TOOL fingerprint, CANDIDATE content), under the candidate
    session's namespace — the id leads with the candidate ref's
    stable_id, so two sessions' journals folded into one fabric never
    collide on a bare step:unit id (first-wins would keep only the
    earlier session's record). The tool rode as a
    24-char PREFIX of the raw version string — two tools sharing it
    (python-3.11.4-64bit-build-AAA/-BBB) minted one id, and the
    fabric's first-wins duplicate law silently discarded the REFUTING
    run: fabric A over a legacy STOP. Both now ride as content digests
    (repair_fabric_adapter's own law: a re-verification of MUTATED
    content is a new pass). The substrate's duplicate law itself is
    pinned and stands — an identical observation twice is replay."""
    text = getattr(getattr(outcome, "accepted", None),
                   "resolved_text", None) or ""
    return (f"{ns}:oracle:{step}:{unit_id}:{oe.oracle}:"
            f"{_digest12(oe.tool or 'unversioned')}:"
            f"{_digest12(str(text))}")


def adapt_acceptance(outcomes, *, step: int, candidate_ref,
                     recorder=None, tests_passed=None,
                     tests_timed_out: bool = False) -> tuple:
    """One step's acceptance evidence as fabric acts.
    Returns (fabric, per_unit_evidence) — the UnitEvidence list so
    the parity gate can name units, not just counts."""
    cand = EntityRef.coerce(candidate_ref)
    if cand is None:
        raise ValueError("candidate_ref must be a parseable ref")
    # the record ids' session axis: the candidate subject's own
    # namespace — a bare step:unit id collides across sessions, and
    # first-wins keeps the wrong session's record
    _ns = cand.stable_id
    fab = Fabric(recorder=recorder)
    relevant = _relevant_outcomes(outcomes)
    unit_ev: list[UnitEvidence] = []
    for o in relevant:
        unit_ev.append(unit_evidence(o))
    for ev in unit_ev:
        fab.declare("ACCEPTABLE", EntityRef("unit", ev.unit_id),
                    cand)
    for o, ev in zip(relevant, unit_ev):
        key = unit_claim_key(ev.unit_id, cand)
        uref = EntityRef("unit", ev.unit_id)
        # the unit's mechanism class: context, never proof
        fab.observe(EvidenceRecord(
            id=f"{_ns}:unit-class:{step}:{ev.unit_id}",
            producer="acceptance/_unit_evidence",
            producer_version="s27",
            subjects=(uref,),
            assertion=(f"the unit resolved by a "
                       f"{ev.safety or 'non-deterministic'} "
                       f"mechanism"),
            polarity=POLARITY_SUPPORT,
            evidence_class=CLASS_DIRECT_OBSERVATION,
            independence_group=f"unit-class:{step}:{ev.unit_id}",
            raw_details={"deterministic": ev.deterministic,
                         "safety": ev.safety,
                         # RR42-03: whether a marker check ever ran —
                         # a tier-A INPUT (context), never evidence:
                         # the missing face records nothing, the tier
                         # step reads it (legacy RR28-14's B cap)
                         "markers_oracle_ran": not ev.markers_missing}),
            claims=[key])
        # the oracle envelope: pass -> PROOF, fail -> PROOF
        # CONTRADICT, unknown -> NOTHING (absence never records)
        for oe in evidence_envelope(o):
            if oe.outcome not in ("pass", "fail"):
                continue
            fab.observe(EvidenceRecord(
                id=_oracle_record_id(step, ev.unit_id, oe, o, _ns),
                producer=f"validator/{oe.oracle}",
                producer_version="s27",
                subjects=(uref,),
                assertion=(f"the {oe.oracle} oracle "
                           f"({oe.scope}-scope) "
                           f"{'passed' if oe.outcome == 'pass'
                             else 'FAILED'} the unit"),
                polarity=(POLARITY_SUPPORT
                          if oe.outcome == "pass"
                          else POLARITY_CONTRADICT),
                evidence_class=CLASS_PROOF,
                independence_group=(f"oracle:{step}:{ev.unit_id}:"
                                    f"{oe.oracle}"),
                raw_details={"scope": oe.scope, "tool": oe.tool,
                             "duration_ms": oe.duration_ms}),
                claims=[key])
        # the marker check's failure — the envelope carries only the
        # SYNTAX oracle (its docstring over-promises), but the
        # marker oracle's verdict rides the features
        # _unit_evidence already read: a deterministic check that
        # FAILED is a proof-class contradiction (parity-critical —
        # tier C's other `broken` face)
        if ev.markers_remaining:
            fab.observe(EvidenceRecord(
                id=f"{_ns}:markers:{step}:{ev.unit_id}",
                producer="validator/markers",
                producer_version="s27",
                subjects=(uref,),
                assertion=("conflict markers remain in the "
                           "accepted unit"),
                polarity=POLARITY_CONTRADICT,
                evidence_class=CLASS_PROOF,
                independence_group=(f"oracle:{step}:{ev.unit_id}:"
                                    f"markers")), claims=[key])
        # RR24-23: the dropped-obligations failure — the legacy
        # decider's third tier-C face had NO fabric observation, so
        # the claim stayed ESTABLISHED and fabric_tier read the
        # tier ABOVE the legacy verdict (probe pre-fix:
        # B/PROPOSE_FOR_REVIEW where legacy decides C/STOP) — a
        # permanent shadow-parity divergence, and an AUTO/PROPOSE
        # verdict on candidates that deleted required downstream
        # symbols if fabric authority were enabled.
        if ev.obligations_dropped:
            fab.observe(EvidenceRecord(
                id=f"{_ns}:obligations-dropped:{step}:{ev.unit_id}",
                producer="acceptance/obligations_dropped",
                producer_version="s27",
                subjects=(uref,),
                assertion=("required obligation(s) dropped on "
                           "the accepted unit"),
                polarity=POLARITY_CONTRADICT,
                evidence_class=CLASS_PROOF,
                independence_group=(f"obligations:{step}:{ev.unit_id}")),
                claims=[key])
        # the verifier's self-doubt on an accepted unit: tier C's
        # other face — CONTESTED, exactly what stop-and-review means
        if ev.verifier_disagreement:
            fab.observe(EvidenceRecord(
                id=f"{_ns}:disagreement:{step}:{ev.unit_id}",
                producer="acceptance/verifier_disagreement",
                producer_version="s27",
                subjects=(uref,),
                assertion=("the validator suspects its own verdict "
                           "on this accepted unit "
                           "(suspected_validator_error)"),
                polarity=POLARITY_CONTRADICT,
                evidence_class=CLASS_DIRECT_OBSERVATION,
                independence_group=(f"disagreement:{step}:"
                                    f"{ev.unit_id}")),
                claims=[key])
    # RR33-03: the step-level tests gate's EXPLICIT failure — legacy
    # tier C since RR27-07 with NO fabric record, so fabric_tier
    # could re-derive A/AUTO_APPLY ABOVE the legacy stop (the exact
    # fabric-above-legacy direction RR24-23's fix comment claims
    # eliminated). One refuting record on every unit claim.
    if tests_passed is False and unit_ev:
        fab.observe(EvidenceRecord(
            id=f"{_ns}:tests-failed:{step}",
            producer="acceptance/tests_gate",
            producer_version="s27",
            subjects=(cand,),
            assertion=("the step-level test gate explicitly failed"),
            polarity=POLARITY_CONTRADICT,
            evidence_class=CLASS_PROOF,
            independence_group=f"tests:{step}"),
            claims=[unit_claim_key(e.unit_id, cand)
                    for e in unit_ev])
    # A gate killed at its budget refutes nothing and proves nothing. The
    # record caps the fabric's re-derived tier at B (fabric_tier reads it):
    # without it a deterministic unit would re-derive A above the policy's
    # proposal, the same fabric-above-policy direction RR33-03 closed.
    if tests_timed_out and unit_ev:
        fab.observe(EvidenceRecord(
            id=f"{_ns}:tests-unfinished:{step}",
            producer="acceptance/tests_gate",
            producer_version="s27",
            subjects=(cand,),
            assertion=("the step-level test gate did not finish (timed out)"),
            polarity=POLARITY_SUPPORT,
            evidence_class=CLASS_ADVISORY,
            independence_group=f"tests:{step}"),
            claims=[unit_claim_key(e.unit_id, cand)
                    for e in unit_ev])
    return fab, unit_ev


def fabric_tier(fabric: Fabric, unit_ids, candidate_ref) \
        -> tuple[str, str]:
    """Re-derive the policy's tier from the fabric's claim states
    (the parity gate's fabric side).

    THE DOMAIN TIGHTENS BEYOND THE FLOOR (the EF6 seam, live): the
    floor lets a proof stand over an observation-level contradiction
    (only same-tier conflicts contest) — but acceptance's tier C is
    STOP-AND-REVIEW: ANY attached contradiction stops, whatever its
    class (the verifier-disagreement record is an observation — the
    claim may read ESTABLISHED with the contradiction attached and
    countable, and the domain still stops). Same evidence, the
    domain's own authority threshold."""
    from capybase.evidence_fabric import POLARITY_CONTRADICT
    # the id readers below match the minted ids' session axis (the
    # candidate ref's stable_id — the same namespace adapt_acceptance
    # prefixes every record with)
    ref = EntityRef.coerce(candidate_ref)
    if ref is None:
        raise ValueError(
            f"candidate_ref must be a parseable ref, "
            f"got {candidate_ref!r}")
    _ns = ref.stable_id
    for u in unit_ids:
        key = unit_claim_key(u, candidate_ref)
        state = fabric.claim_state(key)
        if state in ("REFUTED", "CONTESTED"):
            return TIER_C, TIER_DECISIONS[TIER_C]
        if any(r.polarity == POLARITY_CONTRADICT
               for r in fabric.evidence_for(key)):
            return TIER_C, TIER_DECISIONS[TIER_C]
    # RR16-17: ESTABLISHED alone is NOT Tier A — the authoritative
    # policy (acceptance.py) demands D0/D1: deterministic AND safety in
    # (exact, structural). A model-assisted unit whose syntax oracle
    # passed carries PROOF-level support (ESTABLISHED claim) and was
    # auto-applied by the fabric while the policy held it at Tier B —
    # parity failed on EVERY model-assisted step (probe: plain_llm +
    # passing syntax -> fabric ('A', AUTO_APPLY) != legacy ('B', ...)).
    # The unit-class record carries the mechanism class in raw_details.
    if unit_ids:
        tier_a = True
        for u in unit_ids:
            key = unit_claim_key(u, candidate_ref)
            if fabric.claim_state(key) != "ESTABLISHED":
                tier_a = False
                break
            class_rec = next(
                (r for r in fabric.evidence_for(key)
                 if r.id.startswith(f"{_ns}:unit-class:")), None)
            details = getattr(class_rec, "raw_details", None) or {}
            if not (details.get("deterministic")
                    and details.get("safety") in ("exact", "structural")):
                tier_a = False
                break
            # RR42-03: legacy RR28-14 caps a unit no marker check ever
            # saw at B ("marker oracle missing"); the fabric read A from
            # a passing syntax proof alone — fabric above legacy, the
            # RR24-23/RR33-03 direction. An absent key reads NOT ran.
            if details.get("markers_oracle_ran") is not True:
                tier_a = False
                break
            # The step-level test gate that did not finish caps the tier
            # at B the same way (the policy proposes review for it).
            if any(r.id.startswith(f"{_ns}:tests-unfinished:")
                   for r in fabric.evidence_for(key)):
                tier_a = False
                break
        if tier_a:
            return TIER_A, TIER_DECISIONS[TIER_A]
    return TIER_B, TIER_DECISIONS[TIER_B]


def shadow_parity(policy, fabric: Fabric, unit_ids,
                  candidate_ref) -> tuple[bool, list]:
    """The migration gate: the fabric re-derives the policy's own
    (tier, decision) from its claim states; a difference is a named
    discrepancy."""
    try:
        derived = fabric_tier(fabric, unit_ids, candidate_ref)
    except Exception as exc:  # noqa: BLE001 — the gate never throws
        return False, [f"fabric tier derivation failed: {exc}"]
    legacy = (policy.tier, policy.decision)
    if derived != legacy:
        return False, [f"fabric {derived} != legacy {legacy}"]
    return True, []
