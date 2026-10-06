"""P22-P25 (S29-224): the causal/differential validation pure layer.

The draft's 15-row unit table, every row a test, plus the normalization
and parser pins. Baseline T vs candidate C; the required conclusion is
the draft's, verbatim.
"""

from __future__ import annotations

from capybase.causal_validation import (
    Diagnostic,
    DiagnosticFingerprint,
    Relation,
    ValidationConclusion as VC,
    ValidationEvidence,
    ValidatorOutcome as VO,
    baseline_cache_key,
    classify_delta,
    normalize_message,
    normalize_path,
    parse_diagnostics,
    parse_gcc_diagnostics,
    parse_linker_diagnostics,
    parse_pytest_diagnostics,
    parse_rustc_diagnostics,
)

ROOTS = ("/tmp/capybase-wt-xyz", "/repo")


def ev(outcome, diags=(), *, timed_out=False, infra=False, toolchain="gcc-13"):
    return ValidationEvidence(
        validator="pre_continue", command="make -j4",
        outcome=outcome, diagnostics=tuple(diags),
        tree_oid="tree-c", toolchain=toolchain,
        timed_out=timed_out, infra_failure=infra)


def gcc(msg, path="src/a.cpp", line=10):
    return Diagnostic(tool="gcc", message=msg, path=path, line=line)


def rustc(code, msg, path="src/a.rs", line=10):
    return Diagnostic(tool="rustc", message=msg, code=code, path=path, line=line)


def link(sym):
    return Diagnostic(tool="linker", message=f"undefined reference to `{sym}`",
                      symbol=sym, failure_class="missing_symbol")


def _test(node, msg="AssertionError"):
    return Diagnostic(tool="pytest", message=msg, symbol=node,
                      failure_class="test_failed")


# ---------------------------------------------------------------------------
# The draft's 15-row table.
# ---------------------------------------------------------------------------

def test_row1_baseline_pass_candidate_pass():
    r = classify_delta(ev(VO.PASS), ev(VO.PASS))
    assert r.conclusion is VC.VALIDATED_PASS


def test_row2_baseline_pass_candidate_same_file_error():
    r = classify_delta(ev(VO.PASS), ev(VO.FAIL, [gcc("'x' undeclared")]))
    assert r.conclusion is VC.CANDIDATE_REGRESSION
    assert len(r.new_diagnostics) == 1


def test_row3_baseline_pass_candidate_sibling_file_error_via_header():
    """The causal core: the candidate changed a HEADER; the compiler
    failure reports in an UNRELATED translation unit — still a
    regression, because location is weak evidence for causality."""
    r = classify_delta(
        ev(VO.PASS),
        ev(VO.FAIL, [gcc("'foo' was not declared", path="src/unrelated.cpp",
                        line=417)]))
    assert r.conclusion is VC.CANDIDATE_REGRESSION


def test_row4_baseline_pass_candidate_linker_undefined_symbol():
    r = classify_delta(ev(VO.PASS), ev(VO.FAIL, [link("thing")]))
    assert r.conclusion is VC.CANDIDATE_REGRESSION


def test_row5_baseline_fails_a_candidate_fails_exactly_a():
    r = classify_delta(ev(VO.FAIL, [gcc("era syntax 'box'")]),
                       ev(VO.FAIL, [gcc("era syntax 'box'")]))
    assert r.conclusion is VC.NO_NEW_REGRESSION
    assert not r.new_diagnostics
    assert r.persistent == 1


def test_row6_baseline_fails_a_candidate_fails_a_plus_b():
    r = classify_delta(ev(VO.FAIL, [gcc("era syntax 'box'")]),
                       ev(VO.FAIL, [gcc("era syntax 'box'"),
                                    gcc("'y' undeclared", path="src/b.cpp")]))
    assert r.conclusion is VC.CANDIDATE_REGRESSION
    assert {d.message for d in r.new_diagnostics} == {"'y' undeclared"}


def test_row7_baseline_fails_a_candidate_passes():
    r = classify_delta(ev(VO.FAIL, [gcc("era syntax 'box'")]), ev(VO.PASS))
    assert r.conclusion is VC.VALIDATED_PASS
    assert r.improved  # A RESOLVED


def test_row8_baseline_fails_a_candidate_fails_b():
    r = classify_delta(ev(VO.FAIL, [gcc("era syntax 'box'")]),
                       ev(VO.FAIL, [gcc("'b' undeclared", path="src/b.cpp")]))
    assert r.conclusion is VC.CANDIDATE_REGRESSION
    assert r.resolved == 1  # A RESOLVED
    assert len(r.new_diagnostics) == 1  # B NEW


def test_row9_same_diagnostic_different_line_is_persistent():
    """Line numbers are supporting metadata, never identity."""
    r = classify_delta(ev(VO.FAIL, [gcc("boom", line=40)]),
                       ev(VO.FAIL, [gcc("boom", line=48)]))
    assert r.conclusion is VC.NO_NEW_REGRESSION
    assert r.deltas[0].relation is Relation.PERSISTENT


def test_row10_missing_foo_vs_missing_bar_is_new():
    r = classify_delta(ev(VO.FAIL, [link("foo")]),
                       ev(VO.FAIL, [link("bar")]))
    assert r.conclusion is VC.CANDIDATE_REGRESSION
    assert r.resolved == 1


def test_row11_test_x_already_fails_and_still_fails():
    r = classify_delta(ev(VO.FAIL, [_test("tests/t.py::test_x")]),
                       ev(VO.FAIL, [_test("tests/t.py::test_x")]))
    assert r.conclusion is VC.NO_NEW_REGRESSION


def test_row12_test_x_fails_candidate_additionally_fails_y():
    r = classify_delta(ev(VO.FAIL, [_test("tests/t.py::test_x")]),
                       ev(VO.FAIL, [_test("tests/t.py::test_x"),
                                    _test("tests/t.py::test_y")]))
    assert r.conclusion is VC.CANDIDATE_REGRESSION
    assert [d.symbol for d in r.new_diagnostics] == ["tests/t.py::test_y"]


def test_row13_baseline_timeout_candidate_timeout_is_unknown():
    r = classify_delta(ev(VO.UNKNOWN, timed_out=True),
                       ev(VO.UNKNOWN, timed_out=True))
    assert r.conclusion is VC.VALIDATION_UNKNOWN


def test_row14_baseline_pass_candidate_timeout_is_candidate_side():
    r = classify_delta(ev(VO.PASS), ev(VO.UNKNOWN, timed_out=True))
    assert r.conclusion is VC.CANDIDATE_REGRESSION
    assert "timed out" in r.note


def test_row15_same_tree_different_toolchain_must_miss_cache():
    a = baseline_cache_key("tree", "pre_continue", "make", "gcc-13")
    b = baseline_cache_key("tree", "pre_continue", "make", "gcc-14")
    c = baseline_cache_key("tree2", "pre_continue", "make", "gcc-13")
    d = baseline_cache_key("tree", "pre_continue", "make -j1", "gcc-13")
    e = baseline_cache_key("tree", "pre_continue", "make", "gcc-13",
                           env={"CC": "clang"})
    f = baseline_cache_key("tree", "pre_continue", "make", "gcc-13")
    assert len({a, b, c, d, e}) == 5  # a == f: same inputs, same key


# ---------------------------------------------------------------------------
# The conservative bias: uncertainty never becomes a claim.
# ---------------------------------------------------------------------------

def test_candidate_infra_failure_is_unknown_even_on_passing_baseline():
    r = classify_delta(ev(VO.PASS), ev(VO.UNKNOWN, infra=True))
    assert r.conclusion is VC.VALIDATION_UNKNOWN


def test_no_baseline_candidate_failure_is_unknown():
    r = classify_delta(None, ev(VO.FAIL, [gcc("boom")]))
    assert r.conclusion is VC.VALIDATION_UNKNOWN
    assert all(d.relation is Relation.UNKNOWN_RELATION for d in r.deltas)


def test_failing_baseline_without_parseable_diagnostics_is_unknown():
    """A failing baseline we couldn't parse proves nothing — candidate
    diagnostics cannot be proven new (conservative)."""
    r = classify_delta(ev(VO.FAIL, []), ev(VO.FAIL, [gcc("boom")]))
    assert r.conclusion is VC.VALIDATION_UNKNOWN


def test_multiplicity_second_occurrence_is_new():
    """The s27-44 multiset doctrine: a SECOND occurrence of an identical
    pre-existing message introduced a diagnostic."""
    r = classify_delta(ev(VO.FAIL, [gcc("era syntax 'box'")]),
                       ev(VO.FAIL, [gcc("era syntax 'box'"),
                                    gcc("era syntax 'box'")]))
    assert r.conclusion is VC.CANDIDATE_REGRESSION
    assert r.deltas[0].candidate_count == 2
    assert r.deltas[0].baseline_count == 1


def test_unknown_baseline_candidate_failure_is_unknown():
    r = classify_delta(ev(VO.UNKNOWN), ev(VO.FAIL, [gcc("boom")]))
    assert r.conclusion is VC.VALIDATION_UNKNOWN


def test_baseline_pass_candidate_fails_unexplained_is_regression():
    """Row 14 generalized: rc!=0 with NO parseable diagnostics on a
    passing baseline is candidate-caused at outcome level."""
    r = classify_delta(ev(VO.PASS), ev(VO.FAIL, []))
    assert r.conclusion is VC.CANDIDATE_REGRESSION
    assert "no parseable diagnostics" in r.note


def test_baseline_fails_candidate_unexplained_fail_stays_no_new():
    r = classify_delta(ev(VO.FAIL, [gcc("era syntax 'box'")]),
                       ev(VO.FAIL, []))
    assert r.conclusion is VC.NO_NEW_REGRESSION


# ---------------------------------------------------------------------------
# P23: normalization — positions, paths, toolchains.
# ---------------------------------------------------------------------------

def test_path_normalization_strips_worktree_roots():
    assert normalize_path("/tmp/capybase-wt-xyz/src/a.cpp", ROOTS) == "src/a.cpp"
    assert normalize_path("/repo/src/a.cpp", ROOTS) == "src/a.cpp"
    assert normalize_path("src/a.cpp", ROOTS) == "src/a.cpp"
    assert normalize_path("./src/a.cpp", ROOTS) == "src/a.cpp"
    assert normalize_path("/tmp/capybase-tmpfile123.cpp", ROOTS) == "<tmp>"
    assert normalize_path(None, ROOTS) is None
    # same file through different materializations compares equal
    a = DiagnosticFingerprint.of(gcc("boom", path="/tmp/capybase-wt-xyz/src/a.cpp"), ROOTS)
    b = DiagnosticFingerprint.of(gcc("boom", path="/repo/src/a.cpp"), ROOTS)
    assert a == b


def test_cross_worktree_absolute_paths_compare_equal():
    """THE baseline-vs-candidate materialization: the candidate wt and
    the fresh baseline worktree are DIFFERENT /tmp prefixes, and
    cmake-style builds emit ABSOLUTE paths — the parse must carry BOTH
    roots or one side's diagnostic normalizes to <tmp> and the same
    pre-existing failure splits into false RESOLVED+NEW (the false
    CANDIDATE_REGRESSION direction)."""
    cand_wt = "/tmp/capybase/sessions/abc/wt"
    base_wt = "/tmp/capybase-causal-k123"
    cand_text = (f"{cand_wt}/src/unrelated.cpp:417:9: error: "
                 "'foo' was not declared in this scope")
    base_text = (f"{base_wt}/src/unrelated.cpp:417:9: error: "
                 "'foo' was not declared in this scope")
    d_cand = parse_diagnostics(cand_text, "gcc", roots=(cand_wt,))[0]
    d_base = parse_diagnostics(base_text, "gcc", roots=(cand_wt, base_wt))[0]
    assert d_cand.path == "src/unrelated.cpp"
    assert d_base.path == "src/unrelated.cpp"
    assert DiagnosticFingerprint.of(d_cand) == DiagnosticFingerprint.of(d_base)


def test_message_normalization_strips_position_and_tmp():
    assert normalize_message("src/a.cpp:417:9: error: boom") == "error: boom"
    assert normalize_message("/tmp/x1.cpp:2:5: error: boom") == "error: boom"
    # embedded numbers are deliberately NOT stripped (conservative)
    assert normalize_message("expected 3 arguments") == "expected 3 arguments"


def test_gcc_parser_positions_are_metadata():
    ds = parse_gcc_diagnostics(
        "src/unrelated.cpp:417:9: error: 'foo' was not declared in this scope\n"
        "src/unrelated.cpp:420:5: note: declared here\n")
    assert len(ds) == 1  # notes never stand alone
    d = ds[0]
    assert d.path == "src/unrelated.cpp" and d.line == 417
    assert d.symbol == "foo"
    # identity is line-free: 417 vs 999 is the same diagnostic
    assert DiagnosticFingerprint.of(d) == DiagnosticFingerprint.of(
        gcc("'foo' was not declared in this scope",
            path="src/unrelated.cpp", line=999))


def test_rustc_parser_codes_and_spans():
    ds = parse_rustc_diagnostics(
        "error[E0432]: unresolved import `sea_query::FromValueTuple`\n"
        " --> src/error.rs:11:5\n"
        "  |\n")
    assert len(ds) == 1
    d = ds[0]
    assert d.code == "E0432"
    assert d.symbol == "sea_query::FromValueTuple"
    assert d.path == "src/error.rs" and d.line == 11


def test_linker_parser_symbol_identity():
    ds = parse_linker_diagnostics(
        "/usr/bin/ld: src/a.cpp:(.text+0x10): undefined reference to `parse_v1'\n")
    assert len(ds) == 1 and ds[0].symbol == "parse_v1"
    assert ds[0].failure_class == "missing_symbol"


def test_pytest_parser_node_identity():
    ds = parse_pytest_diagnostics(
        "FAILED tests/test_x.py::test_y - AssertionError: boom\n"
        "ERROR tests/test_x.py::test_z\n")
    assert [d.symbol for d in ds] == ["tests/test_x.py::test_y",
                                      "tests/test_x.py::test_z"]
    assert ds[0].failure_class == "test_failed"


def test_generic_fallback_conserves_unparsed_error_lines():
    ds = parse_diagnostics("make: *** [all] Error 2\nsomething error-ish\n",
                           tool="make")
    assert len(ds) == 2
    assert all(d.tool == "make" for d in ds)


def test_rustc_output_through_cargo_dispatch():
    text = ("error[E0433]: failed to resolve: could not find `net` in `tokio`\n"
            " --> src/main.rs:3:10\n")
    ds = parse_diagnostics(text, tool="cargo", roots=ROOTS)
    assert len(ds) == 1 and ds[0].code == "E0433"
    assert ds[0].path == "src/main.rs"


def test_p27_new_diagnostics_only_text():
    r = classify_delta(ev(VO.FAIL, [gcc("old", path="src/a.cpp", line=5)]),
                       ev(VO.FAIL, [gcc("old", path="src/a.cpp", line=5),
                                    gcc("new", path="src/b.cpp", line=9)]))
    from capybase.causal_validation import new_diagnostics_only
    txt = new_diagnostics_only(None, r, ROOTS)
    assert "new" in txt
    assert "src/b.cpp:9: " in txt
    assert "old" not in txt  # pre-existing failures never reach the model
