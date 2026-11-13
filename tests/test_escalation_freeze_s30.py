"""S30-76: THE RECOVERY LOOP'S ENTRY MOVE — the M13-12 freeze at
the orchestrator's terminal escalation: the FIRST non-backtracked
escalation captures the OriginalEscalationSnapshot (HEAD/tree/
index fingerprints — plumbing reads, the index hashed as a file,
nothing written into the repo; todo position; verdict; root
diagnostics; failure state), immutable and journaled with its
self-verification, stored on the session for the recovery stages.
Captured ONCE (the first escalation is the pause point); never
blocks the escalation handling; flag-gated via config.FUTURE."""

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
    cfg.future.enable_escalation_snapshot = flag
    cfg.journal.store_snapshots = False
    return Orchestrator(cfg, repo=str(repo),
                        resolution_engine=None)


def _result(reason="could not resolve m.py:1:2"):
    r = StepResult(step_index=1)
    r.escalated = True
    r.reason = reason
    return r


def test_the_first_escalation_freezes_and_journals(tmp_path):
    orch = _orch(tmp_path)
    orch._freeze_escalation_snapshot(_result())
    snap = getattr(orch, "_original_escalation_snapshot", None)
    assert snap is not None
    assert snap.verify() is True                # immutable, self-
    #                                           # verifying
    assert snap.verdict == "ESCALATE"
    assert snap.todo_position == orch.step
    assert snap.failure_state == "could not resolve m.py:1:2"
    evs = [e.payload for e in orch.journal.read_events()
           if e.event_type == "original_escalation_snapshot"]
    assert len(evs) == 1
    assert evs[0]["verified"] is True
    assert evs[0]["head"] == snap.head_fingerprint[:16]


def test_the_freeze_holds_after_later_escalations(tmp_path):
    """Captured ONCE: the first escalation is the pause point — a
    later re-escalation rides the SAME freeze (one event, one
    snapshot)."""
    orch = _orch(tmp_path)
    orch._freeze_escalation_snapshot(_result("first failure"))
    orch.step = 7
    orch._freeze_escalation_snapshot(_result("a later failure"))
    snap = orch._original_escalation_snapshot
    assert snap.failure_state == "first failure"   # the FIRST
    assert snap.todo_position != 7                 # not re-captured
    evs = [e for e in orch.journal.read_events()
           if e.event_type == "original_escalation_snapshot"]
    assert len(evs) == 1


def test_non_escalated_and_flag_off_freeze_nothing(tmp_path):
    orch = _orch(tmp_path)
    clean = StepResult(step_index=1)
    orch._freeze_escalation_snapshot(clean)
    assert getattr(orch, "_original_escalation_snapshot",
                   None) is None
    orch2 = _orch(tmp_path, flag=False)
    orch2._freeze_escalation_snapshot(_result())
    assert getattr(orch2, "_original_escalation_snapshot",
                   None) is None
    assert Config().future.enable_escalation_snapshot is False


def test_a_freeze_failure_never_blocks_the_escalation(tmp_path):
    """THE NEVER-BLOCKS LAW: even a repo whose HEAD cannot resolve
    (the capture raising) leaves the method quietly — the
    escalation handling proceeds."""
    orch = _orch(tmp_path)
    orch.git = SimpleNamespace(
        repo="/definitely/not/a/repo", head_oid=lambda: "x" * 40)
    orch._freeze_escalation_snapshot(_result())
    assert getattr(orch, "_original_escalation_snapshot",
                   None) is None


def test_the_run_loop_calls_the_freeze():
    """The wiring: the escalation tail in run() invokes the freeze
    before the success/interactive handling."""
    import inspect
    src = inspect.getsource(Orchestrator)
    tail = src[src.index("self._freeze_escalation_snapshot"):
               src.index("self._freeze_escalation_snapshot") + 200]
    assert "self._freeze_escalation_snapshot(result)" in tail


def test_rr17_30_side_headers_count_lines_by_splitlines():
    """RR17-30 (fails pre-fix): the side header's line count used
    count("\\n")+1 — an EMPTY side (a deletion) advertised '(1 lines)'
    and a single newline-terminated line advertised '(2 lines)',
    misleading the operator (and any model prompt consumer) about
    the side's content size. The house line model is splitlines."""
    from types import SimpleNamespace as NS
    from capybase.escalation import _annotated_side_header

    unit = NS(
        current=NS(text=""),
        replayed=NS(text="return False\n"),
        base=NS(text="a\nb\nc\n"),
        structural_metadata={
            "merge_direction": {"replayed": "deleted"},
            "provenance": {}})
    assert _annotated_side_header(unit, "Replayed", "replayed") == \
        "### Replayed — DELETED this block (1 lines)"  # pre-fix: 2
    assert _annotated_side_header(unit, "Current", "current") == \
        "### Current (0 lines)"                        # pre-fix: 1
    assert _annotated_side_header(unit, "Base", "base") == \
        "### Base (3 lines)"                           # pre-fix: 4
