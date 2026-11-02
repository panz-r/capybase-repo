"""M7 / EF-A (S29-255): the evidence & decision fabric's core types —
the property suite's type-level subset, pinned: order independence,
duplicate resistance, correlation resistance, model safety,
contradiction explicitness, UNKNOWN monotonicity, replay
determinism, and the serialization round trip.
"""

from __future__ import annotations

import random

from capybase.evidence_fabric import (
    CLASS_ADVISORY,
    CLASS_DIRECT_OBSERVATION,
    CLASS_HEURISTIC,
    CLASS_MODEL_PROPOSAL,
    CLASS_PROOF,
    POLARITY_CONTRADICT,
    POLARITY_SUPPORT,
    ClaimState,
    Decision,
    EntityRef,
    EvidenceRecord,
    Fabric,
)


def _ref(kind, sid):
    return EntityRef(kind=kind, stable_id=sid)


def _rec(rid, *, polarity=POLARITY_SUPPORT, cls=CLASS_PROOF,
         group="", producer="test", assertion="observed"):
    return EvidenceRecord(
        id=rid, producer=producer, assertion=assertion,
        polarity=polarity, evidence_class=cls,
        independence_group=group,
        subjects=(_ref("symbol", "foo"),))


def _evolution_fabric():
    """The registration's duckdb example: EVOLVED_TO(foo, bar) with
    five support observations (two of them from ONE compiler run —
    the suggestion and the old-declaration-gone are the same
    witness) and one contradiction (legitimate old-API uses
    remain)."""
    fab = Fabric()
    claim = fab.declare("EVOLVED_TO", _ref("symbol", "foo"),
                        _ref("symbol", "bar"))
    fab.observe(_rec("e1", cls=CLASS_DIRECT_OBSERVATION,
                     group="compiler-run:abc",
                     assertion="compiler suggested 'bar' for 'foo'"),
                claims=[claim])
    fab.observe(_rec("e2", cls=CLASS_DIRECT_OBSERVATION,
                     group="compiler-run:abc",
                     assertion="old declaration of foo is gone"),
                claims=[claim])
    fab.observe(_rec("e3", cls=CLASS_DIRECT_OBSERVATION,
                     group="git-rename:789",
                     assertion="new declaration of bar appeared"),
                claims=[claim])
    fab.observe(_rec("e4", cls=CLASS_HEURISTIC,
                     group="git-rename:789",
                     assertion="7 call sites migrated foo -> bar"),
                claims=[claim])
    fab.observe(_rec("e5", cls=CLASS_ADVISORY, producer="model",
                     group="model-invocation:xyz",
                     assertion="the model reads the migration"),
                claims=[claim])
    fab.observe(_rec("e6", polarity=POLARITY_CONTRADICT,
                     cls=CLASS_DIRECT_OBSERVATION,
                     group="git-analysis:42",
                     assertion="2 legitimate old-API uses remain"),
                claims=[claim])
    return fab, claim


# --- EF1: the key format + the registry --------------------------------

def test_entity_ref_round_trip_and_registry():
    for text in ("change:C17", "candidate:tree:abc",
                 "symbol:DatabaseManager::GetDefaultDatabase",
                 "diagnostic:D22"):
        assert EntityRef.parse(text).text == text
    assert EntityRef.parse("not-a-key") is None
    assert EntityRef.parse("alien:x") is None      # not registered
    assert EntityRef.parse("change:") is None
    try:
        EntityRef(kind="alien", stable_id="x")
        raise AssertionError("unknown kind must raise")
    except ValueError:
        pass
    # order + hashing: refs sort and dedupe as keys
    refs = {_ref("change", "C2"), _ref("change", "C1"),
            _ref("change", "C1")}
    assert sorted(r.text for r in refs) == \
        ["change:C1", "change:C2"]


# --- EF3/EF11: the state table -----------------------------------------

def test_the_duckdb_example_reads_contested():
    """Five support observations (one model advisory among them) and
    one deterministic contradiction: CONTESTED — not silencing the
    contradiction into a confidence number, and not enough for
    deterministic action; excellent model context (the registration
    verbatim)."""
    fab, claim = _evolution_fabric()
    assert fab.claim_state(claim) == ClaimState.CONTESTED
    # correlation resistance: e1+e2 are ONE compiler-run witness, so
    # the support counts THREE witnesses (compiler run, git-rename
    # analysis, model invocation), never five records
    assert fab.witnesses(claim) == ("compiler-run:abc",
                                    "git-rename:789",
                                    "model-invocation:xyz")
    assert fab.witnesses(
        claim, polarity=POLARITY_CONTRADICT) == ("git-analysis:42",)


def test_proof_establishes_and_proof_contradiction_refutes():
    fab, claim = _evolution_fabric()
    fab.observe(_rec("e7", cls=CLASS_PROOF,
                     group="solver:1",
                     assertion="transport solver proved the mapping"),
                claims=[claim])
    # PROOF support vs an OBSERVATION-level contradiction: the floor
    # is a class hierarchy — only same-tier conflicts contest, so the
    # claim ESTABLISHES with the contradiction attached and countable
    # (visible, never silent; a domain policy may tighten — EF6's
    # TransportPolicy demands NO contradictory content evidence of
    # any class, which is the domain layer's call, not the floor's)
    assert fab.claim_state(claim) == ClaimState.ESTABLISHED
    assert fab.witnesses(
        claim, polarity=POLARITY_CONTRADICT) == ("git-analysis:42",)
    other = Fabric()
    c2 = other.declare("MAPS_TO", _ref("region", "R17"),
                       _ref("region", "R82"))
    other.observe(_rec("p1", cls=CLASS_PROOF, group="solver:1"),
                  claims=[c2])
    assert other.claim_state(c2) == ClaimState.ESTABLISHED
    other.observe(_rec("p2", polarity=POLARITY_CONTRADICT,
                       cls=CLASS_PROOF, group="solver:2"),
                  claims=[c2])
    # proof against proof: CONTESTED, never a silent side-pick
    assert other.claim_state(c2) == ClaimState.CONTESTED
    # proof against proof is CONTESTED; drop the support and the
    # lone proof contradiction REFUTES
    other3 = Fabric()
    c3 = other3.declare("MAPS_TO", _ref("region", "R17"),
                        _ref("region", "R82"))
    other3.observe(_rec("p3", polarity=POLARITY_CONTRADICT,
                        cls=CLASS_PROOF, group="solver:2"),
                   claims=[c3])
    assert other3.claim_state(c3) == ClaimState.REFUTED


def test_the_establishing_seam_is_the_ef6_policy_hook():
    """The floor defaults to PROOF; a domain policy may widen the
    establishing classes (DIRECT_OBSERVATION establishing under an
    explicit policy) — the seam EF6 owns, exercised here so the
    substrate does not hard-code one domain's threshold."""
    fab, claim = _evolution_fabric()
    fab2 = Fabric()
    c = fab2.declare("EVOLVED_TO", _ref("symbol", "foo"),
                     _ref("symbol", "bar"))
    fab2.observe(_rec("e1", cls=CLASS_DIRECT_OBSERVATION,
                      group="compiler-run:abc"), claims=[c])
    fab2.observe(_rec("e2", cls=CLASS_DIRECT_OBSERVATION,
                      group="compiler-run:abc"), claims=[c])
    assert fab2.claim_state(c) == ClaimState.UNKNOWN
    assert fab2.claim_state(
        c, establishing=frozenset({CLASS_PROOF,
                                   CLASS_DIRECT_OBSERVATION})) \
        == ClaimState.ESTABLISHED
    assert fab.claim_state(claim) == ClaimState.CONTESTED


# --- the substrate laws -------------------------------------------------

def test_duplicate_evidence_never_strengthens():
    fab = Fabric()
    c = fab.declare("SATISFIED_BY", _ref("patch_obligation", "O14"),
                    _ref("candidate", "tree:abc"))
    fab.observe(_rec("e1", cls=CLASS_PROOF, group="g1"), claims=[c])
    assert fab.claim_state(c) == ClaimState.ESTABLISHED
    # the SAME id re-observed — even with opposite content — is a
    # no-op: the first observation stands (replay is not evidence)
    fab.observe(_rec("e1", polarity=POLARITY_CONTRADICT,
                     cls=CLASS_PROOF, group="g2"), claims=[c])
    assert fab.claim_state(c) == ClaimState.ESTABLISHED
    assert len(fab.records) == 1


def test_model_proposals_never_establish_or_refute():
    """EF7's law, structural: a hundred model proposals in a hundred
    distinct groups leave the claim UNKNOWN; a model contradiction
    never refutes a proof-established claim."""
    fab = Fabric()
    c = fab.declare("APPLICABLE", _ref("repair_plan", "P9"),
                    _ref("candidate", "tree:abc"))
    for i in range(100):
        fab.observe(_rec(f"m{i}", cls=CLASS_MODEL_PROPOSAL,
                         group=f"model-invocation:{i}",
                         producer="model"), claims=[c])
    assert fab.claim_state(c) == ClaimState.UNKNOWN
    assert len(fab.witnesses(c)) == 100    # context, honestly counted
    fab.observe(_rec("p1", cls=CLASS_PROOF, group="verify:1"),
                claims=[c])
    assert fab.claim_state(c) == ClaimState.ESTABLISHED
    fab.observe(_rec("m- contra", polarity=POLARITY_CONTRADICT,
                     cls=CLASS_MODEL_PROPOSAL, group="model:x",
                     producer="model"), claims=[c])
    assert fab.claim_state(c) == ClaimState.ESTABLISHED
    # ...and a model contradiction with NO deterministic support is
    # UNKNOWN, not REFUTED (absence never flips polarity)
    fab2 = Fabric()
    c2 = fab2.declare("APPLICABLE", _ref("repair_plan", "P9"),
                      _ref("candidate", "tree:def"))
    fab2.observe(_rec("m2", polarity=POLARITY_CONTRADICT,
                      cls=CLASS_MODEL_PROPOSAL, group="model:y",
                      producer="model"), claims=[c2])
    assert fab2.claim_state(c2) == ClaimState.UNKNOWN


def test_order_independence_and_replay_determinism():
    records = [
        _rec("a", cls=CLASS_PROOF, group="g1"),
        _rec("b", cls=CLASS_MODEL_PROPOSAL, group="g2",
             producer="model"),
        _rec("c", polarity=POLARITY_CONTRADICT,
             cls=CLASS_PROOF, group="g3"),
        _rec("d", cls=CLASS_DIRECT_OBSERVATION, group="g3"),
    ]
    states = set()
    serials = set()
    for seed in range(20):
        shuffled = list(records)
        random.Random(seed).shuffle(shuffled)
        fab = Fabric()
        c = fab.declare("MAPS_TO", _ref("region", "R1"),
                        _ref("region", "R2"))
        for r in shuffled:
            fab.observe(r, claims=[c])
        states.add(fab.claim_state(c))
        serials.add(str(fab.to_dict()))
    # proof vs proof: CONTESTED in every order — producer order
    # never decides
    assert states == {ClaimState.CONTESTED}
    assert len(serials) == 1     # byte-identical fabric, any order


def test_irrelevant_evidence_never_changes_a_decision():
    fab = Fabric()
    c1 = fab.declare("MAPS_TO", _ref("region", "R1"),
                     _ref("region", "R2"))
    c2 = fab.declare("MAPS_TO", _ref("region", "R3"),
                     _ref("region", "R4"))
    fab.observe(_rec("x1", polarity=POLARITY_CONTRADICT,
                     cls=CLASS_PROOF, group="g9"), claims=[c2])
    assert fab.claim_state(c1) == ClaimState.UNKNOWN
    assert fab.evidence_for(c1) == ()
    assert fab.claim_state(c2) == ClaimState.REFUTED


def test_unknown_monotone_under_non_establishing_support():
    fab = Fabric()
    c = fab.declare("INTRODUCED_REGRESSION",
                    _ref("candidate", "tree:abc"),
                    _ref("diagnostic_family", "F2"))
    fab.observe(_rec("h1", cls=CLASS_HEURISTIC, group="g1"),
                claims=[c])
    assert fab.claim_state(c) == ClaimState.UNKNOWN
    fab.observe(_rec("a1", cls=CLASS_ADVISORY, group="g2"),
                claims=[c])
    assert fab.claim_state(c) == ClaimState.UNKNOWN
    # only establishing evidence upgrades — and one is enough
    fab.observe(_rec("p1", cls=CLASS_PROOF, group="g3"), claims=[c])
    assert fab.claim_state(c) == ClaimState.ESTABLISHED


# --- EF8: the decision trace -------------------------------------------

def test_decision_trace_round_trip():
    d = Decision(
        result="PATCH_MAP_TRANSPORT_ALLOWED",
        policy_name="TransportPolicy", policy_version="4",
        input_claims=(("MAPS_TO", "region:R17", "region:R82"),),
        evidence_ids=("e17", "e22", "e31"),
        rule_path="transport/v4:proof+preimage")
    d2 = Decision.from_dict(d.to_dict())
    assert d2 == d
    assert Decision.from_dict({"result": "x"}) is None


# --- persistence --------------------------------------------------------

def test_save_load_round_trip_and_tolerance(tmp_path):
    fab, claim = _evolution_fabric()
    path = tmp_path / "fab" / "evidence.json"
    fab.save(path)
    loaded = Fabric.load(path)
    assert loaded.claim_state(claim) == ClaimState.CONTESTED
    assert loaded.witnesses(claim) == fab.witnesses(claim)
    assert str(loaded.to_dict()) == str(fab.to_dict())
    # tolerance: corrupt json, wrong-shaped records, and unknown
    # attachments all skip — an audit must never crash over the
    # corpus it reads
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    assert Fabric.load(bad).records == ()
    d = fab.to_dict()
    d["records"].append({"id": 42, "producer": None})
    # RR18-14: attachments are the structured list; an alien claim
    # triple and unknown evidence ids all skip (the legacy dict's
    # 'alien|x|y' shape rides the legacy-format leg below)
    d["attachments"].append(
        {"claim": ["alien", "x", "y"], "evidence_ids": ["nope", "e1"]})
    fab2 = Fabric.from_dict(d)
    assert len(fab2.records) == 6
    assert fab2.claim_state(claim) == ClaimState.CONTESTED


def test_rr21_54_save_is_atomic_and_loss_is_never_silent(tmp_path,
                                                         monkeypatch,
                                                         caplog):
    """RR21-54 (both legs fail pre-fix). Save is atomic (tmp +
    os.replace): a save that dies at the rename leaves the PREVIOUS
    fabric intact — pre-fix the direct write_text had already
    overwritten the target, so the accumulated records were gone.
    Load keeps the tolerant empty (the pinned law above: an audit
    never crashes over the corpus it reads) but says the loss out
    loud — pre-fix the empty came back with zero visibility."""
    import logging
    import os

    a = Fabric()
    a.declare("PREDICATE_OLD", "change:OLD", "change:OLD2")
    path = tmp_path / "fabric.json"
    a.save(path)
    old_text = path.read_text(encoding="utf-8")

    # a save that dies AT the rename: the target keeps the old state
    def boom(src, dst):
        raise OSError("replace failed")
    monkeypatch.setattr(os, "replace", boom)
    b = Fabric()
    b.declare("PREDICATE_NEW", "change:NEW", "change:NEW2")
    try:
        b.save(path)
        raise AssertionError("save must propagate the failed rename")
    except OSError:
        pass
    assert path.read_text(encoding="utf-8") == old_text
    monkeypatch.undo()
    # the dead save's tmp may litter; the target state is the law

    # no tmp litter after a clean save; roundtrip intact
    assert "PREDICATE_NEW" not in path.read_text(encoding="utf-8")
    c = Fabric()
    c.declare("PREDICATE_NEW", "change:NEW", "change:NEW2")
    c.save(path)
    assert not list(tmp_path.glob("*.tmp"))
    assert Fabric.load(path).claims

    # corrupt file: honest empty, but never silent
    path.write_text('{"records": [{"id": "e1"', encoding="utf-8")
    with caplog.at_level(logging.WARNING,
                         logger="capybase.fabric"):
        loaded = Fabric.load(path)
    assert loaded.records == ()
    assert "unreadable fabric" in caplog.text


def test_observe_requires_a_declared_claim():
    fab = Fabric()
    try:
        fab.observe(_rec("e1"), claims=[("NOPE", "change:C1",
                                         "change:C2")])
        raise AssertionError("undeclared claim must raise")
    except KeyError:
        pass


def test_unattributed_records_are_one_witness():
    """The conservative floor: records without an independence group
    share ONE witness bucket — under-counting can only fail to
    establish, never inflate; and naming groups is the producer's
    way to claim true independence."""
    fab = Fabric()
    c = fab.declare("EVOLVED_TO", _ref("symbol", "foo"),
                    _ref("symbol", "bar"))
    for i in range(5):
        fab.observe(_rec(f"u{i}", cls=CLASS_HEURISTIC),
                    claims=[c])
    assert fab.witnesses(c) == ("(unattributed)",)
    fab.observe(_rec("g1", cls=CLASS_HEURISTIC, group="git:1"),
                claims=[c])
    assert fab.witnesses(c) == ("(unattributed)", "git:1")


# --- the review's pins (S29-313n) ---------------------------------------

def test_wrong_shaped_raw_details_skips_the_record():
    """The tolerance doctrine covers structure, not just syntax: a
    list-of-pairs raw_details must NOT be silently laundered into a
    dict by dict(...) — the record is malformed and skips."""
    good = {"id": "e1", "producer": "p", "assertion": "a",
            "polarity": "SUPPORT", "evidence_class": "PROOF",
            "raw_details": {"k": "v"}}
    assert EvidenceRecord.from_dict(good).raw_details == {"k": "v"}
    launder = dict(good, id="e2", raw_details=[("k", "v")])
    assert EvidenceRecord.from_dict(launder) is None
    missing = dict(good, id="e3")
    del missing["raw_details"]
    assert EvidenceRecord.from_dict(missing).raw_details == {}


def test_the_empty_id_message_names_the_problem():
    """The error must blame the empty stable_id, not the kind (the
    review caught the mislabeled message and its dead clause)."""
    try:
        EntityRef(kind="commit", stable_id="")
        raise AssertionError("empty stable_id must raise")
    except ValueError as exc:
        assert "stable_id" in str(exc)
        assert "kind" not in str(exc).split("(")[0]


def test_unattributed_group_is_the_named_constant():
    from capybase.evidence_fabric import UNATTRIBUTED_GROUP
    fab = Fabric()
    c = fab.declare("MAPS_TO", _ref("region", "R9"),
                    _ref("region", "R10"))
    fab.observe(_rec("u1"), claims=[c])
    assert fab.witnesses(c) == (UNATTRIBUTED_GROUP,)


def test_reads_tolerant_writes_loud():
    """The deliberate asymmetry: an undeclared claim's state reads
    UNKNOWN (a partial fabric must never crash an audit), while
    attaching evidence to an undeclared claim raises (a silent
    no-op attachment is a lost observation)."""
    fab = Fabric()
    assert fab.claim_state(("NOPE", "change:C1", "change:C2")) \
        == ClaimState.UNKNOWN
    assert fab.evidence_for(("NOPE", "change:C1", "change:C2")) == ()
    assert fab.witnesses(("NOPE", "change:C1", "change:C2")) == ()


# --- EF-C (S29-255): the journal event representation ------------------

def _journaled_evolution():
    """The duckdb fixture with a recorder capturing every act — the
    adapter's wiring (journal.emit in a closure)."""
    events: list[tuple[str, dict]] = []
    fab = Fabric(recorder=lambda et, p: events.append((et, p)))
    claim = fab.declare("EVOLVED_TO", _ref("symbol", "foo"),
                        _ref("symbol", "bar"))
    fab.observe(_rec("e1", cls=CLASS_DIRECT_OBSERVATION,
                     group="compiler-run:abc"), claims=[claim])
    fab.observe(_rec("e6", polarity=POLARITY_CONTRADICT,
                     cls=CLASS_DIRECT_OBSERVATION,
                     group="git-analysis:42"), claims=[claim])
    fab.observe(_rec("e5", cls=CLASS_ADVISORY, producer="model",
                     group="model-invocation:xyz"), claims=[])
    return fab, claim, events


def test_the_round_trip_events_to_fabric():
    fab, claim, events = _journaled_evolution()
    kinds = [e for e, _p in events]
    assert kinds == ["claim_created", "evidence_observed",
                     "evidence_observed", "evidence_observed"]
    rebuilt = Fabric.from_events(events)
    assert rebuilt.claim_state(claim) == fab.claim_state(claim)
    assert rebuilt.witnesses(claim) == fab.witnesses(claim)
    assert str(rebuilt.to_dict()) == str(fab.to_dict())
    # the attachment payloads carry claim KEYS, all-or-nothing
    assert events[1][1]["claims"] == [["EVOLVED_TO",
                                       "symbol:foo", "symbol:bar"]]
    assert events[3][1]["claims"] == []    # unattached context rides


def test_the_journal_file_round_trip(tmp_path):
    """Real journal LINES (the JournalEvent wrapper shape: seq,
    timestamp, session_id, event_type, payload) rebuild the fabric —
    EF9's substrate: replay from the journal alone."""
    import json as _json

    _fab, claim, events = _journaled_evolution()
    journal = tmp_path / "journal.jsonl"
    lines = []
    for i, (et, payload) in enumerate(events):
        lines.append(_json.dumps({
            "seq": i + 1, "timestamp": "2026-10-07T00:00:00",
            "session_id": "s1", "event_type": et,
            "payload": payload}))
    # non-fabric events interleave — the fabric reads only its own
    lines.insert(1, _json.dumps({
        "seq": 99, "timestamp": "2026-10-07T00:00:00",
        "session_id": "s1", "event_type": "step_started",
        "payload": {"step": 0}}))
    lines.append("corrupt line, skipped")
    journal.write_text("\n".join(lines) + "\n", encoding="utf-8")
    rebuilt = Fabric.from_journal(journal)
    assert rebuilt.claim_state(claim) == ClaimState.CONTESTED
    assert rebuilt.witnesses(claim) == ("compiler-run:abc",)
    assert rebuilt.witnesses(
        claim, polarity=POLARITY_CONTRADICT) == ("git-analysis:42",)
    assert len(rebuilt.records) == 3    # e5 rides unattached


def test_replaying_the_stream_twice_is_the_duplicate_law():
    _fab, _claim, events = _journaled_evolution()
    once = Fabric.from_events(events)
    twice = Fabric.from_events(events + events)
    assert str(once.to_dict()) == str(twice.to_dict())


def test_redeclaration_journals_nothing():
    events: list[tuple[str, dict]] = []
    fab = Fabric(recorder=lambda et, p: events.append((et, p)))
    c = fab.declare("MAPS_TO", _ref("region", "R1"),
                    _ref("region", "R2"))
    fab.declare("MAPS_TO", _ref("region", "R1"), _ref("region", "R2"))
    assert len(events) == 1    # only the FIRST declaration journals
    assert c.key in [tuple(events[0][1]["claim"])]


def test_the_lost_claim_created_line_skips_whole():
    """Tolerance at the reader: an evidence_observed whose claim was
    never declared (the claim_created line lost) skips WHOLE — a
    contextless record is not evidence; the unattached ones still
    ride."""
    _fab, _claim, events = _journaled_evolution()
    orphan = ("evidence_observed", {
        "record": _rec("e9", cls=CLASS_PROOF, group="g").to_dict(),
        "claims": [["EVOLVED_TO", "symbol:nope", "symbol:nada"]]})
    rebuilt = Fabric.from_events(events + [orphan])
    assert len(rebuilt.records) == 3    # e9 skipped whole
    assert rebuilt.claim(("EVOLVED_TO", "symbol:nope",
                          "symbol:nada")) is None
    # and a wrong-shaped claim list also skips whole
    bad = ("evidence_observed", {
        "record": _rec("e10", cls=CLASS_PROOF).to_dict(),
        "claims": [["ONLY_TWO"]]})
    rebuilt2 = Fabric.from_events(events + [bad])
    assert len(rebuilt2.records) == 3


def test_emit_decision_rides_the_recorder():
    from capybase.evidence_fabric import emit_decision
    events: list[tuple[str, dict]] = []
    emit_decision(lambda et, p: events.append((et, p)), Decision(
        result="TRANSPORT_ALLOWED", policy_name="TransportPolicy",
        policy_version="4",
        input_claims=(("MAPS_TO", "region:R17", "region:R82"),),
        evidence_ids=("e17",), rule_path="transport/v4:proof"))
    assert len(events) == 1
    et, payload = events[0]
    assert et == "decision_made"
    assert Decision.from_dict(payload).result == "TRANSPORT_ALLOWED"
    # a None recorder is a no-op (the adapter may be absent)
    emit_decision(None, Decision(
        result="x", policy_name="p", policy_version="1",
        input_claims=(), evidence_ids=(), rule_path="r"))


# --- the EF-C review's pins (S29-313r) ----------------------------------

def test_the_vocabulary_is_exactly_three():
    """FABRIC_EVENT_TYPES is the named registry — pinned so adding
    an event type stays a deliberate registration (the ENTITY_KINDS
    doctrine), and so the census/other journal consumers can filter
    on it."""
    from capybase.evidence_fabric import FABRIC_EVENT_TYPES
    assert FABRIC_EVENT_TYPES == frozenset({
        "claim_created", "evidence_observed", "decision_made"})


def test_an_unparseable_claim_created_skips():
    """The tolerance family's missing member: a triple whose refs do
    not parse (a corrupt but well-shaped line) skips — no crash, no
    phantom claim."""
    _fab, claim, events = _journaled_evolution()
    broken = ("claim_created",
              {"claim": ["MAPS_TO", "not-a-ref", "region:R2"]})
    rebuilt = Fabric.from_events(events + [broken])
    assert rebuilt.claim(("MAPS_TO", "not-a-ref",
                          "region:R2")) is None
    assert rebuilt.claim_state(claim) == ClaimState.CONTESTED


def test_decisions_are_audit_trail_not_fabric_state():
    """decision_made events ride the journal but from_events IGNORES
    them — the decision derives from the evidence, and rehydrating
    it would be summary state (EF14's law). The pin guards the
    boundary so a future change cannot quietly 'help'."""
    from capybase.evidence_fabric import emit_decision
    _fab, claim, events = _journaled_evolution()
    decision_events: list[tuple[str, dict]] = []
    emit_decision(lambda et, p: decision_events.append((et, p)),
                  Decision(result="CONTEXT_ONLY",
                           policy_name="EvolutionPolicy",
                           policy_version="1",
                           input_claims=(("EVOLVED_TO",
                                          "symbol:foo",
                                          "symbol:bar"),),
                           evidence_ids=("e1",), rule_path="evo/v1"))
    without = Fabric.from_events(events)
    with_ = Fabric.from_events(events + decision_events)
    assert str(without.to_dict()) == str(with_.to_dict())
    assert with_.claim_state(claim) == ClaimState.CONTESTED


def test_s31_d5_store_round_trip(tmp_path):
    """D5 (M15-8's registered follow-up): the store path — a fabric
    saved to disk loads back identical (records + claims); the journal
    replay equivalence is from_journal's own contract."""
    from capybase.evidence_fabric import EntityRef, EvidenceRecord, Fabric

    fab = Fabric()
    fab.declare("MOVED_TO", "symbol:Foo", "symbol:Foo2")
    rec = EvidenceRecord(
        id="r1", producer="scan", producer_version="1",
        subjects=[EntityRef("symbol", "Foo")], assertion="moved",
        polarity="SUPPORT", evidence_class="DIRECT_OBSERVATION",
        independence_group="scan", source_fingerprint="",
        scope=[], raw_details={})
    fab.observe(rec, claims=[("MOVED_TO", "symbol:Foo", "symbol:Foo2")])
    p = tmp_path / "fabric.json"
    fab.save(str(p))
    back = Fabric.load(str(p))
    assert len(back.records) == len(fab.records) == 1
    assert len(back.claims) == len(fab.claims) == 1
    assert back.records[0].assertion == "moved"  # the tuple view


def test_rr18_14_pipe_bearing_claims_roundtrip():
    """RR18-14 (fails pre-fix): attachment keys were pipe-joined
    strings, but subject/obj TEXTS carry pipes in modern syntax
    (int | str unions, Rust |x| closures) — the split('|', 2)
    re-parse mis-split those keys and SILENTLY dropped the
    attachments on load: the claim reloaded with zero evidence and
    ESTABLISHED read UNKNOWN. The canonical form is the structured
    triple list; the legacy pipe-joined dict still loads
    (migration; pipe-free keys parse identically)."""
    import json
    from capybase.evidence_fabric import EntityRef, Fabric
    fab = Fabric()
    claim = fab.declare(
        "SATISFIED_BY",
        EntityRef("symbol", "parse_value(int | str)"),
        EntityRef("candidate", "c1"))
    fab.observe(_rec("w1"), claims=[claim])
    rt = Fabric.from_dict(json.loads(json.dumps(fab.to_dict())))
    key = claim.key
    assert sorted(rt._attachments.get(key, ())) == ["w1"]  # pre: []
    # the legacy pipe-joined dict (pipe-FREE key) still loads
    plain = Fabric()
    pc = plain.declare("SATISFIED_BY", EntityRef("symbol", "plain"),
                       EntityRef("candidate", "c1"))
    plain.observe(_rec("w9"), claims=[pc])
    pd = plain.to_dict()
    legacy = {"records": pd["records"], "claims": pd["claims"],
              "attachments": {"|".join(pc.key): ["w9"]}}
    lrt = Fabric.from_dict(legacy)
    assert sorted(lrt._attachments.get(pc.key, ())) == ["w9"]


def test_rr24_24_claim_keys_roundtrip_without_exploding():
    """RR24-24 (fails pre-fix on the string-key leg; the PRODUCTION
    leg calibrated): the roundtrip was list(k)/tuple(k) — symmetric
    for the real (P, S, O) string-triple keys, but a plain-string
    claim key EXPLODED into its characters (probe pre-fix:
    'claim_id_123' serialized as ['c','l','a',...] and reloaded as a
    character tuple), and the field's wrong annotation
    (tuple[str, ...]) invited exactly that shape. THE CALIBRATION:
    every live producer (unit_claim_key, plan_claim_keys) emits
    triples, so the production roundtrip was already correct —
    frozen as the first leg. The roundtrip is now shape-tolerant
    (triples as lists, strings as strings, both sides) and the
    annotation tells the truth."""
    from capybase.evidence_fabric import Decision
    # leg 1, the production law (green both sides): the (P, S, O)
    # triple roundtrips exactly
    k = ("ACCEPTABLE", "unit:u1", "candidate:text:abc")
    d = Decision(result="OK", policy_name="p", policy_version="1",
                 input_claims=(k,), evidence_ids=("e1",),
                 rule_path="r")
    r = Decision.from_dict(d.to_dict())
    assert r is not None and r.input_claims == (k,)
    assert r.evidence_ids == ("e1",)
    # leg 2, the report's victim (fails pre-fix): string keys stay
    # strings end to end
    d2 = Decision(result="OK", policy_name="p", policy_version="1",
                  input_claims=("claim_id_123", "other"),
                  evidence_ids=(), rule_path="")
    payload = d2.to_dict()
    assert payload["input_claims"] == ["claim_id_123", "other"]
    r2 = Decision.from_dict(payload)
    assert r2.input_claims == ("claim_id_123", "other")
