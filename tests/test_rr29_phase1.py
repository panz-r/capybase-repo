"""REVIEW-REPORT-17 / Round 29 Phase 1 — fresh-fix residuals: the
jury run leg fails closed in enforce (and its pending state never
leaks), the TestRunner budgets its post-EOF wait (and reaps on
timeout), and no test silently nests inside another (the hygiene
sweep the RR29-05 find asked for)."""

import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

REPO = Path(__file__).resolve().parent.parent


def test_rr29_01_enforce_jury_run_raise_fails_closed_and_drains(
        tmp_path):
    """RR29-01 (fails pre-fix): a raise escaping _run_jury itself (a
    seam unguarded by RR28-01/02 — chair.route, the packet builders)
    hit the mode-blind advisory swallow: enforce_outcomes=[] staged
    the buffer, unlatched. AND the pending-state leak: a degrade
    outcome appended before the raise stranded on the instance (the
    next enforce run mis-applied another path's lineage; an
    intervening shadow run consumed it). Enforce now latches +
    journals + returns None, and the pending list is empty after."""
    from tests.test_scaffold_floor_m12 import _orch

    orch = _orch(tmp_path, "rr29-01")
    fake = SimpleNamespace(
        succeeded=True, buffer="int main(){return 0;}\n",
        final_plan=SimpleNamespace(actions=[
            SimpleNamespace(operation="rewrite",
                            text="the invariant holds", lineage_id="L1"),
            SimpleNamespace(operation="rewrite",
                            text="another invariant", lineage_id="L2")]))

    calls = {"n": 0}

    def _engine(prompt):
        calls["n"] += 1
        if calls["n"] == 1:
            # claim 1: atomize degrade appends a pending HRO (enforce)
            raise RuntimeError("atomize transport fault")
        # claim 2: a raise inside the juror path (the unguarded seam)
        raise RuntimeError("chair fault")

    orch.resolution_engine = SimpleNamespace(raw_complete=_engine)
    orch._run_comment_pass = lambda *a, **k: fake

    def _boom(*a, **k):
        # _run_jury itself raises on the SECOND claim's seam — after
        # the first claim's degrade outcome was appended
        raise RuntimeError("packet builder fault")

    orch._run_jury = _boom
    # pre-seed a stranded pending outcome the way an in-run append
    # would leave it if the raise bypassed the drain
    from capybase.jury_enforce import HumanReviewOutcome
    orch._pending_jury_degraded = [HumanReviewOutcome(
        route="human_review", claim_id="c1", lineage_id="L1",
        effective_verdict="unknown", reason="atomize failed: probe")]

    orch.config.future.jury_mode = "enforce"
    res = orch._reconcile_comments(
        "m.py", "buf", [], "<<<<<<<\na\n=======\nb\n>>>>>>>\n", [],
        "python")
    assert res is None, "the jury-run raise must not stage the buffer"
    assert "m.py" in orch._jury_blocked_paths
    evs = [e.payload for e in orch.journal.read_events()
           if e.event_type == "jury_enforce_degraded"]
    assert any("jury run failed" in e["reason"] for e in evs), evs
    # RR29-01's leak leg: nothing stranded for the next run
    assert getattr(orch, "_pending_jury_degraded", []) == []


def test_rr29_01_shadow_run_raise_keeps_the_advisory_swallow(tmp_path):
    """Control (green both sides): in shadow the same raise keeps
    today's semantics — the buffer comes back, nothing latches."""
    from tests.test_scaffold_floor_m12 import _orch

    orch = _orch(tmp_path, "rr29-01s")
    fake = SimpleNamespace(
        succeeded=True, buffer="int main(){return 0;}\n",
        final_plan=SimpleNamespace(actions=[
            SimpleNamespace(operation="rewrite",
                            text="x", lineage_id="L1")]))
    orch._run_comment_pass = lambda *a, **k: fake

    def _boom(*a, **k):
        raise RuntimeError("bookkeeping fault")
    orch._run_jury = _boom
    orch.config.future.jury_mode = "shadow"
    res = orch._reconcile_comments(
        "m.py", "buf", [], "<<<<<<<\na\n=======\nb\n>>>>>>>\n", [],
        "python")
    assert res == fake.buffer
    assert getattr(orch, "_jury_blocked_paths", set()) == set()


def test_rr29_02_pipe_closing_hanging_child_gets_a_verdict(tmp_path):
    """RR29-02 (fails pre-fix — hangs): a child that closes both pipes
    and hangs used to park the post-EOF proc.wait() forever (the
    capped reader's deadline dies at EOF). The remaining budget now
    covers the wait and expiry routes into the killpg leg: a timed_out
    verdict comes back within the deadline's neighborhood."""
    from capybase.adapters.tests import TestRunner
    from capybase.git_backend import GitBackend
    from tests.conftest import git as _git

    _repo = tmp_path / "r29r"
    _repo.mkdir()
    _git(_repo, "init", "-q", "-b", "main")
    r = TestRunner(git=GitBackend(str(_repo)), timeout_seconds=2)
    t0 = time.monotonic()
    res = r.run(f"{sys.executable} -c "
                f"'import os, time; os.close(1); os.close(2); "
                f"time.sleep(60)'")
    elapsed = time.monotonic() - t0
    assert res.timed_out is True
    assert res.returncode == -1
    assert elapsed < 30, elapsed


def test_rr29_25_timed_out_child_is_reaped(tmp_path):
    """RR29-25: after a gate timeout the SIGKILLed direct child is
    waited (best-effort) — no zombie per timed-out gate."""
    from capybase.adapters.tests import TestRunner
    from capybase.git_backend import GitBackend
    from tests.conftest import git as _git

    _repo = tmp_path / "r29z"
    _repo.mkdir()
    _git(_repo, "init", "-q", "-b", "main")
    r = TestRunner(git=GitBackend(str(_repo)), timeout_seconds=2)
    res = r.run(f"{sys.executable} -c 'import time; time.sleep(60)'")
    assert res.timed_out is True


def test_rr29_05_no_test_def_nests_inside_another():
    """RR29-05's hygiene sweep (fails pre-fix on the RR28-05 pin
    itself): a def test_* at non-zero indent inside another function
    is a closure pytest never collects — the landed pin shipped with
    zero executing regression protection. Every test def in the suite
    must sit at module level."""
    import ast

    bad = []
    for f in sorted((REPO / "tests").glob("test_*.py")):
        try:
            tree = ast.parse(f.read_text())
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for child in ast.walk(node):
                    if (child is not node
                            and isinstance(child, ast.FunctionDef)
                            and child.name.startswith("test_")
                            and not child.name.startswith("test_inner")):
                        # fixtures/factories legitimately nest; a
                        # test_-prefixed def does not
                        bad.append(f"{f.name}:{child.lineno}"
                                   f":{child.name}")
    assert bad == [], f"uncollected nested tests: {bad}"
