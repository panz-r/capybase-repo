"""``capybase clean`` — remove every trace of unpromoted rebase state.

The rebase machinery's no-trace contract: promoted work lives on the
source branch as ordinary commits (via the expected-OID CAS), and
everything else is scaffolding this module removes:

- ``refs/heads/capybase/*`` — candidate, dryrun, and backup branches
  (the whole capybase branch namespace)
- ``refs/rebase-agent/<session>/*`` — internal recovery/step refs
- ``refs/capybase/anchors/<session>/*`` + ``refs/capybase/import/<session>``
  — the isolation run's protective and promotion-import refs
- linked worktrees OWNED by capybase — identified crash-proof by ANY of
  three signals (branch under ``refs/heads/capybase/*``, admin entry
  name, worktree path prefix), so a crash that deleted the branch or a
  reboot that wiped the temp dir still leaves a recognizable owner;
  stale registrations are pruned. Every signal counts only together
  with capybase's PLACEMENT: a user's linked worktree elsewhere is
  never removed, even when it checks out a capybase-named branch (the
  backup branches exist to be inspected)
- ``.rebase-agent/`` — audit bundles, sessions, journals, prompts,
  file snapshots (gitignored, but a trace nonetheless); this also
  holds the retained isolation scratch repos with every speculative
  object of their runs

The OBJECT STORE is never touched: no ``git reflog expire``, no
``git gc``. Deleting capybase's branches and worktrees already unpins
its objects (branch deletion removes the branch's reflog; worktree
removal removes the worktree's), so they become ordinary unreachable
objects that git's own maintenance reclaims after its normal grace
period. A global expire+gc pair here used to destroy the user's
reflog-protected recovery data (pre-amend/pre-reset commits) and race
concurrent writers; the safety trade is temporary growth, removed
entirely by the session-ODB isolation (the ODB-isolation arc).

Safety:
- An in-progress operation in the MAIN repo: if it is a rebase that
  capybase's own records attribute to a crashed run (an unfinished
  session journal + that session's recovery refs + journal activity
  contemporaneous with the rebase state), clean ABORTS it itself —
  the operator cannot be expected to resume or even identify a rebase
  they never started. Otherwise (a rebase with no capybase attribution,
  or any merge/cherry-pick/revert/bisect) clean refuses: that state
  may be the user's own resumable work.
- Only capybase's own namespaces are touched (``delete_ref``'s rail);
  the object store is left to git entirely.
- The MAIN worktree is never removed; a user branch checked out there
  is left alone even if it somehow carries a capybase name.
- ``--dry-run`` lists everything and mutates nothing.
"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from capybase.git_backend import GitBackend, run_git_bytes
from capybase.runlock import live_lock

#: The on-disk state root (gitignored: audit bundles, sessions, journals).
STATE_DIR = ".rebase-agent"


def _dir_size(path: Path) -> int:
    total = 0
    for p in path.rglob("*"):
        try:
            if p.is_file():
                total += p.stat().st_size
        except OSError:  # pragma: no cover - racing deletes
            pass
    return total


#: Worktree ownership signals. Every worktree capybase creates carries
#: the prefix in three places: the admin entry name
#: (``.git/worktrees/<name>``), the on-disk path (an mkdtemp prefix),
#: and the checked-out branch. A crash can delete any ONE (partial
#: escalation cleanup removes the branch; a reboot wipes the temp dir;
#: the admin entry always survives) — matching on ANY signal is what
#: makes crashed-run cleanup safe and complete. EVERY signal (branch,
#: admin entry, path) counts only together with capybase's PLACEMENT
#: (:func:`_under_capybase_root`, RR37-01): a user's linked worktree
#: outside those roots is never owned, capybase-named branch included.
OWNED_ADMIN_PREFIXES = (
    "capybase-candidate-",
    "capybase-dryrun-",
    "capybase-futureprobe-",
    "capybase-causal-",
    "capybase-lookahead-",
)


def _git_common_dir(repo: Path) -> Path | None:
    """The COMMON git dir via ``rev-parse --git-common-dir``, resolved;
    None when git cannot say (callers fall back to ``repo/.git``).

    RR18-35's law: in a LINKED worktree ``.git`` is a pointer FILE and
    the hand-rolled parse of it is the path the house already rejected
    — RR37-01 leg (b): the parse never resolved, so a RELATIVE gitdir
    pointer (``worktree.useRelativePaths``) named a main root relative
    to the process cwd and the admin scan saw nothing.
    """
    try:
        r = run_git_bytes(repo, "rev-parse", "--git-common-dir",
                          timeout=30)
    except OSError:
        return None
    # RR44-10 (RF-881's round-trip form): path-valued git output is
    # decoded with os.fsdecode-on-bytes, NEVER errors="replace" — the
    # replace-mangling mapped the linked worktree's real path to
    # U+FFFD soup, is_dir() failed, and the audit listed the REAL main
    # worktree as an owned worktree to remove (RR43-36 traded the
    # crash for a wrong inventory; os.fsdecode round-trips the bytes).
    rel = (os.fsdecode(r.stdout).strip()
           if r.returncode == 0 else "")
    if not rel:
        return None
    gd = Path(rel) if Path(rel).is_absolute() else repo / rel
    return gd.resolve() if gd.is_dir() else None


def _under_capybase_root(wt_path: str, main: Path, repo: Path) -> bool:
    """True when ``wt_path`` lies where capybase PLACES worktrees.

    Four roots: the main tree's state dir and the invoking tree's
    (the futureprobe and speculation roots live under
    ``<repo_root>/.rebase-agent`` — a linked-worktree run's trees hang
    off that tree, not main; a crash leftover is swept with the
    session), the tempdir (the PRE-S29-200 placement, and direct
    probe callers without a root), and the eval worktree root
    (``worktree_root`` — the configured or default placement, where
    worktrees are placed today). Segment-exact and symlink-resolved
    (``Path.is_relative_to``): a ``/tmpfoo`` sibling of ``/tmp`` is
    not under it.
    """
    try:
        from capybase.process_hygiene import worktree_root
        p = Path(wt_path).resolve()
        tmp = Path(tempfile.gettempdir()).resolve()
        wt_root = Path(worktree_root()).resolve()
    except (OSError, RuntimeError):
        return False
    return (p.is_relative_to(main / STATE_DIR)
            or p.is_relative_to(repo / STATE_DIR)
            or p.parent == tmp
            or p.parent == wt_root)


@dataclass
class CleanReport:
    """What ``capybase clean`` found / removed."""
    dry_run: bool = False
    refused: str = ""            # non-empty ⇒ refused (e.g. op in progress)
    candidate_branches: list[str] = field(default_factory=list)
    dryrun_branches: list[str] = field(default_factory=list)
    backup_branches: list[str] = field(default_factory=list)
    recovery_refs: list[str] = field(default_factory=list)
    worktrees: list[str] = field(default_factory=list)
    state_dir_bytes: int = 0
    state_dir_removed: bool = False
    #: non-empty when clean aborted a crashed capybase in-place rebase
    #: (the session id whose records attributed it).
    aborted_session: str = ""
    git_size_before: int = 0
    git_size_after: int = 0

    def summary(self) -> str:
        if self.refused:
            return f"CLEAN REFUSED: {self.refused}"
        mode = "DRY-RUN — nothing removed" if self.dry_run else "removed"
        lines = [
            f"capybase clean ({mode})",
        ]
        if self.aborted_session:
            lines.insert(1, f"  aborted crashed rebase (session "
                            f"{self.aborted_session[:8]}) — restored the "
                            "pre-rebase HEAD")
        lines += [
            f"  candidate branches : {len(self.candidate_branches)}",
            f"  dryrun branches    : {len(self.dryrun_branches)}",
            f"  backup branches    : {len(self.backup_branches)}",
            f"  recovery refs      : {len(self.recovery_refs)}",
            f"  linked worktrees   : {len(self.worktrees)}",
            f"  {STATE_DIR}/          : "
            + (f"{self.state_dir_bytes} bytes" if self.state_dir_bytes
               else "absent"),
        ]
        if not self.dry_run:
            lines.append(
                f"  object store       : {self.git_size_before} → "
                f"{self.git_size_after} bytes"
                + (" (reclaimed)" if self.git_size_after < self.git_size_before
                   else " (unchanged)"))
            lines.append(
                "  (clean never expires reflogs or runs gc — unreachable "
                "capybase objects age out under git's own maintenance)")
        for b in self.candidate_branches:
            lines.append(f"    - {b}")
        for b in self.dryrun_branches:
            lines.append(f"    - {b}")
        for b in self.backup_branches:
            lines.append(f"    - {b}")
        return "\n".join(lines)


def _owned_worktrees(git: GitBackend, repo: Path) -> list[str]:
    """Linked worktrees (paths) owned by capybase — crash-proof.

    Ownership = ANY of: the checked-out branch is under
    ``refs/heads/capybase/*``, the admin entry name
    (``.git/worktrees/<name>``) carries a capybase prefix, or the
    worktree path carries one — each signal counted only where capybase
    PLACES trees (:func:`_under_capybase_root`), so a user's linked
    worktree elsewhere never qualifies, capybase-named branch included.
    The admin entries are enumerated
    directly (each contains a ``gitdir`` file naming the worktree path)
    because ``worktree list`` hides branchless leftovers a crash can
    leave behind. The MAIN worktree (the repo root itself) is never
    included.
    """
    repo = Path(repo).resolve()
    # RR20-08: in a LINKED worktree ``.git`` is a FILE ("gitdir:
    # <main>/.git/worktrees/<name>"), not a directory — repo/.git/
    # worktrees does not exist there and the admin scan (and the
    # main-worktree identity both signals lean on) silently saw
    # nothing. Resolve the COMMON git dir (RR37-01: via rev-parse, the
    # file's other seats' law — not a hand parse of the pointer). The
    # INVOKING worktree keeps main's old immunity in BOTH signals —
    # cleanup never removes the tree it is running from.
    common = _git_common_dir(repo)
    main = common.parent if common is not None else repo
    admins_dir = (common or repo / ".git") / "worktrees"
    owned: set[str] = set()

    def _is_owned(wt_path: str, branch: str, admin_name: str) -> bool:
        # EVERY signal owns a tree only where capybase PLACES trees.
        # s27-86 + RR37-01: a capybase-shaped NAME — the admin entry, or
        # a path segment (s27-85: at a segment boundary) — owns a tree
        # only there. The name alone force-removed a user checkout at
        # /home/x/capybase-candidate-experiment, the very path both laws
        # name as protected, and the old tempdir test was a string
        # prefix (/tmpfoo passed).
        # The BRANCH signal is fenced the same way: the backup branches
        # are recorded to be inspected, and a user who checks one out in
        # their own linked worktree must not lose that tree — and any
        # uncommitted work in it — to clean's double-force removal. A
        # capybase-placed tree always satisfies the fence, so crash
        # cleanup loses nothing.
        placed = _under_capybase_root(wt_path, main, repo)
        if branch.startswith("refs/heads/capybase/"):
            return placed
        normalized = wt_path.replace("\\", "/") + "/"
        named = (admin_name.startswith(OWNED_ADMIN_PREFIXES)
                 or any(f"/{p}" in normalized for p in OWNED_ADMIN_PREFIXES))
        return named and placed

    # Signal 1: live branches via worktree list.
    out = git._run_ok(["worktree", "list", "--porcelain"],
                      what="list worktrees")
    current: dict[str, str] = {}

    def _flush(cur: dict[str, str]) -> None:
        wt = cur.get("worktree", "")
        if not wt or Path(wt).resolve() in (main, repo):
            return
        if _is_owned(wt, cur.get("branch", ""), Path(wt).name):
            owned.add(str(Path(wt).resolve()))

    for line in out.splitlines():
        if not line.strip():
            _flush(current)
            current = {}
            continue
        key, _, value = line.partition(" ")
        current[key] = value
    _flush(current)

    # Signal 2: admin entries (survive branch deletion and reboots; the
    # gitdir file names the worktree path even when list shows nothing).
    if admins_dir.is_dir():
        for admin in admins_dir.iterdir():
            if not admin.is_dir():
                continue
            gitdir_file = admin / "gitdir"
            try:
                # RR44-10 (RF-881's round-trip form): read BYTES and
                # os.fsdecode — a non-UTF-8 worktree path raised
                # UnicodeDecodeError past this belt (``except OSError``
                # alone does not catch it — it's a ValueError), crashing
                # the recovery tool from the main worktree.
                wt_path = os.fsdecode(
                    gitdir_file.read_bytes()).strip()
            except (OSError, UnicodeError):
                continue
            if not wt_path:
                continue
            # gitdir holds the worktree's .git FILE path — strip it. A
            # RELATIVE one (worktree.useRelativePaths) is relative to the
            # admin entry, never to the process cwd (RR37-01 leg b).
            wt = str((admin / wt_path).parent.resolve())
            if Path(wt) in (main, repo):
                continue
            if _is_owned(wt, "", admin.name):
                owned.add(wt)
    return sorted(owned)


#: Session-journal events that close a session. A journal whose LAST
#: event is neither is a crashed run (the diag flights end mid-stream
#: exactly like this — e.g. on ``side_collapse_adjudicated``).
_TERMINAL_SESSION_EVENTS = ("session_completed", "escalated")


def _unfinished_capybase_session(repo: Path) -> tuple[str, float] | None:
    """The newest session whose journal has no terminal event (a crash).

    Returns ``(session_id, journal_mtime)`` or None. A clean/escalated
    session is not a crash candidate — its leftover state is ordinary
    cleanable scaffolding, not an attribution for an in-progress rebase.
    """
    sessions = repo / STATE_DIR / "sessions"
    if not sessions.is_dir():
        return None
    best: tuple[str, float] | None = None
    for d in sessions.iterdir():
        j = d / "journal.jsonl"
        if not j.is_file():
            continue
        try:
            # RR37-24: the PHYSICAL axis — a payload string carrying
            # U+2028 is legal JSON and splitlines() tore the event's
            # line into fragments whose last misread as the journal's
            # last event
            lines = [ln for ln in j.read_text(
                encoding="utf-8", errors="replace").split("\n") if ln.strip()]
        except OSError:
            continue
        if not lines:
            continue
        try:
            rec = json.loads(lines[-1])
        except json.JSONDecodeError:
            rec = None
        # RR37-01 leg (c): a valid-JSON NON-object last line (null, 42)
        # is no terminal event — not an AttributeError out of clean
        # (RR24-02's non-dict skip at memory/store.py is the sibling)
        last = rec.get("event_type", "") if isinstance(rec, dict) else ""
        if last in _TERMINAL_SESSION_EVENTS:
            continue
        # RR39-49's law at its sibling seat (the review pass): a
        # journal vanishing between is_file() and stat() must fold
        # the entry, never crash the clean scan (the journal read
        # three lines up is already guarded).
        try:
            mtime = j.stat().st_mtime
        except OSError:
            continue
        if best is None or mtime > best[1]:
            best = (d.name, mtime)
    return best


def _try_abort_capybase_rebase(git: GitBackend, repo: Path) -> str:
    """Abort a main-repo rebase IF capybase's records attribute it.

    Attribution requires ALL of: an unfinished session journal (a
    crash), that session's recovery refs, and journal activity
    contemporaneous with the rebase state (the user's own rebase started
    after a stale crashed session lingers fails this). Returns the
    session id, or "" when not attributable — the caller refuses.
    """
    unfinished = _unfinished_capybase_session(repo)
    if unfinished is None:
        return ""
    session_id, journal_mtime = unfinished
    if not git.resolve_ref(f"refs/rebase-agent/{session_id}/start"):
        return ""
    # Contemporaneity: the rebase state dir must not be newer than the
    # journal by more than the slack window (both are written during the
    # same run; a user rebase started later leaves the journal far older).
    # RR18-35: resolve the state dirs via rev-parse --git-path — in a
    # LINKED WORKTREE `.git` is a pointer FILE, so repo/.git/rebase-merge
    # never existed, both .exists() checks read False, and every
    # attributable worktree rebase silently declined (the caller then
    # refused: "a rebase is already in progress"). The s27-85 law; the
    # hand-rolled .git-file parse is the path the house already rejected.
    state_dir: Path | None = None
    for name in ("rebase-merge", "rebase-apply"):
        r = run_git_bytes(repo, "rev-parse", "--git-path", name,
                          timeout=30)
        # RR45-10 (RF-881's round-trip form — the family's THIRD seat;
        # RR44-10 fixed the two with teeth): path-valued output is
        # fsdecoded on BYTES, never replace-mangled — the mangled rel
        # never .exists() and a hostile-path repo mid-rebase could
        # never be auto-attributed/aborted (conservative refusal; the
        # family annotation claimed more than landed).
        rel = (os.fsdecode(r.stdout).strip()
               if r.returncode == 0 else "")
        if not rel:
            continue
        p = Path(rel) if Path(rel).is_absolute() else repo / rel
        if p.exists():
            state_dir = p
            break
    if state_dir is None:
        return ""
    try:
        state_mtime = state_dir.stat().st_mtime
    except OSError:
        return ""
    # Contemporaneity: refuse if the rebase state dir is newer than the
    # unfinished journal by more than a brief flush slack (30s) — a user
    # rebase started after a prior capybase crash must never be aborted.
    if state_mtime > journal_mtime + 30:
        return ""
    cmd = ABORT_COMMANDS["rebase"]
    r = run_git_bytes(repo, *cmd, timeout=120)
    if r.returncode != 0 or git.operation_in_progress():
        return ""
    return session_id


#: The git abort command per in-progress operation label — the ONE
#: table. Used by the attribution-based abort (rebase-only, by the
#: table's own rebase entry), by the explicit --abort-in-progress
#: escape hatch (the operator asserts the state is disposable) and by
#: the preflight's "finish or abort it first" hint (abort_hint), so
#: the three cannot drift: bisect has no --abort, its exit is
#: `git bisect reset`.
ABORT_COMMANDS = {
    "rebase": ["rebase", "--abort"],
    "merge": ["merge", "--abort"],
    "cherry-pick": ["cherry-pick", "--abort"],
    "revert": ["revert", "--abort"],
    "bisect": ["bisect", "reset"],
}


def abort_hint(op: str) -> str:
    """The human spelling of an in-progress operation's abort command
    (the preflight's refusal detail names it verbatim)."""
    return "`git " + " ".join(ABORT_COMMANDS.get(op, [op, "--abort"])) + "`"


def clean_capybase_state(
    repo: str | Path, *, dry_run: bool = False,
    abort_in_progress: bool = False,
) -> CleanReport:
    """Remove all unpromoted capybase state; return what happened.

    See the module docstring for the inventory and the safety contract.
    ``abort_in_progress`` is the operator's assertion that an in-progress
    git operation is disposable residue (un-attributable crash state, or
    a copied directory whose sentinels came along for the ride) — clean
    then aborts whatever git reports before cleaning. Never raises on
    missing state (an already-clean repo is a no-op report); git
    failures propagate as :class:`GitError`.
    """
    repo = Path(repo).resolve()
    git = GitBackend(repo, check_git=True)
    report = CleanReport(dry_run=dry_run)

    def _live_run_reason() -> "str | None":
        """Why a live capybase run blocks cleaning, or None.

        THIS repo and every linked worktree sharing the common git dir
        are checked: clean deletes shared refs, branches and worktrees,
        so an active run in any sibling worktree must block it. The
        worktree list is taken afresh on every call - a worktree created
        since the last call is checked too."""
        roots: list[Path] = [repo]
        try:
            wt_list = run_git_bytes(
                repo, "worktree", "list", "--porcelain", timeout=30)
            if wt_list.returncode == 0:
                for line in os.fsdecode(wt_list.stdout).splitlines():
                    if line.startswith("worktree "):
                        wt_p = Path(line[len("worktree "):].strip()).resolve()
                        if wt_p not in roots:
                            roots.append(wt_p)
        except OSError:
            pass
        for check_root in roots:
            live = live_lock(check_root)
            if live:
                return (f"an active capybase run (pid {live['pid']}) holds "
                        f"{check_root} — stop it before cleaning")
        return None

    # Liveness first.
    reason = _live_run_reason()
    if reason:
        report.refused = reason
        return report

    op = git.operation_in_progress()
    if op:
        # A crashed IN-PLACE capybase run leaves the main repo mid-rebase
        # with sentinels the operator cannot reason about — they never
        # started it and don't know the session. When capybase's own
        # records attribute the rebase, abort it HERE and keep cleaning.
        if op == "rebase" and not dry_run:
            session = _try_abort_capybase_rebase(git, repo)
            if session:
                report.aborted_session = session
                op = None
        if op and abort_in_progress and not dry_run:
            cmd = ABORT_COMMANDS.get(op)
            if cmd:
                r = run_git_bytes(repo, *cmd, timeout=120)
                if r.returncode == 0 and not git.operation_in_progress():
                    report.aborted_session = (
                        report.aborted_session or f"--abort-in-progress ({op})")
                    op = None
        if op:
            hint = ("; a rebase capybase's records attribute is aborted "
                    "automatically; otherwise pass --abort-in-progress to "
                    "assert the state is disposable"
                    if op == "rebase" else
                    "; pass --abort-in-progress to assert the state is "
                    "disposable")
            report.refused = (
                f"a git {op} is in progress — finish or abort it before "
                f"cleaning{hint}")
            return report

    # RR26-29: resolve the COMMON git dir via rev-parse — in a LINKED
    # worktree repo/.git is a pointer FILE, so _dir_size read 0 and the
    # reflog path below never existed (session reflogs leaked in the
    # common store). RR18-35's law: the hand-rolled .git-file parse is
    # the path the house already rejected. A hung or missing git falls
    # back to repo/.git — resolution is best-effort, never fatal here.
    git_dir = _git_common_dir(repo) or repo / ".git"
    report.git_size_before = _dir_size(git_dir)

    # Inventory: the WHOLE capybase branch namespace (candidate, dryrun,
    # backup — a crashed run can leave any of them). RR26-29: the
    # pattern carries a TRAILING SLASH and the names filter to the
    # namespace — for-each-ref's prefix match swept a user's LITERAL
    # 'capybase' branch into the candidates, delete_ref's namespace
    # rail then refused it, and the crash orphaned every later cleanup
    # step (recovery refs, worktrees, state dirs).
    all_cb = git._run_ok(
        ["for-each-ref", "--format=%(refname:short)",
         "refs/heads/capybase/"],
        what="list capybase branches")
    for b in (x for x in all_cb.splitlines() if x.strip()):
        if b.startswith("capybase/dryrun/"):
            report.dryrun_branches.append(b)
        elif b.startswith("capybase/backup/"):
            report.backup_branches.append(b)
        elif b.startswith("capybase/"):  # candidate (and anything
            # future under capybase/); the literal 'capybase' branch
            # is a USER branch — never ours to sweep
            report.candidate_branches.append(b)
    rec = git._run_ok(
        ["for-each-ref", "--format=%(refname)", "refs/rebase-agent",
         "refs/capybase/anchors", "refs/capybase/import"],
        what="list recovery refs")
    report.recovery_refs = [r for r in rec.splitlines() if r.strip()]
    report.worktrees = _owned_worktrees(git, repo)
    state_dir = repo / STATE_DIR
    report.state_dir_bytes = _dir_size(state_dir) if state_dir.exists() else 0

    if dry_run:
        return report

    # Liveness again, right before anything is removed. The scan above is
    # up to two 120 s aborts and an inventory behind us now; a run that
    # started in between (a keeper relaunching after a kill is one way)
    # had its worktree force-removed and its state directory deleted
    # under it.
    reason = _live_run_reason()
    if reason:
        report.refused = reason
        return report

    # Worktrees first (git refuses -D on a branch checked out live).
    # Double-force survives a lock a crashed run may have left.
    for wt in report.worktrees:
        if Path(wt).exists():
            git._run_ok(["worktree", "remove", "--force", "--force", wt],
                        what=f"remove worktree {wt}")
    git.prune_worktrees()

    # Branches + recovery refs (delete_ref's namespace rail is the guard;
    # refs/capybase/{anchors,import} are the session-ODB namespaces).
    for short in (report.candidate_branches + report.dryrun_branches
                  + report.backup_branches):
        git.delete_ref(short)
    for ref in report.recovery_refs:
        git.delete_ref(ref)

    # Session-ODB anchor reflogs: only repos configured with
    # core.logAllRefUpdates=always create them. Delete capybase's OWN
    # reflog tree by exact path — never a global expiry.
    # RR26-29: under the COMMON git dir (the linked-worktree leak)
    capy_logs = git_dir / "logs" / "refs" / "capybase"
    if capy_logs.is_dir():
        shutil.rmtree(capy_logs, ignore_errors=True)

    # On-disk state root.
    if state_dir.exists():
        shutil.rmtree(state_dir, ignore_errors=True)
        report.state_dir_removed = not state_dir.exists()
    # Re-prune after removing .rebase-agent/ so any detached session worktree
    # under .rebase-agent/sessions/<sid>/wt has its .git/worktrees/ entry cleared.
    git.prune_worktrees()

    # Remove the exact .rebase-agent/ line capybase added to <common>/info/exclude.
    try:
        exclude_path = git_dir / "info" / "exclude"
        if exclude_path.is_file():
            orig_lines = exclude_path.read_text(
                encoding="utf-8", errors="replace").splitlines(keepends=True)
            kept_lines = [
                ln for ln in orig_lines if ln.strip() != ".rebase-agent/"
            ]
            if len(kept_lines) != len(orig_lines):
                # the file is the user's own: the take-back is the
                # artifact-write law's, so a write that fails leaves
                # the rules that stood there standing
                from capybase.atomic_io import atomic_write_bytes
                atomic_write_bytes(
                    exclude_path, "".join(kept_lines).encode("utf-8"))
    except OSError:
        pass

    # The object store is NEVER touched: no reflog expiry, no gc. The
    # deleted branches/worktrees already unpinned capybase's objects,
    # so they are ordinary unreachable objects for git's own
    # maintenance (see the module docstring for the safety contract).
    report.git_size_after = _dir_size(git_dir)
    return report


__all__ = ["clean_capybase_state", "CleanReport", "STATE_DIR"]
