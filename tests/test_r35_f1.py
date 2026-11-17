"""R35-F1 — the add/add intent consult: an empty-base file (both
sides created it) is a genuinely open intent question; one bounded
choice, a confident take replaces the buffer with that side's
wholesale construction, else the structural answer stands. The R32-F2
wire template; the census: 51 corpus cases, oracle one-side-verbatim
in 47/51, both observed landings missed in OPPOSITE directions."""

from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.test_composition_guard_r31 import _events, _orch

CUR_FILE = "# current's construction\ndef f():\n    return 1\n"
REP_FILE = "# replayed's construction\ndef f():\n    return 2\n"
# the structural landing: a Frankenstein compose (both sides' entities)
STRUCTURAL = ("# current's construction\n# replayed's construction\n"
              "def f():\n    return 1\n    return 2\n")


def _add_add_world():
    """An add/add unit (empty base, both sides real) with the
    extraction-time stash set and a structural buffer landed."""
    from capybase.conflict_model import ConflictSide, ConflictUnit
    from capybase.orchestrator import CandidateResolution
    unit = ConflictUnit(
        session_id="s", step_index=1, path="new.py", language="python",
        unit_id="new.py:1:0", marker_span=(0, 4),
        base=ConflictSide(label="BASE", text=""),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE",
                             text=CUR_FILE),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE",
                              text=REP_FILE),
        original_worktree_text=STRUCTURAL)
    cand = CandidateResolution(
        candidate_id="c0", unit_id="new.py:1:0", model_name="structural",
        prompt_version="v", resolved_text=STRUCTURAL)
    return unit, cand


def _stash(orch):
    orch._step_file_sides = {"new.py": {
        "current": CUR_FILE, "replayed": REP_FILE, "base": ""}}


def test_r35f1_due_law():
    """Empty base + both sides real -> due; a base, a one-empty side,
    or no sides -> not due."""
    from capybase.composition_guard import add_add_due
    assert add_add_due({"current": CUR_FILE, "replayed": REP_FILE,
                        "base": ""}) is not None
    assert add_add_due({"current": CUR_FILE, "replayed": REP_FILE,
                        "base": "x\n"}) is None
    assert add_add_due({"current": "", "replayed": REP_FILE,
                        "base": ""}) is None
    assert add_add_due(None) is None


def test_r35f1_confident_take_replaces_the_structural_answer(
        tmp_path, monkeypatch):
    """R35-F1 (fails pre-fix — no consult existed): a confident
    take_replayed replaces the Frankenstein compose with the
    replayed side's wholesale construction; the journal carries
    add_add_file_taken."""
    from capybase.orchestrator import StepResult
    import capybase.decisions as _dec
    unit, cand = _add_add_world()
    orch = _orch(tmp_path, "r35f1-take")
    orch.config.features.add_add_consult = True
    _stash(orch)

    def _fake_ask(client, question, unit_key=None):
        # RR42-40's sweep: the `or True` defused this check — the consult
        # must actually be the add/add question
        assert "add_add" in question.key
        return SimpleNamespace(
            ok=True,
            answer=SimpleNamespace(choice="take_replayed_file",
                                   probabilities=None))
    monkeypatch.setattr(_dec, "ask_question", _fake_ask)
    orch._write_and_stage(
        "new.py", STRUCTURAL, StepResult(step_index=1),
        accepted=[(unit, cand)])
    evs = _events(orch, "add_add_file_taken")
    assert len(evs) == 1 and evs[0]["action"] == "wholesale_replayed"
    on_disk = (Path(orch.git.repo) / "new.py").read_text()
    assert on_disk == REP_FILE


def test_r35f1_abstain_keeps_the_structural_answer(tmp_path, monkeypatch):
    """NONE_OF_THE_ABOVE (a real weave) or an abstaining seat leaves
    today's answer byte-identical — declined, journaled."""
    from capybase.orchestrator import StepResult
    import capybase.decisions as _dec
    unit, cand = _add_add_world()
    orch = _orch(tmp_path, "r35f1-none")
    orch.config.features.add_add_consult = True
    _stash(orch)

    def _fake_ask(client, question, unit_key=None):
        return SimpleNamespace(ok=True, answer=None)
    monkeypatch.setattr(_dec, "ask_question", _fake_ask)
    orch._write_and_stage(
        "new.py", STRUCTURAL, StepResult(step_index=1),
        accepted=[(unit, cand)])
    assert len(_events(orch, "add_add_consult_declined")) == 1
    assert (Path(orch.git.repo) / "new.py").read_text() == STRUCTURAL


def test_r35f1_wire_failure_never_touches_the_write(
        tmp_path, monkeypatch):
    from capybase.orchestrator import StepResult
    import capybase.decisions as _dec
    unit, cand = _add_add_world()
    orch = _orch(tmp_path, "r35f1-wire")
    orch.config.features.add_add_consult = True
    _stash(orch)

    def _boom(client, question, unit_key=None):
        raise RuntimeError("endpoint down")
    monkeypatch.setattr(_dec, "ask_question", _boom)
    orch._write_and_stage(
        "new.py", STRUCTURAL, StepResult(step_index=1),
        accepted=[(unit, cand)])
    evs = _events(orch, "add_add_consult_declined")
    assert len(evs) == 1 and evs[0]["asked"] is False
    assert (Path(orch.git.repo) / "new.py").read_text() == STRUCTURAL


def test_r35f1_flag_and_shape_gate_the_seam(tmp_path):
    """Flag off, or the file not add/add (a base exists) -> no ask,
    no events, the answer stands."""
    from capybase.orchestrator import StepResult
    unit, cand = _add_add_world()
    orch = _orch(tmp_path, "r35f1-off")
    # graduated 2026-11-17: the flag-off control arm is explicit
    orch.config.features.add_add_consult = False
    _stash(orch)
    orch._write_and_stage(
        "new.py", STRUCTURAL, StepResult(step_index=1),
        accepted=[(unit, cand)])
    assert _events(orch, "add_add_consult_declined") == []
    assert _events(orch, "add_add_file_taken") == []

    orch2 = _orch(tmp_path, "r35f1-shape")
    orch2.config.features.add_add_consult = True
    orch2._step_file_sides = {"new.py": {
        "current": CUR_FILE, "replayed": REP_FILE, "base": "old\n"}}
    orch2._write_and_stage(
        "new.py", STRUCTURAL, StepResult(step_index=1),
        accepted=[(unit, cand)])
    assert _events(orch2, "add_add_consult_declined") == []
    assert (Path(orch2.git.repo) / "new.py").read_text() == STRUCTURAL


def test_r35f1_already_taken_side_is_a_no_op(tmp_path, monkeypatch):
    """When the landed buffer IS already the chosen side verbatim, the
    take is a journaled no-op (already_<side>) — never a rewrite."""
    from capybase.orchestrator import StepResult
    import capybase.decisions as _dec
    unit, cand = _add_add_world()
    orch = _orch(tmp_path, "r35f1-noop")
    orch.config.features.add_add_consult = True
    _stash(orch)

    def _fake_ask(client, question, unit_key=None):
        return SimpleNamespace(
            ok=True, answer=SimpleNamespace(
                choice="take_current_file", probabilities=None))
    monkeypatch.setattr(_dec, "ask_question", _fake_ask)
    orch._write_and_stage(
        "new.py", CUR_FILE, StepResult(step_index=1),
        accepted=[(unit, cand)])
    evs = _events(orch, "add_add_consult_declined")
    assert len(evs) == 1 and evs[0]["action"] == "already_current"
    assert (Path(orch.git.repo) / "new.py").read_text() == CUR_FILE
