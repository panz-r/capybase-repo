"""Pins for seats worked in this batch: each red on the tree before its
fix, green after it. Synthetic code only."""

from __future__ import annotations

from pathlib import Path

from capybase.config import Config
from capybase.orchestrator import Orchestrator, StepResult
from capybase.test_execution import SUITE_FAILED

from tests.conftest import git


def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / "r"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "a.txt").write_text("one\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "base")
    return repo


def _orch(repo: Path, *, suite: str) -> Orchestrator:
    cfg = Config()
    cfg.model.model = "fake"
    cfg.journal.store_snapshots = False
    cfg.tests.required = False            # the permissive posture
    cfg.tests.pre_continue = ""           # no build command configured
    cfg.tests.final = "true"
    cfg.tests.suite = suite
    cfg.tests.suite_timeout_seconds = 60
    return Orchestrator(cfg, repo=str(repo), resolution_engine=None)


def test_a_regate_with_no_build_command_keeps_the_suite_s_reason(tmp_path):
    """The build stage of a re-gate runs no command and writes no verdict;
    the gate's read must not take the previous gate's suite False for the
    build's. The second gate of the same bytes through the same StepResult
    answers with the suite's reason, so the reopen rungs that enter on it
    still fire."""
    repo = _repo(tmp_path)
    orch = _orch(repo, suite="printf 'not ok 1 - a_test\\n'; exit 1")
    result = StepResult(step_index=1)
    assert orch._run_tests("pre_continue", result) is False
    assert orch._last_gate_reason.startswith(SUITE_FAILED)
    assert orch._run_tests("pre_continue", result) is False
    assert orch._last_gate_reason.startswith(SUITE_FAILED), (
        orch._last_gate_reason)
