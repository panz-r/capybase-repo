"""S29-113 — the exptok rung's tail-aware variants (the 0063/0093 band).

The harvest's exptok_declined events all read gate_still_fails: the
rung inserted the token at the reported column while gcc's `after
struct definition` / `at end of member declaration` phrasings point one
line PAST the definition — the semantically-correct edit appends the
token to the previous line's tail (0063's trace: the error walked
328 -> 329 -> 330 while every insert landed at the reported column).
The parse is now a module-level helper returning ordered variants; the
rung gates each and the pass wins.
"""

from __future__ import annotations

from types import SimpleNamespace

from capybase.orchestrator import _exptok_variants


def _fail(msg):
    return [SimpleNamespace(message=msg, validator="c_builds")]


def test_reported_pos_for_a_plain_expected_token():
    vs = _exptok_variants(_fail(
        "../../../src/x.hpp:328:2: error: expected ‘)’ before ‘;’ token"))
    assert vs == [("reported_pos", 327, 1, ")")]


def test_prev_line_tail_for_after_struct_definition():
    vs = _exptok_variants(_fail(
        "../../../src/x.hpp:328:2: error: expected ‘;’ after struct "
        "definition"))
    assert vs == [
        ("reported_pos", 327, 1, ";"),
        ("prev_line_tail", 326, -1, ";"),
    ]


def test_prev_line_tail_for_end_of_member_declaration():
    vs = _exptok_variants(_fail(
        "../../../src/x.hpp:149:144: error: expected ‘;’ at end of "
        "member declaration"))
    assert vs == [
        ("reported_pos", 148, 143, ";"),
        ("prev_line_tail", 147, -1, ";"),
    ]


def test_no_tail_variant_for_non_semicolon_tokens():
    # a non-';' token gets no tail variant... and '{' is not even in the
    # rung's splicable set, so the diagnostic yields nothing at all.
    assert _exptok_variants(_fail(
        "../../../src/x.hpp:10:1: error: expected ‘{’ after struct "
        "definition")) == []
    vs = _exptok_variants(_fail(
        "../../../src/x.hpp:10:1: error: expected ‘)’ after struct "
        "definition"))
    assert vs == [("reported_pos", 9, 0, ")")]


def test_uncovered_phrasing_yields_nothing():
    # `expected initializer before 'X'` names no splicable token right
    # after "expected" — outside the rung's remit.
    assert _exptok_variants(_fail(
        "../../../src/x.hpp:151:23: error: expected initializer before "
        "‘token_iterator’")) == []
    assert _exptok_variants(_fail("no diagnostic here")) == []


def test_ascii_quotes_parse_the_same():
    vs = _exptok_variants(_fail(
        "src/x.hpp:5:3: error: expected ';' after struct definition"))
    assert vs == [
        ("reported_pos", 4, 2, ";"),
        ("prev_line_tail", 3, -1, ";"),
    ]


def test_first_matching_failure_wins():
    fails = [
        SimpleNamespace(message="unrelated", validator="c_builds"),
        SimpleNamespace(message="src/a.hpp:8:1: error: expected ‘,’ "
                        "before ‘x’", validator="c_builds"),
        SimpleNamespace(message="src/b.hpp:3:1: error: expected ‘;’ "
                        "after struct definition", validator="c_builds"),
    ]
    vs = _exptok_variants(fails)
    assert vs[0] == ("reported_pos", 7, 0, ",")
    assert len(vs) == 1  # the first match decides; no mixing
