"""Direct tests for brace_utils' shared primitives.

The naive `brackets_balanced` pre-filter had five verbatim copies across the
union/insertion primitives until EXTEND-94 lifted them; this pins the ONE
canonical implementation's contract (naive: string/comment-unaware, strict
nesting) so the consumers' shared dependency can't silently drift.
"""

from capybase.brace_utils import brackets_balanced


def test_brackets_balanced_accepts_balanced():
    assert brackets_balanced("") is True
    assert brackets_balanced("fn f() { vec![1, 2] }") is True
    assert brackets_balanced("(((())))") is True
    assert brackets_balanced("{a: [1, (2, 3)]}") is True


def test_brackets_balanced_rejects_imbalance():
    assert brackets_balanced("(]") is False
    assert brackets_balanced(")(") is False          # closer before opener
    assert brackets_balanced("fn f() {") is False    # unclosed
    assert brackets_balanced("}") is False


def test_brackets_balanced_is_naive_by_contract():
    """The documented pre-filter contract: brackets inside strings/comments
    COUNT (no masking) — the authoritative gates mask first. Pins that the
    lift didn't silently upgrade the semantics."""
    assert brackets_balanced('s = "}"') is False     # brace in a string counts
    assert brackets_balanced("// }") is False        # brace in a comment counts


def test_rr15_19_opener_searched_in_masked_text():
    """RR15-19 (dispositioned observationally-equivalent, hardened):
    the raw find could select a `{` inside a comment/string as the
    container opener — in the depth loop such an opener is INERT
    (masked strays contribute nothing), so the probe corpus (comment
    braces before/after the true opener, string braces, block
    comments, nested bodies) is byte-equivalent pre/post; the masked
    search pins the INTENT (the opener is a CODE brace) against any
    future depth-loop change. The shapes here are the corpus."""
    from capybase.brace_utils import find_container_close_line
    assert find_container_close_line(
        ["pub struct S // {", "{", "x", "}"], 0, language="rust") == 3
    assert find_container_close_line(
        ["// { config", "pub struct S {", "x", "}"], 1,
        language="rust") == 3
    assert find_container_close_line(
        ["fn f() // {", "{", "if x {", "1", "}", "}"], 0,
        language="rust") == 5
    assert find_container_close_line(
        ['pub const T: &str = "{";', "pub struct S {", "x", "}"], 0,
        language="rust") == 3
    # a header with NO code brace declines
    assert find_container_close_line(
        ["pub struct S; // {", "x"], 0, language="rust") is None


def test_rr22_35_string_braces_do_not_force_the_languageless_fallback():
    """RR22-35 (fails pre-fix): neutrality and per-chunk balance read
    RAW chunks, so braces inside string literals (fmt("open {"))
    forced the fast path off — and the language=None fallback masks
    Family B only, leaving a rust // comment's stray brace unmasked
    and rejecting a completely valid edit (probe pre-fix: False with
    language=None, True with 'rust'). The chunks are masked now; the
    RR16-02 neutrality law and the unbalanced-chunk fallback stand."""
    from capybase.brace_utils import edit_preserves_balance
    edited = ('fn f() {\n'
              '    // FIXME: add { here later\n'
              '    let a = fmt("open {");\n'
              '    let b = fmt("start {");\n'
              '}\n')
    assert edit_preserves_balance(
        '    let a = fmt("open {");',
        '    let b = fmt("start {");', edited, None) is True
    assert edit_preserves_balance(
        '    let a = fmt("open {");',
        '    let b = fmt("start {");', edited, "rust") is True
    # RR43-13 (RF-893): the post-RR22-35 contract, asserted instead of
    # the old `or True` — the genuinely bracket-shifting chunks fail
    # the per-chunk law and FALL to the whole-file check, which
    # ACCEPTS a balanced whole (the site's refusal applies to
    # unbalanced wholes only; the sibling control below pins that)
    assert edit_preserves_balance(
        "if a {", "if a }}", edited, "rust") is True  # falls through, accepted
    # an unbalanced scattered removal still declines on an unbalanced
    # whole file (the chunk-balance law)
    assert edit_preserves_balance(
        ["if a {"], [""], "}", None) is False


def test_rr27_02_masked_openers_refuse_and_boundary_doors_guard():
    """RR27-02 (fails pre-fix on all three legs): (A) find_closing_brace
    validated the opener against the RAW text — a comment/string '{'
    (masked to a space) started the walk at depth 0 and the scan
    matched the closing brace of an UNRELATED downstream function
    (probe pre-fix: '// { comment' header returned the next fn's
    closer), handing callers a corrupt insertion boundary. The opener
    must be a CODE brace. (B) find_container_close_line IndexError'd
    on a header index past the line list and silently searched from
    line 0 on negatives; both read None now (the not-found answer).
    (C) edit_preserves_balance crashed on a None side; None reads as
    no chunks."""
    from capybase.brace_utils import (
        edit_preserves_balance, find_closing_brace,
        find_container_close_line,
    )

    code = "// { comment\nfn test() { return 1; }"
    # Leg A: the comment brace refuses (pre-fix: 35, the fn's closer)
    assert find_closing_brace(code, 3, language="rust") is None
    # the genuine code brace still finds its own closer (control)
    assert code[23] == "{"
    assert find_closing_brace(code, 23, language="rust") == 35
    # a string-literal brace refuses too
    s_code = 'let s = "{";\nfn t() { }'
    assert find_closing_brace(s_code, 9, language="rust") is None

    # Leg B: out-of-range and negative header indices read None
    # (pre-fix: IndexError / silent line-0 search)
    assert find_container_close_line(["fn foo() {", "}"], 5) is None
    assert find_container_close_line(["fn foo() {", "}"], -1) is None
    # a valid header still resolves (control)
    assert find_container_close_line(
        ["struct S {", "a: u16,", "}"], 0) == 2

    # Leg C: None sides read as no chunks (pre-fix: TypeError)
    assert edit_preserves_balance(None, "code", "fn foo() {}") is True
    assert edit_preserves_balance("x", None, "fn foo() { x }") is True
    # the real gate still catches an unbalanced edit (control)
    assert edit_preserves_balance("if a {", "x", "if a { x") is False
