"""M13-20 (S30-71): THE TEN PERMANENT FIXTURES — the registered
regression suite for the whole M13 arc, driven through the session
driver: (1) unrelated escalation -> no backtrack; (2) environment
failure -> no backtrack; (3) proven interaction + existing
alternative -> rescue (the PAIRED-run hygiene rule); (4) proven
interaction + Git-clean origin -> explicit-replay rescue via
on-demand generation; (5) plausible interaction DISPROVED -> the
original; (6) all branches fail -> the exact original; (7) depth
> 5 -> no attempt; (8) backward counterexample guidance -> the
later failure eliminated (the violating alternative never runs);
(9) intervening speculative failure -> NO recursion; (10) the
barrier truncates the window. Plus the metrics laws (the closed
vocabulary; speculation_cost_per_rescue None when nothing
completed — never a fake 0)."""

from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

from capybase.attribution import (
    CHANGED,
    UNCHANGED,
    attribute_escalation,
    backtracking_eligible,
)
from capybase.backward_feed import (
    admit_candidate,
    derive_constraints,
    violated_constraints,
)
from capybase.choice_points import SeriesChoicePoint
from capybase.series_backtracking import (
    ORIGINAL_ESCALATION,
    RESCUED,
    BacktrackingMetrics,
    run_backtracking_session,
    run_paired,
)
from capybase.series_counterexample import (
    CounterexampleFabric,
    SeriesCounterexample,
)
from capybase.speculative import (
    BRANCH_PASSED,
    DEAD_END,
    FLOOR_REFUSED,
    NO_DISTINCT_ALTERNATIVE,
    SPECULATIVE_ESCALATION,
    SpeculativeOutcome,
)
from capybase.explicit_replay import ReplayOutcome
from capybase.series_plan import build_series_plan


def _git(repo, *a):
    return subprocess.run(["git", "-C", str(repo), *a], check=True,
                          capture_output=True, text=True)


def _series(tmp_path, prefix="m13-m20-", n=6, touch_a=(0, 5)):
    """An n-commit series where commits in `touch_a` share a.py
    (the dependent chain); the others are unrelated."""
    repo = Path(tempfile.mkdtemp(prefix=prefix, dir=str(tmp_path)))
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "seed", "--allow-empty")
    base = _git(repo, "rev-parse", "HEAD").stdout.strip()
    shas = {}
    for i in range(n):
        if i in touch_a:
            name, text = "a.py", f"def foo():\n    return {i}\n"
        else:
            name, text = f"z{i}.txt", "x\n"
        (repo / name).write_text(text)
        _git(repo, "add", "-A")
        _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
             "commit", "-qm", f"C{i}")
        shas[f"C{i}"] = _git(
            repo, "rev-parse", "HEAD").stdout.strip()
    return build_series_plan(repo, base, "HEAD"), shas


def _pt(item):
    return SeriesChoicePoint(
        replay_item=item, parent_tree_oid=f"p-{item[:6]}",
        accepted_identity="acc", accepted_tree_oid=f"t-{item[:6]}",
        acceptance_tier="VALID")


def _rec(plan, shas, origin, esc, counterfactual=None):
    return attribute_escalation(
        _pt(shas[origin]), plan, shas[esc],
        counterfactual=counterfactual)


def _branch(outcome, n_steps=2):
    return SpeculativeOutcome(
        outcome=outcome,
        steps=[ReplayOutcome(commit=f"c{i}",
                             realization="valid:x",
                             locally_valid=True)
               for i in range(n_steps)])


def test_fixture_1_unrelated_escalation_no_backtrack(tmp_path):
    plan, shas = _series(tmp_path, touch_a=(0, 5))
    esc = 5
    records = [_rec(plan, shas, "C1", "C5"),   # unrelated
               _rec(plan, shas, "C2", "C5")]   # unrelated
    ran = []
    r = run_backtracking_session(
        plan, esc, "RESOLUTION_EXHAUSTED", True, records,
        branch_runner=lambda *a: ran.append(1) or _branch(DEAD_END))
    assert r.outcome == ORIGINAL_ESCALATION
    assert r.metrics.backtracks_attempted == 0
    assert ran == []


def test_fixture_2_environment_failure_no_backtrack(tmp_path):
    plan, shas = _series(tmp_path, touch_a=(0, 5))
    ok, _ = backtracking_eligible("ENVIRONMENT", True)
    assert ok is False
    r = run_backtracking_session(
        plan, 5, "ENVIRONMENT", True,
        records=[_rec(plan, shas, "C1", "C5", CHANGED)],
        branch_runner=lambda *a: _branch(BRANCH_PASSED))
    assert r.outcome == ORIGINAL_ESCALATION
    assert r.metrics.backtracks_attempted == 0


def test_fixture_3_proven_interaction_existing_alternative_rescue(
        tmp_path):
    plan, shas = _series(tmp_path, touch_a=(0, 5))
    records = [_rec(plan, shas, "C1", "C5", CHANGED)]
    r = run_backtracking_session(
        plan, 5, "RESOLUTION_EXHAUSTED", True, records,
        alternatives_for=lambda sha: [("alt-B", "tree-B", 0.9)],
        branch_runner=lambda *a: _branch(BRANCH_PASSED, n_steps=5))
    assert r.outcome == RESCUED
    assert r.metrics.backtracks_attempted == 1
    assert r.metrics.backtracks_succeeded == 1
    assert r.metrics.commits_replayed == 5
    # THE PAIRED-RUN HYGIENE RULE: OFF escalates at Cj, ON gets
    # past Cj and completes the WHOLE series
    policy = object()

    def run_off(p):
        assert p is policy
        return 5, False, 0.0

    def run_on(p):
        assert p is policy
        return None, True, 3.0
    paired = run_paired(policy, run_on, run_off)
    assert paired["rescued"] is True
    assert paired["series_completed_after_backtracking"] == 1
    assert paired["speculation_cost"] == 3.0


def test_fixture_4_git_clean_origin_explicit_replay_rescue(tmp_path):
    plan, shas = _series(tmp_path, touch_a=(0, 5))
    records = [_rec(plan, shas, "C1", "C5", CHANGED)]
    r = run_backtracking_session(
        plan, 5, "RESOLUTION_EXHAUSTED", True, records,
        alternatives_for=lambda sha: [],      # git-clean origin
        generated_alternative=("gen-1", "tree-gen", 0.95),
        branch_runner=lambda *a: _branch(BRANCH_PASSED))
    assert r.outcome == RESCUED
    assert r.metrics.implicit_git_points_expanded == 1


def test_fixture_5_plausible_disproved_original(tmp_path):
    plan, shas = _series(tmp_path, touch_a=(0, 5))
    # the counterfactual UNCHANGED: examined, no interaction path
    records = [_rec(plan, shas, "C1", "C5", UNCHANGED)]
    r = run_backtracking_session(
        plan, 5, "RESOLUTION_EXHAUSTED", True, records,
        alternatives_for=lambda sha: [("alt-B", "tree-B", 0.9)],
        branch_runner=lambda *a: _branch(BRANCH_PASSED))
    assert r.outcome == ORIGINAL_ESCALATION
    assert r.metrics.backtracks_attempted == 0
    assert r.metrics.negative_interaction_findings == 1


def test_fixture_6_all_branches_fail_the_exact_original(tmp_path):
    plan, shas = _series(tmp_path, touch_a=(0, 5))
    records = [_rec(plan, shas, "C1", "C5", CHANGED)]
    r = run_backtracking_session(
        plan, 5, "RESOLUTION_EXHAUSTED", True, records,
        alternatives_for=lambda sha: [("a1", "t1", 0.9),
                                      ("a2", "t2", 0.9)],
        branch_runner=lambda *a: _branch(DEAD_END))
    assert r.outcome == ORIGINAL_ESCALATION
    assert r.metrics.backtracks_attempted == 2
    assert r.metrics.backtracks_succeeded == 0
    assert r.metrics.speculative_branches_failed_before_original_point == 2
    assert "exact original" in r.reason


def test_fixture_7_depth_six_no_attempt(tmp_path):
    plan, shas = _series(tmp_path, n=8, touch_a=(0, 7))
    records = [_rec(plan, shas, "C0", "C7", CHANGED)]
    ran = []
    r = run_backtracking_session(
        plan, 7, "RESOLUTION_EXHAUSTED", True, records,
        alternatives_for=lambda sha: [("a1", "t1", 0.9)],
        branch_runner=lambda *a: ran.append(1) or _branch(
            BRANCH_PASSED))
    assert r.outcome == ORIGINAL_ESCALATION
    assert ran == []                      # no attempt at depth 7
    assert r.metrics.backtracks_attempted == 0


def test_fixture_8_backward_counterexample_guidance(tmp_path):
    """The violating alternative NEVER RUNS (eliminated before
    replay); the maintaining alternative rescues."""
    plan, shas = _series(tmp_path, touch_a=(0, 5))
    fabric = CounterexampleFabric()
    from capybase.attribution import backward_dependency_path
    path = backward_dependency_path(plan, shas["C5"], shas["C0"])
    ce = fabric.record(SeriesCounterexample(
        originating_commit=shas["C5"], failure_family="residual",
        witness="w",
        dependency_path=[(l, e, list(ev)) for l, e, ev in path],
        implicated_symbols=["foo"]))
    constraints = derive_constraints(ce)
    ran = []
    alternatives = [("violating", "t-bad", 0.9),
                    ("maintaining", "t-good", 0.9)]

    def alternatives_for(sha):
        out = []
        for fp, tree, floor in alternatives:
            maintains = {"foo": fp == "maintaining"}
            violations = violated_constraints(constraints,
                                              maintains)
            if admit_candidate(True, violations).eliminated:
                continue          # eliminated BEFORE replay
            out.append((fp, tree, floor))
        return out
    r = run_backtracking_session(
        plan, 5, "RESOLUTION_EXHAUSTED", True,
        [_rec(plan, shas, "C0", "C5", CHANGED)],
        alternatives_for=alternatives_for,
        branch_runner=lambda *a: ran.append(a[1]) or _branch(
            BRANCH_PASSED))
    assert r.outcome == RESCUED
    assert ran == ["maintaining"]        # the violator never ran


def test_fixture_9_intervening_failure_no_recursion(tmp_path):
    plan, shas = _series(tmp_path, touch_a=(0, 5))
    calls = []

    def runner(origin_pos, fp, tree):
        calls.append(fp)
        return _branch(SPECULATIVE_ESCALATION)
    r = run_backtracking_session(
        plan, 5, "RESOLUTION_EXHAUSTED", True,
        [_rec(plan, shas, "C1", "C5", CHANGED)],
        alternatives_for=lambda sha: [("a1", "t1", 0.9),
                                      ("a2", "t2", 0.9)],
        branch_runner=runner)
    assert r.outcome == ORIGINAL_ESCALATION
    assert calls == ["a1", "a2"]         # alternatives, never a
    #                                      # nested origin search
    assert r.metrics.speculative_branches_failed_before_original_point == 2


def test_fixture_10_barrier_truncates_the_window(tmp_path):
    plan, shas = _series(tmp_path, touch_a=(0, 5))
    records = [_rec(plan, shas, "C1", "C5", CHANGED)]
    r = run_backtracking_session(
        plan, 5, "RESOLUTION_EXHAUSTED", True, records,
        barriers=[shas["C3"]],
        alternatives_for=lambda sha: [("a1", "t1", 0.9)],
        branch_runner=lambda *a: _branch(BRANCH_PASSED))
    assert r.outcome == ORIGINAL_ESCALATION
    assert r.metrics.backtrack_suppressed_barrier == 1
    assert r.metrics.backtracks_attempted == 0


def test_the_metrics_laws():
    m = BacktrackingMetrics()
    assert m.speculation_cost_per_rescue() is None   # never 0.0
    m.total_speculative_cost = 9.0
    m.series_completed_after_backtracking = 3
    assert m.speculation_cost_per_rescue() == 3.0
    # the closed STORED vocabulary is exactly the registered
    # fields; RR24-04 EVOLVED the export law — the derived ratio
    # (a method, invisible to fields()) now rides as_dict()
    # explicitly, because every telemetry sink serializing
    # as_dict() dropped the too-expensive detector otherwise
    d = m.as_dict()
    names = set(d) - {"speculation_cost_per_rescue"}
    assert "backtracks_attempted" in names
    assert len(names) == 17                  # stored vocabulary closed
    assert d["speculation_cost_per_rescue"] == 3.0   # derived rides
    assert len(d) == 18


def test_alternatives_without_a_runner_refuse_before_spending(
        tmp_path):
    """Loud and BEFORE any budget spends: a mid-loop
    NoneType-not-callable would have burned the budget first."""
    plan, shas = _series(tmp_path, touch_a=(0, 5))
    from capybase.lookahead import Budget
    b = Budget(64)
    try:
        run_backtracking_session(
            plan, 5, "RESOLUTION_EXHAUSTED", True,
            records=[_rec(plan, shas, "C1", "C5", CHANGED)],
            alternatives_for=lambda sha: [("a1", "t1", 0.9)],
            branch_runner=None, budget=b)
    except ValueError as e:
        assert "before spending" in str(e)
    else:
        raise AssertionError("a runner-less session was accepted")
    assert b.spent == 0                 # nothing burned


def test_the_session_records_every_executed_branch_rr_f37(tmp_path):
    """RR-F-37: the session-wide search history's contract — every
    executed branch RECORDS (the sibling loop run_speculative_search
    records; this loop never did, so a later session reconsidering
    the same origin re-ran the disproven alternative: budget burned
    on the already-refuted). No test passed ``history=`` before —
    which is exactly why the missing record survived."""
    from capybase.search_history import SeriesSearchHistory, branch_key

    plan, shas = _series(tmp_path, touch_a=(0, 5))
    records = [_rec(plan, shas, "C1", "C5", CHANGED)]
    hist = SeriesSearchHistory()
    ran = []
    common = dict(
        alternatives_for=lambda sha: [("alt-B", "tree-B", 0.9)],
        branch_runner=lambda *a: ran.append(1) or _branch(DEAD_END),
        history=hist,
    )
    # session 1: the branch runs and fails — the attempt must be
    # VISIBLE in the session-wide memory (pre-fix: hist stays empty)
    r1 = run_backtracking_session(
        plan, 5, "RESOLUTION_EXHAUSTED", True, records, **common)
    assert r1.outcome == ORIGINAL_ESCALATION
    assert r1.metrics.backtracks_attempted == 1
    assert len(ran) == 1
    key = branch_key(shas["C1"], "alt-B", 5, "")
    assert hist.seen(key)
    assert hist.attempts_for(shas["C1"])[0].outcome == DEAD_END
    # session 2 (the later failure reconsidering the same origin at
    # the same position): the disproven branch is SKIPPED — no
    # re-run, no budget spend, no phantom attempt (pre-fix: the
    # runner fired again)
    r2 = run_backtracking_session(
        plan, 5, "RESOLUTION_EXHAUSTED", True, records, **common)
    assert r2.outcome == ORIGINAL_ESCALATION
    assert r2.metrics.backtracks_attempted == 0
    assert len(ran) == 1
    assert len(hist.attempts_for(shas["C1"])) == 1   # no inflation
    # the RESCUED case records too (the adoption-visibility
    # doctrine): a passing branch ends the session AND leaves the
    # attempt visible — a later failure at a NEW position gets a NEW
    # key (not banned), but the prior attempt stays in the memory
    hist2 = SeriesSearchHistory()
    r3 = run_backtracking_session(
        plan, 5, "RESOLUTION_EXHAUSTED", True,
        [_rec(plan, shas, "C1", "C5", CHANGED)],
        alternatives_for=lambda sha: [("alt-A", "tree-A", 0.9)],
        branch_runner=lambda *a: _branch(BRANCH_PASSED),
        history=hist2)
    assert r3.outcome == RESCUED
    assert hist2.seen(branch_key(shas["C1"], "alt-A", 5, ""))
    assert not hist2.seen(branch_key(shas["C1"], "alt-A", 4, ""))


def test_rr5_30_rescue_metric_counts_rescued_sessions(tmp_path):
    """RR5-30 (fails pre-fix): the closed-vocabulary metric
    escalations_rescued_by_backtracking was defined but never
    incremented — telemetry permanently read 0 for rescued
    backtracking sessions. The RESCUED exit increments it; an
    ORIGINAL_ESCALATION exit keeps it at zero."""
    plan, shas = _series(tmp_path, touch_a=(0, 5))
    records = [_rec(plan, shas, "C1", "C5", CHANGED)]
    r = run_backtracking_session(
        plan, 5, "RESOLUTION_EXHAUSTED", True, records,
        alternatives_for=lambda sha: [("alt-B", "tree-B", 0.9)],
        branch_runner=lambda *a: _branch(BRANCH_PASSED, n_steps=5))
    assert r.outcome == RESCUED
    assert r.metrics.escalations_rescued_by_backtracking == 1
    # the never-rescued shape stays zero
    r2 = run_backtracking_session(
        plan, 5, "ENVIRONMENT", True,
        records=[_rec(plan, shas, "C1", "C5", CHANGED)],
        branch_runner=lambda *a: _branch(BRANCH_PASSED))
    assert r2.outcome == ORIGINAL_ESCALATION
    assert r2.metrics.escalations_rescued_by_backtracking == 0


def test_rr15_23_later_escalation_is_a_rescue():
    """RR15-23 (fails pre-fix): run_paired required on_at is None —
    ON passing Cj and escalating strictly later (off_at=2, on_at=4)
    read as rescued=False, a false negative against the function's
    own documented hygiene law ("OFF escalates at Cj while ON gets
    past Cj -> rescued"). Past Cj = completing the series OR
    escalating later than OFF; series_completed stays the stronger,
    reserved meaning (rescued AND on_done)."""
    from capybase.series_backtracking import run_paired
    # victim: the later-escalation rescue
    r = run_paired(object(), lambda p: (4, False, 3.0),
                   lambda p: (2, False, 1.0))
    assert r["rescued"] is True
    assert r["series_completed_after_backtracking"] == 0
    # control: full completion keeps the stronger flag
    r2 = run_paired(object(), lambda p: (None, True, 5.0),
                    lambda p: (2, False, 1.0))
    assert r2["rescued"] is True
    assert r2["series_completed_after_backtracking"] == 1
    # controls: same-escalation and no-escalation stay unrescued
    assert run_paired(object(), lambda p: (2, False, 3.0),
                      lambda p: (2, False, 1.0))["rescued"] is False
    assert run_paired(object(), lambda p: (None, True, 3.0),
                      lambda p: (None, True, 1.0))["rescued"] is False


def test_rr19_04_deduped_alternatives_report_what_happened(tmp_path):
    """RR19-04 (fails pre-fix): every candidate dedup-skipped by
    the search history still exited with 'every branch failed' —
    a pass that RAN NOTHING reported executed-and-refuted branches
    (metrics.backtracks_attempted == 0 contradicting the reason).
    The reason now names the actual terminal class; the
    genuinely-all-failed verdict keeps its exact wording."""
    from capybase.search_history import SeriesSearchHistory

    plan, shas = _series(tmp_path, touch_a=(0, 5))
    records = [_rec(plan, shas, "C1", "C5", CHANGED)]
    alts = [("a1", "t1", 0.9), ("a2", "t2", 0.9)]
    ran = []
    hist = SeriesSearchHistory()
    # pre-seed the history: every alternative already evaluated
    first = run_backtracking_session(
        plan, 5, "RESOLUTION_EXHAUSTED", True, records,
        alternatives_for=lambda sha: alts,
        branch_runner=lambda *a: ran.append(1) or _branch(DEAD_END),
        history=hist)
    assert "exact original" in first.reason      # control: real fails
    r = run_backtracking_session(
        plan, 5, "RESOLUTION_EXHAUSTED", True, records,
        alternatives_for=lambda sha: alts,
        branch_runner=lambda *a: ran.append(1) or _branch(DEAD_END),
        history=hist)
    assert r.metrics.backtracks_attempted == 0
    assert "previously evaluated" in r.reason
    assert "failed" not in r.reason
    # the empty-alts class names itself too
    r2 = run_backtracking_session(
        plan, 5, "RESOLUTION_EXHAUSTED", True, records,
        alternatives_for=lambda sha: [])
    assert "no candidate alternatives" in r2.reason


def test_rr24_04_the_derived_ratio_rides_the_export():
    """RR24-04, leg 1 (fails pre-fix): as_dict() iterated
    fields(self) — a METHOD is invisible to it, so every telemetry
    sink serializing metrics.as_dict() dropped
    speculation_cost_per_rescue, the too-expensive detector the
    vocabulary exists to feed. The derived ratio now rides the
    export, None when nothing completed (the honest-None law).
    LEG 2 REJECTED — the report's semantics were backwards:
    series_completed_after_backtracking is the RESERVED series-level
    verdict run_paired sets when ON finishes the WHOLE series (its
    own comment: 'the stronger, reserved meaning'); a branch passing
    Cj is escalations_rescued_by_backtracking, and incrementing
    completion at rescue time would conflate the two and corrupt
    the paired-run telemetry RR15-23 pins."""
    from capybase.series_backtracking import BacktrackingMetrics

    m = BacktrackingMetrics(
        total_speculative_cost=4.0,
        series_completed_after_backtracking=1,
        escalations_rescued_by_backtracking=1)
    d = m.as_dict()
    assert d["speculation_cost_per_rescue"] == 4.0   # pre-fix: absent
    # the field vocabulary rides unchanged alongside it
    assert d["total_speculative_cost"] == 4.0
    assert d["series_completed_after_backtracking"] == 1
    assert len(d) == len(BacktrackingMetrics.__dataclass_fields__) + 1
    # the honest-None law: a rescue WITHOUT series completion
    # exports None, never a fake 0.0 (and the method agrees)
    r = BacktrackingMetrics(
        total_speculative_cost=2.0,
        escalations_rescued_by_backtracking=1)
    assert r.as_dict()["speculation_cost_per_rescue"] is None
    assert r.speculation_cost_per_rescue() is None


def test_rr24_05_a_self_recording_runner_never_kills_the_session(
        tmp_path):
    """RR24-05 (fails pre-fix): the RR-F-37 record was unconditional
    on the theory that 'the loop-top seen check guarantees record's
    raise-on-seen-key never fires' — but a branch runner may record
    ITS OWN attempt mid-flight through the PUBLIC observe_failure
    seat (the exact scenario RR20-40 fixed in the sibling
    run_speculative_search loop); on return, the unconditional
    record raised the never-twice ValueError and killed the WHOLE
    backtracking session (probe pre-fix through the real session:
    'attempt (...) already recorded'), converting a recoverable
    speculative failure into a fatal abort with no SessionReport.
    The record is now seen-gated, mirroring the sibling loop."""
    from capybase.attribution import CHANGED
    from capybase.search_history import (FailureSignature,
                                         SeriesSearchHistory,
                                         branch_key)

    plan, shas = _series(tmp_path)
    records = [_rec(plan, shas, "C1", "C5", CHANGED)]
    sig = FailureSignature(family="f", root_diagnostic="d",
                           implicated=(), causal_cluster="c",
                           residual_obligation="o")
    hist = SeriesSearchHistory()

    def self_recording_runner(pos, fp, tree):
        k = branch_key(shas["C1"], fp, 5, "")
        hist.observe_failure(shas["C1"], fp, 5, "", sig, sig,
                             "branch_failed")
        return _branch("branch_failed", n_steps=0)

    r = run_backtracking_session(          # pre-fix: ValueError
        plan, 5, "RESOLUTION_EXHAUSTED", True, records,
        alternatives_for=lambda sha: [("fp1", "tree1", 0.9)],
        branch_runner=self_recording_runner, history=hist)
    assert r.outcome == ORIGINAL_ESCALATION
    assert r.metrics.backtracks_attempted == 1
    assert r.metrics.total_speculative_cost == 1.0
    # the attempt is recorded EXACTLY once (the runner's own record
    # stands; the loop's gate declines the duplicate)
    assert len(hist.attempts_for(shas["C1"])) == 1

    # the control: a plain runner (no self-recording) still records
    hist2 = SeriesSearchHistory()
    r2 = run_backtracking_session(
        plan, 5, "RESOLUTION_EXHAUSTED", True, records,
        alternatives_for=lambda sha: [("fp1", "tree1", 0.9)],
        branch_runner=lambda *a: _branch("branch_failed", n_steps=0),
        history=hist2)
    assert r2.outcome == ORIGINAL_ESCALATION
    assert len(hist2.attempts_for(shas["C1"])) == 1


def test_rr24_08_structured_fingerprints_hash_stably():
    """RR24-08 (fails pre-fix): branch_key carried its components
    RAW — the alternatives seam passes whatever a choice point or
    attribution record produced, and a structured fingerprint (a
    dict of tree metadata) crashed seen() with 'unhashable type:
    dict' straight out of the search loop (probe pre-fix: the
    TypeError at the first seen()). Every component normalizes to a
    hash-stable primitive: str() for the string fields (a dict's
    repr is deterministic, so equal-value structures collide as the
    SAME visited state — the dedup works), int() for the position
    (a '3' string coerces; a None position is a broken caller and
    refuses loudly). Normal string keys are byte-identical to the
    historical tuple."""
    from capybase.search_history import (SeriesSearchHistory,
                                         branch_key)

    hist = SeriesSearchHistory()
    k = branch_key("sha1", {"tree": "tree1", "depth": 2}, 3, "")
    assert hist.seen(k) is False          # pre-fix: TypeError
    hist.record(k, "sha1", "branch_failed")
    # an equal-VALUE structure is the SAME visited state
    assert hist.seen(
        branch_key("sha1", {"tree": "tree1", "depth": 2}, 3, ""))
    # a different structure is a new key
    assert not hist.seen(
        branch_key("sha1", {"tree": "OTHER"}, 3, ""))
    # position coercion + normal-key byte identity
    assert branch_key("s", "f", "3", "") == branch_key("s", "f", 3, "")
    assert branch_key("s", "f", 3, "c") == ("s", "f", 3, "c")
    # a None position is a broken caller — loud, never a phantom key
    with __import__("pytest").raises(TypeError):
        branch_key("s", "f", None, "")


def test_rr26_27_none_evidence_rides_and_vocabularies_normalize():
    """RR26-27 (fails pre-fix on the None-evidence and both vocabulary
    legs): (A) a lightweight/inferred dependency edge may carry
    evidence=None — list(None) crashed the whole attribution pass with
    TypeError; the None edge now rides as an empty evidence tuple. The
    render also guards the EMPTY path before path[0] (unreachable
    through attribute_escalation itself — the item-equality arm
    returns earlier — but the public backward_dependency_path(plan, x,
    x) yields [] and the old ternary considered emptiness one clause
    too late). (B) the closed vocabularies normalize: the eligibility
    table's rows are UPPER constants (a telemetry-cased
    'resolution_exhausted' read 'unrecognized' and failed closed), and
    a counterfactual's casing is not a typo — 'CHANGED'/' changed '
    parse; a GENUINE typo still refuses (the check stands)."""
    from types import SimpleNamespace as NS
    from capybase.attribution import (
        NO_KNOWN, PLAUSIBLE_INTERACTION, PROVEN_INTERACTION,
        attribute_escalation, backtracking_eligible,
    )

    class Edge:
        kind = "DEPENDENT"
        evidence = None

    plan = NS(commits=[NS(sha="b")], dependencies={("a", "b"): Edge()})
    point = NS(replay_item="b", key=lambda: ("b",))

    # Leg A: the None-evidence edge attributes instead of crashing
    # (pre-fix: TypeError 'NoneType' object is not iterable)
    rec = attribute_escalation(point, plan=plan, escalation_item="a")
    assert rec.level == PLAUSIBLE_INTERACTION
    assert "dependency path a -> b" in rec.evidence[-1]

    # Leg B: casing is not a typo — both vocabularies normalize
    assert backtracking_eligible("resolution_exhausted", True) == \
        (True, "eligible")
    assert backtracking_eligible(" budget ", True)[1].startswith(
        "a hard budget failure")
    assert attribute_escalation(
        point, counterfactual="CHANGED").level == PROVEN_INTERACTION
    assert attribute_escalation(
        point, counterfactual=" Unchanged ").level == NO_KNOWN
    # the checks still stand: genuine typos refuse, unknowns fail closed
    import pytest
    with pytest.raises(ValueError, match="unrecognized counterfactual"):
        attribute_escalation(point, counterfactual="chnged")
    assert backtracking_eligible("klingon", True)[0] is False
