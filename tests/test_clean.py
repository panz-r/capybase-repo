"""capybase clean — the no-trace contract for unpromoted state.

Every test builds a hermetic repo, seeds the full state inventory
(candidate + backup branches, recovery refs, a live worktree, the
.rebase-agent/ tree, real commits on the candidate branch), and
asserts the clean contract: capybase's refs/worktrees/state gone, its
objects UNPINNED (no ref, no reflog reaches them) but NEVER purged by
clean itself, and the user's branches/reflogs/objects untouched —
including reflog-protected recovery data, which the historical
reflog-expire + gc --prune=now pair destroyed.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import os

import pytest

from capybase.cleanup import clean_capybase_state
from capybase.git_backend import GitBackend


@pytest.fixture(autouse=True)
def _sweep_worktree_scratch():
    """RR47-42: test_clean's five mkdtemp worktrees relied on the
    behavior-under-test for their OWN teardown — a failing clean left
    the capybase-* dir in /tmp. The autouse sweep owns teardown now
    (idempotent when the behavior cleaned up).
    RR48-02 (RF-941, the owned-prefix teardown law): the sweep matches
    ONLY the exact prefixes THIS module mints — the first landing
    globbed /tmp/capybase-*, which matches /tmp/capybase-live (the
    live harness's results root) and any concurrent session's
    capybase-lookahead/causal/futureprobe worktrees: a data-loss
    sweep, the AGENTS.md scratch law inverted by this very fixture."""
    import glob
    import shutil
    import tempfile
    yield
    for prefix in ("capybase-candidate-", "capybase-dryrun-",
                   "capybase-wt-"):
        for d in glob.glob(os.path.join(tempfile.gettempdir(),
                                        prefix + "*")):
            shutil.rmtree(d, ignore_errors=True)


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
    return repo


def _seed_state(repo: Path) -> str:
    """Create the full unpromoted-state inventory; return the candidate tip."""
    # A real commit on the candidate branch (objects that must end up
    # unpinned).
    subprocess.run(
        ["git", "checkout", "-q", "-b", "capybase/candidate/main@20260905-1"],
        cwd=repo, check=True)
    # Substantial + incompressible so the object-survival assertions
    # below track real objects, not metadata.
    import os
    (repo / "g.bin").write_bytes(os.urandom(200_000))
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-qm", "candidate c2"], cwd=repo, check=True)
    tip = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo,
                         capture_output=True, text=True).stdout.strip()
    subprocess.run(["git", "checkout", "-q", "main"], cwd=repo, check=True)
    # A backup branch + recovery refs.
    subprocess.run(
        ["git", "branch", "capybase/backup/main@20260905-1"], cwd=repo, check=True)
    subprocess.run(
        ["git", "update-ref", "refs/rebase-agent/abc123/start", tip],
        cwd=repo, check=True)
    subprocess.run(
        ["git", "update-ref", "refs/rebase-agent/abc123/step-1", tip],
        cwd=repo, check=True)
    # The on-disk state root.
    d = repo / ".rebase-agent" / "candidates" / "x"
    d.mkdir(parents=True)
    (d / "session_state.json").write_text(json.dumps({"outcome": "success"}))
    (repo / ".rebase-agent" / "sessions" / "s1").mkdir(parents=True)
    (repo / ".rebase-agent" / "sessions" / "s1" / "journal.jsonl").write_text(
        '{"e": 1}\n')
    return tip


def _ref_exists(repo: Path, ref: str) -> bool:
    r = subprocess.run(["git", "rev-parse", "--verify", "--quiet", ref],
                       cwd=repo, capture_output=True, text=True)
    return r.returncode == 0


def _object_exists(repo: Path, oid: str) -> bool:
    r = subprocess.run(["git", "cat-file", "-e", oid], cwd=repo,
                       capture_output=True, text=True)
    return r.returncode == 0


def _reachable_from_ref_or_reflog(repo: Path, oid: str) -> bool:
    r = subprocess.run(["git", "rev-list", "--all", "--reflog"],
                       cwd=repo, capture_output=True, text=True)
    return oid in r.stdout.split()


def test_clean_removes_all_state_objects_never_purged(tmp_path):
    repo = _repo(tmp_path)
    tip = _seed_state(repo)
    assert _object_exists(repo, tip)
    report = clean_capybase_state(repo)
    assert not report.refused
    assert not _ref_exists(repo, "capybase/candidate/main@20260905-1")
    assert not _ref_exists(repo, "capybase/backup/main@20260905-1")
    assert not _ref_exists(repo, "refs/rebase-agent/abc123/start")
    assert not (repo / ".rebase-agent").exists()
    # The candidate's commits are never purged by clean: this synthetic
    # seeding commits on the MAIN repo's HEAD, so the tip legitimately
    # stays reachable from HEAD's reflog — and clean must leave exactly
    # that (the old global expire destroyed it).
    assert _object_exists(repo, tip)
    assert report.git_size_after <= report.git_size_before


def test_dry_run_mutates_nothing(tmp_path):
    repo = _repo(tmp_path)
    tip = _seed_state(repo)
    report = clean_capybase_state(repo, dry_run=True)
    assert report.dry_run and not report.refused
    assert len(report.candidate_branches) == 1
    assert len(report.backup_branches) == 1
    assert len(report.recovery_refs) == 2
    assert _ref_exists(repo, "capybase/candidate/main@20260905-1")
    assert (repo / ".rebase-agent").exists()
    assert _object_exists(repo, tip)


def test_user_state_untouched(tmp_path):
    repo = _repo(tmp_path)
    _seed_state(repo)
    subprocess.run(["git", "branch", "my-branch"], cwd=repo, check=True)
    head_reflog = subprocess.run(
        ["git", "reflog", "main"], cwd=repo, capture_output=True, text=True
    ).stdout
    report = clean_capybase_state(repo)
    assert not report.refused
    assert _ref_exists(repo, "main") and _ref_exists(repo, "my-branch")
    # The user's reflogs are never expired — no entry disappears.
    after = subprocess.run(["git", "reflog", "main"], cwd=repo,
                           capture_output=True, text=True).stdout
    assert after == head_reflog


def test_live_candidate_worktree_removed(tmp_path):
    repo = _repo(tmp_path)
    tip = _seed_state(repo)
    # Placed where capybase places trees (the tempdir placement, the
    # sibling tests' convention): every ownership signal — the
    # capybase-named branch included — counts only there; an off-root
    # checkout on a capybase branch is the user's and survives clean.
    import tempfile
    wt = Path(tempfile.mkdtemp(prefix="capybase-candidate-"))
    subprocess.run(
        ["git", "worktree", "add", str(wt),
         "capybase/candidate/main@20260905-1"],
        cwd=repo, check=True)
    assert wt.exists()
    report = clean_capybase_state(repo)
    assert not report.refused
    assert not wt.exists()
    assert not _ref_exists(repo, "capybase/candidate/main@20260905-1")
    assert _object_exists(repo, tip)


def test_candidate_mode_objects_unpinned_after_clean(tmp_path):
    """The REAL candidate flow: the commit is made INSIDE a linked
    worktree, so its HEAD reflog lives in the worktree admin dir and
    dies with the worktree removal; the branch's reflog dies with the
    branch. After clean the object is unpinned — reachable from no ref
    and no reflog — yet it exists: git's own maintenance will age it
    out, clean never purges. (Regression pin for the teardown's
    unpinned property.)"""
    import tempfile
    repo = _repo(tmp_path)
    wt = Path(tempfile.mkdtemp(prefix="capybase-candidate-"))
    subprocess.run(
        ["git", "worktree", "add", "-b", "capybase/candidate/flow@t",
         str(wt), "HEAD"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "--allow-empty", "-m", "in-wt"],
                   cwd=wt, check=True)
    cand = subprocess.run(["git", "rev-parse", "HEAD"], cwd=wt,
                          capture_output=True, text=True).stdout.strip()
    report = clean_capybase_state(repo)
    assert not report.refused
    assert not wt.exists()
    assert not _ref_exists(repo, "capybase/candidate/flow@t")
    assert _object_exists(repo, cand)
    assert not _reachable_from_ref_or_reflog(repo, cand)


def test_refuses_mid_operation(tmp_path, monkeypatch):
    repo = _repo(tmp_path)
    _seed_state(repo)
    monkeypatch.setattr(
        GitBackend, "operation_in_progress",
        lambda self: "rebase", raising=True)
    report = clean_capybase_state(repo)
    assert report.refused and "in progress" in report.refused
    assert _ref_exists(repo, "capybase/candidate/main@20260905-1")


def test_already_clean_repo_is_a_noop(tmp_path):
    repo = _repo(tmp_path)
    report = clean_capybase_state(repo)
    assert not report.refused
    assert report.candidate_branches == []
    assert report.state_dir_bytes == 0
    assert "0" in report.summary()


class TestCrashRecovery:
    """Crashed runs / reboots bypass the finally-teardown — clean must
    still find and remove everything from the surviving signals alone."""

    def test_branchless_worktree_removed_via_admin_name(self, tmp_path):
        # Crash + partial escalation cleanup deleted the branch; the
        # worktree dir and its admin entry survive. Ownership is still
        # provable from the admin name / path prefix.
        import tempfile
        repo = _repo(tmp_path)
        tip = _seed_state(repo)
        wt = Path(tempfile.mkdtemp(prefix="capybase-candidate-"))
        subprocess.run(
            ["git", "worktree", "add", str(wt),
             "capybase/candidate/main@20260905-1"],
            cwd=repo, check=True)
        # Simulate the partial cleanup: force-delete the checked-out
        # branch ref directly (a crash path git normally guards).
        subprocess.run(
            ["git", "-C", str(wt), "checkout", "-q", "--detach"], check=True)
        subprocess.run(
            ["git", "update-ref", "-d",
             "refs/heads/capybase/candidate/main@20260905-1"],
            cwd=repo, check=True)
        assert wt.exists()
        report = clean_capybase_state(repo)
        assert not report.refused
        assert not wt.exists()
        assert not (repo / ".git" / "worktrees").exists() or \
            not any((repo / ".git" / "worktrees").iterdir())
        assert _object_exists(repo, tip)

    def test_reboot_wiped_worktree_dir_admin_pruned(self, tmp_path):
        # The temp dir vanished (reboot); the admin entry survives.
        import tempfile
        repo = _repo(tmp_path)
        _seed_state(repo)
        wt = Path(tempfile.mkdtemp(prefix="capybase-candidate-"))
        subprocess.run(
            ["git", "worktree", "add", str(wt),
             "capybase/candidate/main@20260905-1"],
            cwd=repo, check=True)
        shutil.rmtree(wt)  # the "reboot"
        report = clean_capybase_state(repo, dry_run=True)
        assert not report.refused
        report = clean_capybase_state(repo)
        assert not report.refused
        assert not (repo / ".git" / "worktrees").exists() or \
            not any((repo / ".git" / "worktrees").iterdir())

    def test_dryrun_branches_and_worktrees_cleaned(self, tmp_path):
        # A crashed --dry-run rehearsal leaves capybase/dryrun/<session>
        # branches and a capybase-dryrun-* worktree.
        import tempfile
        repo = _repo(tmp_path)
        subprocess.run(
            ["git", "branch", "capybase/dryrun/sess-42"], cwd=repo, check=True)
        wt = Path(tempfile.mkdtemp(prefix="capybase-dryrun-"))
        subprocess.run(
            ["git", "worktree", "add", str(wt), "capybase/dryrun/sess-42"],
            cwd=repo, check=True)
        report = clean_capybase_state(repo)
        assert not report.refused
        assert not _ref_exists(repo, "capybase/dryrun/sess-42")
        assert not wt.exists()


def test_crashed_worktree_mid_rebase_is_discarded(tmp_path):
    """THE crash scenario: capybase died mid-rebase inside its worktree.

    The rebase state lives in the WORKTREE's git dir
    (.git/worktrees/<name>/rebase-merge) — invisible to the main repo's
    operation_in_progress check, so clean does not refuse (correct: an
    owned worktree's rebase state is capybase's by construction, and
    discarding it is the point). Double-force removal clears the live
    rebase state; the branch, admin entries, and objects follow.
    """
    repo = _repo(tmp_path)
    # A conflicting side branch to stop the inner rebase at a conflict.
    subprocess.run(["git", "checkout", "-q", "-b", "other"], cwd=repo, check=True)
    (repo / "f.txt").write_text("two\n")
    subprocess.run(["git", "commit", "-aqm", "c2"], cwd=repo, check=True)
    subprocess.run(["git", "checkout", "-q", "main"], cwd=repo, check=True)
    (repo / "f.txt").write_text("three\n")
    subprocess.run(["git", "commit", "-aqm", "c3"], cwd=repo, check=True)
    subprocess.run(
        ["git", "branch", "capybase/candidate/main@t1", "other"],
        cwd=repo, check=True)
    import tempfile
    wt = Path(tempfile.mkdtemp(prefix="capybase-candidate-"))
    subprocess.run(
        ["git", "worktree", "add", str(wt), "capybase/candidate/main@t1"],
        cwd=repo, check=True)
    r = subprocess.run(["git", "-C", str(wt), "rebase", "main"],
                       cwd=repo, capture_output=True, text=True)
    assert r.returncode != 0  # stopped at the conflict
    admin = repo / ".git" / "worktrees" / wt.name
    assert (admin / "rebase-merge").exists()  # mid-rebase, live
    # The main repo is idle — the crashed state is invisible to it.
    assert GitBackend(repo).operation_in_progress() is None
    report = clean_capybase_state(repo)
    assert not report.refused
    assert not wt.exists()
    assert not admin.exists()
    assert not _ref_exists(repo, "capybase/candidate/main@t1")


class TestCrashedInPlaceRebase:
    """A crashed --in-place run leaves the MAIN repo mid-rebase with
    sentinels the operator cannot reason about (they never started it,
    and don't know the session). When capybase's records attribute the
    rebase, clean aborts it itself and keeps cleaning."""

    def _crash_in_place(self, repo: Path, session: str = "sess-crash1"):
        # conflicting branches, then stop the main repo mid-rebase
        subprocess.run(["git", "checkout", "-q", "-b", "other"], cwd=repo, check=True)
        (repo / "f.txt").write_text("two\n")
        subprocess.run(["git", "commit", "-aqm", "c2"], cwd=repo, check=True)
        subprocess.run(["git", "checkout", "-q", "main"], cwd=repo, check=True)
        (repo / "f.txt").write_text("three\n")
        subprocess.run(["git", "commit", "-aqm", "c3"], cwd=repo, check=True)
        r = subprocess.run(["git", "rebase", "other"], cwd=repo,
                           capture_output=True, text=True)
        assert r.returncode != 0
        assert (repo / ".git" / "rebase-merge").exists()
        # the crashed session: an unfinished journal + recovery refs
        d = repo / ".rebase-agent" / "sessions" / session
        d.mkdir(parents=True)
        (d / "journal.jsonl").write_text(
            '{"event_type": "session_started"}\n'
            '{"event_type": "step_started"}\n'
            '{"event_type": "conflict_detected"}\n')
        subprocess.run(
            ["git", "update-ref", f"refs/rebase-agent/{session}/start",
             subprocess.run(["git", "rev-parse", "main~1"], cwd=repo,
                            capture_output=True, text=True).stdout.strip()],
            cwd=repo, check=True)

    def test_attributed_rebase_is_aborted_and_cleaned(self, tmp_path):
        repo = _repo(tmp_path)
        self._crash_in_place(repo)
        pre = subprocess.run(["git", "rev-parse", "main"], cwd=repo,
                             capture_output=True, text=True).stdout.strip()
        report = clean_capybase_state(repo)
        assert not report.refused
        assert report.aborted_session == "sess-crash1"
        # the rebase was aborted back to the pre-rebase HEAD
        now = subprocess.run(["git", "rev-parse", "main"], cwd=repo,
                             capture_output=True, text=True).stdout.strip()
        assert now == pre
        assert GitBackend(repo).operation_in_progress() is None
        assert not _ref_exists(repo, "refs/rebase-agent/sess-crash1/start")
        assert not (repo / ".rebase-agent").exists()

    def test_user_owned_rebase_still_refuses(self, tmp_path):
        repo = _repo(tmp_path)
        subprocess.run(["git", "checkout", "-q", "-b", "other"], cwd=repo, check=True)
        (repo / "f.txt").write_text("two\n")
        subprocess.run(["git", "commit", "-aqm", "c2"], cwd=repo, check=True)
        subprocess.run(["git", "checkout", "-q", "main"], cwd=repo, check=True)
        (repo / "f.txt").write_text("three\n")
        subprocess.run(["git", "commit", "-aqm", "c3"], cwd=repo, check=True)
        subprocess.run(["git", "rebase", "other"], cwd=repo,
                       capture_output=True, text=True)
        report = clean_capybase_state(repo)
        assert report.refused and "in progress" in report.refused
        assert (repo / ".git" / "rebase-merge").exists()  # untouched

    def test_stale_crashed_session_does_not_capture_a_new_user_rebase(
            self, tmp_path):
        # A crashed capybase session lingers (old journal); the user then
        # starts their OWN rebase. The contemporaneity window must keep
        # clean from aborting the user's rebase.
        import os, time
        repo = _repo(tmp_path)
        self._crash_in_place(repo)
        subprocess.run(["git", "rebase", "--abort"], cwd=repo, check=True)
        # backdate the crashed journal far enough to fail the window
        j = repo / ".rebase-agent" / "sessions" / "sess-crash1" / "journal.jsonl"
        old = time.time() - 3600
        os.utime(j, (old, old))
        # the user's own rebase now
        r = subprocess.run(["git", "rebase", "other"], cwd=repo,
                           capture_output=True, text=True)
        assert r.returncode != 0
        report = clean_capybase_state(repo)
        assert report.refused
        assert (repo / ".git" / "rebase-merge").exists()  # untouched


class TestRunLiveness:
    """Git's sentinels say an op is unfinished — nothing about WHO or
    whether anything is alive. The run lock answers liveness; a copied
    directory inherits the ORIGINAL's lock, which must read as not-ours
    (the live process belongs to the original path, not the copy)."""

    def _live_child_lock(self, repo: Path, lock_repo: Path):
        import subprocess as sp, time
        child = sp.Popen(["sleep", "120"])
        from capybase.runlock import _start_time, lock_path
        p = lock_path(repo)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(__import__("json").dumps({
            "pid": child.pid,
            "start_time": _start_time(child.pid),
            "repo": str(lock_repo.resolve()),
        }))
        time.sleep(0.05)
        return child

    def test_live_run_on_this_repo_refuses(self, tmp_path):
        repo = _repo(tmp_path)
        child = self._live_child_lock(repo, repo)
        try:
            report = clean_capybase_state(repo)
            assert report.refused and "pid" in report.refused
        finally:
            child.kill(); child.wait()

    def test_copied_dir_with_originals_live_lock_is_cleanable(self, tmp_path):
        # The original run is ALIVE — but on the original path. The copy's
        # inherited lock records a different repo; clean must proceed.
        (tmp_path / "original").mkdir()
        original = _repo(tmp_path / "original")
        copy = tmp_path / "the-copy"
        shutil.copytree(original, copy)
        child = self._live_child_lock(copy, original)  # lock names ORIGINAL
        try:
            report = clean_capybase_state(copy)
            assert not report.refused
        finally:
            child.kill(); child.wait()

    def test_stale_lock_dead_pid_is_cleanable(self, tmp_path):
        repo = _repo(tmp_path)
        from capybase.runlock import lock_path
        p = lock_path(repo)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text('{"pid": 999999, "start_time": "1", "repo": "'
                     + str(repo.resolve()) + '"}')
        report = clean_capybase_state(repo)
        assert not report.refused

    def test_unattributable_op_aborts_with_flag_only(self, tmp_path):
        # An in-progress rebase with NO capybase records: attribution
        # impossible (the "we probably can't determine" case). Refused
        # by default; --abort-in-progress is the operator's assertion.
        repo = _repo(tmp_path)
        subprocess.run(["git", "checkout", "-q", "-b", "other"], cwd=repo, check=True)
        (repo / "f.txt").write_text("two\n")
        subprocess.run(["git", "commit", "-aqm", "c2"], cwd=repo, check=True)
        subprocess.run(["git", "checkout", "-q", "main"], cwd=repo, check=True)
        (repo / "f.txt").write_text("three\n")
        subprocess.run(["git", "commit", "-aqm", "c3"], cwd=repo, check=True)
        subprocess.run(["git", "rebase", "other"], cwd=repo,
                       capture_output=True, text=True)
        refused = clean_capybase_state(repo)
        assert refused.refused and "--abort-in-progress" in refused.refused
        assert (repo / ".git" / "rebase-merge").exists()
        done = clean_capybase_state(repo, abort_in_progress=True)
        assert not done.refused
        assert "--abort-in-progress" in done.aborted_session
        assert GitBackend(repo).operation_in_progress() is None


class TestUserRecoveryDataNeverPurged:
    """Clean touches no object-store machinery: a user's reflog-protected
    recovery objects survive with their normal git grace period intact.
    (The historical expire+gc pair destroyed exactly these — a commit
    orphaned by a reset was GONE after a clean.)"""

    def test_amended_away_commit_recoverable(self, tmp_path):
        repo = _repo(tmp_path)
        _seed_state(repo)
        subprocess.run(
            ["git", "commit", "-q", "--allow-empty", "-m", "precious"],
            cwd=repo, check=True)
        precious = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo,
                                  capture_output=True, text=True).stdout.strip()
        subprocess.run(
            ["git", "commit", "-q", "--amend", "--allow-empty",
             "-m", "amended"],
            cwd=repo, check=True)
        # precious is now unreachable, protected only by main's reflog.
        report = clean_capybase_state(repo)
        assert not report.refused
        assert _object_exists(repo, precious)
        r = subprocess.run(["git", "rev-parse", "main@{1}"], cwd=repo,
                           capture_output=True, text=True)
        assert r.stdout.strip() == precious  # the original entry survives

    def test_deleted_branch_recovery_window_unchanged(self, tmp_path):
        repo = _repo(tmp_path)
        _seed_state(repo)
        subprocess.run(
            ["git", "commit", "-q", "--allow-empty", "-m", "victim-tip"],
            cwd=repo, check=True)
        victim = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo,
                                capture_output=True, text=True).stdout.strip()
        subprocess.run(["git", "reset", "-q", "--hard", "HEAD~1"],
                       cwd=repo, check=True)
        # the plan's shape: a branch carrying the orphaned commit, deleted
        subprocess.run(["git", "branch", "victim", victim], cwd=repo, check=True)
        subprocess.run(["git", "branch", "-D", "victim"], cwd=repo, check=True)
        report = clean_capybase_state(repo)
        assert not report.refused
        assert _object_exists(repo, victim)
        # the reflog entry from the commit itself is untouched
        r = subprocess.run(["git", "rev-parse", "main@{1}"], cwd=repo,
                           capture_output=True, text=True)
        assert r.stdout.strip() == victim

    def test_dropped_stash_not_purged(self, tmp_path):
        repo = _repo(tmp_path)
        _seed_state(repo)
        (repo / "f.txt").write_text("stash-me\n")
        subprocess.run(["git", "add", "f.txt"], cwd=repo, check=True)
        subprocess.run(["git", "stash"], cwd=repo, check=True)
        stash_oid = subprocess.run(["git", "rev-parse", "stash"], cwd=repo,
                                   capture_output=True, text=True).stdout.strip()
        subprocess.run(["git", "stash", "drop"], cwd=repo, check=True)
        report = clean_capybase_state(repo)
        assert not report.refused
        # clean neither pruned the dropped stash nor altered anything
        # about it — its recoverability (git's own grace period) is
        # exactly as it was after the drop.
        assert _object_exists(repo, stash_oid)

    def test_loose_hash_object_survives(self, tmp_path):
        repo = _repo(tmp_path)
        _seed_state(repo)
        blob_oid = subprocess.run(
            ["git", "hash-object", "-w", "--stdin"],
            input=b"user data nobody references\n", cwd=repo,
            capture_output=True, check=True).stdout.decode().strip()
        report = clean_capybase_state(repo)
        assert not report.refused
        assert _object_exists(repo, blob_oid)

    def test_log_all_ref_updates_always(self, tmp_path):
        # core.logAllRefUpdates=always gives reflogs to NON-branch refs
        # too (refs/rebase-agent/...) — clean must still remove capybase's
        # state completely (reflog files included) WITHOUT a global expiry.
        repo = _repo(tmp_path)
        subprocess.run(
            ["git", "config", "core.logAllRefUpdates", "always"],
            cwd=repo, check=True)
        _seed_state(repo)
        subprocess.run(
            ["git", "commit", "-q", "--allow-empty", "-m", "precious"],
            cwd=repo, check=True)
        precious = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo,
                                  capture_output=True, text=True).stdout.strip()
        subprocess.run(
            ["git", "commit", "-q", "--amend", "--allow-empty",
             "-m", "amended"],
            cwd=repo, check=True)
        main_reflog = subprocess.run(
            ["git", "reflog", "main"], cwd=repo,
            capture_output=True, text=True).stdout
        report = clean_capybase_state(repo)
        assert not report.refused
        assert not _ref_exists(repo, "refs/rebase-agent/abc123/start")
        ra_logs = repo / ".git" / "logs" / "refs" / "rebase-agent"
        assert not ra_logs.exists() or not any(ra_logs.rglob("*"))
        assert _object_exists(repo, precious)
        after = subprocess.run(
            ["git", "reflog", "main"], cwd=repo,
            capture_output=True, text=True).stdout
        assert after == main_reflog  # not one user entry expired


def test_rr16_31_session_branches_clean_without_crashing(tmp_path):
    """RR16-31: cleanup enumerates the WHOLE capybase branch namespace
    (its module contract: 'candidate, dryrun, and backup — the whole
    capybase branch namespace') but delete_ref's rail whitelisted only
    the three known sub-prefixes — a crashed run's branch DIRECTLY
    under capybase/ (capybase/session-<id>) raised GitError mid-loop,
    aborting the clean before recovery refs and state dirs. The rail
    now allows refs/heads/capybase/ as a whole: everything under it
    is capybase's own by construction, and the user's branches stay
    refused (the rail's purpose is unchanged)."""
    repo = _repo(tmp_path)
    subprocess.run(["git", "branch", "capybase/session-4a8f9b"],
                   cwd=repo, check=True)
    subprocess.run(["git", "branch", "feature-user"],
                   cwd=repo, check=True)
    report = clean_capybase_state(repo)          # pre-fix: GitError
    assert report.candidate_branches == ["capybase/session-4a8f9b"]
    # the crash used to abort the loop; now the branch is GONE
    assert subprocess.run(
        ["git", "rev-parse", "--verify", "-q", "capybase/session-4a8f9b"],
        cwd=repo).returncode != 0
    # the user's branch never entered the rail's reach
    assert subprocess.run(
        ["git", "rev-parse", "--verify", "-q", "feature-user"],
        cwd=repo).returncode == 0
    from capybase.git_backend import GitError
    with pytest.raises(GitError, match="refuses to delete"):
        GitBackend(repo).delete_ref("feature-user")


def test_rr18_35_attributed_rebase_aborts_in_linked_worktree(tmp_path):
    """RR18-35 (fails pre-fix): the state-dir probe hardcoded
    repo/.git/rebase-merge — in a LINKED WORKTREE `.git` is a
    pointer FILE, so both .exists() checks read False and every
    attributable worktree rebase silently declined (probe pre-fix:
    _try_abort_capybase_rebase returned '' with a live rebase, an
    unfinished journal, and the recovery ref all present) — the
    caller then refused to clean: 'a rebase is already in
    progress'."""
    import tempfile
    repo = _repo(tmp_path)
    subprocess.run(["git", "checkout", "-q", "-b", "other"], cwd=repo, check=True)
    (repo / "f.txt").write_text("two\n")
    subprocess.run(["git", "commit", "-aqm", "c2"], cwd=repo, check=True)
    subprocess.run(["git", "checkout", "-q", "main"], cwd=repo, check=True)
    (repo / "f.txt").write_text("three\n")
    subprocess.run(["git", "commit", "-aqm", "c3"], cwd=repo, check=True)
    wt = Path(tempfile.mkdtemp(prefix="capybase-wt-"))
    subprocess.run(["git", "worktree", "add", str(wt), "other"],
                   cwd=repo, check=True)
    assert (wt / ".git").is_file()  # the linked-worktree shape
    r = subprocess.run(["git", "-C", str(wt), "rebase", "main"],
                       capture_output=True, text=True)
    assert r.returncode != 0  # stopped mid-rebase
    from capybase.git_backend import GitBackend
    assert GitBackend(wt).operation_in_progress() == "rebase"
    # capybase's crashed-session records, read FROM the worktree
    d = wt / ".rebase-agent" / "sessions" / "sess-wt1"
    d.mkdir(parents=True)
    (d / "journal.jsonl").write_text(
        '{"event_type": "session_started"}\n'
        '{"event_type": "step_started"}\n')
    subprocess.run(
        ["git", "update-ref", "refs/rebase-agent/sess-wt1/start",
         subprocess.run(["git", "rev-parse", "main~1"], cwd=repo,
                        capture_output=True, text=True).stdout.strip()],
        cwd=repo, check=True)
    from capybase.cleanup import _try_abort_capybase_rebase
    got = _try_abort_capybase_rebase(GitBackend(wt), wt)
    assert got == "sess-wt1", repr(got)
    assert GitBackend(wt).operation_in_progress() is None


def test_a_run_that_starts_while_clean_works_blocks_the_removal(tmp_path,
                                                                monkeypatch):
    """Liveness is scanned first; up to two 120 s aborts and an inventory
    follow, and then the worktrees are force-removed and the state
    directory deleted. A run that started in between (a keeper relaunching
    after a kill is one way) had both happen under it. The scan is taken
    again right before anything is removed."""
    import capybase.cleanup as cleanup_mod
    repo = _repo(tmp_path)
    _seed_state(repo)
    wt = tmp_path / "wt"
    subprocess.run(
        ["git", "worktree", "add", str(wt),
         "capybase/candidate/main@20260905-1"],
        cwd=repo, check=True)
    # nothing is live for the first scan; a run has started by the time
    # the inventory is taken (the first _dir_size comes right after it)
    started = {"v": False}
    real_size, real_lock = cleanup_mod._dir_size, cleanup_mod.live_lock

    def _size(path):
        started["v"] = True
        return real_size(path)

    def _lock(root):
        return {"pid": 4242} if started["v"] else real_lock(root)

    monkeypatch.setattr(cleanup_mod, "_dir_size", _size)
    monkeypatch.setattr(cleanup_mod, "live_lock", _lock)
    report = clean_capybase_state(repo)
    assert report.refused and "pid 4242" in report.refused, report.refused
    assert wt.exists()                                  # the run's worktree
    assert (repo / ".rebase-agent" / "sessions" / "s1").exists()   # its state
    assert _ref_exists(repo, "capybase/candidate/main@20260905-1")
