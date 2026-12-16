"""The signature injection must aim on the masked reported line.

inject_declaration accepted the reported line when the RAW line named
the identifier, while its own fallback six lines below runs the same
search on the MASKED line (RR33-34's law: the raw form counted
trailing-comment and string-literal mentions as code, so a mis-aimed
injection memoized a false gate-decline for the (identifier, decl)
pair). The reported line can drift from the buffer once coherence
repairs have rewritten it — exactly when the index lands on a comment
or a string. Synthetic buffers; no real project's text.
"""

from __future__ import annotations

import pytest

from capybase.signature_repair import inject_declaration


@pytest.mark.parametrize("misleading", [
    "int other(void);  // the widget goes here\n",
    'log("widget missing");\n',
])
def test_injection_aims_past_a_comment_or_string_mention(misleading):
    buffer = ("int keep(void) { return 1; }\n"
              + misleading +
              "int third(void) { return widget; }\n")
    out = inject_declaration(buffer, "widget", 2, "int widget;")
    assert out is not None
    lines = out.split("\n")
    idx = next(i for i, ln in enumerate(lines) if ln == "int widget;")
    # the declaration lands immediately before the GENUINE usage line,
    # not before the comment/string line that merely mentions the name
    assert lines[idx + 1] == "int third(void) { return widget; }"


def test_the_present_in_scope_guard_reads_the_masked_window():
    """The guard declines when the identifier is already declared in the
    local window before the usage. It read the window's RAW lines, so a
    declaration-shaped line inside a block comment declined the
    injection — and the decline memoized for the pair — while the aim
    above it runs on the whole-buffer mask. The guard reads the same
    mask: a declaration inside a comment is not one in scope; a real one
    in the window still declines, trailing comment or not."""
    commented = ("int keep(void) { return 1; }\n"
                 "/*\n"
                 "int widget;\n"
                 "*/\n"
                 "int third(void) { return widget; }\n")
    out = inject_declaration(commented, "widget", 5, "int widget;")
    assert out is not None
    lines = out.split("\n")
    use = lines.index("int third(void) { return widget; }")
    # the declaration lands before the usage, after the comment closes
    # (the comment's own copy of the line is the one before it)
    assert lines[use - 1] == "int widget;"
    assert lines[use - 2] == "*/"
    # the same line as code, in the window: still a present declaration
    present = ("int keep(void) { return 1; }\n"
               "int widget;\n"
               "int third(void) { return widget; }\n")
    assert inject_declaration(present, "widget", 3, "int widget;") is None
    # the comment tolerance the guard carries: a trailing comment on a
    # real declaration
    trailed = ("int widget;  /* set up later */\n"
               "int third(void) { return widget; }\n")
    assert inject_declaration(trailed, "widget", 2, "int widget;") is None
