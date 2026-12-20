"""One seat names the stashes that belong to a single step.

Most of the orchestrator's stashes are created on first use and read
through getattr with a default: safe against a missing attribute, unsafe
against a stale one. The step-scoped ones are cleared as the step opens,
from one method that names them.
"""

from __future__ import annotations

import ast
import inspect
import re
from types import SimpleNamespace as NS

from capybase.orchestrator import Orchestrator


def test_the_step_scoped_stashes_are_cleared_as_a_step_opens():
    orch = NS(_step_plan_rescues=[{"path": "src/old.c"}],
              _step_residual_clusters={"src/old.c": [1, 2]},
              _seam_entry_diagnostics=["old.c:9: error: stale"],
              _seam_entry_error_lines=["old.c:9: error: stale"],
              _seam_entry_file_shas={"old.c": "0" * 40},
              _seam_entry_reason="suite gate failed: a stale reason",
              _seam_entry_indicted=True,
              _step_conflict_paths=["src/old.c"])
    Orchestrator._reset_step_state(orch)
    assert orch._step_plan_rescues == []
    assert orch._step_residual_clusters is None
    assert orch._seam_entry_diagnostics == []
    assert orch._step_conflict_paths == []
    # the seam's captures are the step's: a stale reason or indictment from
    # an earlier step would name a verdict no gate of this step gave
    assert orch._seam_entry_error_lines == []
    assert orch._seam_entry_file_shas == {}
    assert orch._seam_entry_reason is None
    assert orch._seam_entry_indicted is False


def test_the_run_loop_opens_every_step_with_that_reset():
    src = inspect.getsource(Orchestrator._run_inner)
    m = re.search(r"self\.step \+= 1\n\s+self\._reset_step_state\(\)\n", src)
    assert m, "a step does not open with the reset"
    # nothing of the family is reset inline at the step's opening any
    # more: the method is the one seat that names them
    head = src[m.end():m.end() + 200]
    for name in ("_seam_entry_diagnostics", "_step_plan_rescues",
                 "_step_residual_clusters", "_step_conflict_paths"):
        assert name not in head, name


def test_the_reset_names_every_stash_it_clears():
    """The docstring is the index a reader consults: each stash the
    method clears is named in it."""
    src = inspect.getsource(Orchestrator._reset_step_state)
    fn = ast.parse(src.lstrip()).body[0]
    doc = ast.get_docstring(fn)
    cleared = {node.attr for node in ast.walk(fn)
               if isinstance(node, ast.Attribute)
               and isinstance(node.ctx, ast.Store)}
    assert cleared, "the method clears nothing"
    for name in cleared:
        assert f"``{name}``" in doc, f"{name} is cleared but not named"


def test_the_context_owned_failure_latch_is_the_step_s():
    """The context-owned-failure latch and its failure list are facts
    about ONE step's buffer: there, every parseable failure line fell
    outside every unit's composed range. A later stop at which the same
    path conflicts again has new units and a new buffer. With the latch
    standing, that stop's context-merge leg was eligible on a failure
    its own units owned, and with no live hard failures it was fed the
    previous stop's error lines."""
    orch = NS(_context_owned_failure={"src/gen.c"},
              _context_owned_failures={
                  "src/gen.c": ["gen.c:9: error: a stale line"]})
    Orchestrator._reset_step_state(orch)
    assert orch._context_owned_failure == set()
    assert orch._context_owned_failures == {}
