"""Round 39 (REVIEW-REPORT-27) Phase 1 — verification's repair-chain
grid law (RR39-01/02/19) and the dead demote-to-warning routing
(RR39-03), per §6.3's roadmap phase 1.

RR39-01: three siblings of the RR34-01b fix still reassemble on
splitlines() + bare-LF join while the chain's own grid law
(union_text.line_cells) is named at the two fixed seats — hoist_local_
declaration, inject_local_block, _try_eradicate_duplicate_definitions
(the report's probes: CRLF in, whole-file LF out; \x0c destroyed).

RR39-02: splice_level_delimiter_repair computes the pp/pystring
insertion index as marker_span[0] + len(resolved_text.splitlines())
while the splice and the region remap ride the \n grid — a \x0c-bearing
fragment overshoots, the closer lands below the region, and the
"repaired" region returns UNCHANGED under a success form.

RR39-19: _try_repair_string_literal appends the quote closer AFTER a
CRLF cell's \r — the "just closed" literal's terminator lands inside
the next physical line's leading edge and gcc rejects the repair's own
artifact.

RR39-03: the duplicate-definition demote-to-WARNING (variable kind) and
the shadow-tests warnings land in the HARD list that decides
`passed = len(hard) == 0` — Phase A routes by severity; Phase B never
did, so the documented-legal shape (both sides' module-level `X = 1` /
`X = 2` reassignment kept) is rejected and fed to the repair loop.
"""

from __future__ import annotations

from capybase.verification import (
    VerificationEngine,
    ValidationConfig,
    _try_eradicate_duplicate_definitions,
    _try_repair_string_literal,
    hoist_local_declaration,
    inject_local_block,
    inject_local_declaration,
    splice_level_delimiter_repair,
)


# ---------------------------------------------------------------------------
# RR39-01 — the declaration ladder's three unfixed siblings
# ---------------------------------------------------------------------------

def test_rr39_01_hoist_crlf_move_roundtrips_byte_exact():
    """A pure MOVE on a CRLF buffer must round-trip byte-exact — the
    hoist reorders existing lines, it may not normalize the file's
    endings (the fixed sibling inject_symbol_declaration's own law,
    one function family away)."""
    buf = ("int f(void) {\r\n"
           "    int y = x + 1;\r\n"
           "    int x = 2;\r\n"
           "    return y;\r\n"
           "}\r\n")
    out = hoist_local_declaration(buf, "x")
    assert out == ("int f(void) {\r\n"
                   "    int x = 2;\r\n"
                   "    int y = x + 1;\r\n"
                   "    return y;\r\n"
                   "}\r\n"), (
        "the hoist must keep every cell's own \\r (pre-fix: whole-file LF)")


def test_rr39_01_local_block_crlf_keeps_convention():
    """The block injector: the buffer's own lines keep their \\r and the
    inserted block line rides the buffer's convention (the sibling
    injector's inserted-line law)."""
    buf = ("int f(void) {\r\n"
           "    int y = q + 1;\r\n"
           "    return y;\r\n"
           "}\r\n")
    out = inject_local_block(buf, ["    int q = 5;"], "q")
    assert out is not None
    cells = out.split("\n")
    assert cells[1] == "    int q = 5;\r", (
        "the inserted line rides the buffer's CRLF convention")
    assert all(c.endswith("\r") for c in cells[:-1]), (
        "every pre-existing line keeps its own \\r "
        "(pre-fix: whole-file LF)")


def test_rr39_01_fixed_sibling_contrast_control():
    """Control (green both sides): the RR34-01b-fixed sibling preserves
    CRLF on the same shape — documents the family law the three seats
    join."""
    buf = ("int f(void) {\r\n"
           "    int y = q + 1;\r\n"
           "    return y;\r\n"
           "}\r\n")
    out = inject_local_declaration(buf, "int q = 5;", "q")
    assert out is not None and "\r\n" in out


def test_rr39_01_eradicate_crlf_roundtrips_convention():
    """The duplicate-definition eradication on a CRLF file: the kept
    lines keep their \\r and the re-added terminator (the cut consumed
    the phantom cell) rides the file's own convention."""
    txt = ("fn a() -> i32 { 1 }\r\n"
           "fn b() -> i32 { 2 }\r\n"
           "fn a() -> i32 { 3 }\r\n")
    out = _try_eradicate_duplicate_definitions(
        txt, "error: `a` defined more than once", "rust")
    assert out == "fn a() -> i32 { 1 }\r\nfn b() -> i32 { 2 }\r\n", (
        "the cut keeps CRLF endings (pre-fix: whole-file LF)")


def test_rr39_01_eradicate_formfeed_is_not_a_line_boundary():
    """A \\x0c inside a string literal is NOT a line boundary on the
    \\n grid: the byte survives the cut and the finder's line numbers
    (the Family-A scanner counts \\n only) address the right lines —
    pre-fix the string was truncated at the \\x0c and BOTH copies of
    the duplicate shipped."""
    txt = ("fn a() -> i32 { 1 }\n"
           "let s = \"a\x0cb\";\n"
           "fn a() -> i32 { 3 }\n")
    out = _try_eradicate_duplicate_definitions(
        txt, "error: `a` defined more than once", "rust")
    assert out is not None
    assert "\x0c" in out, "the form feed byte must survive verbatim"
    assert out.count("fn a()") == 1, "the duplicate IS cut"


# ---------------------------------------------------------------------------
# RR39-02 — splice_level_delimiter_repair's insertion index grid
# ---------------------------------------------------------------------------

def test_rr39_02_pp_arm_formfeed_region_carries_the_endif():
    """The pp arm's insertion index must count the fragment on the \\n
    grid (the splice's own _resolved_splice_lines): a \\x0c-bearing
    fragment overshoots on splitlines, the #endif lands below the
    region, and the remap cuts it back out — the returned region is the
    UNCHANGED fragment still carrying the unclosed #if, under the 'pp'
    success form."""
    wt = ("#include <stdio.h>\n"
          "void setup(void) {\n"
          "<<<<<<< HEAD\n"
          "#ifdef FEATURE\n"
          "char *s = \"a\x0cb\";\n"
          "int x = 1;\n"
          "=======\n"
          ">>>>>>> side\n"
          "}\n")
    resolved = "#ifdef FEATURE\nchar *s = \"a\x0cb\";\nint x = 1;\n"
    out = splice_level_delimiter_repair(
        wt, (2, 7), resolved,
        ["unbalanced preprocessor directives"], "c")
    assert out is not None
    region, form = out
    assert form == "pp"
    assert "#endif" in region, (
        "the closer must land INSIDE the extracted region "
        "(pre-fix: the region returns unchanged, defect intact)")
    assert "\x0c" in region


def test_rr39_02_pystring_bridge_formfeed_region_carries_the_closer():
    """The pystring state-bridge seat of the same grid law: the bridge
    delimiter inserts right after the fragment's rendered lines, not
    one line late — pre-fix the region came back unterminated (the
    'pystring' success form over the defect)."""
    wt = ("import os\n"
          "<<<<<<< HEAD\n"
          "=======\n"
          ">>>>>>> side\n")
    resolved = 's = """line1\x0cline2\n'
    out = splice_level_delimiter_repair(
        wt, (1, 3), resolved,
        ["EOL while scanning string literal (detected at line 3)",
         "SyntaxError: unterminated string literal"], "py")
    assert out is not None
    region, form = out
    assert form == "pystring"
    assert region.count('"""') >= 2, (
        "the bridged opener/closer pair must ride inside the region "
        "(pre-fix: the region carries only the opener)")


# ---------------------------------------------------------------------------
# RR39-19 — the string-literal closer after a CRLF cell's \r
# ---------------------------------------------------------------------------

def test_rr39_19_string_literal_closer_lands_on_the_cells_line():
    """On a CRLF file the appended closer must sit BEFORE the cell's
    trailing \\r — pre-fix the literal was `'a;\\r'` (a two-char
    literal holding the CR) with the terminator at column 1 of the
    next line, and gcc rejected the repair's own artifact."""
    txt = ("int main(void) {\r\n"
           "    char c = 'a;\r\n"
           "    return 0;\r\n"
           "}\r\n")
    out = _try_repair_string_literal(txt, "c")
    assert out is not None
    cell = out.split("\n")[1]
    assert cell == "    char c = 'a;'\r", (
        "the closer belongs on the literal's own line, before the \\r "
        "(pre-fix: \"    char c = 'a;\\r'\")")


def test_rr39_19_lf_shape_unchanged_control():
    """Control: the LF shape keeps today's behavior exactly."""
    txt = ("int main(void) {\n"
           "    char c = 'a;\n"
           "    return 0;\n"
           "}\n")
    out = _try_repair_string_literal(txt, "c")
    assert out is not None
    assert out.split("\n")[1] == "    char c = 'a;'"


# ---------------------------------------------------------------------------
# RR39-03 — the dead demote-to-warning (Phase B never routed by severity)
# ---------------------------------------------------------------------------

def _engine() -> VerificationEngine:
    return VerificationEngine.default(ValidationConfig())


def test_rr39_03_variable_duplicate_is_a_warning_not_a_block():
    """The both-sides-kept module-level reassignment (documented-legal
    Python: config overrides, state updates — the landed law's own
    words 'even NEW variable duplicates won't block a correct merge'):
    `passed` must stay True with the finding riding the WARNINGS list
    for the risk engine. Pre-fix the warning-severity failure sat in
    `hard` and `passed = len(hard) == 0` rejected the merge."""
    eng = _engine()
    orig = ("X = 1\n"
            "<<<<<<< HEAD\n"
            "X = 2\n"
            "=======\n"
            "X = 3\n"
            ">>>>>>> side\n")
    whole = "X = 1\nX = 2\nX = 3\n"
    r = eng.verify_file("cfg.py", "python", orig, [],
                        repo_root=_ISOLATED_REPO, whole_text=whole)
    assert r.passed, (
        "a variable reassignment must not block the merge "
        "(pre-fix: duplicate_definition severity=warning in hard)")
    assert not [f for f in r.hard_failures
                if f.validator == "duplicate_definition"]
    assert any(w.validator == "duplicate_definition" for w in r.warnings), (
        "the finding still rides for the risk engine")
    assert r.features["duplicate_definition_count"] == 1
    assert r.features["warning_count"] >= 1


def test_rr39_03_function_duplicate_still_hard_fails():
    """Control: the both-sides-concatenated FUNCTION redefinition is the
    genuine merge defect the check exists to catch — severity error,
    hard, blocks."""
    eng = _engine()
    orig = ("<<<<<<< HEAD\n"
            "def f():\n"
            "    return 1\n"
            "=======\n"
            "def f():\n"
            "    return 2\n"
            ">>>>>>> side\n")
    whole = "def f():\n    return 1\n\ndef f():\n    return 2\n"
    r = eng.verify_file("mod.py", "python", orig, [],
                        repo_root=_ISOLATED_REPO, whole_text=whole)
    assert not r.passed
    assert any(f.validator == "duplicate_definition" and f.severity == "error"
               for f in r.hard_failures)


def test_rr39_03_shadow_test_failure_still_blocks_control(tmp_path):
    """Control (the RR39-03 calibration, green both sides): the shadow
    oracle is the one acceptance consumer of its own verdict — no
    reader of shadow_tests_passed exists — so a failing located test
    keeps severity='error' and blocks. The report's severity-routing
    law applies to the variable-duplicate demotion (the finding's
    harm); disarming the shadow gate would reopen the compile-floor
    gap the rust conflict catalog pins."""
    eng = _engine()
    eng.config.enable_shadow_tests = True
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_mod.py").write_text(
        "def test_shadow_fails():\n    assert False, 'shadow'\n")
    orig = ("<<<<<<< HEAD\n"
            "x = 1\n"
            "=======\n"
            "x = 2\n"
            ">>>>>>> side\n")
    whole = "x = 2\n"
    r = eng.verify_file("mod.py", "python", orig, [],
                        repo_root=str(tmp_path), whole_text=whole)
    assert r.features.get("shadow_tests_run") is True, (
        "fixture contract: the shadow test located and ran")
    assert not r.passed, (
        "a shadow-test failure blocks — the oracle's only consumer")
    assert any(f.validator == "shadow_tests" and f.severity == "error"
               for f in r.hard_failures)
    assert r.features.get("shadow_tests_passed") is False


# NEVER pin a bare /tmp repo/cwd (the /tmp/.git incident).
import tempfile as _tmpfile_mod
_ISOLATED_REPO = _tmpfile_mod.mkdtemp(prefix="capybase-test-")
