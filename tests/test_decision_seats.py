"""S30-DECISION-SEATS: the two polars-0015 seats.

Seat B (the conflict-shape gate): when a HARD-validated candidate's
risk rejection is exclusively the three preservation heuristics, ONE
choice question classifies the block's shape; MUTUAL_REWRITE /
ONE_SIDE_UNCHANGED demote the heuristics to advisories for the unit
(the lane-pick a both-rewrite admits is the expected resolution, not
data loss). Seat A (the cap-boundary select): at the s28-145
advisory-only boundary, ONE ranking question over the unit's
hard-validated candidates selects the strongest resolution instead of
whatever survived the budget's end.

THE LAW (both): decisions are evidence, never authority — the accept
stack keeps every authority; every fail-open shape leaves the
pre-seat behavior byte-identical. These pin the builders' information
contract, the routing tables, the latches, and the fail-open paths.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from capybase.conflict_model import RiskDecision
from capybase.decision_seats import (
    CANDIDATE_CAP,
    PRESERVATION_HEURISTICS,
    SHAPE_SOFTENS_PRESERVATION,
    ValidatedCandidateRecord,
    boundary_margin_ok,
    build_boundary_select_question,
    build_conflict_shape_question,
    measure_conflict_shape,
    offerable_candidates,
)
from capybase.decisions import (
    DecisionAnswer,
    DecisionOutcome,
    VERDICT_INSUFFICIENT_EVIDENCE,
)
from capybase.orchestrator import Orchestrator


# ---------------------------------------------------------------------------
# fixtures (the polars-0015 shapes as the load-bearing fixtures; the text
# is synthetic — only the shape is the case's)
# ---------------------------------------------------------------------------

BASE_FN = "\n".join(
    ["fn scan_cells(grid: &Table) {",
     "    let mut h = 0;"] +
    [f"    h = combine(h, {i});" for i in range(3)] +
    ["    h", "}"])
CURRENT_FN = "\n".join(
    ["fn scan_cells(grid: &Table) {",
     "    let n_chunks = chunks.len();"] +
    [f"    unsafe {{ step_{i}(n_chunks); }}" for i in range(30)] +
    ["    av", "}"])
REPLAYED_FN = "\n".join([
    "fn scan_cells(grid: &Table) {",
    "    let span = grid.width();",
    "    let mut total = grid.height();",
    "    total += span;",
    "    report(total)",
    "}",
])


@dataclass
class _Side:
    text: str = ""


@dataclass
class _Unit:
    path: str = "polars/polars-core/src/vector_hasher.rs"
    unit_id: str = "polars/polars-core/src/vector_hasher.rs:1:0"
    unit_kind: str = "text_marker_block"
    base: _Side = field(default_factory=lambda: _Side(BASE_FN))
    current: _Side = field(default_factory=lambda: _Side(CURRENT_FN))
    replayed: _Side = field(default_factory=lambda: _Side(REPLAYED_FN))
    refined_sides: object = None


@dataclass
class _Warn:
    validator: str = ""


@dataclass
class _Validation:
    passed: bool = True
    warnings: tuple = ()


@dataclass
class _Cand:
    resolved_text: str = ""
    provenance: str = "plain_llm"
    candidate_id: str = "c0"


class _Journal:
    def __init__(self) -> None:
        self.events: list = []

    def emit(self, name, payload, **kw):
        self.events.append((name, payload))


class _Client:
    """The stubbed chokepoint: one canned outcome per ask."""

    def __init__(self, outcome) -> None:
        self.outcome = outcome
        self.asks: list = []

    def ask(self, question, *, unit_key="session"):
        self.asks.append((question, unit_key))
        return self.outcome


def _outcome(choice=None, *, ok=True, error=None, probabilities=None):
    return DecisionOutcome(
        ok=ok, error=error,
        answer=(DecisionAnswer(choice=choice,
                               probabilities=probabilities)
                if choice or probabilities else None))


class _FakeOrch:
    """The minimum self the seats touch (unbound-method driving)."""
    step = 1

    def __init__(self, *, shape_flag=True, boundary_flag=True):
        from capybase.config import Config
        self.config = Config()
        self.journal = _Journal()
        self.git = type("G", (), {"repo": Path(_ISOLATED_REPO)})()

    _seats_client = Orchestrator.__dict__["_seats_client"]
    _seat_a_skip_journal = Orchestrator.__dict__["_seat_a_skip_journal"]
    _cap_boundary_select = Orchestrator.__dict__["_cap_boundary_select"]


def _fake_with_client(outcome, **kw):
    fake = _FakeOrch(**kw)
    fake._decision_client = _Client(outcome)
    return fake, fake._decision_client


# ---------------------------------------------------------------------------
# the builders' information contract
# ---------------------------------------------------------------------------

def test_shape_question_vocabulary_and_state():
    q = build_conflict_shape_question(
        path="f.rs", base_text=BASE_FN, current_text=CURRENT_FN,
        replayed_text=REPLAYED_FN)
    assert "MUTUAL_REWRITE" in q.options
    assert VERDICT_INSUFFICIENT_EVIDENCE in q.options
    assert q.allow_none is True
    # descriptions are identity-only: every shape option describes the
    # structural relationship, none mentions consequences — RR57-39:
    # the loop was VACUOUS on an empty mapping; the contract carries
    # only with descriptions to check
    assert q.criteria_descriptions, (
        "the fixture must carry criteria descriptions")
    for key, desc in q.criteria_descriptions.items():
        low = desc.lower()
        assert "accept" not in low and "retry" not in low
    # the state carries the three versions verbatim (bounded)
    joined = "\n".join(q.context)
    assert "scan_cells" in joined
    assert "let mut total = grid.height();" in joined


def test_boundary_question_offers_all_records_with_identity_descriptions():
    recs = [
        ValidatedCandidateRecord(
            cand=_Cand(REPLAYED_FN, "plain_llm", "first"),
            validation=_Validation(), warning_names=(),
            attempt=0),
        ValidatedCandidateRecord(
            cand=_Cand(CURRENT_FN, "plain_llm", "second"),
            validation=_Validation(),
            warning_names=("both_sides_represented",),
            attempt=1),
    ]
    q, key_map = build_boundary_select_question(
        path="f.rs", base_text=BASE_FN, current_text=CURRENT_FN,
        replayed_text=REPLAYED_FN, offered=recs)
    assert set(key_map) == {"CANDIDATE_A", "CANDIDATE_B"}
    assert key_map["CANDIDATE_A"].candidate_id == "first"
    joined = "\n".join(q.context)
    assert "let mut total = grid.height();" in joined
    # identity descriptions: attempt order, size, provenance, advisories
    d = q.criteria_descriptions["CANDIDATE_B"]
    assert "attempt 2" in d and "both_sides_represented" in d


def test_boundary_descriptions_keep_the_flags_separator():
    """(fails pre-fix): the option description sliced the "; " off the
    flags suffix and glued what remained onto the provenance — every
    description read 'via plain_llmadvisory notes: ...' (or 'via
    plain_llmno advisory notes'). The context line appends the flags
    whole; the description must keep the same separator."""
    recs = [
        ValidatedCandidateRecord(
            cand=_Cand(REPLAYED_FN, "plain_llm", "first"),
            validation=_Validation(), warning_names=(),
            attempt=0),
        ValidatedCandidateRecord(
            cand=_Cand(CURRENT_FN, "plain_llm", "second"),
            validation=_Validation(),
            warning_names=("both_sides_represented",),
            attempt=1),
    ]
    q, _ = build_boundary_select_question(
        path="f.rs", base_text=BASE_FN, current_text=CURRENT_FN,
        replayed_text=REPLAYED_FN, offered=recs)
    a = q.criteria_descriptions["CANDIDATE_A"]
    b = q.criteria_descriptions["CANDIDATE_B"]
    assert "via plain_llm; no advisory notes" in a
    assert "via plain_llm; advisory notes: both_sides_represented" in b


def test_digest_bounds_the_versions():
    big = "x" * 50 + "\n" * 200
    q = build_conflict_shape_question(
        path="f.rs", base_text=big, current_text=big, replayed_text=big)
    for item in q.context:
        assert len(item) < 2400


def test_offerable_dedup_cap_and_survivor_inclusion():
    def rec(text, i):
        return ValidatedCandidateRecord(
            cand=_Cand(text, "plain_llm", f"c{i}"),
            validation=_Validation(), attempt=i)
    # content-dedup keeps first production order
    out = offerable_candidates(
        [rec("A", 0), rec("A", 1), rec("B", 2)], survivor=_Cand("A"))
    assert [r.attempt for r in out] == [0, 2]
    # the cap cuts extras but ALWAYS keeps the survivor
    many = [rec(t, i) for i, t in enumerate(
        ["a", "b", "c", "d", "e"])]
    out = offerable_candidates(many, survivor=_Cand("e"))
    assert len(out) == CANDIDATE_CAP
    assert out[-1].attempt == 4          # the survivor took the last slot
    # ...and when the survivor is inside the cap, order is untouched
    out2 = offerable_candidates(many, survivor=_Cand("c"))
    assert [r.attempt for r in out2] == [0, 1, 2, 3]


def test_margin_guard_abstains_only():
    assert boundary_margin_ok(None) is True
    assert boundary_margin_ok({"A": 0.6, "B": 0.4}) is True
    assert boundary_margin_ok({"A": 0.52, "B": 0.48}) is False


def test_margin_guard_certifies_the_choice_not_the_leader():
    """RR-N-63: with the choice measured, the CHOSEN key must hold the
    top — the leader's margin may never certify a trailing choice (the
    old guard swapped to CANDIDATE_B on CANDIDATE_A's 0.40 lead)."""
    probs = {"CANDIDATE_A": 0.65, "CANDIDATE_B": 0.25,
             "NONE_OF_THE_ABOVE": 0.10}
    # the victim: the chosen option trails the reported argmax
    assert boundary_margin_ok(probs, chosen_key="CANDIDATE_B") is False
    # the choice holding the top with the same margin: passes
    assert boundary_margin_ok(probs, chosen_key="CANDIDATE_A") is True
    # the margin still applies to the chosen top itself
    assert boundary_margin_ok({"A": 0.52, "B": 0.48},
                              chosen_key="A") is False
    # an UNMEASURED choice (no entry) is the None-contract's state:
    # confidence can only abstain, and unmeasured confidence cannot
    assert boundary_margin_ok(probs, chosen_key="CANDIDATE_Z") is True


# ---------------------------------------------------------------------------
# Seat B routing (THE LAW: the gate may only demote the three soft
# heuristics — everything else keeps risk.decide's decision exactly)
# ---------------------------------------------------------------------------

def _soft_validation(*names):
    return _Validation(passed=True,
                       warnings=tuple(_Warn(n) for n in names))


def test_seatb_mutual_rewrite_softens_to_accept():
    fake, client = _fake_with_client(_outcome("MUTUAL_REWRITE"))
    decision = RiskDecision(action="retry", reasons=["dropped a side"])
    out = Orchestrator._conflict_shape_gate(
        fake, _Unit(), _soft_validation("both_sides_represented",
                                        "intent_coverage"), decision)
    assert out is not None and out.action == "accept"
    assert "MUTUAL_REWRITE" in out.reasons[0]
    assert len(client.asks) == 1
    assert fake.journal.events[0][0] == "conflict_shape_decision"
    assert fake.journal.events[0][1]["softened"] is True



def test_seatb_non_softening_shape_keeps_decision_and_journals():
    fake, client = _fake_with_client(_outcome("DISJOINT_ADDITIONS"))
    out = Orchestrator._conflict_shape_gate(
        fake, _Unit(), _soft_validation("intent_coverage"),
        RiskDecision(action="retry"))
    assert out is None
    ev = fake.journal.events[-1]
    assert ev[0] == "conflict_shape_decision"
    assert ev[1]["softened"] is False
    assert ev[1]["shape"] == "DISJOINT_ADDITIONS"


def test_seatb_error_fails_open_and_answer_is_cached():
    fake, client = _fake_with_client(_outcome(None, ok=False,
                                              error="transport_fault"))
    unit = _Unit()
    v = _soft_validation("both_sides_represented")
    assert Orchestrator._conflict_shape_gate(
        fake, unit, v, RiskDecision(action="retry")) is None
    # the fail-open shape is latched: a later ask never goes to the wire
    client2 = _Client(_outcome("MUTUAL_REWRITE"))
    fake._decision_client = client2
    assert Orchestrator._conflict_shape_gate(
        fake, unit, v, RiskDecision(action="retry")) is None
    assert client2.asks == []


def test_seatb_cached_softening_skips_the_wire_on_rejection_two():
    fake, client = _fake_with_client(_outcome("MUTUAL_REWRITE"))
    unit = _Unit()
    v = _soft_validation("preservation_heuristic")
    first = Orchestrator._conflict_shape_gate(
        fake, unit, v, RiskDecision(action="retry"))
    assert first.action == "accept"
    second = Orchestrator._conflict_shape_gate(
        fake, unit, v, RiskDecision(action="escalate"))
    assert second.action == "accept"      # cached, zero new asks
    assert len(client.asks) == 1


# ---------------------------------------------------------------------------
# RR-N-62: the gate measures the LOCALIZED hunk base, never the whole
# Stage-1 file blob the extractor shares across every marker unit
# ---------------------------------------------------------------------------

_FILE_BASE = "\n".join(f"file line {i}" for i in range(120))
_KEPT_HUNK = "\n".join(
    ["fn work(x: &Frame) {"]
    + [f"    step_{i}(x);" for i in range(10)] + ["}"])


def test_seatb_rr_n62_measures_the_localized_hunk_not_the_file():
    """THE regression shape: a kept-base hunk inside a large file.
    The OLD wiring measured retention against the whole file — every
    hunk collapses to ≤ hunk/file and the band deterministically fired
    MUTUAL_REWRITE, force-accepting soft-rejected candidates."""
    cur = _KEPT_HUNK.replace("step_3(x);", "step_three(x);")
    rep = _KEPT_HUNK.replace("step_4(x);", "step_four(x);")
    unit = _Unit(base=_Side(_FILE_BASE), current=_Side(cur),
                 replayed=_Side(rep), refined_sides=(cur, _KEPT_HUNK, rep))
    # the counterfactual: whole-file math fires the band — this is
    # exactly what the pin holds closed
    assert measure_conflict_shape(_FILE_BASE, cur, rep)[0] \
        == "MUTUAL_REWRITE"
    fake, client = _fake_with_client(_outcome("DISJOINT_ADDITIONS"))
    out = Orchestrator._conflict_shape_gate(
        fake, unit, _soft_validation("both_sides_represented"),
        RiskDecision(action="retry"))
    assert out is None                    # no force-accept
    ev = fake.journal.events[-1][1]
    assert ev["source"] == "asked"
    # the measurement ran against the 12-line HUNK, not the 120-line file
    assert ev["measured"]["base_lines"] == 12
    # the wire saw the HUNK, never the file's head/tail digest
    sent = "\n".join(client.asks[0][0].context)
    assert "fn work(x: &Frame)" in sent
    assert "file line 0" not in sent and "file line 119" not in sent


def test_seatb_rr_n62_unrefined_unit_has_no_base_evidence():
    """An unrefined marker unit (no diff3 refinement) carries no
    localized base at all — the band declines (the one harmful
    deterministic error requires base evidence) and the wire is told
    so, honestly."""
    unit = _Unit(base=_Side(_FILE_BASE))     # no refined_sides
    fake, client = _fake_with_client(_outcome("DISJOINT_ADDITIONS"))
    out = Orchestrator._conflict_shape_gate(
        fake, unit, _soft_validation("both_sides_represented"),
        RiskDecision(action="retry"))
    assert out is None
    ev = fake.journal.events[-1][1]
    assert ev["source"] == "asked" and not ev["measured"]
    sent = "\n".join(client.asks[0][0].context)
    assert "(base hunk unavailable)" in sent


def test_seatb_rr_n62_whole_file_unit_uses_whole_text():
    """A whole_file unit's base IS its content — the whole text is
    the localized base, and the measured band keeps its authority."""
    mutual_base = "\n".join(
        ["fn scan_cells(grid: &Table) {", "    let mut h = 0;"]
        + [f"    h = combine(h, {i});" for i in range(9)]
        + ["    h", "}"])
    unit = _Unit(base=_Side(mutual_base), unit_kind="whole_file")
    fake, client = _fake_with_client(_outcome("DISJOINT_ADDITIONS"))
    out = Orchestrator._conflict_shape_gate(
        fake, unit, _soft_validation("both_sides_represented"),
        RiskDecision(action="retry"))
    assert out is not None and out.action == "accept"   # measured
    assert client.asks == []                            # no wire needed
    ev = fake.journal.events[-1][1]
    assert ev["source"] == "measured"
    assert ev["shape"] == "MUTUAL_REWRITE"


def test_seatb_rr_n62_genuine_mutual_rewrite_via_refined_base():
    """The polars shape with the localized evidence attached: a
    substantial refined base both sides genuinely drop still softens
    through the measured band — the fix narrows the base, never the
    band."""
    mutual_base = "\n".join(
        ["fn scan_cells(grid: &Table) {", "    let mut h = 0;"]
        + [f"    h = combine(h, {i});" for i in range(9)]
        + ["    h", "}"])
    unit = _Unit(base=_Side(_FILE_BASE),
                 refined_sides=(CURRENT_FN, mutual_base, REPLAYED_FN))
    fake, client = _fake_with_client(_outcome("DISJOINT_ADDITIONS"))
    out = Orchestrator._conflict_shape_gate(
        fake, unit, _soft_validation("both_sides_represented"),
        RiskDecision(action="retry"))
    assert out is not None and out.action == "accept"
    assert client.asks == []
    assert fake.journal.events[-1][1]["source"] == "measured"


def test_seatb_rr_n62_review_coherent_triple_not_raw_sides():
    """RR-N-62-REVIEW (the second catch): the RAW marker sides still
    carry the base-identical common lines refinement stripped —
    measuring RAW sides against the REFINED base inflates both
    retentions (here 0.71/0.79, above the 0.34 bar) and the band
    under-fires: the polars-class misroute would return endpoint-down.
    The coherent refined triple still fires."""
    base_hunk = "\n".join(
        ["fn work(x: &Frame) {"]
        + [f"    step_{i}(x);" for i in range(12)] + ["}"])
    ref_cur = "\n".join(
        ["fn work(x: &Frame) {"]
        + [f"    cur_{i}(x);" for i in range(9)] + ["}"])
    ref_rep = "\n".join(
        ["fn work(x: &Frame) {"]
        + [f"    rep_{i}(x);" for i in range(10)] + ["}"])
    # the RAW sides: the refined content plus 8 base-identical common
    # lines the marker block still carried (refinement strips these)
    stripped_common = "\n".join(
        f"    step_{i}(x);" for i in range(4, 12))
    raw_cur = ref_cur + "\n" + stripped_common
    raw_rep = ref_rep + "\n" + stripped_common
    # the counterfactual: mismatched coordinates under-fire the band
    assert measure_conflict_shape(base_hunk, raw_cur, raw_rep)[0] \
        is None
    # the coherent triple fires
    assert measure_conflict_shape(
        base_hunk, ref_cur, ref_rep)[0] == "MUTUAL_REWRITE"
    unit = _Unit(base=_Side(_FILE_BASE), current=_Side(raw_cur),
                 replayed=_Side(raw_rep),
                 refined_sides=(ref_cur, base_hunk, ref_rep))
    fake, client = _fake_with_client(_outcome("DISJOINT_ADDITIONS"))
    out = Orchestrator._conflict_shape_gate(
        fake, unit, _soft_validation("both_sides_represented"),
        RiskDecision(action="retry"))
    assert out is not None and out.action == "accept"
    assert client.asks == []                  # measured, never asked
    ev = fake.journal.events[-1][1]
    assert ev["source"] == "measured"
    assert ev["measured"]["base_lines"] == 14


def test_seata_rr_n62_review_question_carries_the_hunk_not_the_file():
    """RR-N-62-REVIEW (the first catch): the report was RIGHT about
    Seat A — _cap_boundary_select digested the same whole-Stage-1
    unit.base.text (the file's head/tail) into the ranking question.
    The localized triple serves both seats."""
    fake, client = _fake_with_client(_outcome("CANDIDATE_A"))
    fake._unit_validated_registry = _records()
    cur = _KEPT_HUNK.replace("step_3(x);", "step_three(x);")
    rep = _KEPT_HUNK.replace("step_4(x);", "step_four(x);")
    unit = _Unit(base=_Side(_FILE_BASE), current=_Side(cur),
                 replayed=_Side(rep), refined_sides=(cur, _KEPT_HUNK, rep))
    out = Orchestrator._cap_boundary_select(
        fake, unit, _Cand(CURRENT_FN, "shattered_repair", "mutant"),
        _Validation())
    assert out is not None and out[0].candidate_id == "first"
    sent = "\n".join(client.asks[0][0].context)
    assert "fn work(x: &Frame)" in sent
    assert "file line 0" not in sent and "file line 119" not in sent


def test_localized_shape_texts_falls_through_cleanly():
    from capybase.decision_seats import localized_shape_texts
    # a blank refined base is no evidence (a pure-addition hunk)
    u = _Unit(refined_sides=(CURRENT_FN, "", REPLAYED_FN))
    assert localized_shape_texts(u) is None
    # a whole_file unit with an empty base text: nothing to measure
    u2 = _Unit(base=_Side(""), unit_kind="whole_file")
    assert localized_shape_texts(u2) is None
    # the coherent TRIPLE: refined base AND refined sides together
    u3 = _Unit(base=_Side(_FILE_BASE),
               refined_sides=(CURRENT_FN, _KEPT_HUNK, REPLAYED_FN))
    assert localized_shape_texts(u3) == (_KEPT_HUNK, CURRENT_FN,
                                         REPLAYED_FN)
    # whole_file: the whole text with the unit's own sides
    u4 = _Unit(base=_Side(_KEPT_HUNK), unit_kind="whole_file")
    assert localized_shape_texts(u4) == (_KEPT_HUNK, CURRENT_FN,
                                         REPLAYED_FN)


# ---------------------------------------------------------------------------
# Seat A routing (THE LAW: the select may only swap among candidates
# that ALREADY passed hard validation — with their own validations)
# ---------------------------------------------------------------------------

def _records():
    return [
        ValidatedCandidateRecord(
            cand=_Cand(REPLAYED_FN, "plain_llm", "first"),
            validation=_Validation(), attempt=0),
        ValidatedCandidateRecord(
            cand=_Cand(CURRENT_FN, "plain_llm", "second"),
            validation=_Validation(), attempt=1),
    ]


def test_seata_selects_the_offered_record():
    fake, client = _fake_with_client(_outcome("CANDIDATE_A"))
    fake._unit_validated_registry = _records()
    survivor = _Cand(CURRENT_FN, "shattered_repair", "mutant")
    out = Orchestrator._cap_boundary_select(
        fake, _Unit(), survivor, _Validation())
    assert out is not None
    cand, validation = out
    assert cand.candidate_id == "first"            # the registry's own
    assert validation.passed is True               # its OWN validation
    ev = fake.journal.events[-1]
    assert ev[0] == "cap_boundary_select"
    assert ev[1]["outcome"] == "selected"
    assert len(client.asks) == 1


def test_seata_fail_open_shapes_keep_the_survivor():
    survivor = _Cand(CURRENT_FN, "shattered_repair", "mutant")
    # ZERO-FLAGS PURGE: the flag-off arm is deleted (no off state).
    # fewer than two offerable
    fake, _ = _fake_with_client(_outcome("CANDIDATE_A"))
    fake._unit_validated_registry = _records()[:1]
    assert Orchestrator._cap_boundary_select(
        fake, _Unit(), survivor, _Validation()) is None
    # NONE / INSUFFICIENT / error / tight margin
    for oc in (_outcome("NONE_OF_THE_ABOVE"),
               _outcome(VERDICT_INSUFFICIENT_EVIDENCE),
               _outcome(None, ok=False, error="not_ready"),
               _outcome("CANDIDATE_A",
                        probabilities={"CANDIDATE_A": 0.51,
                                       "CANDIDATE_B": 0.49})):
        fake, _ = _fake_with_client(oc)
        fake._unit_validated_registry = _records()
        assert Orchestrator._cap_boundary_select(
            fake, _Unit(), survivor, _Validation()) is None
        assert fake.journal.events[-1][1]["outcome"].startswith(
            "kept_default")
    # the chosen record IS the survivor: nothing to swap
    fake, _ = _fake_with_client(_outcome("CANDIDATE_B"))
    fake._unit_validated_registry = _records()
    assert Orchestrator._cap_boundary_select(
        fake, _Unit(), _Cand(CURRENT_FN, "plain_llm", "second"),
        _Validation()) is None
    assert fake.journal.events[-1][1]["outcome"] == "kept_default_same"


def test_seata_never_swaps_to_a_choice_that_trails_its_own_probabilities():
    """RR-N-63 wiring: the model's CHOICE is what the margin must
    certify. Pre-fix, a sampled choice of CANDIDATE_B under
    probabilities {A: 0.65, B: 0.25, NONE: 0.10} passed the guard on
    A's 0.40 lead and the swap FIRED ('selected') — the leader's
    confidence authorizing the trailer. Post-fix: kept_default_margin."""
    fake, _client = _fake_with_client(_outcome(
        "CANDIDATE_B",
        probabilities={"CANDIDATE_A": 0.65, "CANDIDATE_B": 0.25,
                       "NONE_OF_THE_ABOVE": 0.10}))
    fake._unit_validated_registry = _records()
    survivor = _Cand(REPLAYED_FN, "shattered_repair", "mutant")
    out = Orchestrator._cap_boundary_select(
        fake, _Unit(), survivor, _Validation())
    assert out is None
    name, payload = fake.journal.events[-1]
    assert name == "cap_boundary_select"
    assert payload["outcome"] == "kept_default_margin"
    # RR-N-63-REVIEW: the decline legs are census-visible — the chosen
    # 0.25 under the 0.65 top names the TRAILING leg (a thin-margin
    # decline would show chosen_prob == top_prob, an unmeasured choice
    # chosen_prob None).
    assert payload["chosen_prob"] == 0.25
    assert payload["top_prob"] == 0.65


def test_the_polars_fixture_shapes_are_registered():
    """The load-bearing fixture: the polars-0015 block (non-empty base,
    75-line current rewrite, 11-line replayed rewrite) is exactly the
    MUTUAL_REWRITE shape Seat B softens, and the replayed-lane record
    is exactly the record Seat A's design says the boundary should
    have re-offered."""
    assert "MUTUAL_REWRITE" in SHAPE_SOFTENS_PRESERVATION
    assert PRESERVATION_HEURISTICS == frozenset({
        "both_sides_represented", "preservation_heuristic",
        "intent_coverage"})
    assert len(CURRENT_FN.splitlines()) > 5 * len(
        REPLAYED_FN.splitlines())   # the rewrite asymmetry


# ---------------------------------------------------------------------------
# the live-read enhancement: the deterministic pre-classifier band
# ---------------------------------------------------------------------------

def test_polars_block_lands_in_the_measured_band():
    """THE headline pin: the polars-0015 block (16-substantive-line
    base, retentions 0.125/0.062 measured on the real case) classifies
    MUTUAL_REWRITE deterministically — the misroute stays fixed with
    NO systemone endpoint (the live read's fail-open gap). The case has
    since left the corpus with its family; the block is rebuilt in
    synthetic code with its numbers."""
    from capybase.decision_seats import measure_conflict_shape
    from tests.synthetic_cases import mutual_rewrite_block
    # the block, reconstructed from the specimen's sides
    import re
    c = mutual_rewrite_block()
    mo = c["marker"].splitlines(keepends=True)
    i = next(k for k, l in enumerate(mo) if l.startswith("<<<<<<<"))
    j = next(k for k in range(i + 1, len(mo))
             if mo[k].startswith("======="))
    m = next(k for k in range(j + 1, len(mo))
             if mo[k].startswith(">>>>>>>"))
    cur, rep = "".join(mo[i + 1:j]), "".join(mo[j + 1:m])
    mt = re.search(r"fn df_rows_to_hashes.*?\n}", c["base"], re.S)
    base = mt.group(0)
    shape, m2 = measure_conflict_shape(base, cur, rep)
    assert shape == "MUTUAL_REWRITE"
    assert m2["base_lines"] == 16
    assert m2["retention_current"] == 0.125
    assert m2["retention_replayed"] == 0.0625


def test_measured_band_is_conservative():
    """Small blocks and kept-base shapes stay in the WIRE band — the
    server owns the nuance (prusaslicer's fired unit was a small
    block; a wrong deterministic MUTUAL_REWRITE is the one harmful
    error, so the band is narrow)."""
    from capybase.decision_seats import measure_conflict_shape
    # small block: both sides rewrote, but the base is under the floor
    small_base = "\n".join(f"line_{i}();" for i in range(4))
    s, _ = measure_conflict_shape(
        small_base, "a();\nb();", "c();\nd();")
    assert s is None
    # kept-base shape: one side retains the base (not a mutual rewrite)
    kept_base = "\n".join(f"keep_{i}();" for i in range(14))
    kept_side = kept_base + "\nextra();"
    s2, m = measure_conflict_shape(
        kept_base, "rewritten();\nstuff();", kept_side)
    assert s2 is None and m["retention_replayed"] > 0.34
    # one side unchanged entirely: softens via the wire answer, never
    # measured (the measurement only ever names MUTUAL_REWRITE)
    s3, _ = measure_conflict_shape(
        kept_base, kept_base, "other();\nrewrite();")
    assert s3 is None


def test_seatb_measured_band_softens_without_the_wire():
    """With NO endpoint (the None client — ask_question's B-mode
    sentinel) the measured band still softens: the polars-class
    misroute is fixed endpoint-down; the ambiguous band keeps today's
    behavior (no wire, no softening)."""
    fake = _FakeOrch()
    fake._decision_client = None      # endpoint absent
    # the stark shape: softens, zero asks
    unit = _Unit()
    big_base = "\n".join(f"old_{i}();" for i in range(16))
    unit.base = _Side(big_base)
    unit.current = _Side("\n".join(f"cur_{i}();" for i in range(10)))
    unit.replayed = _Side("\n".join(f"rep_{i}();" for i in range(8)))
    # RR-N-62: the band reads the LOCALIZED base — attach it the way
    # refinement does (the whole-file unit.base above is the decoy)
    unit.refined_sides = (unit.current.text, big_base,
                          unit.replayed.text)
    out = Orchestrator._conflict_shape_gate(
        fake, unit, _soft_validation("both_sides_represented"),
        RiskDecision(action="retry"))
    assert out is not None and out.action == "accept"
    ev = fake.journal.events[-1]
    assert ev[1]["source"] == "measured"
    assert ev[1]["softened"] is True
    assert ev[1]["measured"]["base_lines"] == 16
    # the ambiguous shape with no endpoint: no softening, journaled
    fake2 = _FakeOrch()
    fake2._decision_client = None
    u2 = _Unit()
    u2.base = _Side(BASE_FN)               # 8 substantive lines — under floor
    u2.refined_sides = (CURRENT_FN, BASE_FN, REPLAYED_FN)
    out2 = Orchestrator._conflict_shape_gate(
        fake2, u2, _soft_validation("intent_coverage"),
        RiskDecision(action="retry"))
    assert out2 is None
    ev2 = fake2.journal.events[-1]
    assert ev2[0] == "conflict_shape_decision"
    assert ev2[1]["source"] == "asked" and ev2[1]["softened"] is False
    assert ev2[1]["wire_error"]            # the not-ready sentinel


def test_measured_band_skips_wire_when_client_would_answer_differently():
    """The measured band takes precedence over the wire (no ask) even
    with a live endpoint — the stark cases never spend the budget."""
    fake, client = _fake_with_client(_outcome("DISJOINT_ADDITIONS"))
    unit = _Unit()
    big_base = "\n".join(f"old_{i}();" for i in range(16))
    unit.base = _Side(big_base)
    unit.current = _Side("cur();")
    unit.replayed = _Side("rep();")
    unit.refined_sides = ("cur();", big_base, "rep();")
    out = Orchestrator._conflict_shape_gate(
        fake, unit, _soft_validation("both_sides_represented"),
        RiskDecision(action="retry"))
    assert out is not None and out.action == "accept"
    assert client.asks == []               # measured, never asked
    assert fake.journal.events[-1][1]["source"] == "measured"


def test_seata_state_carries_the_cached_shape():
    """Seat A's question carries Seat B's cached classification as one
    advisory state line — the ranking deserves the block context the
    shape seat had."""
    fake, client = _fake_with_client(_outcome("CANDIDATE_A"))
    fake._unit_validated_registry = _records()
    fake._shape_gate_cache = {
        (fake.step, "polars/polars-core/src/vector_hasher.rs:1:0"):
            "MUTUAL_REWRITE"}
    out = Orchestrator._cap_boundary_select(
        fake, _Unit(), _Cand(CURRENT_FN, "shattered_repair", "mutant"),
        _Validation())
    assert out is not None and out[0].candidate_id == "first"
    q = client.asks[0][0]
    assert any("MUTUAL_REWRITE" in line for line in q.context)


# ---------------------------------------------------------------------------
# ROUND 2: the exhaustion rescue, the skip journaling, the retention
# state lines
# ---------------------------------------------------------------------------

def test_seata_exhaustion_rescue_selects_and_latches():
    """THE substantive gap: a unit escalating while its registry holds
    a hard-validated candidate gets ONE ranking question; the chosen
    record's candidate AND validation replace the escalation. Latched
    once per (step, unit)."""
    fake, client = _fake_with_client(_outcome("CANDIDATE_A"))
    fake._unit_validated_registry = _records()
    unit = _Unit()
    mutant = _Cand(CURRENT_FN, "shattered_repair", "mutant")
    out = Orchestrator._exhaustion_rescue_select(fake, unit, mutant)
    assert out is not None
    cand, validation = out
    assert cand.candidate_id == "first" and validation.passed is True
    ev = fake.journal.events[-1]
    assert ev[0] == "cap_boundary_select"
    assert ev[1]["seat"] == "exhaustion"
    assert ev[1]["outcome"] == "selected"
    assert len(client.asks) == 1
    # the latch: a second call never goes to the wire
    out2 = Orchestrator._exhaustion_rescue_select(fake, unit, mutant)
    assert out2 is None
    assert len(client.asks) == 1


def test_seata_exhaustion_rescue_fail_opens():
    """Every fail-open shape keeps today's escalation byte-identically:
    NONE, error, tight margin, and a single-record registry (journaled
    kept_default_single). ZERO-FLAGS PURGE: the flag-off arm is
    deleted — there is no off state."""
    mutant = _Cand(CURRENT_FN, "shattered_repair", "mutant")
    # NONE / error / tight margin keep the escalation
    for oc in (_outcome("NONE_OF_THE_ABOVE"),
               _outcome(None, ok=False, error="not_ready"),
               _outcome("CANDIDATE_A",
                        probabilities={"CANDIDATE_A": 0.5,
                                       "CANDIDATE_B": 0.49})):
        fake, _ = _fake_with_client(oc)
        fake._unit_validated_registry = _records()
        assert Orchestrator._exhaustion_rescue_select(
            fake, _Unit(), mutant) is None
        assert fake.journal.events[-1][1]["outcome"].startswith(
            "kept_default")
        assert fake.journal.events[-1][1]["seat"] == "exhaustion"
    # single record: nothing to select among, journaled
    fake, _ = _fake_with_client(_outcome("CANDIDATE_A"))
    fake._unit_validated_registry = _records()[:1]
    assert Orchestrator._exhaustion_rescue_select(
        fake, _Unit(), mutant) is None
    assert fake.journal.events[-1][1]["outcome"] == "kept_default_single"


def test_seata_skip_journaling_makes_idle_visible():
    """Small refinement 1: the silent skips journal (the audit-trail
    law) — an empty registry and a single record are counted, with
    zero wire traffic."""
    fake, client = _fake_with_client(_outcome("CANDIDATE_A"))
    fake._unit_validated_registry = []
    assert Orchestrator._cap_boundary_select(
        fake, _Unit(), _Cand(CURRENT_FN), _Validation()) is None
    assert fake.journal.events[-1][1]["outcome"] == \
        "kept_default_no_candidates"
    fake2, client2 = _fake_with_client(_outcome("CANDIDATE_A"))
    fake2._unit_validated_registry = _records()[:1]
    assert Orchestrator._cap_boundary_select(
        fake2, _Unit(), _Cand(CURRENT_FN), _Validation()) is None
    assert fake2.journal.events[-1][1]["outcome"] == "kept_default_single"
    assert client.asks == [] and client2.asks == []


def test_seatb_wire_question_carries_retention_lines():
    """Small refinement 2: when the deterministic band declines, the
    wire state carries the measured retention numbers as neutral
    factual lines — the discriminator for small blocks (where an
    over-eager MUTUAL_REWRITE would be wrong). Identity-only: the
    lines state measurements, never consequences."""
    from capybase.decision_seats import build_conflict_shape_question
    q = build_conflict_shape_question(
        path="f.rs", base_text=BASE_FN, current_text=CURRENT_FN,
        replayed_text=REPLAYED_FN,
        measured={"base_lines": 7, "retention_current": 0.29,
                  "retention_replayed": 0.14})
    joined = "\n".join(q.context)
    assert "measured base-line retention: current 0.29" in joined
    assert "replayed 0.14" in joined
    assert "fraction of the shared original's" in joined
    # absent when not supplied (the pure-block core unchanged)
    q2 = build_conflict_shape_question(
        path="f.rs", base_text=BASE_FN, current_text=CURRENT_FN,
        replayed_text=REPLAYED_FN)
    assert "base-line retention" not in "\n".join(q2.context)
    # the ORCHESTRATOR gate passes the measurements on the wire path
    fake, client = _fake_with_client(_outcome("DISJOINT_ADDITIONS"))
    out = Orchestrator._conflict_shape_gate(
        fake, _Unit(refined_sides=(CURRENT_FN, BASE_FN, REPLAYED_FN)),
        _soft_validation("both_sides_represented"),
        RiskDecision(action="retry"))
    assert out is None                       # non-softening shape kept
    asked_q = client.asks[0][0]
    aj = "\n".join(asked_q.context)
    assert "measured base-line retention: current" in aj


def test_rr3_11_empty_refined_side_stays_localized():
    """RR3-11 (MEDIUM, fails pre-fix): a refined side of "" (that side
    DELETED the hunk — a valid diff3 outcome) failed the truthiness
    check, dropping legitimate localized deletions to whole-file
    sides. The base keeps its decline law (a blank base has no
    retention evidence); the sides are always strings."""
    from types import SimpleNamespace as NS
    from capybase.decision_seats import localized_shape_texts

    # current deleted the hunk
    u = NS(refined_sides=("", "base line\n", "kept line\n"),
           unit_kind="text_marker_block")
    assert localized_shape_texts(u) == ("base line\n", "",
                                        "kept line\n")
    # replayed deleted the hunk
    u2 = NS(refined_sides=("kept line\n", "base line\n", ""),
            unit_kind="text_marker_block")
    assert localized_shape_texts(u2) == ("base line\n", "kept line\n",
                                         "")
    # CONTROL: the blank-base decline stands (no retention evidence)
    u3 = NS(refined_sides=("x\n", "  \n", "y\n"),
            unit_kind="text_marker_block")
    assert localized_shape_texts(u3) is None


def test_rr15_28_session_key_not_unit_capped():
    """RR15-28 (fails pre-fix): Budget.refusal applied the per-UNIT
    cap (default 8) to the "session" fallback key — session-level
    decisions (investigations, stall diagnosis) choked at 8 of the
    200-question session budget. "session" is the global key: only
    the session cap governs it; real units keep their per-unit cap."""
    from capybase.decisions import Budget
    b = Budget(questions_per_unit=8, questions_per_session=200)
    # RR57-48: drive the REAL ask-recording path (_tick is the wire
    # ask's only bookkeeping seat) — the old hand-increment of the
    # counters re-implemented production bookkeeping (the RR43-32
    # disease: deleting the real ask-recording wiring left this pin
    # green).
    for _ in range(15):
        b._tick("session", False, 0.0)
    assert b.refusal("session") is None          # past 8, under 200
    for _ in range(185):                         # 200 wire asks total
        b._tick("session", False, 0.0)
    assert b.refusal("session") == "budget:session_questions_exhausted"
    b2 = Budget()
    for _ in range(8):                           # real units keep the cap
        b2._tick("unit-1", False, 0.0)
    assert b2.refusal("unit-1") == "budget:unit_questions_exhausted"


def test_rr17_04_disposition_freeze_absent_choice_key_stands():
    """RR17-04 DISPOSITIONED REJECTED (frozen law, round 2 of
    report-4's RR16-63): the report demands declining when
    chosen_key is absent from probabilities — the OPPOSITE of the
    deliberately-pinned None-contract ('a chosen key with no entry
    is the same unmeasured state: confidence can only abstain, and
    unmeasured confidence cannot'). The report's headline harm is
    already impossible at the seat: _parse_answer membership-
    validates the choice against the offered vocabulary
    (ERR_CHOICE_OUT_OF_OPTIONS) BEFORE the guard runs — a
    hallucinated key never reaches boundary_margin_ok; what remains
    is the genuinely unmeasured in-vocabulary state the None-
    contract rules on. This freeze states the stance under RR17-04's
    ID for the round's sweep."""
    from capybase.decisions import ERR_CHOICE_OUT_OF_OPTIONS, _parse_answer
    from capybase.decision_seats import boundary_margin_ok

    probs = {"CANDIDATE_A": 0.65, "CANDIDATE_B": 0.25,
             "NONE_OF_THE_ABOVE": 0.10}
    # the frozen stance: the unmeasured in-vocab choice passes
    assert boundary_margin_ok(probs, chosen_key="CANDIDATE_Z") is True
    # and the out-of-vocabulary harm is refused upstream, pre-guard
    _ans, err, detail = _parse_answer(
        {"choice": "CANDIDATE_Z", "probabilities": probs},
        allowed=set(probs))
    assert err == ERR_CHOICE_OUT_OF_OPTIONS
    assert detail == "CANDIDATE_Z"


def test_rr20_52_digest_cuts_on_line_boundaries():
    """RR20-52 (fails pre-fix: raw character slicing severed
    identifiers mid-token — 'validate_credentials_and_perm' +
    'issions(auth_token...') — feeding the seats fractured syntax
    that read as corruption): head and tail are whole lines within
    each half's budget; short texts verbatim; the elision mark
    between."""
    from capybase.decision_seats import _digest

    lines = [f"line_{i:03d} {'x' * 41}" for i in range(60)]
    text = "\n".join(lines) + "\n"
    d = _digest(text, limit=400)
    # every emitted content line is a WHOLE original line (no
    # fragments) — RR57-48: the band markers ("[... lines total]")
    # are named as their own class, not vacuously disjoined away
    for ln in d.splitlines():
        if ln.startswith("line_"):
            assert ln in lines, ln
        elif ln.startswith("["):
            assert "lines total" in ln or "…" in ln, ln
    assert "[… " in d and "lines total" in d
    head = d.splitlines()[0]
    tail = [l for l in d.splitlines() if l.startswith("line_")][-1]
    assert head == lines[0]
    assert tail == lines[-1]
    # short text verbatim
    assert _digest("short text\n", limit=100) == "short text\n"


def test_rr23_28_non_finite_probabilities_fail_closed_at_the_guard():
    """RR23-28 (fails pre-fix): every NaN comparison is False — a
    non-finite probability made BOTH abstention checks silently
    pass and boundary_margin_ok CERTIFIED the distribution (probe
    pre-fix: {'A': 0.9, 'B': nan} with chosen B returned True, the
    exact trailing-candidate bypass RR-N-63's guard exists to
    prevent; an inf dict certified the same way). The parser now
    refuses non-finite wire values (RR23-27), but the guard takes
    dicts from any constructor — defense-in-depth, fail closed. A
    CORRUPT measurement is not the UNMEASURED state (None/absent
    still passes through): it abstains."""
    import math
    # the victim: NaN neutralizes every comparison in the guard
    assert boundary_margin_ok(
        {"A": 0.9, "B": float("nan")}, chosen_key="B") is False
    assert boundary_margin_ok(
        {"A": 0.9, "B": float("nan")}) is False       # pre-fix: True
    assert boundary_margin_ok(
        {"A": float("inf"), "B": 0.1}) is False       # pre-fix: True
    assert boundary_margin_ok(
        {"A": 0.9, "B": float("-inf")}) is False
    # controls: the None-contract and existing laws unchanged
    assert boundary_margin_ok(None) is True            # unmeasured
    assert boundary_margin_ok({"A": 0.4}) is True      # single entry
    assert boundary_margin_ok({"A": 0.9, "B": 0.1},
                              chosen_key="A") is True  # clean leader
    assert boundary_margin_ok({"A": 0.5, "B": 0.45}) is False  # thin
    assert boundary_margin_ok(
        {"A": 0.65, "B": 0.25}, chosen_key="B") is False  # trailing
    # RR46-17: the literal-finite tautology replaced by the guard's
    # own law — non-finite probabilities FAIL CLOSED (RR23-27's twin at
    # the guard; nan compares False everywhere, so a vacuous pass would
    # certify a nan leader)
    assert boundary_margin_ok({"A": float("nan"), "B": 0.1}) is False
    assert boundary_margin_ok({"A": float("inf"), "B": 0.1}) is False


# NEVER pin a bare /tmp repo/cwd: git then creates /tmp/.git and
# pollutes the host's shared tmp ancestry for unrelated tooling.
import tempfile as _tmpfile_mod
_ISOLATED_REPO = _tmpfile_mod.mkdtemp(prefix="capybase-test-")


def test_seata_never_renders_the_shape_sentinel_as_a_classification():
    """The shape gate latches a failed wire question as "unavailable"
    so it never re-asks; that sentinel is the latch, not a measurement.
    The ranking prompt must not read it as "an independent structural
    classification of the conflicted region: unavailable" — a real
    cached shape still rides as one."""
    fake, client = _fake_with_client(_outcome("CANDIDATE_A"))
    fake._unit_validated_registry = _records()
    fake._shape_gate_cache = {
        (fake.step, _Unit().unit_id): "unavailable"}
    out = Orchestrator._cap_boundary_select(
        fake, _Unit(), _Cand(CURRENT_FN, "shattered_repair", "mutant"),
        _Validation())
    assert out is not None
    sent = "\n".join(client.asks[0][0].context)
    assert ("classification of the conflicted region: unavailable"
            not in sent)

    # a genuinely measured shape keeps its classification line
    fake2, client2 = _fake_with_client(_outcome("CANDIDATE_A"))
    fake2._unit_validated_registry = _records()
    fake2._shape_gate_cache = {
        (fake2.step, _Unit().unit_id): "MUTUAL_REWRITE"}
    out2 = Orchestrator._cap_boundary_select(
        fake2, _Unit(), _Cand(CURRENT_FN, "shattered_repair", "mutant"),
        _Validation())
    assert out2 is not None
    sent2 = "\n".join(client2.asks[0][0].context)
    assert "classification of the conflicted region: MUTUAL_REWRITE" \
        in sent2
