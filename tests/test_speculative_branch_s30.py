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
    SPEC_STARTED,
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
    # the event through the bridge (source of truth + sink); the
    # journal's own minted birth event precedes it
    assert [e.kind for e in j.events()] == [SPEC_STARTED, BRANCH_ATTEMPTED]
    assert seen[0].kind == SPEC_STARTED
    assert seen[1].branch_ref == b.ref
    assert f"origin {origin[:12]}" in seen[1].detail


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
    assert kinds == [SPEC_STARTED, BRANCH_ATTEMPTED, COUNTEREVIDENCE_FOUND]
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
    # leave-no-trace: no ref, no fork event (only the journal's
    # minted birth event)
    assert not _ref_exists(repo, "refs/capybase/spec/sess/0000")
    assert [e.kind for e in j.events()] == [SPEC_STARTED]


def test_a_journal_that_refuses_the_fork_event_leaves_no_trace(tmp_path):
    """The worktree was added and the ref planted when the journal's
    append raised; nothing caught it, no handle returned, and the
    caller's belt — which closes what a handle names — never ran: the
    ref and the worktree directory stayed. The teardown the worktree
    failure gets runs before this error surfaces too."""
    repo = _repo(tmp_path)
    scratch = tmp_path / "spec"

    class _Refusing(BridgedSpeculationJournal):
        def append(self, *a, **kw):
            raise OSError(28, "No space left on device")

    j = _Refusing("sess", lambda ev: None)
    try:
        open_speculative_branch(repo, j, _origin(repo), scratch)
        raise AssertionError("must raise")
    except OSError as exc:
        assert "No space left" in str(exc)
    assert not _ref_exists(repo, "refs/capybase/spec/sess/0000")
    assert not (scratch / "0000").exists()
    listed = _git(repo, "worktree", "list", "--porcelain").stdout
    assert listed.count("worktree ") == 1      # the main worktree alone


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
    # the minted birth event opened the namespaced ride
    assert [e.event_type for e in namespaced] == [
        "speculation_started",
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
        SPEC_STARTED, "branch_attempted",
        "discarded"]   # exactly one outcome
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


def test_rr27_12_late_flag_journal_failure_retry_and_finite_charges(tmp_path):
    """RR27-12 (Leg A + the NaN charge adopted — fails pre-fix; the
    parent-eviction claim REJECTED under RR-N-50's standing pin):
    (A) branch.closed flipped BEFORE the journal append — a failed
    append (disk full, a lock) leaked the worktree and ref FOREVER:
    the caller's belt retry (run_counterfactual's except-
    BaseException close) hit the already-closed ValueError and gave
    up (probe pre-fix verbatim). The flag flips only on a COMPLETED
    close now: a journal failure still tears down (the finally), the
    error re-raises with closed still False, and the retry re-
    journals (the failed event never landed — no double charge) over
    an idempotent teardown. (B) a NaN charge escapes every <
    comparison and poisoned the tally permanently (every later
    charge stayed NaN); non-finite refuses by name. The parent-rmdir
    'eviction' claim is observation-false — rmdir cannot delete a
    non-empty root, and the parent prune is RR-N-50's own pinned
    leave-no-trace law."""
    from unittest.mock import Mock
    from capybase.speculative_branch import (
        SpeculativeBranch, close_speculative_branch,
    )

    # Leg A: the flag is late — the failed close leaves closed=False
    # (pre-fix: True) and the retry COMPLETES with exactly one event
    branch = SpeculativeBranch(
        ref="refs/capybase/spec/s1/0001", origin_oid="abc",
        worktree=str(tmp_path / "wt_x"))
    faulty = Mock()
    faulty.append.side_effect = OSError("disk full")
    with __import__("pytest").raises(OSError):
        close_speculative_branch(Mock(), faulty, branch)
    assert branch.closed is False            # pre-fix: True, sealed

    # review residual (fails pre-residual-fix): a journal failure's
    # teardown is COMPLETE — the ref deletion rides the finally too
    # (the round's first cut cleaned the worktree but left the
    # bookmark until a retry; a spy probe showed no update-ref ran)
    repo2 = _repo(tmp_path)
    seen2 = []
    j2 = BridgedSpeculationJournal("s2", seen2.append)
    b2 = open_speculative_branch(repo2, j2, _origin(repo2),
                                 tmp_path / "spec2")
    ref_existed = _ref_exists(repo2, b2.ref)
    faulty2 = Mock()
    faulty2.append.side_effect = OSError("disk full")
    with __import__("pytest").raises(OSError):
        close_speculative_branch(repo2, faulty2, b2)
    assert ref_existed and not _ref_exists(repo2, b2.ref)
    assert not Path(b2.worktree).exists()

    good = Mock()
    report = close_speculative_branch(Mock(), good, branch)
    assert branch.closed is True
    assert good.append.call_count == 1       # one event, no double
    assert report["worktree_removed"] is True

    # a successful close journals exactly once (control — the
    # record-first doctrine stands)
    b2 = SpeculativeBranch(ref="r2", origin_oid="o",
                           worktree=str(tmp_path / "wt_y"))
    j2 = Mock()
    close_speculative_branch(Mock(), j2, b2, counter_evidence="ev")
    assert j2.append.call_count == 1 and b2.closed is True
    with __import__("pytest").raises(ValueError, match="already closed"):
        close_speculative_branch(Mock(), j2, b2)

    # Leg B: non-finite charges refuse; the tally stays honest
    b3 = SpeculativeBranch(ref="r3", origin_oid="o", worktree="/tmp/z")
    for bad in (float("nan"), float("inf"), -1.0):
        with __import__("pytest").raises(ValueError, match="refused"):
            b3.charge(bad)
    b3.charge(1.5)
    b3.charge(2.5)
    assert b3.charges == 4.0
