"""A test gate that did not finish is not a failed test (2026-11-25).

The session's build gate has a fixed budget. A tree whose rebuild needs
longer was killed there, and the step carried ``passed=False``; the
acceptance policy read that as the candidate having failed its tests and
stamped tier C, STOP, "test gate explicitly failed — the candidate breaks
the independent behavioral verification", on a resolution identical to the
human's. Nothing had failed: the gate had run out of time.

A gate killed at its budget is an oracle that could not run. It gives no
verdict, and the step is proposed for review under its true reason.
"""

from __future__ import annotations

import subprocess
from types import SimpleNamespace as NS
from unittest.mock import Mock

from capybase.acceptance import PROPOSE_FOR_REVIEW, STOP, decide
from capybase.accept_report import _test_line
from capybase.acceptance_fabric_adapter import (
    adapt_acceptance,
    fabric_tier,
    shadow_parity,
)
from capybase.config import Config
from capybase.orchestrator import Orchestrator
from capybase.unit_outcomes import StepResult

TIMEOUT_REASON = ("test gate did not finish (timed out) — the step has "
                  "no test evidence")
FAILED_REASON = ("test gate explicitly failed — the candidate breaks the "
                 "independent behavioral verification")


def _outcome(prov="exact_history_reuse", unit="u1", **features):
    o = Mock()
    o.superseded = False
    o.accepted = Mock(provenance=prov, suspected_validator_error=False)
    o.validation = Mock(
        warnings=[],
        features={"syntax_passed": True, "markers_remaining": False,
                  **features})
    o.unit = Mock(unit_id=unit)
    return o


# ---------------------------------------------------------------------------
# the policy
# ---------------------------------------------------------------------------

def test_a_timed_out_gate_proposes_review_under_its_true_reason():
    d = decide([_outcome()], tests_passed=None, tests_timed_out=True)
    assert (d.tier, d.decision) == ("B", PROPOSE_FOR_REVIEW)
    assert d.reasons == [TIMEOUT_REASON]


def test_a_timed_out_gate_never_auto_applies_a_deterministic_resolution():
    """The same unit is auto-applied when no gate is configured: an absent
    gate is absence, a gate that could not finish is an unknown oracle."""
    assert decide([_outcome()], tests_passed=None).decision == "AUTO_APPLY"
    assert decide([_outcome()], tests_passed=None,
                  tests_timed_out=True).decision == PROPOSE_FOR_REVIEW


def test_a_timed_out_gate_holds_a_model_assisted_resolution_at_review():
    d = decide([_outcome("llm")], tests_passed=None, tests_timed_out=True)
    assert (d.tier, d.decision) == ("B", PROPOSE_FOR_REVIEW)
    assert d.reasons[0] == TIMEOUT_REASON


def test_a_timed_out_gate_adds_the_unknown_oracles_to_its_reason():
    d = decide([_outcome(syntax_outcome="unknown")], tests_passed=None,
               tests_timed_out=True)
    assert (d.tier, d.decision) == ("B", PROPOSE_FOR_REVIEW)
    assert d.reasons == [TIMEOUT_REASON,
                         "unknown oracle(s) — compile evidence missing for: u1"]


def test_a_real_failure_still_stops():
    d = decide([_outcome()], tests_passed=False)
    assert (d.tier, d.decision) == ("C", STOP)
    assert d.reasons == [FAILED_REASON]


def test_a_defect_on_an_accepted_unit_outranks_the_timeout():
    d = decide([_outcome(dropped_obligation=True)], tests_passed=None,
               tests_timed_out=True)
    assert (d.tier, d.decision) == ("C", STOP)


# ---------------------------------------------------------------------------
# the fabric re-derives the same tier, so the parity gate agrees
# ---------------------------------------------------------------------------

def test_the_fabric_rederives_the_same_tier_and_parity_agrees():
    ref = "candidate:s1:step1"
    outcomes = [_outcome()]
    policy = decide(outcomes, None, tests_timed_out=True)
    fab, unit_ev = adapt_acceptance(
        outcomes, step=1, candidate_ref=ref, tests_passed=None,
        tests_timed_out=True)
    assert fabric_tier(fab, [e.unit_id for e in unit_ev], ref) == (
        "B", PROPOSE_FOR_REVIEW)
    assert shadow_parity(policy, fab, [e.unit_id for e in unit_ev], ref) == (
        True, [])
    # control: the same unit without the timeout re-derives A
    fab2, unit_ev2 = adapt_acceptance(
        outcomes, step=1, candidate_ref=ref, tests_passed=None)
    assert fabric_tier(fab2, [e.unit_id for e in unit_ev2], ref)[0] == "A"


# ---------------------------------------------------------------------------
# the accept report
# ---------------------------------------------------------------------------

def test_the_accept_report_names_the_timeout():
    assert _test_line(None, "timed out", True) == "did not finish (timed out)"
    assert _test_line(False, "1 test failed") == "FAILED (1 test failed)"
    assert _test_line(True, "3 passed") == "passed (3 passed)"
    assert _test_line(None, None) == "skipped (no test gate)"


# ---------------------------------------------------------------------------
# the gate itself
# ---------------------------------------------------------------------------

def _git(repo, *args):
    subprocess.run(["git", "-C", str(repo), *args], check=True,
                   capture_output=True)


def test_the_gate_records_a_timeout_as_no_verdict(tmp_path, monkeypatch):
    monkeypatch.setenv("CAPYBASE_CAUSAL_VALIDATION", "0")
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    (repo / "note.txt").write_text("base\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "base")

    cfg = Config()
    cfg.model.model = "fake"
    cfg.tests.required = False
    cfg.tests.pre_continue = "true"
    cfg.tests.final = "true"
    orch = Orchestrator(cfg, repo=str(repo), resolution_engine=None)

    def _run(kind):
        timed_out = kind == "timeout"
        orch.tests = NS(run=lambda cmd, cwd=None: NS(
            passed=False, returncode=-1 if timed_out else 1,
            timed_out=timed_out, stdout="", stderr="",
            verdict=NS(kind=kind, summary=kind, diagnostics=[],
                       is_transient=timed_out)))
        result = StepResult(step_index=1)
        orch._run_tests("pre_continue", result)
        return result

    timed_out = _run("timeout")
    assert timed_out.tests_passed is None
    assert timed_out.tests_timed_out is True

    failed = _run("failed")
    assert failed.tests_passed is False
    assert failed.tests_timed_out is False
