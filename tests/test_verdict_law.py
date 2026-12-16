"""The verdict law (2026-11-25): PASS means one thing in a trial.

A case is PASS only when its conflict was resolved, the tree built, and
the test suite registered for the case's family passed. Before the law,
PASS was awarded on token similarity to the human's resolution plus a
truthy ``compiles`` flag that could stand for balanced braces or for
nothing at all, and no PASS row ever ran a suite.

A gate or compile that cannot run is ERA_DEAD: a case failure, never a
PASS. A resolution that breaks a build or a suite whose pristine tree is
green is a BUILD_FAILURE or a TEST_FAILURE.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

import corpus._realworld_build as _B

REPO = Path(__file__).resolve().parent.parent


def _load(name: str, rel: str):
    spec = importlib.util.spec_from_file_location(name, REPO / rel)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


_M = _load("live_eval_realworld_verdict_law", "scripts/live_eval_realworld.py")

FAMILY = "synth-history"


def _row(**fields):
    """A row whose conflict resolved, whose gate passed and whose suite
    passed; ``fields`` change one fact at a time."""
    base = dict(
        id="synth-0001", language="c", dataset=FAMILY,
        marker_free=True, compiles=True, matches_oracle=1.0,
        build_state="pass", test_registered=True, output_tests=True)
    base.update(fields)
    return _M.CaseResult(**base)


def _case(language="python", path="src/a.py", oracle="def oracle():\n    return 2\n",
          **fields):
    base = dict(
        id="synth-0001", path=path, language=language, dataset=FAMILY,
        base="", current="", replayed="", expected_resolved=oracle,
        marker_original="")
    base.update(fields)
    return _M.Case(**base)


# ---------------------------------------------------------------------------
# the law
# ---------------------------------------------------------------------------

def test_pass_needs_the_build_and_the_suite():
    assert _M._verdict_law(_row(), "PASS") == "PASS"


def test_a_family_without_a_compile_step_passes_on_its_suite():
    """Pure PHP has nothing to compile; the suite is its verification."""
    assert _M._verdict_law(_row(build_state="none"), "PASS") == "PASS"


def test_similarity_alone_is_not_a_pass():
    """The shape of every PASS row before the law: no markers, similarity
    1.00, and no suite result."""
    r = _row(output_tests=None)
    assert _M._verdict_law(r, "PASS") == "ERA_DEAD"
    assert r.era_cause == "pristine_tree_build_undecided"


def test_similarity_decides_nothing_once_the_suite_passed():
    assert _M._verdict_law(_row(matches_oracle=0.2), "ORACLE_DIVERGENT") == "PASS"
    assert _M._verdict_law(_row(matches_oracle=0.85), "NEAR_MATCH") == "PASS"
    assert _M._verdict_law(_row(matches_oracle=0.5), "WORKING") == "PASS"
    # a session that escalated, then shipped a buffer that built and passed
    assert _M._verdict_law(_row(escalated=True), "ESCALATE") == "PASS"


def test_suite_failed_on_a_green_pristine_tree_is_the_resolutions_fault():
    r = _row(output_tests=False, baseline_build=True, baseline_tests=True)
    assert _M._verdict_law(r, "PASS") == "TEST_FAILURE"
    assert r.era_cause == ""


def test_suite_failed_on_a_pristine_tree_that_fails_too_is_era_dead():
    """The era class: the suite does not pass here before the merge is
    made, so its failure says nothing about the merge."""
    r = _row(output_tests=False, baseline_build=True, baseline_tests=False)
    assert _M._verdict_law(r, "PASS") == "ERA_DEAD"
    assert r.era_cause == "pristine_tree_suite_fails"


def test_suite_that_could_not_decide_is_era_dead_without_a_green_baseline():
    for baseline in ((None, None), (True, None), (None, True)):
        r = _row(output_tests=None, baseline_build=baseline[0],
                 baseline_tests=baseline[1])
        assert _M._verdict_law(r, "PASS") == "ERA_DEAD"


def test_suite_that_could_not_decide_on_a_green_pristine_tree_is_unverified():
    r = _row(output_tests=None, baseline_build=True, baseline_tests=True)
    assert _M._verdict_law(r, "PASS") == "UNVERIFIED"


def test_build_failed_on_a_green_pristine_tree_is_the_resolutions_fault():
    r = _row(build_state="fail", build_cause="build_failed",
             output_tests=None, baseline_build=True, baseline_tests=True)
    assert _M._verdict_law(r, "PASS") == "BUILD_FAILURE"


def test_build_failed_on_a_pristine_tree_that_fails_too_is_era_dead():
    r = _row(build_state="fail", output_tests=None,
             baseline_build=False, baseline_tests=None)
    assert _M._verdict_law(r, "PASS") == "ERA_DEAD"
    assert r.era_cause == "pristine_tree_does_not_build"


@pytest.mark.parametrize("cause", [
    "no_build_command", "build_timeout", "build_did_not_run", "cargo_unavailable"])
def test_a_gate_that_could_not_run_is_era_dead_whatever_the_pristine_tree(cause):
    """The law's first question is whether the gate ran at all. A tree
    that is green beforehand does not turn an unrun gate into a pass."""
    r = _row(build_state="unavailable", build_cause=cause,
             baseline_build=True, baseline_tests=True)
    assert _M._verdict_law(r, "PASS") == "ERA_DEAD"
    assert r.era_cause == cause


def test_a_gate_that_could_not_run_is_era_dead_before_the_resolver_is_blamed():
    """The resolver left markers, but nothing in the tree could be built:
    the row is the environment's, not a resolver failure."""
    r = _row(marker_free=False, build_state="unavailable",
             build_cause="no_build_command", output_tests=None)
    assert _M._verdict_law(r, "ESCALATE") == "ERA_DEAD"


@pytest.mark.parametrize("fields, chain, cause", [
    (dict(toolchain_dead=True), "ESCALATE_TOOLCHAIN", "toolchain_dead"),
    (dict(era_header_dead=True), "GATE_UNAVAILABLE", "era_header_dead"),
    (dict(output_tests=None), "ESCALATE_TOOLCHAIN", "escalate_toolchain"),
    (dict(output_tests=None), "GATE_UNAVAILABLE", "gate_unavailable"),
])
def test_the_setup_era_classes_are_era_dead(fields, chain, cause):
    r = _row(**fields)
    assert _M._verdict_law(r, chain) == "ERA_DEAD"
    assert r.era_cause == cause


def test_the_chain_pass_doors_cannot_survive_without_evidence():
    """Brace balance stood in for a build the tree never ran."""
    r = _row(build_state="unavailable", build_cause="no_build_command",
             output_tests=None)
    assert _M._verdict_law(r, "PASS") == "ERA_DEAD"
    # an escalated row whose later build passed, but no suite ran
    r = _row(escalated=True, output_tests=None)
    assert _M._verdict_law(r, "PASS") == "ERA_DEAD"


def test_no_registered_suite_can_never_be_a_pass():
    r = _row(test_registered=False)
    assert _M._verdict_law(r, "PASS") == "UNVERIFIED"


def test_the_resolvers_own_non_success_keeps_its_label():
    """No marker-free resolution: there is nothing to verify, and the gate
    ran, so the row is the resolver's."""
    r = _row(marker_free=False, output_tests=None)
    assert _M._verdict_law(r, "ESCALATE") == "ESCALATE"
    assert _M._verdict_law(r, "ORACLE_DIVERGENT") == "ORACLE_DIVERGENT"


@pytest.mark.parametrize("terminal, chain", [
    ("SAFE_SKIP", "ESCALATE"), ("SETUP_FAILED", "ESCALATE"),
    ("INFRA_LOST", "INFRA_LOST"), ("", "CASE_TIMEOUT")])
def test_the_non_capability_rows_are_left_alone(terminal, chain):
    r = _row(terminal_reason=terminal, marker_free=False, output_tests=None)
    assert _M._verdict_law(r, chain) == chain


# ---------------------------------------------------------------------------
# the evidence
# ---------------------------------------------------------------------------

def test_suite_verdict_reads_the_success_line(monkeypatch):
    monkeypatch.setitem(_B.C_TEST_OK, FAMILY, r"\b\d+ passed\b")
    assert _B.suite_verdict(FAMILY, 0, "3 passed\n") is True
    # exit 0 proves nothing on its own: a runner that selected no tests
    assert _B.suite_verdict(FAMILY, 0, "collected 0 items\n") is None
    assert _B.suite_verdict(FAMILY, 1, "1 failed, 2 passed\n") is False
    assert _B.suite_verdict(FAMILY, None, "") is None


def test_suite_verdict_needs_a_registered_line(monkeypatch):
    monkeypatch.setitem(_B.C_TEST_OK, FAMILY, "")
    assert _B.suite_verdict(FAMILY, 0, "3 passed\n") is None


def test_family_registration_needs_the_command_and_the_success_line(monkeypatch):
    monkeypatch.setitem(_B.C_TEST_COMMANDS, FAMILY, "")
    monkeypatch.setitem(_B.C_TEST_OK, FAMILY, "")
    assert _B.family_registration(FAMILY) is None
    # a command whose result cannot be read could never be graded
    monkeypatch.setitem(_B.C_TEST_COMMANDS, FAMILY, "pytest -q")
    assert _B.family_registration(FAMILY) is None
    monkeypatch.setitem(_B.C_TEST_OK, FAMILY, r"\d+ passed")
    monkeypatch.setitem(_B.C_TEST_TIMEOUT, FAMILY, 60)
    assert _B.family_registration(FAMILY) == {
        "test": "pytest -q", "test_ok": r"\d+ passed", "test_timeout": 60}


def test_load_cases_attaches_the_family_registration(tmp_path, monkeypatch):
    case = {"id": "synth-history-0001", "dataset": FAMILY, "language": "python",
            "path": "src/a.py", "base": "", "current": "", "replayed": "",
            "expected_resolved": "", "marker_original": ""}
    (tmp_path / "synth-history-0001.json").write_text(json.dumps(case))
    monkeypatch.setattr(_M, "TESTDATA", tmp_path)
    monkeypatch.setitem(_B.C_TEST_COMMANDS, FAMILY, "pytest -q")
    monkeypatch.setitem(_B.C_TEST_OK, FAMILY, r"\d+ passed")
    monkeypatch.setitem(_B.C_TEST_TIMEOUT, FAMILY, 60)
    (loaded,) = _M.load_cases(case_ids=["synth-history-0001"])
    assert (loaded.test_command, loaded.test_ok, loaded.test_timeout) == (
        "pytest -q", r"\d+ passed", 60)
    monkeypatch.setitem(_B.C_TEST_OK, FAMILY, "")
    (loaded,) = _M.load_cases(case_ids=["synth-history-0001"])
    assert loaded.test_command == ""


def test_the_entry_law_splits_on_the_registration():
    admitted = _case(test_command="pytest -q")
    left_out = _case(id="synth-0002")
    assert _M._split_unregistered([admitted, left_out]) == ([admitted], [left_out])


def test_the_refusal_names_the_families_and_counts():
    left_out = [_case(id="a", dataset="one"), _case(id="b", dataset="two"),
                _case(id="c", dataset="one")]
    assert _M._unregistered_families(left_out) == "one 2, two 1"


def test_shipped_build_state_of_a_compiled_case(monkeypatch):
    case = _case(language="c", path="src/a.c")
    monkeypatch.setitem(_M._DETECTED_BUILD_CMD, case.id, "make -j4")
    monkeypatch.setitem(_M.C_BUILD_COMMANDS, case.dataset, "")
    # a build that passes only because its errors are excused did not pass
    assert _M._shipped_build_state(Path("."), case, "int x;", True,
                                   "sibling_only", None) == (
        "fail", "build_failed: excused sibling_only")
    assert _M._shipped_build_state(Path("."), case, "int x;", True,
                                   None, None) == ("pass", "")
    assert _M._shipped_build_state(Path("."), case, "int x;", False,
                                   None, None) == ("fail", "build_failed")
    assert _M._shipped_build_state(Path("."), case, "int x;", None,
                                   None, None) == (
        "unavailable", "build_did_not_run")
    monkeypatch.setattr(_M, "_C_BUILD_TIMED_OUT", {case.id})
    assert _M._shipped_build_state(Path("."), case, "int x;", None,
                                   None, None) == ("unavailable", "build_timeout")
    monkeypatch.setattr(_M, "_C_BUILD_TIMED_OUT", set())
    # the prepare left no usable build system: the gate fell back to true
    monkeypatch.setitem(_M._DETECTED_BUILD_CMD, case.id, "true")
    assert _M._shipped_build_state(Path("."), case, "int x;", None,
                                   None, None) == (
        "unavailable", "no_build_command")
    # nothing was shipped
    assert _M._shipped_build_state(Path("."), case, "", None,
                                   None, None) == ("none", "nothing_shipped")


def test_shipped_build_state_of_a_python_case():
    case = _case()
    good = "def f():\n    return 1\n"
    assert _M._shipped_build_state(Path("."), case, good, None, None, None) == (
        "pass", "")
    assert _M._shipped_build_state(
        Path("."), case, "def f(:\n", None, None, None) == (
        "fail", "python_compile_failed")
    # a Cython source has no Python compile step; its suite is its verification
    pyx = _case(path="src/a.pyx")
    assert _M._shipped_build_state(Path("."), pyx, "cdef int x\n", None,
                                   None, None) == ("none", "no_compile_step")


def test_run_registered_tests_reads_the_suite(tmp_path, monkeypatch):
    monkeypatch.setitem(_B.C_TEST_OK, FAMILY, r"\b\d+ passed\b")
    (tmp_path / "suite.sh").write_text("#!/bin/sh\nprintf '3 passed\\n'\n")
    (tmp_path / "empty.sh").write_text("#!/bin/sh\nprintf 'collected 0 items\\n'\n")
    (tmp_path / "red.sh").write_text("#!/bin/sh\nprintf '1 failed\\n'\nexit 1\n")
    green = _case(test_command="sh suite.sh", test_timeout=60)
    assert _M._run_registered_tests(tmp_path, green) == (True, "3 passed\n")
    empty = _case(test_command="sh empty.sh", test_timeout=60)
    assert _M._run_registered_tests(tmp_path, empty) == (None, "collected 0 items\n")
    red = _case(test_command="sh red.sh", test_timeout=60)
    assert _M._run_registered_tests(tmp_path, red) == (False, "1 failed\n")
    # a suite past its budget gives no verdict
    slow = _case(test_command="sh -c 'sleep 3'", test_timeout=1)
    assert _M._run_registered_tests(tmp_path, slow) == (None, "")
    # nothing registered
    assert _M._run_registered_tests(tmp_path, _case()) == (None, "")


def test_pristine_baseline_runs_the_gate_then_the_suite_and_restores(tmp_path,
                                                                   monkeypatch):
    tree = tmp_path / "r"
    (tree / "src").mkdir(parents=True)
    shipped = tree / "src" / "a.py"
    shipped.write_text("def shipped():\n    return 1\n")
    case = _case(oracle="def oracle():\n    return 2\n", test_command="sh suite.sh")
    asked = []

    def _fake_suite(repo, c):
        asked.append((tree / c.path).read_text())
        return False, "1 failed"

    monkeypatch.setattr(_M, "_run_registered_tests", _fake_suite)
    assert _M._pristine_baseline(tree, case, None) == (True, False)
    # the suite saw the human's resolution in the conflict's place
    assert asked == ["def oracle():\n    return 2\n"]
    # and the shipped content is back afterwards
    assert shipped.read_text() == "def shipped():\n    return 1\n"


def test_pristine_baseline_skips_the_suite_when_the_gate_fails(tmp_path,
                                                              monkeypatch):
    tree = tmp_path / "r"
    (tree / "src").mkdir(parents=True)
    (tree / "src" / "a.py").write_text("def shipped():\n    return 1\n")
    case = _case(oracle="def oracle(:\n", test_command="sh suite.sh")

    def _never(repo, c):
        raise AssertionError("the suite ran behind a failed gate")

    monkeypatch.setattr(_M, "_run_registered_tests", _never)
    assert _M._pristine_baseline(tree, case, None) == (False, None)



# ---------------------------------------------------------------------------
# the baseline is read once more when its failure contradicts a suite that
# passed on the resolution's tree (three s30 rows: ERA_DEAD on a pristine
# suite that failed in a second, the same suite green in the session)
# ---------------------------------------------------------------------------


def test_a_failed_baseline_under_a_passed_suite_is_a_contradiction():
    contradicted = _M._baseline_contradicted
    # the pristine suite failed, or its build did: and the suite passed on
    # the resolution's tree
    assert contradicted((True, False), True)
    assert contradicted((False, None), True)
    # the suite did not pass on the resolution's tree either: the two
    # readings agree, and the era is dead on both
    assert not contradicted((True, False), False)
    assert not contradicted((True, False), None)
    # a green pristine tree, a reading that did not fail, no reading at all
    assert not contradicted((True, True), True)
    assert not contradicted((True, None), True)
    assert not contradicted(None, True)


def test_the_runner_reads_the_baseline_again_on_that_contradiction():
    """A wiring pin over the runner: after the first reading's record is
    complete, a contradiction is followed by a second reading under its
    own site — the build-diagnostic stash cleared first, so the first
    gate's lines cannot stand in for the second's — its outcome and gate's
    lines recorded, and the second reading is the row's."""
    src = (REPO / "scripts/live_eval_realworld.py").read_text(encoding="utf-8")
    i = src.index('"pristine_baseline", _pristine_baseline')
    assert "if res.baseline_build is False:" in src[i:i + 700]
    j = src.index("if _baseline_contradicted(_baseline, output_tests_result):",
                  i)
    k = src.index("res.output_tests = output_tests_result", j)
    between = src[j:k]
    assert "_LAST_C_BUILD_DIAG.pop(case.id, None)" in between
    assert '"pristine_baseline_reread", _pristine_baseline' in between
    assert '_rec["outcome"]' in between and "_note_build_diag(_rec, case.id)" in between
    assert "res.baseline_build, res.baseline_tests = _again" in between
    # one seat, and the law itself is untouched: it reads the row
    assert src.count("_pristine_baseline,") == 2

# ---------------------------------------------------------------------------
# the reporting reads the verdict
# ---------------------------------------------------------------------------

def test_the_tally_reads_the_verdict_not_the_similarity():
    r = _row(build_state="unavailable", build_cause="no_build_command",
             output_tests=None)
    r.verdict = _M._verdict_law(r, "PASS")
    assert r.verdict == "ERA_DEAD"
    tally = _M._init_tally([r])
    assert tally["pass"] == 0
    assert tally["era_dead"] == 1
    assert sum(tally.values()) == 1


@pytest.mark.parametrize("verdict, bucket", [
    ("PASS", "pass"), ("ERA_DEAD", "era_dead"),
    ("BUILD_FAILURE", "build_fail"), ("TEST_FAILURE", "test_fail"),
    ("ESCALATE", "escalate"), ("CASE_TIMEOUT", "timeout")])
def test_every_verdict_has_one_bucket(verdict, bucket):
    assert _M._tally_bucket(verdict) == bucket


def test_the_summary_counts_each_verdict_once(tmp_path, capsys):
    rows = [_row(id="a"), _row(id="b", output_tests=False, baseline_build=True,
                               baseline_tests=True),
            _row(id="c", build_state="unavailable",
                 build_cause="no_build_command", output_tests=None)]
    for r in rows:
        r.verdict = _M._verdict_law(r, "PASS")

    class _Args:
        out = str(tmp_path / "results.json")

    _M._emit_run_summary(rows, _Args, [])
    out = capsys.readouterr().out
    assert ("PASS (resolved, built, and the registered test suite passed): "
            "1 of 3") in out
    assert "verdicts: ERA_DEAD 1, PASS 1, TEST_FAILURE 1" in out
    assert "ERA_DEAD (case failure" in out
    assert "c: no_build_command" in out


def test_the_per_case_line_shows_the_evidence():
    line = _M._verdict_facts(_row(output_tests=False, baseline_build=True,
                                  baseline_tests=False))
    assert line == "build=pass  tests=False  pristine=(True,False)"
    line = _M._verdict_facts(_row(build_state="unavailable",
                                  build_cause="no_build_command",
                                  test_registered=False))
    assert line == "build=unavailable  cause=no_build_command"
