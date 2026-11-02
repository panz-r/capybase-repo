"""M7 / EF-E (S29-255): the causal-validation adapter — the delta
report as fabric acts, the position-free diagnostic identity, the
multiset doctrine (one claim per distinct fingerprint), the
UNKNOWN-asserts-nothing law, parity, and EF12 freshness over the
baseline tree.
"""

from __future__ import annotations

from capybase.causal_fabric_adapter import (
    PREDICATE_FOR_RELATION,
    adapt_delta_report,
    asserted_deltas,
    delta_claim_key,
    diagnostic_ref,
    shadow_parity,
)
from capybase.causal_validation import (
    Diagnostic,
    DiagnosticDelta,
    DiagnosticFingerprint,
    Relation,
)
from capybase.evidence_fabric import (
    ClaimState,
    EntityRef,
    Fabric,
    freshness,
)
from capybase.fingerprints import diagnostic_ref_id

CAND = EntityRef("candidate", "sess-9:step1")
BASE_OID = "tree0123abcd"


def _diag(symbol, message, path="src/a.rs", line=10):
    return Diagnostic(tool="rustc", message=message, symbol=symbol,
                      path=path, line=line)


def _fp(symbol, message, path="src/a.rs"):
    return DiagnosticFingerprint(
        tool="rustc", code=None, failure_class=None, symbol=symbol,
        message=message, path=path)


def _report():
    """A mixed report: a NEW root (2x multiplicity), a RESOLVED, an
    ESCALATED, and an UNKNOWN_RELATION the classifier declines to
    assert."""
    from capybase.causal_validation import DeltaReport
    return DeltaReport(
        conclusion=None,
        deltas=[
            DiagnosticDelta(Relation.NEW, _fp("foo", "undeclared 'x'"),
                            2, 0),
            DiagnosticDelta(Relation.RESOLVED,
                            _fp("bar", "unused variable"), 0, 1),
            DiagnosticDelta(Relation.ESCALATED,
                            _fp("baz", "type mismatch"), 1, 1),
            DiagnosticDelta(Relation.UNKNOWN_RELATION,
                            _fp("qux", "opaque"), 1, 0),
        ])


def _adapt(report=None, recorder=None):
    return adapt_delta_report(
        report if report is not None else _report(),
        validator="cargo", command="cargo check",
        candidate_ref=CAND, baseline_tree_oid=BASE_OID,
        recorder=recorder)


# --- the identity ------------------------------------------------------

def test_the_diagnostic_ref_is_position_free():
    a = _diag("foo", "undeclared 'x'", line=10)
    b = _diag("foo", "undeclared 'x'", line=999)
    ka = DiagnosticFingerprint.of(a).line_free_key
    kb = DiagnosticFingerprint.of(b).line_free_key
    assert ka == kb
    assert diagnostic_ref_id(ka) == diagnostic_ref_id(kb)
    assert diagnostic_ref(DiagnosticFingerprint.of(a)).text == \
        diagnostic_ref(DiagnosticFingerprint.of(b)).text
    # a different symbol is a different ref
    c = _diag("food", "undeclared 'x'")
    assert diagnostic_ref_id(
        DiagnosticFingerprint.of(c).line_free_key) != \
        diagnostic_ref_id(ka)


# --- the adapter -------------------------------------------------------

def test_asserted_relations_become_established_claims():
    events: list[tuple[str, dict]] = []
    fab = _adapt(recorder=lambda et, p: events.append((et, p)))
    rebuilt = Fabric.from_events(events)   # the journal replay
    report = _report()
    assert len(asserted_deltas(report)) == 3   # UNKNOWN excluded
    for d in asserted_deltas(report):
        key = delta_claim_key(d.relation, d.fingerprint, CAND)
        assert rebuilt.claim_state(key) == ClaimState.ESTABLISHED
    # the predicates map the relations
    assert PREDICATE_FOR_RELATION[Relation.NEW] == "INTRODUCED"
    assert PREDICATE_FOR_RELATION[Relation.RESOLVED] == "RESOLVED"
    assert PREDICATE_FOR_RELATION[Relation.ESCALATED] == "ESCALATED"
    assert Relation.UNKNOWN_RELATION not in PREDICATE_FOR_RELATION
    # 3 claims + 3 records; the multiset rides the details (2x NEW
    # is ONE claim, counts honest)
    kinds = [e for e, _p in events]
    assert kinds.count("claim_created") == 3
    assert kinds.count("evidence_observed") == 3
    new_key = delta_claim_key(
        Relation.NEW, _fp("foo", "undeclared 'x'"), CAND)
    rec = rebuilt.evidence_for(new_key)[0]
    assert rec.raw_details["candidate_count"] == 2
    assert rec.raw_details["baseline_count"] == 0
    # ONE witness: the delta pass (command + CANDIDATE scoped) —
    # never the comparison counted beside its inputs
    assert rebuilt.witnesses(new_key) == \
        ("delta:" + _cmd_fp() + ":" + CAND.stable_id,)


def _cmd_fp():
    from capybase.fingerprints import command_fingerprint
    return command_fingerprint("cargo", "cargo check")


def test_parity_and_its_tamper():
    report = _report()
    fab = _adapt()
    agrees, discrepancies = shadow_parity(report, fab,
                                          candidate_ref=CAND)
    assert agrees and discrepancies == []
    # a fabric WITHOUT the proofs disagrees, every claim named
    from capybase.evidence_fabric import Fabric as F
    empty = F()
    agrees2, discrepancies2 = shadow_parity(report, empty,
                                            candidate_ref=CAND)
    assert not agrees2 and len(discrepancies2) == 3
    assert any("INTRODUCED" in d for d in discrepancies2)


def test_freshness_over_the_baseline_tree():
    """EF12: the records scope to the baseline TREE (the comparison's
    counterfactual side); a different baseline stales the verdict and
    the claims lose authority."""
    fab = _adapt()
    same = {f"tree:{BASE_OID}": BASE_OID}
    other = {f"tree:{BASE_OID}": "ffff0000"}
    key = delta_claim_key(Relation.NEW, _fp("foo", "undeclared 'x'"),
                          CAND)
    assert fab.claim_state(key, current=same) == ClaimState.ESTABLISHED
    assert fab.claim_state(key, current=other) == ClaimState.UNKNOWN
    assert all(freshness(r, other) == "STALE" for r in fab.records)
    # no baseline oid (the no-baseline comparison): no scope, the
    # records ride UNVERIFIED under any world — honest, not stale
    fab2 = adapt_delta_report(
        _report(), validator="cargo", command="cargo check",
        candidate_ref=CAND, baseline_tree_oid="")
    assert all(freshness(r, same) == "UNVERIFIED"
               for r in fab2.records)


def test_the_next_steps_gate_is_a_new_pass():
    """The review's catch, pinned: a regression SURVIVING a repair
    round is re-asserted at the next step's gate against a DIFFERENT
    candidate tree — a new comparison, never collapsed onto the
    earlier record (step 2's claim must carry step 2's counts); a
    re-run against the SAME candidate is idempotent (one pass)."""
    from capybase.causal_validation import DeltaReport
    events: list[tuple[str, dict]] = []
    for step, n in ((1, 1), (2, 3)):
        report = DeltaReport(conclusion=None, deltas=[
            DiagnosticDelta(Relation.NEW,
                            _fp("foo", "undeclared 'x'"), n, 0)])
        adapt_delta_report(
            report, validator="cargo", command="cargo check",
            candidate_ref=EntityRef("candidate", f"s:step{step}"),
            baseline_tree_oid=BASE_OID,
            recorder=lambda et, p: events.append((et, p)))
    fab = Fabric.from_events(events)
    assert len(fab.records) == 2    # two comparisons, two records
    by_count = {r.raw_details["candidate_count"] for r in fab.records}
    assert by_count == {1, 3}       # each claim carries ITS counts
    for step in (1, 2):
        key = delta_claim_key(
            Relation.NEW, _fp("foo", "undeclared 'x'"),
            EntityRef("candidate", f"s:step{step}"))
        assert fab.claim_state(key) == ClaimState.ESTABLISHED
        assert fab.witnesses(key) == (
            f"delta:{_cmd_fp()}:s:step{step}",)
    # the same candidate re-run: the SAME pass, idempotent
    more: list[tuple[str, dict]] = []
    report = DeltaReport(conclusion=None, deltas=[
        DiagnosticDelta(Relation.NEW, _fp("foo", "undeclared 'x'"),
                        1, 0)])
    adapt_delta_report(
        report, validator="cargo", command="cargo check",
        candidate_ref=EntityRef("candidate", "s:step1"),
        baseline_tree_oid=BASE_OID,
        recorder=lambda et, p: more.append((et, p)))
    fab2 = Fabric.from_events(events + more)
    assert len(fab2.records) == 2    # first-wins, correctly


def test_rr19_61_one_fingerprint_many_relations_distinct_records():
    """RR19-61 (fails pre-fix): the classifier's DESIGNED decomposition
    emits MULTIPLE relations for one fingerprint (RR-N-41: a
    same-severity addition is NEW, never also ESCALATED — ESCALATED +
    NEW legitimately coexist on one fp), but the evidence record id was
    (pass, fingerprint) — observe's setdefault DROPPED the second
    record while still attaching the FIRST's payload to the second
    claim (probe pre-fix: the NEW claim's record asserted ESCALATED
    with candidate 2x/baseline 4x — contradictory evidence for every
    audit/replay consumer). The relation rides the id now; the exact
    (relation, fp) repeat dedup in asserted_deltas asserts nothing new
    (first wins — matching observe's own first-wins)."""
    from types import SimpleNamespace as NS
    from capybase.causal_validation import Relation
    from capybase.causal_fabric_adapter import (
        adapt_delta_report, asserted_deltas, delta_claim_key)
    from capybase.evidence_fabric import EntityRef
    fp = NS(line_free_key="macro_F1")
    d1 = NS(relation=Relation.ESCALATED, fingerprint=fp,
            candidate_count=2, baseline_count=4)
    d2 = NS(relation=Relation.NEW, fingerprint=fp,
            candidate_count=1, baseline_count=0)
    rep = NS(deltas=[d1, d2])
    assert len(asserted_deltas(rep)) == 2
    # an exact (relation, fp) repeat is not a new assertion
    rep2 = NS(deltas=[d1, NS(relation=Relation.ESCALATED,
                             fingerprint=fp,
                             candidate_count=2, baseline_count=4)])
    assert len(asserted_deltas(rep2)) == 1
    cand = EntityRef("candidate", "c1")
    fab = adapt_delta_report(rep, validator="ccs", command="cargo check",
                             candidate_ref=cand,
                             baseline_tree_oid="abc")
    for rel, cc, bc in ((Relation.ESCALATED, 2, 4), (Relation.NEW, 1, 0)):
        key = delta_claim_key(rel, fp, cand)
        recs = fab.evidence_for(key)
        assert len(recs) == 1, (rel, recs)
        assert recs[0].raw_details["relation"] == rel.value
        assert recs[0].raw_details["candidate_count"] == cc
        assert recs[0].raw_details["baseline_count"] == bc


def test_rr21_32_delta_claim_key_names_the_bad_ref_loudly():
    """RR21-32 (fails pre-fix at the AttributeError): delta_claim_key
    inline-dereferenced EntityRef.coerce(...).text — an unparseable
    candidate_ref crashed with a bare 'NoneType' object has no
    attribute 'text'. RR19-75's law applies (unit_claim_key's
    precedent): the tolerant 'candidate:?' fallback stays DECLINED —
    a fabricated key matches nothing on the fabric and the parity
    gate reports discrepancies born from a typo'd ref — the error is
    loud and names the value."""
    import pytest
    from capybase.causal_fabric_adapter import delta_claim_key
    from capybase.causal_validation import Relation
    from capybase.causal_validation import DiagnosticFingerprint
    fp = DiagnosticFingerprint(tool="t", message="m", path="p",
                               code="E1", failure_class="c",
                               symbol="s")
    for bad in (None, "", "not a ref!!"):
        with pytest.raises(ValueError,
                           match="parseable ref"):
            delta_claim_key(Relation.NEW, fp, bad)
    # a valid ref still keys normally
    key = delta_claim_key(Relation.NEW, fp, "candidate:abc123")
    assert key[2] == "candidate:abc123"


def test_rr26_17_generator_reports_observe_and_none_command_slices():
    """RR26-17 (fails pre-fix on BOTH legs): (A) adapt_delta_report
    walked the deltas TWICE through asserted_deltas — declare, then
    observe — and a lazily-streaming report exhausted between the
    walks: every claim declared, ZERO evidence observed (the report's
    probe: 1 delta in, 0 records out). The list is materialized once
    at the adapter's door now; the docstring names the re-iterable
    contract. (B) the details' command slice crashed on a None
    command (a non-command validator step) — the sibling journal site
    already writes (cmd or "")[:200]; this door matches.

    The blueprint's THIRD leg (ValueError for unmapped relations in
    delta_claim_key) REJECTED: both live call sites (the adapter's
    walk, CausalPolicy.decide) iterate asserted_deltas, which FILTERS
    unmapped relations before delta_claim_key ever runs — the KeyError
    is unreachable, and PREDICATE_FOR_RELATION's own comment blesses
    it as deliberate ('a loud misregistration, exactly right')."""
    from types import SimpleNamespace
    from capybase.causal_validation import Relation
    from capybase.causal_fabric_adapter import (
        adapt_delta_report, delta_claim_key, asserted_deltas,
    )

    d = SimpleNamespace(
        relation=Relation.NEW, candidate_count=1, baseline_count=0,
        fingerprint=_fp("gen", "undeclared 'g'"))

    # Leg A: the generator report observes its evidence (pre-fix: the
    # declare pass exhausted it, 0 records)
    gen = (x for x in [d])
    fab = adapt_delta_report(
        SimpleNamespace(deltas=gen), validator="cargo",
        command="cargo check", candidate_ref=CAND,
        baseline_tree_oid=BASE_OID)
    assert len(fab.records) == 1

    # the list report is byte-identical through the change (control)
    fab_list = adapt_delta_report(
        SimpleNamespace(deltas=[d]), validator="cargo",
        command="cargo check", candidate_ref=CAND,
        baseline_tree_oid=BASE_OID)
    assert len(fab_list.records) == 1

    # Leg B: a None command records instead of crashing; the details
    # slice carries "" (pre-fix: TypeError 'NoneType' not subscriptable)
    fab_none = adapt_delta_report(
        SimpleNamespace(deltas=[d]), validator="cargo", command=None,
        candidate_ref=CAND, baseline_tree_oid=BASE_OID)
    assert len(fab_none.records) == 1
    rec = fab_none.records[0]
    assert rec.raw_details["command"] == ""

    # the rejected leg's reachability rail: unknowns never reach
    # delta_claim_key through any live caller
    unk = SimpleNamespace(
        relation=Relation.UNKNOWN_RELATION, candidate_count=1,
        baseline_count=0, fingerprint=_fp("u", "opaque"))
    assert asserted_deltas(SimpleNamespace(deltas=[unk])) == []
