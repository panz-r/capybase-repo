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
