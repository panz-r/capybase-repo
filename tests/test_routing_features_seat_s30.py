"""S30-74: THE ROUTING-FEATURES SEAT AT THE ACCEPT FUNNEL — M13-8's
deferred adoption: the post-candidate feature set journaled
PHASE-TAGGED (the mis-pair guard riding every event — the offline
learner cannot train across phases): projected_residual_count, the
residuals the accepted state carries (the count under THIS
candidate — normally 0 for a clean accept, positive when the
acceptance carried known residuals). The pre-candidate features
need the series context and arrive with that plumbing — pinned as
the event's honest scope: the phase tag is post_candidate, always.
Flag-gated; the flag read via config.FUTURE (the S30-72b lesson);
telemetry never blocks the write."""

from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path
from types import SimpleNamespace

from capybase.config import Config
from capybase.orchestrator import Orchestrator, StepResult


def _git(repo, *a):
    subprocess.run(["git", "-C", str(repo), *a], check=True,
                   capture_output=True)


def _orch(tmp_path, flag=True):
    # RR49-17: under the test's own tmp_path (the old mkdtemp leaked
    # one repo per test; idempotent for a second drive in one test)
    repo = tmp_path / "r"
    if not (repo / ".git").is_dir():
        repo.mkdir(parents=True)
        _git(repo, "init", "-q", "-b", "main")
        (repo / "k.txt").write_text("x\n")
        _git(repo, "add", "-A")
        _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
             "commit", "-qm", "b")
    cfg = Config()
    cfg.model.model = "fake"
    cfg.future.enable_routing_features = flag
    cfg.journal.store_snapshots = False
    return Orchestrator(cfg, repo=str(repo),
                        resolution_engine=None)


def _write(orch, residuals=None, escalated=False):
    result = StepResult(step_index=1)
    result.hard_failures = [
        SimpleNamespace(message=f"residual {i}")
        for i in range(residuals or 0)]
    result.escalated = escalated
    orch._write_and_stage("m.py", "x = 1\n", result)


def test_the_feature_is_journaled_phase_tagged(tmp_path):
    orch = _orch(tmp_path)
    _write(orch)
    evs = [e.payload for e in orch.journal.read_events()
           if e.event_type == "routing_features"]
    assert len(evs) == 1
    assert evs[0]["phase"] == "post_candidate"
    assert evs[0]["projected_residual_count"] == 0
    assert evs[0]["path"] == "m.py"


def test_residual_counts_ride_honestly(tmp_path):
    orch = _orch(tmp_path)
    _write(orch, residuals=3, escalated=True)
    evs = [e.payload for e in orch.journal.read_events()
           if e.event_type == "routing_features"]
    assert evs[0]["projected_residual_count"] == 3
    assert evs[0]["escalated"] is True


def test_the_flag_off_emits_nothing(tmp_path):
    orch = _orch(tmp_path, flag=False)
    _write(orch, residuals=2)
    evs = [e for e in orch.journal.read_events()
           if e.event_type == "routing_features"]
    assert evs == []
    # the flag read via config.FUTURE (the S30-72b lesson) and
    # defaults OFF
    assert Config().future.enable_routing_features is False


def test_the_phase_constant_is_the_registered_one():
    from capybase.routing_features import POST_CANDIDATE
    assert POST_CANDIDATE == "post_candidate"


def test_superseded_failures_never_read_as_live_residuals(tmp_path):
    """THE MISLEADING-FEATURE FIX: the floor recovery clears
    escalated/reason but NOT hard_failures — the recovered clean
    write would journal the superseded attempt's stale failure
    count as the accepted state's residuals. A non-escalated
    acceptance carries NO live residuals, by definition."""
    orch = _orch(tmp_path)
    result = StepResult(step_index=1)
    result.hard_failures = [
        SimpleNamespace(message="stale from the failed attempt")]
    result.escalated = False            # superseded — the recovery
    orch._write_and_stage("m.py", "x = 1\n", result)
    evs = [e.payload for e in orch.journal.read_events()
           if e.event_type == "routing_features"]
    assert evs[0]["projected_residual_count"] == 0
    assert evs[0]["escalated"] is False
