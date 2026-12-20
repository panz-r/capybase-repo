"""Five more rescue-product gates judged a repair against the marker-blanked
original alone, where the main gate holds a merge to what a pristine side
already carries: rows of a name, and dead code, that a side has are not
merge-introduced. Three sit in the whole-file repair beam — the p6b rung, the
alternation collapse and the side-consistency rung, whose output is by
construction side-verbatim lines — beside twelve sibling gates that pass the
sides; one is the duplicate weave, the seat that exists for the duplicate
class; one is the whole-side-repair rung's dead-gate re-validation. A repair
that kept a side's own rows failed its own rung's gate, the rung marked
itself tried, and the file escalated with a gate-acceptable repair in hand.

The alternation collapse and the duplicate weave are driven through the real
gate with a product that keeps the replayed side's rows — one function defined
twice in one scope, the rescue-gate file's shape. The other three are read
from the calls: the p6b rung and the dead-gate re-validation need a failure
shape or a dead gate no test drives today, and the side-consistency rung is
C/C++ only, where a configured build command's verdict outranks the
duplicate check the sides baseline serves.
"""

from __future__ import annotations

import ast
import inspect
from types import SimpleNamespace

from capybase import orchestrator as om
from tests.test_rescue_gate_sides import (
    _CURRENT,
    _MARKED,
    _MERGED,
    _PATH,
    _REPLAYED,
    _TWICE,
    _cand,
    _orch,
    _unit,
    _whole_file_pair,
)

_FAILURE = SimpleNamespace(
    message=f"{_PATH}:12:1: error: use of undeclared identifier "
            f"'totally_invented_by_model_zzz'")


def test_the_alternation_collapse_s_gate_passes_a_product_that_keeps_the_rows(
        tmp_path, monkeypatch):
    product = [(_unit(), _cand(_TWICE + "\n\nMODE = 3\n", "u0:altcol",
                               "deterministic"))]
    orch = _orch(tmp_path)
    orch._write_worktree_only = lambda *a, **k: None
    for name in ("_try_gcc_fixit_repair", "_try_duplicate_eradication_repair",
                 "_try_deterministic_cc_repair", "_try_side_consensus_repair"):
        monkeypatch.setattr(om, name, lambda *a, **k: None)
    monkeypatch.setattr(om, "_true_stage_sides", lambda git, path: None)
    monkeypatch.setattr(om, "_try_alternation_collapse",
                        lambda unit, cand, frags: product)
    out = orch._whole_file_repair(
        _PATH, [(_unit(), _cand("MODE = 3\n", "u0:llm"))], _MARKED, [_FAILURE],
        deterministic_only=True)
    assert out == product                       # pre-fix: the collapse declined
    assert "alternation_collapse_applied" in [e for e, _p in
                                              orch.journal.events]
    assert orch.gate_sides[-1] == [_CURRENT, _REPLAYED]


def test_the_dup_weave_s_gate_passes_a_product_that_keeps_the_rows(
        tmp_path, monkeypatch):
    orch = _orch(tmp_path)
    repaired = [_whole_file_pair(_MERGED, "u1:weave")]
    monkeypatch.setattr(om, "_try_duplicate_eradication_repair",
                        lambda *a, **k: repaired)
    out = om._portfolio_dup_weave(
        orch, _PATH, "python", _MARKED, repaired,
        SimpleNamespace(hard_failures=[]))
    assert out is not None and out[0] == _MERGED   # pre-fix: None
    assert orch.gate_sides == [[_CURRENT, _REPLAYED]]


# ---------------------------------------------------------------------------
# the three seats no test drives to its gate, read from the calls
# ---------------------------------------------------------------------------


def _method(name):
    cls = next(n for n in ast.parse(inspect.getsource(om)).body
               if isinstance(n, ast.ClassDef) and n.name == "Orchestrator")
    return next(n for n in cls.body
                if isinstance(n, ast.FunctionDef) and n.name == name)


def _gates(node):
    return [n for n in ast.walk(node)
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
            and n.func.attr == "verify_file"]


def _assigned_sides(method, target, resolutions=None):
    """The source of pristine_side_texts at the gate call whose result is
    assigned to ``target`` and whose resolutions argument is ``resolutions``,
    when given (two seats write the same verdict name)."""
    calls = [g for node in ast.walk(method) if isinstance(node, ast.Assign)
             and any(isinstance(t, ast.Name) and t.id == target
                     for t in node.targets)
             for g in _gates(node)]
    if resolutions is not None:
        calls = [g for g in calls if len(g.args) > 3
                 and ast.unparse(g.args[3]) == resolutions]
    assert len(calls) == 1, (target, len(calls))
    for key in calls[0].keywords:
        if key.arg == "pristine_side_texts":
            return ast.unparse(key.value)
    return None


def test_the_p6b_rung_the_side_consistency_rung_and_the_dead_gate_name_the_sides():
    repair = _method("_whole_file_repair")
    # the beam's own idiom: the step's stage sides, the empty list read as none
    assert _assigned_sides(repair, "_p6b_val") == (
        "[t for t in (self._micro_stage_sides(path)[0] or {}).values() "
        "if t.strip()] or None")
    # the sides the rung read three lines up, when it read any
    assert _assigned_sides(repair, "_sc_val", "_sc_spans") == "_sc_pristine"
    # the sides the whole-side-repair rung probed, in scope at the recheck
    assert _assigned_sides(_method("_try_whole_side_repair_rung"),
                           "_reval") == "[t for t in sides.values() if t.strip()]"
