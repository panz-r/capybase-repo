"""A staging failure fails the seat that meant to ship the file.

``git rebase --continue`` commits the INDEX. A repair that passes its
re-gate stages the patched paths; a path whose staging failed stays in
the index with its PRE-patch text — the text the gate failed — while the
worktree holds the repaired one. A seat that reported success anyway (the
exception swallowed) shipped the unrepaired file with the run recording a
success.
"""

import inspect

from capybase.orchestrator import Orchestrator


class _Journal:
    def __init__(self):
        self.events = []

    def emit(self, name, payload, **kw):
        self.events.append((name, dict(payload)))


def _orch(refuse=None):
    """An orchestrator whose re-gate passes and whose staging refuses
    ``refuse``."""
    orch = object.__new__(Orchestrator)
    orch.journal = _Journal()
    orch.step = 1
    staged = []

    class _G:
        repo = "/x"

        @staticmethod
        def stage_paths(ps):
            if refuse in ps:
                raise RuntimeError("index.lock exists")
            staged.extend(ps)

    orch.git = _G()
    orch._run_tests = lambda label, result: True
    return orch, staged


def test_the_staging_helper_names_the_paths_it_could_not_stage():
    orch, staged = _orch(refuse="b.c")
    failed = orch._stage_shipped_paths(["a.c", "b.c"])
    assert staged == ["a.c"]
    assert [p for p, _e in failed] == ["b.c"]
    assert "index.lock" in failed[0][1]


def test_a_path_that_could_not_be_staged_fails_the_re_gate():
    orch, staged = _orch(refuse="b.c")
    orch._micro_patched_paths = ["a.c", "b.c"]
    assert orch._micro_re_gate(None) is False
    assert staged == ["a.c"]
    payload = [p for n, p in orch.journal.events
               if n == "micro_cegis_succeeded"][-1]
    assert payload["staged"] == ["a.c"]
    assert [u["path"] for u in payload["unstaged"]] == ["b.c"]
    assert "index.lock" in payload["unstaged"][0]["error"]
    assert orch._micro_patched_paths == ["b.c"]


def test_a_staging_that_holds_ships_and_consumes_the_list():
    """The control: nothing refused — the seat succeeds as before."""
    orch, staged = _orch()
    orch._micro_patched_paths = ["a.c", "b.c"]
    assert orch._micro_re_gate(None) is True
    assert staged == ["a.c", "b.c"]
    assert orch._micro_patched_paths == []


def test_the_three_staging_seats_go_through_the_helper():
    """No unit harness reaches the causal repair's success exit; its seat
    is pinned on the source. The three seats that stage a repaired file
    go through the helper, and none swallows a staging exception."""
    for name in ("_micro_re_gate", "_try_context_fault_round",
                 "_try_causal_repair"):
        src = inspect.getsource(getattr(Orchestrator, name))
        assert "_stage_shipped_paths(" in src, name
        assert "staging best-effort" not in src, name
