"""S28-79: the python string-balance repair arm — the whole-file repair
ladder's deterministic termination of unterminated triple-quoted strings.

The census's dominant python failure signature (~60 validation hits
across the harvest's python tail) is ``unterminated (triple-quoted)
string literal``: the model merges docstring blocks and drops a closer,
the string swallows the rest of the file, and every CEGIS retry
reproduces the same imbalance (scikit-0052: 15 candidates, one
signature). Same doctrine as the C brace repair — one clean edit,
re-validated, anti-repeat table bounds attempts.
"""

from __future__ import annotations

from capybase.conflict_model import (
    CandidateResolution, ConflictSide, ConflictUnit, VerificationFailure,
)
from capybase.orchestrator import _try_deterministic_pystring_repair
from capybase.verification import (
    _py_string_imbalance, _try_close_unterminated_string,
)

_DQ = '"""'


def _unit(language="python", kind="whole_file"):
    return ConflictUnit(
        session_id="s", step_index=0, path="m.py", language=language,
        unit_id="m.py:0", unit_kind=kind,
        base=ConflictSide(label="BASE", text=""),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=""),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=""),
        original_worktree_text="", marker_span=None,
    )


def _cand(text=""):
    return CandidateResolution(
        candidate_id="c", unit_id="m.py:0", model_name="m",
        prompt_version="t", resolved_text=text,
    )


def _fail(msg):
    return VerificationFailure(validator="syntax", severity="error",
                               message=msg)


BROKEN = "def f():\n    s = " + _DQ + "doc\n    return 1\n"  # opener, no closer


def test_imbalance_scan_finds_opener_and_flavor():
    assert _py_string_imbalance(BROKEN) == (2, _DQ)
    balanced = BROKEN + _DQ + "\n"
    assert _py_string_imbalance(balanced) is None
    sq = "x = " + "'''" + "doc\n"  # single-quote-triple flavor
    assert _py_string_imbalance(sq) == (1, "'''")


def test_close_at_detected_line_and_at_eof():
    # S28-90 calibration: python's "detected at line N" is the EOF line,
    # so the closer is inserted AFTER it (0-based index N == before line
    # N+1). detected line 3 in this 5-line buffer -> closer at index 3.
    fixed = _try_close_unterminated_string(BROKEN, detected_line=3)
    assert fixed is not None
    lines = fixed.splitlines()
    assert lines[3] == _DQ
    assert _py_string_imbalance(fixed) is None
    # detected line past EOF -> closer appended
    fixed2 = _try_close_unterminated_string(BROKEN, detected_line=99)
    assert fixed2 is not None and fixed2.splitlines()[-1] == _DQ
    # balanced text declines
    assert _try_close_unterminated_string("x = 1\n") is None


def test_repair_arm_produces_whole_file_candidate():
    unit = _unit()
    failures = [_fail(
        'SyntaxError: unterminated triple-quoted string literal '
        '(detected at line 3)')]
    det, diag = _try_deterministic_pystring_repair(
        failures, BROKEN, [(unit, _cand(BROKEN))], 0)
    assert diag == "repaired"
    (wu, wc), = det
    assert wu.unit_kind == "whole_file"
    assert wc.provenance == "deterministic_pystring_repair"
    assert _py_string_imbalance(wc.resolved_text) is None
    assert '"""' in wc.resolved_text


def test_repair_arm_declines_outside_its_shape():
    unit = _unit()
    # non-matching failure kind
    det, diag = _try_deterministic_pystring_repair(
        [_fail("IndentationError: expected an indented block")],
        BROKEN, [(unit, _cand(BROKEN))], 0)
    assert det is None and diag == "not_string_failure"
    # non-python language
    det, diag = _try_deterministic_pystring_repair(
        [_fail("unterminated string literal (detected at line 2)")],
        BROKEN, [(_unit(language="cpp"), _cand(BROKEN))], 0)
    assert det is None and diag == "not_python"
    # balanced buffer
    ok = BROKEN + _DQ + "\n"
    det, diag = _try_deterministic_pystring_repair(
        [_fail("unterminated string literal (detected at line 2)")],
        ok, [(unit, _cand(ok))], 0)
    assert det is None and diag == "no_imbalance"
    # rust string content in a python file is still python: the arm runs
    det, diag = _try_deterministic_pystring_repair(
        [_fail("unterminated string literal (detected at line 2)")],
        BROKEN, [(unit, _cand(BROKEN))], 0)
    assert diag == "repaired"


def test_splice_level_pystring_form():
    """S28-79 v1.2: the imbalance lives on the SPLICED file (the fragment
    alone can be balanced — scikit-0052's ground truth), so P6b's
    splice-level surgery owns the shape: repair the splice at the
    detected line, remap the span, extract the region back out."""
    from capybase.verification import splice_level_delimiter_repair

    original = (
        "def f():\n"
        "    s = " + _DQ + "doc\n"          # conflict opens here (line 2)
        "    return 1\n"
    )
    marker_span = (1, 1)  # 0-based inclusive: line 2
    # The fragment alone is balanced; the SPLICE has the unterminated
    # string (the fragment dropped the closer that lived after the span).
    fragment = "    s = " + _DQ + "doc\n"
    messages = [
        "SyntaxError: unterminated triple-quoted string literal "
        "(detected at line 4)",
    ]
    out = splice_level_delimiter_repair(
        original, marker_span, fragment, messages, "python")
    assert out is not None, "the pystring form must fire on the splice"
    region, form = out
    assert form == "pystring"
    assert region.strip(), "the extracted region must be non-empty"


def test_splice_level_pp_form():
    """S28-106: the preprocessor form — the fragment drops the #endif that
    lived at the original block's end; the position-correct repair inserts
    the deficit at the region end (the whole-text balancer's sibling
    heuristic targets the wrong opener and declines this shape — libuv-0089)."""
    from capybase.verification import splice_level_delimiter_repair

    original = (
        "#include <x.h>\n"
        "#ifdef _WIN32\n"
        "int win_only(void);\n"
        "#endif\n"
        "int common(void);\n"
    )
    # the conflict region = lines 2-4 (the #ifdef block); the FRAGMENT drops
    # the #endif (the model's merge kept the opener, lost the closer)
    marker_span = (1, 3)  # 0-based inclusive
    fragment = "#ifdef _WIN32\nint win_only(void);\n"
    messages = ["splice coherence: unbalanced preprocessor directives "
                "at line 5 (missing #endif or extra #endif)"]
    out = splice_level_delimiter_repair(
        original, marker_span, fragment, messages, "c")
    assert out is not None, "the pp form must fire on the missing-#endif shape"
    region, form = out
    assert form == "pp"
    assert region.count("#endif") - region.count("#ifdef") >= 0
    # the extracted region re-splices to a balanced file
    from capybase.adapters.parsers import splice_resolution
    from capybase.verification import _preprocessor_imbalance_line
    final = splice_resolution(original, marker_span, region)
    assert _preprocessor_imbalance_line(final) is None
    # direction 2: the extra-#endif shape stays with the existing balancer
    # (deletion path) — the pp form declines rather than double-handling
    out2 = splice_level_delimiter_repair(
        original, marker_span, fragment + "#endif\n#endif\n",
        ["splice coherence: unbalanced preprocessor directives "
         "at line 5 (missing #endif or extra #endif)"], "c")
    # (either repaired via the depth<0 path's absence → None, or balanced;
    # assert no crash + no wrong insertion)
    assert out2 is None or _preprocessor_imbalance_line(
        splice_resolution(original, marker_span, out2[0])) is None


def test_splice_level_pp_declines_when_the_region_borrows_the_frames_closer():
    """sqlite-history-0053: the region is the union of two halves, each an
    `#ifdef / ... / #else / ...` that relies on the #endif AFTER the
    region. The region opens two directives and the file is short by
    one. The region-end insertion closed the first half around the
    second — a balanced file with the second option dead inside the
    first's other arm — and the suite failed on it. The region does not
    account for the deficit by itself, and where its closer belongs is
    not in the count: the rung declines."""
    from capybase.verification import splice_level_delimiter_repair

    # A short prefix and a long tail: the region is remapped through a
    # line diff, and an inserted line identical to its neighbour stays
    # inside the region only when the matching tail outruns the matching
    # run before it — as in the 750-line file this shape came from.
    original = (
        "int before(void);\n"
        "<<<<<<< H\n"
        "#ifdef FEATURE_A\n"
        "int a_on(void);\n"
        "#else\n"
        "int a_off(void);\n"
        "=======\n"
        "#ifdef FEATURE_B\n"
        "int b_on(void);\n"
        "#else\n"
        "int b_off(void);\n"
        ">>>>>>> b\n"
        "#endif\n"
        "\n"
        + "".join(f"int tail_{k}(void);\n" for k in range(24))
    )
    marker_span = (1, 11)  # 0-based inclusive
    union = ("#ifdef FEATURE_A\nint a_on(void);\n#else\nint a_off(void);\n"
             "#ifdef FEATURE_B\nint b_on(void);\n#else\nint b_off(void);\n")
    messages = ["splice coherence: unbalanced preprocessor directives "
                "at line 37 (missing #endif or extra #endif)"]
    out = splice_level_delimiter_repair(
        original, marker_span, union, messages, "c")
    assert out is None, out


def test_splice_level_pp_still_closes_a_region_that_dropped_its_own_closer():
    """The S28-106 shape with a closer after the region that is not the
    region's: the file's own wrapper closes at the end, and the region's
    block dropped its closer. The region accounts for the deficit by
    itself (its own net is the file's deficit), so the close still goes
    to the region end."""
    from capybase.adapters.parsers import splice_resolution
    from capybase.verification import (
        _preprocessor_imbalance_line, splice_level_delimiter_repair)

    original = (
        "#ifndef WRAP_ALL\n"
        "int before(void);\n"
        "<<<<<<< H\n"
        "#ifdef FEATURE_A\n"
        "int a_on(void);\n"
        "#endif\n"
        "=======\n"
        "int nothing(void);\n"
        ">>>>>>> b\n"
        "int after(void);\n"
        "#endif\n"
    )
    marker_span = (2, 8)  # 0-based inclusive
    fragment = "#ifdef FEATURE_A\nint a_on(void);\n"   # dropped its closer
    out = splice_level_delimiter_repair(
        original, marker_span, fragment,
        ["splice coherence: unbalanced preprocessor directives "
         "at line 10 (missing #endif or extra #endif)"], "c")
    assert out is not None
    region, form = out
    assert form == "pp"
    final = splice_resolution(original, marker_span, region)
    assert _preprocessor_imbalance_line(final) is None
    lines = final.split("\n")
    assert lines[4].strip() == "#endif"      # the region's block, closed
    assert lines[-2].strip() == "#endif"     # the wrapper's own closer


def test_rr21_56_comments_and_escaped_closers_do_not_phantom_open():
    """RR21-56 (victim legs fail pre-fix): the old substring-parity
    scan saw triple delimiters inside # comments (a phantom opener on
    a VALID file — the ladder then appended a stray closer and shipped
    a SyntaxError) and saw the closer inside an escaped delimiter
    (backslash before the closer's first quote in a docstring body —
    open/closed desynced for the rest of the file). The character walk
    honors comments, single-line strings, and escapes."""
    # victim 1: triple delimiter inside a comment on a valid file
    v1 = (
        "# Best practice: use " + _DQ + " to open docstrings\n"
        "def hello():\n"
        '    return "world"\n'
    )
    assert _py_string_imbalance(v1) is None
    assert _try_close_unterminated_string(v1) is None
    # victim 1b: delimiter in a comment AFTER a string holding a '#'
    v1b = (
        "s = 'a # b'  # see docs (never " + _DQ + " here)\n"
        "x = 1\n"
    )
    assert _py_string_imbalance(v1b) is None
    # victim 2: escaped closer in a docstring body (the real shape —
    # backslash before the closer's first quote; the report's literal
    # backslash-before-EACH-quote example carries no plain substring
    # and never desynced even pre-fix)
    esc = "r'\\" + _DQ + "'"  # r'\"""' — the closer's first quote escaped
    v2 = (
        _DQ + "Format parser options.\n"
        "Example: pattern = " + esc + "\n"
        + _DQ + "\n"
    )
    assert _py_string_imbalance(v2) is None
    assert _try_close_unterminated_string(v2) is None
    # controls (green both sides): a '#' inside a string does not mask
    # a REAL opener later on its own line
    assert _py_string_imbalance(
        'x = "#"\ny = ' + _DQ + "abc\n") == (2, _DQ)
    # close-then-reopen on one line keeps its parity (still open)
    assert _py_string_imbalance(
        "x = " + _DQ + "a" + _DQ + " + " + _DQ + "b\n") == (1, _DQ)
