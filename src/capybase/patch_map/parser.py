"""The typed patch parser (P1): `diff-tree -p --root` bytes -> ChangeGroups.

Pure function, no git invocation — the caller feeds it
`GitBackend.commit_patch(oid)` output. Empty input (commit_patch's
failure sentinel, ``b''``) parses to no groups — distinguishing
"empty patch" from "failed git" is the caller's job. Handles the
shapes `diff-tree`
plumbing actually emits (verified live, S29-176/C4): ---/+++ file
headers (authoritative paths, /dev/null for creations/deletions),
@@ hunk headers with optional counts, space/-/+ body lines, the
"\\ No newline at end of file" marker (never a line), mode-only
changes (no hunks), "Binary files ... differ" / GIT binary patch, and
rename/similarity headers tolerated-and-skipped should a source ever
emit them.
"""

from __future__ import annotations

import re

from capybase.patch_map.types import ChangeGroup, ChangeOp, HunkChange, Span
from capybase.union_text import file_lines

_HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def _strip_prefix(path: str) -> str:
    """Strip git's a// b/ prefix; /dev/null stays special (the caller
    turns it into None)."""
    if path.startswith('"') and path.endswith('"'):
        # quoted path (control chars) — minimal unescape, documented v0
        path = path[1:-1].replace("\\\\", "\x00").replace('\\"', '"')
        path = path.replace("\x00", "\\")
    if path.startswith(("a/", "b/")):
        return path[2:]
    return path


def _flush(
    del_start: int | None,
    del_lines: list[str],
    ins_start: int | None,
    ins_lines: list[str],
    src_line: int,
    tgt_line: int,
    del_unterminated: bool = False,
    ins_unterminated: bool = False,
) -> HunkChange | None:
    """Decompose a run pair: del+ins adjacent = REPLACE, else the lone
    run. Empty runs (both None/empty) yield nothing. An EMPTY side
    carries its POSITION: git's ``@@ -l,0`` means "after line l", so the
    empty span is ``Span(l + 1, l)`` — the classifier's anchors need
    the insertion point, not a positionless marker.

    ``del_unterminated``/``ins_unterminated`` say that the run's last
    line stands under git's "No newline at end of file" marker; the two
    disagreeing is a change that adds or removes the file's final
    newline."""
    if not del_lines and not ins_lines:
        return None
    d_span = (Span(del_start, del_start + len(del_lines) - 1)
              if del_start is not None else Span(src_line, src_line - 1))
    i_span = (Span(ins_start, ins_start + len(ins_lines) - 1)
              if ins_start is not None else Span(tgt_line, tgt_line - 1))
    if del_lines and ins_lines:
        op = ChangeOp.REPLACE
    elif del_lines:
        op = ChangeOp.DELETE
    else:
        op = ChangeOp.INSERT
    return HunkChange(
        op=op,
        source_span=d_span,
        target_span=i_span,
        deleted_lines=tuple(del_lines),
        inserted_lines=tuple(ins_lines),
        flips_final_newline=(del_unterminated != ins_unterminated),
    )


def parse_patch(raw: bytes | str) -> list[ChangeGroup]:
    """Parse a unified diff into per-file ChangeGroups. Malformed hunks
    raise ValueError — the caller feeds git's own output."""
    if isinstance(raw, bytes):
        # RR60-04's family completion (the review's catch): the
        # patch carries the commit's raw hunks — a carrier file's
        # content rides the hunks into the plan's obligations and
        # the transport's landing writes; the replace decode minted
        # the whole tier.
        raw = raw.decode("utf-8", errors="surrogateescape")
    groups: list[ChangeGroup] = []
    group: dict | None = None
    # per-hunk accumulators
    hunk_changes: list[HunkChange] = []
    d_start: int | None = None
    d_lines: list[str] = []
    i_start: int | None = None
    i_lines: list[str] = []
    src_line = tgt_line = 0
    # RR36-01 (RF-725): file-header spellings are headers ONLY before the
    # group's first @@. Inside a hunk a deleted `-- x` reads "--- x" and an
    # added `++ y` reads "+++ y" — the header arms overwrote old_path /
    # new_path, dropped the line, and skipped the counter, shifting every
    # later span in the hunk (the first of this file's prefix surprises —
    # RR16-25/RR21-19/RR22-26/RR18-47 — that corrupts instead of raising).
    seen_hunk = False
    # Which side's last line stands under the no-newline marker, for the
    # run pair being read: the deleted side's, the inserted side's, or
    # both. ``last_kind`` is the prefix of the body line before the
    # marker, which is how the marker says whose it is.
    del_unterminated = ins_unterminated = False
    last_kind: str | None = None

    def end_group() -> None:
        nonlocal group, hunk_changes
        if group is None:
            return
        _end_hunk()
        groups.append(ChangeGroup(
            old_path=group["old_path"],
            new_path=group["new_path"],
            binary=group["binary"],
            created=group["created"],
            deleted=group["deleted"],
            changes=tuple(hunk_changes),
        ))
        group = None
        hunk_changes = []

    def _end_hunk() -> None:
        nonlocal d_start, d_lines, i_start, i_lines
        nonlocal del_unterminated, ins_unterminated
        ch = _flush(d_start, d_lines, i_start, i_lines, src_line, tgt_line,
                    del_unterminated, ins_unterminated)
        if ch is not None:
            hunk_changes.append(ch)
        d_start, d_lines, i_start, i_lines = None, [], None, []
        del_unterminated = ins_unterminated = False

    for raw_line in file_lines(raw):
        line = raw_line.rstrip("\n")
        if line.startswith("diff --git "):
            end_group()
            seen_hunk = False
            group = {"old_path": None, "new_path": None, "binary": False,
                     "created": False, "deleted": False}
            # fallback paths from the header — BINARY diffs never emit
            # ---/+++ lines, so the header is the only path source.
            # RR17-18: git QUOTES paths with special characters
            # ("a/data file.bin") — the quoted form carries no " b/"
            # delimiter (the split missed it and the paths stayed
            # None: a binary diff on a spaced path LOST its identity,
            # the group unusable downstream). Unquote first, then the
            # delimiter split; a path CONTAINING " b/" still defeats a
            # naive split, but ---/+++ overrides the header whenever
            # the diff has hunks, so only the header-only binary
            # class rides it.
            body = line[len("diff --git "):]
            if body.startswith('"') and '" "' in body:
                _a, _b = body.split('" "', 1)
                body = (_a.strip('"') + " "
                        + _b.strip('"'))
            elif ' "b/' in body:
                # RR20-13: UNQUOTED old + QUOTED new (a rename onto a
                # spaced path — git quotes exactly the side that needs
                # it). The delimiter is ` "b/`, which the plain " b/"
                # probe below never matches, so this header-only
                # binary group lost BOTH paths (None/None). Rewrite
                # the delimiter and drop the closing quote; the old
                # side is unquoted, so it cannot itself contain the
                # spaced delimiter.
                body = body.replace(' "b/', " b/", 1).rstrip('"')
            if " b/" in body:
                old_p, new_p = body.split(" b/", 1)
                group["old_path"] = _strip_prefix(
                    old_p[2:] if old_p.startswith("a/") else old_p)
                group["new_path"] = _strip_prefix("b/" + new_p)
            continue
        if group is None:
            continue  # preamble (the commit oid line diff-tree prints)
        if line.startswith("@@ "):
            _end_hunk()
            last_kind = None
            seen_hunk = True
            m = _HUNK.match(line)
            if not m:
                raise ValueError(f"malformed hunk header: {line!r}")
            src_line = int(m.group(1))
            tgt_line = int(m.group(3))
            # RR-N-25: a count of 0 is git's EMPTY-RANGE encoding —
            # the start then names the line BEFORE the range (0 for a
            # whole-file creation), not the range's first line, so the
            # empty side's positional span anchors one line early.
            # Advance to the position AFTER it: the flush's empty-span
            # form (start, start - 1) then lands on the convention the
            # Span type documents (@@ -3,0 +4,2 @@ = insert after line
            # 3 → Span(4, 3); @@ -0,0 +1,k @@ → Span(1, 0), never the
            # degenerate start-0 Span(0, -1)). Absent counts mean 1.
            if m.group(2) == "0":
                src_line += 1
            if m.group(4) == "0":
                tgt_line += 1
            continue
        if seen_hunk:
            pass  # body lines below — no header arm may claim them
        elif line.startswith("--- "):
            p = line[4:].strip()
            group["old_path"] = None if p == "/dev/null" else _strip_prefix(p)
            continue
        elif line.startswith("+++ "):
            p = line[4:].strip()
            group["new_path"] = None if p == "/dev/null" else _strip_prefix(p)
            group["created"] = group["old_path"] is None
            group["deleted"] = group["new_path"] is None
            continue
        elif line.startswith("new file mode "):
            group["created"] = True
            # RR22-26: a ZERO-BYTE creation emits no ---/+++ lines at
            # all, so the header-derived old_path stayed populated and
            # the ChangeGroup invariant (old_path is None on creation)
            # broke — downstream read preimages for a file that never
            # existed in the old tree.
            group["old_path"] = None
            continue
        elif line.startswith("deleted file mode "):
            group["deleted"] = True
            group["new_path"] = None   # RR22-26: the symmetric leg
            continue
        # RR16-25: "new mode " joins the skip tuple — a chmod +x
        # commit's 'new mode 100755' fell through every check to the
        # ValueError, crashing patch parsing (and the whole rebase
        # step) on any permission-change commit.
        elif line.startswith(("old mode ", "new mode ", "similarity index ",
                            "dissimilarity index ", "rename from ",
                            "rename to ", "copy from ", "copy to ",
                            "index ")):
            continue
        elif line.startswith("Binary files") or line == "GIT binary patch":
            group["binary"] = True
            continue
        if line.startswith("\\ No newline at end of file"):
            # A marker, never a line — but it names a side: it stands
            # after the last line of the old file (a deleted line), of
            # the new file (an inserted line), or of both (a context
            # line). Recorded for the run pair still open; a change
            # whose two sides disagree adds or removes the file's final
            # newline, and the transport cannot carry that.
            if last_kind in ("-", " "):
                del_unterminated = True
            if last_kind in ("+", " "):
                ins_unterminated = True
            continue
        if group.get("binary"):
            # RR21-19: a --binary patch's payload — 'literal <n>' /
            # 'delta <n>' headers and base-85 data lines — has no
            # hunk grammar; drain it (the group is already marked
            # binary). The old fall-through raised 'unexpected diff
            # line: literal 1024' and killed the whole parse.
            continue
        if line.startswith("-"):
            if d_start is None:
                d_start = src_line
            d_lines.append(line[1:])
            src_line += 1
            last_kind = "-"
            continue
        if line.startswith("+"):
            if i_start is None:
                i_start = tgt_line
            i_lines.append(line[1:])
            tgt_line += 1
            last_kind = "+"
            continue
        if line.startswith(" ") or line == "":
            # context: flush any open runs (a space separates changes)
            _end_hunk()
            # RR18-47: a context line is a line on BOTH sides —
            # including the bare-empty form (git prefixes blank
            # context with a space, but the "" arm accepts unprefixed
            # producers, and skipping the counters there drifted
            # every later span by one per blank line).
            src_line += 1
            tgt_line += 1
            last_kind = " "
            continue
        raise ValueError(f"unexpected diff line: {line!r}")
    end_group()
    return groups
