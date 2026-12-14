"""Tests for the eval harness classifier (_classify_terminal_reason).

These tests prevent classification regressions like the SAFE_SKIP false-match
on 'per-unit gcc gate is skipped' (which classified a header-cap escalation
as a safe skip).
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path


_LOADED_HARNESS_MODULES: list = []


def _load_harness():
    """Load scripts/live_eval_realworld.py by path (once) and return it."""
    if _LOADED_HARNESS_MODULES:
        return _LOADED_HARNESS_MODULES[0]
    spec = importlib.util.spec_from_file_location(
        "live_eval_realworld",
        Path(__file__).resolve().parent.parent / "scripts" / "live_eval_realworld.py",
    )
    mod = importlib.util.module_from_spec(spec)
    sys.modules["live_eval_realworld"] = mod
    spec.loader.exec_module(mod)  # type: ignore[arg-type]
    _LOADED_HARNESS_MODULES.append(mod)
    return mod


def _load_classifier():
    """Import _classify_terminal_reason from scripts/live_eval_realworld.py.

    The script isn't a package module, so we load it by path."""
    return _load_harness()._classify_terminal_reason


_classify = _load_classifier()


def test_safe_skip_matches_no_conflict():
    assert _classify("skipped (no conflict): git rebase resolved cleanly") == "SAFE_SKIP"


def test_safe_skip_does_not_match_gate_skipped():
    """Regression: 'skipped' in reason matched 'per-unit gcc gate is skipped',
    misclassifying a header-cap escalation as SAFE_SKIP."""
    assert _classify(
        "header file CEGIS cap reached (0 retry budget for headers; "
        "per-unit gcc gate is skipped)"
    ) != "SAFE_SKIP"


def test_safe_stop_matches_resurrection():
    assert _classify("suspected silent resurrection of deleted content") == "SAFE_STOP"


def test_timeout_throughput_matches_case_timeout_many_regions():
    assert _classify("case timeout after 1200s (endless CEGIS retries)") == "TIMEOUT_CASE"


def test_model_empty_matches_could_not_resolve():
    assert _classify("could not resolve include/nlohmann/json.hpp:1:0 (no specific reason)") == "MODEL_EMPTY"


def test_oversized_matches_too_large():
    assert _classify("oversized prompt: 18347t > 8192t window") == "OVERSIZED"


def test_other_is_fallback():
    assert _classify("some unrecognized reason") == "OTHER"


# ---------------------------------------------------------------------------
# _verdict_chain — the GATE_UNAVAILABLE classification (sprint-17 WS1c)
# ---------------------------------------------------------------------------

def _load_verdict_chain():
    # S28-368: load through the SAME cached module as _load_harness — two
    # exec_module instances would carry independent module state (the
    # graduated _SHIP_GATE_READ pin must reach the chain).
    mod = _load_harness()
    return mod._verdict_chain, mod.CaseResult, mod.PASS_THRESHOLD


_verdict, _CR, _PT = _load_verdict_chain()


def _rec(**kw):
    base = dict(id="x", language="rust", dataset="d", escalated=False,
                marker_free=True, compiles=True, matches_oracle=0.99,
                elapsed=1.0, reason="", verdict="")
    base.update(kw)
    return _CR(**base)


def test_gate_unavailable_when_oracle_fails_same_gate():
    # sim 0.999 merge, gate rejected, oracle_builds=False (the oracle fails
    # the same gate) → sandbox artifact, not a resolver failure.
    r = _rec(escalated=True, matches_oracle=0.999, oracle_builds=False)
    assert _verdict(r) == "GATE_UNAVAILABLE"


def test_gate_rejection_with_clean_oracle_stands():
    # oracle_builds=True → the gate CAN distinguish — the rejection is real.
    # S28-368: these tests unit-test the oracle_builds door; pin the
    # graduated fresh-gate read off (its compiles+marker_free+sim
    # preconditions would convert these fixtures to PASS — a different
    # door's verdict).
    _load_harness()._SHIP_GATE_READ = False
    r = _rec(escalated=True, matches_oracle=0.999, oracle_builds=True)
    assert _verdict(r) == "ESCALATE"
    r = _rec(escalated=False, marker_free=True, compiles=False,
             matches_oracle=0.999, oracle_builds=True)
    assert _verdict(r) == "ORACLE_DIVERGENT"


def test_undecidable_probe_changes_nothing():
    # oracle_builds=None (probe didn't run / undecidable) → original verdict.
    _load_harness()._SHIP_GATE_READ = False  # S28-368: unit-testing the GU door
    r = _rec(escalated=True, matches_oracle=0.999, oracle_builds=None)
    assert _verdict(r) == "ESCALATE"


def test_gate_unavailable_requires_high_sim():
    # A divergent merge (sim < 0.95) never hides behind the classification.
    r = _rec(escalated=True, matches_oracle=0.70, oracle_builds=False)
    assert _verdict(r) == "ESCALATE"


def test_pass_never_overridden():
    r = _rec(matches_oracle=0.99, oracle_builds=False)
    assert _verdict(r) == "PASS"


def test_setup_failed_matches_infrastructure_failures():
    """s27-extend-27: git-lock/materializer setup failures are NOT resolver
    outcomes — clickhouse-0003 sat in the ESCALATE column for weeks on a
    git-lock write failure before this class existed."""
    assert _classify(
        "setup failed: RuntimeError: git ('add', '-A') failed: fatal: "
        "unable to write lock file"
    ) == "SETUP_FAILED"
    assert _classify(
        "setup failed: AttributeError: 'bool' object has no attribute 'stat'"
    ) == "SETUP_FAILED"


def test_setup_failed_not_matched_mid_reason():
    """Only the reason PREFIX counts — a resolver outcome that happens to
    mention 'setup' stays classified by its own class."""
    assert _classify("could not resolve after setup phase") != "SETUP_FAILED"


def test_harness_crashes_classify_setup_failed():
    """s27-72: 'orch raised: ...' / 'harness error: ...' are
    infrastructure, not resolver capability — SETUP_FAILED keeps them out
    of the real-conflict denominator (the clickhouse-0003 doctrine)."""
    from scripts.live_eval_realworld import _classify_terminal_reason
    assert _classify_terminal_reason(
        "orch raised: RuntimeError: disk full") == "SETUP_FAILED"
    assert _classify_terminal_reason(
        "harness error: TimeoutExpired") == "SETUP_FAILED"


# ---------------------------------------------------------------------------
# S28-137: the case-timeout watchdog must distinguish "engine accepted and
# completed; scoring builds blew the wall" from "endless CEGIS retries", and
# give a finished resolution a scoring grace before abandonment.
# ---------------------------------------------------------------------------

def _load_runner_module():
    import importlib.util
    import sys
    spec = importlib.util.spec_from_file_location(
        "live_eval_realworld_s28137",
        Path(__file__).resolve().parent.parent / "scripts" / "live_eval_realworld.py",
    )
    mod = importlib.util.module_from_spec(spec)
    sys.modules["live_eval_realworld_s28137"] = mod
    spec.loader.exec_module(mod)  # type: ignore[arg-type]
    return mod


def test_timeout_after_accept_classified_distinctly():
    """The engine-accepted timeout reason must NOT fall into TIMEOUT_CASE/
    TIMEOUT_CAPABILITY — a completed resolution is not a capability failure
    (duckdb-0062/0106 were scored ESCALATE/TIMEOUT_CAPABILITY despite the
    journals showing candidate_accepted + session_completed)."""
    classify = _load_classifier()
    assert classify(
        "case timeout after 1200s (engine accepted; post-resolution scoring "
        "exceeded the wall)") == "TIMEOUT_AFTER_ACCEPT"
    # The legacy reason keeps its classification.
    assert classify("case timeout after 1200s (endless CEGIS retries)") == \
        "TIMEOUT_CASE"


def _write_journal(path, event_types):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(
        f'{{"event_type": "{e}"}}' for e in event_types) + "\n")


def test_engine_session_completed_detects_accepted_session(tmp_path):
    mod = _load_runner_module()
    j = tmp_path / "flights" / "c1" / "sessA" / "journal.jsonl"
    _write_journal(j, ["session_started", "conflict_detected",
                       "candidate_accepted", "session_completed"])
    assert mod._engine_session_completed(tmp_path, "c1") is True


def test_engine_session_completed_false_when_resolution_incomplete(tmp_path):
    """A journal WITHOUT candidate_accepted means the engine is still mid-CEGIS
    — the watchdog must not grant the scoring grace (old behavior)."""
    mod = _load_runner_module()
    j = tmp_path / "flights" / "c1" / "sessA" / "journal.jsonl"
    _write_journal(j, ["session_started", "resolution_attempt",
                       "candidate_rejected"])
    assert mod._engine_session_completed(tmp_path, "c1") is False


def test_engine_session_completed_acceptance_alone_suffices(tmp_path):
    """The measured dominant shape (s137 validation, duckdb-0062): the
    candidate is accepted EARLY and the wall dies during the engine's own
    post-acceptance validation — session_completed has not landed yet.
    Acceptance alone must trigger the grace."""
    mod = _load_runner_module()
    j = tmp_path / "flights" / "c1" / "sessA" / "journal.jsonl"
    _write_journal(j, ["session_started", "candidate_accepted",
                       "tests_started"])
    assert mod._engine_session_completed(tmp_path, "c1") is True


def test_engine_session_completed_reads_live_journal(tmp_path):
    """At wall expiry the FLIGHT COPY does not exist yet (it lands after
    orch.run() returns — exactly the phase the wall dies in). The helper must
    also read the LIVE session journal under the temp repo
    (<repo>/.rebase-agent/sessions/<sid>/journal.jsonl)."""
    mod = _load_runner_module()
    assert mod._engine_session_completed(tmp_path, "c1") is False  # no flights
    live = tmp_path / "r" / ".rebase-agent" / "sessions" / "abc123" / "journal.jsonl"
    _write_journal(live, ["session_started", "conflict_detected",
                          "candidate_accepted"])
    # flights_dir present but empty + live_root holding an accepted session.
    assert mod._engine_session_completed(tmp_path, "c1", live_root=tmp_path) is True
    # A live journal without acceptance → still mid-CEGIS → False.
    import shutil
    shutil.move(str(live.parent.parent.parent), str(tmp_path / "r_done"))
    live2 = tmp_path / "r" / ".rebase-agent" / "sessions" / "def456" / "journal.jsonl"
    _write_journal(live2, ["session_started", "candidate_rejected"])
    assert mod._engine_session_completed(tmp_path, "c1", live_root=tmp_path) is False


def test_engine_session_completed_prefers_newest_journal(tmp_path):
    """--preserve-flights accumulates session dirs across retries; only the
    NEWEST session's outcome counts (an older accepted session must not
    vouch for a current run that is still looping)."""
    import os
    mod = _load_runner_module()
    old = tmp_path / "flights" / "c1" / "old"
    new = tmp_path / "flights" / "c1" / "new"
    _write_journal(old / "journal.jsonl",
                   ["candidate_accepted", "session_completed"])
    _write_journal(new / "journal.jsonl", ["session_started"])
    os.utime(old / "journal.jsonl", (1_000_000_000, 1_000_000_000))
    os.utime(new / "journal.jsonl", (2_000_000_000, 2_000_000_000))
    assert mod._engine_session_completed(tmp_path, "c1") is False
    # And the reverse ordering — newest completed → True.
    os.utime(new / "journal.jsonl", (500_000_000, 500_000_000))
    os.utime(old / "journal.jsonl", (2_000_000_000, 2_000_000_000))
    assert mod._engine_session_completed(tmp_path, "c1") is True


def test_engine_session_completed_handles_missing_or_corrupt(tmp_path):
    mod = _load_runner_module()
    assert mod._engine_session_completed(None, "c1") is False
    assert mod._engine_session_completed(tmp_path, "c1") is False  # no journals
    j = tmp_path / "flights" / "c1" / "s" / "journal.jsonl"
    j.parent.mkdir(parents=True)
    j.write_text("{not json at all\n")
    assert mod._engine_session_completed(tmp_path, "c1") is False


# ---------------------------------------------------------------------------
# S28-159: INFRA_LOST verdict-loss recovery
# ---------------------------------------------------------------------------

def _load_module():
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "live_eval_realworld_m",
        Path(__file__).resolve().parent.parent / "scripts" / "live_eval_realworld.py",
    )
    mod = importlib.util.module_from_spec(spec)
    sys.modules["live_eval_realworld_m"] = mod
    spec.loader.exec_module(mod)
    return mod


def test_infra_lost_recovers_setup_failure_with_content():
    """php-0089's shape: the run produced sim 0.9998 content, then the
    setup of a later phase died. INFRA_LOST, never a capability row."""
    mod = _load_module()
    r = mod.CaseResult(id="php-history-0089", language="cpp",
                       dataset="php", escalated=True,
                       matches_oracle=0.9998, verdict="ESCALATE",
                       reason="setup failed: git add rc=128")
    r.terminal_reason = "SETUP_FAILED"
    assert mod._recover_infra_lost(r) is True
    assert r.terminal_reason == "INFRA_LOST"
    assert r.verdict == "INFRA_LOST"


def test_infra_lost_ignores_low_content_and_other_classes():
    mod = _load_module()
    # low-sim content: nothing worth re-scoring, SETUP_FAILED stands
    r = mod.CaseResult(id="x", language="c", dataset="d", escalated=True,
                       matches_oracle=0.3, verdict="ESCALATE",
                       reason="setup failed: disk quota")
    r.terminal_reason = "SETUP_FAILED"
    assert mod._recover_infra_lost(r) is False
    assert r.terminal_reason == "SETUP_FAILED"
    # other terminal classes: untouched
    r2 = mod.CaseResult(id="y", language="c", dataset="d", escalated=False,
                        matches_oracle=0.99, verdict="PASS")
    r2.terminal_reason = ""
    assert mod._recover_infra_lost(r2) is False
    assert r2.terminal_reason == ""


# ---------------------------------------------------------------------------
# S28-140 part 1: oracle-calibrated validation (the harness-side gate)
# ---------------------------------------------------------------------------

def _wrapper(exempt, result):
    mod = _load_module()
    w = mod._OracleCalibratedVerification(
        object(), exempt, case_id="t")
    return w._calibrate(result)


def _fail_result(msg):
    from types import SimpleNamespace
    return SimpleNamespace(passed=False, hard_failures=[
        SimpleNamespace(validator="syntax", message=msg),
        SimpleNamespace(validator="syntax", message="error: other defect"),
    ], warnings=[])


def test_oracle_calibrated_downgrades_matching_failure():
    """The nlohmann-0038 shape: the oracle's own 'stray @' text cannot
    implicate the resolution — that hard failure downgrades to a warning
    while the unrelated one keeps the result failed."""
    from capybase.verification import VerificationWarning
    r = _wrapper(["error: stray '@' in program"],
                 _fail_result("error: stray '@' in program"))
    assert len(r.hard_failures) == 1
    assert "other defect" in r.hard_failures[0].message
    assert r.passed is False
    assert any(isinstance(w, VerificationWarning) and
               "[oracle-calibrated]" in w.message
               for w in r.warnings)


def test_oracle_calibrated_passes_when_only_oracle_defects_remain():
    from types import SimpleNamespace
    r = _wrapper(
        ["error: stray '@' in program"],
        SimpleNamespace(passed=False, hard_failures=[
            SimpleNamespace(validator="syntax",
                            message="/p/g.cpp:9:5: error: stray "
                                    "'@' in program"),
        ], warnings=[]))
    assert r.passed is True
    assert r.hard_failures == []
    assert len(r.warnings) == 1


def test_oracle_calibrated_untouched_without_match_or_exempt():
    mod = _load_module()
    # no matching text: result untouched (identity of fields)
    r = _wrapper(["error: totally different"], _fail_result("error: stray '@'"))
    assert len(r.hard_failures) == 2 and r.passed is False
    # empty exemption set: nothing to do
    w = mod._OracleCalibratedVerification(object(), [], case_id="t")
    rr = _fail_result("error: stray '@' in program")
    assert w._calibrate(rr) is rr


def test_oracle_exempt_errors_extraction():
    mod = _load_module()
    probe = {"toolchain_dead": False,
             "probes": {"oracle": {"rc": 1,
                                   "sig": ["error: stray '@' in program"]},
                        "current": {"rc": 1, "sig": ["error: other"]}}}
    assert mod._oracle_exempt_errors(probe) == ["error: stray '@' in program"]
    # toolchain-dead cases belong to the era class, not the exemption
    assert mod._oracle_exempt_errors(
        {**probe, "toolchain_dead": True}) == []
    # oracle passed / probe missing: no exemptions
    assert mod._oracle_exempt_errors(
        {"probes": {"oracle": {"rc": 0, "sig": []}}}) == []
    assert mod._oracle_exempt_errors(None) == []


# ---------------------------------------------------------------------------
# S28-161: UNVERIFIED — unchecked content never reads as the worst verdict
# ---------------------------------------------------------------------------

def _row(**kw):
    mod = _load_module()
    r = mod.CaseResult(id="t", language="c", dataset="d", **kw)
    return mod, r


def test_unverified_for_never_run_checks():
    """The s28-161 shape: sim 1.000 content whose marker/compile checks
    never ran (None) must be UNVERIFIED, not ORACLE_DIVERGENT."""
    mod, r = _row(escalated=False, marker_free=None, compiles=None,
                  matches_oracle=1.0)
    assert mod._verdict_chain(r) == "UNVERIFIED"


def test_checked_failures_still_diverge():
    """Checks that RAN and failed keep the honest ORACLE_DIVERGENT —
    the fix must not launder real failures."""
    mod, r = _row(escalated=False, marker_free=True, compiles=False,
                  matches_oracle=1.0)
    assert mod._verdict_chain(r) == "ORACLE_DIVERGENT"
    mod, r = _row(escalated=False, marker_free=False, compiles=True,
                  matches_oracle=1.0)
    assert mod._verdict_chain(r) == "ORACLE_DIVERGENT"


def test_pass_still_requires_both_checks():
    mod, r = _row(escalated=False, marker_free=True, compiles=True,
                  matches_oracle=0.999)
    assert mod._verdict_chain(r) == "PASS"


# ---------------------------------------------------------------------------
# S30-142: the summary fold PARTITIONS by verdict — the escalated flag
# must not double-count a row already in a verdict column (the 50-case
# trial's negative DIVERGE residuals: php printed ESC 2 when only one
# verdict-escalation existed, because a PASS row carried escalated=True
# from the S28-253 fresh-gate read and environmental rows keep the flag
# for the terminal-reason census).
# ---------------------------------------------------------------------------

def test_verdict_fold_partitions_by_verdict_not_flag():
    fold = _load_harness()._verdict_fold
    CR = _load_harness().CaseResult

    def _row(**kw):
        base = dict(id="x", dataset="php-history", language="c",
                    verdict="PASS", terminal_reason="", escalated=False)
        base.update(kw)
        fields = CR.__dataclass_fields__
        return CR(**{k: v for k, v in base.items() if k in fields})

    rows = [
        _row(id="p1"),                                   # plain PASS
        _row(id="p2", escalated=True),                   # S28-253 fresh-gate read
        _row(id="e1", verdict="ESCALATE", escalated=True),
        _row(id="g1", verdict="GATE_UNAVAILABLE", escalated=True),
        _row(id="u1", verdict="UNVERIFIED", escalated=True),
        _row(id="d1", verdict="ORACLE_DIVERGENT"),
        _row(id="w1", verdict="WORKING"),
        _row(id="n1", verdict="ERA_DEAD", escalated=True),
        _row(id="n2", verdict="TEST_FAILURE"),
        _row(id="n3", verdict="BUILD_FAILURE"),
    ]
    by_lang, by_ds = fold(rows)
    f = by_ds["php-history"]
    assert f == {"pass": 2, "work": 1, "near": 0, "esc": 1,
                 "gate": 1, "era": 1, "broken": 2, "other": 2}, f
    # the invariant the trial broke: columns always sum to the group size
    assert sum(f.values()) == len(rows)
    # the escalated FLAG still exists for the terminal-reason census —
    # it is just not a verdict column
    assert sum(1 for r in rows if r.escalated) == 5


def test_setup_failure_reason_names_enospc_resources(monkeypatch, tmp_path):
    """S30-143: ENOSPC must self-diagnose — the clickhouse class (an
    89k-file tree + git objects exhausting tmpfs INODES) read as a
    truncated git-add error naming neither resource. The row reason now
    carries the scratch fs's free bytes AND inodes plus the relocation
    lever; non-ENOSPC failures keep the historical shape."""
    h = _load_harness()
    monkeypatch.setenv("CAPYBASE_WORKTREE_DIR", str(tmp_path))
    r = h._setup_failure_reason(
        RuntimeError("git ('add', '-A') failed: error: could not lock "
                     "config file: No space left on device"))
    assert "ENOSPC" in r and "bytes free" in r and "inodes free" in r
    assert "CAPYBASE_WORKTREE_DIR" in r
    assert "setup failed: RuntimeError" in r
    # the historical shape for ordinary failures
    r2 = h._setup_failure_reason(RuntimeError("git ('add', '-A') failed: error: x"))
    assert r2.startswith("setup failed: RuntimeError:")
    assert "ENOSPC" not in r2


def test_timeout_after_accept_reads_unverified():
    """S30-153 (duckdb-0063): the engine ACCEPTED and the scoring builds
    blew the wall — the checks never ran, so the row must read UNVERIFIED
    (the S28-161 doctrine: unverified never reads as the worst verdict),
    not ESCALATE sim=0.0 in the capability denominator. The resolver is
    done; the row records the environment's scoring budget."""
    h = _load_harness()
    CR = h.CaseResult
    fields = CR.__dataclass_fields__
    base = dict(id="x", dataset="duckdb-history", language="cpp",
                verdict="", terminal_reason="TIMEOUT_AFTER_ACCEPT",
                escalated=True, marker_free=None, compiles=None)
    r = CR(**{k: v for k, v in base.items() if k in fields})
    r.matches_oracle = 0.0
    assert h._verdict_chain(r) == "UNVERIFIED"
    # a timeout row whose checks DID run keeps the historical chain
    r2 = CR(**{k: v for k, v in {**base, "marker_free": True,
                                 "compiles": True}.items() if k in fields})
    r2.matches_oracle = 0.5
    assert h._verdict_chain(r2) == "ESCALATE"


# ---------------------------------------------------------------------------
# S30-154a: the grace discriminator — what is the engine DOING after its
# last acceptance? duckdb-0063's grace bought 600 more seconds of a
# 61-call causal-repair spin on the false "deterministic scoring" premise.
# ---------------------------------------------------------------------------

def _write_journal_events(path, events):
    import json as _json
    path.write_text("\n".join(_json.dumps(e) for e in events) + "\n")


def test_post_accept_activity_distinguishes_repair_from_scoring(tmp_path):
    h = _load_harness()
    accept = {"event_type": "candidate_accepted", "payload": {}}
    build = {"event_type": "tests_finished", "payload": {}}
    model_cost = {"event_type": "cost_recorded",
                  "payload": {"mechanism": "model", "model_calls": 1}}
    rung = {"event_type": "causal_repair_model_rung",
            "payload": {"rung": 3, "accepted": True}}

    scoring = tmp_path / "scoring.jsonl"
    _write_journal_events(scoring, [accept, build, build])
    assert h._post_accept_activity([scoring]) == "scoring"

    repair_cost = tmp_path / "repair_cost.jsonl"
    _write_journal_events(repair_cost, [accept, build, model_cost])
    assert h._post_accept_activity([repair_cost]) == "repair"

    repair_rung = tmp_path / "repair_rung.jsonl"
    _write_journal_events(repair_rung, [accept, rung])
    assert h._post_accept_activity([repair_rung]) == "repair"

    # model activity BEFORE the last accept does not count (the accept
    # was the resolution's own model leg)
    early = tmp_path / "early.jsonl"
    _write_journal_events(early, [model_cost, accept, build])
    assert h._post_accept_activity([early]) == "scoring"

    # zero-cost records after the accept are deterministic telemetry
    zero = tmp_path / "zero.jsonl"
    _write_journal_events(zero, [accept,
                          {"event_type": "cost_recorded",
                           "payload": {"mechanism": "model",
                                       "model_calls": 0}}])
    assert h._post_accept_activity([zero]) == "scoring"


def test_terminal_reason_matches_both_post_accept_flavors():
    h = _load_harness()
    assert h._classify_terminal_reason(
        "case timeout after 1200s (engine accepted; post-resolution "
        "scoring exceeded the wall)", elapsed_s=1300, budget_s=1200
    ) == "TIMEOUT_AFTER_ACCEPT"
    assert h._classify_terminal_reason(
        "case timeout after 1200s (engine accepted; post-resolution "
        "REPAIR exceeded the wall — model activity after the last "
        "accept)", elapsed_s=1300, budget_s=1200
    ) == "TIMEOUT_AFTER_ACCEPT"


# ---------------------------------------------------------------------------
# S30-156b: the scoring-build freshness touch
# ---------------------------------------------------------------------------

def test_touch_session_written_path_set_and_freshness(tmp_path):
    """The touch covers the case's own paths plus every journaled
    file-write path (existence-filtered), and it freshens a file whose
    mtime was BACKDATED — the stale-newer-object inversion the runner
    build would otherwise score as a false pass (duckdb-0143: the
    session's failed pre-continue build left .o artifacts newer than
    the resolved buffer, so the scoring build short-circuited)."""
    import os
    from types import SimpleNamespace
    h = _load_harness()
    repo = tmp_path / "repo"
    (repo / "src").mkdir(parents=True)
    main = repo / "src" / "f.cpp"
    main.write_text("int a() { return 1; }\n")
    conflict = repo / "src" / "f.cpp.conflict"
    conflict.write_text("<<<<<<<\n")
    written = repo / "src" / "written.cpp"
    written.write_text("int b() { return 2; }\n")
    case = SimpleNamespace(path="src/f.cpp",
                           conflict_path="src/f.cpp.conflict")
    events = [
        SimpleNamespace(event_type="file_written",
                        payload={"path": "src/written.cpp"}),
        SimpleNamespace(event_type="file_removed",
                        payload={"path": "src/gone.cpp"}),  # not on disk
        SimpleNamespace(event_type="unrelated_event",
                        payload={"path": "src/elsewhere.cpp"}),
    ]
    old = 1_000_000_000  # below any stale-object watermark
    for f in (main, conflict, written):
        os.utime(f, (old, old))
    h._touch_session_written(repo, case, events)
    now = os.stat(main).st_mtime
    assert now > old  # the case's own path freshened
    assert os.stat(conflict).st_mtime > old
    assert os.stat(written).st_mtime > old  # the journaled write freshened
    # idempotence: a second pass over the same (missing-path-including)
    # set raises nothing and keeps freshening
    h._touch_session_written(repo, case, events)
    assert os.stat(main).st_mtime >= now


# ---------------------------------------------------------------------------
# S30-163b: the gate-the-resolver-faced doctrine implemented
# ---------------------------------------------------------------------------

def test_c_builds_targets_the_conflict_tu_for_template_datasets(tmp_path):
    from types import SimpleNamespace
    """redis-0032's fix: for datasets with a _C_BUILD_TARGETS entry the
    decisive harness build is the TARGETED per-file gate (the one the
    session's Phase-2 check ran), not the detected full-tree command."""
    h = _load_harness()
    repo = tmp_path / "r"
    repo.mkdir()
    (repo / "Makefile").write_text(
        "config.o: config.c\n\tcc -c -o config.o config.c\n")
    good = "int main(void) { return 0; }\n"
    (repo / "config.c").write_text(good)
    h._DETECTED_BUILD_CMD["redis-history-9999"] = "make -j4 FULL=1"
    h._C_BUILD_TIMED_OUT.discard("redis-history-9999")
    case = SimpleNamespace(id="redis-history-9999", dataset="redis-history",
                           path="config.c", language="c")
    # the TU compiles: True via the TARGETED gate (the full command would
    # also work here — the cmd capture below proves which ran)
    cmds = []
    real = h._run_shell_tree

    def _cap(cmd, **kw):
        cmds.append(cmd)
        return real(cmd, **kw)

    h._run_shell_tree = _cap
    try:
        assert h._c_builds(repo, case) is True
        assert cmds == ["make config.o"]  # targeted, not the full command
        assert "redis-history-9999" not in h._C_BUILD_FALLBACK  # a rule existed
        # a TU the compiler rejects: False on the same targeted gate
        # (drop the stale .o first — same-millisecond writes can read as
        # up-to-date to make on coarse-granularity filesystems)
        (repo / "config.o").unlink(missing_ok=True)
        (repo / "config.c").write_text("int main(void) { return oops; }\n")
        assert h._c_builds(repo, case) is False
    finally:
        h._run_shell_tree = real
        h._DETECTED_BUILD_CMD.pop("redis-history-9999", None)
        h._C_BUILD_FALLBACK.pop("redis-history-9999", None)


def test_c_builds_keeps_the_full_command_without_a_template(tmp_path):
    from types import SimpleNamespace
    """Template-less datasets keep the detected full-tree command — the
    narrowing is scoped to the datasets whose sessions ran targeted."""
    h = _load_harness()
    repo = tmp_path / "r"
    repo.mkdir()
    (repo / "Makefile").write_text("all:\n\ttrue\n")
    h._DETECTED_BUILD_CMD["duckdb-history-9999"] = "echo FULL_RAN"
    h._C_BUILD_TIMED_OUT.discard("duckdb-history-9999")
    case = SimpleNamespace(id="duckdb-history-9999", dataset="duckdb-history",
                           path="src/f.cpp", language="cpp")
    cmds = []
    real = h._run_shell_tree
    h._run_shell_tree = lambda cmd, **kw: (cmds.append(cmd), real(cmd, **kw))[1]
    try:
        h._c_builds(repo, case)
        assert cmds == ["echo FULL_RAN"]
    finally:
        h._run_shell_tree = real
        h._DETECTED_BUILD_CMD.pop("duckdb-history-9999", None)


def test_c_builds_falls_back_to_the_build_when_the_target_has_no_rule(tmp_path):
    from types import SimpleNamespace
    """sqlite-history-0005, 0006 and 0007, and nine redis-history cases:
    the conflict sat in a file the build never compiles as its own
    object (an extension compiled through a generated unit, a header).
    `make <stem>.lo` answered "No rule to make target", which read as a
    build whose errors all lay in sibling files: an excused pass for
    the shipped tree, the same for the pristine baseline, and
    ERA_DEAD "pristine_tree_does_not_build" for cases whose suite had
    passed. The session's own per-file probe reads that reply as not
    applicable; the gate the resolver faced is then the build the
    prepare step detected. No rule: that build is the gate."""
    h = _load_harness()
    repo = tmp_path / "r"
    (repo / "ext").mkdir(parents=True)
    (repo / "Makefile").write_text("all:\n\tcc -c -o part.o ext/part.c\n")
    (repo / "ext" / "part.c").write_text("int part(void) { return 0; }\n")
    h._DETECTED_BUILD_CMD["sqlite-history-9999"] = "make -j1"
    h._C_BUILD_TIMED_OUT.discard("sqlite-history-9999")
    case = SimpleNamespace(id="sqlite-history-9999", dataset="sqlite-history",
                           path="ext/part.c", language="c")
    cmds = []
    real = h._run_shell_tree
    h._run_shell_tree = lambda cmd, **kw: (cmds.append(cmd), real(cmd, **kw))[1]
    try:
        # the tree builds: the object target had no rule, the build judged
        assert h._c_builds(repo, case) is True
        assert cmds == ["make part.lo", "make -j1"]
        assert h._C_BUILD_FALLBACK.get(case.id) == "make part.lo"
        assert "sqlite-history-9999" not in h._C_BUILD_EXCUSE
        # the gate the pristine baseline goes through says the same
        assert h._text_gate(repo, case, "", None) == (True, "")
        # the conflict file does not compile: False on the build's
        # evidence, not an excused pass (drop the stale .o first)
        (repo / "part.o").unlink(missing_ok=True)
        (repo / "ext" / "part.c").write_text(
            "int part(void) { return oops; }\n")
        del cmds[:]
        assert h._c_builds(repo, case) is False
        assert cmds == ["make part.lo", "make -j1"]
    finally:
        h._run_shell_tree = real
        h._DETECTED_BUILD_CMD.pop("sqlite-history-9999", None)
        h._C_BUILD_EXCUSE.pop("sqlite-history-9999", None)
        h._C_BUILD_FALLBACK.pop("sqlite-history-9999", None)


def test_an_excused_build_s_lines_ride_its_record(tmp_path):
    from types import SimpleNamespace
    """redis-history-0033 beside sqlite-history-0005..0007: both rows
    carried `excused sibling_only`, a null target probe and a gate
    record of about a second or less, and not one error line — one was
    a compile failing in a sibling file, the other a target with no
    rule. The last failing build's lines ride an excused build's record
    too."""
    h = _load_harness()
    repo = tmp_path / "r"
    repo.mkdir()
    (repo / "Makefile").write_text(
        "all:\n\tcc -c -o part.o part.c\n\tcc -c -o other.o other.c\n")
    (repo / "part.c").write_text("int part(void) { return 0; }\n")
    (repo / "other.c").write_text("int other(void) { return oops; }\n")
    h._DETECTED_BUILD_CMD["duckdb-history-9998"] = "make -j1"
    h._C_BUILD_TIMED_OUT.discard("duckdb-history-9998")
    case = SimpleNamespace(id="duckdb-history-9998", dataset="duckdb-history",
                           path="part.c", language="c")
    try:
        assert h._c_builds(repo, case) is True
        assert h._C_BUILD_EXCUSE.get(case.id) == "sibling_only"
        record = {"site": "runner_c_build"}
        h._note_build_diag(record, case.id)
        assert "other.c" in record["diag"] and "oops" in record["diag"]
        # the stash is the last failing build's, kept across a passing
        # one; cleared, nothing is carried (the baseline site clears it)
        (repo / "other.c").write_text("int other(void) { return 0; }\n")
        assert h._c_builds(repo, case) is True
        h._LAST_C_BUILD_DIAG.pop(case.id, None)
        clean = {"site": "runner_c_build"}
        h._note_build_diag(clean, case.id)
        assert "diag" not in clean
    finally:
        h._DETECTED_BUILD_CMD.pop("duckdb-history-9998", None)
        h._C_BUILD_EXCUSE.pop("duckdb-history-9998", None)
        h._LAST_C_BUILD_DIAG.pop("duckdb-history-9998", None)


def test_a_failure_in_a_header_macro_under_the_conflict_file_is_not_excused(tmp_path):
    from types import SimpleNamespace
    """php-history-0028: the conflict file passed a pointer to a macro that
    dereferences a value. The compiler located the error in the header the
    macro is defined in, under the conflict file's own function; the scoring
    build read the location alone and excused the failure as a sibling's."""
    h = _load_harness()
    repo = tmp_path / "r"
    (repo / "lib").mkdir(parents=True)
    (repo / "Makefile").write_text("all:\n\tcc -c -o store.o src/store.c\n")
    (repo / "lib" / "defs.h").write_text(
        "struct item { int total; };\n"
        "#define COUNT_OF(p)   (p)->count\n")
    (repo / "src").mkdir()
    (repo / "src" / "store.c").write_text(
        '#include "../lib/defs.h"\n'
        "int load(struct item *it) { return COUNT_OF(it); }\n")
    h._DETECTED_BUILD_CMD["duckdb-history-9997"] = "make -j1"
    h._C_BUILD_TIMED_OUT.discard("duckdb-history-9997")
    case = SimpleNamespace(id="duckdb-history-9997", dataset="duckdb-history",
                           path="src/store.c", language="c")
    try:
        assert h._c_builds(repo, case) is False
        assert "duckdb-history-9997" not in h._C_BUILD_EXCUSE
        assert "defs.h" in h._LAST_C_BUILD_DIAG[case.id]
    finally:
        h._DETECTED_BUILD_CMD.pop("duckdb-history-9997", None)
        h._C_BUILD_EXCUSE.pop("duckdb-history-9997", None)
        h._LAST_C_BUILD_DIAG.pop("duckdb-history-9997", None)


def test_the_scoring_sites_attach_the_lines_of_an_excused_build():
    """A wiring pin. The runner's record takes the last failing build's
    lines when the build failed or was excused. The baseline's record
    takes its own gate's, the stash being cleared first so an earlier
    build's lines cannot stand in for them. A record judged by the build
    a target without a rule fell back to says so, and names the target."""
    from pathlib import Path
    src = (Path(__file__).resolve().parent.parent / "scripts"
           / "live_eval_realworld.py").read_text(encoding="utf-8")
    i = src.index("if c_builds_result is False or res.compiles_excused:")
    assert "_note_build_diag(_harness_builds[-1], case.id)" in src[i:i + 160]
    j = src.index('"pristine_baseline", _pristine_baseline')
    assert "_LAST_C_BUILD_DIAG.pop(case.id, None)" in src[j - 400:j]
    k = src.index("if res.baseline_build is False:", j)
    assert "_note_build_diag(_harness_builds[-1], case.id)" in src[k:k + 160]
    assert src.count('"target_without_rule"') == 1


def test_oracle_probe_decisive_gate_is_the_targeted_build(tmp_path):
    from types import SimpleNamespace
    """The probe's decisive gate is now _c_builds itself (narrowed); the
    old full-first/targeted-second inversion — a full-tree False
    returning before the targeted gate ran — is gone. One build call
    decides."""
    h = _load_harness()
    repo = tmp_path / "r"
    repo.mkdir()
    (repo / "config.c").write_text("int oracle(void);\n")
    case = SimpleNamespace(
        id="redis-history-9998", dataset="redis-history",
        path="config.c", language="c",
        expected_resolved="int oracle(void) { return 1; }\n")
    h._ORACLE_PROBE_CACHE.pop("redis-history-9998", None)
    calls = []
    real_c = h._c_builds
    real_run = h._run_shell_tree

    def _c(repo_, case_, timeout_s=300, **kw):
        calls.append("_c_builds")
        return real_c(repo_, case_, timeout_s=timeout_s, **kw)

    h._c_builds = _c
    # RR43-30 (RF-887): the tripwire fires on calls AFTER the first —
    # the old stub raised on the FIRST call, _c_builds swallowed it,
    # returned None, and the DECISIVE targeted build never ran while
    # `calls == ["_c_builds"]` still held (the test pinned "one build
    # attempt happened", not the targeted-build-only claim; a
    # reintroduced second build step inside _c_builds was swallowed
    # the same way). The first call delegates to the real one; any
    # second build step fails LOUDLY.
    shell_calls: list[int] = []

    def _shell(*a, **kw):
        shell_calls.append(1)
        if len(shell_calls) > 1:
            raise AssertionError("no second build step may run")
        return real_run(*a, **kw)

    h._run_shell_tree = _shell
    try:
        assert h._oracle_builds(repo, case, None) is True
        assert calls == ["_c_builds"]  # exactly one decisive build
        assert len(shell_calls) == 1   # and it RAN (not swallowed)
    finally:
        h._c_builds = real_c
        h._run_shell_tree = real_run
        h._ORACLE_PROBE_CACHE.pop("redis-history-9998", None)


def test_case_timeout_is_its_own_event():
    """S30-241: the single user-set case budget expiring is CASE_TIMEOUT
    — its own verdict and its own tracking status, never folded into
    ESCALATE's engine-gave-up story or confused with GATE_UNAVAILABLE's
    sandbox-could-not-decide story."""
    chain, CaseResult, _thr = _load_verdict_chain()
    row = CaseResult(
        id="t-0001", language="cpp", dataset="duckdb-history",
        escalated=True, conflict_region_count=2,
        reason="case timeout after 1200s (endless CEGIS retries)")
    assert chain(row) == "CASE_TIMEOUT"
    row2 = CaseResult(
        id="t-0002", language="cpp", dataset="duckdb-history",
        escalated=True, conflict_region_count=2,
        reason="case timeout after 1200s (engine accepted; "
               "post-resolution scoring exceeded the wall)")
    assert chain(row2) == "CASE_TIMEOUT"
    # the terminal classifier still carries the finer sub-shape
    clf = _load_classifier()
    assert clf(row2.reason) == "TIMEOUT_AFTER_ACCEPT"


def test_case_timeout_status_distinct_in_harvest_analysis():
    """The per-harvest tracking counts CASE_TIMEOUT separately from
    GATE_UNAVAILABLE and from the environmental classes."""
    import importlib.util
    from pathlib import Path
    spec = importlib.util.spec_from_file_location(
        "ha_s30241", Path(__file__).resolve().parents[1]
        / "scripts" / "harvest_analysis.py")
    ha = importlib.util.module_from_spec(spec)
    import sys
    sys.modules["ha_s30241"] = ha
    spec.loader.exec_module(ha)
    fn = ha.classify_resolution_distance
    ct = fn({"verdict": "CASE_TIMEOUT",
             "reason": "case timeout after 1200s"})
    gu = fn({"verdict": "GATE_UNAVAILABLE", "reason": "gate undecidable"})
    assert ct["status"] == "CASE_TIMEOUT"
    assert gu["status"] == "GATE_UNAVAILABLE"


def test_case_timeout_default_is_2300():
    """S30-241b: the single timeout level's default — raised 1200 -> 2300
    once builds became unbounded (a cold first build draws from the case
    budget; duckdb-class trees need the room)."""
    mod = _load_harness.__wrapped__() if hasattr(
        _load_harness, "__wrapped__") else None
    import importlib.util, sys
    from pathlib import Path
    spec = importlib.util.spec_from_file_location(
        "le_ct_default", Path(__file__).resolve().parents[1]
        / "scripts" / "live_eval_realworld.py")
    m = importlib.util.module_from_spec(spec)
    sys.modules["le_ct_default"] = m
    spec.loader.exec_module(m)
    import argparse
    ap = argparse.ArgumentParser()
    # re-parse the harness's own CLI surface: find the default it ships
    import re
    src = Path(spec.origin).read_text()
    mm = re.search(r'"--case-timeout", type=int, default=(\d+)', src)
    assert mm and int(mm.group(1)) == 2300




def test_a_run_refused_for_want_of_a_compile_command_is_a_setup_failure():
    """A C/C++ case whose tree this environment could not prepare names
    no compile command, and the run entry refuses it before its first
    model call. That is not a resolver outcome: it classifies with the
    infrastructure failures, so summaries never count it as capability
    (the verdict-less rows the harvest scripts already exclude)."""
    from scripts.live_eval_realworld import _classify_terminal_reason
    reason = ("no compile command for 2 C/C++ file(s) left unmerged "
              "(src/a.c, src/b.c): a C/C++ file is judged only by a "
              "command the project defines")
    assert _classify_terminal_reason(reason) == "SETUP_FAILED"
