"""A seat that declines a unit journals one line and keeps nothing. Each
such seat built a UnitOutcome for the recorder to append to and threw it
away; the line is now written through one method, and the throwaway is
built once, inside it."""
from __future__ import annotations

import ast
import inspect
from pathlib import Path
from types import SimpleNamespace as NS

from tests.test_side_take_reopen import _unit


def _throwaway_calls(tree):
    """Recorder calls made on a UnitOutcome built for them alone."""
    return [n for n in ast.walk(tree)
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
            and n.func.attr == "_record_resolution_attempt" and n.args
            and isinstance(n.args[0], ast.Call)
            and getattr(n.args[0].func, "id", None) == "UnitOutcome"]


def test_the_throwaway_outcome_is_built_in_one_place():
    import capybase
    from capybase.orchestrator import Orchestrator
    root = Path(capybase.__file__).parent
    seat = next(n for n in ast.walk(ast.parse(inspect.getsource(Orchestrator)))
                if isinstance(n, ast.FunctionDef) and n.name == "_record_decline")
    others = []
    for path in sorted(root.rglob("*.py")):
        if path.name == "orchestrator.py":
            continue
        others += [f"{path.name}:{n.lineno}"
                   for n in _throwaway_calls(ast.parse(path.read_text()))]
    assert others == []
    (only,) = _throwaway_calls(ast.parse(inspect.getsource(Orchestrator)))
    assert seat.lineno < only.lineno <= seat.end_lineno
    assert seat.end_lineno is not None


def test_the_decline_record_is_the_line_the_recorder_wrote():
    from capybase.orchestrator import Orchestrator, UnitOutcome
    orch = object.__new__(Orchestrator)
    orch.step = 3
    events = []
    orch.journal = NS(emit=lambda *a, **k: events.append((a, k)))
    unit = _unit()
    orch._record_decline(unit, mechanism="structural", reason="no rule applied")
    orch._record_resolution_attempt(
        UnitOutcome(unit=unit), mechanism="structural",
        decision="skip", reason="no rule applied")
    assert events[0] == events[1]
    (args, kw) = events[0]
    assert args == ("resolution_attempt", {
        "mechanism": "structural", "decision": "skip",
        "reason": "no rule applied", "candidate_id": None})
    assert kw["step_index"] == 3 and kw["path"] == "lib.py"
