"""The stash that lets ``rebase --continue`` run, and its return.

``git rebase --continue`` refuses a worktree that is dirty beyond the staged
resolution. The orchestrator stashes every other unstaged file before it
continues; these functions keep what those files held and write it back once
the continue has run.
"""
from __future__ import annotations

from pathlib import Path
from typing import Callable, NamedTuple

#: What stands at a path: ``("bytes", content, mode)`` for a file, a symlink
#: as ``("link", target, 0)``, ``("absent", b"", 0)`` for an unstaged deletion.
#: None when it cannot be read.
Held = "tuple[str, bytes | str, int] | None"


def held(p: Path) -> "Held":
    """What stands at ``p`` now."""
    try:
        if p.is_symlink():
            return "link", str(p.readlink()), 0
        return "bytes", p.read_bytes(), p.stat().st_mode & 0o7777
    except FileNotFoundError:
        return "absent", b"", 0
    except OSError:
        return None


class ContinueStash(NamedTuple):
    """What the pre-continue stash took away, to write back afterwards:
    the files it named; what each held before it (``kept``: a file's bytes
    and mode, a symlink's target — a file that could not be read holds
    nothing) and what the stash left in its place (``left``); and the
    commit of the stash entry it made."""

    files: tuple[str, ...]
    kept: dict[str, "Held"]
    left: dict[str, "Held"]
    entry: str


def stash_dirty_for_continue(
        git, dirty: list[str], emit: Callable[[str, dict, int], None],
        step: int, event: str, extra: dict | None = None) -> "ContinueStash | None":
    """Stash the unstaged files that would refuse ``rebase --continue``,
    keeping what they held for ``return_after_continue``.

    The stash takes every unstaged file that is not the step's
    resolution. That is not only what the in-tree verification
    regenerated: the eval's own materialization patches tracked sources
    so an old tree compiles under the current toolchain, and those
    patches are unstaged too. Nothing wrote any of it back, so the
    builds after the session — the scoring build, the pristine
    baseline — ran on a tree the session never saw: without its patch
    a header stopped compiling, every file including it failed, and a
    case whose session had built read ERA_DEAD. So the files' content
    is kept here and written back once the continue has run.

    Returns None when nothing was taken away: the push failed, or it
    found nothing to save — git answers 0 then and makes no entry.
    """
    root = Path(git.repo)
    kept: dict[str, "Held"] = {}
    for rel in dirty:
        state = held(root / rel)
        if state is not None:
            kept[rel] = state
    before = git.newest_stash()
    pushed = git.stash_files(dirty)
    payload: dict = {"files": dirty[:10], "returncode": pushed.returncode,
                     "ok": bool(pushed.ok)}
    if extra:
        payload.update(extra)
    emit(event, payload, step)
    if not pushed.ok:
        return None
    # The entry is this push's only if it moved the stash's tip: a push
    # with nothing to save answers 0, and an older entry is somebody's.
    after = git.newest_stash()
    if not after or after == before:
        return None
    # The entry, named once it exists: the event above went out before
    # the stash's tip moved. A session that dies between this stash and
    # its return leaves the work in exactly this entry, and a reader has
    # to be able to find it.
    emit(f"{event}_entry", {"entry": after, "of": len(dirty)}, step)
    return ContinueStash(files=tuple(dirty), kept=kept,
                         left={rel: held(root / rel) for rel in kept},
                         entry=after)


def return_after_continue(
        git, aside: "ContinueStash | None",
        emit: Callable[[str, dict, int], None], step: int, event: str) -> None:
    """Write the stashed files back as they were — unstaged
    modifications, as before the stash — and drop the stash entry
    once every file is back.

    A file the continue itself changed (a later commit of the series
    touching it) is left alone: its old content on the new commit's place
    would be a tree of two versions. It stays in the entry, which then is
    not dropped, as does a file that could not be read.
    """
    if aside is None:
        return
    root = Path(git.repo)
    back = skipped = 0
    for rel, (kind, content, mode) in aside.kept.items():
        p = root / rel
        try:
            if held(p) != aside.left.get(rel):
                skipped += 1      # not what the stash left: the continue's
                continue
            if kind == "absent":
                if p.is_symlink() or p.exists():
                    p.unlink()
            elif kind == "link":
                if p.is_symlink() or p.exists():
                    p.unlink()
                p.symlink_to(content)
            else:
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(content)   # type: ignore[arg-type]
                if mode:
                    p.chmod(mode)
            back += 1
        except OSError:
            pass
    dropped = False
    if back == len(aside.files):
        dropped = git.drop_stash(aside.entry).ok
    emit(event, {"files": sorted(aside.kept)[:10], "restored": back,
                 "skipped": skipped, "of": len(aside.files),
                 "stash_dropped": dropped},
         step)
