"""S28-241.3 (queue item 7) — the line_replace attribution guards.

The 0127 regression: an era-mix member error whose message pointed at
an included file anchored the BUFFER's line 1, and the rung replaced
the file's first line with an unrelated function header — garbage the
compile gate then rejected, wasting the round. Three guards:

(a) the error's file:line:col must name THE CONFLICT FILE (stem
    match) — included-header/sibling-file errors skip the rung;
(b) the anchor is that error's own line;
(c) the replacement must share a token skeleton with the replaced
    line (the ratio floor alone admitted dissimilar lines).
"""

from __future__ import annotations

from capybase.verification import (
    _token_skeleton_ok,
    find_replacement_line,
)

# The 0127 shape, minimized: a 3-line buffer whose line 1 is an
# include; the error text names an INCLUDED header's line 1.
_BUFFER = (
    "#include <vector>\n"
    "int counter = 0;\n"
    "void f() {}\n"
)
_HEADER_ERROR = (
    "/tree/src/peg/autocomplete_core.cpp:209:31: error: 'class duckdb::"
    "shared_ptr<duckdb::CompiledGrammar>' has no member 'GetTokenizer';"
    " /tree/include/duckdb/format.h:1:1: note: expanded from here"
)


def test_guard_a_header_error_never_anchors_the_buffer():
    """(a): the only line-1 match names ANOTHER file — the rung declines
    instead of replacing the buffer's first line."""
    assert find_replacement_line(
        _BUFFER, _HEADER_ERROR, "cpp",
        "vector<AutoCompleteSuggestion> GenerateAutoCompleteSuggestions();\n",
        file_path="/tree/src/peg/autocomplete_core.cpp",
    ) is None


def test_guard_b_anchor_is_the_conflict_files_own_line():
    """(b): a conflict-file error anchors ITS line, not a first-match
    from another file's include chain."""
    buffer = "int a = 0;\nint counter = x y;\nint b = 1;\n"
    error = (
        "/tree/include/duckdb/format.h:36:5: note: here\n"
        "/tree/src/peg/thing.cpp:2:16: error: expected ';' before 'y'"
    )
    parent = "int counter = x + y;\n"
    got = find_replacement_line(
        buffer, error, "cpp", parent,
        file_path="/tree/src/peg/thing.cpp")
    assert got is not None
    idx, replacement = got
    assert idx == 1  # the error's own line (0-based)
    assert replacement == "int counter = x + y;"


def test_guard_c_token_skeleton_declines_dissimilar_pairs():
    """(c): the ratio floor alone passed a function header for a
    comment/include line; the skeleton floor declines it."""
    assert not _token_skeleton_ok(
        "#include <vector>",
        "vector<AutoCompleteSuggestion> GenerateAutoCompleteSuggestions();")


def test_token_skeleton_passes_true_counterparts():
    # a use-site swap shares the call symbol
    assert _token_skeleton_ok(
        "cache.GetTokenizer(behavior)",
        "grammar->GetTokenizer(behavior)")
    # a syntax fix shares nearly everything
    assert _token_skeleton_ok(
        "int counter = x y;",
        "int counter = x + y;")
    # empty-token lines never pass
    assert not _token_skeleton_ok("123 456", "789 012")


def test_legitimate_replacement_still_fires():
    """The guards must not kill the rung's real work: a conflict-file
    error whose counterpart line exists in a side still replaces."""
    buffer = "void f() {}\nint flags = SET_FLAGS(1);\nvoid g() {}\n"
    error = "/tree/src/util.cpp:2:17: error: type defaults to 'int'"
    parent = "static int flags = SET_FLAGS(1);\n"
    got = find_replacement_line(
        buffer, error, "c", parent,
        file_path="/tree/src/util.cpp")
    assert got == (1, "static int flags = SET_FLAGS(1);")


def test_rr15_38_header_error_never_anchors_the_source_file():
    """RR15-38: the attribution guard matched files by EXTENSION-STRIPPED
    stem, so an error in an included header (lexer.h:1) matched the
    conflict file (lexer.c), anchored its line 1, and the rung replaced
    an innocent line in the SOURCE with parent text (probe pre-fix:
    (0, 'int good_fn(unsigned x) {') — live). The exact basename
    (extension kept) is the law: header and implementation are
    different files."""
    from capybase.verification import find_replacement_line

    buffer = "int good_fn(void) {\n    return 1;\n}\n"
    parent = "int good_fn(unsigned x) {\n    return 2;\n}\n"
    # victim: the diagnostic names the HEADER, not the conflict file
    assert find_replacement_line(
        buffer, "src/lexer.h:1:1: error: type defaults to 'int'",
        "c", parent, file_path="src/lexer.c") is None
    # .hpp/.hxx shapes decline identically
    assert find_replacement_line(
        buffer, "inc/lexer.hpp:1:1: error: x", "c", parent,
        file_path="src/lexer.cpp") is None
    # controls: the error naming the conflict file itself still anchors
    r = find_replacement_line(
        buffer, "src/lexer.c:1:1: error: type defaults to 'int'",
        "c", parent, file_path="src/lexer.c")
    assert r == (0, "int good_fn(unsigned x) {")
    # ...including compiler path drift and case drift
    assert find_replacement_line(
        buffer, "lexer.c:1:1: error: type defaults to 'int'",
        "c", parent, file_path="src/lexer.c") == r
    assert find_replacement_line(
        buffer, "SRC/LEXER.C:1:1: error: type defaults to 'int'",
        "c", parent, file_path="src/lexer.c") == r
    # a different stem was already declined — frozen
    assert find_replacement_line(
        buffer, "src/other.h:1:1: error: type defaults to 'int'",
        "c", parent, file_path="src/lexer.c") is None


def test_find_replacement_line_refuses_early_return_ahead_of_live_code():
    """php-history-0076: find_replacement_line replaced an assignment
    (`*dest = is_truthy(arg);`) with an unconditional `return is_truthy(arg);`
    from the other parent right before an exception-handling `if` block,
    making the check unreachable dead code while still compiling. Replacing a
    non-exiting statement with an unconditional return/break/continue/goto/
    throw when executable code follows in the same block must be refused."""
    buf = (
        "int parse_flag(int arg) {\n"
        "    if (arg) {\n"
        "        *dest = is_truthy(arg);\n"
        "        if (has_error()) {\n"
        "            return -1;\n"
        "        }\n"
        "    }\n"
        "    return 0;\n"
        "}\n"
    )
    parent = (
        "int parse_flag(int arg) {\n"
        "    if (arg) {\n"
        "        return is_truthy(arg);\n"
        "    }\n"
        "    return 0;\n"
        "}\n"
    )
    err = "src/api.c:3:10: error: 'dest' undeclared (first use in this function)"
    assert find_replacement_line(
        buf, err, "c", parent, file_path="src/api.c") is None

    # A live C statement may BEGIN with '*' — the follower scan read a
    # dereference for a comment's continuation (the skip list it copied
    # from the declaration scanner), saw the block as ended, and admitted
    # the jump over it; the next dereference became dead in a buffer that
    # still compiles.
    buf_deref = (
        "int parse_flag(int arg) {\n"
        "    if (arg) {\n"
        "        *dest = is_truthy(arg);\n"
        "        *out = 2;\n"
        "    }\n"
        "    return 0;\n"
        "}\n"
    )
    assert find_replacement_line(
        buf_deref, err, "c", parent, file_path="src/api.c") is None

    # Control 1: when no live statement follows in the block, replacement works.
    buf_tail = (
        "int parse_flag(int arg) {\n"
        "    if (arg) {\n"
        "        *dest = is_truthy(arg);\n"
        "    }\n"
        "    return 0;\n"
        "}\n"
    )
    assert find_replacement_line(
        buf_tail, err, "c", parent, file_path="src/api.c") == (
        2, "        return is_truthy(arg);")

    # Control 2: replacing an existing return with another return still works.
    buf_ret = (
        "int parse_flag(int arg) {\n"
        "    if (arg) {\n"
        "        return is_truthy(bad_arg);\n"
        "        if (has_error()) { return -1; }\n"
        "    }\n"
        "    return 0;\n"
        "}\n"
    )
    err_ret = "src/api.c:3:26: error: 'bad_arg' undeclared"
    assert find_replacement_line(
        buf_ret, err_ret, "c", parent, file_path="src/api.c") == (
        2, "        return is_truthy(arg);")
