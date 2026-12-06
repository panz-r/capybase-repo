"""Leave a gate's verdict on an orchestrator, as the suite stage leaves its
own: the helper of the tests that read what stands after a rung declined."""
from __future__ import annotations

from capybase.test_execution import TestExecutionMixin, _SuiteRun
from capybase.unit_outcomes import StepResult


def gate_said(orch, line: str) -> None:
    """One failing line, written through the real writer. A test lets one
    gate speak, lets a re-gate speak again, and reads back what stands."""
    record = _SuiteRun(outcome="fail", passed=False, returncode=1,
                       duration_s=0.0, sha=None, failing=[line], tail="",
                       delta=None, errors=[line],
                       reason="suite gate failed: " + line, verdict_text=line)
    TestExecutionMixin._suite_stage_apply(
        orch, StepResult(step_index=1), "true", record)
