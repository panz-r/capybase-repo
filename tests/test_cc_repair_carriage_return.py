"""Two arms of the deterministic cc repair splice against a cell's carriage
return. The rung repairs ``split("\\n")`` cells; a CRLF cell ends in ``\\r``.
Stage blobs carry CRLF, so a CRLF C file reaching the rung is the ordinary
case, not an exotic one.

The semicolon arm erased the cell's ``\\r`` and converted one line of a CRLF
file to LF — accepted by the compiler, shipped if the whole-file gate passes.
The unterminated-literal arm appended its closing quote after the ``\\r``, so
the literal stayed unterminated, the brace counter passed, and the repair was
spent where the file needed it. The module's own consensus twin spells the
law: the cell keeps its own ``\\r``.
"""
from types import SimpleNamespace as NS

from capybase.conflict_model import ConflictSide, ConflictUnit
from capybase.deterministic_rungs import _try_deterministic_cc_repair


def _accepted(text: str):
    unit = ConflictUnit(
        session_id="s", step_index=1, path="a.c", language="c",
        conflict_type="UU", unit_id="u", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=""),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=""),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=""),
        original_worktree_text=text, marker_span=None,
    )
    cand = NS(candidate_id="u:m", model_name="m", resolved_text=text)
    return [(unit, cand)]


def _repair(text: str, message: str):
    out = _try_deterministic_cc_repair(
        [NS(message=message)], "", _accepted(text), 0)
    assert out is not None, "the rung declined"
    return out[0][1].resolved_text


_SEMI_CRLF = ("int main(void)\r\n{\r\n    int x = 1\r\n    return x;\r\n"
              "}\r\n")
_SEMI_ERR = "a.c:4:5: error: expected ';' before 'return'"


def test_the_semicolon_arm_keeps_the_cells_carriage_return():
    fixed = _repair(_SEMI_CRLF, _SEMI_ERR)
    assert "    int x = 1;\r\n" in fixed        # pre-fix: "    int x = 1;\n"
    # no line of the file was converted
    assert fixed.count("\r\n") == _SEMI_CRLF.count("\r\n")
    assert fixed.count("\n") == _SEMI_CRLF.count("\n")
    # the LF twin repairs as before
    lf = _SEMI_CRLF.replace("\r\n", "\n")
    assert _repair(lf, _SEMI_ERR) == lf.replace("    int x = 1\n",
                                                "    int x = 1;\n")


_QUOTE_CRLF = ('int main(void)\r\n{\r\n    char s[] = "abc\r\n'
               '    return 0;\r\n}\r\n')
_QUOTE_ERR = 'a.c:3:14: error: missing terminating " character'


def test_the_literal_arm_closes_the_quote_before_the_carriage_return():
    fixed = _repair(_QUOTE_CRLF, _QUOTE_ERR)
    assert '    char s[] = "abc"\r\n' in fixed  # pre-fix: '"abc\r"'
    assert fixed.count("\r\n") == _QUOTE_CRLF.count("\r\n")
    lf = _QUOTE_CRLF.replace("\r\n", "\n")
    assert _repair(lf, _QUOTE_ERR) == lf.replace('"abc\n', '"abc"\n')


_COMMENT_CRLF = ("int main(void)\r\n{\r\n    /* open note\r\n"
                 "    return 0;\r\n}\r\n")
_COMMENT_ERR = "a.c:3:5: error: unterminated comment"


def test_the_literal_arm_closes_the_block_comment_before_the_carriage_return():
    """The same arm's block-comment close carried the same defect."""
    fixed = _repair(_COMMENT_CRLF, _COMMENT_ERR)
    assert "    /* open note */\r\n" in fixed    # pre-fix: "/* open note\r */"
    assert fixed.count("\r\n") == _COMMENT_CRLF.count("\r\n")
