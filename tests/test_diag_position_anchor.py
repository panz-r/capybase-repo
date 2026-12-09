"""Pins: the two error-driven rungs anchor the diagnostic's OWN
position — the LAST ``line:col`` before the error phrase, not the
FIRST anywhere. On an include-chain diagnostic the preface names the
includers' lines first; the first-anywhere read anchored a preface
line and the rung lost or misplaced the repair."""

from __future__ import annotations


# a struct with the terminating ';' missing at its LAST close brace,
# behind a function so a too-early anchor lands on other code
_SEMI_TEXT = "\n".join((
    "struct First {",
    "    int a;",
    "}",
    "",
    "int after(void)",
    "{",
    "    return 1;",
    "}",
    "",
    "struct Last {",
    "    int b;",
    "}",
))

_SEMI_MSG = (
    "In file included from inc/outer.h:4:9,\n"
    "                 from main/t.c:2:\n"
    "main/t.c:12:1: error: expected ';' after struct definition")


def test_semicolon_rung_anchors_last_position_before_phrase():
    """The include-chain preface's ``:4:9`` must not anchor the rung:
    the ';' goes after the struct Last close brace (line 12), and the
    earlier struct First keeps its (equally brace-broken, but not
    this diagnostic's) close brace untouched."""
    from capybase.verification import _try_repair_struct_semicolon
    out = _try_repair_struct_semicolon(_SEMI_TEXT, _SEMI_MSG)
    assert out is not None
    lines = out.split("\n")
    assert lines[11] == "};"  # struct Last's close brace got the ';'
    assert lines[2] == "}"    # struct First's close brace untouched


# a merged unit whose failing call sits at line 7; a preface position
# points at line 4 (a member field line) where no call tail exists
_RECEIVER_TEXT = "\n".join((
    "#include \"cache.h\"",
    "",
    "struct Cache {",
    "    int hit;",
    "};",
    "",
    "void run(Cache *cache) {",
    "    cache->GetTokenizer()->next();",
    "}",
))

_RECEIVER_MSG = (
    "In file included from inc/outer.h:4:9,\n"
    "                 from main/t.c:2:\n"
    "main/t.c:8:11: error: 'struct Cache' has no member named "
    "'GetTokenizer'")

_SIDES = [
    "void run(Grammar *g) {\n"
    "    GetGrammar().GetTokenizer()->next();\n"
    "}",
]


def test_receiver_rung_anchors_last_position_before_phrase():
    """The preface position (line 4 — a field line, no call tail) must
    not anchor the rung: the failing call at line 8 is found and the
    receiver adapted from the side's pattern."""
    from capybase.verification import _try_adapt_member_receiver
    out = _try_adapt_member_receiver(_RECEIVER_TEXT, _RECEIVER_MSG,
                                     _SIDES)
    assert out is not None
    assert "GetGrammar().GetTokenizer()->next();" in out


def test_diag_positions_order_and_last_before():
    """The helper returns the ordered positions, and the
    ``last_before`` form picks the position the phrase's error owns."""
    from capybase.verification import (
        _diag_last_position_before,
        _diag_positions,
    )
    assert _diag_positions(_RECEIVER_MSG) == [(4, 9), (8, 11)]
    assert _diag_last_position_before(
        _RECEIVER_MSG, "has no member named") == (8, 11)
