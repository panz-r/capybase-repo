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
    parse_build_output,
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
    assert len({a, b, c, d, e}) == 5
    assert f == a  # RR46-17: same inputs, same key — f was never compared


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


def test_path_normalization_masks_the_disk_backed_scratch_root():
    """Scratch lives under /var/tmp on this machine (/tmp is RAM). The
    mask knew '/tmp/' alone: a path under /var/tmp read '/var<tmp>' —
    the artifact the verifier's own mask left before its fix — and its
    docstring promised TMPDIR-honored masking it did not do."""
    assert normalize_path("/var/tmp/capybase-tmpfile123.cpp", ROOTS) == "<tmp>"
    assert normalize_path("/var/tmp/x/a.c", ROOTS) == "<tmp>"
    assert normalize_path("/tmp/capybase-tmpfile123.cpp", ROOTS) == "<tmp>"
    assert normalize_path("/tmp/x/a.c", ROOTS) == "<tmp>"       # the same law
    # a worktree root is stripped before the mask, wherever it lives
    assert normalize_path(
        "/var/tmp/capybase-wt-xyz/src/a.cpp",
        (*ROOTS, "/var/tmp/capybase-wt-xyz")) == "src/a.cpp"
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
    d_cand = parse_build_output(cand_text, driver_tool="gcc", roots=(cand_wt,))[0]
    d_base = parse_build_output(base_text, driver_tool="gcc", roots=(cand_wt, base_wt))[0]
    assert d_cand.path == "src/unrelated.cpp"
    assert d_base.path == "src/unrelated.cpp"
    assert DiagnosticFingerprint.of(d_cand) == DiagnosticFingerprint.of(d_base)


def test_baseline_worktree_inside_the_repo_strips_to_the_source_path():
    """The causal baseline's worktree is created INSIDE the repo
    (<repo>/.rebase-agent/causal-wt/<s>/capybase-causal-*), so a path
    under it starts with BOTH roots — and a first-match strip stopped
    at the repo root, leaving the worktree chain in the path while the
    candidate's own path stripped clean. One defect seen on both sides
    then never matched: the candidate diagnostic read NEW, a FAIL/FAIL
    pair was branded a regression. The roots compete for the LONGEST
    prefix, not the caller's order."""
    repo = "/work/demo"
    wt = repo + "/.rebase-agent/causal-wt/s1/capybase-causal-k9"
    roots = (repo, wt)
    assert normalize_path(wt + "/src/x.cpp", roots) == "src/x.cpp"
    # the candidate's own absolute path strips as before
    assert normalize_path(repo + "/src/x.cpp", roots) == "src/x.cpp"
    # and the two materializations of one defect fingerprint equal
    a = DiagnosticFingerprint.of(
        gcc("boom", path=wt + "/src/x.cpp"), roots)
    b = DiagnosticFingerprint.of(
        gcc("boom", path=repo + "/src/x.cpp"), roots)
    assert a == b


def test_message_normalization_strips_position_and_tmp():
    assert normalize_message("src/a.cpp:417:9: error: boom") == "error: boom"
    assert normalize_message("/tmp/x1.cpp:2:5: error: boom") == "error: boom"
    # embedded numbers are deliberately NOT stripped (conservative)
    assert normalize_message("expected 3 arguments") == "expected 3 arguments"


def test_gcc_parser_positions_are_metadata():
    ds = parse_build_output(
        "src/unrelated.cpp:417:9: error: 'foo' was not declared in this scope\n"
        "src/unrelated.cpp:420:5: note: declared here\n", driver_tool="gcc")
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


# ---------------------------------------------------------------------------
# S29-234: the severity STATE split — identity stable, but a nonfatal->
# fatal crossing is ESCALATED (causal worsening, prevents
# NO_NEW_REGRESSION); fatal->nonfatal is DEESCALATED (improvement).
# ---------------------------------------------------------------------------

def warn(msg, path="src/a.cpp", line=10):
    return Diagnostic(tool="gcc", message=msg, severity="warning",
                      path=path, line=line)


def test_severity_pin1_baseline_pass_warning_candidate_fail_error():
    """The draft's corrected row: baseline PASS carries warning X;
    candidate FAILS on error X (same text — e.g. a -Werror promotion or
    a pragma). NOT persistent: ESCALATED -> CANDIDATE_REGRESSION."""
    r = classify_delta(ev(VO.PASS, [warn("rule 'x' violated")]),
                       ev(VO.FAIL, [gcc("rule 'x' violated")]))
    assert r.conclusion is VC.CANDIDATE_REGRESSION
    assert any(d.relation is Relation.ESCALATED for d in r.deltas)
    assert r.escalated == 1
    assert all(d.relation is not Relation.NEW for d in r.deltas)


def test_severity_pin2_baseline_fail_error_candidate_pass_warning():
    """baseline FAIL + error X / candidate PASS + warning X =>
    improvement via DEESCALATED (the diagnostic still exists)."""
    r = classify_delta(ev(VO.FAIL, [gcc("rule 'x' violated")]),
                       ev(VO.PASS, [warn("rule 'x' violated")]))
    assert r.conclusion is VC.VALIDATED_PASS
    assert r.improved
    assert any(d.relation is Relation.DEESCALATED for d in r.deltas)
    assert r.deescalated == 1


def test_severity_pin3_warning_to_warning_cosmetic_is_no_regression():
    """warning X -> warning X with a cosmetic level change, both gates
    pass => validated pass, no regression."""
    r = classify_delta(ev(VO.PASS, [warn("style nit")]),
                       ev(VO.PASS, [warn("style nit")]))
    assert r.conclusion is VC.VALIDATED_PASS


def test_escalated_prevents_no_new_regression():
    """The core doctrine change: same identity, warning -> error, BOTH
    gates fail — the old code read PERSISTENT/NO_NEW_REGRESSION."""
    r = classify_delta(ev(VO.FAIL, [warn("rule 'x' violated")]),
                       ev(VO.FAIL, [gcc("rule 'x' violated")]))
    assert r.conclusion is VC.CANDIDATE_REGRESSION
    assert r.deltas[0].relation is Relation.ESCALATED
    assert not any(d.relation is Relation.PERSISTENT for d in r.deltas)


def test_deescalated_inside_a_failing_gate_counts_improvement():
    """baseline FAIL error X / candidate FAIL warning X + unrelated NEW:
    X de-escalates (improvement), Y is still a regression."""
    r = classify_delta(ev(VO.FAIL, [gcc("rule 'x' violated")]),
                       ev(VO.FAIL, [warn("rule 'x' violated"),
                                    gcc("rule 'y' violated")]))
    assert r.conclusion is VC.CANDIDATE_REGRESSION  # Y NEW
    assert r.deescalated == 1                       # X improved


# ---------------------------------------------------------------------------
# RR-N-41: a crossing needs a pool to cross — escalate is bounded by the
# baseline's nonfatal occurrences, deescalate by the candidate's. The
# raw fatal-count differences double-counted same-severity additions as
# ESCALATED+NEW (wiping persistent) and full removals as
# DEESCALATED+RESOLVED.
# ---------------------------------------------------------------------------

def test_rr_n41_same_severity_addition_is_new_not_escalated():
    """Baseline carries 1 fatal of fp; candidate 2 fatals of fp. The
    baseline had ZERO nonfatal occurrences — no warning->error crossing
    existed, yet the unbounded difference read the added occurrence as
    ESCALATED (and NEW — one occurrence, two relations) and wiped the
    surviving baseline error from persistent."""
    r = classify_delta(ev(VO.FAIL, [gcc("boom")]),
                       ev(VO.FAIL, [gcc("boom"), gcc("boom")]))
    assert r.escalated == 0
    assert r.persistent == 1
    assert any(d.relation is Relation.NEW for d in r.deltas)
    assert not any(d.relation is Relation.ESCALATED for d in r.deltas)
    # the conclusion and the repair evidence are unchanged (the addition
    # is still NEW — still a regression, both occurrences still ride)
    assert r.conclusion is VC.CANDIDATE_REGRESSION
    assert len(r.new_diagnostics) == 2


def test_rr_n41_full_removal_is_resolved_not_deescalated():
    """Baseline's fatal is fixed outright (candidate has zero occurrences
    of fp): nothing crossed into nonfatal — the unbounded difference
    read the single removal as both DEESCALATED and RESOLVED (and the
    unrelated new error minted a bogus ESCALATED of its own). The
    unrelated candidate error is required: an empty candidate count
    takes the early outcome-level branch."""
    r = classify_delta(ev(VO.FAIL, [gcc("boom")]),
                       ev(VO.FAIL, [gcc("other", path="src/b.cpp")]))
    assert r.deescalated == 0
    assert r.escalated == 0
    assert r.resolved == 1
    assert any(d.relation is Relation.RESOLVED for d in r.deltas)
    assert not any(d.relation is Relation.DEESCALATED for d in r.deltas)


def test_rr_n41_crossing_plus_persistence_partitions_the_pool():
    """The bound never over-suppresses: with two baseline warnings and a
    candidate carrying one error + one warning of the same fingerprint,
    exactly one occurrence crossed (ESCALATED) and one persists — no
    NEW, no RESOLVED. (Pre-fix identical — the pool suffices; this pins
    the min-law against regressions toward either error.)"""
    r = classify_delta(ev(VO.FAIL, [warn("w"), warn("w")]),
                       ev(VO.FAIL, [gcc("w"), warn("w")]))
    assert r.escalated == 1
    assert r.persistent == 1
    assert not any(d.relation is Relation.NEW for d in r.deltas)
    assert not any(d.relation is Relation.RESOLVED for d in r.deltas)
    assert r.conclusion is VC.CANDIDATE_REGRESSION


# ---------------------------------------------------------------------------
# S29-234: root vs derivative roles + the build-output router.
# ---------------------------------------------------------------------------

def test_build_output_router_root_vs_derivative():
    from capybase.causal_validation import ROLE_DERIVATIVE, ROLE_ROOT, \
        parse_build_output
    out = parse_build_output(
        "src/real.cpp:9:3: error: 'foo' was not declared in this scope\n"
        "gmake[2]: *** [CMakeFiles/x.dir/build.make:79: y] Error 1\n"
        "gmake[1]: *** [CMakeFiles/Makefile2:10504: all] Error 2\n"
        "make: *** [Makefile:136: all] Error 2\n",
        driver_tool="make", roots=ROOTS)
    roots = [d for d in out if d.role == ROLE_ROOT]
    derivs = [d for d in out if d.role == ROLE_DERIVATIVE]
    assert len(roots) == 1 and "foo" in roots[0].message
    assert len(derivs) == 3  # the driver summaries: fallout, not objectives


def test_router_rustc_inside_cargo_output_stays_root():
    from capybase.causal_validation import ROLE_ROOT, parse_build_output
    out = parse_build_output(
        "error[E0433]: failed to resolve: could not find `net` in `tokio`\n"
        " --> src/main.rs:3:10\n",
        driver_tool="cargo", roots=ROOTS)
    assert len(out) == 1
    assert out[0].role == ROLE_ROOT and out[0].code == "E0433"


def test_unknown_driver_lines_stay_unclassified():
    from capybase.causal_validation import parse_build_output
    out = parse_build_output("sh: line 1: error: something broke\n",
                             driver_tool="generic", roots=ROOTS)
    assert len(out) == 1 and out[0].role is None


def test_root_new_diagnostics_excludes_derivatives():
    from capybase.causal_validation import ROLE_ROOT, parse_build_output
    out = parse_build_output(
        "src/real.cpp:9:3: error: boom\n"
        "make: *** [all] Error 2\n",
        driver_tool="make", roots=ROOTS)
    base = ev(VO.PASS)
    cand = ValidationEvidence(
        validator="pre_continue", command="make", outcome=VO.FAIL,
        diagnostics=tuple(out), toolchain="gcc-13")
    r = classify_delta(base, cand, ROOTS)
    assert r.conclusion is VC.CANDIDATE_REGRESSION
    assert len(r.new_diagnostics) == 2          # the audit keeps everything
    assert [d.message for d in r.root_new_diagnostics] == ["boom"]


# ---------------------------------------------------------------------------
# S29-234: the acceptance-mapping table (adaptation 2's pin) — ONE
# exhaustive mapping, nothing else interprets these states.
# ---------------------------------------------------------------------------

def test_acceptance_limits_table_is_exhaustive_and_pinned():
    from capybase.causal_validation import ACCEPTANCE_LIMITS, acceptance_limit
    assert set(ACCEPTANCE_LIMITS) == set(VC)
    assert "normal acceptance" in acceptance_limit(VC.VALIDATED_PASS)
    assert "weaker evidence" in acceptance_limit(VC.NO_NEW_REGRESSION)
    assert "no validation-derived upgrade" in \
        acceptance_limit(VC.VALIDATION_UNKNOWN)
    assert "never accept" in acceptance_limit(VC.CANDIDATE_REGRESSION)


# ---------------------------------------------------------------------------
# P52: the conservative build-path canonicalizer.
# ---------------------------------------------------------------------------

def test_normalize_path_resolves_build_mirror_chains():
    """THE P40 live case: cmake's unity-test mirrors emit
    build/.../../.. chains referring to the source file. After the
    root strip the chain collapses lexically to the canonical
    repo-relative form — one diagnostic, one identity."""
    mirror = "/tmp/wt/build/src/main/capi/v2/../../../../../src/main/capi/v2/x.cpp"
    plain = "/tmp/wt/src/main/capi/v2/x.cpp"
    roots = ("/tmp/wt",)
    assert normalize_path(mirror, roots) == "src/main/capi/v2/x.cpp"
    assert normalize_path(plain, roots) == "src/main/capi/v2/x.cpp"
    assert normalize_path(mirror, roots) == normalize_path(plain, roots)


def test_escaping_paths_keep_leading_dotdot():
    """A path escaping every known root keeps its .. segments — visible
    and conservative (it will not match a canonical source path)."""
    esc = normalize_path("/tmp/wt/../../outside.cpp", ("/tmp/wt",))
    assert esc.startswith("..")                  # the escape survives
    assert esc != "outside.cpp" and esc != "src/outside.cpp"


def test_canonicalize_build_path_unique_suffix():
    from capybase.causal_validation import canonicalize_build_path
    keys = ["src/gen/config.cpp", "src/main.cpp"]
    assert canonicalize_build_path("build/gen/config.cpp", keys) == \
        "src/gen/config.cpp"
    assert canonicalize_build_path("src/main.cpp", keys) == "src/main.cpp"
    # ambiguous suffixes are never guessed
    assert canonicalize_build_path(
        "build/dup/config.cpp",
        ["src/a/dup/config.cpp", "src/b/dup/config.cpp"]) == \
        "build/dup/config.cpp"
    # non-build paths pass through unchanged
    assert canonicalize_build_path("src/other.cpp", keys) == "src/other.cpp"


# ---------------------------------------------------------------------------
# P53 (S29-253): diagnostic FAMILIES — one root + its fallout is ONE
# repair objective.
# ---------------------------------------------------------------------------

def test_families_root_plus_fallout_is_one_family():
    """THE duckdb shape: the compiler error + three build-driver
    summaries = ONE family (one repair objective), all four in the
    audit."""
    from capybase.causal_validation import ROLE_DERIVATIVE, ROLE_ROOT, \
        build_families
    root = Diagnostic(tool="gcc", message="'x' missing", path="a.cpp",
                      line=1, role=ROLE_ROOT)
    d1 = Diagnostic(tool="make", message="target failed", role=ROLE_DERIVATIVE)
    d2 = Diagnostic(tool="make", message="subcommand failed",
                    role=ROLE_DERIVATIVE)
    d3 = Diagnostic(tool="ninja", message="build stopped",
                    role=ROLE_DERIVATIVE)
    fams = build_families([root, d1, d2, d3])
    assert len(fams) == 1
    assert fams[0].root is root
    assert len(fams[0].derivatives) == 3
    assert fams[0].size == 4


def test_families_derivative_first_gets_own_family():
    """A driver failing with NO preceding root is itself the failure —
    derivative-only family (the unexplained-failure shape)."""
    from capybase.causal_validation import ROLE_DERIVATIVE, build_families
    d = Diagnostic(tool="make", message="target failed",
                   role=ROLE_DERIVATIVE)
    fams = build_families([d])
    assert len(fams) == 1
    assert fams[0].root is None
    assert fams[0].derivatives == [d]


def test_families_unclassified_stays_standalone():
    """An error we could not classify keeps its own repair objective
    (conservative: never folded into a neighbor's family)."""
    from capybase.causal_validation import build_families
    u1 = Diagnostic(tool="generic", message="mystery one")
    u2 = Diagnostic(tool="generic", message="mystery two")
    fams = build_families([u1, u2])
    assert len(fams) == 2   # standalone each, never merged


def test_delta_new_families_count():
    """The delta's family count: two NEW roots of different fingerprints
    with one sharing a derivative each -> the families track the roots,
    and the derivatives ride along."""
    from capybase.causal_validation import ROLE_DERIVATIVE, ROLE_ROOT
    base = ev(VO.PASS)
    cand = ev(VO.FAIL, [gcc("boom one", path="a.cpp"),
                        Diagnostic(tool="make", message="target failed",
                                   role=ROLE_DERIVATIVE),
                        gcc("boom two", path="b.cpp")])
    for d in cand.diagnostics:
        if d.tool == "gcc":
            object.__setattr__(d, "role", ROLE_ROOT)
    r = classify_delta(base, cand)
    assert r.conclusion is VC.CANDIDATE_REGRESSION
    fams = r.new_families
    assert len(fams) == 2          # two roots -> two objectives
    assert sum(f.size for f in fams) == 3


def test_parse_output_preserves_text_order_interleaved_roots():
    """THE P53 review catch: bucket concatenation scrambled interleaved
    builds — two roots each followed by their own driver fallout came
    out [A, B, falloutA, falloutB], and the fallout attached to the
    WRONG root's family. The order-preserving parser keeps each fallout
    with the root it follows."""
    from capybase.causal_validation import ROLE_DERIVATIVE, ROLE_ROOT, \
        build_families, parse_build_output
    out = ("src/a.cpp:1:9: error: boomA\n"
           "make[2]: *** [a] Error 1\n"
           "src/b.cpp:5:3: error: boomB\n"
           "make[1]: *** [all] Error 2\n")
    diags = parse_build_output(out, driver_tool="make", roots=("/r",))
    assert [d.message for d in diags] == \
        ["boomA", "make[2]: *** [a] Error 1",
         "boomB", "make[1]: *** [all] Error 2"]
    roles = [d.role for d in diags]
    assert roles == [ROLE_ROOT, ROLE_DERIVATIVE,
                     ROLE_ROOT, ROLE_DERIVATIVE]
    fams = build_families(diags)
    assert len(fams) == 2
    assert fams[0].root.message == "boomA"
    assert fams[0].derivatives[0].message.startswith("make[2]")
    assert fams[1].root.message == "boomB"
    assert fams[1].derivatives[0].message.startswith("make[1]")


# ---------------------------------------------------------------------------
# RR-F-13: the parser's three wrongs
# ---------------------------------------------------------------------------


def test_rr_f13_gcc_note_lines_do_not_scramble_ordering():
    """RR-F-13 leg 1: the gcc bucket included note: lines but the parser
    skips them — the zip paired Diagnostics with NOTE-line indices: the
    second error at output line 20 got index 11 and sorted BEFORE the
    make error at line 13, corrupting family grouping. The pairing is
    against NON-NOTE heads (the rustc heads filter, mirrored)."""
    from capybase.causal_validation import parse_build_output
    text = "\n".join([
        "src/a.cpp:10:3: error: first failure",
        "src/a.cpp:4:1: note: declared here",
        "src/a.cpp:5:1: note: in expansion of macro",
        "make[1]: *** [Makefile:12: src/a.o] Error 1",
        "src/b.cpp:20:3: error: second failure",
    ])
    diags = parse_build_output(text)
    msgs = [d.message for d in diags]
    i_first = next(i for i, m in enumerate(msgs) if "first failure" in m)
    i_make = next(i for i, m in enumerate(msgs) if "Error 1" in m)
    i_second = next(i for i, m in enumerate(msgs)
                    if "second failure" in m)
    assert i_first < i_make < i_second, (
        "text order preserved: first error, make fallout, second error —"
        f" got {msgs}")
    second = diags[i_second]
    assert second.path.endswith("b.cpp") and second.line == 20


def test_rr_f13_each_exc_gets_its_own_traceback_position():
    """RR-F-13 leg 2: last_file was read AFTER the scan loop — every
    exception got the FINAL File line in the log. The position is
    captured per-exc at scan time now."""
    from capybase.causal_validation import parse_build_output
    text = "\n".join([
        'Traceback (most recent call last):',
        '  File "src/one.py", line 3, in f',
        "ValueError: boom one",
        'Traceback (most recent call last):',
        '  File "src/two.py", line 9, in g',
        "KeyError: boom two",
    ])
    diags = parse_build_output(text)
    by_msg = {d.message: d for d in diags}
    assert by_msg["ValueError: boom one"].path.endswith("one.py")
    assert by_msg["ValueError: boom one"].line == 3
    assert by_msg["KeyError: boom two"].path.endswith("two.py")
    assert by_msg["KeyError: boom two"].line == 9


def test_rr_f13_escalated_diagnostic_is_repair_feedback():
    """RR-F-13 leg 3: a pure warning->fatal crossing produced
    CANDIDATE_REGRESSION with EMPTY new_diagnostics — the repair loop
    got a blank string. The crossing's FATAL occurrence rides now (its
    nonfatal twins stay out — they were the baseline's)."""
    from capybase.causal_validation import effective_severity
    base = ev(VO.FAIL, [Diagnostic(
        tool="gcc", message="unused variable 'x'", path="src/a.cpp",
        line=7, severity="warning")])
    cand = ev(VO.FAIL, [Diagnostic(
        tool="gcc", message="unused variable 'x'", path="src/a.cpp",
        line=7, severity="error")])
    rep = classify_delta(base, cand, roots=ROOTS)
    assert rep.escalated == 1
    assert not any(dd.relation == Relation.NEW for dd in rep.deltas)
    assert rep.conclusion == VC.CANDIDATE_REGRESSION
    assert len(rep.new_diagnostics) == 1
    assert rep.new_diagnostics[0].message == "unused variable 'x'"
    assert effective_severity(rep.new_diagnostics[0]) == "fatal"


def test_rr3_07_columnless_diagnostics_keep_root_attribution():
    """RR3-07 (HIGH, fails pre-fix): a mandatory column group demoted
    `path:line: severity:` lines (older GCC, -fno-diagnostics-show-caret)
    out of _GCC_DIAG_RE — the causal root attribution lost, the errors
    derivative noise, repair loops stalled. The column is optional;
    col=0 is the sentinel (the position suffixes are truthiness-guarded
    and skip it)."""
    from capybase.causal_validation import parse_build_output
    d = parse_build_output(
        "src/engine.c:142: error: unknown type name 'size_t'",
        driver_tool="gcc")
    assert len(d) == 1
    assert d[0].role == "root_cause"
    assert d[0].line == 142 and d[0].col == 0
    # the with-column shape unchanged
    d2 = parse_build_output("src/engine.c:142:5: error: unknown type",
                            driver_tool="gcc")
    assert d2[0].col == 5 and d2[0].role == "root_cause"
    # notes still never stand alone
    assert parse_build_output("src/engine.c:142: note: detail",
                              driver_tool="gcc") == []


def test_rr3_13_linker_regexes_tolerate_trailing_context():
    """RR3-13 (HIGH, fails pre-fix): GNU ld/lld append trailing context
    ('undefined reference to 'bar' in function 'baz'', 'duplicate
    symbol 'foo' in bar.o') — the \\s*$ anchors refused them, demoting
    unresolved/duplicate symbols to derivative noise and blinding
    CEGIS. The symbol is a whitespace-free token; any trailing context
    is tolerated; the \\b prefix guard keeps plural English out."""
    from capybase.causal_validation import (
        _LINKER_UNDEF_RE, _LINKER_DUP_RE, parse_linker_diagnostics)
    m = _LINKER_UNDEF_RE.search(
        "undefined reference to 'bar' in function 'baz'")
    assert m and m.group("sym") == "bar"
    m = _LINKER_DUP_RE.search("lld: duplicate symbol 'foo' in bar.o")
    assert m and m.group("sym") == "foo"
    # unquoted dyld form
    m = _LINKER_UNDEF_RE.search("unresolved symbol: zed")
    assert m and m.group("sym") == "zed"
    # the bare forms still match (today's law)
    ds = parse_linker_diagnostics("undefined reference to 'bar'")
    assert ds and ds[0].symbol == "bar"
    # plural English does not partially match
    assert _LINKER_UNDEF_RE.search(
        "no undefined references to 'x' were found") is None


def test_rr13_19_gcc_unicode_quotes_and_named_phrasing():
    """RR13-19 (HIGH, fails pre-fix): gcc under a UTF-8 locale quotes
    entities with U+2018/U+2019 — _SQUOTE_RE matched only ASCII quotes,
    so _first_symbol returned None and fingerprints lost their entity.
    Worse: on gcc's 'has no member named x' phrasing the old
    _MEMBER_MISSING_RE matched the 'has no member' prefix and the
    identifier grab captured the literal word 'named' — every
    member-missing diagnostic collided into symbol='named'."""
    from capybase.causal_validation import (
        _SQUOTE_RE, _MEMBER_MISSING_RE, _first_symbol)
    u1 = "error: \u2018DatabaseManager\u2019 was not declared in this scope"
    u2 = "error: \u2018struct Config\u2019 has no member named \u2018timeout\u2019"
    # victims: Unicode-quoted entities resolve (None pre-fix)
    assert _first_symbol(u1) == "DatabaseManager"
    assert _first_symbol(u2) == "struct Config"
    # victim: 'named' phrasing captures the member, not the word named
    assert _MEMBER_MISSING_RE.search(u2).group(1) == "timeout"
    assert _MEMBER_MISSING_RE.search(
        "'Config' has no member named 'timeout'").group(1) == "timeout"
    assert _MEMBER_MISSING_RE.search(
        "no member named `x` found for struct `Y`").group(1) == "x"
    # victim: a Unicode-quoted bare member was invisible pre-fix
    assert _MEMBER_MISSING_RE.search(
        "has no member \u2018timeout\u2019").group(1) == "timeout"
    # controls: the pre-existing shapes are byte-identical
    assert _first_symbol("'DatabaseManager' was not declared") == \
        "DatabaseManager"
    assert _SQUOTE_RE.search("'DatabaseManager' was not declared").group(1) \
        == "DatabaseManager"
    assert _MEMBER_MISSING_RE.search(
        "'Config' has no member 'timeout'").group(1) == "timeout"
    assert _MEMBER_MISSING_RE.search(
        "'X' object has no attribute 'y'").group(1) == "y"
    assert _MEMBER_MISSING_RE.search("undeclared `bar`").group(1) == "bar"


def test_rr20_59_hidden_paths_keep_their_dot():
    """RR20-59 (fails pre-fix: lstrip('./') is SET stripping — a
    leading '.' on a hidden dir vanished, and the corrupted suffix
    could ride the build-prefix mapping to a WRONG canonical file):
    each ./ and ../ SEGMENT is a well-defined prefix; interior and
    hidden-directory dots stay."""
    from capybase.causal_validation import canonicalize_build_path

    # a UNIQUE suffix exposes the wrong mapping (with two same-suffix
    # keys the ambiguity guard happens to save it)
    keys = ["src/x.cpp", "src/.hidden/x.cpp", "only/x.cpp"]
    # the plain shapes still work
    assert canonicalize_build_path("./src/x.cpp", keys) == "src/x.cpp"
    assert canonicalize_build_path("../src/x.cpp", keys) == "src/x.cpp"
    # a hidden dir's leading dot survives: no build prefix fires
    # (pre-fix: the dot vanished, 'build/...' prefix fired, and the
    # suffix match mapped the WRONG file)
    r = canonicalize_build_path(".hidden/build/x.cpp", keys)
    assert r == ".hidden/build/x.cpp"      # verbatim, never a guess
    # the dot-losing corruption mis-maps when the hidden dir is
    # literally '.build' (pre-fix: '.build/x' -> 'build/x' -> prefix
    # fires -> suffix-maps the WRONG file)
    r_bad = canonicalize_build_path(".build/x.cpp", ["only/x.cpp"])
    assert r_bad == ".build/x.cpp"         # pre-fix: "only/x.cpp"
    # a build prefix under ./ still maps to the true canonical
    r2 = canonicalize_build_path("./build/.config/x.cpp",
                                 ["src/.config/x.cpp"])
    assert r2 == "src/.config/x.cpp"
    # unknown plain path returns verbatim
    assert canonicalize_build_path(".circleci/c.yml", keys) \
        == ".circleci/c.yml"


def test_rr20_79_rootless_families_count_their_real_members():
    """RR20-79 (fails pre-fix): size unconditionally added 1 for the
    root — but build_families' own None-root shapes (derivative-only
    and unclassified families) have NO root to count, so a single
    unclassified diagnostic reported size 2 (probe pre-fix: three
    unclassified warnings -> sizes [2, 2, 2], the orchestrator's
    'sizes' telemetry counting 6 for 3 real diagnostics)."""
    from capybase.causal_validation import Diagnostic, build_families
    diags = [
        Diagnostic(tool="gcc", message="unused variable x", path="a.c", line=3),
        Diagnostic(tool="gcc", message="unused variable y", path="b.c", line=4),
        Diagnostic(tool="gcc", message="unused variable z", path="c.c", line=5),
    ]
    fams = build_families(diags)
    assert len(fams) == 3
    assert all(f.root is None for f in fams)   # unclassified-only
    assert [f.size for f in fams] == [1, 1, 1]
    assert sum(f.size for f in fams) == 3      # telemetry totals truth
    # the rooted control: root + derivatives counts all members
    from capybase.causal_validation import ROLE_ROOT, ROLE_DERIVATIVE
    root = Diagnostic(tool="rustc", message="E0432", path="m.rs",
                      role=ROLE_ROOT)
    deriv = Diagnostic(tool="rustc", message="note: imported here",
                       path="m.rs", role=ROLE_DERIVATIVE)
    fams2 = build_families([root, deriv])
    assert len(fams2) == 1 and fams2[0].root is root
    assert fams2[0].size == 2


def test_rr21_18_spaced_parameterized_nodes_parse():
    """RR21-18 (fails pre-fix): _PYTEST_RES_RE's node was \\S+ —
    pytest embeds parameterized ids VERBATIM (test_x[case 1 - basic
    syntax]), so the node stopped at the first whitespace, the
    whole summary line failed to match, and the failure was
    silently DROPPED from causal validation (probe pre-fix: only
    the non-spaced line parsed) — a regressing candidate read as
    clean. The node is now lazy-any; the split prefers the first
    ' - ' whose node side has BALANCED brackets (a [param] group is
    always closed), so a param containing ' - ' with no real
    message keeps the whole node."""
    from capybase.causal_validation import parse_pytest_diagnostics
    text = (
        "FAILED tests/test_sanitizer.py::test_sanitize[hello world]"
        " - AssertionError: assert 'hello' == 'hello world'\n"
        "FAILED tests/test_auth.py::test_login[admin]"
        " - PermissionError: denied\n"
        "ERROR tests/test_pack.py::test_pack[case 1 - basic syntax]\n"
        "FAILED tests/test_plain.py::test_simple\n"
        "FAILED tests/test_multi.py::test_x[a - b]"
        " - ValueError: bad - value\n")
    diags = parse_pytest_diagnostics(text)
    symbols = [d.symbol for d in diags]
    assert symbols == [
        "tests/test_sanitizer.py::test_sanitize[hello world]",
        "tests/test_auth.py::test_login[admin]",
        "tests/test_pack.py::test_pack[case 1 - basic syntax]",
        "tests/test_plain.py::test_simple",
        "tests/test_multi.py::test_x[a - b]",
    ]
    assert diags[2].message == ""          # no real message
    assert diags[4].message == "ValueError: bad - value"


def test_rr22_10_windows_drive_paths_parse():
    """RR22-10 (fails pre-fix — every shape returned []): the gcc
    diagnostic path class refused the Windows drive colon, so
    C:\\workspace\\lib.c:15:2 never matched and a broken Windows build
    read as clean (zero diagnostics). The drive group consumes
    LETTER+COLON+SLASH; a lone drive colon is NOT a path — the
    single-letter relative file (a:15:2) keeps its original parse.
    Paths normalize to forward slashes downstream (normalize_path's
    pre-existing root-matching law)."""
    from capybase.causal_validation import parse_build_output
    p = lambda s: parse_build_output(s, driver_tool="gcc")
    r1 = p(r"C:\workspace\lib.c:15:2: error: expected ';'")
    assert len(r1) == 1
    assert r1[0].path == "C:/workspace/lib.c"  # normalized downstream
    assert (r1[0].line, r1[0].col, r1[0].severity) == (15, 2, "error")
    r2 = p("C:/workspace/lib.c:15: error: x")
    assert r2[0].path == "C:/workspace/lib.c"
    assert (r2[0].line, r2[0].col) == (15, 0)
    # controls (green both sides): the drive-colon collision guard —
    # a one-letter RELATIVE file keeps its parse; posix shapes and
    # the RR3-07 no-column sentinel unchanged
    r3 = p("a:15:2: error: x")
    assert (r3[0].path, r3[0].line) == ("a", 15)
    assert p("src/lib.c:15:2: error: x")[0].path == "src/lib.c"
    assert p("/usr/src/lib.c:3:1: error: boom")[0].path == \
        "/usr/src/lib.c"
    assert p("src/lib.c:15: error: x")[0].col == 0


def test_rr22_11_duplicate_spanless_headers_keep_their_multiset():
    """RR22-11 DISPOSITIONED OBSERVATION-FALSE (freeze pin, green both
    sides, live-probed): the claim was that out.remove(pending) in the
    span-attach path deletes an EARLIER structurally-equal spanless
    error and drops the diagnostic count (2 -> 1). It cannot: remove()
    deletes a structural TWIN, and the spanned copy is appended in its
    place — Diagnostic is @dataclass(frozen=True) (structural
    equality; every consumer — fingerprint_counts, deltas, counts —
    reads fields, none reads identity), so the resulting MULTISET is
    exactly correct in every configuration (probed: 2 headers + 1
    span -> 2 diagnostics, one spanless one spanned; 3 headers + 1
    span -> {spanless: 2, spanned: 1}). The O(N) scan over a
    diagnostic list is not a defect. No source change; the blueprint's
    identity-scan would be behaviorally identical churn."""
    from capybase.causal_validation import parse_rustc_diagnostics
    from collections import Counter
    msg = "cannot find value `x` in this scope"
    two = parse_rustc_diagnostics(
        f"error: {msg}\nerror: {msg}\n --> src/main.rs:25:5\n")
    assert len(two) == 2
    assert Counter((d.path, d.line) for d in two) == \
        Counter({(None, None): 1, ("src/main.rs", 25): 1})
    three = parse_rustc_diagnostics(
        f"error: {msg}\nerror: {msg}\nerror: {msg}\n"
        " --> src/main.rs:25:5\n")
    assert len(three) == 3
    assert Counter((d.path, d.line) for d in three) == \
        Counter({(None, None): 2, ("src/main.rs", 25): 1})
    # the ordinary single-header shape is unchanged (control)
    one = parse_rustc_diagnostics(
        f"error: {msg}\n --> src/main.rs:25:5\n")
    assert len(one) == 1 and one[0].line == 25


def test_rr24_19_line_only_positions_strip_their_prefix():
    """RR24-19 (fails pre-fix): _POS_PREFIX_RE required TWO numeric
    groups — a line-only diagnostic (older GCC, clang without caret
    diagnostics, most linters: 'src/app.c:42: error: ...') kept its
    prefix, baking the LINE NUMBER into the fingerprint's message
    identity: a harmless line shift from an earlier edit read as
    one RESOLVED plus one NEW diagnostic — a false
    CANDIDATE_REGRESSION rejecting an innocent merge. The column
    group is optional now; Windows drive prefixes already worked
    (the \\S+ path token spans them — probed) and need no special
    group (the blueprint's drive alternation rejected as
    redundant)."""
    from capybase.causal_validation import normalize_message
    assert normalize_message("src/app.c:10:5: error: bad") == \
        "error: bad"                       # line+col (control)
    assert normalize_message("src/app.c:10: error: bad") == \
        "error: bad"                       # pre-fix: prefix kept
    assert normalize_message("C:\\x\\a.c:10: error: bad") == \
        "error: bad"                       # drive, line-only
    assert normalize_message("C:\\x\\a.c:10:5: error: bad") == \
        "error: bad"                       # drive, line+col
    assert normalize_message("no position here") == \
        "no position here"                 # prose untouched


# ---------------------------------------------------------------------------
# TRIAL-R102-c: gcc WARNING heads are not diagnostics for the DELTA
# (duckdb-0199: four -Wdeprecated-declarations lines in an unrelated
# file were counted as new root diagnostics and armed the authority
# override as phantom repair objectives).
# ---------------------------------------------------------------------------

def _dep_warning(line=1275, col=24):
    return (f"src/catalog/catalog.cpp:{line}:{col}: warning: "
            "\u2018GetEntry(...)\u2019 is deprecated: Fold the schema "
            "[-Wdeprecated-declarations]")


def test_r102c_warning_heads_are_not_diagnostics():
    """THE 0199 SHAPE: deprecation warnings beside real errors — only
    the errors parse; the warnings never become diagnostics."""
    from capybase.causal_validation import parse_build_output
    text = "\n".join([
        _dep_warning(1275, 24), _dep_warning(1279, 25),
        "src/common/enum_util.cpp:5070:73: error: \u2018V1_4_5\u2019 is "
        "not a member of \u2018duckdb::SerializationVersionDeprecated\u2019",
    ])
    out = parse_build_output(text, driver_tool="gcc")
    assert [d.severity for d in out] == ["error"]
    assert "enum_util" in out[0].path
    assert not any("deprecated" in d.message for d in out)


def test_r102c_werror_promotions_still_parse_as_errors():
    """A promoted warning prints as ``error:`` — it fails the build and
    must stay a diagnostic whatever the warning switch says."""
    from capybase.causal_validation import parse_build_output
    text = ("src/a.c:9:3: error: implicit declaration of function "
            "\u2018foo\u2019 [-Wimplicit-function-declaration]\n")
    for inc in (False, True):
        out = parse_build_output(text, include_warnings=inc)
        assert len(out) == 1 and out[0].severity == "error"


def test_r102c_warning_filter_keeps_length_parity_with_warnings_interleaved():
    """RR-F-13's law at the new filter: the zip of parsed diagnostics
    against head-line indices needs heads and parser to agree EXACTLY.
    Warnings between errors must not shift the errors' positions, in
    either mode."""
    from capybase.causal_validation import parse_build_output
    text = "\n".join([
        "a.c:1:1: error: one",
        "b.c:2:2: warning: w",
        "c.c:3:3: error: three",
        "d.c:4:4: warning: w2",
        "e.c:5:5: error: five",
    ])
    assert [(d.path, d.line) for d in parse_build_output(text)] == [
        ("a.c", 1), ("c.c", 3), ("e.c", 5)]
    assert [(d.path, d.line) for d in
            parse_build_output(text, include_warnings=True)] == [
        ("a.c", 1), ("b.c", 2), ("c.c", 3), ("d.c", 4), ("e.c", 5)]


def test_r102c_the_outcome_consumer_can_still_see_warnings():
    """The dominance test in _causal_outcome asks "did the gate reach
    source?" — a located warning answers yes. That consumer opts in;
    the warnings come back flagged, in text order."""
    from capybase.causal_validation import parse_build_output
    out = parse_build_output(_dep_warning(), include_warnings=True)
    assert len(out) == 1 and out[0].severity == "warning"
    assert out[0].path.endswith("catalog.cpp")


def test_r102c_all_warning_delta_on_a_failing_baseline_is_not_a_regression():
    """The behavior change, pinned on purpose: a candidate whose only
    new parseable evidence is warnings, on a FAILING baseline, no
    longer reads CANDIDATE_REGRESSION (a warning is not a repair
    objective). The delta sees no new diagnostics at all."""
    from capybase.causal_validation import parse_build_output, \
        ValidationEvidence, ValidatorOutcome, classify_delta
    text = _dep_warning() + "\nmake[2]: *** [x] Error 1\n"
    cand_diags = tuple(parse_build_output(text, driver_tool="make"))
    base = ev(ValidatorOutcome.FAIL, [gcc("pre-existing failure")])
    cand = ValidationEvidence(
        validator="pre_continue", command="make", outcome=ValidatorOutcome.FAIL,
        diagnostics=cand_diags, toolchain="gcc-13")
    r = classify_delta(base, cand, ROOTS)
    assert r.conclusion is not VC.CANDIDATE_REGRESSION
    assert not any("deprecated" in d.message for d in r.new_diagnostics)


def test_r102c_warning_to_error_crossing_still_reads_escalated():
    """The hand-built severity pins keep their meaning: a baseline
    warning that becomes a candidate ERROR is a crossing (the
    parser-level filter never touches classify_delta's inputs)."""
    base = ev(VO.PASS, [warn("w")])
    cand = ValidationEvidence(
        validator="pre_continue", command="make", outcome=VO.FAIL,
        diagnostics=(gcc("w"),), toolchain="gcc-13")
    r = classify_delta(base, cand, ROOTS)
    assert r.escalated == 1
    assert r.conclusion is VC.CANDIDATE_REGRESSION


def test_r102c_only_the_delta_consumer_drops_warnings():
    """A wiring pin: the two delta-feeding sites keep the default (no
    warnings); only the outcome-level read opts in."""
    from pathlib import Path
    src = (Path(__file__).resolve().parents[1] / "src" / "capybase"
           / "orchestrator.py").read_text(encoding="utf-8")
    assert src.count("include_warnings=True") == 1
    i = src.index("include_warnings=True")
    assert "_causal_outcome" in src[max(0, i - 2200):i]


# ---------------------------------------------------------------------------
# The same law for the rustc family. cargo and rustc WARNING heads were
# still minted ROLE_ROOT while the switch above filtered gcc heads only
# (sea-orm-history-0021: cargo's patch note and the unused-import warnings
# the tree already carried were five of the repair ladder's 23 roots —
# half its wall went to asks the cluster boundary was bound to refuse,
# and one accepted "repair" of a warning broke an unrelated file).
# ---------------------------------------------------------------------------

def _cargo_patch_note():
    """cargo's own note for a [patch] entry no dependency resolved to."""
    return ("warning: patch `demo v0.1.0 (/opt/demo)` was not used in the "
            "crate graph\n")


def _rustc_warning(path="src/demo/mod.rs", line=5, col=9, name="demo::Flag"):
    return (f"warning: unused import: `{name}`\n"
            f" --> {path}:{line}:{col}\n"
            f"  |\n{line} | pub use {name};\n")


def _rustc_error(path="src/demo/prelude.rs", line=11, col=71,
                 name="DemoName"):
    return (f"error[E0252]: the name `{name}` is defined multiple times\n"
            f"  --> {path}:{line}:{col}\n")


def test_rustc_family_warning_heads_are_not_diagnostics():
    """THE 0021 SHAPE: cargo's patch note, real duplicate-name errors and
    the tree's own unused-import warnings in one output — only the
    errors parse, through the build parser and the rustc one."""
    from capybase.causal_validation import ROLE_ROOT
    text = (_cargo_patch_note() + _rustc_error() + _rustc_warning()
            + "error: could not compile `demo` (lib) due to 1 previous "
              "error; 1 warning emitted\n")
    for out in (parse_build_output(text, driver_tool="cargo", roots=ROOTS),
                parse_rustc_diagnostics(text, ROOTS)):
        assert [d.message for d in out if d.role == ROLE_ROOT] == [
            "the name `DemoName` is defined multiple times"], out
        assert not any("crate graph" in d.message
                       or "unused import" in d.message for d in out), out


def test_a_skipped_warning_s_span_attaches_to_no_earlier_error():
    """A pathless error head before a warning: the warning's location is
    the warning's own. Were the skipped head left pending, its span would
    have moved onto the error — a link failure reported at an import."""
    text = ("error: linking with `cc` failed: exit status: 1\n"
            "  = note: \"cc\" \"-m64\" failed\n"
            + _rustc_warning())
    out = parse_rustc_diagnostics(text, ROOTS)
    assert len(out) == 1
    assert out[0].path is None and out[0].line is None
    assert "linking with" in out[0].message


def test_rustc_warning_filter_keeps_length_parity_with_warnings_interleaved():
    """RR-F-13's law at the rustc filter too: the heads the parser skips
    must be skipped in the index pairing as well, or every error after a
    warning takes the position of another. Both modes, text order."""
    text = ("error[E0432]: unresolved import `a`\n --> src/one.rs:1:1\n"
            + _rustc_warning("src/two.rs", 2)
            + "error[E0433]: failed to resolve: `b`\n --> src/three.rs:3:1\n"
            + _rustc_warning("src/four.rs", 4)
            + "error[E0433]: failed to resolve: use of `c`\n"
              " --> src/five.rs:5:1\n")
    assert [(d.path, d.line) for d in parse_build_output(text)] == [
        ("src/one.rs", 1), ("src/three.rs", 3), ("src/five.rs", 5)]
    assert [(d.path, d.line, d.severity) for d in
            parse_build_output(text, include_warnings=True)] == [
        ("src/one.rs", 1, "error"), ("src/two.rs", 2, "warning"),
        ("src/three.rs", 3, "error"), ("src/four.rs", 4, "warning"),
        ("src/five.rs", 5, "error")]


def test_the_outcome_consumer_can_still_see_rustc_warnings():
    """The dominance test asks whether the gate reached source; a rustc
    warning with a span answers yes. That consumer opts in and gets them
    flagged, the pathless note included."""
    out = parse_build_output(_cargo_patch_note() + _rustc_warning(),
                             include_warnings=True)
    assert [d.severity for d in out] == ["warning", "warning"]
    assert out[0].path is None and out[1].path == "src/demo/mod.rs"


def test_only_the_errors_reach_the_repair_feed():
    """The harm, pinned: the suite stage classifies its failure against a
    passing baseline, so every root diagnostic is new. With the warnings
    gone, the ladder is handed the errors alone."""
    cand_diags = tuple(parse_build_output(
        _cargo_patch_note() + _rustc_error() + _rustc_warning(),
        driver_tool="cargo", roots=ROOTS))
    base = ValidationEvidence(
        validator="suite", command="cargo test", outcome=VO.PASS)
    cand = ValidationEvidence(
        validator="suite", command="cargo test", outcome=VO.FAIL,
        diagnostics=cand_diags, toolchain="rustc-1.8")
    r = classify_delta(base, cand, ROOTS)
    assert r.conclusion is VC.CANDIDATE_REGRESSION
    assert [d.message for d in r.root_new_diagnostics] == [
        "the name `DemoName` is defined multiple times"]
