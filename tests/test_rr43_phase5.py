"""Round 43 REVIEW-REPORT-31 pins — phase 5 (P1b: RR43-01/02, RF-888 —
the blindness gate's role filter and the tree-own arm's soundness).
Each pin is RED at HEAD (commit after P1a) stash-verified and green
after."""

from __future__ import annotations

from capybase.causal_validation import (
    ROLE_DERIVATIVE,
    ValidationConclusion as VC,
    ValidationEvidence,
    ValidatorOutcome as VO,
    classify_delta,
)

ROOTS = ("/tmp/capybase-wt-xyz", "/repo")


def ev(outcome, diags=(), *, toolchain="gcc-13"):
    return ValidationEvidence(
        validator="pre_continue", command="make -j4",
        outcome=outcome, diagnostics=tuple(diags),
        tree_oid="tree-c", toolchain=toolchain)


def gcc(msg, path="src/a.cpp", line=10, role=None):
    from capybase.causal_validation import Diagnostic
    return Diagnostic(tool="gcc", message=msg, path=path, line=line,
                      role=role)


def make_summary():
    """The pathless DERIVATIVE-role driver summary every make/ninja/
    cmake build emits (`make[2]: *** [src/...] Error 1`)."""
    return gcc("make[2]: *** [src/CMakeFiles/duckdb.dir/parser.cpp.o] "
               "Error 1", path=None, role=ROLE_DERIVATIVE)


# ---------------------------------------------------------------------------
# RR43-01 — the gate reads the role-filtered baseline
# ---------------------------------------------------------------------------

def test_rr43_01_make_summary_baseline_still_tree_owns():
    """One pathless driver summary vetoed _owned for EVERY real build
    (the baseline of a cmake/make tree NECESSARILY carries them), so
    IC12b's classification silently never fired for its target
    population — the failing-owned baseline PLUS the `make[2]: ***`
    summary read byte-identical to the no-owned_paths control. The
    gate now reads the ROOT-role set: the derivative summary does not
    veto."""
    owned = ("src/conflict.cpp",)
    base = ev(VO.FAIL, [
        gcc("error: 'GetTokenizer' was not declared",
            path="src/conflict.cpp", line=283),
        make_summary(),
    ])
    cand = ev(VO.FAIL, [
        gcc("error: 'GetTokenizer' was not declared",
            path="src/conflict.cpp", line=283),
        gcc("error: 'X' was not declared",
            path="src/elsewhere.cpp", line=7),
    ])
    rep = classify_delta(base, cand, ROOTS, owned_paths=owned)
    # the arm FIRED: the unowned new diagnostic is tree-owned
    assert rep.tree_owned == 1
    assert rep.tree_owned_paths == ["src/elsewhere.cpp"]
    # RR44-05 (RF-909, the report-consistency law) SUPERSEDED the old
    # filtered-feed tail of this pin: tree-own is an AUDIT annotation,
    # never a feed filter — the unowned NEW diagnostic STAYS in the
    # feed (0127's repair-loop protection now lives in R50-IC1's
    # one-chance law at the plan gate, and the p38 class needs the
    # feed). The conclusion stays CANDIDATE_REGRESSION — consistent
    # with the evidence.
    from capybase.causal_validation import ValidationConclusion
    assert rep.conclusion is ValidationConclusion.CANDIDATE_REGRESSION
    assert any(d.path == "src/elsewhere.cpp" for d in rep.new_diagnostics)


def test_rr43_01_pathless_root_diagnostic_still_vetoes():
    """The control: a PATHLESS ROOT diagnostic (unattributable) still
    disarms the arm — role filtering is not a blank check."""
    owned = ("src/conflict.cpp",)
    base = ev(VO.FAIL, [
        gcc("error: 'X' was not declared", path="src/conflict.cpp"),
        gcc("fatal error: no input files", path=None),  # root, pathless
    ])
    cand = ev(VO.FAIL, [
        gcc("error: 'X' was not declared", path="src/conflict.cpp"),
        gcc("error: 'Y' was not declared", path="src/other.cpp"),
    ])
    rep = classify_delta(base, cand, ROOTS, owned_paths=owned)
    assert rep.tree_owned == 0


# ---------------------------------------------------------------------------
# RR43-02 — the tree-own arm no longer suppresses the conclusion
# ---------------------------------------------------------------------------

def test_rr43_02_header_breaks_includer_keeps_candidate_regression():
    """The reviewer's probe: baseline FAIL [conflict.cpp] + candidate
    FAIL [same diag, NEW caller.cpp diag] with owned_paths — read
    tree_owned=1, conclusion NO_NEW_REGRESSION (the gate consumer
    upgrades to "continue, degraded evidence" on attributable
    regression evidence). A baseline that failed in an OWNED file
    proves the unowned TUs were CLEAN (make continues past a failed
    TU), not UNREACHED — tree-own requires unreached proof, and an
    unowned NEW diagnostic stays in the conclusion's evidence."""
    owned = ("src/conflict.cpp",)
    base = ev(VO.FAIL, [
        gcc("error: 'foo' was not declared",
            path="src/conflict.cpp", line=3),
    ])
    cand = ev(VO.FAIL, [
        gcc("error: 'foo' was not declared",
            path="src/conflict.cpp", line=3),
        gcc("error: use of undeclared identifier 'foo'",
            path="src/caller.cpp", line=11),
    ])
    rep = classify_delta(base, cand, ROOTS, owned_paths=owned)
    assert rep.conclusion is VC.CANDIDATE_REGRESSION
    # the feed half keeps its shape (the repair loop never chases a
    # file the session cannot write) — the audit fields still name it
    assert rep.tree_owned == 1
    assert rep.tree_owned_paths == ["src/caller.cpp"]
    # the identical call WITHOUT owned_paths reads the same conclusion
    rep2 = classify_delta(base, cand, ROOTS)
    assert rep2.conclusion is VC.CANDIDATE_REGRESSION


def test_rr43_02_owned_new_diagnostic_brands_as_before():
    """The control: a NEW diagnostic in an OWNED file brands
    CANDIDATE_REGRESSION with or without the arm — the fix changes
    only the unowned-suppression half."""
    owned = ("src/conflict.cpp",)
    base = ev(VO.FAIL, [
        gcc("error: 'foo' was not declared",
            path="src/conflict.cpp", line=3)])
    cand = ev(VO.FAIL, [
        gcc("error: 'foo' was not declared",
            path="src/conflict.cpp", line=3),
        gcc("error: 'bar' was not declared",
            path="src/conflict.cpp", line=9)])
    for paths in (owned, ()):
        rep = classify_delta(base, cand, ROOTS, owned_paths=paths)
        assert rep.conclusion is VC.CANDIDATE_REGRESSION
        assert rep.tree_owned == 0
