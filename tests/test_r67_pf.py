"""Pins for the prompt-sealing and note-finding fixes (worker batch pf).

Synthetic buffers and texts throughout; no real project's text.
"""

from __future__ import annotations

from capybase.signature_repair import inject_declaration


def test_injection_aims_past_a_block_comment_interior_line():
    # The reported line drifted onto the INTERIOR line of a two-line
    # /* ... */ comment that names the identifier. Masked line by line
    # the interior line carries only the closer, reads as code, and its
    # mention counts — the declaration landed inside the comment, the
    # gate declined the corrupted buffer, and the pair was memoized.
    # The mask must run over the whole buffer, then split back into
    # cells, so both comment lines read as blank and the injection aims
    # at the genuine usage.
    buffer = ("int keep(void) { return 1; }\n"
              "/* TODO: fix widget\n"
              "   and widget usage */\n"
              "int third(void) { return widget; }\n")
    out = inject_declaration(buffer, "widget", 3, "int widget;")
    assert out is not None
    lines = out.split("\n")
    idx = next(i for i, ln in enumerate(lines) if ln.strip() == "int widget;")
    # the declaration lands immediately before the GENUINE usage line —
    # not between the comment's two lines, not before its opener
    assert lines[idx + 1] == "int third(void) { return widget; }"
