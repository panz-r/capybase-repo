"""S30-84: THE SPECULATIVE BRANCH LIFECYCLE — the acting stage's
fork mechanics: an internal bookmark ref (the journal's minting)
plus an ISOLATED WORKTREE at the origin under the session scratch
(the authoritative repo untouched); the events and REAL charges
through the S30-83 bridge; the teardown journals FIRST (the record
survives), removes the worktree, deletes the bookmark; a worktree
failure refuses leave-no-trace."""

from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

from capybase.escalation_snapshot import (
    BRANCH_ATTEMPTED,
    COUNTEREVIDENCE_FOUND,
    DISCARDED,
    BridgedSpeculationJournal,
)
from capybase.speculative_branch import (
    close_speculative_branch,
    open_speculative_branch,
)


def _git(repo, *a):
    return subprocess.run(["git", "-C", str(repo), *a],
                          capture_output=True, text=True)


def _repo(tmp_path):
    repo = Path(tempfile.mkdtemp(prefix="s30-84-",
                                 dir=str(tmp_path))) / "r"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    (repo / "a.txt").write_text("one\n")
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "c1")
    (repo / "a.txt").write_text("two\n")
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "c2")
    return repo


def _origin(repo):
    return _git(repo, "rev-parse", "HEAD~1").stdout.strip()


def _ref_exists(repo, ref):
    return _git(repo, "rev-parse", "--verify",
                ref).returncode == 0


def test_the_fork_is_an_isolated_worktree_at_the_origin(tmp_path):
    repo = _repo(tmp_path)
    seen = []
    j = BridgedSpeculationJournal("sess", seen.append)
    scratch = tmp_path / "spec"
    origin = _origin(repo)
    b = open_speculative_branch(repo, j, origin, scratch)
    assert b.ref.startswith("refs/capybase/spec/sess/")
    assert _ref_exists(repo, b.ref)
    # the ref bookmarks the ORIGIN (the rewind point)
    assert _git(repo, "rev-parse", b.ref).stdout.strip() == origin
    # the isolated worktree: the origin's TREE checked out, the
    # main worktree untouched
    assert (Path(b.worktree) / "a.txt").read_text() == "one\n"
    assert (repo / "a.txt").read_text() == "two\n"
    # the event through the bridge (source of truth + sink)
    assert [e.kind for e in j.events()] == [BRANCH_ATTEMPTED]
    assert seen[0].branch_ref == b.ref
    assert f"origin {origin[:12]}" in seen[0].detail


def test_close_with_evidence_tears_down_clean(tmp_path):
    repo = _repo(tmp_path)
    seen = []
    j = BridgedSpeculationJournal("sess", seen.append)
    b = open_speculative_branch(repo, j, _origin(repo),
                                tmp_path / "spec")
    b.charge(1.25)
    b.charge(0.5)
    report = close_speculative_branch(
        repo, j, b,
        counter_evidence="the alternative realization removed "
                         "the failure signature at the focal pick")
    assert report == {"worktree_removed": True,
                      "ref_deleted": True, "ref_kept": False}
    assert not Path(b.worktree).exists()
    assert not _ref_exists(repo, b.ref)
    kinds = [e.kind for e in j.events()]
    assert kinds == [BRANCH_ATTEMPTED, COUNTEREVIDENCE_FOUND]
    assert j.events()[-1].resources == 1.75   # the REAL tally
    assert "focal pick" in j.events()[-1].detail


def test_rr_n50_locked_worktree_failure_does_not_leak(tmp_path):
    """RR-N-50: when `git worktree remove --force` FAILS, the old
    fallback only pruned admin metadata — and prune clears the admin
    entry only once the directory is GONE from disk, so the worktree
    AND its parent session dir leaked in /tmp (the report dict also
    said worktree_removed: False while the directory sat there).
    A LOCKED worktree makes the removal genuinely fail (single
    --force refuses locked worktrees — a real failure mode, no
    monkeypatching). history.py's law applies: always rmtree the
    path last; the parent cleanup and the report gate on DISK
    TRUTH."""
    repo = _repo(tmp_path)
    seen = []
    j = BridgedSpeculationJournal("sess", seen.append)
    b = open_speculative_branch(repo, j, _origin(repo),
                                tmp_path / "spec")
    # make git's removal genuinely fail
    _git(repo, "worktree", "lock", str(b.worktree))
    parent = Path(b.worktree).parent
    report = close_speculative_branch(repo, j, b)
    # the directory is GONE from disk (pre-fix: leaked)
    assert not Path(b.worktree).exists()
    # the parent session scratch is pruned too (pre-fix: gated on
    # git's returncode, skipped on failure)
    assert not parent.exists()
    # the report tells the DISK truth (pre-fix: False while the
    # directory sat there)
    assert report["worktree_removed"] is True
    assert report["ref_deleted"] is True


def test_close_discarded_charges_even_when_discarded(tmp_path):
    """M13-12's law: a discarded branch's REAL consumption never
    vanishes from the ledger."""
    repo = _repo(tmp_path)
    j = BridgedSpeculationJournal("sess", lambda ev: None)
    b = open_speculative_branch(repo, j, _origin(repo),
                                tmp_path / "spec")
    b.charge(0.75)
    close_speculative_branch(repo, j, b)
    last = j.events()[-1]
    assert last.kind == DISCARDED
    assert last.resources == 0.75
    assert not Path(b.worktree).exists()


def test_a_worktree_failure_refuses_leave_no_trace(tmp_path):
    """The ref is planted first; a worktree failure removes it —
    no bookmark, no half-fork (the S30-79 law at the acting
    stage's door)."""
    repo = _repo(tmp_path)
    j = BridgedSpeculationJournal("sess", lambda ev: None)
    # a FILE squatting the worktree path makes `worktree add` fail
    squat = tmp_path / "spec" / "0000"
    squat.parent.mkdir(parents=True)
    squat.write_text("not a dir\n")
    try:
        open_speculative_branch(repo, j, _origin(repo),
                                tmp_path / "spec")
        raise AssertionError("must refuse")
    except RuntimeError as exc:
        assert "worktree" in str(exc)
    # leave-no-trace: no ref, no branch_attempted event
    assert not _ref_exists(repo, "refs/capybase/spec/sess/0000")
    assert j.events() == ()


def test_the_orchestrator_wrappers_end_to_end(tmp_path):
    """The seats: open through _open_speculative_branch (the
    worktree under the SESSION root; the event namespaced on the
    session journal), close through _close_speculative_branch."""
    from capybase.config import Config
    from capybase.orchestrator import Orchestrator
    repo = _repo(tmp_path)
    cfg = Config()
    cfg.model.model = "fake"
    cfg.journal.store_snapshots = False
    orch = Orchestrator(cfg, repo=str(repo),
                        resolution_engine=None)
    b = orch._open_speculative_branch(_origin(repo))
    assert Path(b.worktree).is_relative_to(
        orch.paths.root / "spec-worktrees")
    evs = [e.event_type for e in orch.journal.read_events()]
    assert "speculation_branch_attempted" in evs
    b.charge(2.0)
    report = orch._close_speculative_branch(
        b, counter_evidence="the signature vanished")
    assert report["worktree_removed"] is True
    namespaced = [e for e in orch.journal.read_events()
                  if e.event_type.startswith("speculation_")]
    assert [e.event_type for e in namespaced] == [
        "speculation_branch_attempted",
        "speculation_counterevidence_found"]
    assert namespaced[-1].payload["resources"] == 2.0
    assert not Path(b.worktree).exists()


def test_a_double_close_is_refused_loudly(tmp_path):
    """THE S30-84b REVIEW FIX: a double close would journal a
    SECOND outcome event and DOUBLE-CHARGE the ledger — refused
    with a ValueError (the driver's bug made loud), the original
    event and charge intact."""
    repo = _repo(tmp_path)
    j = BridgedSpeculationJournal("sess", lambda ev: None)
    b = open_speculative_branch(repo, j, _origin(repo),
                                tmp_path / "spec")
    b.charge(1.0)
    close_speculative_branch(repo, j, b)
    try:
        close_speculative_branch(repo, j, b)
        raise AssertionError("must refuse")
    except ValueError as exc:
        assert "double-charge" in str(exc)
    assert [e.kind for e in j.events()] == [
        "branch_attempted", "discarded"]   # exactly one outcome
    assert j.charge_summary()["total"] == 1.0


def test_negative_charges_are_refused(tmp_path):
    """THE TALLY IS MONOTONE: a negative charge would silently
    un-charge the ledger — refused (append-only, like the journal
    it feeds)."""
    repo = _repo(tmp_path)
    j = BridgedSpeculationJournal("sess", lambda ev: None)
    b = open_speculative_branch(repo, j, _origin(repo),
                                tmp_path / "spec")
    b.charge(0.5)
    try:
        b.charge(-0.25)
        raise AssertionError("must refuse")
    except ValueError as exc:
        assert "monotone" in str(exc)
    assert b.charges == 0.5
    close_speculative_branch(repo, j, b)


def test_the_fork_works_from_a_mid_rebase_repo(tmp_path):
    """THE LIVE SHAPE (the S30-84b probe): the fork happens AT the
    escalation — the authoritative repo is mid-rebase. The fork
    works, the isolated worktree carries the origin's tree, and
    the main worktree's STOPPED REBASE is untouched through the
    whole lifecycle (before AND after the teardown)."""
    repo = _repo(tmp_path)
    # upstream and topic both change a.txt's one line from the
    # same parent — the rebase MUST stop in conflict
    _git(repo, "checkout", "-q", "-b", "upstream", "HEAD~1")
    (repo / "a.txt").write_text("UPSTREAM\n")
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "u1")
    _git(repo, "checkout", "-q", "-b", "topic", "HEAD~1")
    (repo / "a.txt").write_text("conflicting\n")
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "t1")
    r = _git(repo, "rebase", "upstream")
    assert r.returncode != 0                 # stopped mid-rebase
    tip = _git(repo, "rev-parse", "topic").stdout.strip()
    j = BridgedSpeculationJournal("sess", lambda ev: None)
    b = open_speculative_branch(repo, j, tip, tmp_path / "spec")
    assert (Path(b.worktree) / "a.txt").read_text() == \
        "conflicting\n"                       # the origin's tree
    assert "<<<<<<<" in (repo / "a.txt").read_text()
    report = close_speculative_branch(repo, j, b)
    assert report == {"worktree_removed": True,
                      "ref_deleted": True, "ref_kept": False}
    assert "<<<<<<<" in (repo / "a.txt").read_text()
    assert _git(repo, "rev-parse", "--verify",
                "REBASE_HEAD").returncode == 0   # still stopped


def test_rr20_69_kept_ref_reports_not_deleted(tmp_path):
    """RR20-69 (fails pre-fix): the keep_ref shape plants a dummy
    successful CompletedProcess, and the report computed ref_deleted
    from its returncode — so the ADOPTION-CANDIDATE teardown claimed
    {'ref_deleted': True, 'ref_kept': True} while the bookmark
    SURVIVED on disk (live-probed). A reader trusting ref_deleted
    would assume the ref already pruned and abort/redo the adoption
    against a bookmark it believes gone. The kept shape now reports
    ref_deleted False; the deleted shape's exact-dict pins above are
    the controls (unchanged)."""
    repo = _repo(tmp_path)
    seen = []
    j = BridgedSpeculationJournal("sess", seen.append)
    b = open_speculative_branch(repo, j, _origin(repo),
                                tmp_path / "spec")
    report = close_speculative_branch(
        repo, j, b,
        counter_evidence="the focal conflict vanished under the "
                         "alternative — the adoption-candidate shape",
        keep_ref=True)
    assert report == {"worktree_removed": True,
                      "ref_deleted": False, "ref_kept": True}
    # the bookmark survives on disk: the payload and the repo agree
    assert _ref_exists(repo, b.ref)
    # and the delete shape still reports the deletion
    b2 = open_speculative_branch(repo, j, _origin(repo),
                                 tmp_path / "spec2")
    r2 = close_speculative_branch(repo, j, b2)
    assert r2 == {"worktree_removed": True,
                  "ref_deleted": True, "ref_kept": False}
    assert not _ref_exists(repo, b2.ref)
