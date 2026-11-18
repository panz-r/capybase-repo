"""C-0A3 (S30-80): THE REWIND/REPLAY ROUND-TRIP REGRESSION — the
substrate property the M13-B recovery loop depends on: a
SERIES_CONTEXT materialization's stopped state is a DETERMINISTIC
FUNCTION of the ancestry. Rewinding (the abort) and replaying
forward (the re-rebase over every clean prefix step) must arrive at
the IDENTICAL stop — or the recovery loop's rewind would be
unreproducible and its evidence meaningless.

THE INVARIANTS ARE STRUCTURAL, never textual: the built prefix head
(the pre-focal tree), the focal commit identity (REBASE_HEAD), and
the unmerged STAGE BLOBS at the conflicted paths (git ls-files -u)
— the plan's law: stage blobs and tree state, not exact marker
text that git versions may vary. THE WORKTREE SIGNATURE completes
the fingerprint for the class the index cannot see: rerere
contamination (a recorded resolution replacing the markers while
the rebase still stops and the stages read unchanged) — marker
PRESENCE or a content digest, never marker text.

THE STAGE-BLOB LAW: the stopped state's stages ARE the case's own
triple, as blobs — stage 1 (base) is case.base, stage 2 (ours, the
built side) is case.current, stage 3 (theirs, the pick) is
case.replayed. A DELETED side has NO stage entry (modify/delete) —
an absent role whose expected text is non-empty is a MISMATCH,
never a pass (the S30-78b law: empty text is a VALUE — deletion).
"""

from __future__ import annotations

import hashlib
import os
import subprocess
from dataclasses import dataclass

from capybase.lookahead import _git_bounded, plumbing_env

#: the unmerged-stage roles (git ls-files -u stage numbers)
STAGE_BASE = 1
STAGE_OURS = 2       # the built side (upstream + prefix applied)
STAGE_THEIRS = 3     # the pick (the focal topic commit)

_ROLE_NAMES = {STAGE_BASE: "base", STAGE_OURS: "ours",
               STAGE_THEIRS: "theirs"}


def _git(repo, *args):
    # rerere OFF explicitly: a global config's recorded resolutions
    # would make the re-drive silently DIFFERENT from the original
    # stop (the determinism this module exists to prove) — the
    # S30-80b probe: a populated rr-cache replaces the worktree's
    # markers with the recorded resolution while the rebase still
    # stops and the INDEX still shows the same unmerged stages.
    # The canonical runner (RF-870): stdin closed, the CAPYBASE_GIT_WALL
    # wall (a repo-local pre-rebase hook parked the re-drive forever),
    # replace-decode (the re-rebase prints the replayed subject — a
    # legacy commit's raw latin-1 byte crashed the round trip AFTER
    # its abort had already discarded the caller's stop).
    from capybase.git_backend import run_git
    return run_git(
        repo, "-c", "rerere.enabled=false",
        # RR18-03 followup: pinned identity — the pinned env cuts
        # the user's global config and a rebase cannot auto-detect
        # one; the replay machinery's committer identity is part
        # of its reproducibility contract.
        "-c", "user.email=capybase@rebase-agent",
        "-c", "user.name=capybase-rebase-agent", *args,
        env=plumbing_env())


def _git_bytes(repo, *args):
    """The bytes twin — paths must never pass a text decoder (a
    non-UTF-8 filename would crash it) and quotepath quoting would
    LIE about the path's identity (the S30-80b probe: a CJK
    conflict path compared unequal to itself and the stage law
    read vacuously). Same legs as _git (run_git_bytes)."""
    from capybase.git_backend import run_git_bytes
    return run_git_bytes(
        repo, "-c", "rerere.enabled=false",
        "-c", "user.email=capybase@rebase-agent",
        "-c", "user.name=capybase-rebase-agent", *args,
        env=plumbing_env())


def _rebase_merge_dir(repo, git_path_output: str) -> str:
    """Resolve ``--git-path rebase-merge`` output to a real directory.

    RR21-08: modern git answers ABSOLUTE in linked worktrees (the
    per-worktree dir under the common .git), and os.path.join's
    absolute-second-arg semantics made that work by accident; this
    resolver makes it a LAW. A RELATIVE answer names a path under
    the repo's git dir — for the main worktree that is
    ``<repo>/<rel>``; for a LINKED worktree (``.git`` a pointer
    FILE) it must be resolved against ``rev-parse --git-dir``, never
    naively joined under the worktree root (traversing the .git
    file raises NotADirectoryError, which the callers' OSError
    guards turned into a silent None)."""
    raw = git_path_output.strip()
    if os.path.isabs(raw):
        return raw
    if os.path.isfile(os.path.join(str(repo), ".git")):
        gd = _git(repo, "rev-parse", "--git-dir")
        if gd.returncode == 0 and gd.stdout.strip():
            return os.path.normpath(
                os.path.join(gd.stdout.strip(), "rebase-merge"))
    return os.path.join(str(repo), raw)


def hash_blob(text: str, repo=None) -> str:
    """The text's blob sha (git hash-object) — '' on failure,
    fail-closed.

    RR21-07: ``repo`` anchors the hash to the repository's OBJECT
    FORMAT — run ambiently (no -C), git hash-object uses whatever
    repository the process cwd sits in (or sha1 in no repo), so on a
    SHA-256 repository the stages carry 64-char hashes while the
    expected side computed a 40-char sha1 and EVERY stage comparison
    mismatched byte-for-byte-identical content."""
    cmd = ["git"]
    if repo is not None:
        cmd.extend(["-C", str(repo)])
    cmd.extend(["hash-object", "--stdin"])
    # RR25-15: encode with surrogateescape and speak BYTES to git —
    # text=True strict-encodes the input and a surrogateescaped
    # byte (a non-UTF-8 path or blob lifted through os.listdir /
    # a -z parse) crashed UnicodeEncodeError; the hash is over
    # BYTES anyway, and git answers in hex
    raw = text.encode("utf-8", "surrogateescape")
    # RR58-21: the session-kill law (bytes in/out; expiry reads as
    # a failed call).
    r = _git_bounded(cmd, cwd=".", env=plumbing_env(), input=raw)
    return (r.stdout.decode("utf-8", "replace").strip()
            if r.returncode == 0 else "")


@dataclass(frozen=True)
class StoppedState:
    """The STRUCTURAL fingerprint of a rebase stopped in conflict.
    The built-prefix component is the TREE oid, never the commit
    sha — a rebase re-stamps committer timestamps on every replay,
    so commit shas differ across identical replays (the S30-80
    real-corpus find: protobuf-0017's round trip 'differed' by a
    timestamp); the tree is the content-addressed invariant the
    plan names. THE WORKTREE SIGNATURE: for every unmerged path,
    the file's kind — markers-present | absent (the delete class)
    | bytes:<sha256> — a coarse, content-addressed digest that
    never reads marker TEXT but DISTINGUISHES a contaminated stop
    (rerere replacing the markers with a recorded resolution: the
    S30-80b probe's class, invisible to the index-only
    components)."""

    head_tree: str = ""        # the built prefix's TREE (pre-focal)
    rebase_head: str = ""      # the focal commit identity
    stages: tuple = ()         # ((path, stage, mode, blob), ...) sorted
    worktree: tuple = ()       # ((path, kind), ...) sorted, unmerged paths
    todo_picks: tuple = ()     # remaining sha-bearing todo entries


def _worktree_signature(repo, paths) -> tuple:
    """(path, kind) per unmerged path: "markers" | "absent" |
    "bytes:<sha256>" — presence-only for markers (never their
    text), a digest for everything else."""
    sig = []
    for raw_path in paths:
        on_disk = os.path.join(str(repo), raw_path)
        try:
            with open(on_disk, "rb") as fh:
                raw = fh.read()
        except OSError:
            sig.append((raw_path, "absent"))
            continue
        if b"<<<<<<<" in raw:
            sig.append((raw_path, "markers"))
        else:
            sig.append((raw_path,
                        "bytes:" + hashlib.sha256(raw).hexdigest()))
    return tuple(sorted(sig))


def capture_stopped_state(repo) -> "StoppedState | None":
    """The fingerprint, or None when the repo is not a rebase
    stopped in conflict (fail-closed: every component must resolve
    — the --verify + return-code discipline)."""
    rh = _git(repo, "rev-parse", "--verify", "REBASE_HEAD^{commit}")
    head = _git(repo, "rev-parse", "--verify", "HEAD^{tree}")
    if rh.returncode != 0 or head.returncode != 0:
        return None
    # ls-files -u -z, parsed as BYTES: -z disables quotepath
    # quoting (a CJK path must equal itself) and the raw path must
    # never pass a text decoder (a non-UTF-8 filename would crash)
    ls = _git_bytes(repo, "ls-files", "-u", "-z")
    if ls.returncode != 0:
        return None
    stages = []
    for entry in ls.stdout.split(b"\x00"):
        if not entry:
            continue
        meta, _, raw_path = entry.partition(b"\t")
        parts = meta.split()
        if len(parts) != 3:
            continue
        stages.append((
            raw_path.decode("utf-8", "surrogateescape"),
            int(parts[2]), parts[0].decode(),
            parts[1].decode()))
    # RR25-15: a stop with ZERO unmerged entries is not a conflict
    # stop — an interactive rebase paused at edit/break/exec has
    # REBASE_HEAD and a rebase-merge dir but no conflict; the
    # contract says None for anything not stopped IN CONFLICT
    if not stages:
        return None
    gm = _git(repo, "rev-parse", "--git-path", "rebase-merge")
    if gm.returncode != 0 or not gm.stdout.strip():
        return None
    # --git-path answers REPO-RELATIVE (or absolute when GIT_DIR
    # is); anchor it before the open, or the read lands in the
    # process cwd
    rm_dir = _rebase_merge_dir(repo, gm.stdout)
    picks = []
    try:
        # RR34-09: git writes pick lines carrying the subject's RAW
        # bytes — a Latin-1 é in an older project's subject raised
        # UnicodeDecodeError (a ValueError, not OSError) out of
        # capture_stopped_state, whose contract is "the fingerprint,
        # or None". The module's own _git_bytes posture: read bytes,
        # decode with errors="replace".
        todo = open(os.path.join(rm_dir, "git-rebase-todo"), "rb") \
            .read().decode("utf-8", "replace")
    except OSError:
        return None
    for ln in todo.splitlines():
        # RR25-15: git writes COMMENT lines into the todo (a
        # dropped `# pick ...`, the trailing help block) — a
        # comment's second token is hex-shaped and used to ride
        # into todo_picks as an active pick, so a stop with
        # comments "differed" from its own replay
        if ln.lstrip().startswith("#"):
            continue
        tok = ln.strip().split()
        # every sha-bearing todo entry (pick/reword/edit/squash/
        # fixup/drop — matched by the SECOND token's shape, not a
        # command whitelist that would go stale with git)
        if (len(tok) >= 2 and len(tok[1]) >= 7
                and all(c in "0123456789abcdefABCDEF"
                        for c in tok[1])):
            picks.append(tok[1])
    return StoppedState(
        head_tree=head.stdout.strip(),
        rebase_head=rh.stdout.strip(),
        stages=tuple(sorted(stages)),
        worktree=_worktree_signature(
            repo, sorted({p for (p, _, _, _) in stages})),
        todo_picks=tuple(picks))


@dataclass
class RoundTripResult:
    """One rewind/replay round-trip's outcome."""

    before: "StoppedState | None" = None
    after: "StoppedState | None" = None
    ok: bool = False
    reason: str = ""


def rewind_round_trip(repo) -> RoundTripResult:
    """THE C-0A3 REGRESSION OPERATION: on a repo stopped at the
    focal commit — capture the state, rewind (the abort), replay
    forward (the re-rebase over EVERY clean prefix step — the
    strongest form of the 1..N-step rewind: the whole prefix is
    re-crossed), capture again, compare structurally. Every
    non-reproduction is a NAMED refusal, never a silent
    discrepancy."""
    before = capture_stopped_state(repo)
    if before is None:
        return RoundTripResult(
            reason="the repo is not a rebase stopped in conflict")
    # RR16-18: capture the onto target BEFORE the abort — --abort
    # destroys .git/rebase-merge/, and the old code then replayed onto
    # a branch LITERALLY named "upstream" (fatal: invalid upstream on
    # every production repo whose target is main/master/dev/...). The
    # existing harness passed only because its materialized contexts
    # happened to name their target "upstream".
    onto = ""
    gm = _git(repo, "rev-parse", "--git-path", "rebase-merge")
    if gm.returncode == 0 and gm.stdout.strip():
        onto_path = os.path.join(
            _rebase_merge_dir(repo, gm.stdout), "onto")
        if os.path.exists(onto_path):
            onto = open(onto_path, encoding="utf-8").read().strip()
    # RR25-15: an unresolvable onto REFUSES BEFORE THE ABORT — the
    # old fallback rebased onto "HEAD", a vacuous self-rebase that
    # reported "resolved cleanly" AFTER destroying the caller's
    # stopped state for nothing
    if not onto:
        return RoundTripResult(
            before=before,
            reason=("the onto target could not be resolved — "
                    "refusing to rewind without a replay target"))
    if _git(repo, "rebase", "--abort").returncode != 0:
        return RoundTripResult(
            before=before,
            reason="the rewind (rebase --abort) failed")
    r = _git(repo, "rebase", onto)
    if r.returncode < 0:
        # the git wall (CAPYBASE_GIT_WALL) or a signal ended the
        # replay mid-flight — its half-built state is no verdict on
        # determinism ("did not stop in a conflict" / "DIFFERS" would
        # both mislabel it)
        return RoundTripResult(
            before=before,
            reason=(f"the replay (rebase) did not complete "
                    f"(rc {r.returncode}: {r.stderr.strip()[:80]})"))
    after = capture_stopped_state(repo)
    if r.returncode == 0:
        return RoundTripResult(
            before=before, after=after,
            reason=("the replay resolved cleanly — the conflict "
                    "did not reproduce"))
    if after is None:
        return RoundTripResult(
            before=before,
            reason="the replay did not stop in a conflict state")
    if before != after:
        return RoundTripResult(
            before=before, after=after,
            reason="the replayed stop DIFFERS from the original")
    return RoundTripResult(
        before=before, after=after, ok=True,
        reason="the round trip reproduced the stopped state")


@dataclass
class StageCheck:
    """The stage-blob law's verdict over the case's own triple."""

    path_unmerged: bool = False   # the anchored path has ANY stage
    matched: tuple = ()           # role names whose blob == the text
    mismatched: tuple = ()        # (role, expected_blob, actual_blob)
    absent: tuple = ()            # role names absent with EMPTY text
    #                                # (the delete class — consistent)


def check_expected_stages(repo, conflict_path: str,
                          base_text: str, current_text: str,
                          replayed_text: str) -> StageCheck:
    """THE STAGE-BLOB LAW at the anchored path: every PRESENT stage
    role's blob must equal the hash of its case text; an ABSENT
    role with non-empty text is a MISMATCH (expected content, no
    stage); an absent role with EMPTY text is the delete class
    (recorded, consistent). The check never reads marker text."""
    state = capture_stopped_state(repo)
    result = StageCheck()
    if state is None:
        return result
    at_path = {stage: blob for (path, stage, _, blob)
               in state.stages if path == conflict_path}
    if not at_path:
        return result
    result.path_unmerged = True
    expected = {STAGE_BASE: base_text,
                STAGE_OURS: current_text,
                STAGE_THEIRS: replayed_text}
    for role, text in expected.items():
        want = hash_blob(text, repo=repo)
        if role in at_path:
            if at_path[role] == want:
                result.matched = (*result.matched,
                                  _ROLE_NAMES[role])
            else:
                result.mismatched = (*result.mismatched,
                                     (_ROLE_NAMES[role], want,
                                      at_path[role]))
        elif text == "":
            result.absent = (*result.absent, _ROLE_NAMES[role])
        else:
            result.mismatched = (*result.mismatched,
                                 (_ROLE_NAMES[role], want, ""))
    return result
