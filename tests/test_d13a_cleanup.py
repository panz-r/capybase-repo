"""Worktree ownership in ``capybase clean`` — the placement fence.

Every ownership signal owns a linked worktree only where capybase
PLACES trees (:func:`capybase.cleanup._under_capybase_root`): the
checked-out branch under ``refs/heads/capybase/*`` counts only there,
exactly like the two name signals (admin entry, path prefix) always
have. A user's own linked worktree outside those roots is never owned —
not even when it checks out a capybase-named branch (the backup
branches are recorded for inspection) — because clean removes owned
worktrees with ``worktree remove --force --force``.
"""

from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

from capybase.cleanup import _owned_worktrees
from capybase.git_backend import GitBackend


def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / "r"
    repo.mkdir()
    for cmd in (
        ["git", "init", "-q", "-b", "main"],
        ["git", "config", "user.email", "t@example.com"],
        ["git", "config", "user.name", "t"],
    ):
        subprocess.run(cmd, cwd=repo, check=True)
    (repo / "f.txt").write_text("one\n")
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-qm", "c1"], cwd=repo, check=True)
    subprocess.run(
        ["git", "branch", "capybase/backup/main@20260905-1"],
        cwd=repo, check=True)
    subprocess.run(
        ["git", "branch", "capybase/candidate/main@20260905-1"],
        cwd=repo, check=True)
    return repo


def _add_worktree(repo: Path, path: Path, branch: str | None) -> None:
    cmd = ["git", "worktree", "add"]
    if branch is None:
        cmd.append("--detach")
    cmd.append(str(path))
    if branch is not None:
        cmd.append(branch)
    subprocess.run(cmd, cwd=repo, check=True)


def _teardown(repo: Path, wt: Path) -> None:
    subprocess.run(
        ["git", "worktree", "remove", "--force", "--force", str(wt)],
        cwd=repo, check=False)
    subprocess.run(["git", "worktree", "prune"], cwd=repo, check=False)


def test_user_worktree_on_backup_branch_outside_root_not_owned(tmp_path):
    """Red pre-fix: the branch signal owned unconditionally, so a user's
    linked worktree that merely checks out ``capybase/backup/…`` was
    force-removed — with any uncommitted work in it — by clean."""
    repo = _repo(tmp_path)
    wt = tmp_path / "user-wt"
    _add_worktree(repo, wt, "capybase/backup/main@20260905-1")
    owned = _owned_worktrees(GitBackend(repo), repo)
    assert str(wt.resolve()) not in owned


def test_placed_worktree_on_backup_branch_owned(tmp_path):
    """The same branch where capybase PLACES the tree (a direct tempdir
    child) is still owned; the tree's name carries no capybase prefix,
    so the fenced branch signal is the only path to ownership."""
    repo = _repo(tmp_path)
    wt = Path(tempfile.mkdtemp(prefix="plain-wt-"))
    try:
        _add_worktree(repo, wt, "capybase/backup/main@20260905-1")
        owned = _owned_worktrees(GitBackend(repo), repo)
        assert str(wt.resolve()) in owned
    finally:
        _teardown(repo, wt)


def test_capyname_outside_root_not_owned_even_on_capy_branch(tmp_path):
    """A capybase-shaped path AND a capybase-named branch together still
    do not own a tree outside the placement roots: the fence binds the
    whole signal set, not the names alone."""
    repo = _repo(tmp_path)
    wt = tmp_path / "capybase-candidate-experiment"
    _add_worktree(repo, wt, "capybase/candidate/main@20260905-1")
    owned = _owned_worktrees(GitBackend(repo), repo)
    assert str(wt.resolve()) not in owned


def test_branchless_capyname_outside_root_not_owned(tmp_path):
    """Guard (true before and after): the name signals' placement fence
    is unchanged — a detached capybase-shaped checkout off-root is not
    owned (the user-checkout protection)."""
    repo = _repo(tmp_path)
    wt = tmp_path / "capybase-candidate-experiment"
    _add_worktree(repo, wt, None)
    owned = _owned_worktrees(GitBackend(repo), repo)
    assert str(wt.resolve()) not in owned


def test_branchless_placed_capyname_owned(tmp_path):
    """Guard (true before and after): the crash-recovery law is
    unchanged — a branchless tree whose admin entry and path carry the
    capybase prefix, placed where capybase places trees, is owned."""
    repo = _repo(tmp_path)
    wt = Path(tempfile.mkdtemp(prefix="capybase-candidate-"))
    try:
        _add_worktree(repo, wt, None)
        owned = _owned_worktrees(GitBackend(repo), repo)
        assert str(wt.resolve()) in owned
    finally:
        _teardown(repo, wt)
