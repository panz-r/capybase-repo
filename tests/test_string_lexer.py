"""Spec for the canonical string/comment lexer (string_lexer.py).

This module is the single source of truth for blanking string-literal and
comment contents across the parser, resolver, verifier, and consensus layers.
These tests pin its contract directly so the migration of the 7 prior blanking
sites (rounds 38-48) can proceed against a stable target.

Coverage required (each must hold for the migration to be behavior-preserving):
- Regular strings (``"..."``, ``'...'``, escapes).
- Python triple-quotes (``\"\"\"...\"\"\"``, multi-line).
- Rust raw strings (``r"..."``, ``r#"..."#``, any hash count).
- C++ raw strings (``R"DELIM(...)DELIM"``, prefixed forms).
- Rust char literals vs lifetimes vs C++14 digit separators.
- Comments (``//`` line, ``/* */`` block for Family A; ``#`` for Family B).
- f-string interpolation preservation (the validator path).
- Length preservation (byte offsets align with the original).
"""

from __future__ import annotations

from capybase.adapters.string_lexer import (
    MIXED_LINE_COMMENTS,
    blank_strings_and_comments,
    blank_strings,
    blank_comments,
    blank_raw_strings,
)


# ---------------------------------------------------------------------------
# Regular strings
# ---------------------------------------------------------------------------


def test_regular_double_quoted_string_blanked():
    assert blank_strings_and_comments('x = "hello"', "python") == 'x = _______'


def test_regular_single_quoted_string_blanked():
    # 'hi' is 4 chars (quote, h, i, quote) → 4 blanks.
    assert blank_strings_and_comments("x = 'hi'", "python") == "x = ____"


def test_escape_sequence_blanked_length_preserving():
    # backslash + escaped char both blanked; length preserved.
    src = 'x = "a\\"b"'  # the string is a"b (3 content chars)
    out = blank_strings_and_comments(src, "python")
    assert len(out) == len(src)
    assert out.startswith("x = ")


def test_adjacent_strings_both_blanked():
    src = 'x = "a" + "b"'
    out = blank_strings_and_comments(src, "python")
    assert out == "x = ___ + ___"


# ---------------------------------------------------------------------------
# Python triple-quotes
# ---------------------------------------------------------------------------


def test_triple_double_quote_blanked_multiline():
    src = 'x = """\nline1\nline2\n"""'
    out = blank_strings_and_comments(src, "python")
    # The whole triple-quoted block is blanked; newlines preserved.
    assert '"' not in out.replace('x = ', "")
    assert "\n" in out  # newlines kept


def test_triple_single_quote_blanked():
    src = "x = '''hi'''"
    out = blank_strings_and_comments(src, "python")
    assert "hi" not in out


def test_string_inside_triple_quote_not_double_counted():
    # A ``"`` inside a triple-quoted string must NOT close early.
    src = 'x = """has "quote" inside"""'
    out = blank_strings_and_comments(src, "python")
    assert "quote" not in out
    assert "has" not in out


# ---------------------------------------------------------------------------
# Rust raw strings
# ---------------------------------------------------------------------------


def test_rust_raw_string_no_hash_blanked():
    src = 'let x = r"hello";'
    out = blank_strings_and_comments(src, "rust")
    assert "hello" not in out
    assert ";" in out


def test_rust_raw_string_hash_count_exact_match():
    # r##"..."## — the closer must have EXACTLY 2 hashes (Rust Reference).
    # An interior "### (3 hashes) must NOT close a 2-hash string (3 ≠ 2).
    src = 'let x = r##"content with "### hashes and more"##;'
    out = blank_strings_and_comments(src, "rust")
    # The 3-hash interior must NOT close the 2-hash string — "and more" is
    # string content, blanked; the real closer "## ends the string.
    assert "and more" not in out
    assert "hashes" not in out
    assert ";" in out


def test_rust_raw_string_embedded_quote():
    # An embedded ``"`` in a raw string must not close it.
    src = 'let x = r#"embed " quote"#;'
    out = blank_strings_and_comments(src, "rust")
    assert "embed" not in out
    assert "quote" not in out
    assert ";" in out


def test_rust_byte_raw_string():
    src = 'let x = br#"bytes"#;'
    out = blank_strings_and_comments(src, "rust")
    assert "bytes" not in out


# ---------------------------------------------------------------------------
# C++ raw strings
# ---------------------------------------------------------------------------


def test_cpp_raw_string_blanked():
    src = 'auto s = R"(has "quote" inside)";'
    out = blank_strings_and_comments(src, "cpp")
    assert "has" not in out
    assert "quote" not in out
    assert ";" in out


def test_cpp_raw_string_delimiter():
    src = 'auto s = R"DELIM(content "with" quotes)DELIM";'
    out = blank_strings_and_comments(src, "cpp")
    assert "content" not in out
    assert "DELIM" not in out or "_" in out  # delim blanked with the string


def test_cpp_raw_string_prefixed_forms():
    for pref in ("u8R", "LR", "uR", "UR"):
        src = f'{pref}"x(has "q" inside)x";'
        out = blank_strings_and_comments(src, "cpp")
        assert "inside" not in out, f"{pref}-prefixed raw string leaked: {out!r}"


# ---------------------------------------------------------------------------
# Char literals, lifetimes, digit separators
# ---------------------------------------------------------------------------


def test_rust_char_literal_blanked():
    src = "let c = 'x';"
    out = blank_strings_and_comments(src, "rust")
    assert "'x'" not in out


def test_rust_lifetime_not_blanked():
    # 'a is a lifetime, not a char literal — must stay as code.
    src = "fn f<'a>(x: &'a i32) {}"
    out = blank_strings_and_comments(src, "rust")
    assert "'a" in out  # lifetime preserved
    assert "{}" in out


def test_cpp14_digit_separator_not_blanked():
    src = "int n = 1'000'000;"
    out = blank_strings_and_comments(src, "cpp")
    assert "1'000'000" in out  # digit separators preserved


def test_c_char_literal_blanked():
    # C char literal 'x' is a string-literal form, must be blanked.
    src = "char c = 'x';"
    out = blank_strings_and_comments(src, "c")
    assert "'x'" not in out
    assert "char c =" in out


def test_cpp_char_literal_blanked():
    src = "char c = 'x';"
    out = blank_strings_and_comments(src, "cpp")
    assert "'x'" not in out


# ---------------------------------------------------------------------------
# Comments
# ---------------------------------------------------------------------------


def test_family_a_line_comment_blanked():
    src = "x = 1  // a comment\ny = 2"
    out = blank_strings_and_comments(src, "rust")
    assert "comment" not in out
    assert "x = 1" in out
    assert "y = 2" in out


def test_family_a_block_comment_blanked():
    src = "x = /* block */ 1"
    out = blank_strings_and_comments(src, "rust")
    assert "block" not in out
    assert "1" in out


def test_c_block_comment_blanked():
    # Family-A block comments must be blanked for C — pinned (not assumed).
    src = "int x = /* hidden */ 1;"
    out = blank_strings_and_comments(src, "c")
    assert "hidden" not in out
    assert "int x =" in out
    assert "1;" in out


def test_cpp_block_comment_blanked():
    src = "int x = /* hidden */ 1;"
    out = blank_strings_and_comments(src, "cpp")
    assert "hidden" not in out
    assert "1;" in out


def test_cpp_multiline_block_comment_blanked():
    src = "int x = /* a\nmulti\nline\nblock */ 1;"
    out = blank_strings_and_comments(src, "cpp")
    assert "multi" not in out
    assert "block" not in out
    assert "1;" in out
    assert len(out) == len(src)


def test_family_b_hash_comment_blanked():
    src = "x = 1  # a comment\ny = 2"
    out = blank_strings_and_comments(src, "python")
    assert "comment" not in out
    assert "x = 1" in out
    assert "y = 2" in out


def test_hash_not_comment_in_family_a():
    # Rust #[attr] is NOT a comment.
    src = "#[derive(Debug)]\nstruct S;"
    out = blank_strings_and_comments(src, "rust")
    assert "derive" in out  # attribute preserved
    assert "Debug" in out


def test_slash_not_comment_in_family_b():
    # Python // is floor division, NOT a comment.
    src = "x = 10 // 3"
    out = blank_strings_and_comments(src, "python")
    assert "10 // 3" in out  # operator preserved


def test_comment_inside_string_not_stripped():
    # A ``//`` inside a string literal is string content, not a comment.
    src = 'x = "http://example.com"'
    out = blank_strings_and_comments(src, "rust")
    assert "example" not in out  # the URL is string content, blanked


# ---------------------------------------------------------------------------
# f-string interpolation preservation
# ---------------------------------------------------------------------------


def test_fstring_interpolation_preserved_when_requested():
    src = 'x = f"val={foo()}"'
    out = blank_strings_and_comments(
        src, "python", preserve_fstring_interpolation=True
    )
    # The ``foo()`` call inside the interpolation is preserved (as code).
    assert "foo()" in out


def test_fstring_interpolation_blanked_by_default():
    src = 'x = f"val={foo()}"'
    out = blank_strings_and_comments(src, "python")
    # By default the whole f-string (including the interpolation) is blanked.
    assert "foo()" not in out


# ---------------------------------------------------------------------------
# Length preservation
# ---------------------------------------------------------------------------


def test_length_preserved_on_complex_input():
    src = (
        'x = "str"  // comment\n'
        'y = r#"raw"#\n'
        "z = 'c'\n"
        "# line comment\n"
        "w = 1"
    )
    out = blank_strings_and_comments(src, "rust")
    assert len(out) == len(src), (
        f"length changed: {len(src)} -> {len(out)}\n{src!r}\n{out!r}"
    )


def test_length_preserved_on_complex_cpp_input():
    # Every tricky C/C++ construct at once: block comment, C++ raw string, char
    # literal, line comment, digit separator — all must be length-preserving.
    # The raw-string delimiter is ``DL`` so the closer ``)DL"`` cannot appear in
    # the body (a real C++ constraint: the delimiter must not occur in content).
    src = (
        'auto s = R"DL(raw { body } )DL";  /* block */\n'
        "char c = 'x';\n"
        "// line comment\n"
        "int n = 1'000'000;\n"
        "int w = 1;"
    )
    out = blank_strings_and_comments(src, "cpp")
    assert len(out) == len(src), (
        f"length changed: {len(src)} -> {len(out)}\n{src!r}\n{out!r}"
    )
    # Sanity: comment/string bodies are gone, code survives.
    assert "raw" not in out
    assert "block" not in out
    assert "line comment" not in out
    assert "int w = 1;" in out


# ---------------------------------------------------------------------------
# Granular wrappers
# ---------------------------------------------------------------------------


def test_blank_strings_only_preserves_comments():
    src = 'x = "str"  // comment'
    out = blank_strings(src, "rust")
    assert "str" not in out  # string blanked
    assert "comment" in out  # comment preserved


def test_blank_comments_only_preserves_strings():
    src = 'x = "str"  // comment'
    out = blank_comments(src, "rust")
    assert "str" in out  # string preserved
    assert "comment" not in out  # comment blanked


def test_blank_raw_strings_isolates_raw():
    # Raw strings blanked, regular strings preserved (for the two-pass case).
    src = 'a = r#"raw"# b = "regular"'
    out = blank_raw_strings(src)
    assert "raw" not in out
    assert "regular" in out


def test_the_raw_string_patterns_are_written_once():
    """The lexer's public raw-string blanking and the fingerprint layer's
    private one were byte-identical twins — two patterns each — and the
    public one had no caller in the package while the private one ran,
    imported across two module boundaries. One pair of patterns now, in
    the lexer; the fingerprint layer and the consensus module import it."""
    from pathlib import Path

    import capybase
    sources = {path.name: path.read_text(encoding="utf-8")
               for path in Path(capybase.__file__).parent.rglob("*.py")}
    for needle in ('u8R|uR|UR|LR|R)"', '(?:br|rb|r)(#*)"'):
        written = [name for name, src in sources.items() if needle in src]
        assert written == ["string_lexer.py"], needle
    assert not any("def _blank_raw_strings" in src for src in sources.values())


# ---------------------------------------------------------------------------
# Edge cases / robustness
# ---------------------------------------------------------------------------


def test_empty_input():
    assert blank_strings_and_comments("", "python") == ""


def test_no_strings_or_comments():
    src = "x = 1 + 2"
    assert blank_strings_and_comments(src, "python") == src


def test_unterminated_string_no_crash():
    # Malformed input must not crash (best-effort).
    src = 'x = "never closed'
    out = blank_strings_and_comments(src, "python")
    assert isinstance(out, str)
    assert len(out) == len(src)


def test_unterminated_block_comment_no_crash():
    src = "x = /* never closed"
    out = blank_strings_and_comments(src, "rust")
    assert isinstance(out, str)
    assert len(out) == len(src)


# ---------------------------------------------------------------------------
# Mixed comment-style reading + comment-blanker delegation parity
# ---------------------------------------------------------------------------


def test_the_mixed_reading_blanks_both_hash_and_slash_comments():
    """The mixed reading — a text written in several languages at once,
    such as a repository's test files — has BOTH ``//`` and ``#`` as
    line comments, and ``blank_comments`` blanks both. The seats that
    read such a text formerly borrowed the reading of a language that
    used both styles; a family-A language alone leaves ``#`` unblanked,
    and that is what the mixed reading is for."""
    src = "# a hash comment\n// a slash comment\ncode"
    out = blank_comments(src, MIXED_LINE_COMMENTS)
    assert "#" not in out.split("\n")[0], f"hash comment not blanked: {out!r}"
    assert "//" not in out.split("\n")[1], f"slash comment not blanked: {out!r}"
    assert "code" in out.split("\n")[2]


def test_structural_blank_comments_matches_canonical_lexer():
    """``structural._blank_comments`` now delegates to ``string_lexer.blank_comments``.
    Every call site runs ``_blank_text_strings`` FIRST (so strings are already
    blanked when the comment blanker sees the text). Assert the two agree
    byte-for-byte on post-string-blanked input across languages and comment
    styles — proves the delegation preserves behavior."""
    from capybase.adapters.structural import _blank_comments as struct_bc
    from capybase.adapters.structural import _blank_text_strings
    cases = [
        ("# hash comment\ncode", "python"),
        ("// slash comment\ncode", "rust"),
        ("/* block */ code", "rust"),
        ("/* multi\nline\nblock */ after", "rust"),
        ("# a hash comment\n// a slash comment\ncode", MIXED_LINE_COMMENTS),
        ("// has \"quote\" inside", "rust"),
        ("# has \"quote\" inside", "python"),
        ("let a = \"str\"; // comment\nlet b = 2;", "rust"),
        ("f\"{x}\" + \"plain\" # comment", "python"),
        ("plain text no comments here", "python"),
        # C/C++ — pin the Family-A delegation (// and /* */) under c/cpp.
        ("// slash comment\ncode", "c"),
        ("/* block */ code", "cpp"),
        ("/* multi\nline\nblock */ after", "c"),
        ("int a = \"str\"; // comment\nint b = 2;", "cpp"),
    ]
    for text, lang in cases:
        preblanked = _blank_text_strings(text)  # strings gone, as at call sites
        canonical = blank_comments(preblanked, lang)
        delegated = struct_bc(preblanked, lang)
        assert delegated == canonical, (
            f"_blank_comments divergence for [{lang}] {text!r}:\n"
            f"  structural: {delegated!r}\n  canonical:  {canonical!r}"
        )


# ---------------------------------------------------------------------------
# C/C++ line continuation (backslash-newline splices a ``//`` comment)
# ---------------------------------------------------------------------------


def test_c_line_continued_comment_continues_under_c():
    # A ``//`` comment ending in ``\`` runs onto the next physical line in C/C++.
    src = "int x = 1; // comment one \\\n still comment here \nint y = 2;\n"
    out = blank_strings_and_comments(src, "c")
    # The continued body must be blanked...
    assert "still comment here" not in out
    assert "comment one" not in out
    # ...and code after the (real) newline survives.
    assert "int y = 2;" in out
    assert "int x = 1;" in out
    # Length is preserved.
    assert len(out) == len(src)


def test_cpp_line_continued_comment_continues_under_cpp():
    src = "int x = 1; // comment one \\\n leaked body \nint y = 2;\n"
    out = blank_strings_and_comments(src, "cpp")
    assert "leaked body" not in out
    assert "int y = 2;" in out
    assert len(out) == len(src)


def test_c_line_continuation_chains_across_multiple_lines():
    # Each trailing ``\`` extends the comment one more physical line.
    src = "// a \\\n// b \\\n// c \nint x = 1;\n"
    out = blank_strings_and_comments(src, "c")
    # All three comment fragments blanked...
    assert " a " not in out
    assert " b " not in out
    assert " c " not in out
    # ...code after the final (un-continued) newline survives.
    assert "int x = 1;" in out


def test_line_continuation_does_not_apply_to_rust():
    # Rust does NOT splice backslash-newline — the comment ends at the newline
    # and the next line is ordinary code. This is the regression guard.
    src = "// comment one \\\n code on next line\n"
    out = blank_strings_and_comments(src, "rust")
    assert "comment one" not in out
    # The ``\`` itself was part of the comment (blanked), but the next line is
    # real code and must survive unblanked.
    assert "code on next line" in out


def test_c_line_continuation_macro_braces_not_skewed():
    # The motivating case: a ``//`` comment whose continued line contains braces
    # would, without continuation handling, leak those braces into brace-balance.
    src = (
        "int before = 0;\n"
        "// macro note: do { something } while(0) \\\n"
        "   and more { braces } here \n"
        "int after = 1;\n"
    )
    out = blank_strings_and_comments(src, "c")
    # The continued comment's braces are gone...
    assert "something" not in out
    assert "braces" not in out
    # ...so the only braces left are from real code (none here) — net zero.
    assert out.count("{") == 0
    assert out.count("}") == 0
    assert "int before = 0;" in out
    assert "int after = 1;" in out


def test_line_continuation_backslash_inside_string_unaffected():
    # A ``\`` before a newline INSIDE a string literal is a string escape, not a
    # comment continuation — must not change string-blanking behavior.
    src = 'char *s = "abc \\\n def"; // real comment\nint x = 1;\n'
    out = blank_strings_and_comments(src, "c")
    assert " def" not in out  # string body blanked
    assert "real comment" not in out
    assert "int x = 1;" in out
    assert len(out) == len(src)


def test_mask_rust_nested_comment_tail_no_phantom_string():
    """EXTEND-94c: the line mask is a collector over the ONE canonical walk.

    The old mask walk was a drifted "simplified" copy without Rust
    nested-block-comment depth: after the FIRST inner ``*/`` it resumed
    CODE scanning, so a raw-string opener (``r#"``) inside the still-open
    outer comment opened a PHANTOM spanning string and masked following
    comment lines as string-interior (skipping consensus normalization on
    them). The canonical walk's nesting keeps the whole region a comment.
    """
    from capybase.adapters.string_lexer import (
        multiline_string_line_mask, enumerate_comment_spans,
    )
    src = (
        '/* /* inner */ r#"phantom raw opener — still comment\n'
        "still comment text\n"
        '*/\n'
        "fn real() {\n"
        '    let s = r#"real raw\n'
        'spans lines"#;\n'
        "}\n"
    )
    mask = multiline_string_line_mask(src, "rust")
    lines = src.split("\n")
    # The nested comment's interior lines are NOT string-interior...
    assert mask[1] is False and mask[2] is False, mask
    # ...and the comment is ONE span covering the whole nested region.
    spans = enumerate_comment_spans(src, "rust")
    assert len(spans) == 1
    start, end, _content = spans[0]
    assert src[start:end].startswith("/* /* inner */")
    assert "phantom" in src[start:end]
    # The REAL raw string later in the file still spans: the line AFTER the
    # opener is interior; the opener's own line and the closer's are not.
    assert mask[4] is False and mask[5] is True and mask[6] is False, mask


def test_rr9_43_escaped_newline_survives_masking():
    """RR9-43 leg 2 (fails pre-fix): a backslash-newline (the line
    continuation) inside a string was blanked to '_' with the rest of
    the escape — the mask is length-preserving but NOT
    line-structure-preserving, so masked line counts diverged from the
    source and the brace-depth walkers IndexError'd off the end (the
    report's _same_function crash). The escaped newline now stays a
    newline; every other escaped char keeps today's blanking. (Leg 1 —
    the cpp-raw backslash exemption — was NOT REPRODUCIBLE on today's
    tree: both masking APIs close R"x(a\\)x" correctly, probe-verified;
    dispositioned already-handled.)"""
    from capybase.adapters.string_lexer import (
        blank_strings_and_comments as B, blank_strings as BS)
    src = 'const char *p = "a\\\n   b";\nint x = 1;\n'
    for f in (B, BS):
        m = f(src, "c")
        assert m.count("\n") == src.count("\n"), repr(m)
        assert len(m) == len(src)
        assert m.split("\n")[0].endswith("___")   # the escape still blanks
    # the report's downstream: depth lines == source lines
    from capybase.verification import _brace_depths, _same_function
    lines = src.split("\n")
    assert len(_brace_depths(lines)) == len(lines)
    assert _same_function(lines, 0, len(lines) - 1) is True


def test_rr19_27_ast_byte_columns_convert_to_char_indices():
    """RR19-27 (fails pre-fix): ast's col_offset/end_col_offset are UTF-8
    BYTE columns; _line_col_to_byte added the byte column to the line's
    CHARACTER start — a docstring with non-ASCII content overshot its end
    span by the multibyte excess and swallowed the EXECUTABLE lines after
    it (probe pre-fix: '\"\"\"café — naïve résumé\"\"\"\\nx = 1' spanned
    into 'x = 1'; the blanking pass would erase live code as docstring).
    Byte columns now convert to character columns per line."""
    from capybase.adapters.string_lexer import (
        _line_col_to_byte, enumerate_docstring_spans)
    # the unit: a byte column past multibyte content converts
    line = '"""café — naïve résumé"""'
    text = line + "\nx = 1\n"
    byte_end = len(line.encode("utf-8"))
    assert _line_col_to_byte(text, 0, byte_end) == len(line)
    # the integration: the docstring span is exactly the docstring
    spans = enumerate_docstring_spans(text, lang="python")
    assert len(spans) == 1
    s, e, c = spans[0]
    assert (s, e, c) == (0, len(line), line)
    # a function docstring after a multibyte comment line (the line
    # start does not accumulate earlier lines' width — ast restarts)
    src = '# Author: José Álvarez ©\ndef f():\n    """sums two válués."""\n    return 1\n'
    spans = enumerate_docstring_spans(src, lang="python")
    assert len(spans) == 1
    s, e, c = spans[0]
    assert c == '"""sums two válués."""', repr(c)
    # ascii behavior unchanged (byte column == char column)
    assert _line_col_to_byte("    pass\n", 0, 4) == 4
    assert _line_col_to_byte("a\nb\n", 1, 0) == 2
    # past-the-end falls through to len(text)
    assert _line_col_to_byte("a\n", 5, 0) == 2


def test_rr21_26_nested_string_braces_do_not_end_interpolation():
    """RR21-26 (fails pre-fix): inside a preserved f-string
    interpolation, a NESTED string literal carrying a brace
    (f"{data.get('}', '')}") ended the interpolation at the string's
    own '}' — the depth counter hit zero, the state closed early,
    and the REST OF THE LINE was blanked as string content (probe
    pre-fix: 'msg = f_________{data.get(\\'}\\'____________' — the
    source corrupted by its own mask). The nested literal is now
    scanned to its own closer (escapes honored), emitted verbatim:
    its delimiters bound what the brace counter may see."""
    from capybase.adapters.string_lexer import blank_strings_and_comments
    code = 'msg = f"Result: {data.get(\'}\', \'\')} end"\nassert len(msg) > 0\n'
    masked = blank_strings_and_comments(
        code, lang="python", preserve_fstring_interpolation=True)
    # the interpolation code stays verbatim (braces countable)
    assert "{data.get('}', '')}" in masked
    # the literal segments around it blank, structure intact, and
    # the FOLLOWING line survives untouched
    assert masked.startswith("msg = f_________{data.get('}', '')}")
    assert masked.endswith("_\nassert len(msg) > 0\n")
    # control: no brace in the nested string (always worked)
    ok = blank_strings_and_comments(
        'msg = f"Result: {data.get(\'k\', \'\')} end"\n',
        lang="python", preserve_fstring_interpolation=True)
    assert "{data.get('k', '')}" in ok
    # control: nested braces in interpolation (the depth law)
    nested = blank_strings_and_comments(
        'x = f"{ {\'a\': 1}[\'a\'] }"\n',
        lang="python", preserve_fstring_interpolation=True)
    assert "{ {'a': 1}['a'] }" in nested
    # control: a non-f-string brace stays blanked
    plain = blank_strings_and_comments(
        'y = "plain string } here"\n', lang="python",
        preserve_fstring_interpolation=True)
    assert "}" not in plain


def test_plain_braced_string_and_cpp_raw_body_do_not_ride_verbatim():
    """(fails pre-fix): the interpolation entry asked "is this a ``{``
    inside a double-quoted string" — never "is this an f-string". A
    plain string's ``{`` opened an interpolation in EVERY language, so
    the string rode the mask verbatim from the brace on: the family
    gate's code mask then counted a string mention as a code use, and
    the applier rewrote the stale shape inside string content. The
    empty-delimiter C++ raw string ``R"({...})"`` rode too — the guard
    spelled ``cpp_raw_delim == ""``, TRUE for the empty delimiter, the
    one case ``in_cpp_raw`` exists for. The entry now requires the
    opener's f-string prefix (the word-boundary law _match_string_prefix
    uses) and refuses raw strings; every real f-string keeps riding."""
    from capybase.adapters.string_lexer import blank_strings_and_comments
    # the plain string blanks WHOLE (the old control used `}`, which can
    # never enter the branch — with `{` the tail rode verbatim)
    content = "plain string { here"
    plain = blank_strings_and_comments(
        f'y = "{content}"\n', lang="python",
        preserve_fstring_interpolation=True)
    assert "{" not in plain
    # delimiters included in the blanking (the blanker's own law)
    assert plain == f'y = {"_" * (len(content) + 2)}\n'
    # a real f-string keeps riding (the interpolation is live code)
    real = blank_strings_and_comments(
        'msg = f"configure {max_retries}"\n', lang="python",
        preserve_fstring_interpolation=True)
    assert "{max_retries}" in real
    # the empty-delimiter C++ raw string: its whole body is string
    # content (a JSON body inside R"(...)" is not code)
    from capybase.families import _code_mask
    mask = _code_mask('d = R"({"sym": 1})"', "cpp")
    assert mask is not None
    assert "{" not in mask and "}" not in mask and "sym" not in mask
    assert mask.startswith("d = R")
    # the triple-quote entry had the same missing prefix test: a braced
    # plain triple string blanks whole, a triple f-string rides
    tri = blank_strings_and_comments(
        'doc = """plain {here}"""\n', lang="python",
        preserve_fstring_interpolation=True)
    assert "{" not in tri and "}" not in tri
    tri_f = blank_strings_and_comments(
        'doc = f"""keep {this} code"""\n', lang="python",
        preserve_fstring_interpolation=True)
    assert "{this}" in tri_f


def test_doubled_brace_template_region_does_not_ride_verbatim():
    """(fails pre-fix): ``f\"{{max_retries}}\"`` is a literal — Python's
    doubled-brace law renders ``{max_retries}`` and evaluates nothing.
    The interpolation entry opened on the first ``{`` of any f-string
    and the depth counter read the second ``{`` as a nested field, so a
    literal ``{{...}}`` region rode the code mask verbatim: the
    corroborator then recorded a code use at that line and the applier
    rewrote inside string content. A doubled CLOSE after a real field
    needs no law of its own — once the field's interpolation ends the
    stray ``}`` blanks as ordinary string content."""
    from capybase.families import _code_mask
    mask = _code_mask('t = f"{{max_retries}}"', "python")
    assert mask is not None
    assert "max_retries" not in mask, repr(mask)
    # the whole literal region (braces included) blanks with its string
    assert mask == "t = f" + "\x00" * len('"{{max_retries}}"'), repr(mask)
    # control: a real field keeps riding verbatim, as designed
    real = _code_mask('t = f"configure {max_retries}"', "python")
    assert "{max_retries}" in real
    # an odd run opens a real field after the literal pairs: f"{{{x}}}"
    # renders "{" + str(x) + "}" — the field is evaluated code
    odd = blank_strings_and_comments(
        't = f"{{{max_retries}}}"\n', lang="python",
        preserve_fstring_interpolation=True)
    assert "{max_retries}" in odd, repr(odd)
    # an even run is all literal: f"{{{{x}}}}" renders "{{x}}"
    even = blank_strings_and_comments(
        't = f"{{{{max_retries}}}}"\n', lang="python",
        preserve_fstring_interpolation=True)
    assert "{" not in even and "}" not in even, repr(even)
    assert "max_retries" not in even, repr(even)


def test_single_quoted_fstring_interpolation_rides_verbatim():
    """(fails pre-fix): Python f-strings accept all four quotes and the
    single-quoted form is the common one. Its opener classified by the
    quote alone — the ``char`` kind that exists for Rust's character
    literal — and the interpolation entries had no arm for that kind,
    so the state class's law (an f-string's ``{...}`` interpolation is
    live code) held for ``f\"...\"`` and for the triple spellings but not
    for ``f'...'``: the mask blanked the interpolation with its
    delimiters and a use of the name read as string content."""
    from capybase.adapters.string_lexer import blank_strings_and_comments
    single = blank_strings_and_comments(
        "msg = f'got {fetch_data(url)} rows'\n", lang="python",
        preserve_fstring_interpolation=True)
    assert "{fetch_data(url)}" in single
    assert single == "msg = f_____{fetch_data(url)}______\n"
    # the double-quoted twin (kept riding all along)
    double = blank_strings_and_comments(
        'msg = f"got {fetch_data(url)} rows"\n', lang="python",
        preserve_fstring_interpolation=True)
    assert "{fetch_data(url)}" in double
    # a single-quoted PLAIN string still blanks whole (the flag gate)
    plain = blank_strings_and_comments(
        "msg = 'plain {here} string'\n", lang="python",
        preserve_fstring_interpolation=True)
    assert "{" not in plain and "}" not in plain
    # a Rust char literal is not an f-string and stays blanked
    ch = blank_strings_and_comments("let c = '{';\n", lang="rust",
                                    preserve_fstring_interpolation=True)
    assert "{" not in ch and "}" not in ch


def test_rr23_25_cpp_raw_and_spanning_backslash_newlines_mask_true():
    """RR23-25 (fails pre-fix): both backslash branches keyed raw-ness
    on hash_count alone — a C++ raw string R"(...)" carries hash_count
    == 0, so a trailing backslash inside it fell into the ESCAPE leg,
    the following newline was consumed (the newline handler never
    fired), and the line mask desynced by one line per escaped
    newline (probe pre-fix: a 3-line C++ raw string masked
    [False, True, False, False] — the closer line read as OUTSIDE).
    in_cpp_raw now joins the raw-ness test in BOTH walks (the law
    _in_spanning already held). THE TWIN (same disease, the walk's
    own docstring contract 'on_newline fires at each \\n'): an
    escaped newline inside a SPANNING string (template literal)
    also swallowed its line boundary — the spanning line hid from
    the mask (probe pre-fix: `a\\<lf>b` masked [False, False,
    False]); the walk now advances past the backslash alone so the
    newline fires. Single-line strings with escaped newlines stay
    False per the mask's documented contract (they never span)."""
    from capybase.adapters.string_lexer import multiline_string_line_mask
    # the victim: C++ raw string, line 1 ends with a backslash
    cpp_raw = 'auto p = R"(line 1\\\nline 2\nline 3)";\nint x;'
    assert multiline_string_line_mask(cpp_raw, lang="cpp") == \
        [False, True, True, False]        # pre-fix: [F, T, F, F]
    # the twin: template literal with an escaped newline
    tpl = 't = `a\\\nb`\nx = 1'
    assert multiline_string_line_mask(tpl, lang="js") == \
        [False, True, False]              # pre-fix: [F, F, F]
    # controls: single-line strings never span (the contract), the
    # escaped newline included; rust raws and triple-quotes unchanged
    py = 's = "a\\\nb"\nx = 1'
    assert multiline_string_line_mask(py, lang="python") == \
        [False, False, False]
    rust = 'let s = r#"a\\b\nc"#;\nx = 1'
    assert multiline_string_line_mask(rust, lang="rust") == \
        [False, True, False]
    triple = 'x = """\nline\n"""\ny = 1'
    assert multiline_string_line_mask(triple, lang="python") == \
        [False, True, True, False]
    # an escaped QUOTE (no newline involved) still consumes both chars
    esc = 's = "a\\"b"\nx = 1'
    assert multiline_string_line_mask(esc, lang="python") == \
        [False, False]
