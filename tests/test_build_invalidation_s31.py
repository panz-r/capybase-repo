"""S31-B1 — the pre-continue staleness observation, closed with evidence.

The registration (S30-175's duckdb-0099 sighting, redis-0032's 0.0s
class): "the pre-continue/harness build disagrees with the orchestrator's
own passing gate on the same tree (stale objects?) — next sighting
diagnoses; no speculative fix without a reproduction."

THE MECHANISM REPRODUCED (pinned here): a source whose mtime is NOT
newer than its object → make exits 0 having rebuilt nothing — a vacuous
pass over content the gate never saw.

OUR WRITE PATH VERIFIED (pinned here): ``GitBackend.write_worktree_file``
uses plain ``write_bytes`` — the file's mtime is NOW, strictly newer
than any pre-existing object, so a build gate after our write can never
be vacuously satisfied by a stale object. The remaining live-sighting
risk is cross-boundary state we do not own; the
``vacuous_pass_possible`` census flag (orchestrator) turns the next
sighting into an immediate diagnosis.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from capybase.git_backend import GitBackend


def _have_make_gcc() -> bool:
    try:
        subprocess.run(["make", "--version"], capture_output=True,
                       check=True)
        subprocess.run(["gcc", "--version"], capture_output=True,
                       check=True)
        return True
    except Exception:  # noqa: BLE001
        return False


@pytest.mark.skipif(not _have_make_gcc(), reason="make/gcc not available")
def test_the_vacuous_make_mechanism_and_our_invalidation_law(tmp_path):
    """The mechanism: backdated source under a newer object → make
    passes having rebuilt nothing. Our write path: mtime=now → the
    object ALWAYS rebuilds after a worktree write."""
    d = tmp_path
    (d / "foo.c").write_text("int foo(void) { return 1; }\n")
    (d / "Makefile").write_text(
        "all: foo.o\nfoo.o: foo.c\n\t$(CC) -c foo.c -o foo.o\n")
    subprocess.run(["make", "CC=gcc"], cwd=d, capture_output=True,
                   check=True)
    obj_mtime = (d / "foo.o").stat().st_mtime

    # the mechanism: backdated source → nothing to be done (exit 0)
    (d / "foo.c").write_text("int foo(void) { return 2; }\n")
    os.utime(d / "foo.c", (1_577_836_800, 1_577_836_800))  # 2020-01-01
    r = subprocess.run(["make", "CC=gcc"], cwd=d, capture_output=True,
                       text=True)
    assert r.returncode == 0
    assert "Nothing to be done" in r.stdout          # rebuilt NOTHING
    assert (d / "foo.o").stat().st_mtime == obj_mtime  # object untouched

    # our write path: mtime=now → strictly newer → the object rebuilds
    subprocess.run(["git", "init", "-q", "-b", "main", str(d)],
                   capture_output=True, check=True)
    gb = GitBackend(str(d))
    gb.write_worktree_file("foo.c", b"int foo(void) { return 3; }\n")
    src_mtime = (d / "foo.c").stat().st_mtime
    assert src_mtime > obj_mtime, (
        "write_worktree_file must leave the source strictly newer than "
        "any pre-existing object — the build-invalidation law")
    r2 = subprocess.run(["make", "CC=gcc"], cwd=d, capture_output=True,
                        text=True)
    assert r2.returncode == 0
    assert "Nothing to be done" not in r2.stdout
    assert (d / "foo.o").stat().st_mtime > obj_mtime  # it REBUILT
