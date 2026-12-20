"""Pre-flight checks before a rebase touches the user's repo.

The orchestrator's resolve/test/continue loop already protects *intra*-rebase
state (per-step refs, abort-on-escalation). This module guards everything
*before* ``git rebase`` runs: a half-finished operation, a detached HEAD, an
unknown target, a dirty tree. The principle is to fail fast with a clear,
actionable message rather than let git produce an opaque error or — worse —
leave the repo in a confusing intermediate state.

One entry point:

- :func:`run_rebase_preflight` — the git-only checks that gate
  :meth:`Orchestrator.rebase`. Fast; never touches the network. Its
  ``llm_ping=True`` variant additionally pings the LLM endpoint through
  :func:`_check_llm_ping`; no caller in the package passes it (the
  ``capybase check`` command passes False and pings on its own, through
  a client a test can supply), so that check is the unused variant of
  the package's two ping seats.

"No compile command, no run": the whole-file gate refuses a C/C++ file
that has no compile command, so the two entries refuse such a run before
any model call. :func:`_check_compile_command` reads the configuration
together with the replay and refuses a rebase whose commits touch C/C++
files no compile command stands for; the run entry asks
:func:`sources_without_compile_command` about the files it finds unmerged.
Both read the gate's own derivation of what a compile command is.

Each check is a :class:`PreflightCheck` with ``blocking`` semantics: a blocking
failure aborts the rebase (raises :class:`~capybase.git_backend.GitError` with
the detail); a non-blocking check is informational (e.g. "this will fast-forward")
and is journaled but never aborts.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from capybase.config import Config
    from capybase.git_backend import GitBackend

# Minimum git version whose scripted-rebase plumbing (merge-base --is-ancestor,
# worktree semantics, rebase --autostash behaviour) we rely on. 2.30 is the
# modern baseline (released Dec 2020); below this we warn rather than trust
# subtle behaviour differences.
MIN_GIT_VERSION: tuple[int, int] = (2, 30)


@dataclass
class PreflightCheck:
    """The outcome of one pre-flight check.

    ``blocking=True`` means a failing check aborts the rebase. Non-blocking
    checks (like the fast-forward report) only inform. ``ok`` is the verdict;
    ``detail`` is a human-actionable message shown to the user and journaled.
    """

    name: str
    ok: bool
    blocking: bool
    detail: str

    def __str__(self) -> str:
        flag = "BLOCK" if (self.blocking and not self.ok) else ("ok  " if self.ok else "warn")
        return f"[{flag}] {self.name}: {self.detail}"


@dataclass
class PreflightReport:
    """The full set of checks for one invocation."""

    checks: list[PreflightCheck] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        """True iff no blocking check failed."""
        return all(c.ok for c in self.checks if c.blocking)

    @property
    def first_blocking_failure(self) -> PreflightCheck | None:
        for c in self.checks:
            if c.blocking and not c.ok:
                return c
        return None

    def as_payload(self) -> list[dict]:
        return [
            {"name": c.name, "ok": c.ok, "blocking": c.blocking, "detail": c.detail}
            for c in self.checks
        ]


def _check_git_worktree(git: "GitBackend") -> PreflightCheck:
    ok = git.is_inside_worktree()
    return PreflightCheck(
        name="git-repo",
        ok=ok,
        blocking=True,
        detail="inside a git worktree" if ok else "not inside a git worktree",
    )


def _check_git_version(git: "GitBackend") -> PreflightCheck:
    ver = git.git_version()
    # RR18-44: (0, 0) is UNKNOWN, not old — git_version's own
    # contract ("the preflight then warns rather than crashing")
    # and this module's baseline note ("below this we warn") both
    # forbid a blocking failure on unparseable output (wrapper
    # prefixes, nonstandard builds, git missing from PATH).
    if ver == (0, 0):
        # a check that could not run is UNKNOWN, never a pass: ok=False
        # makes both renderers print their warn form (the pass flag
        # printed here recorded a git nobody could read as checked)
        return PreflightCheck(
            name="git-version", ok=False, blocking=False,
            detail="git version unreadable (wrapper or nonstandard "
                   "output) — continuing with a warning; the parse "
                   "treats this as unknown, not old")
    ok = ver >= MIN_GIT_VERSION
    detail = (
        f"git {ver[0]}.{ver[1]} >= {MIN_GIT_VERSION[0]}.{MIN_GIT_VERSION[1]}"
        if ok
        else f"git {ver[0]}.{ver[1]} is older than the supported "
        f"{MIN_GIT_VERSION[0]}.{MIN_GIT_VERSION[1]} baseline; please upgrade git"
    )
    return PreflightCheck(name="git-version", ok=ok, blocking=True, detail=detail)


def _abort_hint(op: str) -> str:
    """The op's abort command, from cleanup's ONE table (the spelling
    the --abort-in-progress escape hatch actually runs) — bisect has
    no --abort; its exit is `git bisect reset`."""
    from capybase.cleanup import abort_hint
    return abort_hint(op)


def _check_no_op_in_progress(git: "GitBackend") -> PreflightCheck:
    op = git.operation_in_progress()
    if op is None:
        return PreflightCheck(
            name="no-op-in-progress", ok=True, blocking=True,
            detail="no git operation in progress",
        )
    return PreflightCheck(
        name="no-op-in-progress", ok=False, blocking=True,
        detail=(
            f"a {op} is already in progress; finish or abort it first "
            f"(e.g. {_abort_hint(op)} or complete the operation)"
        ),
    )


def _check_not_detached(git: "GitBackend") -> PreflightCheck:
    branch = git.current_branch()
    if branch is not None:
        return PreflightCheck(
            name="on-branch", ok=True, blocking=True,
            detail=f"on branch {branch!r}",
        )
    return PreflightCheck(
        name="on-branch", ok=False, blocking=True,
        detail=(
            "HEAD is detached; capybase rebases a branch (so it can back it up "
            "and move it). Check out the branch you want to rebase first, "
            "e.g. `git checkout my-branch`"
        ),
    )


def _check_clean_worktree(git: "GitBackend", *, autostash: bool) -> PreflightCheck:
    clean = git.worktree_is_clean()
    if clean:
        return PreflightCheck(
            name="clean-worktree", ok=True, blocking=True,
            detail="working tree is clean",
        )
    if autostash:
        # RR20-38: --autostash stashes TRACKED modifications only —
        # untracked files ride the checkout and abort the rebase the
        # moment a replayed commit creates a colliding path. The green
        # "will stash and reapply them" was a promise git never makes
        # for untracked content.
        untracked = git.untracked_files()
        if untracked:
            return PreflightCheck(
                name="clean-worktree", ok=False, blocking=True,
                detail=(f"working tree has {len(untracked)} untracked "
                        f"file(s) (e.g. {untracked[0]!r}); --autostash "
                        f"stashes tracked modifications only — a "
                        f"replayed commit creating a colliding path "
                        f"aborts the rebase. Clean, commit, or stash "
                        f"(-u) them first."),
            )
        return PreflightCheck(
            name="clean-worktree", ok=True, blocking=True,
            detail="working tree has changes; --autostash will stash and reapply them",
        )
    return PreflightCheck(
        name="clean-worktree", ok=False, blocking=True,
        detail="working tree is dirty; commit/stash your changes, or use --autostash",
    )


# The checks that probe the rebase TARGET. Each builder below spells its
# own name; this is the one list a target-less caller reads when it skips
# them (`capybase check` runs the preflight against a placeholder — it has
# no target to probe). Kept beside the builders so a renamed check is
# renamed here with it.
TARGET_DEPENDENT_CHECKS: frozenset[str] = frozenset(
    {"target-resolves", "not-self-rebase", "rebase-shape",
     "compile-command"})


def _check_target_resolves(git: "GitBackend", target: str) -> PreflightCheck:
    oid = git.resolve_ref(target)
    if oid is not None:
        return PreflightCheck(
            name="target-resolves", ok=True, blocking=True,
            detail=f"target {target!r} resolves to {oid[:8]}",
        )
    return PreflightCheck(
        name="target-resolves", ok=False, blocking=True,
        detail=f"target {target!r} is not a known revision",
    )


def _check_not_self_rebase(git: "GitBackend", target: str) -> PreflightCheck:
    """Reject rebasing a branch onto ITSELF (a no-op that confuses
    state) — the target NAMES the current branch (or HEAD).

    RR16-64: the refusal keyed on OID EQUALITY — but a freshly-cut
    branch (zero commits ahead of its upstream) shares the upstream's
    OID, and 'capybase rebase main' on it was BLOCKED as a self-
    rebase: the standard up-to-date no-op CI shape failed preflight
    with a false negative. OID identity is up-to-date, not self;
    _check_ff_report handles it explicitly."""
    target_oid = git.resolve_ref(target)
    head_oid = git.resolve_ref("HEAD")
    if target_oid is None or head_oid is None:
        # a check that could not run is UNKNOWN, never a pass: ok=False
        # journals the honest flag (the pass form recorded a check that
        # did not run); blocking=False moves no gate (the report's
        # `passed` and the check loop read blocking checks alone, and
        # target-resolves / on-branch already reported the state)
        return PreflightCheck(
            name="not-self-rebase", ok=False, blocking=False,
            detail="target/HEAD unresolvable (see earlier checks)",
        )
    # RR21-21's neighborhood, RR21-20: the raw-string equality missed
    # gitrevisions(7)'s aliases — '@' is HEAD, and refs/heads/<branch>
    # is the branch's fully-qualified name; both sailed past the
    # guard and a self-rebase began (probe: '@' and
    # 'refs/heads/main' passed while HEAD/main were blocked).
    cur = git.current_branch() or ""
    # RR33-35 (calibrated against RR16-64's pinned law): an ALIAS
    # that SYMBOLICALLY names the current branch blocks — heads/main
    # and friends — but plain resolved-OID equality may NOT block: a
    # freshly-cut branch shares the upstream's OID and that shape is
    # the up-to-date no-op, not a self-rebase (RR16-64's probe). An
    # oid-coincident DIFFERENTLY-NAMED target passes with the
    # HONEST detail (the old pass text "target differs from current
    # HEAD" was false exactly here).
    self_targets = {"HEAD", "@"} if not cur else {
        "HEAD", "@", cur, f"refs/heads/{cur}"}
    if target in self_targets or (
            cur and git.symbolic_ref(target) == f"refs/heads/{cur}"):
        return PreflightCheck(
            name="not-self-rebase", ok=False, blocking=True,
            detail=f"target {target!r} is the current branch; rebasing onto itself is a no-op",
        )
    if target_oid == head_oid:
        return PreflightCheck(
            name="not-self-rebase", ok=True, blocking=True,
            detail="target resolves to the current HEAD (the "
                   "up-to-date no-op shape)",
        )
    return PreflightCheck(
        name="not-self-rebase", ok=True, blocking=True,
        detail="target differs from current HEAD",
    )


def _check_ff_report(git: "GitBackend", target: str) -> PreflightCheck:
    """Informational (non-blocking): will this be a replay, fast-forward, or up-to-date?"""
    head_oid = git.resolve_ref("HEAD")
    target_oid = git.resolve_ref(target)
    if head_oid is None or target_oid is None:
        return PreflightCheck(
            name="rebase-shape", ok=False, blocking=False,
            detail="cannot determine (refs unresolvable)",
        )
    if target_oid == head_oid:
        return PreflightCheck(
            name="rebase-shape", ok=True, blocking=False,
            detail="already up to date with target",
        )
    if git.is_ancestor(target_oid, head_oid):
        return PreflightCheck(
            name="rebase-shape", ok=True, blocking=False,
            detail="HEAD already contains target; nothing to replay",
        )
    if git.is_ancestor(head_oid, target_oid):
        return PreflightCheck(
            name="rebase-shape", ok=True, blocking=False,
            detail="target is ahead of HEAD; this will fast-forward (no conflicts)",
        )
    return PreflightCheck(
        name="rebase-shape", ok=True, blocking=False,
        detail="diverged history; commits will be replayed onto target",
    )


def configured_build_command(config: "Config") -> str:
    """The build command the configuration stands behind — the one the
    whole-file gate runs: ``[tests] pre_continue`` when the gate's bridge
    recognises it as a C build runner (the bridge lets it stand over the
    validation section's own), else the validation section's. The
    declared fields are read as such — a getattr fallback would be a
    second spelling of each default."""
    from capybase.orchestrator import c_build_command_from_pre_continue
    return (
        c_build_command_from_pre_continue(config.tests.pre_continue)
        or config.validation.cc_build_command)


def sources_without_compile_command(
    git: "GitBackend", config: "Config", sources: list[str],
) -> list[str]:
    """The C/C++ ``sources`` no compile command stands for, sorted.

    A compile command is a build command — ``[tests] pre_continue``,
    recognised exactly as the gate's bridge recognises it — or, for a
    source file, a per-file build template (the gate never narrows a
    header to one), or the file's compile database entry. One derivation
    for the rebase preflight's check and the run entry's refusal.

    A template is coverage only when it formats: the gate fills it with
    the file's stem and, when it cannot, falls back to the build command.
    The derivation is the gate's own (_template_build_command).
    """
    from capybase.verification import (
        _compile_command_for, _template_build_command)

    build = configured_build_command(config)
    template = config.validation.cc_build_target_template or ""
    root = str(git.repo)
    return sorted(
        path for path in sources
        if not build
        and _template_build_command(template, path) is None
        and _compile_command_for(root, path) is None)


def no_compile_command_refusal(paths: list[str], what: str) -> str:
    """The refusal the rebase preflight and the run entry share: the
    files, and what would make the run lawful."""
    shown = ", ".join(paths[:3]) + (" …" if len(paths) > 3 else "")
    return (
        f"no compile command for {len(paths)} C/C++ file(s) {what} "
        f"({shown}): a C/C++ file is judged only by a command the project "
        f"defines — set [tests] pre_continue to the repository's build "
        f"command, or provide compile_commands.json with an entry per file")


def _check_compile_command(
    git: "GitBackend", config: "Config", target: str,
) -> PreflightCheck:
    """Refuse a rebase that may conflict in a C/C++ file no compile
    command stands for.

    The whole-file gate judges a C/C++ file only by a command the project
    defines — a build command (``[tests] pre_continue``) or the file's
    compile database entry — and refuses the file when neither exists.
    This check reads the commits the rebase will replay and refuses the
    whole run before the repository is touched. It predicts no conflict:
    a C/C++ file the replay merely touches counts, because the run is not
    lawful without a compile command for that file either way. The
    recognition of a build command and the database lookup are the gate's
    own functions — a rule spelled here could pass a run the gate refuses.
    """
    from capybase.conflict_extractor import detect_language
    from capybase.langs import is_c_family

    head_oid = git.resolve_ref("HEAD")
    target_oid = git.resolve_ref(target)
    if head_oid is None or target_oid is None:
        return PreflightCheck(
            name="compile-command", ok=False, blocking=False,
            detail="cannot determine (refs unresolvable)")
    if target_oid == head_oid or git.is_ancestor(target_oid, head_oid):
        return PreflightCheck(
            name="compile-command", ok=True, blocking=True,
            detail="nothing to replay — no compile command can be needed")
    if git.is_ancestor(head_oid, target_oid):
        return PreflightCheck(
            name="compile-command", ok=True, blocking=True,
            detail="fast-forward, no conflict — no compile command can be needed")
    touched = git.files_touched_by_commits(target_oid, head_oid)
    if touched is None:
        # a check that could not run is UNKNOWN, never a pass; it moves no
        # gate, because the gate itself refuses an uncovered file
        return PreflightCheck(
            name="compile-command", ok=False, blocking=False,
            detail="could not list the files the replay touches — a C/C++ "
                   "file that conflicts with no compile command is refused "
                   "at the gate")
    sources = sorted({p for p in touched if is_c_family(detect_language(p))})
    if not sources:
        return PreflightCheck(
            name="compile-command", ok=True, blocking=True,
            detail="the replay touches no C/C++ file")
    uncovered = sources_without_compile_command(git, config, sources)
    if not uncovered:
        build = configured_build_command(config)
        what = (f"build command {build[:80]!r}" if build else
                "a per-file build template or the compile database")
        return PreflightCheck(
            name="compile-command", ok=True, blocking=True,
            detail=f"compile command for the {len(sources)} C/C++ file(s) "
                   f"the replay touches: {what}")
    return PreflightCheck(
        name="compile-command", ok=False, blocking=True,
        detail=no_compile_command_refusal(uncovered, "this rebase replays"))


def _check_llm_ping(config: "Config") -> PreflightCheck:
    """Ping the LLM endpoint — the unused ping seat: reached only through
    ``llm_ping=True``, which no caller in the package passes (the
    ``capybase check`` command pings on its own, with its own client
    construction and failure wording)."""
    # Imported lazily so the rebase path (which never pings) has no network dep.
    from capybase.adapters.llm_openai import OpenAICompatibleClient
    from capybase.probes import probe_reachability

    # RR24-59: the handler's own error string crashed on a null
    # model (config.model.base_url with model=None) — the 'a ping
    # reports, never raises' contract broken by its except body.
    if config.model is None:
        return PreflightCheck(
            name="llm-reachable", ok=False, blocking=True,
            detail="no model configured — LLM ping skipped "
                   "(offline/deterministic configuration)",
        )
    try:
        client = OpenAICompatibleClient(config.model)
        result = probe_reachability(client, config.model)
    except Exception as exc:  # noqa: BLE001 - a ping reports, never raises
        url = getattr(config.model, "base_url", "unknown")
        return PreflightCheck(
            name="llm-reachable", ok=False, blocking=True,
            detail=f"LLM endpoint {url} unreachable: {exc}",
        )
    if result.ok:
        return PreflightCheck(
            name="llm-reachable", ok=True, blocking=True,
            detail=f"LLM endpoint {config.model.base_url} reachable ({result.detail})",
        )
    return PreflightCheck(
        name="llm-reachable", ok=False, blocking=True,
        detail=(
            f"LLM endpoint {config.model.base_url} not responding for model "
            f"{config.model.model!r}: {result.detail}"
        ),
    )


def run_rebase_preflight(
    git: "GitBackend",
    config: "Config",
    target: str,
    *,
    autostash: bool = False,
    llm_ping: bool = False,
) -> PreflightReport:
    """Run all rebase pre-flight checks and return a :class:`PreflightReport`.

    With ``llm_ping=False`` (the rebase path) only git-local checks run — no
    network, fast. With ``llm_ping=True`` the LLM endpoint is pinged as the
    final check; no caller in the package passes it today (``capybase check``
    passes False and pings on its own).

    Does not raise: the caller inspects ``report.first_blocking_failure`` (or
    ``report.passed``) and decides. The rebase path turns a blocking failure
    into a :class:`~capybase.git_backend.GitError`.
    """
    report = PreflightReport()
    report.checks.append(_check_git_worktree(git))
    report.checks.append(_check_git_version(git))
    report.checks.append(_check_no_op_in_progress(git))
    report.checks.append(_check_not_detached(git))
    report.checks.append(_check_clean_worktree(git, autostash=autostash))
    report.checks.append(_check_target_resolves(git, target))
    report.checks.append(_check_not_self_rebase(git, target))
    report.checks.append(_check_ff_report(git, target))
    report.checks.append(_check_compile_command(git, config, target))
    if llm_ping:
        report.checks.append(_check_llm_ping(config))
    return report
