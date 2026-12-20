"""Deterministic brace repair + cross-hunk splice context (Fixes #1 + #2).

Fix #2: ``_try_balance_braces`` + ``_try_deterministic_brace_repair`` fix the
recurring splice-junction brace imbalance deterministically, skipping the LLM
call when a single edit (or a few stray-brace removals) fully balances the
spliced file. The live eval showed the model reproducing the same extra/missing
brace at a hunk junction across 4 retries because it couldn't see the junction.

Fix #1: ``_splice_context_snippet`` widens its window to span the two adjacent
units' marker spans when the error line falls at a hunk junction, so the model
sees both hunks and their boundary instead of just one unit's ±5 lines.
"""

from __future__ import annotations

from types import SimpleNamespace

from capybase.conflict_model import ConflictSide, ConflictUnit, CandidateResolution
from capybase.orchestrator import (
    _resolved_buffer,
    _splice_context_snippet,
    _try_deterministic_brace_repair,
    _attribute_whole_file_failure,
)
from capybase.verification import VerificationFailure, _brace_imbalance_line


def _unit(*, worktree, marker_span, uid="u", language="rust"):
    return ConflictUnit(
        session_id="s", step_index=0, path="a.rs", language=language,
        conflict_type="UU", unit_id=uid, unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=""),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=""),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=""),
        original_worktree_text=worktree, marker_span=marker_span,
    )


def _cand(uid, resolved):
    return CandidateResolution(
        candidate_id=f"c:{uid}", unit_id=uid, model_name="m",
        prompt_version="v", resolved_text=resolved,
    )


def _brace_failure(line: int) -> VerificationFailure:
    return VerificationFailure(
        validator="syntax", severity="error",
        message=f"splice coherence: unbalanced braces at line {line}",
        detail={"brace_imbalance_line": line},
    )


# ---------------------------------------------------------------------------
# _try_deterministic_brace_repair: single unit, extra brace
# ---------------------------------------------------------------------------


def test_det_repair_single_unit_extra_brace():
    """A single-unit conflict whose resolution has an extra } is fixed without
    an LLM call. The deterministic repair operates on the spliced buffer and
    returns a whole-file unit carrying the repaired text."""
    worktree = (
        "fn main() {\n"
        "<<<<<<< HEAD\n    let x = 1;\n=======\n    let y = 2;\n>>>>>>> feat\n"
        "}\n"
    )
    unit = _unit(worktree=worktree, marker_span=(1, 5), uid="u:1")
    bad = _cand("u:1", "    let x = 1;\n}")  # extra }
    accepted = [(unit, bad)]
    spliced = _resolved_buffer(worktree, accepted)
    imb = _brace_imbalance_line(spliced)
    assert imb is not None
    failures = [_brace_failure(imb + 1)]
    fault_idx = _attribute_whole_file_failure(failures, [unit])
    result, diag = _try_deterministic_brace_repair(failures, worktree, accepted, fault_idx)
    assert result is not None, "should deterministically repair"
    u_r, c_r = result[0]
    assert u_r.unit_kind == "whole_file"
    assert u_r.marker_span is None
    assert c_r.provenance == "deterministic_brace_repair"
    # The repaired buffer, when re-spliced, must be balanced.
    re_spliced = _resolved_buffer(worktree, result)
    assert _brace_imbalance_line(re_spliced) is None


def test_det_repair_single_unit_unclosed_brace():
    """A single-unit conflict with an unclosed { is fixed by appending }."""
    worktree = (
        "fn main() {\n"
        "<<<<<<< HEAD\n    let x = 1;\n=======\n    let y = 2;\n>>>>>>> feat\n"
        "}\n"
    )
    unit = _unit(worktree=worktree, marker_span=(1, 5), uid="u:1")
    bad = _cand("u:1", "    if cond {\n        let x = 1;")  # unclosed {
    accepted = [(unit, bad)]
    spliced = _resolved_buffer(worktree, accepted)
    imb = _brace_imbalance_line(spliced)
    assert imb is not None
    failures = [_brace_failure(imb + 1)]
    fault_idx = _attribute_whole_file_failure(failures, [unit])
    result, diag = _try_deterministic_brace_repair(failures, worktree, accepted, fault_idx)
    assert result is not None
    re_spliced = _resolved_buffer(worktree, result)
    assert _brace_imbalance_line(re_spliced) is None


def test_det_repair_defers_on_non_brace_failure():
    """A cargo/semantic error is NOT a brace failure → defer to LLM."""
    worktree = (
        "fn main() {\n<<<<<<< HEAD\n    x\n=======\n    y\n>>>>>>> feat\n}\n"
    )
    unit = _unit(worktree=worktree, marker_span=(1, 5), uid="u:1")
    cand = _cand("u:1", "    x")
    accepted = [(unit, cand)]
    failures = [VerificationFailure(
        validator="cargo", severity="error",
        message="error[E0433]: failed to resolve", detail={},
    )]
    result, diag = _try_deterministic_brace_repair(failures, worktree, accepted, 0)
    assert result is None


def test_det_repair_defers_on_balanced_splice():
    """If the spliced buffer is already balanced, there's nothing to fix."""
    worktree = (
        "fn main() {\n<<<<<<< HEAD\n    x\n=======\n    y\n>>>>>>> feat\n}\n"
    )
    unit = _unit(worktree=worktree, marker_span=(1, 5), uid="u:1")
    good = _cand("u:1", "    x")  # balanced
    accepted = [(unit, good)]
    failures = [_brace_failure(99)]
    result, diag = _try_deterministic_brace_repair(failures, worktree, accepted, 0)
    assert result is None


def test_det_repair_defers_on_structural_error():
    """RR44-31 (RF-887): the defer contract on a GENUINELY glued
    imbalance line. The old fixture's spliced buffer carried a
    standalone trailing `}` (the imbalance landed THERE, cleaned == "}",
    the outcome assert's guard was always skipped) and the repair
    FIRED with a structural garble (`fn main() {\n    foo() } bar()\n`
    — the legitimate suffix closer removed, fn main() closed mid-line,
    bar() orphaned: token-balanced, structurally wrong). The new
    fixture puts BOTH surplus closers ON the code line (foo() } } bar()
    — the imbalance line itself), so the defer is the only legal
    outcome and the assert is unconditional."""
    worktree = (
        "fn main() {\n<<<<<<< HEAD\n    x\n=======\n    y\n>>>>>>> feat\n"
    )
    unit = _unit(worktree=worktree, marker_span=(1, 5), uid="u:1")
    bad = _cand("u:1", "    foo() } } bar()")  # glued: code + two closers
    accepted = [(unit, bad)]
    spliced = _resolved_buffer(worktree, accepted)
    imb = _brace_imbalance_line(spliced)
    assert imb is not None, "the glued pair must imbalance the buffer"
    from capybase.verification import _strip_strings_comments
    div_line = spliced.split("\n")[imb]
    cleaned = _strip_strings_comments(div_line)[0]
    assert cleaned.strip() != "}", "the imbalance line is GLUED, not standalone"
    failures = [_brace_failure(imb + 1)]
    result, diag = _try_deterministic_brace_repair(
        failures, worktree, accepted, 0)
    assert result is None, (
        "a glued brace line (code + closers) must defer to the LLM, "
        "never a deterministic splice")

def test_balance_removes_trailing_brace_from_code_line():
    """When the extra } is glued to the end of a code line (e.g. ``int x = 1;}``),
    _try_balance_braces should remove it. This is the splice-junction case where
    the LLM's deferred-core resolution accidentally appends a }."""
    from capybase.verification import _brace_imbalance_line, _try_balance_braces
    text = (
        "void foo() {\n"
        "    return 0;\n"
        "}\n"
        "int x = 1;}\n"  # code + extra } glued on
        "void bar() {\n"
        "    return 1;\n"
        "}\n"
    )
    imb = _brace_imbalance_line(text)
    assert imb is not None, "should detect imbalance"
    repaired = _try_balance_braces(text)
    assert repaired is not None, "should fix trailing-} on code line"
    assert _brace_imbalance_line(repaired) is None, "repaired should be balanced"
    assert "int x = 1;}" not in repaired  # the trailing } was removed
    assert "int x = 1;" in repaired       # the code line is preserved


# ---------------------------------------------------------------------------
# _splice_context_snippet: cross-hunk widening (Fix #1)
# ---------------------------------------------------------------------------


def test_splice_snippet_single_unit_default_window():
    """A single-unit conflict gets the default ±5 line window."""
    worktree = (
        "line0\nline1\nline2\nline3\nline4\n"
        "<<<<<<< HEAD\nold\n=======\nnew\n>>>>>>> feat\n"
        "line10\nline11\nline12\nline13\nline14\n"
    )
    unit = _unit(worktree=worktree, marker_span=(5, 9), uid="u:5")
    cand = _cand("u:5", "RESOLVED")
    accepted = [(unit, cand)]
    # Error at line 8 (inside the resolved region).
    failures = [_brace_failure(8)]
    snippet = _splice_context_snippet(failures, worktree, accepted)
    assert ">>>" in snippet  # error line marked
    assert "RESOLVED" in snippet
    # Default window: ~11 lines.
    line_count = len(snippet.strip().split("\n"))
    assert 9 <= line_count <= 13


def test_splice_snippet_anchors_a_duplicate_on_the_offending_row():
    """A duplicate-definition failure lists the name's rows ascending: the
    first is the legitimate original, the LAST the offending duplicate.
    The shared site parse and the message fallback land on the last; the
    detail arm here took the first, so the window and its marker sat on
    the original while attribution blamed the duplicate."""
    worktree = "".join(f"row {n}\n" for n in range(1, 41))
    failure = VerificationFailure(
        validator="duplicate_definition", severity="error",
        message="duplicate definition of 'widget' (rows 4, 30)",
        detail={"lines": [4, 30]})
    snippet = _splice_context_snippet([failure], worktree, [])
    assert " >>>   30 | row 30" in snippet
    assert "row 4" not in snippet       # the original is outside the window


def test_splice_snippet_two_units_widens_to_junction():
    """Two adjacent units: the snippet spans both units when the error is at
    the junction, so the model sees both hunks and their boundary."""
    # Two conflict blocks separated by a few lines.
    worktree = (
        "<<<<<<< HEAD\nunit_a_content\n=======\nold_a\n>>>>>>> feat\n"
        "gap_line_1\ngap_line_2\n"
        "<<<<<<< HEAD\nunit_b_content\n=======\nold_b\n>>>>>>> feat\n"
    )
    unit_a = _unit(worktree=worktree, marker_span=(0, 4), uid="u:0")
    unit_b = _unit(worktree=worktree, marker_span=(7, 11), uid="u:7")
    cand_a = _cand("u:0", "resolved_a")
    cand_b = _cand("u:7", "resolved_b")
    accepted = [(unit_a, cand_a), (unit_b, cand_b)]
    # Error line falls at the junction (near the end of unit A / start of the gap).
    spliced = _resolved_buffer(worktree, accepted)
    # Find the line of resolved_a in the spliced buffer.
    a_line = None
    for i, l in enumerate(spliced.split("\n"), 1):
        if "resolved_a" in l:
            a_line = i
            break
    assert a_line is not None
    failures = [_brace_failure(a_line)]
    snippet = _splice_context_snippet(failures, worktree, accepted)
    # The widened snippet should include content from BOTH units.
    assert "resolved_a" in snippet
    assert "resolved_b" in snippet


def test_splice_snippet_no_error_line_returns_empty():
    """When no error line can be parsed, the snippet is empty (additive only)."""
    worktree = "<<<<<<< HEAD\nold\n=======\nnew\n>>>>>>> feat\n"
    unit = _unit(worktree=worktree, marker_span=(0, 4), uid="u:0")
    cand = _cand("u:0", "resolved")
    accepted = [(unit, cand)]
    failures = [VerificationFailure(
        validator="cargo", severity="error",
        message="build failed", detail={},
    )]
    snippet = _splice_context_snippet(failures, worktree, accepted)
    assert snippet == ""


# ---------------------------------------------------------------------------
# Round 44 — brace-balance: string-aware + language-aware comment stripping
# ---------------------------------------------------------------------------


def test_r44_brace_imbalance_ignores_floor_division_in_string():
    """r44 (HIGH): the brace-balance check stripped ``//`` and ``#`` comments
    BEFORE masking string literals, using BOTH markers for every language. A
    ``//`` or ``#`` inside a string literal was mistaken for a comment, the
    string was cut open, and a ``{`` before it counted as code → phantom brace
    imbalance → a correct merge was escalated. Python floor division ``x = {a // 2}``
    and Rust strings ``"open { // close"`` both triggered it."""
    from capybase.verification import _brace_imbalance_line
    # Python: floor division inside a set literal — balanced, valid code.
    assert _brace_imbalance_line("x = {a // 2}\ny = 1\n", "python") is None, (
        "floor-division // inside a { } flagged as phantom brace imbalance"
    )
    # Rust: a string containing { and // — balanced.
    assert _brace_imbalance_line('let s = "open { // close";\nlet t = 1;\n', "rust") is None


def test_r44_brace_imbalance_language_aware_comment_markers():
    """r44: the wrong language's comment marker must not be stripped. Python's
    ``//`` is floor division (not a comment); Rust's ``#`` is an attribute (not
    a comment). Only the language-correct marker is stripped now."""
    from capybase.verification import _brace_imbalance_line
    # Python: ``//`` is floor division — must NOT be stripped, so a `{` before
    # it (inside a set literal) counts and the line is correctly balanced.
    assert _brace_imbalance_line("x = {a // b}\n", "python") is None
    # Rust: ``#`` is an attribute prefix — must NOT be stripped as a comment.
    # A balanced Rust file with an attribute.
    assert _brace_imbalance_line("#[cfg(test)]\nfn f() {}\n", "rust") is None
    # RR46-17: the DISCRIMINATING fixture — the attribute line carries
    # the file's CLOSING brace; a regression stripping '#' lines as
    # comments would hide it and read a phantom imbalance
    assert _brace_imbalance_line("fn f() {\n#[cfg(test)] }\n", "rust") is None


def test_r44_try_balance_braces_no_false_repair_on_valid_code():
    """r44: _try_balance_braces must NOT repair (append a ``}``) code that's
    actually balanced — the phantom imbalance from comment-in-string must not
    trigger a corrupting repair."""
    from capybase.verification import _try_balance_braces
    # Python floor division — balanced, no repair needed.
    assert _try_balance_braces("x = {a // 2}\ny = 1\n", "python") is None


def test_brace_balance_rust_raw_string_with_braces():
    """The canonical lexer migration: a Rust raw string containing ``{``/``}``
    must not corrupt the brace count. The prior regex-based _mask_strings_and_
    comments leaked raw-string content (it only matched ``"..."`` and split the
    raw string at the embedded quote), so an embedded ``}`` would be counted as
    a brace close → phantom imbalance → false splice-repair."""
    from capybase.verification import _braces_balanced, _brace_imbalance_line
    # A balanced Rust fn whose raw string contains braces.
    src = 'fn f() {\n    let s = r#"contains { and } braces"#;\n    g()\n}\n'
    assert _braces_balanced(src, "rust"), (
        f"raw-string braces corrupted brace count: imbalance at "
        f"{_brace_imbalance_line(src, 'rust')}"
    )


def test_brace_balance_cpp_raw_string_with_braces():
    """Same fix for C++ raw strings R\"(...)\" with embedded braces."""
    from capybase.verification import _braces_balanced
    src = 'void f() {\n  auto s = R"x(contains { and } braces)x";\n  g();\n}\n'
    assert _braces_balanced(src, "cpp"), (
        f"C++ raw-string braces corrupted brace count"
    )


# ---------------------------------------------------------------------------
# _try_deterministic_prefix_dedup: splice-junction prefix duplication (Phase 10)
# ---------------------------------------------------------------------------

from capybase.orchestrator import _try_deterministic_prefix_dedup  # noqa: E402


def _prefix_failure(msg: str) -> VerificationFailure:
    return VerificationFailure(
        validator="cargo", severity="error",
        message=msg, detail={},
    )


def test_prefix_dedup_strips_doubled_use_crate():
    """V7 regression (sea-orm-0018): the marker span excludes the enclosing
    ``use crate::{`` / ``};`` wrapper. A correct resolved_text that re-includes
    the wrapper produces a doubled ``use crate::{`` after splicing → "expected
    identifier, found keyword `use`". The repair strips the redundant wrapper
    from the resolved_text so the existing wrapper (outside the span) is used."""
    # The original file: the wrapper is OUTSIDE the marker span.
    #   use crate::{            ← line 0 (outside span)
    #   <<<<<<< HEAD            ← line 1 (span start)
    #   ...body...
    #   >>>>>>> feat            ← line 5 (span end)
    #   };                      ← line 6 (outside span)
    worktree = (
        "use crate::{\n"
        "<<<<<<< HEAD\n"
        "    error::*, foo,\n"
        "=======\n"
        "    error::*, bar,\n"
        ">>>>>>> feat\n"
        "};\n"
    )
    unit = _unit(worktree=worktree, marker_span=(1, 5), uid="u:1")
    # The model's resolution re-includes the FULL wrapper (redundant).
    bad = _cand("u:1", "use crate::{\n    error::*, foo, bar,\n};")
    accepted = [(unit, bad)]
    failures = [_prefix_failure(
        "error: expected identifier, found keyword `use`"
    )]
    # Before repair: the splice doubles the wrapper.
    spliced_before = _resolved_buffer(worktree, accepted)
    assert spliced_before.count("use crate::{") == 2, "precondition: doubled prefix"
    result = _try_deterministic_prefix_dedup(failures, worktree, accepted, 0)
    assert result is not None, "should detect and strip the doubled wrapper"
    # After repair: only ONE wrapper remains (the one outside the span).
    spliced_after = _resolved_buffer(worktree, result)
    wrapper_count = spliced_after.count("use crate::{")
    assert wrapper_count == 1, (
        f"expected 1 wrapper after dedup, got {wrapper_count}:\n{spliced_after}"
    )
    # The result must be brace-balanced.
    from capybase.verification import _brace_imbalance_line
    assert _brace_imbalance_line(spliced_after, "rust") is None, (
        f"repaired splice is brace-imbalanced:\n{spliced_after}"
    )


def test_prefix_dedup_defers_on_unrelated_error():
    """A cargo error that isn't a prefix-collision signature → defer to LLM."""
    worktree = (
        "use crate::{\n<<<<<<< HEAD\nuse crate::x;\n=======\nuse crate::y;\n>>>>>>> feat\n};\n"
    )
    unit = _unit(worktree=worktree, marker_span=(1, 5), uid="u:1")
    bad = _cand("u:1", "use crate::x;")
    accepted = [(unit, bad)]
    failures = [_prefix_failure("error[E0433]: failed to resolve: `crate::foo`")]
    result = _try_deterministic_prefix_dedup(failures, worktree, accepted, 0)
    assert result is None


def test_prefix_dedup_defers_when_no_duplicate():
    """If the spliced buffer has no consecutive duplicate statement lines,
    there's nothing to strip → defer."""
    worktree = (
        "fn main() {\n<<<<<<< HEAD\n    let x = 1;\n=======\n    let y = 2;\n>>>>>>> feat\n}\n"
    )
    unit = _unit(worktree=worktree, marker_span=(1, 5), uid="u:1")
    good = _cand("u:1", "    let x = 1;\n    let y = 2;")  # no duplication
    accepted = [(unit, good)]
    failures = [_prefix_failure("error: expected identifier, found keyword `let`")]
    result = _try_deterministic_prefix_dedup(failures, worktree, accepted, 0)
    assert result is None


def test_prefix_dedup_does_not_strip_comments_or_blanks():
    """Only structurally-significant statement lines are stripped — never
    comments or blank lines (those are cosmetic duplicates)."""
    from capybase.orchestrator import _is_statement_line
    assert _is_statement_line("use std::io;")
    assert _is_statement_line("pub fn foo() {}")
    assert _is_statement_line("impl Foo for Bar {")
    assert not _is_statement_line("")
    assert not _is_statement_line("// a comment")
    assert not _is_statement_line("# python comment")
    assert not _is_statement_line("    let x = 1;")  # not a statement keyword prefix


def test_prefix_dedup_recognizes_c_cpp_statement_lines():
    """C/C++ function/field headers are statement lines so a doubled header at a
    splice junction is eligible for deterministic prefix-dedup. Regression guard
    for the C/C++ type-introducer keywords added to _STATEMENT_KEYWORDS."""
    from capybase.orchestrator import _is_statement_line, _same_statement_head
    # C/C++ leading forms are recognized.
    assert _is_statement_line("int main(void) {")
    assert _is_statement_line("void process(int n) {")
    assert _is_statement_line("struct point create(void) {")
    assert _is_statement_line("char *read_line(void) {")
    assert _is_statement_line("static int counter = 0;")  # static already a kw
    assert _is_statement_line("int x = 1;")  # doubled assignment is dedupable too
    # Rust/Python behavior unchanged (no regression on the proven langs).
    assert _is_statement_line("pub fn foo() {}")
    assert _is_statement_line("def bar():")
    # Comments still rejected (the # filter is Python-comment semantics; a C/C++
    # preprocessor # line is conservatively treated as non-statement, which only
    # means a doubled #include falls back to the normal merge — correct).
    assert not _is_statement_line("#include <stdio.h>")
    assert not _is_statement_line("// C++ comment")
    # Two DIFFERENT functions with the same type head must NOT be treated as the
    # same statement (no false-positive dedup): same head "int " but neither is a
    # prefix of the other.
    assert not _same_statement_head("int main(void) {", "int compute(void) {")
    # A genuine doubled header (one a prefix of the other) IS the same head.
    assert _same_statement_head("int main", "int main(void) {")


# ---------------------------------------------------------------------------
# _try_boundary_echo_strip: generic splice-boundary echo removal
# (the generalization of prefix_dedup to any line-sequence overlap)
# ---------------------------------------------------------------------------


def _dup_failure(msg="duplicate definition"):
    return VerificationFailure(
        validator="duplicate_definition", severity="error", message=msg,
    )


def test_boundary_overlap_len_detects_prefix_echo():
    """The longest-common-line-prefix between context-before and candidate-head."""
    from capybase.orchestrator import _boundary_overlap_len
    ctx = ["fn foo() {", "    let a = 1;"]
    cand = ["fn foo() {", "    let a = 1;", "    let b = 2;"]
    # Both context lines are echoed at the candidate's head.
    assert _boundary_overlap_len(ctx, cand) == 2
    # No overlap.
    assert _boundary_overlap_len(["unrelated"], cand) == 0
    # Partial overlap (only the last context line matches the first candidate line).
    assert _boundary_overlap_len(["zzz", "fn foo() {"], cand) == 1


def test_overlap_is_actionable_gate():
    """A single delimiter or blank line is weak; multi-line or nontrivial lines pass."""
    from capybase.orchestrator import _overlap_is_actionable
    # Single bare delimiter → not actionable.
    assert not _overlap_is_actionable(["}"])
    assert not _overlap_is_actionable(["};"])
    # Blank line → not actionable.
    assert not _overlap_is_actionable(["   "])
    # Two nonblank lines → actionable.
    assert _overlap_is_actionable(["use std::io;", "use std::fmt;"])
    # One nontrivial line (contains an identifier) → actionable.
    assert _overlap_is_actionable(["fn create_table_from_entity() {"])
    assert _overlap_is_actionable(["use std::io;"])
    # One trivial line (punctuation-only, no identifier) → not actionable.
    assert not _overlap_is_actionable(["{"])
    assert not _overlap_is_actionable(["()"])


def test_boundary_echo_strip_left_dup_function_header():
    """The model echoed the `fn execute() {` that sits immediately before the
    conflict span (and its paired `}` at the end). The strip removes the echoed
    opener; the paired-delimiter exception also strips the echoed closer so the
    result stays brace-balanced."""
    from capybase.orchestrator import _try_boundary_echo_strip
    worktree = (
        "fn execute() {\n"               # line 0 — context BEFORE
        "<<<<<<< HEAD\n"                  # line 1
        "    old_call();\n"               # line 2 (current)
        "=======\n"                       # line 3
        "    new_call();\n"               # line 4 (replayed)
        ">>>>>>> feat\n"                  # line 5
        "}\n"                             # line 6 — context AFTER
    )
    unit = _unit(worktree=worktree, marker_span=(1, 5), uid="u:1")
    # The model re-stated the enclosing fn header + its closing brace.
    cand = _cand("u:1", "fn execute() {\n    new_call();\n}")
    accepted = [(unit, cand)]
    result = _try_boundary_echo_strip([], worktree, accepted, 0)
    assert result is not None, "should strip the echoed fn header + paired closer"
    det, diag = result
    u, c = det[0]
    assert diag["left_overlap"] == 1
    assert diag["variant"] == "both"  # paired closer stripped in tandem
    # The stripped candidate no longer contains the echoed header.
    assert not c.resolved_text.startswith("fn execute()")
    assert "new_call()" in c.resolved_text


def test_boundary_echo_strip_right_dup_closing_brace():
    """The model echoed the `}` that sits immediately after the conflict span,
    with a multi-line candidate where the closer is part of a nontrivial suffix
    (≥2 nonblank lines, so the closer doesn't stand alone)."""
    from capybase.orchestrator import _try_boundary_echo_strip
    worktree = (
        "fn execute() {\n"               # line 0 — context BEFORE
        "<<<<<<< HEAD\n"                  # line 1
        "    old_call();\n"               # line 2
        "=======\n"                       # line 3
        "    new_call();\n"               # line 4
        ">>>>>>> feat\n"                  # line 5
        "    helper();\n"                 # line 6 — context AFTER (2 lines)
        "}\n"                             # line 7
    )
    unit = _unit(worktree=worktree, marker_span=(1, 5), uid="u:1")
    # The model echoed the two context-after lines at the end of its candidate.
    cand = _cand("u:1", "    new_call();\n    helper();\n}")
    accepted = [(unit, cand)]
    result = _try_boundary_echo_strip([], worktree, accepted, 0)
    assert result is not None
    det, diag = result
    assert diag["right_overlap"] == 2  # both context-after lines echoed
    assert diag["variant"] == "right"
    assert not det[0][1].resolved_text.endswith("}")


def test_boundary_echo_strip_both_sides():
    """The model echoed both the fn header (before) and the closing brace (after)."""
    from capybase.orchestrator import _try_boundary_echo_strip
    worktree = (
        "fn execute() {\n"
        "<<<<<<< HEAD\n    old();\n=======\n    new();\n>>>>>>> feat\n"
        "}\n"
    )
    unit = _unit(worktree=worktree, marker_span=(1, 5), uid="u:1")
    cand = _cand("u:1", "fn execute() {\n    new();\n}")
    accepted = [(unit, cand)]
    result = _try_boundary_echo_strip([], worktree, accepted, 0)
    assert result is not None
    _, diag = result
    assert diag["variant"] == "both"
    assert diag["left_overlap"] == 1
    assert diag["right_overlap"] == 1


def test_boundary_echo_strip_multi_line_use_block():
    """A duplicated multi-line `pub use crate::{...};` block — the axum-0020 shape
    that the import-only file_linker misses when it's a module_stmt duplicate."""
    from capybase.orchestrator import _try_boundary_echo_strip
    worktree = (
        "pub use crate::{\n"              # line 0 — context BEFORE (2 lines)
        "    runtime::Handle,\n"          # line 1
        "<<<<<<< HEAD\n"                  # line 2
        "    task::JoinHandle,\n"         # line 3
        "=======\n"                       # line 4
        "    task::JoinHandle,\n"         # line 5
        ">>>>>>> feat\n"                  # line 6
        "};\n"                            # line 7 — context AFTER
    )
    unit = _unit(worktree=worktree, marker_span=(2, 6), uid="u:1")
    # The model re-stated the whole `pub use crate::{` block above the span.
    cand = _cand("u:1", "pub use crate::{\n    runtime::Handle,\n    task::JoinHandle,")
    accepted = [(unit, cand)]
    result = _try_boundary_echo_strip([], worktree, accepted, 0)
    assert result is not None
    _, diag = result
    assert diag["left_overlap"] == 2  # both context lines echoed
    assert diag["variant"] == "left"


def test_boundary_echo_strip_declines_on_single_delimiter():
    """A single echoed `}` is weak evidence — decline (could be a legitimate
    repeated delimiter, and stripping it could unbalance the file)."""
    from capybase.orchestrator import _try_boundary_echo_strip
    worktree = (
        "fn a() {}\n"
        "<<<<<<< HEAD\n    x\n=======\n    y\n>>>>>>> feat\n"
        "}\n"
    )
    unit = _unit(worktree=worktree, marker_span=(1, 5), uid="u:1")
    # Only a single `}` echoed — not actionable.
    cand = _cand("u:1", "    y\n}")
    accepted = [(unit, cand)]
    result = _try_boundary_echo_strip([], worktree, accepted, 0)
    assert result is None, "single-delimiter echo must not be stripped"


def test_boundary_echo_strip_declines_on_no_overlap():
    """When the candidate doesn't echo any context, decline."""
    from capybase.orchestrator import _try_boundary_echo_strip
    worktree = (
        "use std::io;\n"
        "<<<<<<< HEAD\n    old();\n=======\n    new();\n>>>>>>> feat\n"
        "fn main() {}\n"
    )
    unit = _unit(worktree=worktree, marker_span=(1, 5), uid="u:1")
    cand = _cand("u:1", "    new();")  # no echo
    accepted = [(unit, cand)]
    assert _try_boundary_echo_strip([], worktree, accepted, 0) is None


def test_boundary_echo_strip_declines_when_strip_empties_candidate():
    """If stripping the overlap would leave an empty candidate, decline — empty
    output remains a failure unless another rule establishes the deletion."""
    from capybase.orchestrator import _try_boundary_echo_strip
    worktree = (
        "fn foo() { }\n"
        "<<<<<<< HEAD\nfn foo() { }\n=======\nfn foo() { }\n>>>>>>> feat\n"
        "fn bar() {}\n"
    )
    unit = _unit(worktree=worktree, marker_span=(1, 5), uid="u:1")
    # The candidate IS exactly the echoed line — stripping it empties the result.
    cand = _cand("u:1", "fn foo() { }")
    accepted = [(unit, cand)]
    result = _try_boundary_echo_strip([], worktree, accepted, 0)
    assert result is None, "must not strip to empty"


def test_boundary_echo_strip_returns_a_variant_that_re_splices_balanced():
    """The rung derives; the caller's whole-file loop validates (same as
    prefix_dedup). The strip trims the echoed boundary lines — here BOTH
    boundaries — and its own splice gate keeps only a balanced result."""
    from capybase.orchestrator import _try_boundary_echo_strip
    worktree = (
        "fn outer() {\n"
        "<<<<<<< HEAD\n    inner()\n=======\n    inner2()\n>>>>>>> feat\n"
        "    closer();\n}\n"
    )
    unit = _unit(worktree=worktree, marker_span=(1, 5), uid="u:1")
    # Echo includes `fn outer() {` at the left boundary and the tail's
    # `closer();\n}` at the right — the BOTH-side trim is what re-splices
    # balanced. RR48-12: the candidate's shape is load-bearing — the
    # paired-delimiter exception reads the trailing closer; anyone
    # normalizing the fixture's line set re-trips the strip's own gates.
    cand = _cand("u:1", "fn outer() {\n    inner2()\n    closer();\n}")
    accepted = [(unit, cand)]
    # The rung derives; the caller's whole-file loop validates (same as
    # prefix_dedup) — the rung itself returns the trimmed variant, and
    # its own splice gate keeps only a balanced result.
    result = _try_boundary_echo_strip([], worktree, accepted, 0)
    assert result is not None, "the trimmed variant must return"
    det, _ = result
    re_spliced = _resolved_buffer(worktree, det)
    assert _brace_imbalance_line(re_spliced) is None, (
        "if a variant is returned, the re-spliced result must be balanced"
    )


# ---------------------------------------------------------------------------
# Per-unit reachability: _strip_boundary_echo (the shared core)
# ---------------------------------------------------------------------------


def test_strip_boundary_echo_catches_wrapping_echo_per_unit():
    """The reachability fix (axum-0029 shape): the model re-stated the enclosing
    `use tower::{...};` wrapper around the conflict span. At per-unit time this
    produces a nested-duplicate parse error (`use tower:{ use tower:{...} }`)
    that fails syntax validation and escalates BEFORE the whole-file repair loop.
    The _strip_boundary_echo core — now called from _apply_deterministic_closure
    BEFORE validation — catches the echo and strips it, so the candidate reaches
    validation clean.

    This test verifies the core helper directly (the per-unit call site wraps it
    in try/except and applies it to cand.resolved_text)."""
    from capybase.orchestrator import _strip_boundary_echo
    # The conflict span sits inside a `use tower::{...};` block. The marker
    # covers only the inner member lines; the wrapper is outside the span.
    worktree = (
        "use tower::{\n"                       # line 0 — wrapper opener (context BEFORE)
        "<<<<<<< HEAD\n"                        # line 1
        "    util::{MapErrLayer},\n"            # line 2 (current)
        "=======\n"                             # line 3
        "    util::{BoxCloneService, MapErrLayer},\n"  # line 4 (replayed)
        ">>>>>>> feat\n"                        # line 5
        "    ServiceExt,\n"                     # line 6 — wrapper member (context AFTER)
        "};\n"                                  # line 7 — wrapper closer (context AFTER)
    )
    # The model echoed the enclosing wrapper on BOTH sides of the conflict.
    # (Exact echo — the overlap detector requires verbatim line match.)
    resolved = (
        "use tower::{\n"
        "    util::{BoxCloneService, MapErrLayer},\n"
        "    ServiceExt,\n"
        "};"
    )
    result = _strip_boundary_echo(resolved, worktree, (1, 5), "rust")
    assert result is not None, "should strip the wrapping echo"
    text, diag = result
    # The stripped text should no longer contain the echoed wrapper opener.
    assert not text.startswith("use tower")
    assert "BoxCloneService" in text  # the actual conflict content survives
    # RR46-17: the exact probe values — the old `>= 1` admitted
    # over-strips and right_overlap was never asserted
    assert diag == {"variant": "both", "left_overlap": 1,
                    "right_overlap": 2}, diag


def test_strip_boundary_echo_declines_on_clean_candidate():
    """The core helper declines when there's no boundary echo — a candidate that
    correctly resolves only the span content passes through unchanged."""
    from capybase.orchestrator import _strip_boundary_echo
    worktree = (
        "use tower::{\n"
        "<<<<<<< HEAD\n    util::{MapErrLayer},\n=======\n"
        "    util::{BoxCloneService, MapErrLayer},\n>>>>>>> feat\n"
        "    ServiceExt,\n};\n"
    )
    # A clean resolution (no wrapper echo).
    resolved = "    util::{BoxCloneService, MapErrLayer},"
    assert _strip_boundary_echo(resolved, worktree, (1, 5), "rust") is None


def test_boundary_echo_strip_keeps_marker_span_not_whole_file():
    """Regression guard (sqlite-history-0001): the stripped candidate is a
    FRAGMENT, not a complete file. Converting to whole_file wrote the fragment
    as the entire file (282 bytes for an 11K-char file). The unit must keep its
    marker_span so the splice composes the stripped text with the surrounding
    original file context."""
    from capybase.orchestrator import _try_boundary_echo_strip
    worktree = (
        "fn execute() {\n"               # line 0 — context BEFORE
        "<<<<<<< HEAD\n"                  # line 1
        "    old_call();\n"               # line 2 (current)
        "=======\n"                       # line 3
        "    new_call();\n"               # line 4 (replayed)
        ">>>>>>> feat\n"                  # line 5
        "}\n"                             # line 6 — context AFTER
    )
    unit = _unit(worktree=worktree, marker_span=(1, 5), uid="u:1")
    # The model re-stated the enclosing fn header + its closing brace.
    cand = _cand("u:1", "fn execute() {\n    new_call();\n}")
    accepted = [(unit, cand)]
    result = _try_boundary_echo_strip([], worktree, accepted, 0)
    assert result is not None
    det, diag = result
    u, c = det[0]
    # The unit must KEEP its marker_span (NOT converted to whole_file/None).
    # A whole_file conversion would write the stripped fragment as the entire
    # file, discarding the surrounding original context.
    assert u.marker_span == (1, 5), (
        f"marker_span must be preserved (not whole_file); got {u.marker_span}"
    )
    assert u.unit_kind != "whole_file", (
        f"unit_kind must not be whole_file; got {u.unit_kind}"
    )


# ---------------------------------------------------------------------------
# S30-170: windowed sub-run matching (cython-0054's echo skipped the flush
# lines — comments sat directly above the span, so the flush-adjacent probe
# returned 0 while a real echo sat one line further out)
# ---------------------------------------------------------------------------


def test_windowed_matcher_finds_sub_run_echo_the_adjacent_probe_misses():
    """The cython-0054 shape. The context window above the span ends with two
    comment lines (flush-adjacent); the model echoed the `else:` / `if
    needs_gc:` pair one line FURTHER OUT. The adjacent probe requires the
    echo to end flush at the span edge — it returns 0. The windowed matcher
    finds the 2-line sub-run at j=1."""
    from capybase.orchestrator import (
        _boundary_overlap_len, _boundary_windowed_overlap_len,
        _strip_boundary_echo,
    )
    worktree = (
        "    total = 0\n"                    # line 0
        "    else:\n"                        # line 1 — the echoed pair, NOT flush
        "        if needs_gc:\n"             # line 2 — (comments sit below)
        "        # gc note one\n"            # line 3 — flush-adjacent lines
        "        # gc note two\n"            # line 4
        "<<<<<<< HEAD\n"                     # line 5 — span start
        "    old_body()\n"                   # line 6
        "=======\n"                          # line 7
        "    new_body()\n"                   # line 8
        ">>>>>>> feat\n"                     # line 9 — span end
        "    return total\n"                 # line 10 — context after
    )
    context = worktree.split("\n")[0:5]
    # The model's fragment: the echoed pair prefixed the real content.
    resolved = (
        "    else:\n"
        "        if needs_gc:\n"
        "    new_body()\n"
    )
    cand_lines = resolved.split("\n")
    # The flush-adjacent probe misses (the echo does not abut the span edge):
    assert _boundary_overlap_len(context, cand_lines) == 0
    # The windowed matcher finds the 2-line sub-run (longest k, any j):
    assert _boundary_windowed_overlap_len(context, cand_lines) == 2
    # And the strip core now acts on it:
    result = _strip_boundary_echo(resolved, worktree, (5, 9), "python")
    assert result is not None, "the windowed matcher must catch the sub-run echo"
    text, diag = result
    assert not text.startswith("    else:")
    assert "new_body()" in text  # the real content survives
    assert diag["variant"] == "left"
    assert diag["left_overlap"] == 2


def test_windowed_matcher_agrees_with_adjacent_on_flush_echo():
    """Flush-adjacency is the j=len(context)-k special case: when the echo
    abuts the span edge, the windowed matcher returns the SAME k."""
    from capybase.orchestrator import (
        _boundary_overlap_len, _boundary_windowed_overlap_len,
    )
    context = ["mod a;", "fn foo() {"]
    cand = ["fn foo() {", "    inner();", "}"]
    assert _boundary_overlap_len(context, cand) == 1
    assert _boundary_windowed_overlap_len(context, cand) == 1


def test_windowed_matcher_declines_head_matching_nothing_in_window():
    """A candidate whose head matches NO contiguous sub-run of the context
    window declines — windowed does not weaken the exact-equality bar."""
    from capybase.orchestrator import _strip_boundary_echo
    worktree = (
        "fn outer() {\n"
        "<<<<<<< HEAD\n    old();\n=======\n    new();\n>>>>>>> feat\n"
        "    other();\n}\n"
    )
    # Head shares vocabulary with the context but no exact line equality.
    resolved = "    brand_new_thing();\n    new();"
    assert _strip_boundary_echo(resolved, worktree, (1, 5), "rust") is None


def test_windowed_matcher_right_side_sub_run_mirror():
    """The right-boundary mirror: the candidate TAIL echoes a sub-run of the
    after-context that does not start flush at the span's next line."""
    from capybase.orchestrator import (
        _boundary_suffix_overlap_len, _boundary_windowed_suffix_overlap_len,
        _strip_boundary_echo,
    )
    worktree = (
        "def run():\n"                      # line 0
        "<<<<<<< HEAD\n"                    # line 1
        "    old = 1\n"                     # line 2
        "=======\n"                         # line 3
        "    new = 2\n"                     # line 4
        ">>>>>>> feat\n"                    # line 5
        "    prepare()\n"                   # line 6 — flush line after span
        "    # teardown note\n"             # line 7 — echoed sub-run starts here
        "    return None\n"                 # line 8
        "\n"                                # line 9
    )
    ctx_after = worktree.split("\n")[6:11]
    # No trailing newline: a trailing "" after the echoed tail would mask it
    # (candidate-side conservatism, same as the flush probe).
    resolved = (
        "    new = 2\n"
        "    # teardown note\n"
        "    return None"
    )
    cand_lines = resolved.split("\n")
    # The flush probe requires the tail to equal ctx[:k] — it misses.
    assert _boundary_suffix_overlap_len(cand_lines, ctx_after) == 0
    assert _boundary_windowed_suffix_overlap_len(cand_lines, ctx_after) == 2
    result = _strip_boundary_echo(resolved, worktree, (1, 5), "python")
    assert result is not None
    text, diag = result
    assert not text.rstrip("\n").endswith("return None")
    assert "new = 2" in text
    assert diag["variant"] == "right"
    assert diag["right_overlap"] == 2


def test_windowed_matcher_declines_when_strip_empties_candidate():
    """Safety decline under the windowed matcher: a candidate that is ONLY
    the echoed sub-run strips to empty — declined (an empty result remains
    a failure)."""
    from capybase.orchestrator import _strip_boundary_echo
    worktree = (
        "    total = 0\n"
        "    else:\n"
        "        if needs_gc:\n"
        "        # gc note\n"
        "<<<<<<< HEAD\n    old()\n=======\n    new()\n>>>>>>> feat\n"
        "    return total\n"
    )
    # The candidate is exactly the echoed pair (plus its indentation) —
    # stripping the left overlap empties it.
    resolved = "    else:\n        if needs_gc:"
    assert _strip_boundary_echo(resolved, worktree, (4, 8), "python") is None


def test_windowed_matcher_declines_on_brace_imbalanced_strip():
    """Safety decline under the windowed matcher: when the trimmed candidate
    spliced into the file is brace-unbalanced, the strip is declined."""
    from capybase.orchestrator import _strip_boundary_echo
    # The echoed `if kept {` sits one line out (a comment is flush-adjacent);
    # stripping it removes an opener whose closer stays in the candidate.
    worktree = (
        "fn work() {\n"
        "    if kept {\n"
        "    // flush comment\n"
        "<<<<<<< HEAD\n    old();\n=======\n    new();\n>>>>>>> feat\n"
        "}\n"
    )
    resolved = (
        "    if kept {\n"
        "        new();\n"
        "    }\n"
        "}\n"
    )
    assert _strip_boundary_echo(resolved, worktree, (3, 7), "rust") is None


# ---------------------------------------------------------------------------
# S30-170: the unit-gate echo rescue (failure-gated, one trim + re-verify,
# accepted only on pass)
# ---------------------------------------------------------------------------


def _rescue_orch(verify_fn):
    from capybase.orchestrator import Orchestrator
    events = []
    orch = object.__new__(Orchestrator)
    orch.journal = SimpleNamespace(
        emit=lambda event, payload=None, **kw: events.append((event, payload)))
    orch.step = 0
    orch.verification = SimpleNamespace(verify=verify_fn)
    orch._journal_validation = lambda *a, **k: None
    return orch, events


def _echo_fixture():
    """The 0054-shaped unit + candidate: the raw text carries the sub-run
    echo; the stripped text is clean."""
    worktree = (
        "    total = 0\n"
        "    else:\n"
        "        if needs_gc:\n"
        "        # gc note one\n"
        "        # gc note two\n"
        "<<<<<<< HEAD\n    old_body()\n=======\n    new_body()\n"
        ">>>>>>> feat\n"
        "    return total\n"
    )
    unit = _unit(worktree=worktree, marker_span=(5, 9), uid="u:54",
                 language="python")
    raw = _cand("u:54", "    else:\n        if needs_gc:\n    new_body()\n")
    return unit, raw


def test_unit_gate_echo_rescue_accepts_on_pass():
    """(f) A failing raw candidate whose stripped variant passes the unit
    verify is ACCEPTED — the accepted text is the stripped one, carrying the
    +boundary_echo_strip provenance and the journaled rescue event."""
    calls = []

    def verify(unit, cand):
        calls.append(cand.resolved_text)
        # The echo is what fails the unit (the 0054 IndentationError shape);
        # the stripped text passes.
        return SimpleNamespace(passed=not cand.resolved_text.startswith(
            "    else:"), hard_failures=[])

    orch, events = _rescue_orch(verify)
    unit, raw = _echo_fixture()
    result = orch._try_unit_gate_echo_rescue(
        unit, raw, SimpleNamespace(passed=False, hard_failures=[]))
    assert result is not None
    cand, val = result
    assert val.passed
    assert not cand.resolved_text.startswith("    else:")
    assert cand.provenance.endswith("+boundary_echo_strip")
    assert cand.candidate_id == raw.candidate_id
    strips = [p for e, p in events if e == "boundary_echo_strip"]
    assert len(strips) == 1
    assert strips[0]["stage"] == "unit_gate_rescue"
    assert strips[0]["variant"] == "left"
    assert strips[0]["left_overlap"] == 2
    assert strips[0]["rescue_passed"] is True
    # The rescue verified exactly ONE trial candidate — the stripped text
    # (the raw failure was already established by the caller; a passing
    # candidate costs zero extra verifies).
    assert calls == ["    new_body()\n"]


def test_unit_gate_echo_rescue_honest_decline_on_re_fail():
    """(g) When the stripped variant ALSO fails, nothing is accepted — the
    original failure stands — but the strip event is still journaled with
    rescue_passed=False (the honest attempt)."""
    def verify(unit, cand):
        return SimpleNamespace(passed=False, hard_failures=[])

    orch, events = _rescue_orch(verify)
    unit, raw = _echo_fixture()
    result = orch._try_unit_gate_echo_rescue(
        unit, raw, SimpleNamespace(passed=False, hard_failures=[]))
    assert result is None
    strips = [p for e, p in events if e == "boundary_echo_strip"]
    assert len(strips) == 1
    assert strips[0]["stage"] == "unit_gate_rescue"
    assert strips[0]["rescue_passed"] is False


def test_unit_gate_echo_rescue_never_touches_passing_candidate():
    """(h) Failure-gated: a PASSING candidate is never touched — no strip
    proposal, no extra verify, no event."""
    calls = []

    def verify(unit, cand):
        calls.append(cand.resolved_text)
        return SimpleNamespace(passed=True, hard_failures=[])

    orch, events = _rescue_orch(verify)
    unit, raw = _echo_fixture()
    result = orch._try_unit_gate_echo_rescue(
        unit, raw, SimpleNamespace(passed=True, hard_failures=[]))
    assert result is None
    assert calls == []  # zero extra verifies
    assert not [e for e, _ in events if e == "boundary_echo_strip"]


def test_unit_gate_echo_rescue_no_echo_no_verify():
    """A failing candidate with NO echo in the window costs nothing: the
    matcher declines before any verify runs."""
    calls = []

    def verify(unit, cand):
        calls.append(cand.resolved_text)
        return SimpleNamespace(passed=False, hard_failures=[])

    orch, events = _rescue_orch(verify)
    worktree = (
        "fn outer() {\n"
        "<<<<<<< HEAD\n    old();\n=======\n    new();\n>>>>>>> feat\n"
        "    other();\n}\n"
    )
    unit = _unit(worktree=worktree, marker_span=(1, 5), uid="u:clean")
    raw = _cand("u:clean", "    brand_new_thing();\n    new();")
    result = orch._try_unit_gate_echo_rescue(
        unit, raw, SimpleNamespace(passed=False, hard_failures=[]))
    assert result is None
    assert calls == []
    assert not [e for e, _ in events if e == "boundary_echo_strip"]



# ---------------------------------------------------------------------------
# S30-173: composed-coordinate out-of-span attribution (duckdb-0099 — a
# splice that shrinks a block shifts context into the old span's range,
# making a context-owned failure look unit-owned)
# ---------------------------------------------------------------------------


class _Fail:
    def __init__(self, message="", detail=None, validator="syntax"):
        self.message = message
        self.detail = detail or {}
        self.validator = validator


class _SpanUnit:
    def __init__(self, marker_span):
        self.marker_span = marker_span


def test_splice_with_ranges_multi_unit_shift_arithmetic():
    """The composed ranges: each resolution's occupied lines in the OUTPUT
    text, in the caller's order — the shift arithmetic the snippet used to
    duplicate."""
    from capybase.adapters.parsers import splice_all_resolutions_with_ranges
    original = (
        "a\n" "M1\n" "M2\n" "M3\n" "b\n" "c\n" "N1\n" "N2\n" "d\n"
    )
    # Block 1 (lines 1-3) shrinks 3->1; block 2 (lines 6-7) grows 2->3.
    text, entries = splice_all_resolutions_with_ranges(
        original, [((6, 7), "x\ny\nz"), ((1, 3), "one")])
    assert text == "a\none\nb\nc\nx\ny\nz\nd\n"
    # Caller order preserved: entry[0] is the (6,7) resolution, whose
    # composed range shifted UP by the 2-line shrink above it.
    assert entries[0][0] == (6, 7)
    assert entries[0][1] == (4, 6)   # 6 - 2 shift -> 4, three lines
    assert entries[1][0] == (1, 3)
    assert entries[1][1] == (1, 1)   # unchanged, first block


def test_splice_with_ranges_empty_resolution_occupies_nothing():
    """RR-F-07 tightened the contract: an empty resolution occupies ZERO
    lines in the composed TEXT too (the old behavior kept one blank
    line, desyncing later units' composed spans by +1 per empty)."""
    from capybase.adapters.parsers import splice_all_resolutions_with_ranges
    text, entries = splice_all_resolutions_with_ranges(
        "a\nM1\nM2\nb\n", [((1, 2), "")])
    assert text == "a\nb\n"    # zero lines where the block was
    assert entries[0][1] == (1, 0)  # inverted range: contains nothing


def test_parse_failure_line_precedence():
    from capybase.orchestrator import _parse_failure_line
    # Structured detail wins over message regexes.
    assert _parse_failure_line(_Fail("line 9", detail={"brace_imbalance_line": 4})) == 4
    # Python "line N" shape before the gcc shape.
    assert _parse_failure_line(_Fail("SyntaxError on line 12")) == 12
    # gcc file:line:col shape.
    gcc = "src/x.cpp:23:65: error: no match for \u2018operator=\u2019"
    assert _parse_failure_line(_Fail(gcc)) == 23
    assert _parse_failure_line(_Fail("unhelpful message")) is None


def test_failure_lines_out_of_span_detector():
    from capybase.orchestrator import _failure_lines_out_of_span
    gcc = "src/x.cpp:23:65: error: no match for \u2018operator=\u2019"
    # All parseable lines outside every range -> context-owned.
    oos, lines = _failure_lines_out_of_span([_Fail(gcc)], [(19, 20)])
    assert oos is True and lines == [23]
    # One line inside -> not context-owned.
    oos, _ = _failure_lines_out_of_span(
        [_Fail(gcc), _Fail("line 20")], [(19, 20)])
    assert oos is False
    # No parseable line -> not evidence (legacy path).
    oos, lines = _failure_lines_out_of_span([_Fail("mystery")], [(19, 20)])
    assert oos is False and lines == []


def test_attribution_prefers_composed_coordinates_the_0099_shape():
    """duckdb-0099: a 6-line marker block replaced by a 2-line merge moves
    the failing context line (composed 23) INSIDE the old marker span
    [19,24] but OUTSIDE the composed range [19,20]. Marker-coordinate
    attribution blames the unit; composed attribution exonerates it."""
    from capybase.adapters.parsers import splice_all_resolutions_with_ranges
    original = "\n".join(
        ["ctx"] * 19                       # lines 0-18
        + ["<<<<<<< A", "cur", "=======", "rep1", "rep2", ">>>>>>> B"]  # 19-24
        + ["after1", "result = f();", "after3"])  # 25-27
    merge = "MatcherResult sig() {\n\tdecl;"
    _, entries = splice_all_resolutions_with_ranges(original, [((19, 24), merge)])
    assert entries[0][1] == (19, 20)
    unit = _SpanUnit((19, 24))
    gcc = "matcher.cpp:23:65: error: no match for \u2018operator=\u2019"
    # The mixup: marker coordinates blame the unit...
    assert _attribute_whole_file_failure([_Fail(gcc)], [unit]) == 0
    # ...composed coordinates exonerate it (context-owned).
    assert _attribute_whole_file_failure(
        [_Fail(gcc)], [unit], [entries[0][1]]) == -1
    # And an error INSIDE the merge still attributes under composed coords.
    inside = "matcher.cpp:20:2: error: bad"
    assert _attribute_whole_file_failure(
        [_Fail(inside)], [unit], [entries[0][1]]) == 0


def test_rr3_14_trailing_newline_resolution_no_blank_line():
    """RR3-14 (HIGH, fails pre-fix): a resolution text carrying a
    trailing newline was APPENDED raw into the lines list — the join
    rendered a spurious blank line after the block ("l1\\na\\nb\\n\\nl3");
    a "\\n"-only resolution rendered TWO blanks. The RR3-12 law applies:
    split on "\\n", drop exactly ONE trailing empty."""
    from capybase.adapters.parsers import splice_all_resolutions
    orig = "l1\n<<<\nm1\n>>>\nl3\n"
    # span covers the marker lines (1..2); text carries a trailing \n
    out = splice_all_resolutions(orig, [((1, 3), "a\nb\n")])
    assert out == "l1\na\nb\nl3\n", repr(out)
    # a "\n"-only resolution = ONE blank line
    out2 = splice_all_resolutions(orig, [((1, 3), "\n")])
    assert out2 == "l1\n\nl3\n", repr(out2)
    # a real blank final line above the artifact SURVIVES
    out3 = splice_all_resolutions(orig, [((1, 3), "a\n\n")])
    assert out3 == "l1\na\n\nl3\n", repr(out3)
    # CONTROL: the no-trailing-newline convention (today's correct join)
    out4 = splice_all_resolutions(orig, [((1, 3), "a\nb")])
    assert out4 == "l1\na\nb\nl3\n", repr(out4)


def test_rr3_14_tail_span_keeps_the_file_terminator():
    """THE CONTEXT LAW'S OTHER HALF (the terminal-beam contract the
    first cut broke): a TAIL span's trailing newline is the file's
    POSIX terminator — the trailing-\"\" split element IS the
    terminator in this lines model. A whole-file candidate carrying
    'fixed\\n' splices to a file that still ENDS with the newline the
    gate judges."""
    from capybase.adapters.parsers import splice_all_resolutions
    orig = "old1\nold2\nold3\n"        # lines 0..2 + terminator
    out = splice_all_resolutions(orig, [((0, 2), "fixed\n")])
    assert out == "fixed\n", repr(out)
    # a mid-file span followed only by the original's terminator line:
    # the successor supplies it — pop stays correct
    out2 = splice_all_resolutions(orig, [((0, 1), "a\n")])
    assert out2 == "a\nold3\n", repr(out2)


def test_boundary_echo_strip_declines_via_the_production_balance_gate():
    """RR47-09 (RF-936): the balance-decline gate (edit_patterns.py's
    `_brace_imbalance_line(spliced)` refusal) was unpinned REPO-WIDE —
    the fixture above lands BALANCED (probed by the round: the no-hook
    drive ACCEPTS), so its decline is stub-forced through the test-only
    verify seam, and deleting the production gate kept every test
    green. This fixture is the audit's constructed shape — the
    candidate echoes the head AND carries an extra closer, so the
    STRIPPED splice is genuinely unbalanced and the PRODUCTION gate is
    the decline path (no verify_fn — the production call site's own
    shape)."""
    from capybase.orchestrator import _try_boundary_echo_strip
    worktree = (
        "fn a() {\n"
        "<<<<<<< HEAD\n    x();\n=======\n    y();\n>>>>>>> feat\n"
        "}\n"
    )
    unit = _unit(worktree=worktree, marker_span=(1, 5), uid="u:1")
    # echoes the head line; the extra `}` survives the strip -> the
    # spliced file has one unmatched closer -> the gate refuses
    cand = _cand("u:1", "fn a() {\n    y();\n}\n}\n")
    result = _try_boundary_echo_strip([], worktree, [(unit, cand)], 0)
    assert result is None, (
        f"an unbalanced stripped splice must decline at the PRODUCTION "
        f"balance gate, not the verify seam;\n{result!r}")


def test_splice_snippet_message_fallback_reads_the_coordinate_first():
    """The splice-context snippet's last resort reads the failure's
    message for a line. It knew only the prose form — ``line N`` — so a
    diagnostic that carried only the compiler's coordinate yielded no
    snippet, and one carrying both forms centred the window on the prose
    line (a note, a quote, a hint). The site extractor reads the
    coordinate first and the prose arm behind it; the fallback does too."""
    worktree = "".join(f"line{i}\n" for i in range(1, 31))

    def marked_line(message):
        f = VerificationFailure(validator="build_test", severity="error",
                                message=message, detail={})
        snippet = _splice_context_snippet([f], worktree, [])
        hits = [ln for ln in snippet.split("\n") if ">>>" in ln]
        assert len(hits) == 1, snippet
        return hits[0]

    assert "line22" in marked_line("src/f.c:22:5: error: expected ';'")
    assert "line22" in marked_line(
        "the splice broke near line 4: src/f.c:22:5: error: expected ';'")
    assert "line4" in marked_line("syntax error at line 4")
