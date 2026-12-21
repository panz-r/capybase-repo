"""A restored line is a candidate, not an edit of a validated answer.

The intent-coverage repair puts back a line the model's answer dropped.
It used to splice the restored text over the accepted answer: the
validation kept on the outcome still described the answer, and the
answer itself was gone when a later gate refused the restored text (a
restored enumerator redeclared, and the build failed on a candidate the
model never wrote).

The restored text is a second candidate now. It passes the same unit
validation before it can replace the answer, and the validation returned
beside it is its own. The answer is kept for the step. A whole-file gate
that refuses the restored buffer sends it to the repair doors, as any
failed buffer goes; when the gate still fails on what the doors leave,
the run loop's first rung gives the answer its turn through the same
gate. When the doors are the file gate's own and every one declines,
the answer has its turn there, before the step escalates — no run loop
runs for a step that escalates at the file gate. Of the two lines, the
first to pass is the one that stands.
"""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from capybase.conflict_model import CandidateResolution, ConflictSide, ConflictUnit

REPO = Path(__file__).resolve().parents[1]

_BASE = "void f() {\n    int x = 1;\n    int y = 2;\n}\n"
_CURRENT = "void f() {\n    int x = 1;\n    int y = 2;\n    int z = 3;\n}\n"
_REPLAYED = "void f() {\n    int x = 10;\n    int y = 2;\n}\n"
#: the answer took the replayed side's edit and dropped current's addition
_ANSWER = "void f() {\n    int x = 10;\n    int y = 2;\n}\n"


def _unit(uid="f:1:0"):
    return ConflictUnit(
        session_id="s", step_index=0, path="f.cpp", language="cpp",
        conflict_type="UU", unit_id=uid, unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=_BASE),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=_CURRENT),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=_REPLAYED),
        original_worktree_text=_BASE, marker_span=(0, 3),
        structural_metadata={},
    )


def _candidate(text, uid="f:1:0", provenance="plain_llm"):
    return CandidateResolution(
        candidate_id=uid + ":c1", unit_id=uid, model_name="test",
        prompt_version="test", resolved_text=text, provenance=provenance,
    )


def _orch(verify):
    """A bare orchestrator whose unit validation is ``verify``."""
    from capybase.config import Config
    from capybase.orchestrator import Orchestrator
    orch = object.__new__(Orchestrator)
    orch.config = Config()
    events = []
    orch.journal = SimpleNamespace(
        emit=lambda et, payload, **kw: events.append((et, payload, kw)),
        store_validation=lambda *a, **kw: None)
    orch.step = 0
    orch.verification = SimpleNamespace(verify=verify)
    return orch, events


def _verdict(passed, mark):
    return SimpleNamespace(passed=passed, mark=mark,
                           hard_failures=[] if passed else [
                               SimpleNamespace(message="unbalanced")],
                           warnings=[], features={})


def test_a_restored_text_the_validation_refuses_never_replaces_the_answer():
    """The restoration derives its text; the unit validation judges it
    as it judged the answer. A refusal leaves the answer and its
    validation as they were, and names the refusal in the journal."""
    orch, events = _orch(lambda unit, cand: _verdict(False, "restored"))
    answer = _candidate(_ANSWER)
    first = _verdict(True, "answer")
    cand, validation = orch._try_intent_coverage_repair(_unit(), answer, first)
    assert cand is answer and validation is first
    assert "int z = 3;" not in cand.resolved_text
    assert getattr(orch, "_restorations", {}) == {}
    declined = [e for e in events if e[0] == "intent_coverage_repair_declined"]
    assert len(declined) == 1
    assert declined[0][1]["reason"] == (
        "the restored text failed the unit validation: unbalanced")


def test_the_validation_beside_a_restored_text_is_its_own():
    """A restored text that passes replaces the answer, and the pair that
    comes back is the restored candidate with its own validation — never
    the answer's verdict beside another text. The answer waits in the
    step's stash with the validation it had."""
    orch, events = _orch(lambda unit, cand: _verdict(True, "restored"))
    answer = _candidate(_ANSWER)
    first = _verdict(True, "answer")
    cand, validation = orch._try_intent_coverage_repair(_unit(), answer, first)
    assert cand is not answer and "int z = 3;" in cand.resolved_text
    assert cand.provenance == "plain_llm+intent_coverage"
    assert validation is not first and validation.mark == "restored"
    kept = orch._restorations["f:1:0"]
    assert kept["candidate"] is answer and kept["validation"] is first
    fired = [e for e in events if e[0] == "intent_coverage_repair"]
    assert len(fired) == 1 and fired[0][1]["lines_diff"] == 1
    validated = [e for e in events if e[0] == "candidate_validated"]
    assert len(validated) == 1          # the restored text's own record


def test_a_deterministic_candidate_is_not_restored():
    """The restoration is for a model's answer; a deterministic
    mechanism's candidate is returned as it came, unvalidated again."""
    calls = []
    orch, events = _orch(lambda unit, cand: calls.append(cand))
    det = _candidate(_ANSWER, provenance="deterministic_structural")
    first = _verdict(True, "first")
    assert orch._try_intent_coverage_repair(_unit(), det, first) == (det, first)
    assert calls == [] and events == []

#: the buffer as the restoration left it: the answer with the line put back
_RESTORED = _ANSWER.replace("    int y = 2;\n", "    int y = 2;\n    int z = 3;\n")


def _line(tmp_path, *, gate=(True,), verify=None):
    """A bare orchestrator for the answer's line, with one unit standing
    with a restoration, its answer in the stash, and the file on disk
    holding the restored buffer. ``gate`` scripts the re-gate's verdicts
    and ``verify`` the whole-file gauntlet's (passing by default)."""
    from capybase.config import Config
    from capybase.orchestrator import Orchestrator
    from capybase.unit_outcomes import StepResult, UnitOutcome

    orch = object.__new__(Orchestrator)
    orch.config = Config()
    events = []
    orch.journal = SimpleNamespace(
        emit=lambda et, payload, **kw: events.append((et, payload, kw)),
        store_validation=lambda *a, **kw: None)
    orch.step = 0
    # the answer's landing writes through the git backend's
    # write_worktree_file; the fake answers it with a plain write
    orch.git = SimpleNamespace(
        repo=str(tmp_path),
        write_worktree_file=lambda path, data:
        (tmp_path / path).write_bytes(data))
    orch.verdicts = list(verify or [])
    orch.verification = SimpleNamespace(
        verify=lambda unit, cand: _verdict(True, "x"),
        verify_file=lambda *a, **kw: _verdict(
            orch.verdicts.pop(0) if orch.verdicts else True, "wf"))
    orch.gates = list(gate)
    orch.records = []
    orch._micro_patched_paths = []
    orch._micro_re_gate = lambda result, **kw: orch.gates.pop(0)
    orch._record_resolution_attempt = lambda ou, **kw: orch.records.append(
        (ou.unit.unit_id, kw["decision"]))
    (tmp_path / "f.cpp").write_text(_RESTORED)
    restored = _candidate(_RESTORED, provenance="plain_llm+intent_coverage")
    answer = _candidate(_ANSWER)
    ou = UnitOutcome(unit=_unit(), accepted=restored, validation="restored")
    orch._restorations = {"f:1:0": {"candidate": answer, "validation": "answer"}}
    return orch, StepResult(step_index=0, outcomes=[ou]), events



def _events_of(events, name):
    return [e for e in events if e[0] == name]


def test_the_answers_land_through_the_gate_when_the_restored_line_failed(tmp_path):
    """The gate failed on the restored buffer and the doors left it
    standing. The answer is composed, judged by the whole-file gauntlet,
    written and let through the same gate; a pass lands it with its own
    validation beside it, and its entry leaves the stash: asked once."""
    orch, result, events = _line(tmp_path)
    assert orch._try_answer_line(result) is True
    ou, = result.outcomes
    assert ou.accepted.resolved_text == _ANSWER
    assert ou.validation == "answer"
    assert (tmp_path / "f.cpp").read_text() == _ANSWER
    assert orch._micro_patched_paths == ["f.cpp"]
    assert orch.records == [("f:1:0", "accept")]
    assert orch._restorations == {}
    landed = _events_of(events, "answer_line_landed")
    assert len(landed) == 1 and landed[0][1]["units"] == ["f:1:0"]
    assert _events_of(events, "answer_line_declined") == []


def test_an_answer_the_gate_refuses_puts_the_restored_line_back(tmp_path):
    """The gate still fails on the answer's buffer: the file, the outcome
    and its validation go back as they stood, the refusal is journaled by
    its stage, and the answer is not asked about again."""
    orch, result, events = _line(tmp_path, gate=(False,))
    assert orch._try_answer_line(result) is False
    ou, = result.outcomes
    assert ou.accepted.resolved_text == _RESTORED
    assert ou.validation == "restored"
    assert (tmp_path / "f.cpp").read_text() == _RESTORED
    assert orch._micro_patched_paths == []
    assert ("f:1:0", "accept") in orch.records
    assert ("f:1:0", "skip") in orch.records
    assert orch._restorations == {}
    declined = _events_of(events, "answer_line_declined")
    assert [(e[1]["stage"], e[1]["reason"]) for e in declined] == [
        ("gate", "the gate still fails")]
    assert orch._try_answer_line(result) is False       # once
    assert len(_events_of(events, "answer_line_declined")) == 1


def test_an_answer_the_whole_file_gauntlet_refuses_is_never_gated(tmp_path):
    """The gauntlet judges the answer's buffer from disk and puts the file
    back; one it refuses is not written for the gate."""
    orch, result, events = _line(tmp_path, verify=[False])
    assert orch._try_answer_line(result) is False
    assert orch.gates == [True]                        # the gate never ran
    assert (tmp_path / "f.cpp").read_text() == _RESTORED
    assert result.outcomes[0].accepted.resolved_text == _RESTORED
    declined, = _events_of(events, "answer_line_declined")
    assert (declined[1]["stage"], declined[1]["reason"]) == ("verify", "unbalanced")


def test_a_unit_a_later_mechanism_replaced_is_not_asked_about(tmp_path):
    """A later mechanism may have replaced a unit's restored candidate.
    Its stash entry is stale: the candidate standing is kept, the entry
    goes, and nothing is gated."""
    orch, result, events = _line(tmp_path)
    later = _candidate(_ANSWER, provenance="deterministic_structural")
    result.outcomes[0].accepted = later
    assert orch._try_answer_line(result) is False
    assert result.outcomes[0].accepted is later
    assert orch._restorations == {} and events == []


def test_no_restoration_standing_is_no_line(tmp_path):
    orch, result, events = _line(tmp_path)
    orch._restorations = {}
    assert orch._try_answer_line(result) is False and events == []
    orch._restorations = {"f:1:0": {"candidate": _candidate(_ANSWER),
                                     "validation": "answer"}}
    result.outcomes[0].superseded = True
    assert orch._try_answer_line(result) is False
    assert orch._restorations == {}                # the entry was stale


def test_the_answer_line_is_the_ladders_first_rung():
    """The wiring: the run loop asks for the answer's line before any
    repair rung, and the per-file loop no longer hands the answers back
    at its whole-file gate."""
    src = (REPO / "src/capybase/orchestrator.py").read_text()
    assert "_revert_restorations" not in src
    i = src.index("if self._try_answer_line(result):")
    assert i < src.index("and self._try_micro_cegis(result)):")
    assert i < src.index("self._try_stall_frame_fork(result):")
    assert i < src.index("self._try_reopen_composed(result):")
    # the gate-failure ladder alone calls it
    assert src.count("self._try_answer_line(result)") == 1


def _at_the_file_gate(orch, result):
    """The file gate's seat, asked for the file's standing pair."""
    ou, = result.outcomes
    return orch._answer_line_at_file_gate(
        result, "f.cpp", [(ou.unit, ou.accepted)], _BASE)


def test_the_answers_get_their_turn_at_the_file_gates_last_door(tmp_path):
    """Every repair door of the file gate declined the restored buffer.
    The answer is composed and judged by the same whole-file gauntlet,
    from disk. A pass comes back as the pairs, the buffer, the spans and
    the validation for the caller to carry on with, the answer left
    written and the outcome standing with it and its own validation. No
    gate runs here: the test gate judges the step once staged, as it
    does any file's."""
    orch, result, events = _line(tmp_path)
    got = _at_the_file_gate(orch, result)
    assert got is not None
    landed, buffer, spans, val = got
    ou, = result.outcomes
    assert landed == [(ou.unit, ou.accepted)]
    assert ou.accepted.resolved_text == _ANSWER and ou.validation == "answer"
    assert (buffer, spans) == (_ANSWER, [((0, 3), _ANSWER)])
    assert val.passed is True and val.mark == "wf"
    assert (tmp_path / "f.cpp").read_text() == _ANSWER
    assert orch.records == [("f:1:0", "accept")]
    assert orch._restorations == {} and orch.gates == [True]
    landed_ev, = _events_of(events, "answer_line_landed")
    assert (landed_ev[1]["stage"], landed_ev[1]["units"]) == (
        "file_gate", ["f:1:0"])
    assert _events_of(events, "answer_line_declined") == []


def test_an_answer_the_file_gate_refuses_leaves_the_restored_line_standing(
        tmp_path):
    """The gauntlet refuses the answer's buffer from disk and the file goes
    back: the restored line stands for the escalation, the outcome keeps
    the restoration and its validation, and the refusal is journaled by
    its stage. The answer is not asked about again."""
    orch, result, events = _line(tmp_path, verify=[False])
    ou, = result.outcomes
    restored = ou.accepted
    assert _at_the_file_gate(orch, result) is None
    assert ou.accepted is restored and ou.validation == "restored"
    assert (tmp_path / "f.cpp").read_text() == _RESTORED
    assert orch.records == [] and orch._restorations == {}
    declined, = _events_of(events, "answer_line_declined")
    assert (declined[1]["stage"], declined[1]["reason"]) == (
        "verify", "unbalanced")
    assert _at_the_file_gate(orch, result) is None        # once
    assert len(_events_of(events, "answer_line_declined")) == 1


def test_a_replaced_unit_is_not_asked_about_at_the_file_gate(tmp_path):
    """The unit's standing candidate is a later mechanism's: its stash
    entry is stale, goes, and nothing is composed or journaled."""
    orch, result, events = _line(tmp_path)
    ou, = result.outcomes
    later = _candidate(_ANSWER, provenance="deterministic_structural")
    assert orch._answer_line_at_file_gate(
        result, "f.cpp", [(ou.unit, later)], _BASE) is None
    assert events == [] and orch._restorations == {}
    assert (tmp_path / "f.cpp").read_text() == _RESTORED
    # and with no restoration on the step there is no line at all
    orch, result, events = _line(tmp_path)
    orch._restorations = {}
    assert _at_the_file_gate(orch, result) is None and events == []


def test_a_spanless_unit_in_the_file_s_pairs_is_left_out_of_the_splice(
        tmp_path):
    """The file's standing pairs can hold a whole-file unit, which has no
    marker span and nothing to compose in the marker text. The run loop's
    answer line leaves such a pair out. The file gate's seat composed it,
    the splicer raised on the missing span, and the answer declined with
    the raise for its reason instead of being judged."""
    orch, result, events = _line(tmp_path)
    ou, = result.outcomes
    spanless = _unit("f:wf").model_copy(
        update={"marker_span": None, "unit_kind": "whole_file"})
    pairs = [(ou.unit, ou.accepted), (spanless, _candidate(_CURRENT, "f:wf"))]
    got = orch._answer_line_at_file_gate(result, "f.cpp", pairs, _BASE)
    assert got is not None, _events_of(events, "answer_line_declined")
    landed, buffer, spans, val = got
    # the file's pairs: the restored unit's re-pointed to its answer,
    # the whole-file unit's as it stands
    assert landed[0] == (ou.unit, ou.accepted)
    assert ou.accepted.resolved_text == _ANSWER
    assert landed[1] == pairs[1]
    assert (buffer, spans) == (_ANSWER, [((0, 3), _ANSWER)])
    assert _events_of(events, "answer_line_declined") == []


def test_the_answer_line_holds_at_the_file_gates_last_door_too():
    """The wiring: the seat is asked once, at the file gate's escalation
    exit — after the ship gate's final probe re-judged the shipped buffer
    — and a pass carries the file on: the pairs, the escalation lifted."""
    src = (REPO / "src/capybase/orchestrator.py").read_text()
    assert src.count("self._answer_line_at_file_gate(") == 1
    k = src.index("_answer = self._answer_line_at_file_gate(")
    assert src.index('"ship_gate_final_probe"') < k
    exit_i = src.index("# s27-71 (fifth-pass A3): same as the Phase-1")
    assert k < exit_i
    between = src[k:exit_i]
    assert "accepted_by_path[path] = accepted" in between
    assert "result.escalated = False" in between


def test_every_accept_seat_records_the_pair():
    """The three seats that accept a model's answer take the candidate
    and its validation together, and put that validation on the outcome
    beside the candidate; no seat swaps the text alone any more."""
    src = (REPO / "src/capybase/orchestrator.py").read_text()
    assert "cand = self._try_intent_coverage_repair(" not in src
    seats, i = [], 0
    while True:
        i = src.find("= self._try_intent_coverage_repair(", i)
        if i < 0:
            break
        seats.append(src[i:i + 260])
        i += 1
    assert len(seats) == 3
    for seat in seats:
        assert "outcome.accepted = cand" in seat, seat[:120]
        assert "outcome.validation = validation" in seat, seat[:120]


def test_the_funnels_vocabulary_knows_each_event():
    """A refusal, a reversion and a declined answer are outcomes a reader of the attribution
    funnel must see: both names are in its vocabulary, so each lands in
    its rung capture with the reason, never in the quarantine bucket."""
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "af_restoration", REPO / "scripts" / "attribution_funnel.py")
    af = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(af)
    assert {"intent_coverage_repair_declined", "restoration_reverted",
            "answer_line_declined"} <= af._FUNNEL_EVENTS
    events = [
        {"seq": 1, "event_type": "intent_coverage_repair_declined",
         "payload": {"reason": "the restored text failed the unit validation: x"}},
        {"seq": 2, "event_type": "restoration_reverted",
         "payload": {"units": ["f:1:0"],
                     "reason": "the whole-file gate failed on the restored text: y"}},
        {"seq": 3, "event_type": "answer_line_declined",
         "payload": {"units": ["f:1:0"], "stage": "gate",
                     "reason": "the gate still fails"}},
    ]
    fun = af.build_funnel("case", events)
    captured = {(r["event"], r["head"]) for r in fun["rung_events"]}
    assert captured == {
        ("intent_coverage_repair_declined",
         "the restored text failed the unit validation: x"),
        ("restoration_reverted",
         "the whole-file gate failed on the restored text: y"),
        ("answer_line_declined", "the gate still fails")}
    assert fun["quarantine"] == []


def test_a_verification_that_raises_names_the_refusal():
    """The restored text's verification raising is a refusal too. It
    handed back the answer in silence, while the two arms beside it —
    nothing restored, the restored text refused — each journal."""
    def _raise(unit, cand):
        raise RuntimeError("the verifier is down")

    orch, events = _orch(_raise)
    answer = _candidate(_ANSWER)
    first = _verdict(True, "answer")
    cand, validation = orch._try_intent_coverage_repair(_unit(), answer, first)
    assert cand is answer and validation is first
    declined = [e for e in events if e[0] == "intent_coverage_repair_declined"]
    assert len(declined) == 1, [e[0] for e in events]
    assert "the verifier is down" in declined[0][1]["reason"]
