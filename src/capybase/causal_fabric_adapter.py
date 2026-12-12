"""M7 / EF-E (S29-255): the CAUSAL-VALIDATION ADAPTER — the delta
classifier's report as fabric acts. The second domain adapter: the
registration's EF3 example ("C7 INTRODUCED_REGRESSION family D2")
becomes a real claim shape — the candidate INTRODUCES / RESOLVES /
PERSISTS / ESCALATES / DE-ESCALATES a diagnostic — with ONE PROOF
record per delta pass.

THE EVIDENCE SHAPE (the EF4 discipline held by construction): the
delta is the deterministic multiset comparison of the candidate gate
run against the pristine-baseline run (same validator, same
command, same toolchain — the baseline_cache_key components). The
adapter emits ONE record per (pass, fingerprint, RELATION) — the
classifier's RR-N-41 decomposition legitimately emits several
relations for one fingerprint, each its own record (RR19-61) — class PROOF (the
house treats this derivation as authoritative; it gates the repair
arc), independence_group = the delta pass (derived from the two
runs, whose identities ride raw_details — the reader can never
count the comparison as a THIRD witness beside its inputs because
the adapter never emits the runs as separate witnesses); scope =
the baseline TREE with its oid as the fingerprint (the map form —
the comparison's counterfactual side), so EF12's freshness holds
over the baseline the verdict was computed against.

UNKNOWN_RELATION asserts NOTHING (the classifier's own
conservative law): no claims, no records — parity over the
asserted set only.

THE MIGRATION GATE: shadow_parity — every relation the classifier
asserted must read ESTABLISHED on the fabric; anything else is a
named discrepancy, journaled, never a gate.
"""

from __future__ import annotations

from capybase.causal_validation import Relation
from capybase.evidence_fabric import (
    CLASS_PROOF,
    POLARITY_SUPPORT,
    ClaimState,
    EntityRef,
    EvidenceRecord,
    Fabric,
)
from capybase.fingerprints import diagnostic_ref_id

#: The delta relations as claim predicates. UNKNOWN_RELATION is
#: DELIBERATELY ABSENT — the classifier asserts nothing for unknowns
#: and so does the adapter (a KeyError here would be a loud
#: misregistration, exactly right).
PREDICATE_FOR_RELATION = {
    Relation.NEW: "INTRODUCED",
    Relation.PERSISTENT: "PERSISTED",
    Relation.RESOLVED: "RESOLVED",
    Relation.ESCALATED: "ESCALATED",
    Relation.DEESCALATED: "DEESCALATED",
}


def diagnostic_ref(fingerprint) -> EntityRef:
    """The fingerprint's EntityRef — diagnostic:<ref-id> (the
    position-free identity; claims survive line drift)."""
    return EntityRef(
        "diagnostic", diagnostic_ref_id(fingerprint.line_free_key))


def delta_claim_key(relation: Relation, fingerprint,
                    candidate_ref) -> tuple[str, str, str]:
    # RR21-32: RR19-75's law at unit_claim_key — the inline coerce
    # dereferenced .text and crashed with a bare AttributeError on an
    # unparseable ref. The tolerant 'candidate:?' fallback was
    # DECLINED there and stays declined here: a fabricated key
    # matches nothing on the fabric and the parity gate reports
    # discrepancies born from a typo'd ref — loud and named, per the
    # house law (adapt_delta_report validates the same coerce).
    ref = EntityRef.coerce(candidate_ref)
    if ref is None:
        raise ValueError(
            f"candidate_ref must be a parseable ref, "
            f"got {candidate_ref!r}")
    predicate = PREDICATE_FOR_RELATION[relation]
    return (predicate, diagnostic_ref(fingerprint).text, ref.text)


def asserted_deltas(delta_report):
    """The delta entries the classifier actually ASSERTS: a known
    relation with a nonzero side. Multiplicity rides the record's
    details — one claim per DISTINCT (fingerprint, relation) pair (the
    multiset doctrine: three occurrences of one defect are one claim,
    counts honest; RR19-61 corrected the pairing — the classifier's
    RR-N-41 decomposition legitimately emits SEVERAL relations for one
    fingerprint, each its own claim and record).

    RR26-17: this materializes a FRESH list on every call — the
    report's ``deltas`` must be RE-ITERABLE (the production
    DeltaReport carries a list). adapt_delta_report walks the deltas
    twice (declare, then observe) and now materializes ONCE at its own
    door; a lazily-streaming generator report would exhaust between
    those walks."""
    out = []
    seen: set = set()
    for d in getattr(delta_report, "deltas", []) or []:
        if d.relation is Relation.UNKNOWN_RELATION:
            continue
        if d.relation not in PREDICATE_FOR_RELATION:
            continue
        if not (d.candidate_count or d.baseline_count):
            continue
        key = (d.relation, d.fingerprint.line_free_key)
        if key in seen:
            continue  # an exact (relation, fp) repeat asserts nothing new
        seen.add(key)
        out.append(d)
    return out


def adapt_delta_report(delta_report, *, validator: str, command: str,
                       candidate_ref, baseline_tree_oid: str,
                       command_fp: str = "",
                       recorder=None) -> Fabric:
    """One gate comparison's DeltaReport as fabric acts.

    ``command_fp`` (optional, precomputed) keys the pass identity —
    the group and record ids — so replays and live runs agree; the
    EF-E hook passes fingerprints.command_fingerprint(validator,
    command).
    """
    from capybase.fingerprints import command_fingerprint

    cand = EntityRef.coerce(candidate_ref)
    if cand is None:
        raise ValueError("candidate_ref must be a parseable ref")
    cmd_fp = command_fp or command_fingerprint(validator, command)
    base_ref = EntityRef("tree", baseline_tree_oid) \
        if baseline_tree_oid else None
    # the pass identity is (command, CANDIDATE): a re-run against
    # the SAME candidate is the same pass (idempotent first-wins),
    # but the NEXT step's gate — a different candidate tree, even
    # with the same command and the same surviving diagnostic — is
    # a NEW comparison and must never collapse onto the earlier
    # record (the review's multi-step catch: step 2's claim was
    # silently supported by step 1's counts)
    pass_id = f"{cmd_fp}:{cand.stable_id}"
    fab = Fabric(recorder=recorder)
    # RR26-17: materialize ONCE — asserted_deltas re-iterates the
    # report's deltas on every call, and a lazily-streaming (generator)
    # report exhausted between the two walks: every claim declared, ZERO
    # evidence observed (probe pre-fix: 1 delta in, 0 records out). A
    # list report is byte-identical through this change.
    deltas = asserted_deltas(delta_report)
    for d in deltas:
        fab.declare(PREDICATE_FOR_RELATION[d.relation],
                    diagnostic_ref(d.fingerprint), cand)
    for d in deltas:
        dref = diagnostic_ref(d.fingerprint)
        key = delta_claim_key(d.relation, d.fingerprint, cand)
        details = {
            "relation": d.relation.value,
            "candidate_count": d.candidate_count,
            "baseline_count": d.baseline_count,
            "validator": validator,
            # RR26-17: the None-safe slice — a non-command validator
            # step carries no argv, and the sibling journal site
            # (orchestrator) already writes (cmd or "")[:200]; a bare
            # command[:200] crashed those steps here (probe: TypeError
            # on None). The fingerprint above hashes the raw value —
            # unchanged.
            "command": (command or "")[:200],
            "derivation": ("the deterministic multiset comparison "
                           "of the candidate gate run against the "
                           "pristine-baseline run (same validator, "
                           "command, and toolchain — the "
                           "baseline_cache_key components)"),
        }
        scope: tuple = ()
        if base_ref is not None:
            details = {**details,
                       "scope_fingerprints":
                           {base_ref.text: baseline_tree_oid}}
            scope = (base_ref,)
        fab.observe(EvidenceRecord(
            # RR19-61: the relation rides the id — the classifier's
            # DESIGNED decomposition emits MULTIPLE relations for one
            # fingerprint (RR-N-41: ESCALATED + NEW on the same fp), and
            # the (pass, fp) id collided: observe's setdefault dropped
            # the second record while still attaching the FIRST's
            # payload to the second claim (probe: the NEW claim's record
            # asserted ESCALATED with the wrong counts).
            id=f"delta:{pass_id}:{d.relation.value}:{dref.stable_id}",
            producer="causal-validation/classify_delta",
            producer_version="p25",
            subjects=(dref,),
            assertion=(f"the delta classifier asserts "
                       f"{d.relation.value} (candidate "
                       f"{d.candidate_count}x, baseline "
                       f"{d.baseline_count}x)"),
            polarity=POLARITY_SUPPORT,
            evidence_class=CLASS_PROOF,
            independence_group=f"delta:{pass_id}",
            scope=scope,
            raw_details=details), claims=[key])
    return fab


def shadow_parity(delta_report, fabric: Fabric, *,
                  candidate_ref) -> tuple[bool, list]:
    """The migration gate: every relation the classifier asserted
    must read ESTABLISHED (the causal verdict is authoritative in
    this domain — it gates the repair arc); anything else is a named
    discrepancy. Unknowns assert nothing and are not checked."""
    cand = EntityRef.coerce(candidate_ref)
    if cand is None:
        return False, ["candidate_ref unparseable"]
    discrepancies: list[str] = []
    for d in asserted_deltas(delta_report):
        key = delta_claim_key(d.relation, d.fingerprint, cand)
        state = fabric.claim_state(key)
        if state != ClaimState.ESTABLISHED:
            discrepancies.append(
                f"{d.fingerprint.symbol or d.fingerprint.path}: "
                f"fabric {state} != legacy ESTABLISHED "
                f"({PREDICATE_FOR_RELATION[d.relation]})")
    return (not discrepancies), discrepancies
