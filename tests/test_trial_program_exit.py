"""A refused launch of the trial program exits with its refusal code.

``main()`` of ``scripts/live_eval_realworld.py`` returns 2 when it refuses
a launch (a corrupt corpus; a named case whose family has no registered
test suite). The program's entry point called ``main()`` and dropped the
return value, so every refusal exited 0 and read as a run that completed.
The entry point now hands the return value to ``SystemExit``, as the
sibling eval entry points do.

The seam is exercised on the entry point alone: a real refusal later in
``main()`` comes after the startup sweep, which kills stale build processes
and removes stale scratch trees, and a test must never run that on a
working machine.
"""

from __future__ import annotations

from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]


def _entry_point() -> str:
    """The program's closing ``if __name__ == "__main__":`` statement."""
    src = (REPO / "scripts" / "live_eval_realworld.py").read_text(
        encoding="utf-8")
    _, sep, tail = src.rpartition('if __name__ == "__main__":')
    assert sep, "the program has an entry point"
    return 'if __name__ == "__main__":' + tail


@pytest.mark.parametrize("returned, code", [(2, 2), (0, 0), (None, None)])
def test_the_entry_point_exits_with_what_main_returns(returned, code):
    # the statement runs as the program's own entry point would, with main
    # standing in for the real one
    with pytest.raises(SystemExit) as stopped:
        exec(compile(_entry_point(), "entry-point", "exec"),
             {"__name__": "__main__", "main": lambda: returned})
    assert stopped.value.code == code


def test_the_entry_point_still_calls_main():
    """The guard is the program's: run under another name it does nothing."""
    exec(compile(_entry_point(), "entry-point", "exec"),
         {"__name__": "imported", "main": lambda: pytest.fail("called")})
