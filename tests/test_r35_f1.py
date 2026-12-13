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
    """The file not add/add (a base exists) -> no ask, no events, the
    answer stands. ZERO-FLAGS PURGE: the flag-off arm is deleted (no
    off state; the shape arm below carries the seam law)."""
    from capybase.orchestrator import StepResult
    unit, cand = _add_add_world()
    orch = _orch(tmp_path, "r35f1-off")

    orch2 = _orch(tmp_path, "r35f1-shape")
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


def test_add_add_consult_exempts_any_model_made_candidate(tmp_path):
    """(fails pre-fix): the consult still ran the bare model test its
    two sibling seats dropped — model_name == the configured id, or a
    provenance in ("model_context_merge", "model_arity_repair") — the
    second a repair that has since left the tree. A
    candidate from any OTHER LLM mechanism — here a micro_patch_repair
    patch holding the units, provenance stamped, model_name its own —
    passed the exclusion, the consult asked, and a confident
    take_current_file / take_replayed_file would wipe the model's
    build-passed weave with one side's wholesale construction. The
    module-level _model_made law (the configured id OR any LLM
    provenance, base-decomposed) is the exemption, as at the
    composition-fallback and intent-contradiction seats."""
    from capybase.composition_guard import add_add_consult
    from capybase.orchestrator import CandidateResolution

    unit, _ = _add_add_world()
    cand = CandidateResolution(
        candidate_id="c1", unit_id=unit.unit_id, model_name="patcher",
        provenance="micro_patch_repair", prompt_version="v",
        resolved_text=STRUCTURAL)
    orch = _orch(tmp_path, "addadd-model-law")
    _stash(orch)

    out = add_add_consult(orch, "new.py", [(unit, cand)], STRUCTURAL)
    assert out is None
    # the fire gate stands before the door: the consult is not consumed
    assert not getattr(orch, "_add_add_consult_tried", None) or \
        not orch._add_add_consult_tried.register("new.py")
