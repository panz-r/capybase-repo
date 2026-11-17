"""M10-1 (S29-355's registration, released): JOURNAL EVERY
MECHANISM ATTEMPT in the existing, UNCHANGED fixed pipeline —
one mechanism_attempt event per actual invocation (mechanism
id, state fingerprint, the six-value outcome vocabulary,
before/after residual + obligation counts, wall, model calls,
validation calls). Routing is unchanged; the bracket observes.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from types import SimpleNamespace

from tests.conftest import git

from capybase.config import Config
from capybase.cost_ledger import CostLedger, CostRecord
from capybase.mechanism_attempt import (
    OUTCOMES,
    ALREADY_ATTEMPTED_SAME_STATE,
    ELIGIBLE,
    REASON_UNSUPPORTED_LANGUAGE,
    REASON_WRONG_PHASE,
    attempt_fingerprint,
    attempt_payload,
    considered_payload,
    digest_of_strings,
    routing_state_key,
    sides_digest,
)
from capybase.orchestrator import Orchestrator
from capybase.resolution_engine import ResolutionEngine


class _RecJournal:
    def __init__(self):
        self.events = []

    def emit(self, event, payload=None, **fields):
        self.events.append((event, payload, fields))

    def of(self, kind):
        return [p for e, p, _ in self.events if e == kind]


class _StubOrch(Orchestrator):
    """Just enough orchestrator for the bracket; no git, no
    engine (the established _StubOrch pattern)."""

    def __init__(self):
        self.journal = _RecJournal()
        self.cost_ledger = CostLedger(self.journal)
        self.step = 1
        self._validation_calls = 0
        self._step_units_total = 3
        self._active_step_result = SimpleNamespace(
            outcomes=[SimpleNamespace(
                accepted=object(), superseded=False)])  # 1 resolved
        self._history_snapshots = {}
        self.unit = SimpleNamespace(
            unit_id="u1", path="f.py",
            base=SimpleNamespace(text="b"),
            current=SimpleNamespace(text="c"),
            replayed=SimpleNamespace(text="r"))


def test_the_outcome_vocabulary_and_payload_guards():
    # the six values, verbatim from the registration
    assert OUTCOMES == {"solved", "progress", "no_effect",
                        "declined", "error", "timeout"}
    payload = attempt_payload(
        mechanism="m", fingerprint="f", outcome="declined",
        residuals_before=2, residuals_after=2,
        obligations_before=0, obligations_after=0,
        wall_ms=3, model_calls=0, validation_calls=1)
    assert payload["outcome"] == "declined"
    # an outcome outside the vocabulary is a caller bug
    try:
        attempt_payload(mechanism="m", fingerprint="f",
                        outcome="maybe", residuals_before=0,
                        residuals_after=0, obligations_before=0,
                        obligations_after=0, wall_ms=0,
                        model_calls=0, validation_calls=0)
        raised = False
    except ValueError:
        raised = True
    assert raised
    # non-int counts are refused
    try:
        attempt_payload(mechanism="m", fingerprint="f",
                        outcome="declined", residuals_before="2",
                        residuals_after=0, obligations_before=0,
                        obligations_after=0, wall_ms=0,
                        model_calls=0, validation_calls=0)
        raised = False
    except ValueError:
        raised = True
    assert raised


def test_the_state_key_and_fingerprint_are_content_derived():
    kw = dict(step=1, unit_id="u", path="p", sides_digest="abc",
              residual_set_digest="r", obligations_digest="o",
              failures_digest="f")
    k1 = routing_state_key(**kw)
    assert k1 == routing_state_key(**kw)      # pure of time
    assert routing_state_key(**dict(
        kw, sides_digest="abd")) != k1        # content enters
    # the attempted mechanism is NOT part of the state key but
    # IS part of the attempt fingerprint
    assert routing_state_key(**kw) == k1
    assert attempt_fingerprint(k1, "m") != attempt_fingerprint(k1, "m2")
    assert attempt_fingerprint(k1, "m") == attempt_fingerprint(k1, "m")
    # the digest over strings is order-independent and content-strict
    assert digest_of_strings(["b", "a"]) == digest_of_strings(["a", "b"])
    assert digest_of_strings(["a"]) != digest_of_strings(["b"])


def test_the_once_per_state_law():
    """M10-2: a mechanism may not run twice against the
    identical state within one resolution invocation — the
    second invocation is SUPPRESSED (no attempt event, the fn
    never called); a state change lifts the suppression."""
    orch = _StubOrch()
    calls = {"n": 0}

    def mech(unit):
        calls["n"] += 1
        return None

    first = orch._cascade_mechanism("probe_mechanism", mech,
                                    orch.unit)
    assert first is None and calls["n"] == 1
    # identical state -> suppressed, fn NOT called
    second = orch._cascade_mechanism("probe_mechanism", mech,
                                     orch.unit)
    assert second is None and calls["n"] == 1
    # M10-3: the suppression rides the CONSIDERED vocabulary
    suppressed = [p for e, p, _ in orch.journal.events
                  if e == "mechanism_considered"
                  and p["eligibility"] != ELIGIBLE]
    assert len(suppressed) == 1
    assert suppressed[0]["eligibility"] == \
        ALREADY_ATTEMPTED_SAME_STATE
    assert suppressed[0]["mechanism"] == "probe_mechanism"
    assert suppressed[0]["state_key"]
    # no attempt event for the suppression (never invoked)
    attempts = orch.journal.of("mechanism_attempt")
    assert len(attempts) == 1
    # a DIFFERENT mechanism on the same state still runs
    orch._cascade_mechanism("docs_union", mech, orch.unit)
    assert calls["n"] == 2
    # a state change lifts the suppression: a sibling unit
    # resolves (the residual set — a real key input — shrinks;
    # the sides themselves are immutable within a step, which
    # is the digest cache's documented assumption)
    orch._active_step_result.outcomes.append(
        SimpleNamespace(unit=SimpleNamespace(unit_id="u2"),
                        accepted=object(), superseded=False))
    orch._cascade_mechanism("probe_mechanism", mech, orch.unit)
    assert calls["n"] == 3
    assert len(orch.journal.of("mechanism_attempt")) == 3


def test_identical_fixtures_give_identical_state_keys():
    """Re-run the identical fixture twice: identical state
    keys and fingerprints (content-derived identity; journal
    timestamps and wall clocks never enter)."""
    keys = []
    for _ in range(2):
        orch = _StubOrch()
        orch._cascade_mechanism("structural_resolve",
                                lambda u: None, orch.unit)
        ev = orch.journal.of("mechanism_attempt")[0]
        keys.append(ev["fingerprint"])
        sup = [p for e, p, _ in orch.journal.events
               if e == "mechanism_considered"
               and p["eligibility"] != ELIGIBLE]
        assert sup == []            # fresh window per invocation
    assert keys[0] == keys[1]


def test_sides_digest_reads_the_real_unit_shape():
    """THE S29-356b REVIEW FIND: the first cut read nonexistent
    ``*_text`` attrs and every digest collapsed to '-.-.-' —
    content-blind fingerprints (M10-2's identical-state law
    would be vacuous). The REAL shape: ConflictSide objects
    (base/current/replayed, each .text)."""
    from capybase.mechanism_attempt import sides_digest

    def unit_with(b, c, r):
        return SimpleNamespace(
            unit_id="u", path="p",
            base=SimpleNamespace(text=b),
            current=SimpleNamespace(text=c),
            replayed=SimpleNamespace(text=r))

    u1 = unit_with("b", "c", "r")
    u2 = unit_with("b", "c", "r")
    u3 = unit_with("B", "c", "r")        # one side changed
    d1, d2, d3 = sides_digest(u1), sides_digest(u2), sides_digest(u3)
    assert d1 == d2                       # same content, same digest
    assert d1 != d3                       # content enters
    assert "-" not in d1                  # no silent collapse


def test_the_abc_fixture(tmp_path):
    """A declines, B declines-with-cost, C solves: EXACTLY three
    attempt events in that order, the counts real, the costs
    from the ledger."""
    orch = _StubOrch()

    def a(unit):
        return None                      # declines

    def b(unit):
        # makes a real charged model call on the way to
        # declining (costs are observable even without a solve)
        orch.cost_ledger.charge(CostRecord(
            mechanism="model", wall_ms=15, model_calls=1))
        orch._validation_calls += 1
        return None

    def c(unit):
        return SimpleNamespace(accepted=object())  # solves

    for name, fn in (("A", a), ("B", b), ("C", c)):
        result = orch._cascade_mechanism(name, fn, orch.unit)
        if name == "C":
            assert result is not None
    attempts = orch.journal.of("mechanism_attempt")
    assert [p["mechanism"] for p in attempts] == ["A", "B", "C"]
    assert [p["outcome"] for p in attempts] == ["declined",
                                                "declined", "solved"]
    # the counts reflect the real fixture: 3 total units, 1
    # already resolved -> residuals 2 before AND after (the
    # acceptance lands in the unit loop AFTER the bracket)
    for p in attempts:
        assert p["residuals_before"] == 2
        assert p["residuals_after"] == 2
        assert p["wall_ms"] >= 0
    # B's charged model call and validation diff ride its event
    assert attempts[1]["model_calls"] == 1
    assert attempts[1]["validation_calls"] == 1
    assert attempts[0]["model_calls"] == 0
    # every event carries a fingerprint
    assert all(p["fingerprint"] for p in attempts)


def test_a_never_invoked_mechanism_has_no_event():
    orch = _StubOrch()
    orch._cascade_mechanism("structural_resolve",
                            lambda u: None, orch.unit)
    attempts = orch.journal.of("mechanism_attempt")
    # exactly one event, for the mechanism that ran; docs_union
    # never invoked -> no event for it
    assert [p["mechanism"] for p in attempts] == \
        ["structural_resolve"]
    assert "docs_union" not in [p["mechanism"]
                                for p in attempts]


def test_an_exception_journals_error_and_falls_through():
    orch = _StubOrch()

    def boom(unit):
        raise RuntimeError("mechanism bug")

    result = orch._cascade_mechanism("probe_mechanism", boom,
                                     orch.unit)
    assert result is None            # the containment: a decline
    attempts = orch.journal.of("mechanism_attempt")
    assert len(attempts) == 1
    assert attempts[0]["outcome"] == "error"
    assert attempts[0]["mechanism"] == "probe_mechanism"
    # the S28-86 containment event still fires (unchanged)
    errs = [e for e, _, _ in orch.journal.events
            if e == "cascade_mechanism_error"]
    assert len(errs) == 1


def test_the_live_flow_journals_attempts(tmp_path):
    """THE LIVE SEAM: a real candidate flow (the gate-parity
    harness shape) journals mechanism_attempt events through
    the real bracket — the cascade mechanisms in the legacy
    order, the LLM attempt with its charged model call — and
    the flow's outcome is unchanged (the whole existing gate
    is the no-output-change proof)."""
    from capybase.candidate_ref import run_candidate_rebase

    repo = tmp_path / "live"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "f.py").write_text("t = 10\nprint(t)\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "S")
    git(repo, "checkout", "-q", "-b", "feat")
    (repo / "f.py").write_text("t = 20\nprint(t)\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "R")
    git(repo, "checkout", "-q", "main")
    (repo / "f.py").write_text("t = 30\nprint(t)\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "T")
    git(repo, "checkout", "-q", "feat")

    from capybase.adapters.llm_openai import LLMResponse

    class _Client:
        def complete(self, messages, *, model, temperature,
                     max_tokens, json_mode):
            return LLMResponse(text=json.dumps(
                {"resolved_text": "t = 20",
                 "explanation": "splice",
                 "self_reported_confidence": 0.8}))

    cfg = Config()
    cfg.model.model = "fake"
    cfg.tests.required = False
    cfg.tests.pre_continue = "true"
    cfg.tests.final = "true"
    cfg.future.enable_source_portfolio = False
    cfg.features.structural_resolution = False
    cfg.features.semantic_investigation = False

    saved = {k: os.environ.get(k) for k in
             ("CAPYBASE_REPLAY_PLANNER",
              "CAPYBASE_PATCH_MAP_TRANSPORT")}
    os.environ["CAPYBASE_PATCH_MAP_TRANSPORT"] = "0"
    os.environ.pop("CAPYBASE_REPLAY_PLANNER", None)
    try:
        report = run_candidate_rebase(
            cfg, repo, "main",
            resolution_engine=ResolutionEngine(
                cfg.model, client=_Client()))
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
    assert report.escalated is False   # routing unchanged

    journal = Path(report.state_path).parent / "session" \
        / "journal.jsonl"
    events = [json.loads(l) for l in
              journal.read_text().splitlines()]
    attempts = [e["payload"] for e in events
                if e["event_type"] == "mechanism_attempt"]
    assert attempts, "the live flow must journal attempts"
    outcomes = {p["outcome"] for p in attempts}
    assert outcomes <= OUTCOMES
    # the attempts carry the full field set
    for p in attempts:
        for field in ("mechanism", "fingerprint", "outcome",
                      "residuals_before", "residuals_after",
                      "obligations_before", "obligations_after",
                      "wall_ms", "model_calls",
                      "validation_calls"):
            assert field in p, field
    # the session reconstructs: at least one mechanism solved
    # the unit, and the LLM attempt (if it ran) carries its
    # charged model call from the EF+ ledger
    solved = [p for p in attempts if p["outcome"] == "solved"]
    assert solved, "the flow resolved; some attempt solved it"
    llm = [p for p in attempts if p["mechanism"] == "llm"]
    for p in llm:
        assert p["model_calls"] >= 1   # the wrapped fake client
    # M10-2/3: in the LEGACY flow no identical-state revisit
    # exists. M11-2 (the shipped default): the learned DISPATCH
    # creates one — a dispatched mechanism that declines is
    # revisited by the legacy order on the SAME state, and the
    # once-per-state registry SUPPRESSES it (the S28-86 doctrine
    # the dispatch itself relies on). Every other considered row
    # stays eligible.
    cons = [e["payload"] for e in events
            if e["event_type"] == "mechanism_considered"]
    assert cons
    disp = {e["payload"]["choice"] for e in events
            if e["event_type"] == "routing_dispatch"}
    for c in cons:
        if c["eligibility"] != ELIGIBLE:
            assert c["mechanism"] in disp, c
    # the complete sequence: considered{eligible} immediately
    # precedes its mechanism_attempt (the audit trail's shape)
    seq = [(e["event_type"],
            e["payload"].get("mechanism")) for e in events
           if e["event_type"] in ("mechanism_considered",
                                  "mechanism_attempt")]
    for i, (kind, mech) in enumerate(seq):
        if kind == "mechanism_attempt":
            assert seq[i - 1] == ("mechanism_considered", mech)


def test_the_phase_gate_journals_wrong_phase():
    """M10-3: a CEGIS-retry unit (failures set) is a different
    phase — the gate journals considered{wrong_phase} and the
    mechanism NEVER runs (no attempt event); a fresh unit
    passes."""
    orch = _StubOrch()
    assert orch._phase_gate("docs_union", None) is True
    assert orch._phase_gate("docs_union", ["seed failure"]) is False
    considered = [p for e, p, _ in orch.journal.events
                  if e == "mechanism_considered"]
    assert [c["eligibility"] for c in considered] == \
        [REASON_WRONG_PHASE]     # only the blocked one journals
    # the eligible case journals from the DISPATCHER, the
    # blocked case from the gate — one considered per
    # evaluation, never both


def test_the_open_vocabulary_rides_real_reasons():
    """The registration's vocabulary is OPEN ("a concrete
    reason SUCH AS") — a gate's real reason rides verbatim,
    never laundered into a wrong bucket."""
    orch = _StubOrch()
    orch._phase_gate("cpp_demangle", ["f"])   # wrong_phase
    payload = considered_payload(
        mechanism="cpp_demangle",
        eligibility=REASON_UNSUPPORTED_LANGUAGE,
        state_key="k")
    assert payload["eligibility"] == REASON_UNSUPPORTED_LANGUAGE
    # an empty eligibility is refused (a considered event
    # names its reason)
    try:
        considered_payload(mechanism="m", eligibility="")
        raised = False
    except ValueError:
        raised = True
    assert raised


def test_the_complete_considered_invoked_sequence():
    """THE M10-3 FIXTURE: the complete sequence — a phase-gated
    mechanism (considered eligible -> attempted), a blocked one
    (considered wrong_phase, never attempted), and a
    same-state revisit (considered already_attempted, never
    attempted)."""
    orch = _StubOrch()
    calls = {"n": 0}

    def mech(unit):
        calls["n"] += 1
        return None

    # 1. eligible -> attempted
    assert orch._phase_gate("list_union", None) is True
    orch._cascade_mechanism("list_union", mech, orch.unit)
    # 2. blocked phase -> never attempted
    assert orch._phase_gate("probe_mechanism", ["f"]) is False
    # 3. same-state revisit -> suppressed
    orch._cascade_mechanism("list_union", mech, orch.unit)
    assert calls["n"] == 1          # ONLY the eligible one ran
    seq = [(e, p["mechanism"], p.get("eligibility"))
           for e, p, _ in orch.journal.events
           if e in ("mechanism_considered", "mechanism_attempt")]
    # a PASSING gate journals nothing (the dispatcher's
    # eligible follows immediately); only blocked evaluations
    # and the suppression journal their reasons
    assert seq == [
        ("mechanism_considered", "list_union", ELIGIBLE),
        ("mechanism_attempt", "list_union", None),
        ("mechanism_considered", "probe_mechanism",
         REASON_WRONG_PHASE),
        ("mechanism_considered", "list_union",
         ALREADY_ATTEMPTED_SAME_STATE),
    ]


def test_rr19_22_state_key_separates_hunks_of_one_file():
    """RR19-22 REJECTED (observation-false on the suppression claim):
    the report reads sides_digest (whole-file side texts, equal for every
    hunk of a multi-conflict file) as the suppression key — but the
    ALREADY_ATTEMPTED_SAME_STATE registry keys on routing_state_key, a
    composite whose unit_id component discriminates hunks
    ('parser.c:1:0' vs 'parser.c:1:1'): equal whole-file digests make ONE
    component equal, never the key. Hunk 2's mechanisms cannot be
    suppressed by hunk 1's attempt. This pin freezes the moat: two
    units, identical path/sides/residuals/obligations/failures, different
    unit_id -> different state key -> different attempt fingerprints."""
    from capybase.mechanism_attempt import (
        attempt_fingerprint, routing_state_key, sides_digest)
    shared = dict(step=1, path="parser.c",
                  sides_digest="a" * 12,
                  residual_set_digest="r", obligations_digest="o",
                  failures_digest="f")
    k1 = routing_state_key(unit_id="parser.c:1:0", **shared)
    k2 = routing_state_key(unit_id="parser.c:1:1", **shared)
    assert k1 != k2, "hunks of one file must never share a state key"
    assert attempt_fingerprint(k1, "heuristic") != \
        attempt_fingerprint(k2, "heuristic")
    # the digest itself is inert telemetry in this composite: the same
    # unit's key is stable, and only its OWN inputs change it
    assert routing_state_key(unit_id="parser.c:1:0", **shared) == k1
    # (sanity: the shape read is the live one — sides enter via .text)
    assert len(sides_digest(_unit_for_digest())) >= 3


def _unit_for_digest():
    from types import SimpleNamespace
    return SimpleNamespace(
        base=SimpleNamespace(text="b"),
        current=SimpleNamespace(text="c"),
        replayed=SimpleNamespace(text="r"))


def test_rr27_10_side_objects_digest_by_text_and_floats_round():
    """RR27-10 (fails pre-fix on all legs): (A) the refined-sides
    branch of sides_digest tested isinstance(x, str) ONLY — a
    ConflictSide element (or any .text carrier) collapsed to '-' and
    the digest went content-blind ('-.-.-'), colliding distinct units
    in M10-2's identical-state law; the refined branch now applies
    the SAME duck-typed tolerance the raw branch has had since
    RR24-84 (string is the text; .text carriers are their text).
    (B) attempt_payload refused FLOAT milliseconds outright — a
    perf_counter()*1000 measurement crashed the attempt record;
    floats round to the schema's int, non-finite/negative/bool
    values refuse by name. digest_of_strings(None) reads as no
    parts instead of TypeError."""
    import pytest
    from unittest.mock import Mock
    from capybase.mechanism_attempt import (
        attempt_payload, digest_of_strings, sides_digest,
    )

    # Leg A: side OBJECTS digest identically to their string texts
    # (pre-fix: '-.-.-' for the object shape)
    s1, s2, s3 = Mock(text="base"), Mock(text="cur"), Mock(text="rep")
    d_obj = sides_digest(Mock(refined_sides=[s1, s2, s3]))
    d_str = sides_digest(Mock(refined_sides=["base", "cur", "rep"]))
    assert d_obj == d_str and d_obj != "-.-.-"
    # a textless object reads as the DIGESTED absent marker (uniform
    # with the string elements — the raw branch's own convention)
    import hashlib
    d_blank = sides_digest(Mock(refined_sides=[Mock(), "cur", "rep"]))
    assert d_blank.split(".")[0] == hashlib.sha256(
        b"-").hexdigest()[:12]

    # Leg B: float milliseconds round; the degenerates refuse by name
    p = attempt_payload(
        mechanism="t", fingerprint="fp", outcome="solved",
        residuals_before=1, residuals_after=0,
        obligations_before=1, obligations_after=0,
        wall_ms=12.4, model_calls=1, validation_calls=1)
    assert p["wall_ms"] == 12 and isinstance(p["wall_ms"], int)
    for bad in (float("nan"), float("inf"), -3, True):
        with pytest.raises(ValueError, match="non-negative"):
            attempt_payload(
                mechanism="t", fingerprint="f", outcome="solved",
                residuals_before=0, residuals_after=0,
                obligations_before=0, obligations_after=0,
                wall_ms=bad, model_calls=0, validation_calls=0)
    # int rides unchanged (control)
    p2 = attempt_payload(
        mechanism="t", fingerprint="fp", outcome="solved",
        residuals_before=0, residuals_after=0,
        obligations_before=0, obligations_after=0,
        wall_ms=12, model_calls=0, validation_calls=0)
    assert p2["wall_ms"] == 12

    # digest_of_strings(None) is the empty digest (pre-fix: TypeError)
    assert digest_of_strings(None) == digest_of_strings(())
