"""What the two reopen rungs share (reopen_common): the landing protocol
and the entry's file list, each written once and called by both rungs.

Both rungs wrote the landing themselves — the write, the re-point, the
accept record, the patched list, the gate, the unland and the skip record:
one protocol in two hands. The round before this file found that both hands
had missed the same thing, the write outside the rollback try. The protocol
is one function's now; a rung keeps only what is its own.
"""
from __future__ import annotations

import inspect
from pathlib import Path
from types import SimpleNamespace as NS


def test_the_landing_protocol_is_written_once():
    """Each rung keeps the words of its own record and, in the side-take,
    its takeover; the protocol itself — the write, the re-point, the two
    records, the patched list and the gate — stands in the shared module
    alone."""
    from capybase import composition_reopen, reopen_common, side_take_reopen

    for mod in (composition_reopen, side_take_reopen):
        src = inspect.getsource(mod)
        assert "write_bytes(" not in src, mod.__name__
        assert "_record_resolution_attempt(" not in src, mod.__name__
        assert "_micro_patched_paths =" not in src, mod.__name__
    common = inspect.getsource(reopen_common.land)
    for step in ("write_worktree_file(", "_record_resolution_attempt(",
                 "_micro_patched_paths =", "_micro_re_gate("):
        assert step in common, step


def test_the_handbacks_write_through_the_atomic_write():
    """The seats that put the pre-run state back — the pre-rung
    restore and the gauntlet's candidate write — write through
    write_worktree_file like the landings do: an in-place write left a
    truncated file standing when a crash or ENOSPC landed mid-write,
    and the restore's whole job is handing back whole bytes."""
    import inspect

    from capybase import reopen_common

    src = inspect.getsource(reopen_common.CandidateFile)
    assert "write_bytes(" not in src, "in-place write in a handback seat"
    assert src.count("write_worktree_file(") >= 2


class _Orch:
    """The minimum the landing touches: a repo directory, the git backend
    the landing writes through (the real one, git calls off — the file the
    fixtures land on exists, so the write never asks the index), a record
    of every attempt, a patched list, and a scripted gate."""

    def __init__(self, tmp: Path, gate) -> None:
        from capybase.git_backend import GitBackend

        self.repo = tmp
        self.git = GitBackend(tmp, check_git=False)
        self.records: list = []
        self._micro_patched_paths: list = []
        self._gate = gate
        self.gates = 0

    def _record_resolution_attempt(self, ou, **kw):
        self.records.append((ou.name, kw["decision"]))

    def _micro_re_gate(self, result):
        self.gates += 1
        return self._gate()


def _outcome(name: str, accepted=None):
    return NS(name=name, accepted=accepted, superseded=True)


def _landing(tmp: Path):
    """A file as the rung left it, two outcomes to re-point, and the
    buffer the gauntlet validated."""
    (tmp / "lib.py").write_text("the rung's bytes\n")
    first = _outcome("first")
    second = _outcome("second")
    return first, second, (tmp / "lib.py")


def test_a_landing_writes_repoints_records_and_lets_the_gate_judge(tmp_path):
    from capybase.reopen_common import land

    first, second, target = _landing(tmp_path)
    orch = _Orch(tmp_path, gate=lambda: True)
    val = NS(resolved_text="the text the gauntlet validated\n")
    assert land(orch, object(), "lib.py", "the splice", val,
                [(first, "new first"), (second, "new second")],
                mechanism="a_rung", candidate="a seat",
                gauntlet="the seat's gauntlet") is True
    # the validated text is what the file holds, not the raw splice
    assert target.read_text() == "the text the gauntlet validated\n"
    assert first.accepted == "new first" and second.accepted == "new second"
    assert first.superseded is False and second.superseded is False
    assert orch.records == [("first", "accept"), ("second", "accept")]
    assert orch._micro_patched_paths == ["lib.py"]
    assert orch.gates == 1


def test_a_failed_gate_unlands_records_the_skip_and_returns_false(tmp_path):
    from capybase.reopen_common import land

    first, second, target = _landing(tmp_path)
    old = object()
    first.accepted, first.superseded = old, False
    orch = _Orch(tmp_path, gate=lambda: False)
    orch._micro_patched_paths = ["other.py", "lib.py"]     # already on it
    assert land(orch, object(), "lib.py", "the splice",
                NS(resolved_text=None), [(first, "new first")],
                mechanism="a_rung", candidate="a seat",
                gauntlet="the seat's gauntlet") is False
    assert first.accepted is old and first.superseded is False
    assert second.accepted is None                 # never a landing
    assert orch.records == [("first", "accept"), ("first", "skip")]
    assert orch._micro_patched_paths == ["other.py", "lib.py"]
    # the caller restores: the landing leaves the file as it wrote it
    assert target.read_text() == "the splice"


def test_a_raise_puts_everything_back_and_surfaces(tmp_path):
    """The write, the rung's own step or the gate can raise after the file
    was written and the outcomes re-pointed. Nothing then judged the
    candidate: the file, the outcomes, the rung's own step and the patched
    list all go back, and the error reaches the rung's belt."""
    import pytest

    from capybase.reopen_common import land

    def _explodes():
        raise RuntimeError("gate exploded")

    first, second, target = _landing(tmp_path)
    orch = _Orch(tmp_path, gate=_explodes)
    old = object()
    first.accepted = old
    sibling = _outcome("sibling")
    undone: list = []
    restored: list = []

    def _takeover():                 # a rung's own step inside the try
        sibling.superseded = False

    def _untakeover():
        undone.append(1)
        sibling.superseded = True

    with pytest.raises(RuntimeError, match="gate exploded"):
        land(orch, object(), "lib.py", "the splice", NS(),
             [(first, "new first")], mechanism="a_rung", candidate="a seat",
             gauntlet="the seat's gauntlet", restore=lambda: restored.append(1),
             before=_takeover, undo=_untakeover)
    assert first.accepted is old
    assert sibling.superseded is True and undone == [1]
    assert restored == [1]
    assert orch._micro_patched_paths == []
    assert orch.records == [("first", "accept")]    # no skip: nothing judged


def test_a_raising_progress_callable_puts_everything_back_and_surfaces(
        tmp_path):
    """The ``progress`` callable runs after the gate failed, with the
    candidate's bytes on the file and the outcomes re-pointed. A raise
    there was outside the landing's belt: nothing went back — the failed
    candidate's bytes stood on the file, the outcomes stayed re-pointed,
    the path stayed on the patched list — and the error surfaced over all
    of it."""
    import pytest

    from capybase.reopen_common import land

    def _explodes():
        raise RuntimeError("progress exploded")

    first, second, target = _landing(tmp_path)
    orch = _Orch(tmp_path, gate=lambda: False)
    old = object()
    first.accepted = old
    restored: list = []
    with pytest.raises(RuntimeError, match="progress exploded"):
        land(orch, object(), "lib.py", "the splice", NS(resolved_text=None),
             [(first, "new first")], mechanism="a_rung", candidate="a seat",
             gauntlet="the seat's gauntlet", restore=lambda: restored.append(1),
             progress=_explodes)
    assert first.accepted is old and first.superseded is True
    assert restored == [1]
    assert orch._micro_patched_paths == []
    assert orch.records == [("first", "accept")]    # no skip: nothing judged


class _Journal:
    def __init__(self) -> None:
        self.events: list = []

    def emit(self, name, payload, **kw):
        self.events.append((name, dict(payload)))


def _entry(path: str, unit_id: str):
    """An entry as each rung hands its units around: the unit at index 1."""
    return (object(), NS(path=path, unit_id=unit_id), object())


def test_the_entry_walk_is_written_once():
    """Both rungs wrote their entry walk themselves: the files in the order
    first seen, each behind a try that journals the rung's own decline and
    returns. The walk is one function's now; a rung hands it its units,
    what to do at a file, and the name of its decline."""
    from capybase import composition_reopen, side_take_reopen

    for mod in (composition_reopen, side_take_reopen):
        src = inspect.getsource(mod)
        assert 'stage="error"' not in src, mod.__name__
        assert "if unit.path not in paths" not in src, mod.__name__


def test_the_walk_visits_each_file_once_in_first_seen_order_and_stops_at_a_landing():
    from capybase.reopen_common import rung_paths

    orch = NS(step=3, journal=_Journal())
    units = [_entry("b.py", "b:1"), _entry("a.py", "a:1"),
             _entry("b.py", "b:2"), _entry("c.py", "c:1")]
    visited: list = []

    def _visit(path, here):
        visited.append((path, [e[1].unit_id for e in here]))
        return path == "a.py"

    assert rung_paths(orch, units, _visit, declined="a_rung_declined") is True
    assert visited == [("b.py", ["b:1", "b:2"]), ("a.py", ["a:1"])]
    assert orch.journal.events == []
    # the order a rung chooses is walked as given
    visited.clear()
    assert rung_paths(orch, units, _visit, declined="d",
                      order=["c.py", "a.py"]) is True
    assert [p for p, _h in visited] == ["c.py", "a.py"]


def test_a_raise_inside_a_visit_declines_the_rung_and_ends_the_walk():
    """The rung never breaks the ladder: what a visit raises is journaled
    as the rung's decline, with the file's units, and no later file is
    visited."""
    from capybase.reopen_common import rung_paths

    orch = NS(step=3, journal=_Journal())
    visited: list = []

    def _visit(path, here):
        visited.append(path)
        raise ValueError("span no longer holds its marker")

    units = [_entry("b.py", "b:1"), _entry("a.py", "a:1")]
    assert rung_paths(orch, units, _visit, declined="a_rung_declined") is False
    assert visited == ["b.py"]
    (name, payload), = orch.journal.events
    assert name == "a_rung_declined"
    assert payload["path"] == "b.py" and payload["candidate"] is None
    assert payload["stage"] == "error"
    assert payload["reason"] == "ValueError: span no longer holds its marker"
    assert payload["units"] == ["b:1"]


def test_the_walk_stops_when_nothing_is_left_to_try():
    from capybase.reopen_common import rung_paths

    orch = NS(step=3, journal=_Journal())
    units = [_entry("b.py", "b:1"), _entry("a.py", "a:1")]
    visited: list = []
    left = {"asks": 1}

    def _visit(path, here):
        visited.append(path)
        left["asks"] -= 1
        return False

    assert rung_paths(orch, units, _visit, declined="d",
                      stop=lambda: left["asks"] <= 0) is False
    assert visited == ["b.py"]            # the second file had nothing left
