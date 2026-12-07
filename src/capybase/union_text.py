"""The union family's shared line conventions (REPORT-21 §3.4's RF).

Every union module merges whole files line-wise; until this helper the
line axis and the join convention were hand-rolled per module, and the
first file carrying an uncommon line-ish character walked the family
hitting a different bug per module (RR33-16/17/22; the review pass's
``\\x0c``/``\\u2028`` axis). The family's line law, extracted once:

* Only ``\\r\\n`` / ``\\n`` end a line. ``str.splitlines()`` also
  breaks on ``\\x0b/\\x0c/\\x1c-\\x1e/\\x85/\\u2028/\\u2029`` —
  characters that legitimately live INSIDE content (a form-feed page
  separator in a changelog, U+2028 in prose). Splitting there and
  re-joining on a single convention DESTROYS the character and
  rewrites every line it terminated — a content-corrupting merge
  certified APPLIED (docs has no syntax gate; live-probed: the page
  separator came back as a blank line, the U+2028 entry came back
  broken in two). The coordinate walks in keyed_item/named_field
  already state this law locally (RR29-36 / RR28-era); the EMIT sites
  (docs_union, list_union) now speak it through this helper.
* The join re-speaks ONE convention (RR24-41): either side carrying
  ``\\r\\n`` sets the file's eol — a lone ``\\r`` is content, not an
  ending (CR-only files are outside the family's claim; both the old
  and new code rewrite them).
"""

from __future__ import annotations

import re

_LINE_END = re.compile(r"\r\n|\n")


def file_lines(text: str) -> list[str]:
    """Content lines on the ``\\r\\n``/``\\n`` axis, endings stripped.

    Byte-compatible with ``text.splitlines()`` for text carrying no
    ``\\x0b/\\x0c/\\x1c-\\x1e/\\x85/\\u2028/\\u2029`` and no lone
    ``\\r`` — those characters stay INSIDE their lines here (splitlines
    would end the line there and a convention join would destroy them).
    A trailing terminator yields no trailing element; a mid-file blank
    line stays ``""`` (the per-section separators RR22-06 reads).
    """
    if not text:
        return []
    lines = _LINE_END.split(text)
    if lines[-1] == "":
        lines.pop()
    return lines


def file_eol(*texts: str) -> str:
    """RR24-41's convention: any side carrying ``\\r\\n`` sets the eol."""
    return "\r\n" if any("\r\n" in t for t in texts) else "\n"


def join_lines(lines: list[str], eol: str) -> str:
    """Rejoin content lines on the file's own convention.

    RR57-48's law, stated: NOT a round-trip with ``file_lines`` for
    any terminated file — ``file_lines`` pops the trailing
    terminator's phantom cell, so the caller owns re-attaching the
    suffix (docs_union's either-side terminator carries the law
    correctly today; a new consumer that splices
    ``join_lines(file_lines(t))`` in as the whole file silently
    drops the trailing newline). When an exact inverse is what you
    need, the CELLS grid (``line_cells``/``join_cells``) is the
    round-trip pair."""
    return eol.join(lines)


def line_cells(text: str) -> list[str]:
    """The splice/reassembly coordinate space (RF-701): plain
    ``split("\\n")`` cells under the family's line law — each cell
    keeps its OWN ``\\r`` (a CRLF line's cell ends ``\\r``; a
    mixed-ending buffer survives per-cell), and a trailing
    terminator is the phantom final ``""`` cell (the rejoin needs
    no suffix). The repair chain's pop/insert/rejoin sites — the
    relocation (RR34-01) and both declaration injectors (RR34-01b,
    R34RP-3) — ride this grid so a producer and its consumer can
    never count different lines. Companion of ``file_lines`` (the
    anchor/count space: endings stripped, phantom popped) — the two
    agree on COUNT for every terminator-terminated line."""
    return text.split("\n")


def newline_lines(text: "str | None") -> list[str]:
    """The text's lines on the bare ``\\n`` axis: each cell keeps its own
    ``\\r``, and a trailing newline is no line.

    The cells grid (``line_cells``) without its phantom final cell — for
    a count or a lookup by line where no rejoin follows. ``file_lines``
    is the one to read where the ``\\r\\n`` endings are to be stripped
    too; this one leaves a CRLF line's cell ending in ``\\r``, as the
    splice that indexes by ``marker_span`` reads it."""
    cells = line_cells(text or "")
    if cells and cells[-1] == "":
        cells.pop()
    return cells


def join_cells(cells: list[str]) -> str:
    """The cells grid's exact inverse."""
    return "\n".join(cells)
