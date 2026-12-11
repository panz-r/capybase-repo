"""Tests for the rebase pre-flight checks.

The preflight must refuse to touch the repo on a bad starting state: a
half-finished operation, a detached HEAD, an unknown target, a dirty tree, a
self-rebase. Each blocking failure short-circuits ``rebase()`` with a clear
GitError before any rebase is started. The fast-forward / up-to-date report is
informational (non-blocking).
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from capybase.config import Config
from capybase.git_backend import GitBackend, GitError
from capybase.preflight import run_rebase_preflight

from tests.conftest import git


def _backend(repo: Path) -> GitBackend:
    return GitBackend(repo)


def _cfg() -> Config:
    return Config()


# ---------------------------------------------------------------------------
# Happy path: a clean repo on a branch passes every check.
# ---------------------------------------------------------------------------


def test_preflight_passes_clean_repo_on_branch(repo: Path):
    (repo / "a.txt").write_text("a\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "init")
    git(repo, "branch", "upstream")
    (repo / "a.txt").write_text("b\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "diverge")

    report = run_rebase_preflight(_backend(repo), _cfg(), "upstream", llm_ping=False)
    assert report.passed, [str(c) for c in report.checks]
    assert report.first_blocking_failure is None
    names = [c.name for c in report.checks]
    assert "git-repo" in names and "on-branch" in names and "target-resolves" in names


def test_preflight_git_version_check(repo: Path):
    g = _backend(repo)
    ver = g.git_version()
    assert ver >= (2, 0), ver  # we're definitely on modern git in CI


# ---------------------------------------------------------------------------
# Detached HEAD is blocked.
# ---------------------------------------------------------------------------


def test_preflight_blocks_detached_head(repo: Path):
    (repo / "a.txt").write_text("a\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "init")
    git(repo, "branch", "upstream")
    git(repo, "checkout", "-q", "--detach", "HEAD")

    report = run_rebase_preflight(_backend(repo), _cfg(), "upstream", llm_ping=False)
    assert not report.passed
    fail = report.first_blocking_failure
    assert fail is not None and fail.name == "on-branch"
    assert "detached" in fail.detail.lower()


# ---------------------------------------------------------------------------
# An in-progress operation is blocked.
# ---------------------------------------------------------------------------


def test_preflight_blocks_in_progress_rebase(repo: Path):
    (repo / "a.txt").write_text("a\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "init")
    git(repo, "branch", "feat")
    (repo / "a.txt").write_text("b\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "main")
    git(repo, "checkout", "-q", "feat")
    (repo / "a.txt").write_text("c\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "feat")
    # Start a rebase that conflicts, leaving it in progress.
    git(repo, "rebase", "main", check=False)
    assert _backend(repo).rebase_in_progress()

    report = run_rebase_preflight(_backend(repo), _cfg(), "main", llm_ping=False)
    fail = report.first_blocking_failure
    assert fail is not None and fail.name == "no-op-in-progress"
    assert "rebase" in fail.detail

    # Clean up so the tmp repo is tidy.
    git(repo, "rebase", "--abort", check=False)


def test_preflight_blocks_in_progress_cherry_pick(repo: Path):
    (repo / "a.txt").write_text("a\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "init")
    git(repo, "branch", "feat")
    (repo / "a.txt").write_text("b\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "main2")
    git(repo, "checkout", "-q", "feat")
    feat_head = git(repo, "rev-parse", "HEAD").stdout.strip()
    git(repo, "checkout", "-q", "main")
    # Cherry-pick feat onto main, which will conflict and leave CHERRY_PICK_HEAD.
    git(repo, "cherry-pick", feat_head, check=False)
    assert _backend(repo).operation_in_progress() == "cherry-pick"

    report = run_rebase_preflight(_backend(repo), _cfg(), "feat", llm_ping=False)
    fail = report.first_blocking_failure
    assert fail is not None and fail.name == "no-op-in-progress"
    assert "cherry-pick" in fail.detail

    git(repo, "cherry-pick", "--abort", check=False)


# ---------------------------------------------------------------------------
# Unknown target and self-rebase are blocked.
# ---------------------------------------------------------------------------


def test_preflight_blocks_unknown_target(repo: Path):
    (repo / "a.txt").write_text("a\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "init")

    report = run_rebase_preflight(_backend(repo), _cfg(), "no-such-branch", llm_ping=False)
    fail = report.first_blocking_failure
    assert fail is not None and fail.name == "target-resolves"


def test_preflight_blocks_self_rebase(repo: Path):
    (repo / "a.txt").write_text("a\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "init")

    report = run_rebase_preflight(_backend(repo), _cfg(), "HEAD", llm_ping=False)
    fail = report.first_blocking_failure
    assert fail is not None and fail.name == "not-self-rebase"


# ---------------------------------------------------------------------------
# Dirty worktree: blocked without --autostash, allowed (informational) with it.
# ---------------------------------------------------------------------------


def test_preflight_dirty_blocked_without_autostash(repo: Path):
    (repo / "a.txt").write_text("a\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "init")
    git(repo, "branch", "upstream")
    (repo / "a.txt").write_text("uncommitted\n")  # dirty

    report = run_rebase_preflight(_backend(repo), _cfg(), "upstream", autostash=False, llm_ping=False)
    fail = report.first_blocking_failure
    assert fail is not None and fail.name == "clean-worktree"


def test_preflight_dirty_ok_with_autostash(repo: Path):
    (repo / "a.txt").write_text("a\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "init")
    git(repo, "branch", "upstream")
    (repo / "a.txt").write_text("uncommitted\n")  # dirty

    report = run_rebase_preflight(_backend(repo), _cfg(), "upstream", autostash=True, llm_ping=False)
    # No blocking failure from the clean-worktree check.
    clean = [c for c in report.checks if c.name == "clean-worktree"]
    assert clean and clean[0].ok
    assert "autostash" in clean[0].detail.lower()


# ---------------------------------------------------------------------------
# Fast-forward / up-to-date report is non-blocking and informational.
# ---------------------------------------------------------------------------


def test_preflight_ff_report(repo: Path):
    (repo / "a.txt").write_text("a\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "init")
    git(repo, "branch", "upstream")
    git(repo, "checkout", "-q", "upstream")
    (repo / "b.txt").write_text("b\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "advance upstream")
    git(repo, "checkout", "-q", "main")

    # main is now BEHIND upstream → rebase onto upstream would fast-forward.
    report = run_rebase_preflight(_backend(repo), _cfg(), "upstream", llm_ping=False)
    shape = [c for c in report.checks if c.name == "rebase-shape"]
    assert shape, "expected a rebase-shape check"
    assert not shape[0].blocking  # informational
    assert "fast-forward" in shape[0].detail.lower()


def test_preflight_uptodate_report(repo: Path):
    (repo / "a.txt").write_text("a\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "init")
    git(repo, "branch", "upstream")
    # main == upstream: nothing to replay. (target == HEAD here only because we
    # haven't diverged; check the shape message is informational either way.)
    report = run_rebase_preflight(_backend(repo), _cfg(), "upstream", llm_ping=False)
    shape = [c for c in report.checks if c.name == "rebase-shape"]
    assert shape and not shape[0].blocking


def test_rr16_64_up_to_date_is_not_a_self_rebase(tmp_path):
    """RR16-64: the refusal keyed on OID equality — a freshly-cut
    branch (zero commits ahead of its upstream) SHARES the
    upstream's OID, so 'capybase rebase main' on it was BLOCKED as a
    self-rebase with a GitError (probe pre-fix: ok=False for target
    'main' while on 'feature/auth' cut from main at the same OID) —
    the standard up-to-date no-op CI shape failed preflight. A true
    self-rebase is the target NAMING the current branch (or HEAD);
    OID identity is up-to-date (_check_ff_report's explicit case)."""
    import subprocess
    from pathlib import Path
    from capybase.git_backend import GitBackend
    from capybase.preflight import _check_not_self_rebase

    repo = tmp_path / "r"
    repo.mkdir()
    for cmd in (["git", "init", "-q", "-b", "main"],
                ["git", "config", "user.email", "t@t"],
                ["git", "config", "user.name", "t"]):
        subprocess.run(cmd, cwd=repo, check=True)
    (repo / "a.txt").write_text("x\n")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-qm", "c1"], cwd=repo,
                   check=True)
    subprocess.run(["git", "checkout", "-q", "-b", "feature/auth"],
                   cwd=repo, check=True)
    gb = GitBackend(repo)
    # the victim: up-to-date branch onto its upstream (same OID).
    # RR33-35 moved the DETAIL wording: "target differs from current
    # HEAD" was FALSE for exactly this shape — the honest text names
    # the up-to-date no-op.
    r = _check_not_self_rebase(gb, "main")
    assert r.ok and "up-to-date" in r.detail
    # the true self-rebase shapes still refuse
    assert not _check_not_self_rebase(gb, "feature/auth").ok
    assert not _check_not_self_rebase(gb, "HEAD").ok


def test_rr18_44_unparseable_git_version_warns_not_blocks():
    """RR18-44 (fails pre-fix): git_version() returns (0, 0) for
    unqueryable/unparseable output — its own contract says 'the
    preflight then warns rather than crashing' — but
    _check_git_version hardcode blocking=True, so (0,0) >= (2,30)
    was False, the BLOCKING check failed, and run_rebase_preflight
    aborted the whole rebase ('git 0.0 is older than the supported
    2.30 baseline') in every wrapper/nonstandard-git environment.
    The UNKNOWN verdict is also never recorded as a pass: a check
    that could not run is not ok, and both renderers then show their
    warn form, not the pass flag."""
    from types import SimpleNamespace

    from capybase.preflight import PreflightReport, _check_git_version

    unkn = _check_git_version(SimpleNamespace(git_version=lambda: (0, 0)))
    assert not unkn.ok and not unkn.blocking
    assert "unreadable" in unkn.detail
    assert str(unkn).startswith("[warn]")
    assert PreflightReport(checks=[unkn]).passed
    old = _check_git_version(SimpleNamespace(git_version=lambda: (2, 20)))
    assert not old.ok and old.blocking  # a KNOWN-old git still blocks
    assert not PreflightReport(checks=[old]).passed
    new = _check_git_version(SimpleNamespace(git_version=lambda: (2, 45)))
    assert new.ok and new.blocking


def test_rr20_38_autostash_refuses_untracked_files(repo: Path):
    """RR20-38 (fails pre-fix: green 'will stash and reapply them'
    while git's --autostash stashes TRACKED modifications only — an
    untracked file colliding with a replayed path aborts the rebase
    mid-flight): untracked presence under --autostash BLOCKS with the
    honest reason; tracked-only dirt still passes; a clean tree still
    passes."""
    from pathlib import Path as P
    from capybase.git_backend import GitBackend
    from capybase.preflight import _check_clean_worktree

    gb = GitBackend(repo)
    # clean tree passes
    r0 = _check_clean_worktree(gb, autostash=True)
    assert r0.ok and "clean" in r0.detail
    # untracked file under --autostash BLOCKS
    scratch = P(repo) / "scratch"
    scratch.mkdir(exist_ok=True)
    (scratch / "config.json").write_text("{}\n")
    r1 = _check_clean_worktree(gb, autostash=True)
    assert not r1.ok and r1.blocking
    assert "untracked" in r1.detail
    assert "autostash" in r1.detail.lower()
    # tracked-only dirt still passes under --autostash
    import subprocess
    (P(repo) / "tracked.txt").write_text("edited\n")
    subprocess.run(["git", "-C", str(repo), "add", "tracked.txt"],
                   check=True, capture_output=True)
    (P(repo) / "tracked.txt").write_text("edited again\n")
    # remove the untracked scratch so the shape is tracked-only
    subprocess.run(["rm", "-rf", str(scratch)], check=True)
    r2 = _check_clean_worktree(gb, autostash=True)
    assert r2.ok and "autostash will stash" in r2.detail
    # and without --autostash any dirt still blocks (control)
    r3 = _check_clean_worktree(gb, autostash=False)
    assert not r3.ok


def test_rr21_20_ref_aliases_cannot_bypass_the_self_rebase_guard(tmp_path):
    """RR21-20 (fails pre-fix): the self-rebase guard compared raw
    strings against the short branch name and 'HEAD' — gitrevisions
    (7)'s '@' (HEAD's universal alias) and the fully-qualified
    'refs/heads/<branch>' spelling both sailed past (probed pre-fix
    on a real repo: '@' and 'refs/heads/main' ok=True while HEAD and
    main were blocked) and a branch began rebasing onto itself. The
    guard now names every self-spelling."""
    import subprocess as sp
    from capybase.git_backend import GitBackend
    from capybase.preflight import _check_not_self_rebase
    repo = tmp_path / "r"
    repo.mkdir()
    def g(*a):
        return sp.run(["git", "-C", str(repo), *a],
                      capture_output=True, text=True)
    g("init", "-q", "-b", "main")
    (repo / "a.txt").write_text("x\n")
    g("add", "-A")
    g("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "c1")
    git = GitBackend(repo)
    for t in ("@", "HEAD", "refs/heads/main", "main"):
        c = _check_not_self_rebase(git, t)
        assert c.ok is False and c.blocking is True, (t, c.detail)
    # a genuinely different target still passes
    g("checkout", "-q", "-b", "feat")
    (repo / "a.txt").write_text("y\n")
    g("commit", "-qam", "c2")
    ok = _check_not_self_rebase(git, "main")
    assert ok.ok is True
    # and its fully-qualified spelling too
    ok2 = _check_not_self_rebase(git, "refs/heads/main")
    assert ok2.ok is True


def test_rr24_59_null_model_never_raises_from_the_handler():
    """RR24-59 (fails pre-fix): the ping's except body formatted
    config.model.base_url while the caught exception came FROM a
    null model — the handler itself raised AttributeError and the
    'a ping reports, never raises' contract died inside its own
    error string."""
    from types import SimpleNamespace
    from capybase.preflight import _check_llm_ping

    r = _check_llm_ping(SimpleNamespace(model=None))
    assert r.ok is False
    assert r.blocking is True
    assert "no model configured" in r.detail
