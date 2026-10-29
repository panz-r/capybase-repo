"""THE R-UNCAPTURE FALLBACK — the census's fix candidate, landed.

The full-corpus census (228 skips / 124 cases, 13.6% of
assurance-attempting journals, ALL on non-finalized tails): git
write-tree FAILS on unmerged index entries, so sessions whose
resolutions landed worktree-only without re-staging (the
polars-0014 no-re-stage tail) could never stamp R — the semantic
shadow's evidence depended on WHICH WRITE PATH a resolution took.
The fallback rebuilds the tree from a TEMP copy of the index with
every unmerged path resolved to its WORKTREE blob (hashed into the
SCRATCH ODB — zero main growth), journaling the provenance.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

from corpus._gitshim import git
from capybase.git_backend import GitBackend
from capybase.orchestrator import Orchestrator


class _Rec:
    def __init__(self):
        self.events = []

    def emit(self, et, payload, **kw):
        self.events.append((et, payload))


def _stub(repo: Path, journal):
    orch = object.__new__(Orchestrator)
    orch.journal = journal
    orch.git = GitBackend(repo)
    orch.step = 1
    orch._semantic_assurance_enabled = lambda: True
    return orch


def _no_restage_repo(tmp_path: Path) -> Path:
    """The no-re-stage tail shape: a merge stopped at a conflict,
    the worktree file WRITTEN with the resolution but never staged —
    the index keeps its unmerged entries (exactly the pathological
    state the census's 124 cases presented)."""
    repo = tmp_path / "r"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "f.c").write_text("int t = 10;\n")
    git(repo, "add", "-A"); git(repo, "commit", "-qm", "S")
    git(repo, "checkout", "-q", "-b", "feat")
    (repo / "f.c").write_text("int t = 20;\n")
    git(repo, "add", "-A"); git(repo, "commit", "-qm", "feat")
    git(repo, "checkout", "-q", "main")
    (repo / "f.c").write_text("int t = 30;\n")
    git(repo, "add", "-A"); git(repo, "commit", "-qm", "T")
    git(repo, "merge", "feat", check=False)  # stops UU (rc=1)
    # the worktree-only resolution: WRITTEN, never staged
    (repo / "f.c").write_text("int t = 30; int feat = 20;\n")
    return repo


def test_the_worktree_fallback_stamps_r(tmp_path):
    """THE VICTIM (fails pre-fix): the unmerged index blocks
    write-tree, R was uncaptured, the skip journaled. Post-fix the
    tree stamps from the WORKTREE text — the captured R is what
    actually shipped — with the provenance event, and the blob
    lands in the SCRATCH ODB, not the user's (zero main growth)."""
    repo = _no_restage_repo(tmp_path)
    j = _Rec()
    orch = _stub(repo, j)
    Orchestrator._semantic_capture_r(orch, None)
    assert orch._semantic_r_tree, "R must stamp through the fallback"
    events = [e for e, _ in j.events]
    assert "semantic_assurance_skipped" not in events
    prov = [p for e, p in j.events
            if e == "semantic_assurance_r_worktree"]
    assert prov and prov[0]["unmerged_resolved"] == 1
    # the tree's f.c entry IS the worktree text
    scratch = orch._semantic_scratch_git.repo
    tree = orch._semantic_r_tree
    cat = subprocess.run(
        ["git", "-C", str(scratch), "cat-file", "-p", tree],
        capture_output=True, text=True)
    assert cat.returncode == 0
    blob = next(ln.split()[2].strip() for ln in
                cat.stdout.splitlines() if ln.endswith("f.c"))
    body = subprocess.run(
        ["git", "-C", str(scratch), "cat-file", "blob", blob],
        capture_output=True, text=True)
    assert body.stdout == "int t = 30; int feat = 20;\n"
    # ZERO MAIN GROWTH: the blob exists in the scratch, NOT the repo
    main = subprocess.run(
        ["git", "-C", str(repo), "cat-file", "-e", blob],
        capture_output=True)
    assert main.returncode != 0, \
        "the worktree blob must not enter the user's ODB"


def test_the_clean_index_path_is_unchanged(tmp_path):
    """CONTROL: a staged (resolved) index takes the ORIGINAL
    write-tree path — no fallback event, no skip."""
    repo = _no_restage_repo(tmp_path)
    git(repo, "add", "f.c")  # stage the resolution — the normal flow
    j = _Rec()
    orch = _stub(repo, j)
    Orchestrator._semantic_capture_r(orch, None)
    assert orch._semantic_r_tree
    events = [e for e, _ in j.events]
    assert "semantic_assurance_r_worktree" not in events
    assert "semantic_assurance_skipped" not in events


def test_a_non_unmerged_failure_keeps_the_skip(tmp_path):
    """CONTROL (the S29-342 pin's shape): when the failure is NOT the
    unmerged-index class (a broken gitdirs feed), the fallback finds
    nothing to resolve and the original observable decline stands —
    the fallback must never mask a diagnosable failure."""
    repo = _no_restage_repo(tmp_path)
    objects = repo / ".git" / "objects"
    j = _Rec()
    orch = _stub(repo, j)
    orch._semantic_git_dirs = lambda: (objects, Path("/nonexistent/idx"))
    Orchestrator._semantic_capture_r(orch, None)
    assert orch._semantic_r_tree is None
    events = [e for e, _ in j.events]
    assert "semantic_assurance_skipped" in events
    assert "semantic_assurance_r_worktree" not in events


def test_the_deleted_worktree_file_resolves_as_removed(tmp_path):
    """The deleted-resolution shape: an unmerged path whose worktree
    file is ABSENT resolves as removed — the tree still stamps."""
    repo = _no_restage_repo(tmp_path)
    (repo / "f.c").unlink()  # the resolution deleted the file
    j = _Rec()
    orch = _stub(repo, j)
    Orchestrator._semantic_capture_r(orch, None)
    assert orch._semantic_r_tree
    prov = [p for e, p in j.events
            if e == "semantic_assurance_r_worktree"]
    assert prov and prov[0]["unmerged_resolved"] == 1
    scratch = orch._semantic_scratch_git.repo
    cat = subprocess.run(
        ["git", "-C", str(scratch), "cat-file", "-p",
         orch._semantic_r_tree],
        capture_output=True, text=True)
    assert "f.c" not in cat.stdout
