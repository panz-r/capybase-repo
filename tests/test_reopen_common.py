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
    for step in ("write_bytes(", "_record_resolution_attempt(",
                 "_micro_patched_paths =", "_micro_re_gate("):
        assert step in common, step


class _Orch:
    """The minimum the landing touches: a repo directory, a record of every
    attempt, a patched list, and a scripted gate."""

    def __init__(self, tmp: Path, gate) -> None:
        self.repo = tmp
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
    assert land(orch, object(), target, "lib.py", "the splice", val,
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
    assert land(orch, object(), target, "lib.py", "the splice",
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
        land(orch, object(), target, "lib.py", "the splice", NS(),
             [(first, "new first")], mechanism="a_rung", candidate="a seat",
             gauntlet="the seat's gauntlet", restore=lambda: restored.append(1),
             before=_takeover, undo=_untakeover)
    assert first.accepted is old
    assert sibling.superseded is True and undone == [1]
    assert restored == [1]
    assert orch._micro_patched_paths == []
    assert orch.records == [("first", "accept")]    # no skip: nothing judged
