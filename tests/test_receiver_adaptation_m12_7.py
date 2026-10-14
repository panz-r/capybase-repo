"""M12-7 (S30-51): THE RECEIVER-ADAPTATION RUNG — the 0126/0130
class resolved by the answer key: the oracle keeps the member call
on a DIFFERENT receiver (0126: 'GetGrammar().GetTokenizer()' — which
current already carries; 0130: the oracle ≈ replayed drops the call)
— LOCAL to the conflicted file, sides-sourced, never a multi-file
plan. The registered multi-file member plan's premise DISSOLVES for
these specimens (registered in the ledger)."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from capybase.verification import (  # noqa: E402
    _try_adapt_member_receiver,
)

ERR = ("../../../src/parser/parser.cpp:2:15: error: "
       "'struct duckdb::ParserCache' has no member named "
       "'GetTokenizer'")

MERGED = (
    "void run(ParserCache& cache) {\n"
    "    auto t = cache.GetTokenizer();\n"
    "    t.TokenizeInput();\n"
    "}\n")

SIDE = (
    "void run(ParserCache& cache) {\n"
    "    auto t = GetGrammar().GetTokenizer();\n"
    "    t.TokenizeInput();\n"
    "}\n")


def test_the_receiver_is_adapted_from_the_side():
    out = _try_adapt_member_receiver(MERGED, ERR, [SIDE])
    assert out is not None
    assert "GetGrammar().GetTokenizer()" in out   # the side's receiver
    assert "cache.GetTokenizer" not in out        # the failing call gone
    assert "t.TokenizeInput();" in out            # the rest intact


def test_no_side_pattern_declines():
    # the sides lack any alternative call pattern
    assert _try_adapt_member_receiver(
        MERGED, ERR, [MERGED]) is None
    # a non-member error
    assert _try_adapt_member_receiver(
        MERGED, "other error", [SIDE]) is None
    # the failing line has no member access
    bad = "void run() { int x; }\n"
    assert _try_adapt_member_receiver(
        bad, ERR.replace(":2:", ":1:"), [SIDE]) is None
    # a tail mismatch (the side's call differs beyond the receiver)
    side2 = SIDE.replace("t.TokenizeInput", "z.TokenizeInput")
    out2 = _try_adapt_member_receiver(MERGED, ERR, [side2])
    assert out2 is not None  # still adapts (the tail is the call, matched)


def test_the_arrow_dot_cross_receivers():
    """S30-51b: the REAL 0126 shape — the merged call uses an ARROW
    ('cache->GetTokenizer()') while the side's correct pattern uses a
    DOT ('GetGrammar().GetTokenizer()'). The tail is anchored at the
    member so the operators may differ."""
    merged = (
        "void run(ParserCache& cache) {\n"
        "    auto t = cache->GetTokenizer();\n"
        "}\n")
    side = (
        "void run(ParserCache& cache) {\n"
        "    auto t = GetGrammar().GetTokenizer();\n"
        "}\n")
    out = _try_adapt_member_receiver(merged, ERR, [side])
    assert out is not None
    assert "GetGrammar().GetTokenizer()" in out
    assert "cache->GetTokenizer" not in out
