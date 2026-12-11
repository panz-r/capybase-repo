"""The duplicate-definition removal must refuse a control-statement prefix.

_remove_duplicate_function_blocks required only that the text before
the name be nonempty; its twin _definition_block refuses any prefix
holding a =(,?+-/!|& character. So `if (parse_extra(opts)) {` bound as
the duplicate's definition and the excision walked braces from the
control statement's opener — the whole if block was removed instead of
the function (the gate declines most such candidates and the arm spends
its probe; where the true duplicate sits inside that block, the take
compiles and ships without it). Synthetic text; no real project's
content.
"""

from __future__ import annotations

from capybase.dup_definition_evidence import (
    _remove_duplicate_function_blocks,
)

_BUF = (
    "int run(int opts) {\n"
    "    if (parse_extra(opts)) {\n"
    "        return 1;\n"
    "    }\n"
    "    return 0;\n"
    "}\n"
    "\n"
    "int parse_extra(int opts) { return opts + 1; }\n"
    "int parse_extra(int opts) { return opts + 2; }\n"
)


def test_control_statement_prefix_is_not_a_definition():
    out = _remove_duplicate_function_blocks(_BUF, {"parse_extra"})
    assert out is not None
    # the control statement and its body stay; the first duplicate
    # DEFINITION is what the arm removes (one match per name per call)
    assert "if (parse_extra(opts)) {" in out
    assert "return 1;" in out
    assert "return opts + 1;" not in out
    assert "return opts + 2;" in out
