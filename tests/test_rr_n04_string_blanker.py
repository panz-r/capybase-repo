"""RR-N-04 (REVIEW-REPORT round 2, CRITICAL): the string blanker's
single-quote alternation crossed newlines — an apostrophe in a comment
paired with an apostrophe LINES later, blanking every code block
between them from the view of ``_brace_delta`` (splice-fault
attribution), the token-set validators, and structural extraction.
The fix line-bounds the single-line alternations; the multi-line
triple-quote forms are untouched.
"""

from __future__ import annotations

from capybase.adapters.abstract_parser import _STRING_LIT_RE
from capybase.adapters.structural import _blank_text_strings

# the report's C shape: two comment apostrophes with a brace-bearing
# if-block between them
_C_APOSTROPHE_TEXT = (
    "int main(void) {\n"
    "    // don't close the socket early\n"
    "    if (fd < 0) {\n"
    "        cleanup();\n"
    "    }\n"
    "    // caller's responsibility\n"
    "    return 0;\n"
    "}\n"
)

# the Rust shape: a lifetime in the signature, a comment apostrophe
# LINES later (the cross-line pairing from &'a to it's erased the
# parameter tail and the opening brace)
_RUST_LIFETIME_TEXT = (
    "fn foo<'a>(x: &'a str) {\n"
    "    let y = x;\n"
    "    // it's fine here\n"
    "    process(y)\n"
    "}\n"
)


def test_c_comment_apostrophes_do_not_blank_between_lines():
    out = _blank_text_strings(_C_APOSTROPHE_TEXT)
    # the if-block's braces and body SURVIVE (the old regex blanked
    # everything from don't to caller's)
    assert "if (fd < 0) {" in out
    assert "cleanup();" in out
    assert out.count("{") == _C_APOSTROPHE_TEXT.count("{")
    assert out.count("}") == _C_APOSTROPHE_TEXT.count("}")


def test_rust_lifetime_does_not_pair_across_lines():
    out = _blank_text_strings(_RUST_LIFETIME_TEXT)
    # the block and body survive; the old regex paired &'a's apostrophe
    # with it's (two lines down) and erased the parameter tail + {
    assert "process(y)" in out
    assert out.count("{") == _RUST_LIFETIME_TEXT.count("{")
    assert out.count("}") == _RUST_LIFETIME_TEXT.count("}")


def test_brace_delta_sees_the_real_braces():
    from capybase.orchestrator import _brace_delta
    # balanced either way — but the OLD code's 0 came from the braces
    # being BLANKED (every real imbalance between the apostrophes was
    # invisible); now the braces are actually counted
    assert _brace_delta(_C_APOSTROPHE_TEXT, "c") == 0
    unbalanced = _C_APOSTROPHE_TEXT.replace("cleanup();", "cleanup(); {")
    assert _brace_delta(unbalanced, "c") == 1


def test_single_line_strings_still_blank():
    out = _blank_text_strings('int x; char c = \'x\'; char *s = "a { b";\n')
    assert "'x'" not in out and '"a { b"' not in out
    assert "int x;" in out
    # the brace inside the string is gone; the code carries none of its own
    assert "{" not in out
    assert _STRING_LIT_RE.search('"a { b"')
    assert _STRING_LIT_RE.search("'x'")
    # a double-quoted string with a raw newline is not a literal in any
    # supported language — it must NOT match across the line
    assert not _STRING_LIT_RE.search('"start\nend"')


def test_triple_quoted_multiline_still_blank():
    text = 'x = """a { b\nc } d"""\ny = 1\n'
    out = _blank_text_strings(text)
    assert "{" not in out and "}" not in out
    assert "y = 1" in out


def test_within_line_apostrophe_pairing_is_the_registered_residual():
    """The KNOWN LIMITATION (registered in the fix): two apostrophes on
    ONE line still pair — Rust `'a, 'b` blanks between them. Bounded
    to that line. A future cure (the canonical-lexer path) must touch
    this pin consciously."""
    out = _blank_text_strings("fn foo<'a, 'b>(x: u8) {\n}\n")
    assert "'a, '" not in out          # the within-line pair blanks
    assert "(x: u8) {" in out          # and nothing beyond it dies


def test_c_backslash_newline_string_splice_still_blanks():
    """RR-N-04-REVIEW (the review's catch): the C backslash-newline
    string splice is LEGAL and the OLD class's \\n admission covered
    it — the first line-bounded cut silently stopped blanking spliced
    strings, leaking their content into the brace/token views. The
    explicit \\\\\\r?\\n alternative restores the crossing; the
    comment-apostrophe bug cannot return through it (the crossing
    requires a backslash first)."""
    spliced = (
        'int main(void) {\n'
        '    const char *s = "start { \\\n'
        '        continued } end";\n'
        '    return 0;\n'
        '}\n'
    )
    out = _blank_text_strings(spliced)
    # the spliced string blanks WHOLE — only the code's own braces
    # remain (the two inside the string do not leak)
    assert out.count("{") == 1 and out.count("}") == 1
    assert "continued } end" not in out
    assert _STRING_LIT_RE.search('"a \\\nb"')
    # and the unbackslashed raw newline still does NOT cross
    assert not _STRING_LIT_RE.search('"start\nend"')
    # the C comment-apostrophe shape stays cured
    out2 = _blank_text_strings(_C_APOSTROPHE_TEXT)
    assert "if (fd < 0) {" in out2
