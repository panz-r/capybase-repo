"""Session-level drift detection (behavioral-regression, mechanism-gated).

The first-gen detector embedded a prose anchor and cosine-compared it to merged
code. An external review (see ``docs/drift-detector-review.md``) established
that cross-modal comparison has no operating point — the distance floor for a
correct merge overlaps the drifted-merge distribution — so the embedding
monitor was scrapped. The replacement follows the review's three immediate
actions:

1. **Gate on resolution mechanism** — deterministic resolutions (exact reuse,
   structural union, brace repair) emit NO drift signal; drift is impossible by
   construction. Only LLM resolutions can fire.
2. **No embeddings, no anchor, no threshold** — there is nothing to calibrate.
3. **Test regression is the primary signal** — a baseline-passing test that now
   fails is a high-confidence drift indicator (0% FPR per the SAM literature).

These tests cover the mechanism gate, the regression signal, the coverage-note
surfacing, the accumulator semantics, and the summary rendering. No embedder is
needed (the monitor takes none).
"""

from __future__ import annotations

from capybase.drift import DriftMonitor, DriftReport


# ---------------------------------------------------------------------------
# is_drift: the mechanism gate (review immediate action #1)
# ---------------------------------------------------------------------------


def test_deterministic_step_never_drifts_even_with_regressions():
    """The headline fix: a deterministic exact-reuse step that shows a test
    regression does NOT fire drift — the resolution is a verbatim replay of a
    validated state, so the regression was pre-existing, not model-induced.
    This eliminates the false positives the review flagged on py_simple,
    py_multi_unit, and rust_port_test (all deterministic exact-reuse).
    """
    report = DriftReport(
        commit_index=1, mechanism="deterministic",
        regressed_tests=("tests/test_x.py::test_foo",),
        coverage_note="test coverage for modified files: 5 baseline test(s) active",
    )
    assert report.is_drift is False


def test_llm_step_with_regression_is_drift():
    report = DriftReport(
        commit_index=2, mechanism="llm",
        regressed_tests=("tests/test_x.py::test_foo",),
        coverage_note="test coverage for modified files: 5 baseline test(s) active",
    )
    assert report.is_drift is True


def test_mixed_step_with_regression_is_drift():
    """A step with both LLM and deterministic resolutions still can drift —
    the LLM resolution is the drift-risk source."""
    report = DriftReport(
        commit_index=3, mechanism="mixed",
        regressed_tests=("tests/test_x.py::test_bar",),
        coverage_note="test coverage for modified files: 3 baseline test(s) active",
    )
    assert report.is_drift is True


def test_llm_step_with_no_regression_is_not_drift():
    """The healthy case: an LLM resolution that introduces no test regression
    is not drift — the behavioral signal (the 0%-FPR check) found nothing."""
    report = DriftReport(
        commit_index=4, mechanism="llm",
        regressed_tests=(),
        coverage_note="test coverage for modified files: 5 baseline test(s) active",
    )
    assert report.is_drift is False


def test_deterministic_step_with_no_regression_is_not_drift():
    report = DriftReport(
        commit_index=5, mechanism="deterministic",
        regressed_tests=(),
        coverage_note="test coverage for modified files: 5 baseline test(s) active",
    )
    assert report.is_drift is False


def test_deterministic_step_with_no_baseline_is_not_drift():
    """Even without a test baseline (signal inactive), a deterministic step
    cannot drift — the mechanism gate is independent of the signal."""
    report = DriftReport(
        commit_index=6, mechanism="deterministic",
        regressed_tests=(),
        coverage_note="no test baseline captured — behavioral drift signal inactive",
    )
    assert report.is_drift is False


# ---------------------------------------------------------------------------
# DriftMonitor.observe: accumulator semantics
# ---------------------------------------------------------------------------


def test_observe_returns_report_with_passed_values():
    monitor = DriftMonitor()
    report = monitor.observe(
        commit_index=1, mechanism="llm",
        regressed_tests=["tests/test_a.py::test_one"],
        coverage_note="5 baseline test(s) active",
    )
    assert report is not None
    assert report.commit_index == 1
    assert report.mechanism == "llm"
    assert report.regressed_tests == ("tests/test_a.py::test_one",)
    assert "5 baseline" in report.coverage_note


def test_observe_appends_to_history():
    monitor = DriftMonitor()
    monitor.observe(commit_index=1, mechanism="deterministic",
                    regressed_tests=[], coverage_note="ok")
    monitor.observe(commit_index=2, mechanism="llm",
                    regressed_tests=["t1"], coverage_note="ok")
    assert len(monitor.history) == 2
    assert monitor.history[0].commit_index == 1
    assert monitor.history[1].commit_index == 2


def test_observe_normalizes_list_to_tuple():
    """observe accepts a list (what the orchestrator passes) and stores a
    tuple (DriftReport is frozen)."""
    monitor = DriftMonitor()
    report = monitor.observe(
        commit_index=1, mechanism="llm",
        regressed_tests=["a", "b"], coverage_note="ok",
    )
    assert isinstance(report.regressed_tests, tuple)
    assert report.regressed_tests == ("a", "b")


def test_observe_defaults_coverage_note_when_empty():
    """An empty coverage_note falls back to the no-baseline message so the
    report always explains why the signal was/wasn't active."""
    monitor = DriftMonitor()
    report = monitor.observe(
        commit_index=1, mechanism="llm", regressed_tests=[], coverage_note="",
    )
    assert "no test baseline" in report.coverage_note


def test_total_regressions_excludes_deterministic_steps():
    """A regression observed after a deterministic replay was pre-existing
    (not caused by the replay), so it does not count toward LLM-induced drift."""
    monitor = DriftMonitor()
    monitor.observe(commit_index=1, mechanism="deterministic",
                    regressed_tests=["pre_existing"], coverage_note="ok")
    monitor.observe(commit_index=2, mechanism="llm",
                    regressed_tests=["model_caused"], coverage_note="ok")
    assert monitor.total_regressions == 1


def test_total_regressions_sums_across_llm_steps():
    monitor = DriftMonitor()
    monitor.observe(commit_index=1, mechanism="llm",
                    regressed_tests=["a", "b"], coverage_note="ok")
    monitor.observe(commit_index=2, mechanism="mixed",
                    regressed_tests=["c"], coverage_note="ok")
    assert monitor.total_regressions == 3


def test_drift_steps_filters_to_actual_drift():
    monitor = DriftMonitor()
    monitor.observe(commit_index=1, mechanism="deterministic",
                    regressed_tests=["x"], coverage_note="ok")  # not drift
    monitor.observe(commit_index=2, mechanism="llm",
                    regressed_tests=[], coverage_note="ok")      # not drift
    monitor.observe(commit_index=3, mechanism="llm",
                    regressed_tests=["y"], coverage_note="ok")  # drift
    drift = monitor.drift_steps
    assert len(drift) == 1
    assert drift[0].commit_index == 3


# ---------------------------------------------------------------------------
# DriftReport.render: the advisory text
# ---------------------------------------------------------------------------


def test_render_drift_lists_regressions_and_mechanism():
    report = DriftReport(
        commit_index=7, mechanism="llm",
        regressed_tests=("tests/test_x.py::test_foo", "tests/test_x.py::test_bar"),
        coverage_note="5 baseline test(s) active",
    )
    text = report.render()
    assert "behavioral drift @ commit 7" in text
    assert "2 regression(s)" in text
    assert "llm" in text
    assert "test_foo" in text


def test_render_drift_truncates_long_regression_list():
    many = tuple(f"tests/test_x.py::test_{i}" for i in range(10))
    report = DriftReport(
        commit_index=1, mechanism="llm",
        regressed_tests=many, coverage_note="ok",
    )
    text = report.render()
    assert "..." in text
    assert "10 regression(s)" in text
    assert "test_4" in text
    assert "test_9" not in text  # only first 5 shown


def test_render_no_drift_deterministic_explains_gate():
    report = DriftReport(
        commit_index=1, mechanism="deterministic",
        regressed_tests=("t1",), coverage_note="5 baseline test(s) active",
    )
    text = report.render()
    assert "no drift" in text
    assert "deterministic" in text
    assert "impossible by construction" in text


def test_render_no_drift_llm_no_regression_healthy():
    report = DriftReport(
        commit_index=1, mechanism="llm",
        regressed_tests=(), coverage_note="5 baseline test(s) active",
    )
    text = report.render()
    assert "no drift" in text
    assert "0 regressions" in text


# ---------------------------------------------------------------------------
# DriftMonitor.summary: the post-session headline
# ---------------------------------------------------------------------------


def test_summary_empty_when_no_observations():
    assert DriftMonitor().summary() == ""


def test_summary_no_drift_clean_session():
    monitor = DriftMonitor()
    monitor.observe(commit_index=1, mechanism="llm",
                    regressed_tests=[], coverage_note="ok")
    monitor.observe(commit_index=2, mechanism="deterministic",
                    regressed_tests=[], coverage_note="ok")
    s = monitor.summary()
    assert "2-commit window" in s
    assert "0 regression" in s
    assert "no drift" in s


def test_summary_reports_pre_existing_deterministic_regressions():
    """A session where the only regressions appeared under deterministic replays
    — those are pre-existing, not model-induced. The summary distinguishes them
    so the operator knows there was no actionable drift."""
    monitor = DriftMonitor()
    monitor.observe(commit_index=1, mechanism="deterministic",
                    regressed_tests=["pre_existing"], coverage_note="ok")
    s = monitor.summary()
    assert "0 LLM-induced regression" in s
    assert "1 pre-existing under deterministic" in s
    assert "no model-induced drift" in s


def test_summary_reports_llm_induced_drift():
    monitor = DriftMonitor()
    monitor.observe(commit_index=1, mechanism="deterministic",
                    regressed_tests=["pre"], coverage_note="ok")
    monitor.observe(commit_index=2, mechanism="llm",
                    regressed_tests=["model_caused1", "model_caused2"],
                    coverage_note="ok")
    monitor.observe(commit_index=3, mechanism="mixed",
                    regressed_tests=["model_caused3"], coverage_note="ok")
    s = monitor.summary()
    assert "3-commit window" in s
    assert "3 LLM-induced regression" in s
    assert "2 step" in s  # commit 2 + 3 both drifted


def test_rr17_29_pre_existing_failures_never_count_as_llm_drift():
    """RR17-29 leg 1 (fails pre-fix): a test that failed under a
    deterministic replay pre-existed on the base (the replay
    reproduces the base) — its persistence under a later model step
    is not model-induced, yet the per-step sum counted it as 1
    LLM-induced regression (the summary misattributed a pre-existing
    upstream break to model drift)."""
    monitor = DriftMonitor()
    monitor.observe(commit_index=0, mechanism="deterministic",
                    regressed_tests=["test_foo"], coverage_note="ok")
    monitor.observe(commit_index=1, mechanism="llm",
                    regressed_tests=["test_foo"], coverage_note="ok")
    assert monitor.total_regressions == 0        # pre-fix: 1
    assert "0 LLM-induced" in monitor.summary()  # pre-fix: 1 LLM-induced


def test_rr17_29_a_persistent_failure_is_one_regression():
    """RR17-29 leg 2 (fails pre-fix): the same test failing at every
    model step of a 10-commit window counted as 10 regressions — the
    session count now names DISTINCT tests the model broke (the same
    break persisting is one break), while a genuinely NEW break at a
    later step still counts."""
    monitor = DriftMonitor()
    for i in range(10):
        monitor.observe(
            commit_index=i, mechanism="llm",
            regressed_tests=["persist"], coverage_note="ok")
    assert monitor.total_regressions == 1        # pre-fix: 10

    m2 = DriftMonitor()
    m2.observe(commit_index=0, mechanism="llm",
               regressed_tests=["persist"], coverage_note="ok")
    m2.observe(commit_index=3, mechanism="llm",
               regressed_tests=["persist", "new_break"], coverage_note="ok")
    assert m2.total_regressions == 2             # pre-fix: 3


def test_rr21_34_persistent_deterministic_failures_dedupe():
    """RR21-34 (fails pre-fix): summary()'s deterministic leg summed
    RAW list lengths — a failure persisting across N deterministic
    replays counted N times (probe pre-fix: 5 replays of one test
    reported '5 pre-existing'), violating RR17-29's dedup law the
    total_regressions property already implements ('a failure
    PERSISTING across several steps is ONE regression — distinct
    tests, never step-instances'). Distinct tests across steps now
    union."""
    from capybase.drift import DriftMonitor
    m = DriftMonitor()
    for i in range(5):
        m.observe(commit_index=i, mechanism="deterministic",
                  regressed_tests=["test_foo"])
    s = m.summary()
    assert "(1 pre-existing under deterministic replays)" in s
    # a second DISTINCT failure joining later: two pre-existing
    m2 = DriftMonitor()
    for i in range(5):
        m2.observe(commit_index=i, mechanism="deterministic",
                   regressed_tests=["test_foo"])
    for i in range(5, 8):
        m2.observe(commit_index=i, mechanism="deterministic",
                   regressed_tests=["test_foo", "test_bar"])
    assert "(2 pre-existing under deterministic replays)" in m2.summary()
    # no deterministic regressions: the clean line unchanged
    m3 = DriftMonitor()
    m3.observe(commit_index=0, mechanism="deterministic",
               regressed_tests=[])
    assert "pre-existing" not in m3.summary()


def test_rr24_32_pre_existing_failures_do_not_count_as_drift_steps():
    """RR24-32 (fails pre-fix): drift_steps counted every history-
    blind is_drift report, while total_regressions subtracted
    pre-existing tests — an LLM step whose only failure already
    surfaced under a deterministic replay produced the contradictory
    summary '0 LLM-induced regression(s) across 1 step(s)'."""
    from capybase.drift import DriftMonitor

    # victim: the pre-existing failure persists under an LLM step
    m = DriftMonitor()
    m.observe(commit_index=0, mechanism="deterministic",
              regressed_tests=["test_db"])
    m.observe(commit_index=1, mechanism="llm",
              regressed_tests=["test_db"])
    assert m.total_regressions == 0
    assert m.drift_steps == []
    assert m.summary() == (
        "behavioral drift over the 2-commit window: "
        "0 LLM-induced regression(s) "
        "(1 pre-existing under deterministic replays) "
        "— no model-induced drift")

    # mixed step: the NEW failure keeps the step — counts agree
    m2 = DriftMonitor()
    m2.observe(commit_index=0, mechanism="deterministic",
               regressed_tests=["test_db"])
    m2.observe(commit_index=1, mechanism="llm",
               regressed_tests=["test_db", "test_new"])
    assert len(m2.drift_steps) == 1
    assert m2.total_regressions == 1
    assert m2.summary().endswith(
        "1 LLM-induced regression(s) across 1 step(s)")

    # control: pure LLM drift is untouched
    m3 = DriftMonitor()
    m3.observe(commit_index=0, mechanism="llm", regressed_tests=["t1"])
    assert len(m3.drift_steps) == 1
    assert m3.total_regressions == 1
