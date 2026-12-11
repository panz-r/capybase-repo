"""Tests for semantic post-merge accept reports (#4).

Two layers:
- :func:`build_accept_report` (pure): composes per-unit obligations/validation/
  classification with the step-level test verdict into a markdown "why we
  accepted" summary.
- The orchestrator wiring: a clean step writes ``final/accept-report.md`` with
  a section per accepted unit; an escalation step writes nothing.

The report reuses #3's obligations (preserved edits), #2's classification band,
and the verification result (markers/syntax) — it composes, never recomputes.
"""

from __future__ import annotations

import json

from capybase.accept_report import build_accept_report
from capybase.classifier import ConflictClassification
from capybase.conflict_model import (
    CandidateResolution,
    ConflictSide,
    ConflictUnit,
    VerificationResult,
)
from capybase.orchestrator import UnitOutcome


def _unit(base="a = 1", current="a = 1\nb = 2", replayed="a = 1\nc = 3") -> ConflictUnit:
    return ConflictUnit(
        session_id="s", step_index=1, path="cfg.py", language="python",
        conflict_type="UU", unit_id="u", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=base),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=current),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=replayed),
        original_worktree_text=base, marker_span=(0, 0),
    )


def _cand(resolved: str, *, prompt_version="resolve_text_block.v5",
          model_name="fake") -> CandidateResolution:
    return CandidateResolution(
        candidate_id="u:c", unit_id="u", model_name=model_name,
        prompt_version=prompt_version, resolved_text=resolved,
    )


def _outcome(unit, cand, *, validation=None, classification=None) -> UnitOutcome:
    o = UnitOutcome(unit=unit)
    o.accepted = cand
    o.validation = validation
    o.classification = classification
    return o


# ---------------------------------------------------------------------------
# build_accept_report (pure)
# ---------------------------------------------------------------------------


def test_report_lists_preserved_obligations_and_test_verdict():
    """The report names each side's preserved edits and the test verdict."""
    unit = _unit()
    cand = _cand("a = 1\nb = 2\nc = 3")
    validation = VerificationResult(
        candidate_id="u:c", unit_id="u", passed=True,
        features={"markers_remaining": 0, "syntax_passed": True},
    )
    report = build_accept_report([_outcome(unit, cand, validation=validation)],
                                 tests_passed=True, test_verdict="3 passed")
    assert "cfg.py" in report
    assert "preserved CURRENT" in report and "b = 2" in report
    assert "preserved REPLAYED" in report and "c = 3" in report
    assert "no conflict markers" in report
    assert "syntax passed" in report
    assert "tests: passed" in report and "3 passed" in report


def test_report_includes_classification_band_when_present():
    """The classification band (#2) appears when routing ran."""
    unit = _unit()
    cand = _cand("a = 1\nb = 2\nc = 3", prompt_version="resolve_text_block.v5")
    cls = ConflictClassification(
        difficulty="simple", band="trivial",
        reasons=["disjoint edits"], features={},
    )
    report = build_accept_report([_outcome(unit, cand, classification=cls)],
                                 tests_passed=None)
    assert "difficulty: trivial" in report


def test_report_omits_classification_when_absent():
    """A non-LLM accept (structural/etc.) has no classification → no band line."""
    unit = _unit()
    cand = _cand("a = 1\nb = 2\nc = 3", prompt_version="structural.insertion_union")
    report = build_accept_report([_outcome(unit, cand)], tests_passed=None)
    assert "difficulty:" not in report
    # But the via-label records the deterministic path.
    assert "deterministic (insertion_union)" in report


def test_report_empty_when_no_accepted_units():
    """An escalation step (no accepts) yields an empty report body."""
    unit = _unit()
    o = UnitOutcome(unit=unit)  # accepted is None
    assert build_accept_report([o], tests_passed=False) == ""


def test_report_test_verdict_none_means_skipped():
    report = build_accept_report(
        [_outcome(_unit(), _cand("a = 1\nb = 2\nc = 3"))],
        tests_passed=None,
    )
    assert "tests: skipped" in report


def test_report_marks_failed_syntax_and_tests():
    """A failed syntax check and failed tests are surfaced, not hidden."""
    unit = _unit()
    cand = _cand("a = 1\nb = 2\nc = 3")
    validation = VerificationResult(
        candidate_id="u:c", unit_id="u", passed=False,
        features={"markers_remaining": 0, "syntax_passed": False},
    )
    report = build_accept_report([_outcome(unit, cand, validation=validation)],
                                 tests_passed=False, test_verdict="1 failed")
    assert "syntax failed" in report
    assert "tests: FAILED" in report


# ---------------------------------------------------------------------------
# Orchestrator wiring: the report file is written on a clean step
# ---------------------------------------------------------------------------


def test_clean_step_writes_accept_report_file(conflicted_repo):
    """A rebase that resolves cleanly writes final/accept-report.md naming the
    resolved unit and the test verdict."""
    from capybase.config import Config
    from capybase.orchestrator import Orchestrator
    from capybase.resolution_engine import ResolutionEngine

    repo = conflicted_repo["repo"]
    cfg = Config()
    cfg.model.model = "fake"
    cfg.tests.required = False
    cfg.tests.pre_continue = "true"  # always passes
    cfg.tests.final = "true"
    payload = json.dumps({"resolved_text": "    return 'hi' + 'howdy'"})
    engine = ResolutionEngine(cfg.model, client=__import__(
        "tests.test_orchestrator", fromlist=["CyclingClient"]).CyclingClient([payload]))
    orch = Orchestrator(cfg, repo=str(repo), resolution_engine=engine,
                        out=lambda *_a, **_k: None)
    result = orch.run()
    assert not result.escalated, result.reason
    report = orch.paths.final / "accept-report.md"
    assert report.exists(), "no accept-report.md written on a clean step"
    text = report.read_text()
    assert "app.py" in text  # the resolved unit
    assert "tests:" in text


def test_escalation_does_not_write_accept_report(conflicted_repo):
    """A step that escalates (no accepted candidate) writes no report section."""
    from capybase.config import Config
    from capybase.orchestrator import Orchestrator
    from capybase.resolution_engine import ResolutionEngine

    repo = conflicted_repo["repo"]
    cfg = Config()
    cfg.model.model = "fake"
    cfg.tests.required = False
    cfg.tests.pre_continue = "true"
    cfg.tests.final = "true"
    # Disable the deterministic resolvers (structural + source portfolio) so the
    # bad LLM output actually forces escalation. Without this, the source
    # portfolio's current_only candidate (valid Python) resolves the conflict
    # before the LLM is called, and the step doesn't escalate.
    cfg.future.enable_source_portfolio = False
    # A client that returns leaked markers → forces escalation.
    bad = json.dumps({"resolved_text": "    x\n<<<<<<< still\n"})
    engine = ResolutionEngine(cfg.model, client=__import__(
        "tests.test_orchestrator", fromlist=["CyclingClient"]).CyclingClient([bad]))
    orch = Orchestrator(cfg, repo=str(repo), resolution_engine=engine,
                        out=lambda *_a, **_k: None)
    orch.run()
    report = orch.paths.final / "accept-report.md"
    # No accepted unit → no accept report written (the escalation review bundle
    # is a separate file).
    assert not report.exists()


def test_rr18_55_dropped_obligations_never_render_preserved():
    """RR18-55 (fails pre-fix): the preserved filter compared
    summary substrings against dropped messages across mismatched
    formats ('added b = 2' vs 'CURRENT added: b = 2'; the changed
    trio vs one 'old -> new' message) — NO summary line ever
    matched, and the report claimed every dropped obligation as
    preserved (probe pre-fix: b = 2, the changed trio, and c = 3
    ALL listed preserved while obligations_satisfied flagged all
    three)."""
    unit = _unit(base="a = 1\nx = 0",
                 current="a = 9\nx = 0\nb = 2",
                 replayed="a = 1\nx = 0\nc = 3")
    cand = _cand("a = 1\nx = 0")     # drops b = 2, reverts a, drops c = 3
    report = build_accept_report([_outcome(unit, cand)],
                                 tests_passed=True, test_verdict="ok")
    pres = [ln for ln in report.splitlines() if "preserved" in ln]
    assert pres == ["- preserved CURRENT: (none — flagged)",
                    "- preserved REPLAYED: (none — flagged)"], pres
    # a genuinely preserved candidate still names its lines
    report2 = build_accept_report(
        [_outcome(_unit(), _cand("a = 1\nb = 2\nc = 3"))],
        tests_passed=True, test_verdict="ok")
    pres2 = [ln for ln in report2.splitlines() if "preserved" in ln]
    assert any("added b = 2" in ln for ln in pres2)
    assert any("added c = 3" in ln for ln in pres2)


def test_rr24_73_arrow_bearing_and_cross_side_drops_report_honestly():
    """RR24-73 (fails pre-fix on both legs): the drop filter's
    greedy regex swallowed a ' -> ' INSIDE the new side (a return
    annotation) so the from-key never matched and a DROPPED change
    reported as preserved; and the from-only key was shared across
    sides, so REPLAYED reverting 'val = 0 -> val = 2' erased
    CURRENT's genuinely-preserved 'val = 0 -> val = 1' (both sides
    read '(none — flagged)'). Exact-match, side-scoped, from-AND-to
    keyed — both producers render the same _trunc'd texts."""
    from types import SimpleNamespace
    from capybase.accept_report import _obligation_lines

    def unit(b, c, r):
        return SimpleNamespace(
            id="u1", path="a.py", kind="marker", language="python",
            base=SimpleNamespace(text=b),
            current=SimpleNamespace(text=c),
            replayed=SimpleNamespace(text=r),
            refined_sides=None, structural_metadata={})

    # leg 1: the dropped change's NEW side contains ' -> '
    lines = _obligation_lines(
        unit("a = 1\ndef compute(x):\n    return x\n",
             "a = 1\ndef compute(x) -> int:\n    return x\n",
             "a = 1\ndef compute(x):\n    return x + 1\n"),
        SimpleNamespace(resolved_text=
                        "a = 1\ndef compute(x):\n    return x + 1\n"))
    assert lines[0] == "- preserved CURRENT: (none — flagged)"
    assert "return x + 1" in lines[1]

    # leg 2: REPLAYED's drop must not erase CURRENT's preservation
    lines2 = _obligation_lines(
        unit("def f():\n    val = 0\ndef g():\n    val = 0\n",
             "def f():\n    val = 1\ndef g():\n    val = 0\n",
             "def f():\n    val = 0\ndef g():\n    val = 2\n"),
        SimpleNamespace(resolved_text=
                        "def f():\n    val = 1\ndef g():\n    val = 0\n"))
    assert "val = 1" in lines2[0]          # CURRENT's change preserved
    assert lines2[1] == "- preserved REPLAYED: (none — flagged)"


def test_accept_report_section_survives_a_surrogate_in_the_body(tmp_path):
    """(fails pre-fix): the accept report was the one artifact writer
    still on strict UTF-8 — the pipeline's front door decodes every
    side and path with surrogateescape, so a name or line that is not
    UTF-8 travels as text with lone surrogates, and the strict encode
    raised inside the write; the advisory caught it and the step's
    whole section never landed in the acceptance audit. The section
    now writes through surrogateescape (the module's own debug-bundle
    law), and the append read-back tolerates the bytes the first
    section wrote."""
    from types import SimpleNamespace

    from capybase.reporting import ReportingMixin
    from capybase.unit_outcomes import StepResult

    events: list = []
    fake = SimpleNamespace(
        config=SimpleNamespace(journal=SimpleNamespace(
            write_accept_reports=True)),
        journal=SimpleNamespace(
            emit=lambda et, payload, **kw: events.append(et)),
        _last_test_verdict="ok",
        _class_prior=lambda: {},
        session_id="s", step=1,
        log=SimpleNamespace(debug=lambda *a, **k: None),
        paths=SimpleNamespace(final=tmp_path / "final",
                              repo_root=tmp_path),
    )
    (tmp_path / "final").mkdir()
    unit = ConflictUnit(
        session_id="s", step_index=1, path="cfg\udcff.py",
        language="python", conflict_type="UU", unit_id="u",
        unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text="a = 1"),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE",
                             text="a = 1\nb = 2"),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE",
                              text="a = 1\nc = 3"),
        original_worktree_text="a = 1", marker_span=(0, 0),
    )
    result = StepResult(step_index=1,
                        outcomes=[_outcome(unit, _cand("a = 1\nb = 2\nc = 3"))],
                        tests_passed=True)
    ReportingMixin._write_accept_report(fake, result)
    report = tmp_path / "final" / "accept-report.md"
    assert "acceptance_report_degraded" not in events, events
    assert report.exists(), "no section written for the surrogate body"
    back = report.read_text(encoding="utf-8", errors="surrogateescape")
    assert "cfg\udcff.py" in back
    # a second step appends: the read-back must tolerate the bytes
    # the first section wrote, or the next section vanishes the same
    # way
    result2 = StepResult(
        step_index=2,
        outcomes=[_outcome(_unit(), _cand("x = 1"))],
        tests_passed=True)
    ReportingMixin._write_accept_report(fake, result2)
    back2 = report.read_text(encoding="utf-8", errors="surrogateescape")
    assert "## step 1" in back2 and "## step 2" in back2


def test_report_marks_syntax_never_run_when_features_carry_no_syntax():
    """A fast-verify accept's features carry no syntax record at all —
    the three-way syntax arm rendered NOTHING for it, while the marker
    oracle's arm renders a NOT RUN line for the same absence. Acceptance
    itself reads missing syntax evidence as reduced trust; the report
    now says so instead of staying silent."""
    unit = _unit()
    cand = _cand("a = 1\nb = 2\nc = 3")
    validation = VerificationResult(
        candidate_id="u:c", unit_id="u", passed=True,
        features={"markers_remaining": 0},
    )
    report = build_accept_report([_outcome(unit, cand, validation=validation)],
                                 tests_passed=True, test_verdict="ok")
    assert "syntax NOT RUN" in report
    assert "syntax passed" not in report
    assert "syntax NOT CHECKED" not in report
    # the explicit unknown outcome keeps its own, different line
    validation_unknown = VerificationResult(
        candidate_id="u:c", unit_id="u", passed=True,
        features={"syntax_outcome": "unknown"},
    )
    report2 = build_accept_report(
        [_outcome(unit, cand, validation=validation_unknown)],
        tests_passed=True, test_verdict="ok")
    assert "syntax NOT CHECKED" in report2
    assert "syntax NOT RUN" not in report2
