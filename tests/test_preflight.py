"""Tests for the rebase pre-flight checks.

The preflight must refuse to touch the repo on a bad starting state: a
half-finished operation, a detached HEAD, an unknown target, a dirty tree, a
self-rebase. Each blocking failure short-circuits ``rebase()`` with a clear
GitError before any rebase is started. The fast-forward / up-to-date report is
informational (non-blocking). One check reads the configuration together with
the replay: a rebase that touches C/C++ sources needs a compile command for
them, because the whole-file gate refuses a C/C++ file that has none.
"""

from __future__ import annotations

import json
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


# ---------------------------------------------------------------------------
# The compile-command check: a C/C++ replay needs a compile command.
# ---------------------------------------------------------------------------


def _diverged_repo(repo: Path, paths: tuple[str, ...]) -> None:
    """A repo whose replay (main onto ``upstream``) touches ``paths``:
    main adds them after the fork, then upstream advances."""
    (repo / "a.txt").write_text("a\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "init")
    git(repo, "branch", "upstream")
    for rel in paths:
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_text("int main(void) { return 0; }\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "add sources")
    git(repo, "checkout", "-q", "upstream")
    (repo / "a.txt").write_text("b\n")
    git(repo, "commit", "-q", "-am", "advance upstream")
    git(repo, "checkout", "-q", "main")


def _compile_command_check(repo: Path, cfg: Config):
    report = run_rebase_preflight(
        _backend(repo), cfg, "upstream", llm_ping=False)
    return next(c for c in report.checks if c.name == "compile-command")


_C_SOURCES = ("src/main.c", "src/util.c")


def test_preflight_blocks_a_c_rebase_with_no_compile_command(repo: Path):
    """The replay touches C sources and no compile command stands — no
    build command, no compile database. The whole-file gate would refuse
    each of those files if it conflicted, a stopped rebase per file. The
    preflight refuses the run before the repository is touched, naming
    the files and the remedy."""
    _diverged_repo(repo, _C_SOURCES)
    check = _compile_command_check(repo, _cfg())
    assert check.blocking and not check.ok
    assert "no compile command" in check.detail
    assert "src/main.c" in check.detail and "src/util.c" in check.detail
    assert "[tests] pre_continue" in check.detail
    assert "compile_commands.json" in check.detail
    report = run_rebase_preflight(
        _backend(repo), _cfg(), "upstream", llm_ping=False)
    assert report.first_blocking_failure is not None
    assert report.first_blocking_failure.name == "compile-command"


def test_preflight_accepts_a_c_rebase_with_a_build_command(repo: Path):
    """``[tests] pre_continue`` is the repository's build command: that is
    the compile command the gate runs, and the check passes naming it."""
    _diverged_repo(repo, _C_SOURCES)
    cfg = _cfg()
    cfg.tests.pre_continue = "make -j4"
    check = _compile_command_check(repo, cfg)
    assert check.ok and check.blocking
    assert "make -j4" in check.detail


def test_preflight_accepts_a_c_replay_covered_by_a_compile_database(repo: Path):
    """No build command, but the compile database answers for every source
    the replay touches: each file has its compile command."""
    _diverged_repo(repo, _C_SOURCES)
    (repo / "compile_commands.json").write_text(json.dumps([
        {"directory": str(repo), "file": rel,
         "command": f"gcc -std=c11 -fsyntax-only {rel}"}
        for rel in _C_SOURCES]))
    check = _compile_command_check(repo, _cfg())
    assert check.ok and check.blocking
    assert "compile database" in check.detail


def test_preflight_names_the_sources_a_compile_database_does_not_cover(repo: Path):
    """A database covering one of two sources: the other is the file the
    gate would refuse, and the check names that one alone."""
    _diverged_repo(repo, _C_SOURCES)
    (repo / "compile_commands.json").write_text(json.dumps([
        {"directory": str(repo), "file": "src/main.c",
         "command": "gcc -std=c11 -fsyntax-only src/main.c"}]))
    check = _compile_command_check(repo, _cfg())
    assert not check.ok
    assert "src/util.c" in check.detail
    assert "src/main.c" not in check.detail


def test_preflight_a_build_template_covers_sources_but_not_headers(repo: Path):
    """A per-file build template compiles one source's translation unit, so
    it is a compile command for a source file. The gate does not narrow a
    header that way — headers are not compiled to objects — so a header
    still needs the build command or a database entry."""
    _diverged_repo(repo, ("src/main.c", "include/api.h"))
    cfg = _cfg()
    cfg.validation.cc_build_target_template = "make {stem}.o"
    check = _compile_command_check(repo, cfg)
    assert not check.ok
    assert "include/api.h" in check.detail
    assert "src/main.c" not in check.detail
    cfg.tests.pre_continue = "make -j4"
    assert _compile_command_check(repo, cfg).ok


@pytest.mark.parametrize("template", [
    "make {target}.o",        # a placeholder the gate never supplies
    "make {}.o",              # a positional one
    "make {stem",             # not a format string at all
    "make {stem.o}",          # an attribute access: a plausible typo
])
def test_preflight_a_template_the_format_refuses_covers_nothing(
        repo: Path, template: str):
    """The gate uses a per-file build template only when it formats with
    the file's stem; one that does not falls back to the build command,
    and with none the file is refused mid-run. The check counted any
    non-empty template as coverage and passed the run. A template is
    coverage only when the format succeeds."""
    _diverged_repo(repo, _C_SOURCES)
    cfg = _cfg()
    cfg.validation.cc_build_target_template = template
    check = _compile_command_check(repo, cfg)
    assert not check.ok and check.blocking
    assert "src/main.c" in check.detail and "src/util.c" in check.detail
    # with the build command behind it the run is lawful either way
    cfg.tests.pre_continue = "make -j4"
    assert _compile_command_check(repo, cfg).ok


def test_preflight_a_template_that_formats_covers_the_sources(repo: Path):
    """Control: the stem template the gate does use is coverage."""
    _diverged_repo(repo, _C_SOURCES)
    cfg = _cfg()
    cfg.validation.cc_build_target_template = "make {stem}.o"
    assert _compile_command_check(repo, cfg).ok


def test_preflight_ignores_a_replay_that_touches_no_c_file(repo: Path):
    _diverged_repo(repo, ("mod.py", "notes.md", "lib.rs"))
    check = _compile_command_check(repo, _cfg())
    assert check.ok and check.blocking
    assert "no C/C++" in check.detail


def test_preflight_compile_command_is_quiet_when_nothing_is_replayed(repo: Path):
    """Up to date and fast-forward resolve no conflict; no compile command
    can be needed, whatever the files hold."""
    (repo / "src").mkdir()
    (repo / "src" / "main.c").write_text("int main(void) { return 0; }\n")
    (repo / "a.txt").write_text("a\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "init")
    git(repo, "branch", "upstream")
    # up to date: target and HEAD are the same commit
    assert _compile_command_check(repo, _cfg()).ok
    # fast-forward: upstream advances, main does not
    git(repo, "checkout", "-q", "upstream")
    (repo / "b.txt").write_text("b\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "advance upstream")
    git(repo, "checkout", "-q", "main")
    assert _compile_command_check(repo, _cfg()).ok


def test_preflight_compile_command_counts_a_file_a_later_commit_removed(repo: Path):
    """An intermediate commit added a source and a later one removed it.
    The net difference between the branches no longer lists the file, but
    the replay meets it commit by commit — and the preflight reads what
    the replay touches, not the net difference."""
    (repo / "a.txt").write_text("a\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "init")
    git(repo, "branch", "upstream")
    (repo / "src").mkdir()
    (repo / "src" / "main.c").write_text("int main(void) { return 0; }\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "add the source")
    git(repo, "rm", "-q", "src/main.c")
    git(repo, "commit", "-q", "-m", "remove it again")
    git(repo, "checkout", "-q", "upstream")
    (repo / "a.txt").write_text("b\n")
    git(repo, "commit", "-q", "-am", "advance upstream")
    git(repo, "checkout", "-q", "main")
    check = _compile_command_check(repo, _cfg())
    assert not check.ok
    assert "src/main.c" in check.detail


def test_files_touched_by_commits_reports_a_failed_listing(repo: Path):
    """The listing is the blocking check's input: a range git cannot read
    must not come back as "nothing touched"."""
    (repo / "a.txt").write_text("a\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "init")
    g = _backend(repo)
    assert g.files_touched_by_commits("HEAD", "no-such-revision") is None
    assert g.files_touched_by_commits("HEAD", "HEAD") == []


def test_the_compile_command_check_is_target_dependent():
    """``capybase check`` runs the preflight against a placeholder target:
    it has no replay to read, so the check is skipped there like the other
    target-probing checks."""
    from capybase.preflight import TARGET_DEPENDENT_CHECKS
    assert "compile-command" in TARGET_DEPENDENT_CHECKS


def test_the_preflight_and_the_gate_bridge_read_one_derivation(repo: Path):
    """The check must agree with the gate on what counts as a compile
    command. Both read the same derivation from ``[tests] pre_continue``:
    a recognised C build driver is a compile command in both, and a
    non-build runner is one in neither."""
    from capybase.orchestrator import c_build_command_from_pre_continue
    _diverged_repo(repo, _C_SOURCES)
    for command in ("make -j4", "./configure && make", "cmake --build build",
                    "cc -fsyntax-only src/main.c"):
        cfg = _cfg()
        cfg.tests.pre_continue = command
        assert c_build_command_from_pre_continue(command) == command
        assert _compile_command_check(repo, cfg).ok, command
    for command in ("true", "pytest", "python3 -m py_compile x.py",
                    "rustc main.rs", "cargo check"):
        cfg = _cfg()
        cfg.tests.pre_continue = command
        assert c_build_command_from_pre_continue(command) == ""
        assert not _compile_command_check(repo, cfg).ok, command


def test_the_preflight_certifies_the_command_the_gate_runs():
    """The gate's bridge lets a ``[tests] pre_continue`` that is a C build
    runner stand as the whole-file gate's compile command, over the
    validation section's own. The preflight's derivation of "the
    configured build command" read the two the other way round: with
    both set to different commands, the run was certified against a
    command it does not run. One derivation, the bridge's order."""
    from types import SimpleNamespace as NS
    from capybase.preflight import configured_build_command

    both = NS(validation=NS(cc_build_command="make check-all"),
              tests=NS(pre_continue="make all"))
    assert configured_build_command(both) == "make all"
    only_own = NS(validation=NS(cc_build_command="make check-all"),
                  tests=NS(pre_continue="pytest"))
    assert configured_build_command(only_own) == "make check-all"
    only_pre = NS(validation=NS(cc_build_command=""),
                  tests=NS(pre_continue="make all"))
    assert configured_build_command(only_pre) == "make all"
    neither = NS(validation=NS(cc_build_command=""),
                 tests=NS(pre_continue="true"))
    assert configured_build_command(neither) == ""


def test_the_preflight_s_ping_seat_is_named_the_unused_variant():
    """The module docstring said its ping variant is used by the check
    command. No caller in the package passes the flag: the command
    passes False and pings on its own, with its own client construction
    and failure wording."""
    import ast
    from pathlib import Path

    import capybase.preflight as pf

    askers = []
    for source in sorted(Path(pf.__file__).parent.rglob("*.py")):
        for node in ast.walk(ast.parse(source.read_text())):
            if not (isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Name)
                    and node.func.id == "run_rebase_preflight"):
                continue
            if any(kw.arg == "llm_ping"
                   and isinstance(kw.value, ast.Constant)
                   and kw.value.value is True for kw in node.keywords):
                askers.append(source.name)
    assert askers == []
    doc = " ".join(pf.__doc__.split())
    assert "the unused variant of the package's two ping seats" in doc
    assert "the unused ping seat" in " ".join(
        pf._check_llm_ping.__doc__.split())
