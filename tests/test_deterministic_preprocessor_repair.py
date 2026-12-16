"""Deterministic preprocessor repair + cross-unit attribution (Layer 1 + Layer 2).

Layer 1: ``_try_balance_preprocessor`` + ``_try_deterministic_preprocessor_repair``
fix a whole-file ``#if/#endif`` imbalance deterministically, skipping the LLM
call when a single edit (remove a stray bare ``#endif``, append a missing
``#endif``) fully balances the spliced file. This is the cross-unit analogue of
the brace repair — the entity-splitting + splice pipeline can leave a
preprocessor imbalance that no single sub-unit owns (a conflict region sliced
mid-file whose matching directive is upstream/downstream of the marker block).

Layer 2: ``_attribute_whole_file_failure`` now reads the
``preprocessor_imbalance_line`` detail key (previously only salvaged via the
message regex), and ``_splice_context_snippet`` widens its window to the
enclosing ``#if/#endif`` region so the model sees the conditional context.
"""

from __future__ import annotations

from capybase.conflict_model import ConflictSide, ConflictUnit, CandidateResolution
from capybase.orchestrator import (
    _attribute_whole_file_failure,
    _resolved_buffer,
    _splice_context_snippet,
    _try_deterministic_preprocessor_repair,
)
from capybase.verification import (
    VerificationFailure,
    _c_rawline_dupes,
    _preprocessor_imbalance_line,
    _try_balance_preprocessor,
)


def _unit(*, worktree, marker_span, uid="u", language="c"):
    return ConflictUnit(
        session_id="s", step_index=0, path="a.c", language=language,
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


def _pp_failure(line: int) -> VerificationFailure:
    return VerificationFailure(
        validator="syntax", severity="error",
        message=(
            f"splice coherence: unbalanced preprocessor directives "
            f"at line {line} (missing #endif or extra #endif)"
        ),
        detail={"preprocessor_imbalance_line": line},
    )


# ---------------------------------------------------------------------------
# _try_balance_preprocessor: direct unit tests of the balancer
# ---------------------------------------------------------------------------

def test_balance_removes_stray_endif():
    """An extra bare #endif (depth goes negative) is removed in one edit.

    The stray #endif must NOT be the last directive (a trailing stray #endif
    is the truncated-slice signature, which defers to the model). Here real
    content follows the stray, so removal is unambiguous."""
    text = "\n".join([
        "#ifdef X",
        "int a(void){return 0;}",
        "#endif",
        "#endif",  # stray — depth goes -1
        "int after(void){return 1;}",  # real content after the stray
    ])
    assert _preprocessor_imbalance_line(text) is not None
    result = _try_balance_preprocessor(text)
    assert result is not None
    assert _preprocessor_imbalance_line(result) is None
    # The stray #endif line was removed.
    assert result.count("#endif") == 1


def test_balance_appends_missing_endif():
    """An unclosed #if (depth ends positive) is closed by appending #endif."""
    text = "\n".join([
        "int before(void){return 0;}",
        "#ifdef SQLITE_TEST",
        "int test_only(void){return 1;}",
        # no #endif — depth ends at +1
    ])
    assert _preprocessor_imbalance_line(text) is not None
    result = _try_balance_preprocessor(text)
    assert result is not None
    assert _preprocessor_imbalance_line(result) is None
    # A #endif was appended.
    assert result.rstrip().endswith("#endif")


def test_balance_appends_multiple_missing_endifs():
    """Multiple unclosed #if directives get their deficit of #endif appended."""
    text = "\n".join([
        "#if defined(A)",
        "#if defined(B)",
        "int nested(void){return 0;}",
        # two unclosed #ifs — depth ends at +2
    ])
    assert _preprocessor_imbalance_line(text) is not None
    result = _try_balance_preprocessor(text)
    assert result is not None
    assert _preprocessor_imbalance_line(result) is None


def test_balance_declines_when_a_block_opens_after_the_unclosed_directive():
    """Two halves unioned under one closer (the sqlite-history-0053
    shape): each side of an addition conflict carries `#ifdef / ... /
    #else / ...` and relies on the common `#endif` after the block, so
    the union opens two conditionals and closes one, and every later
    block of the file is textually inside the first. The balancer appended
    the missing `#endif` at the end: the count balanced, and the rest of
    the file rode inside a branch the build does not take — the candidate
    the coherence check had rejected passed the gate. Where the closer
    belongs is not in the text, so the balancer declines and names why."""
    text = "\n".join([
        "#ifdef FEATURE_A",
        '  opt("a", "1");',
        "#else",
        '  opt("a", "0");',
        "#ifdef FEATURE_B",
        '  opt("b", "1");',
        "#else",
        '  opt("b", "0");',
        "#endif",
        "",
        "#ifdef FEATURE_C",
        '  opt("c", "1");',
        "#else",
        '  opt("c", "0");',
        "#endif",
    ])
    assert _preprocessor_imbalance_line(text) is not None
    decline: list = []
    assert _try_balance_preprocessor(text, decline) is None
    assert decline == ["eof_scope_ambiguous"]


def test_balance_declines_whatever_arm_the_block_opens_in():
    """The same doubt under the first arm: a complete block opening inside
    an unclosed directive may be nested in it (a guard wrapping the rest
    of the file) or a sibling after it. The text reads both ways."""
    text = "\n".join([
        "#ifndef FEATURE_A",
        "int a(void);",
        "#ifdef FEATURE_B",
        "int b(void);",
        "#endif",
        "int c(void);",
    ])
    assert _preprocessor_imbalance_line(text) is not None
    decline: list = []
    assert _try_balance_preprocessor(text, decline) is None
    assert decline == ["eof_scope_ambiguous"]


def test_the_composed_pass_takes_no_eof_close_a_later_block_stakes_out():
    """A complete block before the unclosed one sends the positional pass
    to a boundary that is not the unclosed directive's own, and the
    composition used to come round to the EOF close on a later pass. The
    close is declined there too: the block after the directive still
    reads as nested or as a sibling."""
    text = "\n".join([
        "#ifdef FEATURE_X",
        "int x(void);",
        "#endif",
        "#ifdef FEATURE_A",
        "int a(void);",
        "#ifdef FEATURE_B",
        "int b(void);",
        "#endif",
        "int c(void);",
    ])
    assert _preprocessor_imbalance_line(text) is not None
    assert _try_balance_preprocessor(text) is None


def test_balance_defers_on_directive_with_code():
    """A stray #endif sharing a line with real code is structural → defer.

    The balancer only acts on directive-only lines to avoid corrupting real
    code. Here the extra #endif is glued to a statement, so removal would
    drop code → return None."""
    text = "\n".join([
        "#ifdef X",
        "int a(void){return 0;}",
        "#endif int stray_code;",  # not a bare #endif
        "int after(void){return 1;}",  # content after, so not a truncated slice
    ])
    result = _try_balance_preprocessor(text)
    assert result is None


def test_balance_defers_on_truncated_slice():
    """A stray #endif at the END of the file (nothing after it) is the signature
    of a truncated mid-file slice — the text is missing the content that would
    have rebalanced the count. Removing the trailing #endif would balance the
    depth count but is semantically WRONG (the real fix is missing content the
    model must generate). Defer to the LLM path.

    This is the sqlite-0040 case: the current side had 143 preprocessor
    directives vs the oracle's 240 — a truncated slice where the trailing
    #endif is the last line."""
    text = "\n".join([
        "#ifdef X",
        "int a(void){return 0;}",
        "#endif",
        "#endif /* TCLSH */",  # stray, at EOF — truncated slice
    ])
    assert _preprocessor_imbalance_line(text) is not None
    result = _try_balance_preprocessor(text)
    assert result is None  # defer — the model must generate the missing content


def test_balance_defers_on_balanced_text():
    """Already-balanced text returns None (nothing to fix)."""
    text = "\n".join([
        "#ifdef X",
        "int a(void){return 0;}",
        "#endif",
    ])
    assert _preprocessor_imbalance_line(text) is None
    assert _try_balance_preprocessor(text) is None


def test_balance_defers_on_empty():
    assert _try_balance_preprocessor("") is None


# ---------------------------------------------------------------------------
# _try_deterministic_preprocessor_repair: orchestrator primitive (Layer 1)
# ---------------------------------------------------------------------------

def test_det_repair_single_unit_stray_endif():
    """A single-unit C conflict whose resolution has a stray #endif is fixed
    without an LLM call. The deterministic repair operates on the spliced
    buffer and returns a whole-file unit carrying the repaired text."""
    worktree = "\n".join([
        "int head(void){return 0;}",       # 0
        "<<<<<<<",                         # 1
        "#ifdef X",                        # 2
        "int a(void){return 1;}",          # 3
        "#endif",                          # 4
        "=======",                         # 5
        "#ifdef X",                        # 6
        "int a(void){return 2;}",          # 7
        "#endif",                          # 8
        ">>>>>>>",                         # 9
        "int tail(void){return 3;}",       # 10
    ])
    unit = _unit(worktree=worktree, marker_span=(1, 9), uid="u:1")
    bad = _cand("u:1", "#ifdef X\nint a(void){return 2;}\n#endif\n#endif")  # stray
    accepted = [(unit, bad)]
    spliced = _resolved_buffer(worktree, accepted)
    imb = _preprocessor_imbalance_line(spliced)
    assert imb is not None
    failures = [_pp_failure(imb + 1)]
    fault_idx = _attribute_whole_file_failure(failures, [unit])
    result = _try_deterministic_preprocessor_repair(failures, worktree, accepted, fault_idx)
    assert result is not None, "should deterministically repair"
    u_r, c_r = result[0]
    assert u_r.unit_kind == "whole_file"
    assert u_r.marker_span is None
    assert c_r.provenance == "deterministic_preprocessor_repair"
    re_spliced = _resolved_buffer(worktree, result)
    assert _preprocessor_imbalance_line(re_spliced) is None


def test_det_repair_single_unit_unclosed_if():
    """A single-unit C conflict with an unclosed #if is fixed by appending #endif."""
    worktree = "\n".join([
        "<<<<<<<",
        "#ifdef X",
        "int a(void){return 1;}",
        "#endif",
        "=======",
        "#ifdef X",
        "int a(void){return 2;}",
        ">>>>>>>",   # replayed drops the #endif
    ])
    unit = _unit(worktree=worktree, marker_span=(0, 7), uid="u:1")
    bad = _cand("u:1", "#ifdef X\nint a(void){return 2;}")
    accepted = [(unit, bad)]
    spliced = _resolved_buffer(worktree, accepted)
    imb = _preprocessor_imbalance_line(spliced)
    assert imb is not None
    failures = [_pp_failure(imb + 1)]
    result = _try_deterministic_preprocessor_repair(failures, worktree, accepted, 0)
    assert result is not None
    re_spliced = _resolved_buffer(worktree, result)
    assert _preprocessor_imbalance_line(re_spliced) is None


def test_det_repair_defers_on_non_preprocessor_failure():
    """A brace/cargo error is NOT a preprocessor failure → defer."""
    worktree = "<<<<<<<\nint x;\n=======\nint y;\n>>>>>>>"
    unit = _unit(worktree=worktree, marker_span=(0, 4), uid="u:1")
    cand = _cand("u:1", "int x;")
    accepted = [(unit, cand)]
    failures = [VerificationFailure(
        validator="cargo", severity="error",
        message="error[E0433]: failed to resolve", detail={},
    )]
    result = _try_deterministic_preprocessor_repair(failures, worktree, accepted, 0)
    assert result is None


def test_det_repair_defers_on_non_c_language():
    """Preprocessor repair is C/C++ only — a Rust file defers."""
    worktree = "<<<<<<<\nfn x(){}\n=======\nfn y(){}\n>>>>>>>"
    unit = _unit(worktree=worktree, marker_span=(0, 4), uid="u:1", language="rust")
    cand = _cand("u:1", "fn x(){}")
    accepted = [(unit, cand)]
    failures = [_pp_failure(1)]
    result = _try_deterministic_preprocessor_repair(failures, worktree, accepted, 0)
    assert result is None


def test_det_repair_defers_on_balanced_splice():
    """If the spliced buffer is already balanced, there's nothing to fix."""
    worktree = "<<<<<<<\n#ifdef X\nint a;\n#endif\n=======\n#ifdef X\nint b;\n#endif\n>>>>>>>"
    unit = _unit(worktree=worktree, marker_span=(0, 8), uid="u:1")
    good = _cand("u:1", "#ifdef X\nint b;\n#endif")
    accepted = [(unit, good)]
    failures = [_pp_failure(99)]
    result = _try_deterministic_preprocessor_repair(failures, worktree, accepted, 0)
    assert result is None


# ---------------------------------------------------------------------------
# Layer 2: attribution detail-key read
# ---------------------------------------------------------------------------

def test_attribution_reads_preprocessor_detail_key():
    """_attribute_whole_file_failure reads the preprocessor_imbalance_line
    detail key directly (not just the message regex). RR48-31: the old
    fixture carried BOTH signals (the detail key AND an "at line 3"
    message), so `idx == 0` survived a regex-only regression — the
    message now carries NO line, the detail key is the only signal."""
    worktree = "\n".join([
        "<<<<<<<",            # 0
        "#ifdef X",           # 1
        "int a;",             # 2
        "#endif",             # 3
        "=======",            # 4
        "#ifdef X",           # 5
        "int b;",             # 6
        ">>>>>>>",            # 7
    ])
    unit = _unit(worktree=worktree, marker_span=(0, 7), uid="u:1")
    # Error at line 3 (1-based) is inside the unit's span [0,7]; the
    # message names no line at all
    failures = [VerificationFailure(
        validator="syntax", severity="error",
        message="splice coherence: unbalanced preprocessor directives",
        detail={"preprocessor_imbalance_line": 3})]
    idx = _attribute_whole_file_failure(failures, [unit])
    assert idx == 0


def test_attribution_returns_neg1_for_outside_span_preprocessor():
    """When the preprocessor imbalance line is outside ALL unit spans,
    attribution returns -1 (the cross-unit case). The caller's nearest-
    preceding-unit fallback handles this in _whole_file_repair."""
    worktree = "\n".join([
        "<<<<<<<",     # 0  span (0,2)
        "int a;",      # 1
        "=======",     # 2  (oops, tiny span for the test)
        "int b;",      # 3
        ">>>>>>>",     # 4
        "#endif",      # 5  stray, OUTSIDE the span
    ])
    unit = _unit(worktree=worktree, marker_span=(0, 2), uid="u:1")
    failures = [_pp_failure(6)]  # line 6 is outside span [0,2]
    idx = _attribute_whole_file_failure(failures, [unit])
    assert idx == -1


# ---------------------------------------------------------------------------
# Layer 2: splice-context snippet preprocessor widening
# ---------------------------------------------------------------------------

def test_snippet_widens_to_enclosing_conditional():
    """For a preprocessor imbalance, the splice-context snippet widens to
    include the enclosing #if/#endif region (not just ±5 lines).
    RR48-30: the old fixture's #if sat INSIDE the ±5 window of the
    error (12 vs 13) — the widening claim was undiscriminated; the
    error line now sits ≥7 lines below the #if, outside any ±5 window
    (mirroring the forward twin's #endif-beyond-±5 shape)."""
    lines = ["int header(void){return 0;}"]  # 1  (the unit's candidate)
    lines += ["#ifdef X"]                    # 2  (the enclosing #if)
    lines += [""] * 9                        # 3-11 (error ≥7 below the #if)
    lines += ["int guarded(void){return 1;}"]  # 12 (inside the conditional)
    lines += ["#endif"]                      # 13
    worktree = "\n".join(lines)
    unit = _unit(worktree=worktree, marker_span=(0, 0), uid="u:1")
    cand = _cand("u:1", lines[0])
    accepted = [(unit, cand)]
    # the imbalance at line 12: a ±5 window is lines [7,17] — it does
    # NOT include the #if at line 2; only the widening reaches it
    failures = [_pp_failure(12)]
    snippet = _splice_context_snippet(failures, worktree, accepted)
    assert snippet != ""
    assert "#ifdef X" in snippet


def test_snippet_includes_endif_after_error():
    """The widening reaches forward to the #endif that closes the open conditional."""
    lines = ["#ifdef X"]                      # 1
    lines += ["int guarded(void){return 1;}"] # 2
    lines += [""] * 12                        # 3-14 (padding beyond ±5)
    lines += ["#endif"]                       # 15
    worktree = "\n".join(lines)
    unit = _unit(worktree=worktree, marker_span=(0, 0), uid="u:1")
    cand = _cand("u:1", lines[0])
    accepted = [(unit, cand)]
    failures = [_pp_failure(2)]  # error near the #if; #endif is far below
    snippet = _splice_context_snippet(failures, worktree, accepted)
    assert "#endif" in snippet


# --- S28-262/278: the composition to a fixpoint ------------------------------

def test_composition_repairs_two_stray_endifs():
    """Two separate stray #endifs: the single-edit pass cleared the first and
    declined (revalidation_failed_multi); the composition clears both."""
    lines = [
        "#ifdef A",          # 1  (depth 1)
        "int a(void);",      # 2
        "#endif",            # 3  (depth 0)
        "#endif",            # 4  STRAY 1 -> depth -1
        "int b(void);",      # 5
        "#ifdef B",          # 6  (depth 1)
        "#endif",            # 7  (depth 0)
        "#endif",            # 8  STRAY 2 -> depth -1
        "int c(void);",      # 9
    ]
    text = "\n".join(lines)
    assert _preprocessor_imbalance_line(text) is not None
    out = _try_balance_preprocessor(text)
    assert out is not None
    assert _preprocessor_imbalance_line(out) is None
    # both strays removed, the legit pairs untouched
    assert "#ifdef A" in out and "#ifdef B" in out
    assert out.count("#endif") == 2


def test_composition_mixed_stray_and_missing():
    """A stray #endif up top AND a missing #endif at the bottom: the negative
    pass removes the stray, the positive pass inserts the deficit — one call."""
    lines = [
        "#ifdef A",          # 1
        "int a(void);",      # 2
        "#endif",            # 3
        "#endif",            # 4  STRAY -> depth -1
        "int b(void);",      # 5
        "#ifdef B",          # 6  depth 1, never closed
        "int c(void);",      # 7
    ]
    text = "\n".join(lines)
    assert _preprocessor_imbalance_line(text) is not None
    out = _try_balance_preprocessor(text)
    assert out is not None
    assert _preprocessor_imbalance_line(out) is None
    assert out.count("#endif") == 2  # the surviving pair close + the inserted deficit


def test_composition_decline_records_passes():
    """A truncated slice (no content after the stray) declines on pass 0 with
    the raw reason last — byte-compatible with the legacy single-edit reads."""
    decline: list = []
    out = _try_balance_preprocessor("#ifdef A\nint a;\n#endif\n#endif\n", decline)
    assert out is None
    assert decline[-1] == "truncated_slice"


def test_rr15_41_balanced_else_does_not_discard_the_multipass_repair():
    """RR15-41: the else-scan on the already-balanced exit fired on ANY
    #else in the text — a balanced #if/#else/#endif polluted the census
    (else_without_if on clean input), and in the composed fixpoint the
    pass-1 re-entry on a FULLY REPAIRED buffer saw the non-empty
    pass_decline and discarded the repair (probe pre-fix: pass 0
    balanced the text, the fixpoint returned None with
    ['else_without_if', 'multi_imbalance_passes=2']). The hunt runs
    only when the PDA flags an imbalance, and only at directive depth
    0 — an #else under an open #if is legal."""
    from capybase.verification import (
        _preprocessor_imbalance_line,
        _try_balance_preprocessor,
        _try_balance_preprocessor_once,
    )

    # the victim: pass 0 appends the missing #endif; the re-entry must
    # certify balance, not discard the repair. The vehicle's unclosed
    # directive is the file's last opener and carries an #else: a nested
    # complete block after it is declined since (eof_scope_ambiguous, the
    # tests above), and this test is about the re-entry.
    t = ("#if OUTER\n"
         "int a = 1;\n"
         "#else\n"
         "int a = 0;\n")
    assert _preprocessor_imbalance_line(t) is not None
    decline = []
    r = _try_balance_preprocessor(t, decline)
    assert r is not None
    assert r.endswith("#endif")
    assert _preprocessor_imbalance_line(r) is None
    assert decline == []

    # a BALANCED #if/#else/#endif is already-balanced with an EMPTY
    # decline (pre-fix: ['else_without_if'] — the census lie)
    clean = "#if A\nint x = 1;\n#else\nint x = 0;\n#endif\n"
    d2: list = []
    assert _try_balance_preprocessor_once(clean, d2) is None
    assert d2 == []
    d3: list = []
    assert _try_balance_preprocessor(clean, d3) is None
    assert d3 == []

    # a GENUINE stray #else (no open #if above it) keeps the census
    # reason — the S28-262 shape the scan exists to name
    stray = "int a = 1;\n#else\nint b = 2;\n"
    d4: list = []
    assert _try_balance_preprocessor_once(stray, d4) is None
    assert d4 == ["else_without_if"]

    # an #else LEGALLY nested under an open #if is never the shape,
    # even when the file is imbalanced for another reason
    nested = "#if A\n#else\nint x = 0;\n#endif\n#endif\n"
    d5: list = []
    _try_balance_preprocessor_once(nested, d5)
    assert "else_without_if" not in d5


def test_rr21_58_elifdef_else_arm_and_continuation_rstrip():
    """RR21-58 (victim legs fail pre-fix; the balancer leg calibrated):
    with only (else|elif)\\b, C23/C++23 #elifdef/#elifndef were
    INVISIBLE to the PDA — a dropped #if before an #elifdef was
    misread as an extra #endif two lines late (the report's claimed
    destructive #endif-strip is blocked today by the balancer's own
    truncated_slice decline, live-probed — by luck of its shape
    classifier, not by law), and a BARE #elifdef passed the structural
    gate as valid. The continuation rstrip (trailing blanks / CRLF's
    \\r after the backslash) is adopted as hygiene — live probes found
    no natural victim (unspliced macro continuations are directive-
    inert), so those asserts are green both sides, honestly labeled."""
    # victim 1 (pre-fix: 2, the #endif line — wrong defect, wrong line):
    # the elifdef itself is the artifact
    dropped_if = "#elifdef BAR\n    int x = 2;\n#endif\n"
    assert _preprocessor_imbalance_line(dropped_if) == 0
    # victim 2 (pre-fix: None — a broken file passed the structural
    # gate): bare #elifndef with no #if anywhere
    assert _preprocessor_imbalance_line("#elifndef X\n    int y;\n") == 0
    # controls (green both sides): balanced modern conditionals
    assert _preprocessor_imbalance_line(
        "#if defined(FOO)\n    int x;\n#elifdef BAR\n    int x2;\n"
        "#elifndef BAZ\n    int x3;\n#else\n    int x4;\n#endif\n"
    ) is None
    assert _preprocessor_imbalance_line("#ifdef A\nint a;\n#endif\n") is None
    # plain #else without #if keeps its diagnosis
    assert _preprocessor_imbalance_line("#else\nint b;\n") == 0
    # hygiene (green both sides): continuation backslashes with trailing
    # blanks and CRLF \r splice; balanced files stay balanced
    assert _preprocessor_imbalance_line(
        "#define M(x) \\\\ \n    init_env(x)\n#ifdef A\nint a;\n#endif\n"
    ) is None
    assert _preprocessor_imbalance_line(
        "#define M(x) \\\\\r\n    init_env(x)\r\n#ifdef A\r\nint a;\r\n"
        "#endif\r\n") is None
    # the balancer's decline on the dropped-if shape is frozen (the
    # calibration: today's corruption block is truncated_slice)
    declines: list = []
    assert _try_balance_preprocessor(dropped_if, declines) is None
    assert declines and declines[-1] == "truncated_slice"


def test_c_rawline_dupes_exclusive_across_c23_elif_arms():
    """The duplicate scan's own spelling of the else-arm rule knew only
    else|elif — the file's preprocessor balance treats #elifdef and
    #elifndef as an else arm (same chain, next alternative), so two
    definitions in legal alternative arms carried the SAME condition
    signature, the exclusivity amnesty kept both rows, and the fallback
    duplicate-definition check failed a file in which only one
    definition is ever active. The balance side is pinned above
    (RR21-58); this holds the duplicate-scan side of the same rule."""
    two_arm = (
        "#if HAVE_SSL\n"
        "struct config{int a;};\n"
        "#elifdef HAVE_TLS\n"
        "struct config{int b;};\n"
        "#endif\n"
    )
    assert _c_rawline_dupes(two_arm) is None
    assert _c_rawline_dupes(two_arm.replace("#elifdef", "#elifndef")) is None
    # the classic spellings never tripped — frozen
    assert _c_rawline_dupes(
        two_arm.replace("#elifdef HAVE_TLS", "#elif defined(HAVE_TLS)")
    ) is None
    assert _c_rawline_dupes(
        two_arm.replace("#elifdef HAVE_TLS", "#else")) is None


def test_the_else_arms_are_spelled_once_and_both_scans_read_them():
    """The raw-line duplicate scan and the duplicate-definition evidence
    each carried the preprocessor else arms as a tuple of their own: the
    C23 directives reached one spelling, and the other module's was the
    same four words by hand. Both seats read one tuple now, beside the
    balance's own regexes."""
    import inspect

    import capybase.dup_definition_evidence as dde
    from capybase import verification

    assert verification._PP_ELSE_ARMS == ("else", "elif", "elifdef", "elifndef")
    assert dde._PP_ELSE_ARMS is verification._PP_ELSE_ARMS
    spelled = [m for m in (verification, dde)
               if '"elifdef", "elifndef")' in inspect.getsource(m)]
    assert spelled == [verification]
    assert inspect.getsource(verification).count('"elifdef", "elifndef")') == 1
