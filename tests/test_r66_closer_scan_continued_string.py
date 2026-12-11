"""The Python closer scanner must count the newline of a continued string.

In the string state the scanner skips a backslash by advancing two
characters; when the second is the newline of a line-continued string,
the line counter was not advanced and every later line reported one
short (a mismatch on line 2 came back as line 1). The reported
(line_1based, col_0based) feeds the unit-variant repair, which derives
its flip variants at the reported line — a short line makes the variants
miss and the rung decline a repairable buffer. Synthetic buffers; no
real project's text.
"""

from __future__ import annotations

from capybase.diagnostic_text import _python_find_mismatched_closer_line


def test_closer_line_counts_continued_string_newline():
    # line 1: 'x = ("abc\'  (string continued by a backslash-newline)
    # line 2: '" + f[i)'   (')' closing a pending '[' — the mismatch)
    u2 = "x = (\"abc\\\n\" + f[i)\n"
    assert _python_find_mismatched_closer_line(u2) == (2, 7)


def test_closer_line_counts_continued_string_newline_four_lines():
    # the continuation on line 1; the mismatch lives on line 4
    u3 = "a = (\"p\\\nq\")\nb = 2\nc = f[i)\n"
    assert _python_find_mismatched_closer_line(u3) == (4, 7)
