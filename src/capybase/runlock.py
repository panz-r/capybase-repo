"""Run liveness lock — "is a capybase run alive on THIS repo right now?"

Git's in-progress sentinels say an operation is unfinished but nothing
about WHO started it or whether anything is still alive to finish it
(OOM kill, crash, reboot — or the repo dir was copied while the original
run continues elsewhere). Journals and recovery refs are attributable
only when the crash left them coherent.

The lock is written at the start of every mutating run and removed on
normal teardown; a crashed run's lock stays but reads as DEAD. Liveness
requires ALL of:

- the pid is alive,
- the process start time matches (pid reuse after a reboot can't fool it),
- the repo path recorded in the lock is THIS repo — a copied directory
  inherits the ORIGINAL's lock; the live process belongs to the original,
  not to the copy, so the copy is cleanable.

Pure stdlib, Linux-first: the authoritative start time is
``/proc/<pid>/stat`` field 22; without /proc the check degrades to a
bare pid-alive test (weaker, still useful).
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

LOCK_NAME = "run.lock"

#: RR18-45: without /proc the start-time identity check is
#: unavailable and liveness degrades to bare pid-alive — a crashed
#: run whose pid was recycled by any daemon then refuses FOREVER.
#: A lock older than this bound reads as stale (no healthy capybase
#: run holds the lock for a day; the alternative — refusing until
#: a human deletes the file — is the failure this bounds).
_STALE_NO_PROC_LOCK_SECONDS = 86400


def lock_path(repo: str | Path) -> Path:
    return Path(repo) / ".rebase-agent" / LOCK_NAME


def _start_time(pid: int) -> str | None:
    """The process's start time (clock ticks) from /proc, or None."""
    try:
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
    except OSError:
        return None
    # field 22, but comm (field 2) may contain spaces — parse after ')'
    tail = stat.rpartition(")")[2].split()
    try:
        return tail[19]  # 22nd field minus the first two already consumed
    except IndexError:
        return None


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True  # exists, owned by someone else


def write_lock(repo: str | Path) -> None:
    """Record this process as the live run for ``repo`` (best-effort).

    Overwrites a stale lock — a dead run's lock must not block the next.
    """
    p = lock_path(repo)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        # RR16-53: write-then-rename — a direct write_text truncates
        # and fills non-atomically, and a concurrent live_lock reader
        # catching the partial JSON (JSONDecodeError -> None) would
        # see NO live run and both processes would enter the same
        # worktree. The rename is atomic; a leftover tmp on a crash
        # is inert (live_lock reads only the real path).
        data = json.dumps({
            "pid": os.getpid(),
            "start_time": _start_time(os.getpid()),
            "created_at": time.time(),
            "repo": str(Path(repo).resolve()),
        })
        tmp = p.with_suffix(f".tmp.{os.getpid()}")
        tmp.write_text(data, encoding="utf-8")
        tmp.replace(p)
    except OSError:
        pass  # locking is advisory; a run without a lock is still correct


def clear_lock(repo: str | Path) -> None:
    """Remove the lock on normal teardown (best-effort)."""
    try:
        lock_path(repo).unlink(missing_ok=True)
    except OSError:
        pass


def live_lock(repo: str | Path) -> dict | None:
    """The lock record if a run is LIVE for THIS repo, else None.

    A missing lock, a dead pid, a start-time mismatch (post-reboot pid
    reuse), or a lock whose recorded repo is a DIFFERENT path (the
    copied-directory case) all read as not-live.
    """
    p = lock_path(repo)
    try:
        record = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    # RR38-14: a valid-JSON NON-OBJECT (`[]`, `3`, `"x"`) parses — the
    # JSONDecodeError arm never fires — and detonated record.get at
    # the liveness beacon every mutating command reads first; the
    # file's own tolerance law reads it as not-live.
    if not isinstance(record, dict):
        return None
    pid = record.get("pid")
    if not isinstance(pid, int) or not _pid_alive(pid):
        return None
    recorded_start = record.get("start_time")
    if recorded_start is not None:
        actual = _start_time(pid)
        if actual is None or str(actual) != str(recorded_start):
            return None  # pid reused by another process
    else:
        # RR18-45: the no-/proc degradation — the start-time identity
        # is unknown, so a recycled pid is indistinguishable from the
        # owner. Bound the refusal: a lock older than the staleness
        # window reads as dead (a fresh lock still holds — a run that
        # JUST started on a no-proc system owns the repo).
        created = record.get("created_at")
        # RR23-04: an UNPROVABLE timestamp (missing, truncated,
        # non-numeric — legacy or foreign tooling) cannot bound the
        # refusal either: the old check silently SKIPPED on a bad
        # created_at and the lock read alive FOREVER (a recycled pid
        # certifying a dead run — the permanent CI deadlock). The
        # honest verdict for an unprovable lock is DEAD.
        if not isinstance(created, (int, float)):
            return None
        if time.time() - created > _STALE_NO_PROC_LOCK_SECONDS:
            return None
    if record.get("repo") != str(Path(repo).resolve()):
        return None  # the lock belongs to a different directory (a copy)
    return record


#: RR16-53: per-repo re-entrancy depth — only the outermOST
#: run_lock_guard exit may clear the lock.
_HELD: dict[str, int] = {}


def _acquire_lock_file(repo: str | Path) -> bool:
    """Atomically create-or-fail the lock file (RR20-11).

    The old check-then-write (``live_lock`` then ``write_lock``'s
    unconditional rename) left a TOCTOU window: two simultaneous
    entrants both saw no live lock and the second ``replace()``
    clobbered the first — both held the "exclusive" guard. Here the
    fully-written tmp is ``os.link``\\ ed into place; link fails with
    FileExistsError when anyone got there first. A lock that DOES
    exist but names a dead process is the stale case ``write_lock``
    documents — evicted (unlinked) and retried once. Losers re-read
    ``live_lock`` so a just-created LIVE winner still refuses.
    Best-effort parity with ``write_lock`` on OSError.
    """
    p = lock_path(repo)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        data = json.dumps({
            "pid": os.getpid(),
            "start_time": _start_time(os.getpid()),
            "created_at": time.time(),
            "repo": str(Path(repo).resolve()),
        })
        # RR23-03: O_CREAT|O_EXCL create-or-fail replaces the tmp+
        # os.link protocol — link is unsupported on NFS/FAT32/9p/
        # virtiofs container mounts (ENOTSUP/EPERM), and that error
        # escaped to the outer best-effort `return True`: the lock
        # was GRANTED with no lock file on disk, and two concurrent
        # runs both held the "exclusive" guard. O_EXCL is the
        # POSIX-atomic create-everywhere form. The blueprint's
        # write+replace fallback REJECTED — replace() overwrites,
        # reintroducing the RR20-11 TOCTOU clobber; a create that
        # fails for a NON-existence reason DECLINES the run instead.
        for _ in range(2):
            try:
                fd = os.open(p, os.O_CREAT | os.O_EXCL | os.O_WRONLY,
                             0o644)
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    f.write(data)
                return True
            except FileExistsError:
                if live_lock(repo) is not None:
                    return False  # a live run won the race
                # RR33-29: distinguish PROVABLY stale (parseable and
                # not live — live_lock's own verdict above — evict)
                # from a MID-WRITE lock (unparseable, non-empty,
                # young — the winner may still be writing; evicting
                # it let two concurrent runs mutate one worktree
                # under a lock that reported success to both). An
                # unparseable lock evicts only when EMPTY and older
                # than a grace window (a crashed pre-write create).
                try:
                    json.loads(p.read_text(encoding="utf-8"))
                    _parseable = True
                except (OSError, json.JSONDecodeError):
                    _parseable = False
                if not _parseable:
                    try:
                        _st = p.stat()
                    except OSError:
                        return False
                    if _st.st_size > 0 or (time.time() - _st.st_mtime) < 5.0:
                        return False
                try:
                    p.unlink()    # stale — evict, retry once
                except OSError:
                    return False
            except OSError:
                return False  # creation refused (mount/permission) —
                #               # never claim a lock that is not on disk
        return False
    except OSError:
        # the best-effort contract: a lock directory that cannot
        # exist cannot exclude anyone — proceed (write_lock parity).
        # (This arm now covers only the PREPARE steps above — mkdir,
        # the payload build — never the atomic create itself.)
        return True


class run_lock_guard:
    """Context manager: hold the run lock for ``repo`` across a run.

    Crash-safe by design — the lock surviving is fine; ``live_lock``
    only reports runs whose process is actually alive.
    """

    def __init__(self, repo: str | Path) -> None:
        self.repo = repo

    def __enter__(self) -> "run_lock_guard":
        # s27-85: refuse a LIVE lock — write_lock overwrites unconditionally
        # (stale-lock recovery), so a second run on the same repo silently
        # stole the first's liveness beacon and `clean` would then see no
        # live run mid-rebase. Dead/stale locks are still overwritten.
        live = live_lock(self.repo)
        # RR16-53: a live lock OWNED BY THIS PID is OURS — a re-entrant
        # guard (a nested command in the same process) raised the
        # refusal AT ITSELF, and its __exit__ then DELETED the outer
        # run's liveness beacon mid-run. Re-entrancy enters freely at
        # depth; only the OUTERMOST exit clears (a nested exit must
        # not strip protection from the run that still holds it).
        key = str(Path(self.repo).resolve())
        if live is not None:
            # re-entrancy is PROVEN by the held-depth table — this
            # process actually holds the guard — not by pid equality
            # alone: a forged or leftover lock carrying OUR pid while
            # we hold nothing is not ours to steam through (the
            # refusal fixture forges exactly that shape).
            if _HELD.get(key):
                _HELD[key] += 1
                return self
            raise RuntimeError(
                f"another capybase run is live on this repo "
                f"(pid {live.get('pid')}, started {live.get('start_time', '?')}). "
                f"Refusing to start. Delete {lock_path(self.repo)} only if "
                f"that process is really gone.")
        # RR20-11: atomic create-or-fail — the pre-check above is
        # only the fast refusal path; the ACQUISITION is exclusive by
        # construction (O_CREAT|O_EXCL, the POSIX-atomic create —
        # RR23-03; RR51-07: the os.link era is two mechanisms old), so a
        # simultaneous entrant that also
        # saw no live lock cannot clobber the winner's beacon. A loss
        # to a live run raises the same refusal as the fast path.
        if not _acquire_lock_file(self.repo):
            winner = live_lock(self.repo)
            if _HELD.get(key):
                _HELD[key] += 1
                return self
            raise RuntimeError(
                f"another capybase run is live on this repo "
                f"(pid {(winner or {}).get('pid')}, started "
                f"{(winner or {}).get('start_time', '?')}). "
                f"Refusing to start. Delete {lock_path(self.repo)} "
                f"only if that process is really gone.")
        _HELD[key] = 1
        return self

    def __exit__(self, *exc) -> None:
        key = str(Path(self.repo).resolve())
        depth = _HELD.get(key, 1)
        if depth > 1:
            _HELD[key] = depth - 1
            return
        _HELD.pop(key, None)
        clear_lock(self.repo)


__all__ = ["write_lock", "clear_lock", "live_lock", "run_lock_guard",
           "lock_path"]
