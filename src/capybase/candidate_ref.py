"""Candidate-ref rebase mode (acceptance-gated; ODB-isolated).

The strongest safety model: NEVER mutate the source branch until the
complete candidate series has passed all acceptance gates. The whole
rebase runs on a candidate branch ``capybase/candidate/<source>@<ts>``
inside a per-session scratch repo whose object store starts empty and
borrows the real repo's via alternates — the replayed commits and
conflicts are genuine (they read the real objects), and every
speculative object of the run lands in the scratch, never in the
user's ODB. The user's checked-out branch is untouched by
construction, and a DISCARDED run is a plain ``rm`` — no gc ever runs
against the user's repository.

On success the scratch repo (with the candidate branch + objects) + the
audit bundle (the session's journal / prompts / accept reports) are
RETAINED — the promotable artifact. On escalation the scratch and the
run's anchor refs are deleted and the source was never touched.

Promotion is ``git update-ref refs/heads/<source> <candidate>
<expected_source_oid>`` (the compare-and-swap) preceded by the narrow
fetch import of the candidate's closure — the ONLY path
capybase-produced objects take into the user's ODB.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path

from capybase.config import Config
from capybase.git_backend import GitBackend, GitError, session_git_env
from capybase.orchestrator import Orchestrator
from capybase.preflight import run_rebase_preflight
from capybase.session import new_session_id

_log = logging.getLogger("capybase.candidate_ref")

#: Run-start protective refs (the main repo, pointing at ALREADY-existing
#: objects — zero ODB growth): they keep source/target alive even if the
#: user moves their branches mid-run, so the scratch's
#: alternates-borrowed objects cannot be reclaimed underneath the run.
ANCHORS_NAMESPACE = "refs/capybase/anchors"
#: The promotion-import ref (the narrow fetch's landing ref; deleted after
#: the CAS).
IMPORT_NAMESPACE = "refs/capybase/import"

#: Namespace for retained candidate branches. Distinct from the backup
#: (safety copies) and dryrun (throwaway) namespaces so `git branch`
#: output separates promotable candidates from the rest.
CANDIDATE_BRANCH_PREFIX = "capybase/candidate"

#: Where retained audit bundles + state files live in the REAL repo
#: (the worktree is removed; the artifact must outlive it).
CANDIDATES_DIR = ".rebase-agent/candidates"


@dataclass
class CandidateReport:
    """The outcome of a candidate-ref rebase run."""

    source_ref: str = ""
    source_oid: str = ""
    target: str = ""
    target_oid: str = ""
    candidate_ref: str = ""
    candidate_oid: str = ""
    would_succeed: bool = False
    escalated: bool = False
    reason: str = ""
    session_id: str = ""
    steps: list[dict] = field(default_factory=list)
    llm_calls: int = 0
    state_path: str = ""
    reused: bool = False
    reused_from: str = ""
    policy_decision: str = ""
    policy_tier: str = ""
    policy_reasons: list[str] = field(default_factory=list)
    #: The retained isolation scratch: the candidate's objects + branch
    #: live HERE, not in the main repo.
    scratch_repo: str = ""

    def summary(self) -> str:
        if self.reused:
            return "\n".join([
                f"CANDIDATE (reused): retained candidate matches every "
                f"fingerprint — no model run needed",
                f"  source {self.source_ref} @ {self.source_oid[:8]} "
                f"UNTOUCHED",
                f"  candidate @ {self.candidate_oid[:8]} "
                f"(previously tested)",
                f"  prior state: {self.reused_from}",
                f"  promote: `capybase promote`",
            ])
        if self.would_succeed:
            lines = [
                f"CANDIDATE: rebase complete on {self.candidate_ref}",
                f"  source {self.source_ref} @ {self.source_oid[:8]} UNTOUCHED",
                f"  candidate @ {self.candidate_oid[:8]} "
                f"({len(self.steps)} step(s), llm_calls={self.llm_calls})",
                f"  audit bundle: {self.state_path}",
            ]
            if self.scratch_repo:
                lines.append(
                    f"  candidate repo: {self.scratch_repo} — inspect with "
                    f"`git -C {self.scratch_repo} log {self.candidate_ref}`")
            lines += [
                (f"  POLICY: {self.policy_decision} (tier "
                 f"{self.policy_tier})"
                 + (f" — {self.policy_reasons[0]}" if self.policy_reasons
                    else "")),
                "  promote (`capybase promote`; the expected-OID CAS):",
                f"    git update-ref {self.source_ref_full} "
                f"{self.candidate_oid} {self.source_oid}",
            ]
        else:
            lines = [
                "CANDIDATE: escalated — nothing to promote",
                f"  source {self.source_ref} @ {self.source_oid[:8]} UNTOUCHED",
                f"  reason: {self.reason}",
            ]
        return "\n".join(lines)

    @property
    def source_ref_full(self) -> str:
        return self.source_ref if self.source_ref.startswith("refs/") \
            else f"refs/heads/{self.source_ref}"


def _config_fingerprint(config: Config) -> str:
    try:
        blob = json.dumps(config.model_dump(), sort_keys=True, default=str)
    except Exception:  # noqa: BLE001 — fingerprint is best-effort
        blob = repr(config)
    from capybase.carrier import carrier_key
    return hashlib.sha256(carrier_key(blob)).hexdigest()[:16]


def _profile_fingerprint() -> str:
    try:
        from capybase.prompt_profile import active_profile

        return active_profile().tag() or "default"
    except Exception:  # noqa: BLE001
        return "default"


def _toolchain_fingerprint() -> dict[str, bool]:
    import shutil as _sh

    return {tool: bool(_sh.which(tool))
            for tool in ("git", "gcc", "g++", "rustc", "cargo", "python3")}


def _resolve_oid(git: GitBackend, ref: str) -> str:
    res = git._run(["rev-parse", "--verify", ref], what=f"rev-parse {ref}")
    if not res.ok:
        raise GitError(f"cannot resolve {ref}: {res.stderr.strip()}")
    return res.stdout.strip()


def _write_state(path: Path, state: dict) -> None:
    """RR33-09: atomic (RR29-83's law) — a plain write_text truncated
    by a crash/SIGTERM leaves a session_state.json that EXISTS, so
    the interrupt-salvage guard's exists() checks skip the fallback
    write exactly as RR16-24 built them to prevent; promote then
    refuses as unreadable. tmp + os.replace is all-or-nothing.
    RR35-38 (RF-721): the ONE shared spelling (pid-tagged tmp +
    finally-cleanup + allow_nan=False)."""
    from capybase.atomic_io import atomic_write_json
    atomic_write_json(path, state, indent=2)


def _mtime(p: Path) -> float:
    """RR33-14: the state-file sorts tolerate a candidate dir deleted
    between glob and stat — a vanishing candidate degrades to the
    oldest position (never crashes run_candidate_rebase before the
    worktree exists)."""
    try:
        return p.stat().st_mtime
    except OSError:
        return 0.0


def _default_remote(git: GitBackend, source_ref: str) -> str | None:
    """The source branch's default remote (pushRemote > push > origin)."""
    branch = source_ref.removeprefix("refs/heads/")
    for probe in (
        ["config", "--get", f"branch.{branch}.pushRemote"],
        ["config", "--get", f"branch.{branch}.remote"],
        ["config", "--get", "remote.pushDefault"],
        ["config", "--get", "remote.origin.url"],
    ):
        r = git._run(probe, what="remote probe")
        if r.ok and r.stdout.strip():
            # RR21-40: only the remote.<name>.url probe names its
            # remote in the KEY — remote.pushDefault's VALUE is the
            # remote name, and the old startswith('remote.') guard
            # extracted the literal 'pushDefault' from the key,
            # publishing to a nonexistent remote (probe pre-fix on a
            # real repo: 'pushDefault' returned, 'myfork' discarded).
            if probe[-1].startswith("remote.") \
                    and probe[-1].endswith(".url"):
                return probe[-1].split(".")[1]
            return r.stdout.strip()
    return None


def _matching_retained_candidate(
    repo: Path, state: dict,
) -> tuple[dict, Path] | None:
    """A retained SUCCESSFUL candidate whose fingerprints ALL match.

    The reuse contract (design P4): same source ref+OID, same target+OID,
    same config and profile fingerprints, same toolchain environment.
    A toolchain mismatch blocks reuse — the recorded evidence was
    produced under that toolchain, and pretending otherwise would be the
    unknown-is-not-pass mistake at the artifact level.
    """
    root = repo / CANDIDATES_DIR
    if not root.is_dir():
        return None
    want = state["fingerprints"]
    # newest FIRST by mtime — lexicographic order is not temporal now
    # that state dirs carry -2/-3 uniquifier suffixes (the base dir sorts
    # after its suffixed siblings)
    for sp in sorted(root.glob("*/session_state.json"),
                     key=_mtime, reverse=True):
        try:
            prior = json.loads(sp.read_text())
        except Exception:  # noqa: BLE001
            continue
        if prior.get("outcome") != "success":
            # outcome=None = an interrupted run (the worktree died
            # mid-series; git only advances the branch at completion, so
            # there is nothing mid-series to resume from by construction
            # — a safety property, not a gap). Never reused.
            continue
        if (prior.get("source_ref") == state["source_ref"]
                and prior.get("source_oid") == state["source_oid"]
                and prior.get("target") == state["target"]
                and prior.get("target_oid") == state["target_oid"]
                and prior.get("fingerprints", {}).get("config")
                == want.get("config")
                and prior.get("fingerprints", {}).get("profile")
                == want.get("profile")
                and prior.get("fingerprints", {}).get("toolchain")
                == want.get("toolchain")
                and not prior.get("promoted")
                and prior.get("candidate_oid")):
            return prior, sp
    return None


def _create_session_odb(
    git: GitBackend, session_id: str, source_oid: str, target_oid: str,
) -> tuple[GitBackend, Path]:
    """The session-ODB scratch: anchor the run in
    the MAIN repo, then build an isolated repo whose object store starts
    empty and borrows the main ODB via alternates. Returns (scratch, path).

    The anchors point at ALREADY-existing objects (zero ODB growth) and
    keep source/target alive even if the user moves their branches
    mid-run — the scratch's borrowed objects must not be reclaimable
    underneath a live run (the shared-clone hazard, named by git's docs).
    """
    try:
        # RR33-15: the anchor pair INSIDE the cleanup try — a failed
        # target create_ref used to raise before it, leaking the
        # source anchor forever (the teardown deliberately skips
        # when the scratch never came up).
        git.create_ref(f"{ANCHORS_NAMESPACE}/{session_id}/source", source_oid)
        git.create_ref(f"{ANCHORS_NAMESPACE}/{session_id}/target", target_oid)
        # s27-89's .rebase-agent/ exclusion belongs to the MAIN repo: the
        # state root (candidates + session dirs + this scratch) lives
        # there, while the orchestrator's own append (it runs inside the
        # scratch worktree) lands in the scratch's exclude and never
        # reaches the user's `git status`. Idempotent, best-effort — its
        # own failure never aborts the run.
        try:
            gx = git._run(["rev-parse", "--git-path", "info/exclude"],
                          what="main info/exclude")
            if gx.ok and gx.stdout.strip():
                from pathlib import Path as _P
                _ex = _P(git.repo) / gx.stdout.strip()
                _ex.parent.mkdir(parents=True, exist_ok=True)
                _txt = (_ex.read_text(encoding="utf-8", errors="replace")
                        if _ex.exists() else "")
                if ".rebase-agent/" not in _txt:
                    with open(_ex, "a", encoding="utf-8") as _fh:
                        _fh.write("\n.rebase-agent/\n")
        except Exception:  # noqa: BLE001 — visibility is advisory
            pass
        scratch = (Path(git.repo) / ".rebase-agent" / "sessions"
                   / session_id / "repo")
        scratch.parent.mkdir(parents=True, exist_ok=True)
        r = subprocess.run(["git", "init", "-q", "-b", "main", str(scratch)],
                           capture_output=True, text=True, timeout=60,
                           stdin=subprocess.DEVNULL,
                           env=session_git_env())
        if r.returncode != 0:
            raise GitError(f"scratch repo init failed: {r.stderr.strip()}")
        r = git._run(["rev-parse", "--git-path", "objects"],
                     what="main odb path")
        main_odb = (Path(git.repo) / r.stdout.strip()).resolve()
        alt = scratch / ".git" / "objects" / "info" / "alternates"
        alt.parent.mkdir(parents=True, exist_ok=True)
        alt.write_text(f"{main_odb}\n", encoding="utf-8")
    except BaseException:
        # never leak the anchors: a scratch that never came up means no
        # run is borrowing anything — the protective refs are pointless
        _delete_anchors(git, session_id)
        raise
    return GitBackend(scratch), scratch


def discard_session_scratch(scratch_repo: Path) -> None:
    """RF-705 (RR34-08): the scratch teardowns' ONE shared form —
    rmtree the session dir, discard the sessions parent when empty.
    RR27-05's law, stated once for all four copies: a concurrent
    session touching the directory between the emptiness check and
    the rmdir turns a best-effort cleanup into an unhandled crash in
    a FINALLY path — teardown must never fail the run (three of the
    four copies ran the rmdir bare; the race destroys the already-
    computed successful return)."""
    shutil.rmtree(scratch_repo.parent, ignore_errors=True)
    sessions_dir = scratch_repo.parent.parent
    if sessions_dir.is_dir() and not any(sessions_dir.iterdir()):
        try:
            sessions_dir.rmdir()
        except OSError:
            pass


@contextlib.contextmanager
def interrupt_on_terminate():
    """Convert SIGTERM/SIGHUP into :class:`Interrupted` so ``finally``
    teardown runs (Python's default SIGTERM exits without running finally).
    Restores prior signal handlers on exit."""
    import signal

    from capybase.adapters.llm_openai import Interrupted

    _signals = (signal.SIGTERM, getattr(signal, "SIGHUP", signal.SIGTERM))
    _prev_handlers: dict[int, object] = {}

    def _interrupt(signum, _frame):
        raise Interrupted(f"capybase interrupted by signal {signum}")

    for _sig in _signals:
        try:
            _prev_handlers[_sig] = signal.signal(_sig, _interrupt)
        except (ValueError, OSError):
            pass
    try:
        yield
    finally:
        for _sig, _prev in _prev_handlers.items():
            try:
                signal.signal(_sig, _prev)  # type: ignore[arg-type]
            except (ValueError, OSError, TypeError):
                pass


def _delete_anchors(git: GitBackend, session_id: str) -> None:
    """Delete a session's anchor refs (best-effort — cleanup never masks
    the primary outcome)."""
    try:
        out = git._run_ok(
            ["for-each-ref", "--format=%(refname)",
             f"{ANCHORS_NAMESPACE}/{session_id}"],
            what="list session anchors")
        refs = [r for r in out.splitlines() if r.strip()]
    except Exception:  # noqa: BLE001
        refs = [f"{ANCHORS_NAMESPACE}/{session_id}/source",
                f"{ANCHORS_NAMESPACE}/{session_id}/target"]
    for ref in refs:
        try:
            git.delete_ref(ref)
        except Exception:  # noqa: BLE001
            _log.debug("anchor %s already gone", ref, exc_info=True)


def _import_closure(git: GitBackend, state: dict) -> tuple[str, str]:
    """Import a retained isolation candidate's closure scratch -> main.

    The narrow fetch transfers exactly the candidate's closure; the
    verification chain (import ref == the expected candidate OID, closure
    walk) runs BEFORE the main repo is mutated by the CAS. Returns
    ``(import_ref, "")`` on success (or for the legacy shared-ODB shape,
    which needs no import), ``("", reason)`` on refusal.
    """
    scratch = state.get("scratch_repo")
    if not scratch:
        return "", ""  # legacy shape — the candidate already lives in main
    if not Path(scratch).is_dir():
        return "", (f"the retained scratch repo is gone: {scratch} — "
                    "re-run the candidate")
    if git.git_version() < (2, 36):
        v = ".".join(str(x) for x in git.git_version())
        return "", (f"git {v} lacks the guarded fetch flags "
                    "(--no-write-fetch-head / --no-auto-maintenance, "
                    "git >= 2.36) — upgrade git to promote an isolated "
                    "candidate")
    import_ref = f"{IMPORT_NAMESPACE}/{state.get('session_id') or 'unknown'}"
    cand_ref = state.get("candidate_ref") or "HEAD"
    res = git._run(
        ["fetch", "--no-tags", "--no-write-fetch-head",
         "--no-auto-maintenance", scratch, f"{cand_ref}:{import_ref}"],
        what="import candidate closure from the scratch")
    if not res.ok:
        return "", f"the closure import failed: {res.stderr.strip()[:300]}"
    want = state.get("candidate_oid") or ""
    got = git.resolve_ref(import_ref)
    if not want or got != want:
        return "", (f"the imported ref reads {str(got)[:8]}, expected "
                    f"{want[:8]} — refusing (never imports blind)")
    # The closure walk validates that every object of the imported
    # history is present; rc is the only signal we need, and on a
    # large history the full object list is not memory worth capturing.
    conn = git._run(["rev-list", "--objects", import_ref],
                    what="walk the imported closure", stdout_devnull=True)
    if not conn.ok:
        return "", ("the imported closure is incomplete "
                    f"({conn.stderr.strip()[:200]})")
    return import_ref, ""


def run_candidate_rebase(
    config: Config,
    repo: str | Path,
    target: str,
    *,
    autostash: bool = False,
    resolution_engine=None,
    reuse: bool = True,
    abort_on_escalation: bool = True,
    interactive: bool = True,
    calibration_report: "dict | None" = None,
    color: bool = False,
    log_prompts_dir: "str | None" = None,
) -> CandidateReport:
    """Run the entire rebase on a candidate branch; never touch the source.

    The whole run is isolated in a per-session scratch repo (see the
    module constants): a discarded candidate's objects never enter the
    main ODB, and promotion imports them as the only path in.

    Raises :class:`~capybase.git_backend.GitError` only on a blocking
    preflight failure (before any worktree exists). Escalations are normal
    outcomes captured in the report.
    """
    git = GitBackend(repo)
    report = CandidateReport(target=target)

    # 1. Preflight the REAL repo — never create a worktree on a bad state.
    preflight = run_rebase_preflight(
        git, config, target, autostash=autostash, llm_ping=False)
    fail = preflight.first_blocking_failure
    if fail is not None:
        raise GitError(f"refusing to run: {fail.detail}")

    # 2. SNAPSHOT — the OID/fingerprint contract P2's promotion + resume
    #    verify. Written into the retained audit bundle at completion.
    report.source_ref = git.current_branch() or "HEAD"
    report.source_oid = git.head_oid()
    report.target_oid = _resolve_oid(git, target)
    # P5: the expected REMOTE OID — the lease's expectation. Recorded at
    # snapshot from the source branch's default remote-tracking ref
    # (branch.<src>.pushRemote > remote.<default>.push > origin). A
    # remote that moves after this breaks the lease at publish (the
    # honest refusal). Absent when no remote is configured (local-only).
    _remote_name = _default_remote(git, report.source_ref)
    _expected_remote_oid = None
    if _remote_name:
        _r = git._run(
            ["rev-parse", "--verify", "--quiet",
             f"refs/remotes/{_remote_name}/"
             f"{report.source_ref.removeprefix('refs/heads/')}"],
            what="snapshot remote-tracking oid")
        if _r.ok:
            _expected_remote_oid = _r.stdout.strip()
    ts = time.strftime("%Y%m%d-%H%M%S")
    source_slug = report.source_ref.replace("/", "-")
    # Unique-ify: two runs in the same second (or a retained candidate
    # from a --fresh rerun) must not collide on the branch/dir name.
    base_ref = f"{CANDIDATE_BRANCH_PREFIX}/{source_slug}@{ts}"
    _uniq = ""
    while True:
        probe = f"{base_ref}{_uniq}"
        res = git._run(
            ["rev-parse", "--verify", "--quiet",
             f"refs/heads/{probe}"], what="candidate name probe")
        if not res.ok:
            report.candidate_ref = probe
            break
        _uniq = ("-2" if _uniq == "" else
                 f"-{int(_uniq[1:]) + 1}")
    # The candidate BRANCH is scratch-internal (the main repo never sees
    # it), so the branch probe above cannot see a prior run's name — the
    # retained STATE DIR is the namespace that must not collide. Probe it
    # directly; a same-second --fresh rerun takes the next suffix.
    # RR39-46: the CLAIM is mkdir-exclusive, not check-then-act —
    # the old exists() probe guarded a directory created only at
    # COMPLETION (copytree/_write_state at the run's end), so two
    # concurrent same-second launches both passed the probe, ran
    # isolated, then merged into one candidate_dir (dirs_exist_ok
    # merged the audits; the last _write_state overwrote the loser's
    # session_state.json — its scratch repo and anchors leak
    # permanently, uncleanable by promote/discard/gc).
    _claimed = False
    while not _claimed:
        claimed_dir = (Path(repo) / CANDIDATES_DIR
                       / f"{source_slug}@{ts}{_uniq}")
        try:
            claimed_dir.mkdir(parents=True, exist_ok=False)
            _claimed = True
        except FileExistsError:
            _uniq = ("-2" if _uniq == "" else
                     f"-{int(_uniq[1:]) + 1}")
            report.candidate_ref = f"{base_ref}{_uniq}"
    state = {
        "mode": "candidate",
        "created": ts,
        "source_ref": report.source_ref_full,
        "source_oid": report.source_oid,
        "target": target,
        "target_oid": report.target_oid,
        "candidate_ref": f"refs/heads/{report.candidate_ref}",
        "fingerprints": {
            "config": _config_fingerprint(config),
            "profile": _profile_fingerprint(),
            "toolchain": _toolchain_fingerprint(),
        },
        "outcome": None,
        "candidate_oid": None,
        "remote": _remote_name,
        "expected_remote_oid": _expected_remote_oid,
        "transitions": [
            {"name": "snapshot", "source_oid": report.source_oid,
             "target_oid": report.target_oid, "at": ts},
        ],
    }

    # P4 reuse: a retained candidate that matches EVERY fingerprint is the
    # already-tested answer — skip the nondeterministic model run. The
    # artifact is the same bytes under the same contract; re-running would
    # buy variance, not information.
    if reuse:
        match = _matching_retained_candidate(Path(repo), state)
        if match is not None:
            prior, prior_path = match
            report.reused = True
            report.reused_from = str(prior_path)
            report.would_succeed = True
            report.candidate_oid = prior["candidate_oid"]
            report.candidate_ref = prior["candidate_ref"].removeprefix(
                "refs/heads/")
            report.state_path = str(prior_path)
            report.scratch_repo = prior.get("scratch_repo", "")
            _log.info(
                "candidate reuse: %s matches all fingerprints",
                prior_path)
            # The claim stood only to rule a same-second rival out. A run
            # that reuses a retained candidate writes nothing into it;
            # removed here, or one empty directory stayed behind under the
            # candidates' root for every reused run.
            try:
                claimed_dir.rmdir()
            except OSError:
                pass            # never written into; a failure leaves it
            return report

    # SIGTERM-safe teardown via shared context manager (without this, a
    # killed run orphans the worktree — Python's default SIGTERM skips finally).
    _sig_stack = contextlib.ExitStack()
    _sig_stack.enter_context(interrupt_on_terminate())

    worktree_path: Path | None = None
    orch = None  # s27-84: bound at construction; the interrupt salvage reads it
    scratch_git: GitBackend | None = None  # unbound until the scratch exists
    scratch_repo: Path | None = None
    pre_sid: str | None = None
    # The uniquifier (computed with the branch name above) guards BOTH
    # namespaces: two same-second --fresh reruns must not collide on the
    # retained state dir any more than on the branch name.
    candidate_dir = (Path(repo) / CANDIDATES_DIR
                     / f"{source_slug}@{ts}{_uniq}")
    try:
        # 3. The isolated run: pre-generate the session id (the anchors and
        # the scratch path hang off it), anchor the run in the MAIN repo,
        # then worktree THE SCRATCH — every speculative object of the run
        # lands in the scratch, never in the main ODB.
        pre_sid = new_session_id()
        scratch_git, scratch_repo = _create_session_odb(
            git, pre_sid, report.source_oid, report.target_oid)
        # The worktree lives INSIDE the session dir, not tempdir: the
        # scratch's worktree admin entries are invisible to clean's
        # main-repo ownership signals, so a crash leftover would
        # orphan the tree after the state-dir sweep. In-session
        # placement makes every crash shape cleanup-complete by
        # construction (the sweep takes the whole session dir).
        worktree_path = scratch_repo.parent / "wt"
        res = scratch_git.add_worktree(
            worktree_path, new_branch=report.candidate_ref,
            start_point=report.source_oid)
        if not res.ok:
            raise GitError(f"worktree add failed: {res.stderr.strip()}")
        # Refs do NOT cross the alternates boundary — rebase onto the
        # resolved OID (the state file keeps the human-readable target).
        orch_target = report.target_oid

        # 4. The orchestrator's existing loop runs inside, unchanged.
        # --color and --log-prompts reach this constructor as they reach the
        # in-place one: the session built here is the one that runs.
        kwargs = {"repo": str(worktree_path), "session_id": pre_sid,
                  "candidate_mode": True, "color": color,
                  "log_prompts_dir": log_prompts_dir}
        if resolution_engine is not None:
            kwargs["resolution_engine"] = resolution_engine
        orch = Orchestrator(config, **kwargs)
        report.session_id = orch.session_id
        if calibration_report is not None:
            # RR35-24 (RF-719): THIS session's journal is the
            # artifact a harvest or human reads — the umbrella
            # session's calibration_applied event (RR33-06) never
            # reaches it. The same payload, the same builder.
            from capybase.provider_config import (
                calibration_applied_payload)
            orch.journal.emit(
                "calibration_applied",
                calibration_applied_payload(calibration_report))
        # s27-84: honor the CLI flags — the default candidate mode
        # silently ignored --no-interactive / --no-abort-on-escalation.
        result = orch.rebase(orch_target, autostash=autostash,
                             abort_on_escalation=abort_on_escalation,
                             interactive=interactive)
        report.would_succeed = not result.escalated
        report.escalated = bool(result.escalated)
        report.reason = result.reason or ""

        # Fold the journal for step/llm counts (the same summarizer the
        # dry-run report uses — one implementation).
        from capybase.dryrun import RehearsalReport, _summarize_journal

        intermediate = RehearsalReport(target=target)
        _summarize_journal(orch.paths.journal, intermediate)
        report.llm_calls = intermediate.llm_calls
        report.steps = [
            {"step": s.step, "files": s.files, "escalated": s.escalated,
             "accepted": s.accepted}
            for s in intermediate.steps
        ]

        # The acceptance policy for the WHOLE series (the candidate-ref
        # design: the promotion side consumes the decision). The per-step
        # policy is journaled as acceptance_trust events; aggregate them —
        # any STOP dominates, then any PROPOSE_FOR_REVIEW, else AUTO_APPLY.
        _tiers: dict[str, list[str]] = {"A": [], "B": [], "C": []}
        # TIER_DECISIONS, not a local re-spelling: the pair table lives
        # beside the decision vocabulary it pairs (acceptance.py).
        from capybase.acceptance import TIER_DECISIONS
        # RR32-06 (RF-698): project from THE canonical tolerant reader
        # (iter_journal_events, the EF-M one-iterator law) — the
        # hand-rolled loop caught only JSONDecodeError (a torn line
        # TRUNCATED the aggregation: tiers are emitted per step, so a
        # late STOP could vanish and the prefix-only tier fed the
        # promotion gate — a STOP-evidence candidate auto-landing
        # without --approve) and decoded without errors="replace".
        try:
            from capybase.journal import iter_journal_events
            for _sess, _etype, _p in iter_journal_events(
                    orch.paths.journal):
                if _etype == "acceptance_trust":
                    _t = (_p or {}).get("tier", "B")
                    _rs = (_p or {}).get("reasons") or []
                    _tiers.setdefault(_t, []).append(
                        "; ".join(str(r) for r in _rs)[:120])
        except Exception:  # noqa: BLE001 — aggregation is best-effort
            pass
        report.policy_tier = ("C" if _tiers["C"]
                              else "B" if _tiers["B"]
                              else "A" if _tiers["A"] else "B")
        report.policy_decision = TIER_DECISIONS[report.policy_tier]
        report.policy_reasons = [
            r for r in (_tiers["C"] + _tiers["B"]) if r][:4]
        state["policy"] = {
            "decision": report.policy_decision,
            "tier": report.policy_tier,
            "reasons": report.policy_reasons,
        }

        # 5. Retain the audit bundle (the worktree is about to go; the
        #    artifact must outlive it) and finalize the state file.
        if orch.paths.root.exists():
            shutil.copytree(
                orch.paths.root, candidate_dir / "session",
                dirs_exist_ok=True)
        state["outcome"] = "success" if report.would_succeed else "escalated"
        _run_git = scratch_git if scratch_git is not None else git
        if report.would_succeed:
            report.candidate_oid = _resolve_oid(
                _run_git, f"refs/heads/{report.candidate_ref}")
            state["candidate_oid"] = report.candidate_oid
        if scratch_repo is not None:
            # The isolation shape: the candidate's objects + branch live in
            # the retained scratch; promote imports them (the only path into
            # the main ODB).
            report.scratch_repo = str(scratch_repo)
            state["scratch_repo"] = str(scratch_repo)
            state["session_id"] = pre_sid
        state.setdefault("transitions", []).append({
            "name": "completed",
            "outcome": state["outcome"],
            "candidate_oid": state["candidate_oid"],
            "at": time.strftime("%Y%m%d-%H%M%S"),
        })
        _write_state(candidate_dir / "session_state.json", state)
        report.state_path = str(candidate_dir / "session_state.json")

        return report
    finally:
        # s27-84: an interrupt (Interrupted/KeyboardInterrupt/BaseException)
        # skipped the success-path copytree — the worktree removal below
        # would destroy the journal + review bundle with zero forensics.
        # Salvage first, best-effort.
        try:
            if (worktree_path is not None
                    and orch is not None
                    and getattr(orch, "paths", None) is not None
                    and orch.paths.root.exists()
                    and not (candidate_dir / "session").exists()):
                shutil.copytree(
                    orch.paths.root, candidate_dir / "session",
                    dirs_exist_ok=True)
            # RR16-24: an interrupt skips the success-path state write —
            # the salvaged directory would be an UNPARSEABLE orphan (no
            # session_state.json: clean cannot attribute it, the
            # retained-candidate scan skips it). A fallback state records
            # the interrupt.
            if not (candidate_dir / "session_state.json").exists():
                _state = dict(state)
                _state["outcome"] = "interrupted"
                _state.setdefault("transitions", []).append({
                    "name": "interrupted",
                    "outcome": "interrupted",
                    "at": time.strftime("%Y%m%d-%H%M%S"),
                })
                _write_state(candidate_dir / "session_state.json", _state)
        except Exception:  # noqa: BLE001 — salvage must never mask the interrupt
            pass
        # The worktree is disposable in BOTH outcomes — the candidate
        # branch lives in the scratch (retained for promotion or
        # discarded whole); the audit bundle was copied out above (or
        # salvaged just now). ORDER MATTERS: the branch deletion must
        # come AFTER remove_worktree (git refuses -D on a branch checked
        # out in a live worktree).
        if scratch_git is not None:
            if worktree_path is not None and worktree_path.exists():
                scratch_git.remove_worktree(worktree_path, force=True)
            scratch_git.prune_worktrees()
            # The legacy in-run backup branches land in the SCRATCH —
            # pointless in candidate mode (the source never moved); they
            # die with the scratch on discard and are pruned from the
            # retained scratch on success. The candidate BRANCH is
            # scratch-internal: retained on success, gone with the
            # scratch on escalation.
            _delete_candidate_refs(
                scratch_git, report.candidate_ref,
                delete_branch=not report.would_succeed)
            if not report.would_succeed:
                # DISCARD: the scratch (every speculative object of the
                # run) and the anchors go — rm, never git gc; the main
                # ODB was never touched.
                discard_session_scratch(scratch_repo)
                _delete_anchors(git, pre_sid)
        # scratch_git is None only when _create_session_odb itself failed
        # before the scratch existed — and it cleans its own anchors then;
        # there is nothing left to tear down (the shared-ODB candidate
        # mode is removed).
        _sig_stack.close()
        _log.info(
            "candidate run complete: source=%s target=%s outcome=%s",
            report.source_ref, target,
            "success" if report.would_succeed else "escalated",
        )


def _delete_candidate_refs(
    git: GitBackend, candidate_ref: str, *, delete_branch: bool = True,
) -> None:
    """Session cleanup: the candidate branch (escalation only — success
    RETAINS it) + the in-worktree run's legacy backup branches (always:
    the source never moved, so they are pointless in candidate mode)."""
    candidate_id = candidate_ref.split("@", 1)[-1]
    if delete_branch:
        try:
            git._run(
                ["branch", "-D", candidate_ref],
                what="delete candidate branch")
        except Exception:  # noqa: BLE001 — best-effort cleanup
            _log.debug("candidate branch already gone", exc_info=True)
    for ref in list(git.list_backup_refs()):
        if candidate_id and candidate_id in ref:
            try:
                git.delete_ref(ref)
            except Exception:  # noqa: BLE001
                _log.debug("backup ref %s already gone", ref, exc_info=True)


@dataclass
class PromoteResult:
    """The outcome of a compare-and-swap promotion."""

    promoted: bool = False
    refused_reason: str = ""
    source_ref: str = ""
    source_oid_before: str = ""
    candidate_oid: str = ""
    state_path: str = ""
    checked_out_updated: bool = False

    def summary(self) -> str:
        if self.promoted:
            lines = [
                f"PROMOTED: {self.source_ref} -> {self.candidate_oid[:8]}",
                f"  compare-and-swap from {self.source_oid_before[:8]} held"
                " (the branch had not moved)",
                f"  state: {self.state_path}",
            ]
            if self.checked_out_updated:
                lines.append("  checked-out worktree updated (--checkout)")
            else:
                lines.append(
                    "  NOTE: if this branch is checked out, refresh it: "
                    f"`git reset --hard {self.candidate_oid}` "
                    "(or re-checkout) — the ref moved, the tree did not")
            return "\n".join(lines)
        return f"PROMOTE REFUSED: {self.refused_reason}"


def _latest_candidate_state(repo: Path) -> Path | None:
    """The newest retained successful candidate's state file, if any.

    RR18-33: a promoted candidate is SPENT — promote rewrites its
    state file (fresh mtime, outcome still "success"), so without
    the promoted check the just-promoted state kept shadowing every
    unpromoted candidate and the next promote re-selected it into a
    false "source ref DRIFT" refusal (the source is already at the
    candidate OID because the promotion moved it there). The
    reuse-check's own law (``not prior.get("promoted")``) applied
    to the selection too."""
    root = repo / CANDIDATES_DIR
    if not root.is_dir():
        return None
    states = sorted(root.glob("*/session_state.json"),
                    key=_mtime, reverse=True)
    for p in states:
        try:
            data = json.loads(p.read_text())
            if data.get("outcome") == "success" \
                    and not data.get("promoted"):
                return p
        except Exception:  # noqa: BLE001 — malformed state files skipped
            continue
    return None


def _rollback_import(git: GitBackend, import_ref: str) -> None:
    """Best-effort removal of the transient import ref after a post-import
    refusal (the scratch + anchors stay — the candidate remains
    retainable; the imported objects simply age out unreferenced)."""
    if not import_ref:
        return
    try:
        git.delete_ref(import_ref)
    except Exception:  # noqa: BLE001 — rollback never masks the refusal
        _log.debug("import-ref rollback failed", exc_info=True)


def _policy_tier_and_decision(state: dict) -> "tuple[str, str]":
    """The acceptance-policy gate's inputs, ONE spelling for both
    consumers (promotion and publish are the same gate): the state's
    tier, defaulting to "B" (unknown is not pass), and its decision
    text, falling back to the tier-B decision when the state carries
    none."""
    policy = state.get("policy") or {}
    tier = policy.get("tier", "B")
    from capybase.acceptance import TIER_DECISIONS
    return tier, policy.get("decision", TIER_DECISIONS["B"])


def _tier_refuses_without_approval(tier: str) -> bool:
    """B and C are the human-review tiers: promotion and publish refuse
    without the explicit --approve (the review act)."""
    return tier in ("B", "C")


def promote_candidate(
    repo: str | Path,
    *,
    state_path: str | Path | None = None,
    checkout: bool = False,
    keep_ref: bool = False,
    approve: bool = False,
) -> PromoteResult:
    """Atomically promote a retained candidate onto its source ref.

    For an isolated candidate (the only shape new runs produce), promotion
    FIRST imports the candidate's closure from the retained scratch — a
    guarded narrow fetch onto ``refs/capybase/import/<sid>`` — and only
    then compares-and-swaps; the import is the one path capybase-produced
    objects take into the main ODB, and it runs after every refusal gate.
    The compare-and-swap itself: ``git update-ref <source> <candidate_oid>
    <expected_source_oid>`` — the promotion lands ONLY if the source
    ref still sits at the OID the candidate was tested from; any drift
    (the branch moved, another tool rewrote it) refuses with both OIDs
    named. Never forces. A pre-isolation state (no ``scratch_repo``)
    promotes directly — data compatibility with the removed shared-ODB
    mode.
    """
    git = GitBackend(repo)
    repo_path = Path(repo)
    result = PromoteResult()

    if state_path is None:
        found = _latest_candidate_state(repo_path)
        if found is None:
            result.refused_reason = (
                "no retained successful candidate found under "
                f"{CANDIDATES_DIR}/ — run `capybase rebase --candidate` first"
            )
            return result
        state_path = found
    state_path = Path(state_path)
    if not state_path.is_file():
        result.refused_reason = f"state file not found: {state_path}"
        return result
    try:
        state = json.loads(state_path.read_text())
    except Exception as exc:  # noqa: BLE001
        result.refused_reason = f"state file unreadable: {exc}"
        return result
    result.state_path = str(state_path)
    if state.get("outcome") != "success":
        result.refused_reason = (
            f"candidate outcome is {state.get('outcome')!r}, not 'success' "
            "— nothing to promote"
        )
        return result

    result.source_ref = state["source_ref"]
    result.source_oid_before = state["source_oid"]
    result.candidate_oid = state["candidate_oid"]

    # Drift check: the source ref must still be exactly where it was.
    res = git._run(
        ["rev-parse", "--verify", result.source_ref],
        what=f"rev-parse {result.source_ref}")
    if not res.ok:
        result.refused_reason = (
            f"source ref {result.source_ref} no longer resolves — "
            "the branch was deleted/renamed since the candidate ran"
        )
        return result
    current = res.stdout.strip()
    if current != result.source_oid_before:
        result.refused_reason = (
            f"source ref DRIFT: {result.source_ref} is at "
            f"{current[:8]}, expected {result.source_oid_before[:8]} "
            "(the branch moved after the candidate was tested) — re-run "
            "the candidate against the new tip; never force"
        )
        return result

    # The acceptance policy gates promotion (the design's tier table):
    # AUTO_APPLY promotes; PROPOSE_FOR_REVIEW / STOP require the human's
    # explicit --approve (the review act). "Unknown is not pass" — a
    # candidate whose oracles could not run never silently lands.
    # ORDER: every refusal gate runs BEFORE the import — a refused
    # promotion must not leave the closure in the main ODB.
    _tier, _decision = _policy_tier_and_decision(state)
    if _tier_refuses_without_approval(_tier) and not approve:
        _policy = state.get("policy") or {}
        result.refused_reason = (
            f"acceptance policy is {_decision} (tier {_tier})"
            + (f" — {_policy.get('reasons', [''])[0]}" if _policy.get("reasons") else "")
            + " — promote with --approve after review (unknown is not pass)"
        )
        return result

    # --checkout preconditions verified BEFORE the CAS (never half-promote):
    # the update itself is always safe (ref-only); the checkout dance
    # requires the tree to be clean.
    head_branch = git.current_branch()
    checked_out = head_branch is not None and (
        f"refs/heads/{head_branch}" == result.source_ref
        or head_branch == result.source_ref)
    if checkout and checked_out:
        if not git.worktree_is_clean():
            result.refused_reason = (
                "--checkout refused: the working tree has uncommitted "
                "changes (the ref promotion alone is safe; commit or stash, "
                "then re-promote with --checkout, or promote without it)"
            )
            return result

    # The session-ODB shape: import the candidate's closure from the
    # retained scratch — promotion is the only path capybase-produced
    # objects take into the repository, and it happens only after every
    # refusal gate has passed.
    import_ref, import_err = _import_closure(git, state)
    if import_err:
        result.refused_reason = import_err
        return result

    # The candidate commit must still exist.
    res = git._run(
        ["cat-file", "-e", f"{result.candidate_oid}^{{commit}}"],
        what="verify candidate commit")
    if not res.ok:
        _rollback_import(git, import_ref)
        result.refused_reason = (
            f"candidate commit {result.candidate_oid[:8]} no longer exists "
            "in the object store (was it gc'd, or is the retained scratch "
            "gone?)"
        )
        return result

    # THE compare-and-swap.
    res = git._run(
        ["update-ref", result.source_ref, result.candidate_oid,
         result.source_oid_before],
        what="promote update-ref (CAS)")
    if not res.ok:
        # the drift race hit between the check and the swap: roll the
        # transient import ref back (the scratch + anchors stay — the
        # candidate remains retainable); the imported objects become
        # unreachable and age out under git's maintenance
        _rollback_import(git, import_ref)
        result.refused_reason = (
            f"update-ref refused: {res.stderr.strip() or 'unknown error'} "
            "(the ref likely moved between the check and the swap)"
        )
        return result
    result.promoted = True

    if checkout and checked_out:
        res_reset = git._run(
            ["reset", "--hard", result.candidate_oid],
            what="promote checkout refresh")
        # RR23-19: _run defaults to check=False — a failed reset
        # (a competing process holding .git/index.lock, permission
        # errors) returned ok=False silently, and this site still
        # claimed the tree was refreshed: the developer edits a
        # STALE pre-rebase tree believing it rebased. The claim now
        # follows the command; on failure summary()'s existing NOTE
        # leg names the manual refresh, and the state audit records
        # checkout: False.
        if res_reset.ok:
            result.checked_out_updated = True
        else:
            result.checked_out_updated = False
            _log.warning(
                "promote: checkout reset failed (rc=%s): %s",
                res_reset.returncode,
                (res_reset.stderr or "").strip())

    # Record the promotion in the retained state (the audit trail).
    try:
        state["promoted"] = {
            "at": time.strftime("%Y%m%d-%H%M%S"),
            "to": result.candidate_oid,
            "checkout": result.checked_out_updated,
        }
        _write_state(state_path, state)
    except Exception:  # noqa: BLE001 — state update is advisory
        _log.debug("promote: state update failed", exc_info=True)

    # The candidate branch is consumed (its OID is reachable from the
    # source now); delete unless asked to keep — but under the isolation
    # shape the branch was scratch-internal and died with the scratch
    # cleanup below.
    if state.get("scratch_repo"):
        try:
            git.delete_ref(import_ref)
        except Exception:  # noqa: BLE001 — cleanup never masks promotion
            _log.debug("import ref already gone", exc_info=True)
        if state.get("session_id"):
            _delete_anchors(git, state["session_id"])
        if keep_ref:
            # --keep-ref under isolation: the ref lives in the scratch, so
            # keeping it means keeping the scratch.
            pass
        else:
            discard_session_scratch(Path(state["scratch_repo"]))
    elif not keep_ref:
        cand_ref = state.get("candidate_ref")
        if cand_ref:
            try:
                git._run(
                    ["branch", "-D", cand_ref.removeprefix("refs/heads/")],
                    what="delete consumed candidate branch")
            except Exception:  # noqa: BLE001
                _log.debug("candidate branch already gone", exc_info=True)
    return result


@dataclass
class PublishResult:
    """The outcome of a lease-protected remote publication (P5)."""

    published: bool = False
    dry_run: bool = False
    refused_reason: str = ""
    remote: str = ""
    remote_ref: str = ""
    expected_remote_oid: str = ""
    candidate_oid: str = ""

    def summary(self) -> str:
        if self.published:
            if self.dry_run:
                return (
                    f"DRY-RUN (would publish): {self.remote_ref} -> "
                    f"{self.candidate_oid[:8]} on {self.remote} "
                    f"(lease would hold against "
                    f"{self.expected_remote_oid[:8]})"
                )
            return (
                f"PUBLISHED: {self.remote_ref} -> {self.candidate_oid[:8]} "
                f"on {self.remote} (lease held against "
                f"{self.expected_remote_oid[:8]})"
            )
        return f"PUBLISH REFUSED: {self.refused_reason}"


def publish_candidate(
    repo: str | Path,
    *,
    state_path: str | Path | None = None,
    remote: str | None = None,
    approve: bool = False,
    dry_run: bool = False,
) -> PublishResult:
    """Publish a retained candidate to the remote with an EXPLICIT lease.

    ``git push --force-with-lease=<ref>:<expected_oid> <remote>
    <candidate_oid>:<ref>`` — the explicit expected-OID form only (the
    design: implicit leases are weakened by background fetches updating
    remote-tracking refs). The expectation is the REMOTE OID recorded at
    the candidate's snapshot; a remote that moved since breaks the lease
    and refuses — never forces. The policy consent gate applies (tier
    A, or --approve). Purely additive: nothing in rebase/promote ever
    calls this automatically (capybase stays local-first; publishing is
    the service operator's explicit act).
    """
    git = GitBackend(repo)
    result = PublishResult(dry_run=dry_run)

    if state_path is None:
        found = _latest_candidate_state(Path(repo))
        if found is None:
            result.refused_reason = (
                "no retained successful candidate — run "
                "`capybase rebase` (candidate mode) first")
            return result
        state_path = found
    try:
        state = json.loads(Path(state_path).read_text())
    except Exception as exc:  # noqa: BLE001
        result.refused_reason = f"state file unreadable: {exc}"
        return result
    if state.get("outcome") != "success":
        result.refused_reason = (
            f"candidate outcome is {state.get('outcome')!r} — nothing to publish")
        return result
    result.candidate_oid = state["candidate_oid"]
    result.remote_ref = state["source_ref"]
    result.expected_remote_oid = state.get("expected_remote_oid")

    _tier, _decision = _policy_tier_and_decision(state)
    if _tier_refuses_without_approval(_tier) and not approve:
        result.refused_reason = (
            f"acceptance policy is {_decision} (tier {_tier}) — publish "
            "with --approve after review (unknown is not pass)")
        return result

    if not result.expected_remote_oid:
        result.refused_reason = (
            "the candidate's snapshot recorded no expected remote OID "
            "(no remote-tracking ref at run time) — configure the remote "
            "and re-run the candidate, or the remote cannot be leased "
            "safely")
        return result
    result.remote = remote or state.get("remote") or "origin"
    # RR16-24: publishing to a DIFFERENT remote than the snapshot's —
    # the snapshotted OID belongs to the DEFAULT remote's tracking ref;
    # using it as the lease against another remote compares unrelated
    # histories (false refusal, or worse a lease that always passes).
    # Re-resolve from the TARGET remote's tracking ref.
    if remote and remote != (state.get("remote") or "origin"):
        _rr = git._run(
            ["rev-parse", "--verify", "--quiet",
             f"refs/remotes/{remote}/"
             f"{result.remote_ref.removeprefix('refs/heads/')}"],
            what="publish re-resolve remote-tracking oid")
        if _rr.ok:
            result.expected_remote_oid = _rr.stdout.strip()
        else:
            # RR23-20: no local tracking ref for the TARGET remote —
            # falling through kept the SNAPSHOT remote's OID as the
            # lease, comparing unrelated histories (probe pre-fix:
            # publishing to a never-fetched empty remote refused
            # with 'the remote moved since the snapshot' — a remote
            # that never had the branch). The lease cannot be
            # established safely: refuse, name the target, and say
            # what establishes it.
            _short = result.remote_ref.removeprefix("refs/heads/")
            result.refused_reason = (
                f"target remote {remote!r} has no local tracking ref "
                f"refs/remotes/{remote}/{_short} — fetch from "
                f"{remote!r} first to establish a safe explicit lease "
                "(the snapshot's OID belongs to another remote and "
                "must not lease this one)")
            return result

    # THE explicit-lease push. --force-with-lease=<ref>:<oid> refuses when
    # the remote ref is not exactly at the expected OID (it moved since
    # the snapshot) — the CAS analogue for remotes. Under the isolation
    # shape the candidate's objects live in the retained scratch: push
    # FROM THERE (the transfer reads the closure through the scratch's
    # alternates and sends everything the remote needs — the main ODB is
    # not involved until promote).
    push_timeout = 0 if git.timeout_seconds == 0 else max(git.timeout_seconds, 600)
    push_git = GitBackend(repo, timeout_seconds=push_timeout)
    push_dest: str = result.remote
    scratch = state.get("scratch_repo")
    if scratch:
        if not Path(scratch).is_dir():
            result.refused_reason = (
                f"the retained scratch repo is gone: {scratch} — "
                "re-run the candidate")
            return result
        u = git._run(["remote", "get-url", result.remote],
                     what="resolve remote url")
        if not u.ok:
            result.refused_reason = (
                f"cannot resolve remote {result.remote!r}: "
                f"{u.stderr.strip()[:200]}")
            return result
        push_git = GitBackend(scratch, timeout_seconds=push_timeout)
        push_dest = u.stdout.strip()
    args = [
        "push", f"--force-with-lease={result.remote_ref}:"
        f"{result.expected_remote_oid}",
    ]
    if dry_run:
        args.append("--dry-run")
    args += [
        push_dest,
        f"{result.candidate_oid}:{result.remote_ref}",
    ]
    res = push_git._run(args, what="publish lease push")
    if not res.ok:
        if res.returncode == -1 and "timed out" in (res.stderr or "").lower():
            result.refused_reason = (
                f"publish push timed out: {res.stderr.strip()[:200]}"
            )
        else:
            result.refused_reason = (
                f"lease push refused: {res.stderr.strip()[:200]} — the remote "
                f"moved since the snapshot (the lease held; never forced). "
                f"Fetch, re-run the candidate against the new remote tip."
            )
        return result
    result.published = True
    if not dry_run:
        try:
            state["published"] = {
                "at": time.strftime("%Y%m%d-%H%M%S"),
                "remote": result.remote,
                "dry_run": False,
            }
            _write_state(Path(state_path), state)
        except Exception:  # noqa: BLE001 — state update is advisory
            _log.debug("publish: state update failed", exc_info=True)
    return result
