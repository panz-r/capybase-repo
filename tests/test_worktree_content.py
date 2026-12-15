"""The content identity the suite gate keys on.

The suite stage runs once per content and a later stage may reuse its
verdict on the same content. The identity is the tree the index would
write, so it survives the continue that commits the gated content.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from capybase.worktree_content import worktree_content_sha

from tests.conftest import git


def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / "r"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "a.txt").write_text("one\n")
    (repo / "b.txt").write_text("two\n")
    (repo / ".gitignore").write_text("*.o\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "base")
    return repo


def _head_tree(repo: Path) -> str:
    return git(repo, "rev-parse", "HEAD^{tree}").stdout.strip()


def test_the_tree_of_what_the_index_would_commit(tmp_path):
    repo = _repo(tmp_path)
    assert worktree_content_sha(repo) == _head_tree(repo)
    (repo / "a.txt").write_text("changed\n")
    sha = worktree_content_sha(repo)
    assert sha != _head_tree(repo)
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "second")
    assert sha == _head_tree(repo)


def test_the_identity_survives_the_commit_that_moves_head(tmp_path):
    """The gated content is staged, then the continue commits it: HEAD
    moves, the content does not."""
    repo = _repo(tmp_path)
    (repo / "a.txt").write_text("gated\n")
    git(repo, "add", "-A")
    before = worktree_content_sha(repo)
    git(repo, "commit", "-qm", "the continue")
    assert git(repo, "rev-parse", "HEAD~1").stdout != git(
        repo, "rev-parse", "HEAD").stdout
    assert worktree_content_sha(repo) == before == _head_tree(repo)


def test_every_tracked_change_moves_it(tmp_path):
    repo = _repo(tmp_path)
    base = worktree_content_sha(repo)
    (repo / "c.txt").write_text("new\n")
    git(repo, "add", "c.txt")
    assert worktree_content_sha(repo) != base
    added = worktree_content_sha(repo)
    (repo / "c.txt").unlink()                   # staged, then gone
    assert worktree_content_sha(repo) != added
    assert worktree_content_sha(repo) == base
    (repo / "b.txt").chmod(0o755)               # a mode is content
    assert worktree_content_sha(repo) != base


def test_build_output_and_untracked_files_do_not_enter(tmp_path):
    repo = _repo(tmp_path)
    base = worktree_content_sha(repo)
    (repo / "a.o").write_text("object\n")
    (repo / "notes.txt").write_text("untracked\n")
    assert worktree_content_sha(repo) == base


def test_an_unmerged_index_reads_the_worktree(tmp_path):
    """A landing is judged before anything is staged: the index still
    holds the conflict, the worktree holds the text under judgement."""
    repo = _repo(tmp_path)
    git(repo, "checkout", "-q", "-b", "side")
    (repo / "a.txt").write_text("side\n")
    git(repo, "commit", "-qam", "side")
    git(repo, "checkout", "-q", "main")
    (repo / "a.txt").write_text("main\n")
    git(repo, "commit", "-qam", "main")
    subprocess.run(["git", "-C", str(repo), "merge", "-q", "side"],
                   capture_output=True)
    assert "UU a.txt" in git(repo, "status", "--short").stdout
    (repo / "a.txt").write_text("resolved\n")
    judged = worktree_content_sha(repo)
    assert "UU a.txt" in git(repo, "status", "--short").stdout
    git(repo, "add", "a.txt")                   # what the session stages
    assert judged == worktree_content_sha(repo)


def test_a_same_size_rewrite_in_the_staging_second_is_new_content(tmp_path):
    """Git trusts a file whose size and modification time equal the values
    cached at its staging, and guards the staging second itself: an entry
    cached at or after the index file's own time is checked by content. The
    copy carried a fresh time, later than every entry, so the guard was lost
    on it: a tracked file rewritten to the same byte length within the
    second it was staged in read as unchanged, the tree was the staged
    content's, and a verdict recorded for that content answered for the
    rewrite. The copy carries the index's own time now."""
    import re
    import time

    repo = _repo(tmp_path)
    target = repo / "a.txt"
    for _ in range(4):
        target.write_text("ONE\n")              # four bytes, as "one\n"
        git(repo, "add", "a.txt")               # staged in this second
        staged = git(repo, "write-tree").stdout.strip()
        target.write_text("two\n")              # four bytes, new content
        cached = re.search(r"mtime: (\d+):",
                           git(repo, "ls-files", "--debug", "a.txt").stdout)
        assert cached is not None
        if target.stat().st_mtime_ns // 10**9 == int(cached.group(1)):
            break                               # the rewrite is of the staging second
    else:
        pytest.fail("four tries never rewrote the file in its staging second")
    # the next second: a copy made now is later than the staging second
    time.sleep(1.05 - (time.time() % 1))
    assert worktree_content_sha(repo) != staged


def test_the_sessions_own_index_is_left_alone(tmp_path):
    repo = _repo(tmp_path)
    (repo / "a.txt").write_text("changed\n")
    (repo / "b.txt").write_text("staged\n")
    git(repo, "add", "b.txt")
    before = (git(repo, "status", "--porcelain").stdout,
              git(repo, "diff", "--cached").stdout)
    worktree_content_sha(repo)
    assert (git(repo, "status", "--porcelain").stdout,
            git(repo, "diff", "--cached").stdout) == before


def test_nothing_to_read_yields_none(tmp_path):
    empty = tmp_path / "empty"
    empty.mkdir()
    git(empty, "init", "-q", "-b", "main")
    assert worktree_content_sha(empty) is None
    assert worktree_content_sha(tmp_path / "nowhere") is None


def test_worktree_content_sha_scrubs_ambient_git_env_and_bounds_git(
    tmp_path, monkeypatch
):
    """Ambient GIT_DIR / GIT_WORK_TREE must not redirect worktree_content_sha,
    and every git call must pass stdin=DEVNULL and a finite timeout."""
    repo = _repo(tmp_path)
    expected = worktree_content_sha(repo)
    assert expected is not None

    seen = []
    real_run = subprocess.run

    def spy_run(*a, **kw):
        seen.append(kw)
        return real_run(*a, **kw)

    monkeypatch.setenv("GIT_DIR", str(tmp_path / "bogus.git"))
    monkeypatch.setenv("GIT_WORK_TREE", str(tmp_path / "bogus-wt"))
    monkeypatch.setattr(subprocess, "run", spy_run)

    got = worktree_content_sha(repo)
    assert got == expected
    assert len(seen) >= 3
    for kw in seen:
        assert kw.get("stdin") is subprocess.DEVNULL
        assert kw.get("timeout") is not None and kw["timeout"] > 0
        env = kw.get("env") or {}
        assert "GIT_DIR" not in env
        assert "GIT_WORK_TREE" not in env

