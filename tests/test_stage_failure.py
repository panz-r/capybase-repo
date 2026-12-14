"""A staging failure fails the seat that meant to ship the file.

``git rebase --continue`` commits the INDEX. A repair that passes its
re-gate stages the patched paths; a path whose staging failed stays in
the index with its PRE-patch text — the text the gate failed — while the
worktree holds the repaired one. A seat that reported success anyway (the
exception swallowed) shipped the unrepaired file with the run recording a
success.
"""

import inspect
import subprocess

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


def _git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args],
                          capture_output=True, text=True)


def _declined_stage(tmp_path, make_stage):
    """Two patched paths in a scratch repository, staging through the
    double ``make_stage(repo)`` builds; the repair runs and its stage is
    declined. Returns the orchestrator (for its journal) and the repo."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    (repo / "a.c").write_text("int pre_a;\n")
    (repo / "b.c").write_text("int pre_b;\n")
    _git(repo, "add", ".")
    _git(repo, "-c", "user.email=t@e", "-c", "user.name=t",
         "commit", "-qm", "base")

    orch = object.__new__(Orchestrator)
    orch.journal = _Journal()
    orch.step = 1
    orch._last_attributed_merge_errors = [
        "a.c: error: redefinition of 'pre_a'"]

    repo_path = str(repo)
    stage = make_stage(repo)

    class _G:
        repo = repo_path
        stage_paths = staticmethod(stage)

        @staticmethod
        def write_worktree_file(path, data):
            # the backend's atomic write; the stand-in answers a plain write
            (repo / path).write_bytes(data)

    orch.git = _G()
    orch._run_tests = lambda label, result: True
    orch._step_merged_paths = lambda result: ["a.c", "b.c"]

    def _repair(paths, errors):
        (repo / "a.c").write_text("int repaired_a;\n")
        (repo / "b.c").write_text("int repaired_b;\n")
        orch._micro_patched_paths = ["a.c", "b.c"]
        return True

    orch._micro_repair_duplicates = _repair
    assert orch._try_micro_cegis(None) is False
    return orch, repo


def _refuse_second_path(repo):
    def stage_paths(ps):
        if "b.c" in ps:
            raise RuntimeError("index.lock exists")
        subprocess.run(["git", "-C", str(repo), "add", "--", *ps],
                       check=True, capture_output=True)
    return stage_paths


def test_a_declined_rollback_leaves_no_repaired_text_in_the_index(
        tmp_path):
    """Two patched paths, staging refused for the second: the rollback
    restores the worktree bytes, and the index must go back with them.
    The path whose ``git add`` succeeded before the refusal would
    otherwise keep its repaired text staged while the worktree holds
    the pre-seam bytes — and ``git rebase --continue`` commits the
    INDEX, so the decline would hand the escalate a tree that is half
    repaired in the one place git reads."""
    _orch, repo = _declined_stage(tmp_path, _refuse_second_path)
    assert (repo / "a.c").read_text() == "int pre_a;\n"
    assert (repo / "b.c").read_text() == "int pre_b;\n"
    diff = _git(repo, "diff", "--cached")
    assert "repaired" not in diff.stdout, diff.stdout


def test_a_rollback_names_a_restage_it_could_not_make(tmp_path):
    """The rollback re-stages the restored bytes. When that ``git add``
    is refused as well, the index keeps the half the stage left in it —
    and the rollback's own event names each path whose re-stage was
    refused, with the refusal: a decline that could not finish is never
    silent. Here both are named: the first path's re-stage, and the
    second's, whose add was refused from the start."""
    def make_stage(repo):
        adds = {"a.c": 0}

        def stage_paths(ps):
            if "b.c" in ps:
                raise RuntimeError("index.lock exists")
            adds["a.c"] += 1
            if adds["a.c"] > 1:        # the rollback's own re-stage
                raise RuntimeError("index.lock exists")
            subprocess.run(["git", "-C", str(repo), "add", "--", *ps],
                           check=True, capture_output=True)
        return stage_paths

    orch, _repo = _declined_stage(tmp_path, make_stage)
    events = [payload for name, payload in orch.journal.events
              if name == "micro_cegis_stage_rollback"]
    assert len(events) == 1
    assert [path for path, _error in events[0]["restage_failed"]] == [
        "a.c", "b.c"]
    assert all("index.lock" in error for _p, error in events[0]["restage_failed"])
