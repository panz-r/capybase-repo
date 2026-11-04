"""REVIEW-REPORT-16 / RR28-10 — the unity-TU splice lands on the LIVE
include line (unique line-equal occurrence), never on a substring
occurrence inside a comment; a duplicated include declines."""


INC = '#include "src/foo.cpp"'


def test_rr28_10_commented_copy_cannot_capture_the_splice():
    """RR28-10 (fails pre-fix): a disabled copy above the live include
    contains the include line as a SUBSTRING — the old replace spliced
    the candidate INTO the comment (its first line absorbed by the //
    prefix, the rest free-standing), the live include still compiled
    the ORIGINAL source, and include_ln named the comment's line. The
    splice now lands on the live line; the commented copy is
    untouched."""
    from capybase.verification import (
        _unity_include_line_index, _unity_tu_substitute)

    tu = ('// #include "src/foo.cpp" (moved up)\n'
          '#include "src/foo.cpp"\n'
          'int main(){return 0;}\n')
    assert _unity_include_line_index(tu, INC) == 1
    out = _unity_tu_substitute(tu, INC, "int candidate(){return 1;}\n")
    assert out == ('// #include "src/foo.cpp" (moved up)\n'
                   'int candidate(){return 1;}\n'
                   '\n'
                   'int main(){return 0;}\n'), repr(out)


def test_rr28_10_duplicate_includes_decline():
    """RR28-10 (fails pre-fix): the same include line twice — the old
    replace swapped only the FIRST copy while the second still
    included the original (duplicate-definition errors naming our TU;
    which copy is live is unknowable). Both the index and the splice
    decline (None)."""
    from capybase.verification import (
        _unity_include_line_index, _unity_tu_substitute)

    tu = (INC + "\n" + INC + "\nint main(){return 0;}\n")
    assert _unity_include_line_index(tu, INC) is None
    assert _unity_tu_substitute(tu, INC, "CAND") is None


def test_rr28_10_absent_line_still_declines_and_live_splice_unchanged():
    """Controls: an absent include line declines exactly as before,
    and a plain single-live-include TU splices byte-identically to the
    old behavior (offset 0 for a line-1 TU)."""
    from capybase.verification import (
        _unity_include_line_index, _unity_tu_substitute)

    tu = INC + "\nint main(){return 0;}\n"
    assert _unity_tu_substitute("int x;\n", INC, "C") is None
    assert _unity_include_line_index(tu, INC) == 0
    out = _unity_tu_substitute(tu, INC, "int candidate();")
    assert out == "int candidate();\nint main(){return 0;}\n"
    # the live include below other preamble lines keeps its index
    tu2 = "// preamble\n" + tu
    assert _unity_include_line_index(tu2, INC) == 1
