"""The content identity of a worktree's tracked files.

The session's suite gate runs once per content, and a later stage may reuse
its verdict on the same content. Neither can key on a diff against HEAD:
``rebase --continue`` commits the gated content and moves HEAD, so the same
files read as one state before the continue and another after it.

What identifies content is the tree the index would write — the object id
the continue commits. It is computed here from a COPY of the index, with the
tracked files updated from the worktree, so the session's own index is never
read-written and never locked. Unmerged entries in the copy are resolved
from the worktree, as ``git add`` would resolve them; files git ignores
(build output) are not tracked and do not enter.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path


def _git(repo: str, *args: str, env: dict | None = None) -> str:
    from capybase.git_backend import run_git
    proc = run_git(repo, *args, env=env)
    if proc.returncode != 0:
        raise RuntimeError(f"git {args[0]} failed: {proc.stderr.strip()[:200]}")
    return proc.stdout


def worktree_content_sha(repo) -> "str | None":
    """The tree id of the worktree's tracked content, or None when it
    cannot be read (no index yet, a git failure). Advisory: callers fall
    back to running what they would have reused."""
    from capybase.git_backend import run_git_bytes
    repo = str(repo)
    try:
        idx_proc = run_git_bytes(repo, "rev-parse", "--git-path", "index")
        if idx_proc.returncode != 0:
            return None
        index = Path(os.fsdecode(idx_proc.stdout).strip())
        if not index.is_absolute():
            index = Path(repo) / index
        if not index.is_file():
            return None
        from capybase.process_hygiene import scratch_dir
        fd, tmp = tempfile.mkstemp(
            prefix="capybase-index-", dir=scratch_dir())
        try:
            os.close(fd)
            # copy2, not copyfile: the copy carries the index's own
            # modification time. git trusts a file whose size and time equal
            # the values cached at its staging, and checks by content an
            # entry cached at or after the index file's own time — the guard
            # for a rewrite in the staging second. A copy stamped "now" is
            # later than every entry, so the guard was lost on it and a
            # same-length rewrite of the staging second read as the staged
            # content.
            shutil.copy2(index, tmp)
            env = {"GIT_INDEX_FILE": tmp}
            _git(repo, "add", "-u", "--", ".", env=env)
            return _git(repo, "write-tree", env=env).strip() or None
        finally:
            try:
                os.unlink(tmp)
            except OSError:
                pass
    except Exception:  # noqa: BLE001 — the identity is advisory
        return None
