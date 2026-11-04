"""REVIEW-REPORT-17 / Round 29 Phase 3 — the canonical-mask family
(RF-688): the extractor's depth profiler and member-split scanner
count on masked lines, and the §10 reopen synthesis prefers the
resolved variant's canonical text."""


def test_rr29_09_include_quote_never_flattens_the_depth_profile():
    """RR29-09 (fails pre-fix): the profiler had no '#' branch and
    persisted in_str across lines — a C '#include \"x.h\"' opened a
    phantom string that skipped every real brace until the next code
    quote, flattening the profile on the most common C prelude; the
    true-top split filter then admitted in-body points or rejected
    every real one. The canonical mask counts true braces."""
    from capybase.conflict_extractor import _delimiter_depth_profile
    side = (
        '#include "x.h"\n'
        'int a() {\n'
        '    return 1;\n'
        '}\n'
        'int b() {\n'
        '    return 2;\n'
        '}\n')
    prof = _delimiter_depth_profile(side, "c")
    assert prof[0] == (0, 0, 0), prof[0]      # the include adds nothing
    assert prof[1][0] == 1 and prof[3][0] == 0, prof
    assert prof[4][0] == 1 and prof[6][0] == 0, prof


def test_rr29_09_python_apostrophe_comment_never_swallows_lines():
    """The Family-B leg (fails pre-fix): '# don't worry' set in_char at
    the apostrophe and swallowed subsequent lines' braces."""
    from capybase.conflict_extractor import _delimiter_depth_profile
    side = (
        "# don't worry about the brace {\n"
        "def f():\n"
        "    x = {\n"
        "        'k': 1,\n"
        "    }\n"
        "    return x\n")
    prof = _delimiter_depth_profile(side, "python")
    assert prof[0] == (0, 0, 0), prof[0]
    assert prof[2][0] == 1 and prof[4][0] == 0, prof


def test_rr29_10_member_points_ignore_brace_y_strings_and_comments():
    """RR29-10 (fails pre-fix): the member scanner counted braces on
    RAW lines (a two-string line armed the ignore state for FUTURE
    lines; '{' char literals and '/* { */' comments counted) — a class
    with brace-y strings over-pushed openers and minted member points
    at non-member lines, and the member-split decline then sliced
    sides at mid-function offsets. The masked scan matches the truth."""
    from capybase.conflict_extractor import _class_member_split_points
    side = (
        'class Log {\n'
        'public:\n'
        '    void info() {\n'
        '        os << "{";\n'
        '    }\n'
        '    /* a comment with { inside */\n'
        '    void warn() {\n'
        "        char open = '{';\n"
        '    }\n'
        '    void done();\n'
        '};\n')
    pts = _class_member_split_points(side, "cpp")
    # the member-start lines (0-based): 1 (public), 2 (info), 6 (warn);
    # the string/comment/decl lines are NOT points
    assert 2 in pts and 6 in pts, pts
    assert 3 not in pts and 5 not in pts and 7 not in pts, pts
    assert 9 not in pts, pts           # done(); is a declaration


def test_rr29_22_reopen_prefers_the_resolved_entry():
    """RR29-22 (fails pre-fix): the frontier orders a lineage's
    resolved entry LAST (s27-84's anchor law), and the in-order walk
    committed to the first high-trust entry — the BASE variant —
    whenever it carried a high-trust keyword, so the §10 reopen
    carried the superseded phrasing. Two-pass selection: resolved
    first, source entries as fallback."""
    from types import SimpleNamespace as NS
    from capybase.comment_reconciler import (
        CommentClass, _synthesize_code_reopen_requests)

    def _entry(lid, text, version):
        return NS(lineage_id=lid, text=text, version=version,
                  cls=CommentClass.DEFERRED, anchor_symbol="f")
    frontier = [
        _entry("L1", "the flush MUST be atomic", "base"),
        _entry("L1", "flushing MUST be batched", "resolved"),
    ]
    fb = [NS(lineage_id="L1", kind="x", message="m")]
    out = _synthesize_code_reopen_requests(frontier, fb)
    assert len(out) == 1
    assert out[0]["version"] == "resolved", out
    assert out[0]["comment_text"] == "flushing MUST be batched", out
    # the fallback: no resolved entry -> the source entry stands
    out2 = _synthesize_code_reopen_requests(
        [_entry("L2", "the lock MUST be held", "base")],
        [NS(lineage_id="L2", kind="x", message="m")])
    assert out2 and out2[0]["version"] == "base", out2
