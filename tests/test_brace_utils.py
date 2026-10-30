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
