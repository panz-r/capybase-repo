"""The brace-block extractor must find its opener on the masked lines.

The opener search ran on the RAW lines while the depth walk counts
MASKED braces (its own law): a `// {` comment as the first raw `{` in
the window bound the opener to the comment line, the masked depth was
zero on the first iteration, the block closed at once, and the header
walk extended the span over the signature lines — the delete arm
accepted the span (the comment's brace is a `{` in the raw block) and
removed the header while the body stayed. Synthetic C; no real
project's text.
"""

from __future__ import annotations

from capybase.micro_ops import (
    _micro_delete_unused_function,
    _micro_extract_brace_block,
)

_BUFFER = (
    "int keep(void) { return 1; }\n"
    "int dead_fn(void)\n"
    "// brace in comment {\n"
    "{\n"
    "    return 2;\n"
    "}\n"
    "int keep2(void) { return 3; }\n"
)


def test_brace_block_opener_is_found_on_masked_lines():
    lines = _BUFFER.split("\n")
    # the comment's `{` (line 3, 1-based) is the first raw brace in the
    # window; the code opener is the body's own `{` on line 4
    assert _micro_extract_brace_block(lines, 2) == (3, 5)


def test_delete_arm_declines_the_comment_bound_span():
    # the corrupt span deleted the header and left the body orphaned;
    # with the opener on the masked lines the span's first lines no
    # longer name the function, so the arm declines
    result = _micro_delete_unused_function(_BUFFER, "dead_fn", 2)
    assert result is None
