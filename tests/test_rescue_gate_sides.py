"""A rescue's product is judged by the whole-file gate, and the main gate
holds a merge to what a pristine side already carries: rows of a name, and
dead code, that a side has are not merge-introduced. The gates that re-judge
a rescue's product in the same loop — the ladder's authority gate, the
terminal beam's two, the terminal arms' one, the final deterministic
repair's recheck and the zero-resolution rescue's re-judge — read the
marker-blanked original alone, whose blanking keeps the first side's lines
live and comments the second side's out. A product that kept the second
side's own rows passed the main gate and failed its own recheck.

The file here has one function defined twice in one scope in the replayed
side's arm — the shape of a side's own repeated rows (a compiled test
file's macro rows are the common one). A variable named three times would
not do: that is a warning at the gate, and fails no recheck with or without
the sides. Neither would ``typing.overload`` rows: the finder skips them.
"""

from __future__ import annotations

import ast
import inspect
from types import SimpleNamespace

from capybase import orchestrator as om
from capybase.conflict_model import CandidateResolution, ConflictSide, ConflictUnit
from capybase.orchestrator import Orchestrator
from capybase.verification import ValidationConfig, VerificationEngine

_PATH = "lib/cfg.py"
_HEAD = "def tail():\n    return 0\n\n\n"
_TWICE = (
    "def process(x):\n"
    "    return x\n"
    "\n"
    "\n"
    "def process(x, y):\n"
    "    return x + y\n"
)
_CURRENT = _HEAD + "MODE = 3\n"
_REPLAYED = _HEAD + _TWICE + "\n\nMODE = 2\n"
#: the merge that keeps both sides' work: the replayed side's overloads and
#: the current side's line
_MERGED = _HEAD + _TWICE + "\n\nMODE = 3\n"
_MARKED = (
    _HEAD
    + "<<<<<<< CURRENT\n"       # line 4
    + "MODE = 3\n"
    + "=======\n"
    + _TWICE + "\n\nMODE = 2\n"
    + ">>>>>>> REPLAYED\n"      # line 16
)
_SPAN = (4, 16)


class _RecJournal:
    def __init__(self):
        self.events: list = []

    def emit(self, event, payload, **_kw):
        self.events.append((event, payload))


def _unit(uid="lib/cfg.py:1:0"):
    return ConflictUnit(
        session_id="s", step_index=1, path=_PATH, language="python",
        conflict_type="UU", unit_id=uid, unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=_HEAD + "MODE = 1\n"),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text="MODE = 3\n"),
        replayed=ConflictSide(
            label="REPLAYED_COMMIT_SIDE", text=_TWICE + "\n\nMODE = 2\n"),
        original_worktree_text=_MARKED,
        marker_span=_SPAN,
    )


def _cand(text, cid, provenance="plain_llm"):
    return CandidateResolution(
        candidate_id=cid, unit_id="lib/cfg.py:1:0", model_name="m",
        prompt_version="p", resolved_text=text, provenance=provenance,
        self_reported_confidence=0.9,
    )


def _whole_file_pair(text, cid):
    unit = _unit().model_copy(update={"marker_span": None, "unit_kind": "whole_file"})
    return unit, _cand(text, cid, "deterministic")


def _orch(tmp_path):
    """A bare orchestrator whose file's stage sides are the two texts above
    and whose gate is the real one, recording what each call was handed."""
    orch = object.__new__(Orchestrator)
    orch.journal = _RecJournal()
    orch.step = 1
    orch.git = SimpleNamespace(repo=str(tmp_path))
    orch.config = SimpleNamespace(
        future=SimpleNamespace(enable_defer_model_resolve=False),
        policy=SimpleNamespace(max_whole_file_repair_seconds=1))
    orch._micro_stage_sides = lambda path: (
        {"current": _CURRENT, "replayed": _REPLAYED}, "")
    engine = VerificationEngine.default(ValidationConfig())
    orch.gate_sides: list = []

    def _verify_file(path, language, original, resolutions, **kw):
        orch.gate_sides.append(kw.get("pristine_side_texts"))
        return engine.verify_file(path, language, original, resolutions, **kw)

    orch.verification = SimpleNamespace(verify_file=_verify_file)
    return orch


def _dupes(result):
    return [str(f.message) for f in result.hard_failures
            if f.validator == "duplicate_definition"]


# ---------------------------------------------------------------------------
# the law the gates stand on
# ---------------------------------------------------------------------------


def test_a_side_s_own_rows_are_no_merge_introduction_at_the_gate():
    engine = VerificationEngine.default(ValidationConfig())
    without = engine.verify_file(
        _PATH, "python", _MARKED, [], whole_text=_MERGED)
    assert _dupes(without) and not without.passed
    with_sides = engine.verify_file(
        _PATH, "python", _MARKED, [], whole_text=_MERGED,
        pristine_side_texts=[_CURRENT, _REPLAYED])
    assert with_sides.passed, [str(f.message) for f in with_sides.hard_failures]
    # a row the merge itself added is still the check's own: one more
    # definition than any side carries
    orphan = _MERGED + "\n\ndef process(x, y):\n    return x\n"
    extra = engine.verify_file(
        _PATH, "python", _MARKED, [], whole_text=orphan,
        pristine_side_texts=[_CURRENT, _REPLAYED])
    assert _dupes(extra) and not extra.passed


# ---------------------------------------------------------------------------
# the terminal rescues, each driven through its real method and the real gate
# ---------------------------------------------------------------------------


def test_the_terminal_arms_rescue_a_product_that_keeps_a_side_s_rows(
        tmp_path, monkeypatch):
    orch = _orch(tmp_path)

    def _fake_arm(failures, original, acc, idx):
        return [_whole_file_pair(_MERGED, "a1:pystringfix")], "repaired"

    monkeypatch.setattr(om, "_try_deterministic_pystring_repair", _fake_arm)
    out = orch._terminal_path_arms(_PATH, [(_unit(), _cand("MODE = (\n", "a1"))],
                                   [SimpleNamespace(message="SyntaxError: x")])
    assert out is not None
    assert out[0][1].resolved_text == _MERGED
    assert orch.gate_sides == [[_CURRENT, _REPLAYED]]


def test_the_terminal_beam_s_round_gate_passes_a_product_that_keeps_a_side_s_rows(
        tmp_path, monkeypatch):
    orch = _orch(tmp_path)
    # the assembly is broken, so the pre-check declines and the beam runs
    substrate = [(_unit(), _cand("MODE = (\n", "c0"))]
    beam = [(_unit(), _cand(_TWICE + "\n\nMODE = 3\n", "c0:mc",
                            "deterministic"))]
    monkeypatch.setattr(Orchestrator, "_whole_file_repair",
                        lambda self, *a, **k: beam)
    out = orch._terminal_beam_rescue(
        _PATH, substrate,
        [SimpleNamespace(validator="syntax", severity="error",
                         message="SyntaxError: '(' was never closed")])
    assert out is beam
    kinds = [e for e, _p in orch.journal.events]
    assert kinds == ["terminal_beam_engaged", "beam_assembly_gate_declined"]
    # both gates: the pre-check and the round's
    assert orch.gate_sides == [[_CURRENT, _REPLAYED]] * 2


def test_the_ladder_s_authority_gate_passes_a_product_that_keeps_a_side_s_rows(
        tmp_path):
    orch = _orch(tmp_path)
    rescued = [_whole_file_pair(_MERGED, "u1:sidefix")]
    orch._whole_file_repair = lambda *a, **k: rescued
    escalated = SimpleNamespace(
        deferred_to_ladder=True, unit=_unit("lib/cfg.py:1:7"),
        attempts=[_cand("MODE = (\n", "u1:llm")],
        validation=SimpleNamespace(hard_failures=[
            SimpleNamespace(validator="syntax", message="SyntaxError: x")]))
    out = orch._defer_escalated_units_to_ladder(
        _PATH, [(_unit(), _cand("MODE = (\n", "u0:llm"))], [escalated])
    assert out is rescued
    assert "defer_to_ladder_rescued" in [e for e, _p in orch.journal.events]
    assert orch.gate_sides == [[_CURRENT, _REPLAYED]]


# ---------------------------------------------------------------------------
# the step loop's two rechecks, read from the calls: no test drives the loop
# to either with a product that keeps a side's rows
# ---------------------------------------------------------------------------


def _gates(node):
    return [n for n in ast.walk(node)
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
            and n.func.attr == "verify_file"]


def _sides(gate):
    for key in gate.keywords:
        if key.arg == "pristine_side_texts":
            return ast.unparse(key.value)
    return None


def test_the_step_loop_s_two_rechecks_hand_the_gate_the_sides():
    cls = next(n for n in ast.parse(inspect.getsource(om)).body
               if isinstance(n, ast.ClassDef) and n.name == "Orchestrator")
    step = next(n for n in cls.body
                if isinstance(n, ast.FunctionDef) and n.name == "_resolve_step")
    # the final deterministic repair's recheck: the call assigned to _det_val
    rechecks = [g for node in ast.walk(step) if isinstance(node, ast.Assign)
                and any(isinstance(t, ast.Name) and t.id == "_det_val"
                        for t in node.targets)
                for g in _gates(node)]
    assert len(rechecks) == 1
    assert _sides(rechecks[0]) == "_pristine"
    # the zero-resolution rescue's re-judge: the call under _zm's branch
    rejudges = [g for node in ast.walk(step) if isinstance(node, ast.If)
                and ast.unparse(node.test) == "_zm is not None"
                for g in _gates(node)]
    assert len(rejudges) == 1
    assert _sides(rejudges[0]) == "_pristine"
