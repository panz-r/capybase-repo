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
    """Rejoin content lines on the file's own convention."""
    return eol.join(lines)
