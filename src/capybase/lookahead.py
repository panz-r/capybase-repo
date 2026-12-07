"""M13-5 (S30-56): THE EVIDENCE PROVIDER — bounded one/two-commit
dry replay: a transactional scratch simulation of the next commit
(two at most) against a candidate tree, cheap mechanisms only.

THE SIDE-EFFECT BOUNDARY IS EXPLICIT AND ENFORCED BY CODE: lookahead
executes ONLY git plumbing from a closed allowlist (never porcelain
that can run hooks or mutate beyond the scratch — commit, merge,
cherry-pick, rebase, push are unrepresentable); every invocation
overrides core.hooksPath to an EMPTY directory (repository hooks can
never run, even if configured); the SOURCE repository is never even
a git process — the scratch reaches its objects through the
alternates file (pure object reads); never project test/build
commands, network operations, model calls, or promotion/publish
actions (nothing but git plumbing runs at all); and nothing mutates
state outside the throwaway scratch (removed in a finally block).

EQUAL PER-CANDIDATE LOOKAHEAD BUDGET (simulation cost asymmetry must
not bias ranking): the deterministic unit is one plumbing step; a
candidate whose simulation exhausts its budget reads
BUDGET_EXHAUSTED — never CLEAN. All hypothetical evidence is
NAMESPACED (namespace="lookahead", hypothetical=True) — it can never
be confused with authoritative attempt telemetry.

THE CLASSIFICATION VOCABULARY (closed): CLEAN (applies exactly) |
ALREADY_SATISFIED (reverse-applies — the later commit is already
contained; recognized, NOT penalized) | CONFLICT (neither applies
nor reverse-applies — a real replay conflict) | AMBIGUOUS (could not
decide: an operational failure or a corrupt patch) |
BUDGET_EXHAUSTED.

THE TWO-COMMIT GATE: commit two is simulated only after a
deterministic, unambiguous i+1 (CLEAN or ALREADY_SATISFIED); if
conflicted, residual, or ambiguous — STOP, never invent a
hypothetical resolution to inspect commit two.
"""

from __future__ import annotations

import os
import shutil
import tempfile
from dataclasses import dataclass

#: the classification vocabulary (closed)
CLEAN = "CLEAN"
ALREADY_SATISFIED = "ALREADY_SATISFIED"
CONFLICT = "CONFLICT"
AMBIGUOUS = "AMBIGUOUS"
BUDGET_EXHAUSTED = "BUDGET_EXHAUSTED"

#: the classifications that deterministically open the two-commit gate

#: THE PLUMBING ALLOWLIST (the boundary's closed set)
_PLUMBING = frozenset({
    "init",            # scratch creation only
    "read-tree",       # materialize the candidate tree into the index
    "checkout-index",  # materialize the index into worktree files
    "diff-tree",       # the next commit's patch (object reads)
    "apply",           # the dry replay itself (--check or real)
    "cat-file",
    "hash-object",
    "update-index",
    "write-tree",
    "rev-parse",
})


class BoundaryViolation(RuntimeError):
    """A command outside the plumbing allowlist was refused."""


class BudgetExhausted(Exception):
    """The per-candidate lookahead budget ran out mid-simulation."""


class Budget:
    """Equal per-candidate lookahead budget. The deterministic unit
    is one plumbing step — wall time is environment-dependent and
    would break reproducibility, so it is deliberately not the
    unit."""

    def __init__(self, total: int):
        # RR25-16: bool is an int subclass — Budget(True) was a
        # one-step budget, and a negative total armed an
        # always-exhausted trap; both refuse by name
        if (isinstance(total, bool) or not isinstance(total, int)
                or total < 0):
            raise ValueError(
                "Budget total must be a non-negative integer, "
                f"got {total!r}")
        self.total = total
        self.spent = 0

    @property
    def remaining(self) -> int:
        return self.total - self.spent

    def spend(self):
        if self.remaining <= 0:
            raise BudgetExhausted()
        self.spent += 1


@dataclass
class LookaheadEvidence:
    """One dry replay's hypothetical evidence — namespaced away from
    authoritative attempt telemetry by construction. `commit` names
    the simulated subject (empty when the failure predates any
    commit, e.g. scratch setup or an exhausted budget at entry)."""

    namespace: str = "lookahead"
    hypothetical: bool = True
    classification: str = AMBIGUOUS
    steps_spent: int = 0
    detail: str = ""
    commit: str = ""


def _objects_dir(source_repo: str) -> str:
    """The source's objects directory (worktree or bare layout)."""
    src = os.path.abspath(str(source_repo))
    objects = os.path.join(src, ".git", "objects")
    if os.path.isdir(objects):
        return objects
    # RR21-02: a LINKED worktree's .git is a pointer FILE, not a
    # directory — ask git where the objects live. rev-parse
    # --git-path resolves through the commondir to the MAIN
    # repository's object store (the per-worktree dir has no
    # objects), which is exactly what the alternates registration
    # needs: the scratch reads the source's object FILES.
    git_file = os.path.join(src, ".git")
    if os.path.isfile(git_file):
        r = _git_bounded(
            ["git", "-C", src, "rev-parse", "--git-path", "objects"],
            cwd=src, env=plumbing_env(), text=True)
        if r.returncode == 0 and r.stdout.strip():
            p = r.stdout.strip()
            p_abs = p if os.path.isabs(p) else \
                os.path.normpath(os.path.join(src, p))
            if os.path.isdir(p_abs):
                return p_abs
    objects = os.path.join(src, "objects")  # a bare source
    if os.path.isdir(objects):
        return objects
    raise ValueError(f"{src} carries no git objects directory")


class _Scratch:
    """A throwaway repository reaching the source's objects through
    the alternates file — the source is read as OBJECT FILES, never
    run as a git process."""

    def __init__(self, source_repo, budget: "Budget | None" = None,
                 worktree_root=None):
        from capybase.process_hygiene import scratch_dir
        objects = _objects_dir(source_repo)
        self.path = tempfile.mkdtemp(
            prefix="capybase-lookahead-",
            dir=scratch_dir(worktree_root),
        )
        # RR18-02: mkdtemp lands BEFORE anything that can fail —
        # a spent budget (git() spends before running), a missing
        # git binary, or a failed init used to leave the directory
        # on disk; every further simulate call on an exhausted
        # budget leaked one more scratch tree (AGENTS.md's /tmp
        # headroom failure mode). Any init failure removes the
        # directory and re-raises — the caller's finally never saw
        # an unbound scratch.
        try:
            self._hooks = os.path.join(self.path, "hooks-disabled")
            os.makedirs(self._hooks)   # empty: hooks can never run
            # RR21-03: a SHA-256 source needs a SHA-256 scratch — the
            # default init is sha1, and the alternates link then
            # feeds 64-char oids to a reader that rejects them
            # ('Not a valid object name', live-probed). The source's
            # format is probed read-only (rev-parse under
            # plumbing_env — the same source-side identity probe
            # RR21-02 established for layout); the flag rides ONLY on
            # sha256 (git < 2.29 lacks --object-format entirely, and
            # sha1 is the default everywhere — passing it needlessly
            # would break every old-git scratch init).
            init_args: tuple = ("init", "-q")
            try:
                r_fmt = _git_bounded(
                    ["git", "-C", str(source_repo), "rev-parse",
                     "--show-object-format"],
                    cwd=str(source_repo), env=plumbing_env(),
                    text=True)
                if (r_fmt.returncode == 0
                        and r_fmt.stdout.strip() == "sha256"):
                    init_args = ("init", "-q",
                                 "--object-format=sha256")
            except OSError:
                pass
            r = self.git(*init_args, budget=budget)
            if r.returncode != 0:
                raise OSError(
                    f"git init failed in the scratch: {r.stderr!r}")
            # RR37-04: the alternates write rides the SAME cleanup law
            # as the init — it sat one statement past the except, so an
            # ENOSPC/EACCES here leaked a scratch repository per call
            # (the constructor never returned; _simulate's finally
            # never saw it to remove).
            info = os.path.join(self.path, ".git", "objects", "info")
            os.makedirs(info, exist_ok=True)
            with open(os.path.join(info, "alternates"), "w") as fh:
                fh.write(objects + "\n")
        except BaseException:
            shutil.rmtree(self.path, ignore_errors=True)
            raise

    def git(self, *args, budget: "Budget | None" = None,
            input_bytes: bytes | None = None):
        """Run one allowlisted plumbing command BYTES end-to-end
        (binary patches must never pass through a text codec) under
        a pinned, context-scrubbed environment: LC_ALL/LANG=C so git
        diagnostics are deterministic and parsable regardless of the
        caller's locale, and the git-context variables (GIT_DIR,
        GIT_WORK_TREE, ...) stripped so a planted environment can
        never redirect the scratch's git at another repository."""
        if args and args[0] not in _PLUMBING:
            raise BoundaryViolation(
                f"git {args[0]!r} is outside the lookahead plumbing "
                "allowlist — the side-effect boundary refuses it")
        if budget is not None:
            budget.spend()
        # RR58-21: the temp-repo runner joins the session-kill law
        # (bytes mode, input passthrough; an expiry reads as a failed
        # git call — returncode -9 after the group kill).
        proc, _expired = _run_bounded(
            ["git",
             "-c", f"core.hooksPath={self._hooks}",
             "-c", "core.autocrlf=false",
             "-c", "core.fileMode=false",
             *args],
            timeout=120, cwd=self.path, env=plumbing_env(),
            input=input_bytes, text=False)
        return proc

    def close(self):
        shutil.rmtree(self.path, ignore_errors=True)


from capybase.process_hygiene import _run_bounded  # RR58-21


def plumbing_env() -> dict:
    """The pinned, context-scrubbed environment for capybase's git
    invocations (ONE source of truth — the escalation snapshot's
    capture shares it): LC_ALL/LANG=C for deterministic parsable
    diagnostics, and the git-context variables stripped so a
    planted environment can never redirect a command at another
    repository. RF-752: the context scrub IS session_git_env (the
    canonical runner's own — the two can never drift); this seat's
    stricter CONFIG cut composes on top of it."""
    from capybase.git_backend import session_git_env
    env = session_git_env()
    env["LC_ALL"] = "C"
    env["LANG"] = "C"
    # RR18-03: pin the CONFIG sources too — the docstring's
    # contract ('context FULLY determined by cwd and -c flags')
    # was falsified by the user's ~/.gitconfig: apply.whitespace =
    # error (common in strict-review setups) flipped git apply
    # --check to a phantom CONFLICT on patches that are clean
    # elsewhere — machine-dependent lookahead evidence. Global and
    # system config files are cut (GIT_CONFIG_GLOBAL overrides the
    # whole ~/.gitconfig + XDG search path); repo-local config and
    # .gitattributes still apply (they are the REPO'S content, not
    # the machine's).
    env["GIT_CONFIG_GLOBAL"] = os.devnull
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    env["GIT_ATTR_NOSYSTEM"] = "1"
    return env

def _git_bounded(argv, *, cwd, timeout=60, env=None, text=False,
                input=None):
    """RR58-21 (RF-973's documented tail): the local-git runners get
    the session-kill law — start_new_session + killpg on expiry, BYTES
    output (the -z porcelain laws), and an expiry reads as a failed
    probe (returncode -9 after the group kill), so every caller's own
    failure vocabulary stays the authority."""
    from capybase.process_hygiene import _run_bounded
    proc, _expired = _run_bounded(
        argv, timeout=timeout, cwd=str(cwd), env=env, text=text,
        input=input)
    return proc


def _text(raw: bytes) -> str:
    """Decode git output for DISPLAY only (evidence details) —
    never for re-feeding git (binary patches must stay bytes)."""
    return raw.decode("utf-8", "replace")


class LookaheadProvider:
    """Runs bounded dry replays of the series' next commits against
    candidate trees, entirely in throwaway scratches."""

    def __init__(self, source_repo):
        _objects_dir(source_repo)   # validate loudly at construction
        self._source = os.path.abspath(str(source_repo))

    def simulate_next(self, tree_oid: str, next_sha: str,
                      budget: "Budget | None" = None) -> LookaheadEvidence:
        """One-commit dry replay of next_sha onto tree_oid."""
        return self._simulate(
            tree_oid, [next_sha],
            budget if budget is not None else Budget(64))[0]

    def simulate_two(self, tree_oid: str, next_sha: str,
                     next_next_sha: str,
                     budget: "Budget | None" = None
                     ) -> list[LookaheadEvidence]:
        """Two-commit dry replay, GATED: commit two is simulated only
        after a deterministic, unambiguous i+1 (CLEAN or
        ALREADY_SATISFIED); otherwise one record and STOP."""
        return self._simulate(
            tree_oid, [next_sha, next_next_sha],
            budget if budget is not None else Budget(64))

    def _simulate(self, tree_oid, shas, budget) -> list[LookaheadEvidence]:
        evidence: list[LookaheadEvidence] = []
        scratch = None
        try:
            try:
                scratch = _Scratch(self._source, budget=budget)
                r = scratch.git("read-tree", tree_oid, budget=budget)
                if r.returncode != 0:
                    return [LookaheadEvidence(
                        classification=AMBIGUOUS,
                        steps_spent=budget.spent,
                        detail=f"read-tree: {_text(r.stderr).strip()}")]
                r = scratch.git("checkout-index", "-a",
                                budget=budget)
                if r.returncode != 0:
                    return [LookaheadEvidence(
                        classification=AMBIGUOUS,
                        steps_spent=budget.spent,
                        detail=f"checkout-index: "
                               f"{_text(r.stderr).strip()}")]
            except BudgetExhausted:
                return [LookaheadEvidence(
                    classification=BUDGET_EXHAUSTED,
                    steps_spent=budget.spent)]
            for sha in shas:
                # RR25-16: the whole body rides the inner try — a
                # BudgetExhausted on the apply steps used to escape
                # to the OUTER handler and emit an UNATTRIBUTED
                # record (commit=""), breaking the horizon census
                try:
                    # RR25-16: sha must BE a commit with a first
                    # parent — a TREE oid slipped through to
                    # diff-tree, whose single-argument form prints
                    # NOTHING (rc 0), and read as CLEAN "empty
                    # patch"; a ROOT commit's --root whole-tree
                    # creation patch reverse-checked clean and read
                    # ALREADY_SATISFIED. One probe refuses both:
                    # {sha}^1^{commit} resolves only for a
                    # non-root commit object.
                    pc = scratch.git(
                        "rev-parse", "-q", "--verify",
                        f"{sha}^1^{{commit}}", budget=budget)
                    if pc.returncode != 0:
                        evidence.append(LookaheadEvidence(
                            commit=sha,
                            classification=AMBIGUOUS,
                            steps_spent=budget.spent,
                            detail="not a replayable non-root "
                                   "commit (a tree oid, a root or "
                                   "boundary commit, or a missing "
                                   "object)"))
                        break
                    # a merge commit is inexpressible as a replay
                    # patch (diff-tree prints nothing for merges) —
                    # fail closed BEFORE it can read as an empty
                    # patch, which would silently classify CLEAN
                    m = scratch.git(
                        "rev-parse", "-q", "--verify", f"{sha}^2",
                        budget=budget)
                    if m.returncode == 0:
                        evidence.append(LookaheadEvidence(
                        commit=sha,
                            classification=AMBIGUOUS,
                            steps_spent=budget.spent,
                            detail="merge-shaped commit: the dry "
                                   "replay cannot express a merge"))
                        break
                    # --root is gone: every survivor has a parent,
                    # and a root's whole-tree patch must never
                    # reach the reverse check
                    d = scratch.git(
                        "diff-tree", "-p", "--binary",
                        "--no-commit-id", sha, budget=budget)
                    if d.returncode != 0:
                        evidence.append(LookaheadEvidence(
                            commit=sha,
                            classification=AMBIGUOUS,
                            steps_spent=budget.spent,
                            detail=f"diff-tree: {_text(d.stderr).strip()}"))
                        break
                    patch = d.stdout          # BYTES (binary patches)
                    if not patch.strip():
                        evidence.append(LookaheadEvidence(
                            commit=sha,
                            classification=CLEAN,
                            steps_spent=budget.spent,
                            detail="empty patch"))
                        continue
                    fwd = scratch.git("apply", "--check", "-",
                                      budget=budget, input_bytes=patch)
                    if fwd.returncode == 0:
                        # advance the scratch for any further commit: the
                        # REAL apply (still throwaway, still plumbing)
                        adv = scratch.git("apply", "-", budget=budget,
                                          input_bytes=patch)
                        if adv.returncode != 0:
                            evidence.append(LookaheadEvidence(
                            commit=sha,
                                classification=AMBIGUOUS,
                                steps_spent=budget.spent,
                                detail=f"apply-after-check: "
                                       f"{_text(adv.stderr).strip()}"))
                            break
                        evidence.append(LookaheadEvidence(
                            commit=sha,
                            classification=CLEAN,
                            steps_spent=budget.spent))
                        continue
                    rev = scratch.git("apply", "--check", "--reverse", "-",
                                      budget=budget, input_bytes=patch)
                    if rev.returncode == 0:
                        # already contained: the tree stands as-is (the
                        # patch is NOT reverse-applied — recognized, not
                        # rewritten)
                        evidence.append(LookaheadEvidence(
                            commit=sha,
                            classification=ALREADY_SATISFIED,
                            steps_spent=budget.spent))
                        continue
                    both = fwd.stderr + rev.stderr
                    if b"unrecognized input" in both or \
                            b"corrupt patch" in both:
                        evidence.append(LookaheadEvidence(
                            commit=sha,
                            classification=AMBIGUOUS,
                            steps_spent=budget.spent,
                            detail=_text(fwd.stderr).strip()))
                        break
                    evidence.append(LookaheadEvidence(
                            commit=sha,
                        classification=CONFLICT,
                        steps_spent=budget.spent,
                        detail=_text(fwd.stderr).strip()))
                    break
                except BudgetExhausted:
                    evidence.append(LookaheadEvidence(
                        commit=sha,
                        classification=BUDGET_EXHAUSTED,
                        steps_spent=budget.spent))
                    break
            return evidence
        except BudgetExhausted:
            evidence.append(LookaheadEvidence(
                classification=BUDGET_EXHAUSTED,
                steps_spent=budget.spent))
            return evidence
        finally:
            if scratch is not None:
                scratch.close()
