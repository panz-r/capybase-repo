"""RF-721 (REPORT-23 §4): the atomic artifact write — the JSON and
text twins — ONE spelling.

RR25-07's law (stated at calibration_profile.py's seat; runlock.py,
journal.py, and memory/vector_index.py already carry correct
variants): an artifact write is tmp + os.replace, the tmp name
carries the PID (two processes saving the same artifact no longer
collide on one fixed ``.tmp`` — the winner's os.replace unlinks it
under the loser), a failed write cleans its partial tmp in
``finally`` (ENOSPC must not litter for the next run to trip on),
and the serializer refuses non-finite output (``allow_nan=False`` —
a bare ``NaN``/``Infinity`` token in the load-bearing JSON is a
file any strict consumer rejects whole).

RR35-38's adjudication law-scope, stated for the next twin sweep:
pid-tag where two processes saving the same artifact is NORMAL
operation; deterministic tmp where the writer is unique by
construction; finally-cleanup where a partial tmp would outlive the
failure. This helper carries all three legs — with finally-cleanup
the pid tag leaves no litter (RR22-01's original objection), so the
strict form is the default for every adopter.
"""

from __future__ import annotations

import json
import os
from pathlib import Path


def atomic_write_json(path: "Path | str", payload,
                      *, newline: bool = False, **dumps_kw) -> None:
    """Atomically write ``payload`` as JSON: pid-tagged tmp +
    os.replace, ``finally``-cleanup of a partial tmp, and
    ``allow_nan=False`` at the serialization seat (non-finite output
    is a save-time error, never a bare token in the artifact).
    ``newline`` appends a trailing ``"\\n"`` (the artifact formats
    that carry it)."""
    dumps_kw.setdefault("allow_nan", False)
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f"{p.name}.tmp.{os.getpid()}")
    try:
        # The content fsync rides the replace (the vector_index family
        # law): a namespace-atomic replace without it can graduate an
        # unflushed page-cache state — a power loss lands an empty or
        # garbage artifact under the new name.
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(payload, **dumps_kw) +
                     ("\n" if newline else ""))
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, p)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass   # a rival's replace already took it; nothing ours


def atomic_write_text(path: "Path | str", text: str) -> None:
    """atomic_write_json's text twin — the artifact law at a
    plain-text seat: pid-tagged tmp + os.replace, the content fsync
    before the replace, and a finally-cleanup of the partial tmp. The
    accept report is appended one section per step; a bare in-place
    write torn by a crash or ENOSPC would destroy every EARLIER
    step's section along with the new one."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f"{p.name}.tmp.{os.getpid()}")
    try:
        # utf-8/surrogateescape, the bytes the artifact writers beside it
        # lay down: a text artifact (the accept report) embeds paths and
        # side lines the front door decoded surrogateescape, and a strict
        # encode dropped the whole section on the first lone surrogate.
        with open(tmp, "w", encoding="utf-8",
                  errors="surrogateescape") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, p)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass   # a rival's replace already took it; nothing ours


def atomic_write_bytes(path: "Path | str", data: bytes) -> None:
    """atomic_write_text's bytes twin — the artifact law at a seat that
    holds bytes a path or a legacy encoding rides in as its own. It
    also carries the file's on-disk mode across the replace, which the
    text twins do not: its seats rewrite files their owner had before
    the run (a worktree file, the repository's info/exclude), and a
    fresh inode would silently drop a mode the in-place write kept.

    An in-place write truncates before it writes: a crash or ENOSPC
    mid-write leaves the TRUNCATED file under the name — a resolved
    file in the worktree of a stopped rebase, the user's remaining
    exclude rules gone."""
    p = Path(path)
    existed = p.exists() or p.is_symlink()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f"{p.name}.tmp.{os.getpid()}")
    try:
        with open(tmp, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        if existed and p.exists() and not p.is_symlink():
            try:
                os.chmod(tmp, os.stat(p).st_mode & 0o777)
            except OSError:
                pass
        os.replace(tmp, p)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass   # a rival's replace already took it; nothing ours
