"""REVIEW-REPORT-20 Round 32 — Phase 1 pins (the repair class's own
residuals): RR32-01 (raw-closer awareness), RR32-02 (the escaped-
newline line counter), RR32-04 (the offending-occurrence anchor),
RR32-05 (baseline-restricted dead-code sweeps)."""

from __future__ import annotations

from types import SimpleNamespace as NS


def test_rr32_01_raw_openers_report_raw_and_the_rung_declines():
    """RR32-01 (fails pre-fix): the unclosed report carried only the
    quote kind — a rust r#"/C++ R"( opener reported '"' and the rung
    appended a bare quote that cannot close it; the re-verify passed
    (masked parity even) and the rung claimed a successful repair of
    a still-unterminated string. Raw openers now report kind 'raw'
    and the branch declines the class."""
    from capybase.adapters.string_lexer import blank_strings_and_comments
    from capybase.verification import _try_repair_string_literal as rep
    u: list = []
    blank_strings_and_comments(
        'let s = r#"unclosed;\nint x = 1;\n', "rust",
        unclosed_string_out=u)
    assert u == [(0, "raw")], u
    assert rep('let s = r#"unclosed;\nint x = 1;\n', "rust") is None
    # control (green both sides): a PLAIN unclosed quote still repairs
    assert rep('let s = "unclosed;\nint x = 1;\n', "rust") == \
        'let s = "unclosed;"\nint x = 1;\n'


def test_rr32_02_escaped_newline_counts_its_line():
    """RR32-02 (fails pre-fix): the in-string escaped-newline branch
    emitted a real newline without incrementing cur_line — every
    other newline path does — so the unclosed opener's line was short
    by one per preceding line-continuation and the rung appended the
    closer to the WRONG raw line (the parity re-verify usually caught
    it = the repair silently unavailable on exactly the
    line-continuation class)."""
    from capybase.adapters.string_lexer import blank_strings_and_comments
    from capybase.verification import _try_repair_string_literal as rep
    cont = 'const char *log = "start \\\nend";\nint y = "broken;\n'
    u: list = []
    blank_strings_and_comments(cont, "c", unclosed_string_out=u)
    assert u == [(2, '"')], u            # the DEFECT line, not line 1
    out = rep(cont, "c")
    assert out is not None and out.endswith('int y = "broken;"\n'), out
    # control (green both sides): no continuation before the defect
    plain = 'const char *log = "start";\nint y = "broken;\n'
    u2: list = []
    blank_strings_and_comments(plain, "c", unclosed_string_out=u2)
    assert u2 == [(1, '"')], u2


def test_rr32_04_attribution_anchors_the_offending_occurrence():
    """RR32-04 (fails pre-fix): the duplicate validator leads its
    message with rows[-1] (the offending duplicate) so repair
    attribution lands there — but parse_failure_line read
    detail['lines'][0] (the FIRST row = the legitimate ORIGINAL):
    the anchor systematically pointed at the wrong unit or out of
    every span. The LAST row is the offender."""
    from capybase.context_builder import SharedBuilderCore as SBC
    f = NS(validator="duplicate_definition",
           message="line 30: function 'foo' defined more than once "
                   "(at lines 10, 30)",
           detail={"kind": "function", "name": "foo", "lines": [10, 30]})
    assert SBC.parse_failure_line(f) == 30
    # control (green both sides): single-row details unchanged
    f2 = NS(validator="other", message="m", detail={"lines": [7]})
    assert SBC.parse_failure_line(f2) == 7


def test_rr32_05_dead_code_sweep_restricted_to_flagged_occurrences():
    """RR32-05 (fails pre-fix): the rung swept ALL unreachable spans
    and its adopt gate demanded the detector come back EMPTY —
    impossible in any file with baseline dead code (which the
    validator deliberately does not flag) without deleting the
    baseline lines too: over-deletion of lines the merge never
    touched, or an eternal decline. The sweep is restricted to the
    FLAGGED occurrences; the adopt gate requires the flagged cleared
    and nothing new."""
    from capybase.verification import whole_file_dead_code_repair as dcr
    text = ("def f():\n    x = 1\n    return x\n    legacy = 2\n\n"
            "def g():\n    return 'a'\n    return 'b'\n")
    fail = [NS(validator="unreachable_code",
               message="line 8: unreachable code after return in g()",
               detail={"function": "g", "terminator": "return",
                       "line": 8})]
    out = dcr(text, fail)
    assert out is not None, "the flagged defect is repairable"
    repaired, deleted = out
    assert deleted == 1                       # ONLY the flagged span
    assert "legacy = 2" in repaired           # the baseline survives
    assert "return 'b'" not in repaired
    # control: failures without line details keep the legacy sweep
    out2 = dcr(text, [NS(validator="unreachable_code", message="m",
                         detail={})])
    assert out2 is not None and out2[1] == 2  # both spans swept
