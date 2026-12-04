"""The trial program populates the session's suite gate and stands by it.

A case's registered suite is the second stage of the session's gate: the
session runs it on each tree it judges, and the verdict law passes a case
only when the suite passed. At scoring the session's verdict on the very
tree it left is reused — a pass, and a fail too — and the suite runs again
only on content the session never gated.

Why a fail must be reused as well: the verdict law passes any row whose
``output_tests`` is True, whatever the session did. A scoring re-run of
content the gate had refused could flip a flaky failure into a PASS.
"""
from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import live_eval_realworld as L  # noqa: E402

DATASET = "synth-history"


@pytest.fixture
def config_for(monkeypatch):
    """The harness's session config for a synthetic case; no provider is
    resolved (the endpoint is not what is under test)."""
    monkeypatch.setattr(L, "_require_provider", lambda: NS())
    monkeypatch.setattr(L, "apply_to_config", lambda c, p: (c, None, {}))
    monkeypatch.delenv("CAPYBASE_BUILD_JOBS", raising=False)

    def build(case):
        return L._config_for(case, has_crate=False)
    return build


def _case(language="c", path="main/main.c", **fields):
    base = dict(id="synth-0001", path=path, language=language,
                dataset=DATASET, base="", current="", replayed="",
                expected_resolved="", marker_original="a\n")
    base.update(fields)
    return L.Case(**base)


def _gate(sha, outcome, **more):
    return NS(event_type="suite_gate", payload={
        "content_sha": sha, "outcome": outcome, "tail": "the output",
        **more})


# ---------------------------------------------------------------------------
# the gate is populated
# ---------------------------------------------------------------------------

def test_a_registered_suite_is_the_gates_second_stage(config_for):
    case = _case(test_command="make check -j8", test_ok="PASS: test/run-tests",
                 test_timeout=600)
    cfg = config_for(case)
    assert cfg.tests.suite == "make check -j1"      # one build job, as at scoring
    assert cfg.tests.suite_ok == "PASS: test/run-tests"
    assert cfg.tests.suite_timeout_seconds == 600
    # the first stage is what it was
    assert cfg.tests.timeout_seconds == L.BUILD_GATE_TIMEOUT_S
    assert cfg.tests.required is False


def test_the_takeover_switch_still_builds_a_config(config_for, monkeypatch):
    """CAPYBASE_DISABLE_TAKEOVER=1 turned three mechanisms off. Two of them
    graduated and lost their flags, and the switch's assignments to the
    gone fields raised while the case's config was built: every case
    failed with the switch set. It now turns off the one mechanism that
    still has a flag, the wholesale-winner floor."""
    monkeypatch.setenv("CAPYBASE_DISABLE_TAKEOVER", "1")
    cfg = config_for(_case())
    assert cfg.future.enable_wholesale_winner_floor is False


def test_the_suite_command_is_the_one_scoring_runs(config_for):
    """Clamped the same way, so the session and the scoring stage judge
    by one command."""
    case = _case(test_command="cmake --build build --target unittest -j4"
                          " && build/test/unittest", test_ok="All tests passed",
                 test_timeout=900)
    assert config_for(case).tests.suite == L.clamp_build_jobs(case.test_command)
    monkey = pytest.MonkeyPatch()
    monkey.setenv("CAPYBASE_BUILD_JOBS", "2")
    try:
        assert config_for(case).tests.suite.endswith("unittest -j2"
                                                      " && build/test/unittest")
    finally:
        monkey.undo()


def test_a_case_without_a_registered_suite_configures_none(config_for):
    cfg = config_for(_case())
    assert cfg.tests.suite is None
    assert cfg.tests.suite_timeout_seconds == 1800


@pytest.mark.parametrize("language, path, command", [
    ("python", "src/a.py", "pytest -q"),
    ("rust", "src/lib.rs", "cargo test -j1 --workspace -- --test-threads=1"),
    ("c++", "Zend/zend.h", "make test"),
])
def test_every_language_gets_the_gate(config_for, language, path, command):
    cfg = config_for(_case(language, path, test_command=command,
                           test_ok="ok", test_timeout=120))
    assert cfg.tests.suite == command
    assert cfg.tests.suite_timeout_seconds == 120
    assert cfg.tests.pre_continue      # the first stage is unchanged


# ---------------------------------------------------------------------------
# the row carries what the session ran
# ---------------------------------------------------------------------------

def test_each_suite_gate_run_is_lifted_into_the_census():
    events = [
        NS(event_type="step_started", payload={}),
        NS(event_type="suite_gate", payload={
            "outcome": "fail", "duration_s": 71.4, "returncode": 1,
            "content_sha": "aaa", "failing": ["test failed: a", "test failed: b"]}),
        NS(event_type="pre_continue_build", payload={
            "label": "pre_continue", "outcome": "pass", "duration_s": 2.0,
            "attributed_files": []}),
        NS(event_type="suite_gate", payload={
            "outcome": "pass", "duration_s": 0.0, "returncode": 0,
            "content_sha": "bbb", "failing": [], "reused": "session:bbb"}),
    ]
    rows, sigs = L._lift_session_build_records(events)
    assert [r["site"] for r in rows] == [
        "session_suite_gate", "pre_continue_gate", "session_suite_gate"]
    first, _, third = rows
    assert (first["outcome"], first["duration_s"], first["content_sha"]) == (
        "fail", 71.4, "aaa")
    assert first["failing"] == ["test failed: a", "test failed: b"]
    assert third["outcome"] == "pass" and "failing" not in third
    assert third["reused"] == "session:bbb"
    assert sigs == []


def test_the_last_gates_outcome_rides_the_row():
    events = [_gate("aaa", "fail"), _gate("bbb", "timeout"),
              NS(event_type="step_done", payload={})]
    assert L._last_suite_gate_outcome(events) == "timeout"
    assert L._last_suite_gate_outcome([]) == ""
    assert L._last_suite_gate_outcome(None) == ""
    assert L.CaseResult(id="x", language="c", dataset=DATASET).session_suite == ""


# ---------------------------------------------------------------------------
# the scoring stage stands by the session's verdict
# ---------------------------------------------------------------------------

def _reuse(events, sha):
    return L._session_suite_reuse_row(events, sha)


def test_the_sessions_pass_on_this_content_is_taken_as_is():
    events = [_gate("old", "fail"), _gate("tree", "pass")]
    assert _reuse(events, "tree") == (True, "the output")
    assert _reuse(events, "other") is None
    assert _reuse(events, None) is None
    assert _reuse([], "tree") is None


def test_the_sessions_fail_on_this_content_is_taken_as_is():
    """Not re-run: a second run of a suite that just failed could pass by
    its own nondeterminism, and the verdict law would pass the row."""
    assert _reuse([_gate("tree", "fail")], "tree") == (False, "the output")


def test_an_undecided_or_timed_out_gate_is_not_a_pass():
    for outcome in ("undecided", "timeout"):
        verdict, tail = _reuse([_gate("tree", outcome)], "tree")
        assert verdict is None and tail == "the output"


def test_the_last_gate_on_the_content_governs():
    """A repaired candidate is new content; the same content is never
    gated twice, so the last gate at a tree id is the verdict."""
    events = [_gate("tree", "pass"), _gate("tree", "pass", reused="session:tree")]
    assert _reuse(events, "tree")[0] is True


_SRC = (Path(__file__).resolve().parent.parent / "scripts"
        / "live_eval_realworld.py").read_text(encoding="utf-8")


def test_wiring_the_door_precedes_the_scoring_run():
    """The output-tests block consults the session's verdict first; only
    the else-arm runs the suite."""
    i_def = _SRC.index("def _session_suite_reuse_row(")
    i_call = _SRC.index("_session_suite_reuse_row(", i_def + 10)
    i_run = _SRC.index('"output_tests", _run_registered_tests, repo, case)')
    assert i_call < i_run
    block = _SRC[i_call:i_run]
    assert "_session_content_sha" in block
    # the run sits in the else-arm of the door
    assert block.index("else:") < block.index("_timed_harness_build(")


def test_the_scoring_stage_reads_the_tree_the_session_left():
    """The content identity is taken right after the session, before any
    later step touches the tree."""
    i_run = _SRC.index("            step = orch.run()")
    i_sha = _SRC.index(
        "_session_content_sha = worktree_content_sha(repo)", i_run)
    i_buffer = _SRC.index("content = _preserve_final_buffer(orch, case, repo, res)",
                          i_run)
    assert i_run < i_sha < i_buffer


def test_why_a_failed_gate_cannot_be_re_run_at_scoring():
    """The verdict law passes any row whose suite passed, escalated or
    not — so the gate's refusal is what keeps a refused commit from
    reading as a PASS."""
    def _row(**fields):
        base = dict(id="synth-0001", language="c", dataset=DATASET,
                    marker_free=True, compiles=True, matches_oracle=1.0,
                    build_state="pass", test_registered=True,
                    escalated=True, baseline_build=True, baseline_tests=True)
        base.update(fields)
        return L.CaseResult(**base)

    refused = _row(output_tests=False, session_suite="fail")
    assert L._verdict_law(refused, "ESCALATE") == "TEST_FAILURE"
    rerun_passed = _row(output_tests=True)
    assert L._verdict_law(rerun_passed, "ESCALATE") == "PASS"
