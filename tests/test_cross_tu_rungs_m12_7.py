"""M12-7 (S30-49): THE CROSS-TU RUNGS — the lost-include restore and
the member inject, both error-driven and sides-sourced per the M12-7
doctrine (causal diagnostics -> deterministic repair -> exact causal
re-gate; never synthesize a plausible build context). The lost
include (duckdb-0127): a merge dropping '#include' lines its sides
carried. The member wall (duckdb-0126/0130): the merged header drops
a member other unconflicted TUs call — the diagnostic names struct
and member, the declaration comes verbatim from a side, one member
per fire (the re-gate's next error drives the next insert)."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from capybase.verification import (  # noqa: E402
    _try_inject_missing_member,
    _try_restore_side_includes,
)

SIDES = (
    "#include <vector>\n#include <string>\n"
    "int code() { return 1; }\n",
    "#include <vector>\n"
    "int code() { return 2; }\n",
)


def test_the_include_restore_unions_the_sides():
    merged = "#include <string>\nint code() { return 1; }\n"
    out = _try_restore_side_includes(merged, SIDES)
    assert out is not None
    assert "#include <vector>" in out            # the missing one
    assert out.count("#include <vector>") == 1   # deduped
    assert out.index("#include <string>") < out.index(
        "#include <vector>")                     # after the last include
    # nothing missing -> None
    assert _try_restore_side_includes(
        "#include <vector>\n#include <string>\nx\n", SIDES) is None
    # no includes at all -> prepended at the top
    out2 = _try_restore_side_includes("int x;\n", SIDES)
    assert out2.startswith("#include")


def test_the_member_inject_is_error_driven_and_sides_sourced():
    merged = (
        "struct ParserCache {\n"
        "    int Other();\n"
        "};\n"
        "int caller(ParserCache& c) { return c.GetTokenizer(); }\n")
    side = (
        "struct ParserCache {\n"
        "    int Other();\n"
        "    Tokenizer* GetTokenizer();\n"
        "};\n")
    err = ("../../../src/parser/parser.cpp:376:15: error: "
           "'struct duckdb::ParserCache' has no member named "
           "'GetTokenizer'")
    out = _try_inject_missing_member(merged, err, [side])
    assert out is not None
    assert "Tokenizer* GetTokenizer();" in out     # verbatim from the side
    assert out.index("GetTokenizer();") < out.index("};")  # inside the struct
    assert out.count("Tokenizer* GetTokenizer();") == 1


def test_the_member_inject_declines_honestly():
    merged = "struct ParserCache {\n    int Other();\n};\n"
    err = "'struct duckdb::ParserCache' has no member named 'GetTokenizer'"
    # the side lacks the declaration too
    assert _try_inject_missing_member(
        merged, err, ["struct ParserCache {\n    int Other();\n};\n"]) is None
    # a non-member error
    assert _try_inject_missing_member(merged, "other error", ["x"]) is None
    # the struct absent from the merge
    assert _try_inject_missing_member(
        "int x;\n", err,
        ["struct ParserCache {\n    Tokenizer* GetTokenizer();\n};\n"]) is None


def test_a_call_line_in_the_side_is_not_a_declaration():
    """S30-49b: the weak guard's failure shape — a CALL line in the
    side ('return c.GetTokenizer();') also contains the member and
    ends with ';' — it must never be injected into the struct."""
    merged = (
        "struct ParserCache {\n"
        "    int Other();\n"
        "};\n"
        "int caller(ParserCache& c) { return c.GetTokenizer(); }\n")
    side_with_call = (
        "struct ParserCache {\n"
        "    int Other();\n"
        "};\n"
        "int caller(ParserCache& c) { return c.GetTokenizer(); }\n")
    err = "'struct duckdb::ParserCache' has no member named 'GetTokenizer'"
    assert _try_inject_missing_member(
        merged, err, [side_with_call]) is None
