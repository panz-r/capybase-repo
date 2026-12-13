"""A seat that swallows an exception to decline on says so.

The orchestrator's recovery seats catch everything, set their result to
None and let the run go on: their contract is to decline, never to
break the step. Nine of them wrote nothing, so an AttributeError inside
a fast path read as the fast path's plain decline and the session
silently took the slow path. A decline's reason could not be read
because none was written.

Each such seat now records the exception through one note, an advisory
event under one type with the seat named. The pin is open over the
seats: any try around one of these calls whose handler records nothing
fails it, listed or not.
"""

from __future__ import annotations

import ast
import inspect
from types import SimpleNamespace as NS

from capybase.journal import Journal, exc_text
from capybase.orchestrator import Orchestrator

#: The calls whose failure a seat turns into a decline.
SEAT_CALLS = {
    "_whole_file_repair", "_try_generated_file_take",
    "_try_true_side_portfolio", "_defer_escalated_units_to_ladder",
    "_try_side_takeover_rescue",
    "_try_context_merge",
}


def test_exc_text_names_the_type_and_cuts():
    assert exc_text(RuntimeError("boom")) == "RuntimeError: boom"
    assert exc_text(ValueError("x" * 500), 20) == ("ValueError: " + "x" * 9)[:20]
    # a type is what tells a crash from a decision
    try:
        raise AttributeError("'NoneType' object has no attribute 'text'")
    except AttributeError as exc:
        assert exc_text(exc).startswith("AttributeError: ")


def test_the_note_is_one_advisory_event_naming_the_seat(tmp_path):
    j = Journal.__new__(Journal)
    j.paths = NS(session_id="s", journal=tmp_path / "journal.jsonl")
    j._seq = 0
    j.emit_swallowed(KeyError("units"), seat="context_merge",
                     path="src/a.c")
    (event,) = j.read_events()
    assert event.event_type == "swallowed_exception"
    assert event.path == "src/a.c"
    assert event.payload == {"advisory": True,
                             "reason": "KeyError: 'units'",
                             "seat": "context_merge"}


def test_the_note_never_raises(tmp_path):
    """The note is not allowed to break the seat that swallowed."""
    class _Broken:
        def emit_advisory(self, *a, **k):
            raise OSError(28, "No space left on device")

    Journal.emit_swallowed(_Broken(), RuntimeError("x"), seat="s")
    orch = NS(journal=NS(emit=lambda *a, **k: None))   # a stand-in journal
    Orchestrator._note_swallowed(orch, "s", RuntimeError("x"))


def test_every_seat_around_these_calls_records_what_it_swallowed():
    """Open over the seats: a try around one of the calls whose handler
    records nothing - neither the note nor an event of its own - is a
    decline without a reason, whether or not it is on any list."""
    src = inspect.getsource(Orchestrator)
    silent = []
    for node in ast.walk(ast.parse(src.lstrip())):
        if not isinstance(node, ast.Try):
            continue
        body = ast.Module(body=node.body, type_ignores=[])
        called = {n.func.attr for n in ast.walk(body)
                  if isinstance(n, ast.Call)
                  and isinstance(n.func, ast.Attribute)} & SEAT_CALLS
        if not called:
            continue
        for handler in node.handlers:
            hbody = ast.Module(body=handler.body, type_ignores=[])
            calls = {n.func.attr for n in ast.walk(hbody)
                     if isinstance(n, ast.Call)
                     and isinstance(n.func, ast.Attribute)}
            if not (calls & {"_note_swallowed", "emit", "emit_advisory"}):
                silent.append((node.lineno, sorted(called)))
    assert not silent, f"handlers that swallow and write nothing: {silent}"


def test_the_seats_name_themselves_distinctly():
    """One event type for the census, the seat for the reading: the names
    are distinct, and each seat's note sits in the handler that caught."""
    src = inspect.getsource(Orchestrator)
    seats = [n.args[0].value for n in ast.walk(ast.parse(src.lstrip()))
             if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
             and n.func.attr == "_note_swallowed" and n.args
             and isinstance(n.args[0], ast.Constant)]
    assert len(seats) >= 9, seats
    assert len(seats) == len(set(seats)), "two seats share a name"
    assert "floored_takeover_context_merge" in seats
    assert "phase1_generated_file_take" in seats
