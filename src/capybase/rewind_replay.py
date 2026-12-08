"""C-0A3 (S30-80): THE STOPPED-STATE CAPTURE — the fingerprint of a
rebase stopped in conflict, the substrate fact the series recovery and
the counterfactual probe read before they consider a rewind.

THE INVARIANTS ARE STRUCTURAL, never textual: the built prefix's tree
(the pre-focal content), the focal commit identity (REBASE_HEAD), the
unmerged STAGE BLOBS at the conflicted paths (git ls-files -u), and the
remaining sha-bearing todo entries — tree state, not exact marker text
that git versions may vary. THE WORKTREE SIGNATURE completes the
fingerprint for the class the index cannot see: rerere contamination (a
recorded resolution replacing the markers while the rebase still stops
and the stages read unchanged) — marker PRESENCE or a content digest,
never marker text. A stop with no unmerged entry is not a conflict stop,
and a repo that is not stopped captures None — never a fake fingerprint.

The rewind-and-replay round trip this module was named for — abort the
stop, re-drive it, compare the two captures, check the stages against
the case's texts — had no caller and is gone with its anchored hash.
"""

from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass

from capybase.lookahead import plumbing_env

def _git(repo, *args):
    # rerere OFF explicitly: a global config's recorded resolutions
    # would make a re-drive silently DIFFERENT from the original
    # stop — the
    # S30-80b probe: a populated rr-cache replaces the worktree's
    # markers with the recorded resolution while the rebase still
    # stops and the INDEX still shows the same unmerged stages.
    # The canonical runner (RF-870): stdin closed, the CAPYBASE_GIT_WALL
    # wall (a repo-local pre-rebase hook parked the re-drive forever),
    # replace-decode (the re-rebase prints the replayed subject — a
    # legacy commit's raw latin-1 byte crashed the re-drive AFTER an
    # abort had already discarded the caller's stop).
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
