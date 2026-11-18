"""RR60-05 — the foundation's -z path listings decoded replace:
RR58-44's own "PATHS decode surrogateescape" roster law, one seat
wider, at the module that produced the law's original cure.

git emits -z listings WITHOUT quoting, so a committed path whose
bytes are invalid UTF-8 (latin-1 names — the trial corpus's own
fixture class) arrives as raw bytes; `staged_paths` and
`files_changed_between` both rode `_run`'s shared replace decode
and minted U+FFFD into the returned name. The consequences are
RR58-44's exactly, one seat over: `files_changed_between` feeds the
resurrection scan's file scoping — the minted name diffs nothing
and the file silently drops from the deletion-intent scan.

The pin builds a REAL repo carrying a latin-1-named file and runs
the REAL listing methods (RF-977 — the report's own blueprint
names the RR58-44 pin's twin-shape construction).
"""
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

from capybase.git_backend import GitBackend

NAME_BYTES = b"src/caf\xe9_helper.h"          # latin-1 0xE9 in the name
CARRIER = NAME_BYTES.decode("utf-8", "surrogateescape")


@pytest.fixture
def byte_name_repo() -> GitBackend:
    """A repo whose tree carries a latin-1-named file. The scratch
    lives under /tmp: the pytest tmp area (/var/tmp) is ZFS with
    utf8only=on, which REFUSES non-UTF-8 names at the filesystem
    itself (Errno 84) — /tmp accepts the raw byte."""
    scratch = Path(tempfile.mkdtemp(prefix="rr60-05-", dir="/tmp"))
    try:
        yield _repo_with_latin1_name(scratch)
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def _repo_with_latin1_name(tmp_path) -> GitBackend:
    repo = tmp_path / "r"
    repo.mkdir()

    def git(*a):
        r = subprocess.run(["git", "-C", str(repo)] + list(a),
                           capture_output=True)
        assert r.returncode == 0, (a, r.stderr.decode(
            errors="replace")[:120])
        return r
    git("init", "-q", "-b", "main")
    git("config", "user.email", "t@t")
    git("config", "user.name", "t")
    (repo / "plain.txt").write_text("x\n")
    git("add", "-A")
    git("commit", "-q", "-m", "base")
    # the SECOND commit introduces the latin-1-named file, so the
    # old..new diff names exactly it
    target = repo / os.fsdecode(NAME_BYTES)
    target.parent.mkdir()
    target.write_bytes(b"int helper(void);\n")
    git("add", "-A")
    git("commit", "-q", "-m", "second")
    return GitBackend(repo)


def test_rr60_05_files_changed_between_returns_the_exact_byte_path(
        byte_name_repo):
    """THE REPORT'S PIN: a commit carrying a latin-1-named file — the
    REAL files_changed_between returns the EXACT byte path as a
    carrier (the parent's replace decode minted U+FFFD into the
    name, silently dropping the file from the resurrection scan)."""
    g = byte_name_repo
    changed = g.files_changed_between("HEAD~1", "HEAD")
    assert changed == [CARRIER]
    # and the carrier round-trips at the git arg boundary (the scan's
    # own next step): the blob resolves by the exact byte path
    assert g.blob_at("HEAD", CARRIER) == b"int helper(void);\n"


def test_rr60_05_staged_paths_returns_the_exact_byte_path(byte_name_repo):
    """The twin seat: the staged listing carries the same law — a
    latin-1-named file staged for commit lists as the carrier, not
    the minted name."""
    g = byte_name_repo
    (g.repo / os.fsdecode(b"src/caf\xe9_second.c")).write_bytes(
        b"int second(void);\n")
    g._run_ok(["add", "-A"], what="git add")
    staged = g.staged_paths()
    assert "src/caf\udce9_second.c" in staged
