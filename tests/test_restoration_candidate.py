"""A restored line is a candidate, not an edit of a validated answer.

The intent-coverage repair puts back a line the model's answer dropped.
It used to splice the restored text over the accepted answer: the
validation kept on the outcome still described the answer, and the
answer itself was gone when a later gate refused the restored text (a
restored enumerator redeclared, and the build failed on a candidate the
model never wrote).

The restored text is a second candidate now. It passes the same unit
validation before it can replace the answer, the validation returned
beside it is its own, and the answer waits for the step: a whole-file
gate that fails on the restored text hands the answer back to the loop
head, which judges it through the same gate.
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


def test_a_whole_file_gate_failure_puts_the_answers_back():
    """Two units, one of them restored. The failed gate's verdict sends
    back the list with the model's answer where the restored text stood
    and the other unit's candidate untouched. It happens once: the
    entries leave the stash with the list, so a gate that fails on the
    answers too never asks again."""
    orch, events = _orch(lambda unit, cand: _verdict(True, "x"))
    restored = _candidate(
        _ANSWER.replace("    int y = 2;\n", "    int y = 2;\n    int z = 3;\n"),
        provenance="plain_llm+intent_coverage")
    answer = _candidate(_ANSWER)
    other = _candidate("int other;\n", uid="f:1:1")
    orch._restorations = {"f:1:0": {"candidate": answer, "validation": "V"}}
    gate = SimpleNamespace(hard_failures=[SimpleNamespace(message="redeclaration")])
    back = orch._revert_restorations(
        [(_unit(), restored), (_unit("f:1:1"), other)], gate)
    assert [(u.unit_id, c) for u, c in back] == [("f:1:0", answer), ("f:1:1", other)]
    reverted = [e for e in events if e[0] == "restoration_reverted"]
    assert len(reverted) == 1
    assert reverted[0][1]["units"] == ["f:1:0"]
    assert reverted[0][1]["reason"] == (
        "the whole-file gate failed on the restored text: redeclaration")
    assert reverted[0][2]["path"] == "f.cpp"
    assert orch._revert_restorations(back, gate) is None
    assert len([e for e in events if e[0] == "restoration_reverted"]) == 1


def test_an_entry_whose_unit_moved_on_is_dropped_not_reverted():
    """A later mechanism may have replaced a unit's restored candidate.
    Its stash entry is stale: the candidate standing is kept, and the
    entry goes so the gate is not asked about it again."""
    orch, events = _orch(lambda unit, cand: _verdict(True, "x"))
    later = _candidate(_ANSWER, provenance="deterministic_structural")
    orch._restorations = {"f:1:0": {"candidate": _candidate(_ANSWER),
                                     "validation": "V"}}
    gate = SimpleNamespace(hard_failures=[])
    assert orch._revert_restorations([(_unit(), later)], gate) is None
    assert orch._restorations == {} and events == []


def test_the_whole_file_loop_head_gives_the_answers_their_turn():
    """The wiring: the per-file loop, its validation failed, asks for the
    answers back before any repair door — and hands the list to its own
    head, which composes and validates it."""
    src = (REPO / "src/capybase/orchestrator.py").read_text()
    door = ("if not file_validation.passed:\n"
            "                        _unrestored = self._revert_restorations(\n"
            "                            accepted, file_validation)\n"
            "                        if _unrestored is not None:\n"
            "                            accepted = _unrestored\n"
            "                            accepted_by_path[path] = accepted\n"
            "                            continue\n")
    assert src.count(door) == 1
    # ahead of the first door that reads the failed verdict
    assert (src.index(door)
            < src.index("_inj_revert = self._journal_inject_outcome("))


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


def test_the_funnels_vocabulary_knows_both_events():
    """A refusal and a reversion are outcomes a reader of the attribution
    funnel must see: both names are in its vocabulary, so each lands in
    its rung capture with the reason, never in the quarantine bucket."""
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "af_restoration", REPO / "scripts" / "attribution_funnel.py")
    af = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(af)
    assert {"intent_coverage_repair_declined", "restoration_reverted"} <= af._FUNNEL_EVENTS
    events = [
        {"seq": 1, "event_type": "intent_coverage_repair_declined",
         "payload": {"reason": "the restored text failed the unit validation: x"}},
        {"seq": 2, "event_type": "restoration_reverted",
         "payload": {"units": ["f:1:0"],
                     "reason": "the whole-file gate failed on the restored text: y"}},
    ]
    fun = af.build_funnel("case", events)
    captured = {(r["event"], r["head"]) for r in fun["rung_events"]}
    assert captured == {
        ("intent_coverage_repair_declined",
         "the restored text failed the unit validation: x"),
        ("restoration_reverted",
         "the whole-file gate failed on the restored text: y")}
    assert fun["quarantine"] == []
