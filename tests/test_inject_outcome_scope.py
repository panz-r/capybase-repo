"""The symbol-inject outcome stash belongs to ONE step.

A symbol-injection repair stashes what a worsening inject reverts to; the
next whole-file validation of the same path resolves it — the injected
symbol's error cleared or persisted — and reverts when the same gate counts
more errors. The stash holds THIS step's accepted pairs, at this step's
marker spans. It is cleared as a step opens, and a stash made in another
step is never consumed: a later step's failing validation of the same path
must not swap its own accepted merge for the previous step's.
"""

from types import SimpleNamespace

import capybase.orchestrator as O

_FAIL = [SimpleNamespace(
    message="src/wal.c:9:1: error: unknown type name 'journal_cursor'")]
_CC = {"syntax_tool": "cc_build_command"}


def _orch(step=1):
    orch = object.__new__(O.Orchestrator)
    orch.journal = SimpleNamespace(emit=lambda e, p, **k: None)
    orch.step = step
    orch._pending_inject_outcome = None
    return orch


def _stash(**over):
    return {"path": "src/wal.c", "unit_id": "u", "symbol": "journal_cursor",
            "pre_accepted": ["PRE"], "tried": set(), "tried_key": "k",
            "pre_count": 2, "pre_tool": "cc_build_command", **over}


def test_a_stash_from_an_earlier_step_is_not_consumed():
    orch = _orch(step=2)
    orch._pending_inject_outcome = _stash(step=1)
    back = orch._journal_inject_outcome(
        "src/wal.c", _FAIL, {**_CC, "build_error_count": 4})
    assert back is None
    assert orch._pending_inject_outcome is None


def test_the_step_open_clears_the_stash():
    orch = _orch()
    orch._pending_inject_outcome = _stash()
    orch._reset_step_state()
    assert getattr(orch, "_pending_inject_outcome", None) is None


def test_a_stash_is_stamped_with_the_step_that_made_it():
    orch = _orch(step=3)
    orch._stash_inject_outcome("src/wal.c", "u", "journal_cursor")
    assert orch._pending_inject_outcome["step"] == 3


def test_a_stash_of_this_step_is_still_consumed():
    """The control: the same gate, the same step — the revert fires."""
    orch = _orch(step=2)
    orch._pending_inject_outcome = _stash(step=2)
    back = orch._journal_inject_outcome(
        "src/wal.c", _FAIL, {**_CC, "build_error_count": 4})
    assert back is not None and back["pre_accepted"] == ["PRE"]
    assert orch._pending_inject_outcome is None
