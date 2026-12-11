"""The transport rescue's seeded continue carries the dirty-file
pre-stash its twin and the run loop carry.

``git rebase --continue`` refuses a worktree dirty beyond the staged
resolution, so a mere unstaged tracked file — a header an in-tree
verification regenerated — converts a sound, gated landing into a
restore-and-fall-through: the landing judges clean, the continue
refuses on dirt it never staged, and the stop goes back to the
resolver. The plan rescue stashes exactly those files around the same
call and returns them after; the transport rescue brackets its own
continue the same way.

Driven on a synthetic repository stopped on a rebase conflict, the
shape the run loop sees; only the transport planning is benched.
"""
from __future__ import annotations

import os
import subprocess
from pathlib import Path
from types import SimpleNamespace as NS

import capybase.patch_map.mapper as mapper_mod
import capybase.patch_map.transport as transport_mod
from capybase.git_backend import GitBackend
from capybase.orchestrator import Orchestrator
from capybase.patch_map.transport import TransportVerdict

_ID = ("-c", "user.name=test", "-c", "user.email=test@example.invalid",
       "-c", "commit.gpgsign=false")
_ENV = {"GIT_AUTHOR_NAME": "test", "GIT_AUTHOR_EMAIL": "test@example.invalid",
        "GIT_COMMITTER_NAME": "test", "GIT_COMMITTER_EMAIL": "test@example.invalid",
        "GIT_EDITOR": ":true", "EDITOR": ":true"}


def _git(repo: Path, *args: str, check: bool = True):
    p = subprocess.run(["git", "-C", str(repo), *_ID, *args],
                       capture_output=True, text=True, input="",
                       env={**os.environ, **_ENV})
    if check:
        assert p.returncode == 0, f"git {' '.join(args)}: {p.stderr}"
    return p


def _stopped_repo(tmp_path: Path) -> Path:
    """A repository stopped on a rebase conflict: main and topic both
    changed the same line of src/gen.c; include/gen.h tracked and clean
    beside them."""
    repo = tmp_path / "repo"
    (repo / "src").mkdir(parents=True)
    (repo / "include").mkdir()
    _git(repo, "init", "-q", "-b", "main")
    (repo / "src/gen.c").write_text("int base;\n")
    (repo / "include/gen.h").write_text("int a;\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "base")
    _git(repo, "checkout", "-q", "-b", "topic")
    (repo / "src/gen.c").write_text("int topic;\n")
    _git(repo, "commit", "-q", "-am", "topic")
    _git(repo, "checkout", "-q", "main")
    (repo / "src/gen.c").write_text("int main_side;\n")
    _git(repo, "commit", "-q", "-am", "main")
    _git(repo, "checkout", "-q", "topic")
    stopped = _git(repo, "rebase", "main", check=False)
    assert stopped.returncode != 0, "the rebase should stop on the conflict"
    return repo


class _Plan:
    verdict = TransportVerdict.TRANSPORTABLE
    reject_reason = None
    files: list = []

    def counts(self):
        return {}


def _bench_plan(monkeypatch, result_text):
    monkeypatch.setattr(
        mapper_mod, "rescue_bundle",
        lambda git, stopped, head: ([], {}, {"src/gen.c": result_text}, {}))
    monkeypatch.setattr(
        transport_mod, "plan_transport",
        lambda *a, **k: _Plan())
    monkeypatch.setattr(
        transport_mod, "materialize",
        lambda plan, target_texts, target_bytes: {"src/gen.c": result_text})


def _orch(repo: Path, tmp: Path) -> Orchestrator:
    orch = Orchestrator.__new__(Orchestrator)
    orch.git = GitBackend(repo)
    orch.journal = NS(emit=lambda name, payload=None, **kw: None)
    orch.step = 1
    orch.paths = NS(root=tmp)
    return orch


def test_a_dirty_tracked_file_does_not_decline_a_sound_landing(
        tmp_path, monkeypatch):
    repo = _stopped_repo(tmp_path)
    orch = _orch(repo, tmp_path)
    # the regenerated header, unstaged: the continue refuses on it
    # without ever judging the landing
    (repo / "include" / "gen.h").write_text("int a;\n/* regen */\n")
    monkeypatch.setattr(
        Orchestrator, "_transport_landing_gate",
        lambda self, snap, paths: ("pass", "benched"))
    _bench_plan(monkeypatch, "int topic;\n")
    out = orch._rescue_attempt()
    assert out == "landed"
    # the stash came back: the regenerated header is unstaged again
    assert (repo / "include" / "gen.h").read_text() == "int a;\n/* regen */\n"
    assert orch.git.dirty_tracked_files() == ["include/gen.h"]
    # and the rebase is no longer stopped
    assert not orch.git.operation_in_progress()
