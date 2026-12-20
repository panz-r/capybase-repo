"""The boundary-glue arm journals ONE decline per engagement.

When the arm derives a compiling variant and the whole-file gate
refuses it, the refusal is the decline (``gate_rejected``). A second
event claiming no compiling variant existed contradicts the first —
the gate saw a compiling variant. The decline that names the
derivation's emptiness belongs in the derivation's own branch.
"""
from pathlib import Path
from types import SimpleNamespace as NS

from capybase.conflict_model import (
    CandidateResolution,
    ConflictSide,
    ConflictUnit,
)
from capybase.orchestrator import Orchestrator
from capybase.verification import VerificationFailure

PATH = "a.py"
# The assembly fails to compile and the glue arm's delete-the-opener
# variant compiles — the derivation has a variant, the gate refuses it.
BAD = 'x = 1\ns = """abc\ndef f(x):\n    return 1\n'


class _Journal:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict]] = []

    def emit(self, name, payload=None, **kw):
        self.events.append((name, dict(payload or {})))


def _unit():
    return ConflictUnit(
        session_id="s", step_index=1, path=PATH, language="python",
        conflict_type="UU", unit_id=f"{PATH}:1:0", unit_kind="whole_file",
        marker_span=None,
        base=ConflictSide(label="BASE", text=""),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=BAD),
        replayed=ConflictSide(
            label="REPLAYED_COMMIT_SIDE", text=BAD),
        original_worktree_text=BAD, structural_metadata={})


def test_gate_refusal_is_the_only_glue_decline(tmp_path):
    orch = object.__new__(Orchestrator)
    orch.journal = _Journal()
    orch.step = 1
    orch.paths = NS(final=tmp_path / "final")
    orch._micro_stage_sides = lambda p: ({}, "")
    orch.git = NS(repo=str(tmp_path))
    gate_saw = []

    def _gate(path, language, original, spans, **kw):
        gate_saw.append(kw.get("whole_text"))
        return NS(passed=False,
                  hard_failures=[NS(message="the gate refuses")])

    orch.verification = NS(verify_file=_gate)
    unit = _unit()
    cand = CandidateResolution(
        candidate_id="c1", unit_id=unit.unit_id, model_name="m",
        prompt_version="v", resolved_text=BAD)
    out = orch._terminal_path_arms(
        PATH, [(unit, cand)],
        [VerificationFailure(validator="syntax", severity="error",
                             message="SyntaxError: invalid syntax (at line 2)",
                             detail={})])
    assert out is None
    declines = [p for n, p in orch.journal.events
                if n == "terminal_arms_declined"
                and p.get("arm") == "boundary_glue"]
    assert gate_saw, "the glue variant never reached the gate"
    assert len(declines) == 1, (
        f"the gate refusal must be the only glue decline, got: "
        f"{[p.get('reason') for p in declines]}")
    assert declines[0]["reason"] == "gate_rejected"


def test_a_substrate_with_no_whole_text_declines_the_glue_arm_by_name(tmp_path):
    """An accepted deletion splices to nothing: the glue arm has no whole
    text to derive from. It used to skip in silence, where the two
    declines above it each name themselves."""
    orch = object.__new__(Orchestrator)
    orch.journal = _Journal()
    orch.step = 1
    orch.paths = NS(final=tmp_path / "final")
    orch._micro_stage_sides = lambda p: ({}, "")
    orch.git = NS(repo=str(tmp_path))
    gate_saw = []
    orch.verification = NS(
        verify_file=lambda *a, **kw: gate_saw.append(kw.get("whole_text")))
    unit = _unit()
    cand = CandidateResolution(
        candidate_id="c1", unit_id=unit.unit_id, model_name="m",
        prompt_version="v", resolved_text="")          # the deletion side kept
    out = orch._terminal_path_arms(
        PATH, [(unit, cand)],
        [VerificationFailure(validator="syntax", severity="error",
                             message="SyntaxError: invalid syntax (at line 2)",
                             detail={})])
    assert out is None
    assert gate_saw == []
    declines = [p for n, p in orch.journal.events
                if n == "terminal_arms_declined"
                and p.get("arm") == "boundary_glue"]
    assert [p.get("reason") for p in declines] == ["no_splice"], declines
