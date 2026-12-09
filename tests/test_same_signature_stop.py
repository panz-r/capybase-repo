"""S28-140 — same-signature repetition stop in the whole-file repair loop.

When the whole-file validation fails with the IDENTICAL hard-failure
signature across N consecutive repair rounds AND a model-drawn candidate
is inside that window, the loop is producing zero new information
(nlohmann-json-0038: three candidates rejected with the same "stray '@'"
at ~the same line). The stop ends the repair loop early — the exhaustion
endgame (wholesale floor, F1 arms, drift rescue) claims the file instead
of the remaining budget's model calls. A deterministic-only repeated
window does NOT stop: the model re-resolve it precedes hasn't run yet.
"""

from __future__ import annotations

from tests.test_orchestrator import (  # noqa: F401 — helper reuse
    FakeConsensusEngine,
    _cand,
    _self_consistency_config,
)


class _CountingEngine(FakeConsensusEngine):
    """Re-serves the same candidate(s) every draw and counts the draws."""

    def __init__(self, candidates):
        super().__init__(candidates)
        self.draws = 0

    def propose_with_consensus(self, unit, context, *, failures=None,
                               prev_candidate=None, n_samples=None,
                               attempt=0):
        self.draws += 1
        return super().propose_with_consensus(
            unit, context, failures=failures,
            prev_candidate=prev_candidate, n_samples=n_samples, attempt=attempt)


_BROKEN = "    return 'hi'("  # passes per-unit, breaks the whole file


def _events(orch):
    return [(e.event_type, e.payload) for e in orch.journal.read_events()]


def _orchestrator(repo, engine):
    from capybase.orchestrator import Orchestrator

    _cfg = _self_consistency_config(repo)
    _cfg.policy.max_retries_per_unit = 3
    return Orchestrator(
        _cfg, repo=str(repo), resolution_engine=engine,
        out=lambda *_a, **_k: None,
    )


def test_stop_ends_loop_after_repeated_signature(conflicted_repo):
    repo = conflicted_repo["repo"]
    engine = _CountingEngine([_cand(_BROKEN, cid="broken")])
    orch = _orchestrator(repo, engine)
    result = orch.run()
    events = _events(orch)
    stops = [p for e, p in events if e == "same_signature_stop"]
    assert stops, "the repeated signature must stop the repair loop"
    assert stops[0]["model_in_window"] is True
    # Initial resolution + ONE repair round — the remaining budget's
    # draws are conserved (the thrash was proven, not re-run).
    assert engine.draws == 2
    # The endgame claims the file: not escalated (a whole-file arm lands).
    assert not result.escalated, result.reason





def test_rr_f08_build_failure_interlude_neither_stops_nor_skips(
        conflicted_repo):
    """RR-F-08: the Phase-2 build-failure interlude. Round 0: verify_file
    PASSES, the build check FAILS (merge-relevant) → repair. Round 1:
    verify passes again. Bug A: the old code appended verify's EMPTY
    frozenset signature on every round — [∅, ∅] read as 'identical
    signature twice' and same_signature_stop broke the loop BEFORE the
    pass-accept path (a repaired file thrown into the exhaustion
    endgame). Bug B: _p2_build_checked stayed True, so the repaired
    buffer was ACCEPTED without re-running the build that failed. The
    pin: no stop fires, the build re-runs (2 calls), the run lands."""
    repo = conflicted_repo["repo"]
    good = "def greet():\n    return 'merged'\n"
    engine = _CountingEngine([_cand(good, cid="good")])
    orch = _orchestrator(repo, engine)
    build_calls = {"n": 0}

    def _fake_raw(cmd, *args, **kwargs):
        if cmd == "P2BUILD":
            build_calls["n"] += 1
            if build_calls["n"] == 1:
                return False, "app.c:5:5: error: use of undeclared thing"
            return True, ""
        return True, ""  # every other raw-test caller: pass-through

    orch._resolve_per_file_build = lambda path: "P2BUILD"
    orch._run_raw_test = _fake_raw
    result = orch.run()
    events = _events(orch)
    assert not [1 for e, _ in events if e == "same_signature_stop"], (
        "two PASSING verifies must not read as a repeated failure signature")
    assert build_calls["n"] == 2, (
        "the repaired buffer must RE-RUN the Phase-2 build "
        f"(ran {build_calls['n']} times)")
    assert not result.escalated, result.reason


def test_an_inconclusive_build_leaves_the_passed_merge_alone(conflicted_repo):
    """The once-per-loop build fails with NO error line (a kill, a signal,
    a bare driver exit): not a merge defect and nothing to feed the repair
    loop. The branch fell through with the PASSING verify still in hand,
    walked past every door guarded by `not passed`, and reached the repair
    with an empty failure list — which declined, and whose side fallback
    then replaced every unit whose text differed from the file's current
    side, on a file the gate had just passed. The branch leaves the loop
    as its two siblings do; the pre-continue gate still reports the
    build."""
    repo = conflicted_repo["repo"]
    good = "def greet():\n    return 'merged'\n"
    engine = _CountingEngine([_cand(good, cid="good")])
    orch = _orchestrator(repo, engine)

    def _fake_raw(cmd, *args, **kwargs):
        if cmd == "P2BUILD":
            return False, "make: *** [Makefile:10: all] Terminated"
        return True, ""

    orch._resolve_per_file_build = lambda path: "P2BUILD"
    orch._run_raw_test = _fake_raw
    orch.run()
    events = _events(orch)
    assert [p for e, p in events if e == "phase2_build_inconclusive"]
    assert not [1 for e, _p in events if e == "repair_side_fallback"]
    assert (repo / "app.py").read_text() == good
