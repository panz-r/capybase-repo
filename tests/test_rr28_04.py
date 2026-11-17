"""REVIEW-REPORT-16 / RR28-04 — the context-merge splice runs in the
producer's split("\\n") coordinate space: never splitlines() (its
wider boundary class ate every \\r of a CRLF buffer and turned an
in-band \\u2028 into a real line break), with byte parity on LF-only
buffers."""


def test_rr28_04_crlf_and_wide_bytes_survive_the_splice():
    """RR28-04 (fails pre-fix): the report's exact fixture — a CRLF
    buffer with a legal raw U+2028 inside a JSON string literal. The
    old splice enumerated through splitlines(): every \\r was consumed
    as a boundary (whole-buffer CRLF->LF churn) and the U+2028 became
    a literal \\n inside the literal (the written JSON breaks). The
    ride-through lines now keep their bytes verbatim and the
    replacement lands on the intended line."""
    from capybase.context_builder import MergeContextBuilder

    buf = 'a\r\nb\r\n{ "s": "\u2028x" }\r\n'
    merged = MergeContextBuilder.apply_replacements(
        buf, [(1, 1)], {1: "REPL"})
    # RR57-91 LAW-MOVED: the buffer's CRLF convention re-applies to
    # the REPLACED region's lines (the old expectation pinned the
    # mixed-EOL bug — an LF-only replacement line in a CRLF file).
    assert merged == 'a\r\nREPL\r\n{ "s": "\u2028x" }\r\n', repr(merged)
    # pre-fix: 'a\nREPL\n{ "s": "\nx" }\n' — every wide byte gone


def test_rr28_04_replacement_carries_its_own_wide_bytes_in_band():
    """A model replacement containing \\r\\n rides with the \\r
    in-band (the old join through splitlines() stripped it)."""
    from capybase.context_builder import MergeContextBuilder

    m = MergeContextBuilder.apply_replacements(
        "a\nb\n", [(0, 0)], {1: "x\r\ny"})
    assert m == "x\r\ny\nb\n", repr(m)


def test_rr28_04_lf_only_buffers_are_byte_identical():
    """Control (green both sides): the terminator law — RR7-37's
    re-supply stays the single authority (the trailing-"" split
    element is popped, never doubled), an empty replacement deletes
    the region, a missing region id rides verbatim, and a buffer
    without a trailing newline stays without one."""
    from capybase.context_builder import MergeContextBuilder as C

    lf = "l1\nl2\nl3\n"
    assert C.apply_replacements(lf, [(0, 0)], {1: "X"}) == "X\nl2\nl3\n"
    assert C.apply_replacements(
        lf, [(1, 2)], {1: "multi\nline\n"}) == "l1\nmulti\nline\n"
    assert C.apply_replacements(lf, [(1, 1)], {1: ""}) == "l1\nl3\n"
    assert C.apply_replacements(lf, [(0, 2)], {}) == lf
    assert C.apply_replacements("only", [(0, 0)], {1: "Z"}) == "Z"
    assert C.apply_replacements(lf, [(2, 2)], {1: "tail"}) == "l1\nl2\ntail\n"


def test_rr28_04_regions_for_counts_split_space_lines():
    """regions_for clamps in split("\\n") real-line space: a \\x0c
    inside a line is ONE line here (splitlines() counted two, shifting
    every failure-line region on wide-byte buffers)."""
    from capybase.context_builder import MergeContextBuilder

    b = MergeContextBuilder()
    # 'a\n\x0cb\nc\n' — 3 real lines in split("\n") space
    assert b.regions_for('a\n\x0cb\nc\n', [], [2], 0) == [(1, 1)]
    # the trailing terminator is not a line: n=3 either way
    assert b.regions_for('a\nb\nc\n', [(2, 2)], [], 0) == [(2, 2)]
