"""Subprocess-only Git backend.

This is the *only* layer permitted to invoke git. The orchestrator depends on
its stable method surface so that git mechanics never leak into resolution,
verification, or risk logic.

Stage mapping (git's unmerged index entries)::

    stage 1 -> BASE                  (merge base / common ancestor)
    stage 2 -> CURRENT_UPSTREAM_SIDE (the branch being rebased onto)
    stage 3 -> REPLAYED_COMMIT_SIDE  (the commit being replayed)

We deliberately avoid "ours"/"theirs" terminology in high-level logs because
their meaning flips during rebase vs. merge and is a frequent source of
mistakes. The typed ``SideLabel`` vocabulary in conflict_model is authoritative.
"""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

_REAL_SUBPROCESS_RUN = subprocess.run


#: RF-752/RR38-13: the nine git CONTEXT variables — env overrides
#: beat `-C` discovery (GIT_DIR/GIT_WORK_TREE re-home the session,
#: GIT_INDEX_FILE re-homes every index read, GIT_OBJECT_DIRECTORY/
#: GIT_ALTERNATE_OBJECT_DIRECTORIES re-home the ODB), so a planted
#: value from a wrapper or nested-worktree export redirects the
#: ENTIRE run at another repository with green preflights. Config is
#: KEPT — cutting GIT_CONFIG_GLOBAL would break commit identity for
#: `rebase --continue` (the lookahead seat's plumbing_env composes
#: its stricter config cut on top of this helper).
_GIT_CONTEXT_VARS = frozenset((
    "GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE",
    "GIT_OBJECT_DIRECTORY", "GIT_NAMESPACE", "GIT_COMMON_DIR",
    "GIT_CONFIG_PARAMETERS", "GIT_CONFIG_COUNT",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
))


def session_git_env() -> dict:
    """The canonical runner's env: the user's environment minus the
    git-context overrides, plus the stable-locale and no-pager pins."""
    env = {k: v for k, v in os.environ.items()
           if k not in _GIT_CONTEXT_VARS}
    env.setdefault("LC_ALL", "C")
    env["GIT_PAGER"] = "cat"
    env["PAGER"] = "cat"
    return env


def parse_porcelain_z(raw: bytes) -> list[tuple[str, str]]:
    """Parse ``git status --porcelain -z`` bytes into ``(xy, path)`` pairs,
    preserving leading/trailing spaces and non-UTF-8 bytes via surrogateescape."""
    parts = raw.decode("utf-8", "surrogateescape").split("\0")
    out: list[tuple[str, str]] = []
    i = 0
    while i < len(parts):
        rec = parts[i]
        i += 1
        if len(rec) < 4:
            continue
        out.append((rec[:2], rec[3:]))
        if rec[0] in ("R", "C") or rec[1] in ("R", "C"):
            i += 1
    return out


class GitError(RuntimeError):
    """A git command failed or returned unexpected output."""


def run_git(cwd, *args, env: dict | None = None) \
        -> "subprocess.CompletedProcess[str]":
    """RR42-05/06 (RF-870): the canonical runner for helpers outside
    GitBackend that speak ``CompletedProcess`` — every leg the house
    runner carries: stdin=DEVNULL (s27-85), the CAPYBASE_GIT_WALL wall
    (300s default; a timeout reads ``returncode -1``), replace-decode,
    and the session env with ``env`` applied last. The speculative
    twins ran bare: a repo-local hook parked the escalation tail with
    no wall, and one raw byte strict-decoded into a crash."""
    res = GitBackend(cwd, check_git=False)._run(list(args), env=env)
    return subprocess.CompletedProcess(
        ["git", "-C", str(cwd), *args], res.returncode,
        stdout=res.stdout, stderr=res.stderr)


def run_git_bytes(cwd, *args, env: dict | None = None,
                  timeout: float | None = None) \
        -> "subprocess.CompletedProcess[bytes]":
    """run_git's BYTES twin, for callers that parse raw paths or blobs
    (a path must never pass a text decoder): the same legs — stdin
    DEVNULL, the CAPYBASE_GIT_WALL wall (a timeout reads ``returncode
    -1``), the session env with ``env`` applied last — and stdout and
    stderr passed through undecoded.

    The child leads its own session and the wall kills the whole group,
    the way ``GitBackend._run`` does. A bare ``subprocess.run`` kills the
    direct child only: a git command that left a grandchild behind (a
    hook's helper, a credential askpass) outlived the wall. As in _run,
    a substituted ``subprocess.run`` keeps the plain call.

    A stream the capped reader cut is refused as ``_run_raw`` refuses it
    (``returncode`` 1, the refusal in ``stderr``, nothing in ``stdout``):
    the head of a blob must not read as the blob.

    A command the wall killed answers as ``_run`` answers it, in bytes:
    ``returncode`` -1, the captured head in ``stdout``, and
    ``git command timed out`` over the captured ``stderr`` (the drain
    is the bounded runner's own).
    """
    full_env = session_git_env()
    if env:
        full_env.update(env)
    cmd = ["git", "-C", str(cwd), *args]
    wall = timeout if timeout is not None else (
        GitBackend(cwd, check_git=False).timeout_seconds or 300
    )
    if subprocess.run is _REAL_SUBPROCESS_RUN:
        from capybase.process_hygiene import (
            _CAPTURE_CAP_BYTES, _TRUNCATION_MARKER, _run_bounded)
        proc, expired = _run_bounded(
            cmd, timeout=wall, cwd=None, env=full_env, text=False)
        if expired:
            return _wall_killed(cmd, proc.stdout, proc.stderr)
        # _run_raw's gate: the reader appends its marker only when it
        # discarded overflow, and holds each stream at the cap first, so
        # a cut stream is always longer than the cap. A short stream whose
        # text spells the marker is not cut, and reads as present.
        out = proc.stdout or b""
        if (len(out) > _CAPTURE_CAP_BYTES
                and _TRUNCATION_MARKER.encode() in out):
            return subprocess.CompletedProcess(
                cmd, 1, stdout=b"",
                stderr=f"git {args[0] if args else ''} output exceeded "
                       f"the capture cap".encode())
        return proc
    try:
        return subprocess.run(
            cmd, capture_output=True, stdin=subprocess.DEVNULL,
            env=full_env, timeout=wall)
    except subprocess.TimeoutExpired as exc:
        return _wall_killed(cmd, exc.stdout, exc.stderr)


def _wall_killed(cmd: list[str], out: "bytes | None",
                 err: "bytes | None") -> "subprocess.CompletedProcess[bytes]":
    """A command the wall killed: ``GitBackend._run``'s own form, in
    bytes — ``returncode`` -1, the captured head in ``stdout``, and
    ``git command timed out`` over the captured ``stderr``."""
    err = err or b""
    tail = (b"git command timed out\n" + err).strip() if err else (
        b"git command timed out")
    return subprocess.CompletedProcess(cmd, -1, stdout=out or b"", stderr=tail)


#: the scratch-repo invariants, ONE spelling — five per-module
#: scratch wrappers carried three different invariant sets, each
#: re-spelling the `-c` groups in front of plumbing_env (which is
#: itself the documented ONE source of truth for the environment).
#: rerere OFF: a scratch repo is freshly built and its rr-cache must
#: start empty, and a global config's recorded resolutions would
#: make a re-drive silently DIFFERENT from the original stop. The
#: pinned identity: the plumbing env cuts the user's global config,
#: so a rebase in a scratch cannot auto-detect one — without the pin
#: a scratch commit fails on a host with no global identity.
SCRATCH_RERERE_OFF = ("-c", "rerere.enabled=false")
#: the machinery's scratch identity (materialization, rewind/replay)
SCRATCH_IDENTITY = ("-c", "user.email=capybase@rebase-agent",
                    "-c", "user.name=capybase-rebase-agent")
#: the counterfactual probe's own identity — kept distinct on
#: purpose (its scratch commits' OIDs are today's behavior)
SPECULATIVE_IDENTITY = ("-c", "user.email=spec@capybase",
                        "-c", "user.name=capybase-spec")


def scratch_git(repo, *args, identity=SCRATCH_IDENTITY,
                env=None, raw=False):
    """The scratch-repo git runner: the invariants every scratch
    wrapper must carry, by construction — rerere off, the pinned
    scratch ``identity``, plumbing_env() (ONE source of truth; pass
    ``env`` only to compose something stricter), and the canonical
    runner's legs (stdin closed, the CAPYBASE_GIT_WALL wall,
    replace-decode). ``identity=None`` runs without an identity pin
    (a wrapper whose verbs never commit — true today; a future
    committing verb then fails loudly on a host with no global
    identity instead of silently relying on it). ``raw=True`` returns
    the bytes twin for callers that parse raw paths or blobs — a path
    must never pass the replace-decode decoder."""
    if env is None:
        from capybase.lookahead import plumbing_env
        env = plumbing_env()
    runner = run_git_bytes if raw else run_git
    return runner(repo, *SCRATCH_RERERE_OFF, *(identity or ()),
                  *args, env=env)


@dataclass(frozen=True)
class UnmergedPath:
    """One entry from ``git ls-files -u``.

    ``mode`` is the raw unmerged mode string, e.g. ``UU`` for both-modified,
    ``AU``/``UA`` for added-by-us/them, etc. ``stages`` maps present stage
    numbers (1/2/3) to blob oids.
    """

    path: str
    mode: str
    stages: dict[int, str]  # stage -> blob oid
    stage_modes: dict[int, str] = field(default_factory=dict)  # stage -> octal mode


@dataclass(frozen=True)
class GitResult:
    ok: bool
    returncode: int
    stdout: str
    stderr: str

    def ensure_ok(self, action: str) -> None:
        if not self.ok:
            raise GitError(
                f"git {action} failed (rc={self.returncode}): {self.stderr.strip() or self.stdout.strip()}"
            )


STAGE_BASE = 1
STAGE_CURRENT = 2
STAGE_REPLAYED = 3

#: Caps for commit metadata stored in RebasePlan (#idea 3 robustness). These are
#: documented constants, not config knobs — history features are always-on. The
#: subject cap matches _sanitize_subject's 80 (so stored text == prompt text);
#: the body cap preserves the existing 200-char body_summary behavior.
_MAX_SUBJECT_LEN = 80
_MAX_BODY_LEN = 200
_HEX = frozenset("0123456789abcdef")


def _is_oid(s: str) -> bool:
    """True iff ``s`` looks like a git object id: 40 or 64 lowercase hex chars.

    Accepts both SHA-1 (40) and SHA-256 (64) lengths so the parser works on
    SHA-256 repos (the earlier ``len == 40`` check rejected them).
    """
    return len(s) in (40, 64) and all(c in _HEX for c in s)


def _cap_text(s: str, max_len: int) -> str:
    """Truncate ``s`` to ``max_len`` chars with an ellipsis, preserving the head."""
    if len(s) <= max_len:
        return s
    return s[: max(0, max_len - 1)] + "…"


#: snapshot_unmerged's marker for a conflicted worktree file it could not
#: read (RR38-12): restore leaves it untouched and reports False — a
#: capture that never read the bytes cannot certify a byte-exact restore.
_UNREADABLE = b"\0capybase:unreadable-capture\0"

def _rebase_continue_empty(cont) -> bool:
    """True when ``git rebase --continue`` failed because the pick is empty.

    git's phrasings vary by version and land on either stream: "nothing to
    commit", "The previous cherry pick commit is now empty", "no changes". A
    fully-superseded resolution (e.g. the whole-file fast path taking the
    rewriting side verbatim) produces exactly this — and without --skip the
    rebase stays wedged mid-flight.

    Deliberately does NOT match "rebase --skip": modern git's CONFLICT hint
    text ("Resolve all conflicts manually ... or use git rebase --skip to
    skip this commit") contains it, so matching the hint reads every
    next-commit conflict as an empty pick and silently --skips a real commit
    (multistep-rebase regression: step 2's conflict skipped b.py's change).
    """
    text = f"{getattr(cont, 'stdout', '') or ''}\n{getattr(cont, 'stderr', '') or ''}".lower()
    # RR29-28: "no changes" alone is not empty-pick evidence — a
    # real conflict's failure message can carry the phrase and the
    # bare match silently --skipped a genuine pick (the docstring's
    # own recorded regression shape). Require the phrase in the
    # empty-pick CONTEXT: git's actual phrasing pairs it with nothing
    # to stage/commit.
    if "nothing to commit" in text or "is now empty" in text:
        return True
    return "no changes" in text and (
        "nothing to" in text or "working tree" in text
        or "nothing added" in text)


def replace_worktree_file(full: Path, data: bytes) -> None:
    """Put ``data`` at ``full`` by the artifact-write law — the backend's
    name for ``atomic_io.atomic_write_bytes``, which carries the law: a
    pid-tagged tmp beside the file, ``os.replace``, the on-disk mode
    carried across the replace, and a failed write's tmp cleaned in
    ``finally``.

    The backend's write for a resolved file and the verification
    probes' swap and restore both land here. An in-place write_bytes
    left a TRUNCATED file under the name when a crash or ENOSPC landed
    mid-write: for a resolved file, in the worktree of a stopped
    rebase; for a probe, the file whose restore then had to be written
    on the same full disk.
    """
    from capybase.atomic_io import atomic_write_bytes
    atomic_write_bytes(full, data)


class GitBackend:
    def __init__(self, repo: str | Path = ".", *, check_git: bool = True,
                 timeout_seconds: float | None = None) -> None:
        self.repo = Path(repo).resolve()
        # #14: optional per-command timeout. When > 0, subprocess.run
        # gets timeout= and a TimeoutExpired is caught →
        # GitResult(ok=False, stderr="timed out").
        # RR28-18: the constructor default WAS 0 — uncapped everywhere,
        # though the module advertises the capability and every sibling
        # git helper carries walls (the bounded-execution convention
        # for plumbing; the env honors user global config, so a
        # blocking core.hooksPath hook had NO wall anywhere in an
        # autonomous run). The default now comes from CAPYBASE_GIT_WALL
        # (300s, env-overridable — the R34-F2 pattern); an EXPLICIT
        # timeout_seconds=0 remains the documented uncapped escape
        # hatch (``0 or None`` is None at the run arms).
        if timeout_seconds is None:
            import os as _os

            from capybase.numeric import finite_float
            # RR36-02's sweep (RR33-30's clamp form): "nan"/"inf" crashed
            # EVERY git call (ValueError/OverflowError from the run
            # timeout) and an env "0" silently removed the wall — the
            # explicit timeout_seconds=0 above stays the escape hatch
            timeout_seconds = finite_float(
                _os.environ.get("CAPYBASE_GIT_WALL", "300"), 300.0)
            if timeout_seconds <= 0:
                timeout_seconds = 300.0
        self.timeout_seconds = timeout_seconds
        # RR20-37: the canonical empty-tree OID, per REPOSITORY object
        # format (SHA-1 and SHA-256 repos hash the empty tree
        # differently) — resolved lazily, cached.
        self._empty_tree_cache: "str | None" = None
        if check_git:
            self._run_ok(["rev-parse", "--git-dir"], what="rev-parse")

    # ------------------------------------------------------------------ low level

    def empty_tree_oid(self) -> str:
        """The canonical empty-tree object id for THIS repo's format.

        RR20-37: the hardcoded SHA-1 empty tree (4b825dc...) is not a
        valid object name in a --object-format=sha256 repository —
        root-commit diffing/mapping aborted with 'Not a valid object
        name'. hash-object of the empty stdin computes the right id
        under either format (git does not need the object to exist);
        the SHA-1 constant stays as the offline fallback.
        """
        if self._empty_tree_cache is None:
            res = self._run(["hash-object", "-t", "tree", "--stdin"],
                            input_bytes=b"", what="empty tree oid")
            self._empty_tree_cache = (
                res.stdout.strip()
                if res.ok and res.stdout.strip()
                else "4b825dc642cb6eb9a060e54bf8d69288fbee4904")
        return self._empty_tree_cache

    def _run(
        self,
        args: list[str],
        *,
        what: str = "",
        check: bool = False,
        input_bytes: bytes | None = None,
        env: dict[str, str] | None = None,
        capture: bool = True,
        stdout_devnull: bool = False,
    ) -> GitResult:
        """Run one git command.

        ``stdout_devnull`` discards the child's stdout (memory-safe for
        commands whose only signal is the rc — a full-history object walk
        can be tens of MB) while keeping stderr captured for the error
        message; ``capture=False`` inherits the console and is for
        commands whose output IS the user-facing result.
        """
        # RF-752/RR38-13: the scrubbed session env (the deliberate
        # per-call `env` overrides still ride, applied AFTER).
        full_env = session_git_env()
        if env:
            full_env.update(env)
        cmd = ["git", "-C", str(self.repo), *args]
        # stdout: DEVNULL under stdout_devnull, else PIPE under capture,
        # else inherited (capture=False — the console IS the destination).
        if stdout_devnull:
            _out = subprocess.DEVNULL
        elif capture:
            _out = subprocess.PIPE
        else:
            _out = None
        _err = subprocess.PIPE if (capture or stdout_devnull) else None
        _wall = self.timeout_seconds or None
        _cut = False  # the wall arm: the capped reader cut the child's stdout
        try:
            if (
                _wall is not None
                and (capture or stdout_devnull)
                and subprocess.run is _REAL_SUBPROCESS_RUN
            ):
                # the wall arm rides the bounded runner (the ONE
                # spelling of the group-kill law — run_git_bytes
                # calls the same one): a substituted subprocess.run
                # keeps the plain call below, and the reader's
                # capture cap now reaches every git spawn here. The
                # expiry maps to this arm's existing result form:
                # rc -1, the decoded captured head (the 10 s drain is
                # the runner's own), "git command timed out" + stderr.
                from capybase.process_hygiene import (
                    _CAPTURE_CAP_BYTES, _TRUNCATION_MARKER, _run_bounded)
                bounded, expired = _run_bounded(
                    cmd, timeout=_wall, cwd=None, env=full_env,
                    text=False, input=input_bytes, stdout=_out)
                if expired:
                    raw_out, raw_err = bounded.stdout, bounded.stderr
                    out_s = (raw_out or b"").decode("utf-8", errors="replace") if isinstance(raw_out, bytes) else (raw_out or "")
                    err_s = (raw_err or b"").decode("utf-8", errors="replace") if isinstance(raw_err, bytes) else (raw_err or "")
                    tail = f"git command timed out\n{err_s}".strip() if err_s else "git command timed out"
                    return GitResult(ok=False, returncode=-1, stdout=out_s, stderr=tail)
                # the cut-stream gate run_git_bytes and _run_raw carry: the
                # capped reader appends its marker only past the cap, so a
                # cut stream is always longer than it — a head the reader
                # cut is not the whole output and must not read as one. The
                # tail refuses it (a checked call raises); a short stream
                # whose text spells the marker reads as present.
                _raw_out = bounded.stdout
                _cut = bool(
                    isinstance(_raw_out, bytes)
                    and len(_raw_out) > _CAPTURE_CAP_BYTES
                    and _TRUNCATION_MARKER.encode() in _raw_out)
                proc = bounded
            elif input_bytes is not None:
                proc = subprocess.run(
                    cmd,
                    input=input_bytes,
                    env=full_env,
                    stdout=_out,
                    stderr=_err,
                    timeout=_wall,
                )
            else:
                proc = subprocess.run(
                    cmd,
                    stdin=subprocess.DEVNULL,
                    env=full_env,
                    stdout=_out,
                    stderr=_err,
                    timeout=_wall,
                )
        except subprocess.TimeoutExpired as exc:
            out_b = exc.stdout or b""
            err_b = exc.stderr or b""
            out_s = out_b.decode("utf-8", errors="replace") if isinstance(out_b, bytes) else str(out_b)
            err_s = err_b.decode("utf-8", errors="replace") if isinstance(err_b, bytes) else str(err_b)
            tail = f"git command timed out\n{err_s}".strip() if err_s else "git command timed out"
            return GitResult(
                ok=False, returncode=-1, stdout=out_s, stderr=tail,
            )
        res = GitResult(
            ok=proc.returncode == 0,
            returncode=proc.returncode,
            stdout=proc.stdout.decode("utf-8", errors="replace")
            if proc.stdout is not None else "",
            stderr=proc.stderr.decode("utf-8", errors="replace")
            if proc.stderr is not None else "",
        )
        if _cut:
            res = GitResult(
                ok=False, returncode=res.returncode, stdout=res.stdout,
                stderr=f"git {args[0]} output exceeded the capture cap")
        if check:
            res.ensure_ok(what or args[0])
        return res

    def _run_ok(self, args: list[str], *, what: str = "", input_bytes: bytes | None = None) -> str:
        res = self._run(args, what=what, check=True, input_bytes=input_bytes)
        return res.stdout

    # ------------------------------------------------------------------ queries

    def is_inside_worktree(self) -> bool:
        return self._run(["rev-parse", "--is-inside-work-tree"]).ok

    def head_oid(self) -> str:
        return self._run_ok(["rev-parse", "HEAD"], what="rev-parse HEAD").strip()

    def rebase_progress(self) -> "tuple[int, int] | None":
        """(applied, total) of an in-progress rebase, or None when not
        rebasing. Merge backend: rebase-merge/{msgnum,end}; apply backend:
        rebase-apply/{next,last}.

        A dropped-empty pick CONSUMES its slot without moving HEAD — the
        rebase-merge state files advance where the commit graph does not.
        The orchestrator's stuck-guard needs exactly this signal to tell a
        legitimately-dropped pick (progress) from a wedged continue (none).

        s27-85: resolve the state dir via rev-parse --git-path (correct for
        linked worktrees and relative gitdir pointers, unlike the old
        hand-rolled .git-file parse) and cover the APPLY backend
        (rebase-apply/{msgnum,last}) — a user-initiated apply rebase left
        the stuck-guard silently disabled.
        """
        try:
            # s27-86: the apply backend writes {next,last} — the s27-85
            # fix probed {msgnum,last} (msgnum is a git-am relic) and never
            # matched, leaving the apply-backend guard stillborn.
            for state_dir, counter, end_name in (
                    ("rebase-merge", "msgnum", "end"),
                    ("rebase-apply", "next", "last")):
                p_res = self._run(["rev-parse", "--git-path", state_dir])
                if not p_res.ok or not p_res.stdout.strip():
                    continue
                sdir = Path(self.repo) / p_res.stdout.strip()
                counter_f = sdir / counter
                end_f = sdir / end_name
                if counter_f.is_file() and end_f.is_file():
                    return (int(counter_f.read_text().strip()),
                            int(end_f.read_text().strip()))
        except Exception:  # noqa: BLE001 — diagnostic signal, never fatal
            pass
        return None

    def current_branch(self) -> str | None:
        """The checked-out branch name, or ``None`` if HEAD is detached.

        ``git symbolic-ref --quiet HEAD`` returns the branch ref
        (``refs/heads/<name>``) on success and exits non-zero on detached HEAD.
        """
        res = self._run(["symbolic-ref", "--quiet", "HEAD"])
        if not res.ok:
            return None
        ref = res.stdout.strip()
        # symbolic-ref prints the full refname; strip the heads/ prefix.
        prefix = "refs/heads/"
        return ref[len(prefix):] if ref.startswith(prefix) else ref

    def resolve_ref(self, ref: str) -> str | None:
        """Resolve ``ref`` to an object id, or ``None`` if it doesn't exist.

        Unlike :meth:`ref_exists` (bool), this returns the actual oid. Accepts
        anything ``git rev-parse`` does: branch names, tags, oids, ``HEAD``,
        ``HEAD~3``, etc.
        """
        res = self._run(["rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"])
        if not res.ok:
            return None
        oid = res.stdout.strip()
        return oid or None

    def symbolic_ref(self, ref: str) -> str:
        """The ref's symbolic full name (``heads/main`` →
        ``refs/heads/main``); EMPTY when the spelling is not a ref
        (a peeled oid, a commit expression — RR33-35's alias gate
        distinguishes branch aliases from the up-to-date no-op)."""
        # RR40-30: a DASHED spelling parsed as a rev-parse flag
        # (`--all` printed every ref) — refused at the door. A short
        # dashed spelling cannot resolve anyway (porcelain refuses
        # `-name` branches; a plumbing-made refs/heads/-x echoes back
        # unresolved), while its full spelling (refs/heads/-x) starts
        # with 'r' and still resolves. NOT `--`: for rev-parse that
        # separator starts PATHS and the ref was echoed back
        # unresolved ('--\nmain', probed) for every spelling.
        if str(ref).startswith("-"):
            return ""
        res = self._run(
            ["rev-parse", "--symbolic-full-name", ref],
            what="rev-parse --symbolic-full-name")
        if not res.ok:
            return ""
        return (res.stdout or "").strip()

    def is_ancestor(self, maybe_ancestor: str, descendant: str) -> bool:
        """True if ``maybe_ancestor`` is an ancestor of ``descendant``.

        Used for fast-forward / up-to-date detection. Wraps
        ``git merge-base --is-ancestor``. Never raises: an unresolvable ref is
        treated as "not an ancestor" (returns False), matching git's own exit.
        """
        res = self._run(["merge-base", "--is-ancestor", maybe_ancestor, descendant])
        return res.ok

    def operation_in_progress(self) -> str | None:
        """The kind of in-progress git operation, or ``None`` if the repo is idle.

        Broader than :meth:`rebase_in_progress` (rebase-only): detects an
        ongoing rebase, merge, cherry-pick, revert, or bisect so the rebase
        preflight can refuse to run on top of a half-finished operation.

        Returns a stable short label (``"rebase"``, ``"merge"``,
        ``"cherry-pick"``, ``"revert"``, ``"bisect"``) suitable for messaging.
        """
        # Each in-progress op leaves a sentinel file under .git. Resolve them via
        # rev-parse --git-path so a worktree-linked repo (common .git elsewhere)
        # is handled correctly.
        for label, sentinel in (
            ("rebase", "rebase-merge"),
            ("rebase", "rebase-apply"),
            ("merge", "MERGE_HEAD"),
            ("cherry-pick", "CHERRY_PICK_HEAD"),
            ("revert", "REVERT_HEAD"),
            ("bisect", "BISECT_LOG"),
        ):
            r = self._run(["rev-parse", "--git-path", sentinel])
            if not r.ok:
                continue
            rel = r.stdout.strip()
            if not rel:
                continue
            p = Path(rel) if Path(rel).is_absolute() else (self.repo / rel)
            if p.exists():
                return label
        return None

    def git_version(self) -> tuple[int, int]:
        """The installed git version as a ``(major, minor)`` tuple.

        ``(0, 0)`` if git can't be queried or its output can't be parsed — the
        preflight then warns rather than crashing.
        """
        res = self._run(["--version"])
        if not res.ok:
            return (0, 0)
        out = res.stdout.strip()
        # "git version 2.43.0" -> parse the first major.minor.
        for tok in out.split():
            if tok and tok[0].isdigit():
                parts = tok.split(".")
                try:
                    return (int(parts[0]), int(parts[1]) if len(parts) > 1 else 0)
                except ValueError:
                    continue
        return (0, 0)

    def untracked_files(self) -> "list[str]":
        """Untracked files in the worktree (RR20-37's sibling).

        RR20-38: git's --autostash stashes TRACKED modifications only —
        untracked files ride the checkout and collide with any file
        the rebase creates. Same .rebase-agent exclusion as
        worktree_is_clean.
        """
        raw = self._run_raw(
            ["status", "--porcelain", "-z", "--", ":(exclude).rebase-agent"],
        )
        return [path for xy, path in parse_porcelain_z(raw) if xy == "??"]

    def worktree_is_clean(self) -> bool:
        """True if the worktree has no user changes.

        capybase's own artifact tree (``.rebase-agent/``) is excluded — it's
        capybase's bookkeeping (journal, session dir), not the developer's
        uncommitted work, and the Orchestrator writes it before ``rebase`` runs
        its clean check. A pathspec exclusion (not ``.gitignore``) is used so we
        don't assume the user has gitignored it.
        """
        out = self._run_ok(
            ["status", "--porcelain", "--", ":(exclude).rebase-agent"],
            what="status --porcelain",
        )
        return out.strip() == ""

    def require_clean_worktree(self) -> None:
        if not self.worktree_is_clean():
            raise GitError(
                "worktree is not clean; capybase requires a clean tree before "
                "starting (commit or stash your changes)"
            )

    def rebase_in_progress(self) -> bool:
        # During a rebase, .git/rebase-merge or .git/rebase-apply exists.
        # ``git rev-parse --git-path`` returns a path relative to the repo
        # root, so resolve it there (not against cwd).
        for kind in ("rebase-merge", "rebase-apply"):
            r = self._run(["rev-parse", "--git-path", kind])
            if not r.ok:
                continue
            rel = r.stdout.strip()
            if not rel:
                continue
            p = (self.repo / rel) if not Path(rel).is_absolute() else Path(rel)
            if p.exists():
                return True
        return False

    # ------------------------------------------------------------------ refs / backup

    def ref_exists(self, ref: str) -> bool:
        return self._run(["rev-parse", "--verify", "--quiet", ref]).ok

    def create_ref(self, ref: str, target: str) -> None:
        self._run_ok(
            ["update-ref", ref, target], what=f"update-ref {ref}"
        )

    def create_session_refs(self, session_id: str, start_oid: str) -> None:
        """Create refs/rebase-agent/<session>/start pointing at ``start_oid``."""
        ref = f"refs/rebase-agent/{session_id}/start"
        self.create_ref(ref, start_oid)

    def record_step_ref(self, session_id: str, step: int, oid: str) -> None:
        ref = f"refs/rebase-agent/{session_id}/step-{step}"
        self.create_ref(ref, oid)

    # ------------------------------------------------------------------ user-visible backup branches

    #: The namespace under which user-visible backup branches live. These are
    #: real branches (not refs/rebase-agent/...) so they show up in
    #: ``git branch`` and the user can ``git reset --hard`` or delete them with
    #: ordinary commands. The internal recovery refs (above) are capybase's
    #: own audit trail; this is the safety net the user is meant to see.
    BACKUP_NAMESPACE = "refs/heads/capybase/backup"

    def create_backup_ref(self, source_oid: str, label: str) -> str:
        """Create a user-visible backup branch at ``source_oid`` and return its ref.

        The branch is named ``capybase/backup/<label>@<timestamp>`` so it sorts
        by time and is self-describing in ``git branch`` output. ``label`` is
        sanitised to a branch-name-safe slug (typically the current branch).
        """
        import time

        slug = _branch_slug(label)
        base_ts = time.strftime("%Y%m%d-%H%M%S")
        # s27-85: probe for a free ref — same-second retries on the same
        # branch silently REPOINTED the earlier backup (update-ref
        # overwrites), losing the safety net.
        ref = f"{self.BACKUP_NAMESPACE}/{slug}@{base_ts}"
        n = 1
        while self._run(["rev-parse", "--verify", "--quiet", ref]).ok:
            n += 1
            ref = f"{self.BACKUP_NAMESPACE}/{slug}@{base_ts}-{n}"
        self._run_ok(["update-ref", ref, source_oid], what=f"create backup {ref}")
        return ref

    def list_backup_refs(self) -> list[str]:
        """All backup branch short-names (e.g. ``capybase/backup/main@20260101-000000``)."""
        out = self._run_ok(
            ["for-each-ref", "--format=%(refname:short)", self.BACKUP_NAMESPACE],
            what="for-each-ref backups",
        )
        return [r for r in out.splitlines() if r.strip()]

    def delete_ref(self, ref: str) -> None:
        """Delete a ref, restricted to capybase's own namespaces (safety rail).

        Allows the WHOLE ``refs/heads/capybase/`` branch namespace
        (backup, candidate, dryrun — and anything else a crashed run
        leaves directly under ``capybase/``, which ``capybase clean``
        enumerates by contract: RR16-31, the enumeration and the rail
        disagreed and a stray ``capybase/session-*`` branch crashed
        the clean mid-loop), ``refs/rebase-agent/`` (internal recovery
        refs — ``capybase clean`` removes those too), and the
        session-ODB namespaces ``refs/capybase/anchors/`` +
        ``refs/capybase/import/`` (run-start protective refs and
        promotion-import refs). Refuses anything else so a stray call
        can never delete the user's real branches. Raises
        :class:`GitError` on a namespace violation.
        """
        short = ref[len("refs/heads/"):] if ref.startswith("refs/heads/") else ref
        full = ref if ref.startswith("refs/") else f"refs/heads/{short}"
        allowed = (
            "refs/heads/capybase/",
            "refs/rebase-agent/",
            "refs/capybase/anchors/",
            "refs/capybase/import/",
        )
        if not full.startswith(allowed) or full == "refs/heads/capybase/":
            # the namespace PREFIX alone is not a ref (empty tail)
            raise GitError(
                f"delete_ref refuses to delete {ref!r}: only capybase's own "
                "namespaces (refs/heads/capybase/, refs/rebase-agent, "
                "refs/capybase/anchors, refs/capybase/import) "
                "may be deleted via this method"
            )
        self._run_ok(["update-ref", "-d", full], what=f"delete ref {full}")

    # ------------------------------------------------------------------ worktrees (dry-run)

    def add_worktree(
        self, path: str | Path, *, new_branch: str | None = None,
        detach: bool = False, start_point: str = "HEAD",
    ) -> GitResult:
        """Create a linked worktree at ``path``.

        Either create it on ``new_branch`` starting at ``start_point`` (the
        dry-run and the candidate mode both pin the SNAPSHOT oid explicitly —
        their throwaway branch is scratch-internal, so the user's branch never
        moves) or ``--detach`` at ``start_point``. Shares the object store, so
        this is cheap even for large repos.
        """
        # Exactly one mode: a new throwaway branch, or a detached HEAD. Reject
        # both-set (ambiguous) and neither-set (would check out HEAD on the
        # current branch inside the worktree, which can't be what a dry-run wants).
        if (new_branch is not None) == detach:
            raise ValueError("add_worktree: pass exactly one of new_branch / detach")
        args = ["worktree", "add"]
        if new_branch is not None:
            args += ["-b", new_branch]
        elif detach:
            args += ["--detach"]
        args += [str(path), start_point]
        return self._run(args, what="worktree add")

    def remove_worktree(self, path: str | Path, *, force: bool = True) -> GitResult:
        """Remove a linked worktree. ``force`` (default) discards a dirty tree."""
        args = ["worktree", "remove"]
        if force:
            args.append("--force")
        args.append(str(path))
        return self._run(args, what="worktree remove")

    def prune_worktrees(self) -> GitResult:
        """Prune stale worktree administrative entries (after a forced removal)."""
        return self._run(["worktree", "prune"], what="worktree prune")

    def read_blob(self, tree_oid: str, path: str) -> bytes | None:
        """A file's content at a tree as RAW BYTES, or None when absent
        (the patch-map layer's tree read; pure, mutates nothing).
        Rides _run_raw — the bounded bytes runner (wall kills the whole
        group, capture cap holds) — because _run decodes to str, which
        would corrupt binary blobs; tree contents are read verbatim.
        Every GitError (the wall's expiry, git's failure, a stream the
        capped reader cut) reads as this reader's own failure
        vocabulary — None, the "absent or unreadable" answer whose
        absent/failed distinction blob_in_tree owns — the raw
        TimeoutExpired used to escape into callers with no blanket
        while every sibling reader converts (check_apply returns the
        tri-state None)."""
        try:
            return self._run_raw(
                ["cat-file", "blob", f"{tree_oid}:{path}"])
        except GitError:
            return None

    def commit_patch(self, oid: str) -> bytes:
        """The raw patch for commit ``oid`` (``git diff-tree -p --root``), or b''.

        Used by the FutureApplyProbe to get the next source commit's diff for an
        ``apply --check`` test. ``--root`` handles root commits (no parent).
        Returns empty on any failure (advisory).
        """
        try:
            return self._run_raw(["diff-tree", "-r", "-p", "--root", "--no-color", oid])
        except Exception:  # noqa: BLE001 - advisory
            return b""

    def check_apply(self, patch: bytes, *,
                    path_filter: str | None = None) -> bool | None:
        """Whether ``patch`` applies cleanly to THIS repo/worktree (``git apply --check``).

        Stateless: ``--check`` tests the patch without modifying any files or the
        index. Runs via ``git -C <self.repo> apply --check``, so call this on a
        :class:`GitBackend` constructed for the target worktree path. Returns
        False on any apply failure or error (advisory). TRI-STATE
        (RR39-77): ``None`` on a wall timeout — the check could not
        run; callers must treat it as inconclusive, never falsy-False.

        ``path_filter`` (step 3): when set, applies ``--include=<path_filter>`` so
        only the patch hunks for that file are tested. This eliminates false
        failures from unrelated files in the same multi-file future commit.
        """
        # RR38-13's config leg: the USER's whitespace policy is not this
        # verdict's — `apply.whitespace = error` in a global config turned
        # a trailing-space hunk into a phantom conflict for the
        # future-apply probe (RR18-03's documented flip). The global
        # config stays KEPT session-wide (commit identity for `rebase
        # --continue` lives there); only this verdict pins its policy.
        args = ["-c", "apply.whitespace=nowarn", "-c", "core.whitespace=",
                "apply", "--check"]
        if path_filter:
            args.append(f"--include={path_filter}")
        res = self._run(
            args, what="apply --check",
            input_bytes=patch,
        )
        # RR32-14: a wall timeout (ok=False, rc=-1) is INFRA, not a
        # verdict — returning ok read as "does NOT apply cleanly" and
        # the strict gate escalated on infrastructure. None = the
        # check could not run (the caller's inconclusive leg).
        if not res.ok and res.returncode < 0:
            return None
        return res.ok

    # ------------------------------------------------------------------ rebase control

    def start_rebase(self, target: str, *, autostash: bool = False) -> GitResult:
        # ``--no-autostash`` is the safe default: capybase must never silently
        # move a developer's uncommitted work into a stash it might lose. The
        # ``autostash`` opt-in (``capybase rebase --autostash``) mirrors ``git
        # rebase --autostash`` for users who explicitly accept the stash dance.
        # s27-84: pin the merge backend — a global rebase.backend=apply
        # silently degrades rebase_progress, the lazy history build, and
        # the seeds family (all read rebase-merge state). -c overrides
        # the user's config for THIS invocation only.
        args = ["-c", "rebase.backend=merge", "rebase",
                "--autostash" if autostash else "--no-autostash", target]
        return self._run(args, what=f"rebase {target}")

    def continue_rebase(self) -> GitResult:
        return self._run(
            ["rebase", "--continue"],
            what="rebase --continue",
            # GIT_EDITOR=true makes git rebase --continue proceed without an
            # editor when the commit message is unchanged.
            env={"GIT_EDITOR": "true"},
        )

    def skip_rebase(self) -> GitResult:
        """``git rebase --skip`` — drop the current (empty) pick.

        A resolution that fully superseded the replayed commit (e.g. taking
        the rewriting side verbatim) leaves the pick empty; ``--continue``
        refuses ("nothing to commit") but stays mid-rebase. git's own
        semantics for a fully-superseded pick is --skip.
        """
        return self._run(["rebase", "--skip"], what="rebase --skip")

    def seed_rebase_message(self, message: str) -> bool:
        """TRIAL-R88 (prusaslicer-0389): seed the stopped rebase's
        message file when it is missing/blank. The empty-MESSAGE
        continue failure: staged changes exist (the resolution is
        correct and staged) but the message file is absent, so
        ``GIT_EDITOR=true`` aborts ("Aborting commit due to empty
        commit message"). A real message is never touched. Returns
        True when the file was seeded.
        """
        try:
            r = self._run(
                ["rev-parse", "--git-path", "rebase-merge/message"],
                what="rev-parse rebase message path")
            if not r.ok:
                return False
            p = Path((r.stdout or "").strip())
            if not p.is_absolute():
                p = Path(self.repo) / p
            if p.exists() and (p.read_text(errors="replace") or "").strip():
                return False
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(message + "\n")
            return True
        except Exception:  # noqa: BLE001 — seeding is best-effort
            return False

    def continue_rebase_seeded(self, message: str):
        """TRIAL-R88 (prusaslicer-0389's seat): continue the rebase;
        on the empty-MESSAGE failure, seed and retry once.

        Returns ``(cont, seeded)`` — ``cont`` is the final continue
        result (the retry's, when seeding fired). --skip is never
        taken here: the staged changes ARE the resolution.
        """
        cont = self.continue_rebase()
        if (
            cont.returncode != 0
            and self.rebase_in_progress()
            and "empty commit message" in (
                f"{cont.stderr or ''}\n"
                f"{getattr(cont, 'stdout', '') or ''}").lower()
        ):
            if self.seed_rebase_message(message):
                return self.continue_rebase(), True
        return cont, False

    def dirty_tracked_files(self) -> list[str]:
        """Unstaged modifications to tracked files (``git diff --name-only -z``).

        RR32-15: returns [] on an unreadable result — a wall timeout's
        EMPTY stdout otherwise parsed as "no dirty files", the stash
        was skipped, and the continue refused on a genuinely dirty
        worktree; the caller re-checks .ok when [] is load-bearing."""
        try:
            raw = self._run_raw(["diff", "--name-only", "-z"])
        except GitError:
            return []
        return [
            p for p in raw.decode("utf-8", "surrogateescape").split("\0") if p
        ]

    def unmerged_paths(self) -> list[str]:
        """Distinct paths with conflict stages in the index (``git ls-files -u -z``).

        The staging→continue interval's health check: a staged resolution
        clears these; their reappearance means a merge re-ran and overwrote
        the staging (the cython-0020 continue-loop forensics — s27-51).
        """
        return sorted({u.path for u in self.list_unmerged_paths()})

    def stash_files(self, files: list[str]) -> GitResult:
        """``git stash push -- <files>`` — set aside worktree modifications.

        Used before ``rebase --continue``: in-tree build verification
        (autotools regenerates tracked files like config.h.in) leaves the
        worktree dirty, and git refuses to continue until it's clean.
        The caller keeps what the files held and writes it back after the
        continue (Orchestrator._stash_dirty_for_continue): what is stashed
        is not only build dirt, but whatever the tree needs to build.
        A push with nothing to save answers 0 and makes no entry: the
        caller compares the stash's tip before and after (newest_stash).
        """
        return self._run(["stash", "push", "--", *files], what="stash push")

    def newest_stash(self) -> str:
        """The commit of the newest stash entry, or ``""`` when there is none."""
        r = self._run(["rev-parse", "--verify", "--quiet", "refs/stash"],
                      what="rev-parse refs/stash")
        return r.stdout.strip() if r.ok else ""

    def drop_stash(self, oid: str) -> GitResult:
        """Drop the newest stash entry while it still is ``oid``.

        An entry pushed since belongs to someone else and stays; so does
        an empty ``oid`` (the push left no entry to drop).
        """
        if not oid or self.newest_stash() != oid:
            return GitResult(ok=False, returncode=1, stdout="",
                             stderr="the newest stash entry is not this one")
        return self._run(["stash", "drop", "stash@{0}"], what="stash drop")

    def abort_rebase(self) -> GitResult:
        return self._run(["rebase", "--abort"], what="rebase --abort")

    # ------------------------------------------------------------------ unmerged state

    def list_unmerged_paths(self) -> list[UnmergedPath]:
        """List unmerged paths via ``git ls-files -u -z``.

        Output columns per record: ``<mode> <oid> <stage>\t<path>``. We group
        by path and synthesize a mode string from the set of stages present.
        """
        # RR60-05's completion (the review's catch): the unmerged
        # listing is a -z path listing too — the shared replace
        # decode minted U+FFFD into non-UTF-8 path KEYS (the replay-
        # plan landing's own restore loop consumes them).
        out = self._run_raw(
            ["ls-files", "-u", "-z"],
        ).decode("utf-8", "surrogateescape")
        # Output is NUL-separated records of the form
        # "<mode> <oid> <stage>\t<path>".
        by_path: dict[str, UnmergedPath] = {}
        for record in out.split("\0"):
            if not record.strip():
                continue
            meta, _, path = record.partition("\t")
            if not path:
                continue
            parts = meta.split()
            if len(parts) != 3:
                continue
            _mode_hex, oid, stage_str = parts
            try:
                stage = int(stage_str)
            except ValueError:
                continue
            existing = by_path.get(path)
            stages = dict(existing.stages) if existing else {}
            stage_modes = dict(existing.stage_modes) if existing else {}
            stages[stage] = oid
            stage_modes[stage] = _mode_hex
            by_path[path] = UnmergedPath(
                path=path,
                mode=_synthesize_mode(stages),
                stages=stages,
                stage_modes=stage_modes,
            )
        return list(by_path.values())

    def read_stage_blob(self, path: str, stage: int) -> bytes:
        """Return the raw bytes of ``path`` at the given unmerged stage."""
        try:
            return self._run_raw(["show", f":{stage}:{path}"])
        except GitError:
            raise
        except Exception as exc:  # pragma: no cover - defensive
            raise GitError(f"could not read stage {stage} of {path!r}: {exc}") from exc

    def snapshot_unmerged(
            self) -> "dict[str, tuple[bytes | None, list[str]]] | None":
        """S30-183: a byte-exact snapshot of the unmerged state — per
        path, the conflicted worktree text as git materialized it PLUS
        the raw ``ls-files -u`` stage records
        (``<mode> <oid> <stage>\\t<path>``) that ``restore_unmerged``
        replays through ``update-index --index-info``. None when
        nothing is unmerged.

        The snapshot MUST be taken before any restore-first checkout:
        ``git checkout HEAD -- path`` collapses the index stages, and
        while the stage blobs stay in the object db they are only
        addressable again through these records."""
        # RF-754/RR38-12: the capture rides BYTES and the path decodes
        # surrogateescape — the old text pipe (errors="replace") minted
        # U+FFFD for a legacy \xff filename, which ENCODES to
        # \xef\xbf\xbd — a DIFFERENT path: the marker write hit a
        # phantom file, the index replay minted a phantom entry, the
        # real entry vanished, and the decode-symmetric verify
        # certified all of it SUCCESS. surrogateescape round-trips the
        # exact bytes back through Path and subprocess args.
        out = self._run_raw(["ls-files", "-u", "-z"])
        snap: dict[str, tuple[bytes, list[str]]] = {}
        for record_b in out.split(b"\0"):
            if not record_b.strip():
                continue
            path_b = record_b.partition(b"\t")[2]
            if not path_b:
                continue
            path = path_b.decode("utf-8", "surrogateescape")
            # RR38-12's unknown-is-not-content leg (the finding's own
            # invariant bullet): a failed read is NOT empty content. An
            # ABSENT worktree file captures None (restore keeps it
            # absent — b"" minted a phantom empty file); an UNREADABLE
            # one captures _UNREADABLE (restore must not zero it, and
            # cannot claim a byte-exact round-trip).
            try:
                wt = Path(self.repo, path).read_bytes()
            except FileNotFoundError:
                wt = None
            except OSError:
                wt = _UNREADABLE
            snap.setdefault(path, (wt, []))[1].append(
                record_b.decode("utf-8", "surrogateescape"))
        return snap or None

    def restore_unmerged(
        self, snap: "dict[str, tuple[bytes | None, list[str]]]",
    ) -> bool:
        """S30-183: replay a ``snapshot_unmerged`` — the marker texts
        back to the worktree, the stage records back through
        ``update-index --index-info`` — and verify the unmerged stages
        round-tripped. False on any mismatch or git error (the caller
        journals loudly and fails open)."""
        try:
            exact = True
            for path, (wt, _records) in snap.items():
                if wt is _UNREADABLE:
                    exact = False        # never captured — left as-is
                    continue
                if wt is None:
                    Path(self.repo, path).unlink(missing_ok=True)
                    continue
                # the restore rides the artifact-write law too
                # (write_worktree_file): a truncated restore is the same
                # harm a truncated landing is
                self.write_worktree_file(path, wt)
            # --force-remove first: a stage-0 entry left in the index
            # coexists with the restored stages and makes every later
            # `git add` a silent no-op against the unmerged entries
            # (found live: the resolver staged its merge and the loop
            # still saw the path unmerged)
            for path in snap:
                # RR40-14: '--' — a dashed path ('-v') parsed as a flag
                # and the restore failed for exactly that path
                self._run_ok(["update-index", "--force-remove", "--", path],
                             what="update-index --force-remove")
            # RR23-07: protocol parity — the records were CAPTURED with
            # ls-files -z (raw, un-C-quoted paths; a literal newline in
            # a filename survives only in that form), so the replay
            # must be -z too: newline-joining split a newline-bearing
            # path across two records and update-index rejected the
            # stream (probe pre-fix: restore_unmerged -> False), and
            # the raw unquoted form is only unambiguous under -z.
            # RR40-21: a snapshot with NO index records (worktree-only
            # conflicts) replayed a lone NUL — update-index answers
            # `fatal: malformed index info` (128) and the restore
            # failed end-to-end (probed). Nothing to replay, nothing
            # to ask of the index.
            payload = "\0".join(
                rec for _wt, recs in snap.values() for rec in recs)
            if not payload:
                return exact
            self._run_ok(
                ["update-index", "-z", "--index-info"],
                what="update-index --index-info",
                input_bytes=payload.encode("utf-8",
                                           "surrogateescape") + b"\0")
            # RF-754: the verification compares RAW ls-files -u -z
            # BYTES against the snapshot's records re-encoded — the
            # old decoded-vs-decoded compare (list_unmerged_paths,
            # errors="replace" on both sides) was blind BY
            # CONSTRUCTION to the mangled-path round-trip it existed
            # to catch (S30-80b: an identity comparison rides the
            # same representation on both sides).
            raw_now = self._run_raw(["ls-files", "-u", "-z"])
            now_set = {r for r in raw_now.split(b"\0") if r.strip()}
            want_set = {
                rec.encode("utf-8", "surrogateescape")
                for _wt, recs in snap.values() for rec in recs}
            return now_set == want_set and exact
        except Exception:  # noqa: BLE001 — any plumbing failure is a False
            return False

    def _run_raw(self, args: list[str]) -> bytes:
        """Run git, returning raw bytes; raises GitError on failure or timeout.

        Honors ``self.timeout_seconds`` (unlike the earlier implementation, which
        ran unbounded). The history layer calls this for ``commit_patch``,
        ``read_stage_blob``, and the region-diff fetch — all bounded now so a
        pathological commit/repo can't hang a rebase.

        The wall arm rides _run_bounded (_run's spelling of the
        group-kill law): the child leads its own session and the wall
        kills the whole group, and the capped reader bounds what is
        buffered. Expiry raises the existing GitError. A returned stream
        LONGER than the capture cap that carries the capped reader's
        truncation marker raises GitError too: a cut patch must not
        parse as whole. A short stream whose text merely spells the
        marker reads as present — the capped reader appends the marker
        only past the cap, so a short stream cannot be cut.
        """
        cmd = ["git", "-C", str(self.repo), *args]
        # RR15-22: the same sanitization _run applies — stable locale,
        # no pager, stdin closed — or a pager/credential helper in the
        # environment could block on inherited stdin mid-blob-read.
        # RF-752: and the same context scrub (session_git_env).
        from capybase.process_hygiene import (
            _CAPTURE_CAP_BYTES, _TRUNCATION_MARKER, _run_bounded)
        full_env = session_git_env()
        _wall = self.timeout_seconds or None
        try:
            if _wall is not None and subprocess.run is _REAL_SUBPROCESS_RUN:
                # _run's wall arm: the bounded runner is the ONE
                # spelling of the group-kill and capture-cap law
                bounded, expired = _run_bounded(
                    cmd, timeout=_wall, cwd=None, env=full_env, text=False)
                if expired:
                    raise GitError(
                        f"git {args[0]} timed out "
                        f"(>{self.timeout_seconds}s)")
                proc = bounded
            else:
                proc = subprocess.run(
                    cmd, capture_output=True, env=full_env,
                    stdin=subprocess.DEVNULL,
                    timeout=_wall,
                )
        except subprocess.TimeoutExpired:
            raise GitError(f"git {args[0]} timed out (>{self.timeout_seconds}s)")
        if proc.returncode != 0:
            raise GitError(
                f"git {args[0]} failed (rc={proc.returncode}): "
                f"{proc.stderr.decode('utf-8', errors='replace').strip()}"
            )
        raw = proc.stdout or b""
        # the capped reader appends the marker only when it DISCARDED
        # overflow, and it holds each stream at the capture cap first —
        # so a cut stream is always longer than the cap. Gate the scan on
        # size: a short blob, patch or log whose TEXT spells the marker is
        # not a cut stream and must read as present.
        if (len(raw) > _CAPTURE_CAP_BYTES
                and _TRUNCATION_MARKER.encode() in raw):
            # the capped reader discarded overflow: the head is not the
            # whole output and must not parse as one
            raise GitError(
                f"git {args[0]} output exceeded the capture cap")
        return raw

    def read_worktree_file(self, path: str) -> bytes:
        full = self.repo / path
        return full.read_bytes()

    def write_worktree_file(self, path: str, data: bytes) -> None:
        full = self.repo / path
        existed = full.exists() or full.is_symlink()
        full.parent.mkdir(parents=True, exist_ok=True)
        stage_mode = ""
        if not existed:
            try:
                for u in self.list_unmerged_paths():
                    if u.path == path:
                        for st in (STAGE_CURRENT, STAGE_REPLAYED, STAGE_BASE):
                            if st in u.stage_modes:
                                stage_mode = u.stage_modes[st]
                                break
                        break
            except GitError:
                pass
        if stage_mode == "120000":
            if full.is_symlink() or full.exists():
                full.unlink()
            full.symlink_to(os.fsdecode(data))
            return
        replace_worktree_file(full, data)
        if stage_mode == "100755":
            full.chmod(0o755)

    def stage_paths(self, paths: list[str]) -> None:
        if not paths:
            return
        self._run_ok(["add", "--", *paths], what="git add")

    def remove_file_stage(self, path: str) -> None:
        """Stage the removal of ``path`` and drop it from the worktree.

        Used to resolve a whole-file modify/delete by accepting the deletion:
        ``git rm`` both records the removal in the index (so ``rebase
        --continue`` commits it) and deletes the worktree file. ``-f`` is
        required because the path is staged-unmerged at this point; plain
        ``git rm`` would refuse it. Raises ``GitError`` on failure, matching
        the other mutation methods.
        """
        self._run_ok(["rm", "-f", "--", path], what="git rm")

    def staged_paths(self) -> list[str]:
        # RR60-05: -z listings decode surrogateescape (RR58-44's
        # roster path law, at the module that produced the law's
        # original cure) — git emits -z WITHOUT quoting, so a
        # non-UTF-8 path arrives as raw bytes and _run's shared
        # replace decode minted U+FFFD into the returned name.
        out = self._run_raw(
            ["diff", "--cached", "--name-only", "-z"],
        ).decode("utf-8", "surrogateescape")
        return [p for p in out.split("\0") if p]

    def last_touch(self, path: str, *, ref: str = "HEAD") -> tuple[str, str]:
        """Return ``(commit_sha, commit_subject)`` of the commit at ``ref`` that
        last touched ``path``. Used for conflict provenance:
        attributing each side of a conflict to the commit that introduced it.

        Returns ``("", "")`` when git has no history for the path (e.g. a
        brand-new untracked conflict) so callers never crash on missing provenance.
        Never raises — provenance is advisory metadata, not load-bearing.
        """
        try:
            out = self._run_ok(
                ["log", "-1", "--format=%H%x09%s", ref, "--", path],
                what="git log (last_touch)",
            ).strip()
        except Exception:  # noqa: BLE001 - provenance is advisory; never crash
            return "", ""
        if not out:
            return "", ""
        sha, _, subject = out.partition("\t")
        return sha, subject

    def last_touch_blob(self, blob_oid: str) -> tuple[str, str]:
        """Return ``(commit_sha, commit_subject)`` of a commit that introduced the
        blob ``blob_oid``. Searches all refs (``--find-object``) since during a
        conflicted rebase the side blobs live on different branches than HEAD.

        Used for per-side conflict provenance: each ConflictSide carries a
        ``blob_oid`` from the unmerged index, and this attributes it to a commit.
        Returns ``("", "")`` when the blob isn't found in any reachable history.
        Never raises — provenance is advisory.
        """
        if not blob_oid:
            return "", ""
        try:
            out = self._run_ok(
                ["log", "--all", "-1", "--format=%H%x09%s", "--find-object", blob_oid],
                what="git log (last_touch_blob)",
            ).strip()
        except Exception:  # noqa: BLE001 - provenance is advisory; never crash
            return "", ""
        if not out:
            return "", ""
        sha, _, subject = out.partition("\t")
        return sha, subject

    def merge_base(self, a: str, b: str) -> str | None:
        """The best common ancestor of ``a`` and ``b``, or ``None``.

        The base for silent-resurrection detection: the deletion intent lives in
        ``merge_base(start, onto)..onto`` (what the ``onto`` branch removed since
        the branches diverged), and we check whether the merge result brought any
        of it back. Wraps ``git merge-base``. Never raises — an unresolvable ref
        or unrelated histories returns None, matching the "advisory, never
        blocks" discipline of the other history-query methods.
        """
        res = self._run(["merge-base", a, b])
        if not res.ok:
            return None
        oid = res.stdout.strip()
        return oid or None

    def files_changed_between(self, old: str, new: str) -> list[str]:
        """Paths that differ between ``old`` and ``new`` revisions.

        Used to scope the resurrection scan to just the files the deletion (or
        the merge) touched, rather than diffing the whole tree. Wraps
        ``git diff --name-only``. Returns ``[]`` on any error (advisory).
        """
        # RR60-05: the -z listing decodes surrogateescape (the roster
        # path law) — a minted name silently dropped the file from
        # the deletion-intent scan (the RR58-44 consequence, one seat
        # over from where the law was written).
        try:
            out = self._run_raw(
                ["diff", "--name-only", "-z", old, new],
            ).decode("utf-8", "surrogateescape")
        except GitError:
            return []
        return [p for p in out.split("\0") if p]

    def files_touched_by_commits(self, old: str, new: str) -> list[str] | None:
        """Paths that any commit in ``old..new`` touched, or ``None`` when
        the range could not be listed.

        The rebase preflight's compile-command check reads this to learn
        which C/C++ files a replay may conflict in, and that check blocks
        on the answer — so a failed listing must not read as "nothing
        touched" (the advisory ``files_changed_between`` answers ``[]``
        for both). Merge commits are skipped (a rebase replays none), and
        a path touched only by an intermediate commit counts even when a
        later one reverts it: the replay still meets it, commit by commit.
        """
        try:
            out = self._run_raw(
                ["log", "--no-merges", "--format=", "--name-only", "-z",
                 f"{old}..{new}"],
            ).decode("utf-8", "surrogateescape")
        except GitError:
            return None
        return [p for p in out.split("\0") if p]

    def blob_at(self, rev: str, path: str) -> bytes | None:
        """The raw content of ``path`` at ``rev``, or ``None`` if absent.

        Wraps ``git show <rev>:<path>``. Returns None (not raise) when the path
        doesn't exist at that revision — the caller treats a missing blob as
        "deleted", which is the correct signal for the resurrection scan.
        """
        # RR21-49: the TEXT _run decoded stdout as UTF-8 with
        # errors="replace" and re-encoding mapped every invalid byte
        # to the 3-byte replacement sequence — binary blobs and
        # non-UTF-8 legacy files came back irreversibly mangled
        # (probed: \xff\xfe -> \xef\xbf\xbd\xef\xbf\xbd), their
        # digests diverging from git's own object database. The RAW
        # runner preserves bytes end-to-end; its GitError on a
        # missing path is the same None the old !res.ok produced.
        try:
            return self._run_raw(["show", f"{rev}:{path}"])
        except GitError:
            return None

    def blob_sequence(
        self, base_oid: str, tip_oid: str, path: str, *, max_depth: int = 50,
    ) -> list[str]:
        """Per-commit blob texts for ``path`` along ``base_oid..tip_oid`` (oldest→newest).

        Walks the commits that touched ``path`` in the bounded range, fetching
        the blob at each. Used by the history-aware resurrection scan to verify
        a deletion was stable (content removed and never re-added on the same
        branch). Returns texts in oldest→newest order; the first is the
        base blob, the last is the tip blob. An absent blob at a commit (file
        deleted at that point) is represented as an empty string.

        Bounded by ``max_depth`` (default 50 commits). Never raises — git errors
        return an empty list (advisory; the scan degrades to the old 3-way check).
        """
        try:
            # SURROGATEESCAPE, the scan's own spelling (_blob_text): the
            # block's lines are compared to these by exact equality.
            # errors="replace" turned every non-UTF-8 byte into U+FFFD
            # here and nowhere there, so a legacy-encoded block matched
            # none of its own history and read as "absent".
            # Prepend the base blob so the sequence starts with the
            # merge-base state (where the deleted content is still
            # present). The rev-list base_oid..tip_oid excludes base_oid
            # itself.
            sequence: list[str] = []
            base_raw = self.blob_at(base_oid, path)
            if base_raw is not None:
                sequence.append(
                    base_raw.decode("utf-8", errors="surrogateescape"))
            else:
                sequence.append("")
            out = self._run_ok(
                [
                    "log", "--format=%H", "--reverse",
                    f"--max-count={max_depth}",
                    f"{base_oid}..{tip_oid}", "--", path,
                ],
                what="git log (blob sequence)",
            ).strip()
            if out:
                for sha in out.splitlines():
                    raw = self.blob_at(sha, path)
                    if raw is None:
                        sequence.append("")  # file absent at this commit
                    else:
                        sequence.append(
                            raw.decode("utf-8", errors="surrogateescape"))
            return sequence
        except Exception:  # noqa: BLE001 - advisory; never break the rebase
            return []

    # ------------------------------------------------------------------ rebase state

    def rebase_onto_oid(self) -> str | None:
        """The commit being rebased onto (``.git/rebase-merge/onto``).

        During a rebase this is the tip of the upstream/``onto`` branch — the side
        that may have expressed deletions (cleanups) the replayed branch predates.
        Returns None when no rebase is in progress. Resolved via
        ``rev-parse --git-path`` so a worktree-linked repo is handled.
        """
        return self._read_rebase_ref("onto")

    def rebase_orig_head_oid(self) -> str | None:
        """The HEAD at rebase start (``.git/rebase-merge/orig-head``).

        The pre-rebase tip of the branch being replayed; its merge-base with
        ``onto`` bounds the window of upstream history the replayed branch
        predates. None when no rebase is in progress.
        """
        return self._read_rebase_ref("orig-head")

    def rebase_head_name(self) -> str | None:
        """The name the rebase was started on (``.git/rebase-merge/head-name``).

        The full refname of the original branch (e.g. ``refs/heads/feat``). Used
        to resolve the original branch tip for the end-of-rebase scan when the
        rebase has already finished (the rebase-merge dir is gone). None when no
        rebase is in progress.
        """
        name = self._read_rebase_ref("head-name")
        if name is None:
            return None
        return name.strip() or None

    def rebase_stopped_sha(self) -> str | None:
        """The commit currently being replayed (``.git/rebase-merge/stopped-sha``).

        During a rebase conflict stop, this is the SHA of the replayed commit
        that produced the conflict. Used to attach replay identity to each
        ConflictUnit so history-aware components know which commit they're
        resolving. None when no rebase is in progress or the file is absent
        (e.g. an apply-only rebase without a merge driver).
        """
        sha = self._read_rebase_ref("stopped-sha")
        return sha.strip() if sha else None

    def replayed_commit_sequence(
        self, base_oid: str, tip_oid: str, *, include_patch_id: bool = False,
    ) -> list[dict[str, "Any"]]:
        """The replayed commit sequence ``base_oid..tip_oid`` (oldest-first).

        Returns one dict per commit with ``oid``, ``parent_oid``, ``subject``,
        ``body_summary``, ``touched_files``, ``diffstat``, and ``patch_id`` —
        the raw material for a :class:`history.RebasePlan`. Uses
        ``git log --reverse`` (oldest-first replay order) +
        ``--name-status`` + ``--format`` for metadata. ``patch_id`` is empty
        unless ``include_patch_id=True`` (computing it spawns two git
        subprocesses per commit and no current history consumer reads it).
        Empty when the range is empty or git fails (never raises — history is
        advisory). The ``index`` field is added by the caller.
        """
        try:
            # RR60-05's completion: the replayed-sequence log is a -z
            # listing (paths arrive unquoted) — surrogateescape keeps
            # the path tokens byte-faithful for the blob lookups the
            # plan machinery makes against them.
            out = self._run_raw(
                [
                    "log", "--reverse", "-z",
                    "--format=%H%x09%P%x09%s%x09%b",
                    "--name-status", f"{base_oid}..{tip_oid}",
                ],
            ).decode("utf-8", "surrogateescape")
        except Exception:  # noqa: BLE001 - history is advisory
            return []
        return self._parse_replayed_sequence(
            out, include_patch_id=include_patch_id)

    def _parse_replayed_sequence(
        self, raw: str, *, include_patch_id: bool = False,
    ) -> list[dict[str, "Any"]]:
        """Parse ``git log --reverse -z --format=... --name-status`` output.

        With ``-z``, git replaces ALL field/record/newline separators with NUL.
        This means: the metadata body and the name-status entries are ALL
        NUL-delimited within one commit record, with no newlines. The structure
        for each commit is: ``<meta_fields_NUL_separated><NUL>status<NUL>path...<NUL>``
        followed by the next commit's metadata (also NUL-start).

        We split on NUL, then walk the tokens: a token with 4+ tab-separated
        fields (first is a hex SHA — 40 chars for SHA-1, 64 for SHA-256) starts a
        new commit; subsequent tokens alternate ``status<NUL>path`` for name-status
        entries. For renames/copies the pattern is ``status<NUL>old_path<NUL>new_path``.

        Returns one dict per commit with the RebasePlan fields (sans ``index``).
        Rename/copy records (#7) record BOTH old and new paths.
        """
        commits: list[dict[str, "Any"]] = []
        tokens = raw.split("\x00")
        i = 0
        while i < len(tokens):
            tok = tokens[i]
            if not tok or not tok.strip():
                i += 1
                continue
            # Strip leading newline (git -z keeps the newline between format
            # output and name-status) but NOT trailing tabs (which delimit
            # the empty body field).
            tok = tok.lstrip("\n")
            fields = tok.split("\t")
            # Metadata line: 4+ tab-separated fields, first is a hex SHA (40 or
            # 64 chars — SHA-1 or SHA-256).
            if len(fields) < 4 or not _is_oid(fields[0]):
                i += 1
                continue
            # the body is everything past the third separator: it may hold
            # tabs of its own, and the fourth field alone cut it at the first
            oid, parent_oid, subject = fields[0], fields[1], fields[2]
            body = "\t".join(fields[3:])
            touched: list[str] = []
            diffstat: dict[str, int] = {}
            i += 1
            # Consume name-status tokens until the next metadata line or end.
            while i < len(tokens):
                status_tok = tokens[i].lstrip("\n")
                if not status_tok or not status_tok.strip():
                    i += 1
                    continue
                # Check if this is actually the next commit's metadata.
                # Don't strip trailing tabs — they delimit the empty body field.
                meta_check = status_tok.rstrip("\n").split("\t")
                if len(meta_check) >= 4 and _is_oid(meta_check[0]):
                    break  # next commit
                # This is a status code (M, A, D, C75, ...). The path(s)
                # follow in the next NUL-delimited token(s).
                status = status_tok
                i += 1
                if i >= len(tokens):
                    break
                # Use strip("\n") not strip() — the -z format's only spurious
                # whitespace is a leading newline; a blanket strip would corrupt
                # paths whose significant whitespace is meaningful.
                path1 = tokens[i].strip("\n")
                i += 1
                if status.startswith(("R", "C")) and i < len(tokens):
                    # Rename/copy: old path is path1, new path is the next token.
                    path2 = tokens[i].strip("\n")
                    i += 1
                    touched.extend([path1, path2])
                    diffstat[path1] = diffstat.get(path1, 0) + 1
                    diffstat[path2] = diffstat.get(path2, 0) + 1
                else:
                    touched.append(path1)
                    diffstat[path1] = diffstat.get(path1, 0) + 1
            commits.append({
                "oid": oid, "parent_oid": parent_oid,
                "subject": _cap_text(subject.strip(), _MAX_SUBJECT_LEN),
                "body_summary": _cap_text(" ".join(body.split()), _MAX_BODY_LEN),
                "touched_files": touched, "diffstat": diffstat,
                "patch_id": (self._patch_id(oid) if include_patch_id else ""),
            })
        return commits

    def _patch_id(self, oid: str) -> str:
        """A stable content hash for a commit's diff (``git patch-id``)."""
        try:
            res = self._run(
                ["diff-tree", "-r", "-p", oid], what="diff-tree (patch-id)",
            )
            if not res.ok:
                return ""
            # the patch-id spawn rides the house runner too (_run): the
            # wall kills the whole group and the capture cap holds — a
            # bare subprocess.run killed git alone on expiry and
            # buffered without limit. The hash output is hex ASCII, so
            # _run's replace-decode cannot corrupt it.
            pid = self._run(
                ["patch-id", "--stable"], what="patch-id",
                input_bytes=res.stdout.encode("utf-8"),
            )
            if pid.ok and pid.stdout.strip():
                return pid.stdout.strip().split()[0]
        except Exception:  # noqa: BLE001 - patch-id is advisory
            pass
        return ""

    def _read_rebase_ref(self, key: str) -> str | None:
        """Read a SHA / ref from ``.git/rebase-merge/<key>``, or None.

        ``key`` is one of the rebase state files (``onto``, ``orig-head``,
        ``head-name``, ...). Resolved via ``rev-parse --git-path`` so a
        worktree-linked repo (common .git elsewhere) is handled. None when no
        rebase is in progress or the file is absent/empty.
        """
        r = self._run(["rev-parse", "--git-path", f"rebase-merge/{key}"])
        if not r.ok:
            return None
        rel = r.stdout.strip()
        if not rel:
            return None
        p = Path(rel) if Path(rel).is_absolute() else (self.repo / rel)
        if not p.exists():
            return None
        try:
            content = p.read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            return None
        return content or None

    def has_unmerged_paths(self) -> bool:
        return any(True for _ in self._iter_unmerged_quick())

    def _iter_unmerged_quick(self):
        # s27-85: FAIL CLOSED — a git failure (index.lock, ENOSPC) used to
        # yield stdout "" = "no unmerged paths", silently skipping the
        # unmerged-remain escalation guard and declaring the interactive
        # fallback resolved. Check the return code and raise.
        res = self._run(["ls-files", "-u", "-z"])
        if not res.ok:
            raise GitError(
                f"ls-files -u failed (rc={res.returncode}): "
                f"{res.stderr.strip()[:120]}")
        for record in res.stdout.split("\0"):
            if record.strip():
                yield record

def _branch_slug(label: str) -> str:
    """Sanitise ``label`` to a branch-name-safe slug for backup branch names.

    Keeps alphanumerics, ``-`` and ``_``; replaces anything else (notably ``/``)
    with ``-`` so a feature branch like ``feature/foo`` becomes ``feature-foo``.
    Empty input becomes ``head``.
    """
    import re

    slug = re.sub(r"[^A-Za-z0-9_-]+", "-", label or "").strip("-")
    return slug or "head"


def _synthesize_mode(stages: dict[int, str]) -> str:
    """Render a git-like unmerged mode from the stages present.

    This is informational only (e.g. ``UU``, ``AA``) for classification; it is
    not git's literal two-letter mode but a stable, sortable proxy derived from
    which stages exist.

    s27-67 review: the mapping now matches the extractor's contract — the
    consumer branches on ("AU", "UA") for whole-file modify/delete, where
    AU = current absent (replayed keeper) and UA = replayed absent (current
    keeper). {2}-only is replayed-absent -> UA (was mislabeled AA, which
    routed to the marker path and crashed reading the missing stage 3);
    {3}-only is current-absent -> AU (ditto, stage 2). {2,3} without
    stage 1 is both-added -> AA; with stage 1 it is UU.
    """
    has = lambda s: s in stages  # noqa: E731
    if has(2) and has(3):
        return "UU" if has(1) else "AA"
    if has(2) and not has(3):
        return "UA"
    if not has(2) and has(3):
        return "AU"
    return "DD"  # stage 1 only: both sides deleted the file


