"""The session gate's suite stage: one gate, two stages.

The gate that decides whether a conflicted commit may continue is the
label's command and then, when a suite is configured, the suite. These
drive the stage on synthetic repos: its verdicts, the once-per-content
rule, and — end to end, through a real conflicted rebase against a fake
model — a suite failure that the repair chain answers before the commit.

The end-to-end fixtures are the causal loop's own golden shape (a renamed
method and a caller left stale): there the gate command itself catches
the stale call; here the command is a no-op and the suite is the judge.
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

from capybase.candidate_ref import run_candidate_rebase
from capybase.config import Config
from capybase.orchestrator import Orchestrator, StepResult
from capybase.resolution_engine import ResolutionEngine

from tests.conftest import git
from tests.test_causal_repair_loop import (
    ConflictThenRepairClient,
    _golden_repo,
    _golden_repo_stalled,
    _journal,
)

OK_LINE = "ALL TESTS PASSED"


def _orch(repo: Path, *, pre_continue: str = "true", suite: "str | None" = None,
          suite_ok: str = "", timeout: int = 60) -> Orchestrator:
    cfg = Config()
    cfg.model.model = "fake"
    cfg.journal.store_snapshots = False
    cfg.tests.required = False            # the trial program's posture
    cfg.tests.pre_continue = pre_continue
    cfg.tests.final = "true"
    if suite is not None:
        cfg.tests.suite = suite
        cfg.tests.suite_ok = suite_ok
        cfg.tests.suite_timeout_seconds = timeout
    return Orchestrator(cfg, repo=str(repo), resolution_engine=None)


def _gate(repo: Path, **kw):
    orch = _orch(repo, **kw)
    result = StepResult(step_index=1)
    ok = orch._run_tests("pre_continue", result)
    events = [e.payload for e in orch.journal.read_events()
              if e.event_type == "suite_gate"]
    return orch, result, ok, events


def _counting_repo(tmp_path: Path) -> Path:
    """A repo whose suite records each of its runs in an ignored file."""
    repo = tmp_path / "r"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "a.txt").write_text("one\n")
    (repo / ".gitignore").write_text("runs.log\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "base")
    return repo


def _runs(repo: Path) -> int:
    log = repo / "runs.log"
    return len(log.read_text().splitlines()) if log.exists() else 0


# ---------------------------------------------------------------------------
# the stage on its own
# ---------------------------------------------------------------------------

def test_a_passing_suite_passes_the_gate(tmp_path):
    repo = _counting_repo(tmp_path)
    orch, result, ok, events = _gate(
        repo, suite=f"echo run >> runs.log; echo {OK_LINE}", suite_ok=OK_LINE)
    assert ok is True
    assert result.tests_passed is True and result.tests_timed_out is False
    assert orch._last_tests_compiler_indictment is False
    assert [e["outcome"] for e in events] == ["pass"]
    assert "reused" not in events[0]
    assert events[0]["content_sha"] == git(
        repo, "rev-parse", "HEAD^{tree}").stdout.strip()
    assert events[0]["command"] == f"echo run >> runs.log; echo {OK_LINE}"


def test_a_failed_test_fails_the_gate_and_feeds_the_repair_chains(tmp_path):
    repo = _counting_repo(tmp_path)
    orch, result, ok, events = _gate(
        repo, suite="printf 'not ok 1 - a_test\\n'; exit 1", suite_ok=OK_LINE)
    assert ok is False
    assert result.tests_passed is False
    assert events[0]["outcome"] == "fail" and events[0]["returncode"] == 1
    # the stage that failed is the one the chains read
    assert orch._last_tests_compiler_indictment is True
    (root,) = orch._last_causal_delta.root_new_diagnostics
    assert root.symbol == "a_test" and root.role == "root_cause"
    assert orch._last_attributed_merge_errors == [
        "test failed: a_test"]
    assert orch._last_gate_error_lines == ["test failed: a_test"]
    assert orch._last_gate_cmd == "printf 'not ok 1 - a_test\\n'; exit 1"
    assert orch._last_gate_reason == "suite gate failed: test failed: a_test"
    started = [e for e in orch.journal.read_events()
               if e.event_type == "suite_gate_started"]
    assert len(started) == 1
    assert orch.cost_ledger.totals()["process_launches"] >= 2


def test_a_test_target_that_does_not_compile_is_a_located_diagnostic(tmp_path):
    repo = _counting_repo(tmp_path)
    orch, result, ok, events = _gate(
        repo, suite="printf 'test/test-x.c:42:5: error: something undeclared\\n'"
                    " >&2; exit 2", suite_ok=OK_LINE)
    assert ok is False
    (root,) = orch._last_causal_delta.root_new_diagnostics
    assert (root.path, root.line, root.col) == ("test/test-x.c", 42, 5)
    assert "undeclared" in root.message
    assert events[0]["returncode"] == 2


def test_a_runner_s_summary_head_is_not_a_diagnostic(tmp_path):
    """run-tests.php ends with "FAILED TEST SUMMARY" and the failures under
    it. The head is shaped like a pytest line, and the build parser read it
    as a root cause with no message, first in the gate's list
    (php-history-0003). A diagnostic that says nothing is left out."""
    repo = _counting_repo(tmp_path)
    orch, result, ok, events = _gate(
        repo,
        suite="printf 'TEST 21893/21905 [ext/a/tests/x.phpt]\\n"
              "PASS a passing test [ext/a/tests/x.phpt]\\n"
              "FAILED TEST SUMMARY\\n-----\\n"
              "a failing test [ext/a/tests/y.phpt]\\n'; exit 1",
        suite_ok=OK_LINE)
    assert ok is False
    assert events[0]["failing"] == ["test failed: a failing test"]
    (root,) = orch._last_causal_delta.root_new_diagnostics
    assert root.symbol == "a failing test"
    assert orch._last_attributed_merge_errors == ["test failed: a failing test"]


def test_a_tcl_harness_s_summary_line_names_the_tests_that_failed(tmp_path):
    """tester.tcl ends a failing run with one line: its mark, the heading
    "Failures on these tests:" and then each failed test's name. The
    reader looked for the heading without the mark and found nothing, so
    the gate failed with no feed while the output named every failure
    (sqlite-history-0021: three gates, five tests named in each, an
    empty failing list). The lines after the summary — a warning, the
    memory accounting — are not names."""
    repo = _counting_repo(tmp_path)
    orch, result, ok, events = _gate(
        repo,
        suite="printf '3 errors out of 120 tests on x86_64 Linux 64-bit\\n'"
              "'!Failures on these tests: alter-9.2 select-4.1 select-4.2\\n'"
              "'Warning: a warning printed after the list\\n'"
              "'All memory allocations freed - no leaks\\n'; exit 1",
        suite_ok=OK_LINE)
    assert ok is False
    assert events[0]["failing"] == [
        "test failed: alter-9.2", "test failed: select-4.1",
        "test failed: select-4.2"]
    assert [d.symbol for d in orch._last_causal_delta.root_new_diagnostics] == [
        "alter-9.2", "select-4.1", "select-4.2"]
    assert orch._last_gate_error_lines == events[0]["failing"]


def test_a_tcl_harness_s_summary_line_names_the_tests_without_its_mark(tmp_path):
    """The same line without the mark — how another era of SQLite's
    harness prints it (sqlite-history-0056: some twenty-five tests named
    in the suite's summary, an empty feed to the gate, no repair
    attempted, and the reopen's weave asked without them)."""
    repo = _counting_repo(tmp_path)
    orch, result, ok, events = _gate(
        repo,
        suite="printf '4 errors out of 136945 tests\\n'"
              "'Failures on these tests: hook-7.1.4 hook-7.1.5 hook-7.3.4 hook-7.3.5\\n'"
              "'All memory allocations freed - no leaks\\n'; exit 1",
        suite_ok=OK_LINE)
    assert ok is False
    assert events[0]["failing"] == [
        "test failed: hook-7.1.4", "test failed: hook-7.1.5",
        "test failed: hook-7.3.4", "test failed: hook-7.3.5"]
    assert [d.symbol for d in orch._last_causal_delta.root_new_diagnostics] == [
        "hook-7.1.4", "hook-7.1.5", "hook-7.3.4", "hook-7.3.5"]


def test_a_tcl_harness_that_dies_names_the_tests_that_failed_before(tmp_path):
    """tester.tcl prints each failure as it happens — the name on a line
    of its own, the diagnosis under it — and again under its summary
    heading when the run gets that far. A harness that dies on an error of
    its own never prints the summary (sqlite-history-0059: the session
    tests failing, then "invalid command name"), and the gate's feed was
    empty while the output named every one of them."""
    repo = _counting_repo(tmp_path)
    orch, result, ok, events = _gate(
        repo,
        suite="printf 'sessA-4.2...\\nExpected: [{WRITE t1 0 X. {a b c d}}]\\n"
              "     Got: []\\nsessB-1.1...\\nError: row content differs\\n"
              "sessB-2.1...\\nError: no such row: 7\\n'; exit 1",
        suite_ok=OK_LINE)
    assert ok is False
    # the inline form carries the diagnosis under the name
    assert events[0]["failing"] == [
        "test failed: sessA-4.2\n"
        "Expected: [{WRITE t1 0 X. {a b c d}}]\n"
        "     Got: []",
        "test failed: sessB-1.1\nError: row content differs",
        "test failed: sessB-2.1\nError: no such row: 7"]
    assert [d.symbol for d in orch._last_causal_delta.root_new_diagnostics] == [
        "sessA-4.2", "sessB-1.1", "sessB-2.1"]


def test_cargo_s_warnings_do_not_crowd_the_errors_out_of_the_feed(tmp_path):
    """sea-orm-history-0021: cargo prints its patch note and the warnings
    the tree already carried beside the errors that fail the suite. Each
    was a root diagnostic, so they led the gate's list — capped at twelve
    — and each became a repair objective; past a dozen warnings the real
    failure left the list altogether. Only what fails the suite is a
    diagnostic: the errors, and nothing of the warnings."""
    repo = _counting_repo(tmp_path)
    out = ["warning: patch `demo v0.1.0 (/opt/demo)` was not used in the "
           "crate graph"]
    for n in range(1, 14):
        out.append(f"warning: unused import: `demo::Flag{n}`\n"
                   f" --> src/demo/mod{n}.rs:{n}:9")
    for n, name in enumerate(("DemoName", "DemoFlag")):
        out.append(f"error[E0252]: the name `{name}` is defined multiple "
                   f"times\n --> src/demo/prelude.rs:{11 + n}:71")
    out.append("error: could not compile `demo` (lib) due to 2 previous "
               "errors; 13 warnings emitted")
    script = tmp_path / "suite.sh"
    script.write_text("cat <<'EOF'\n" + "\n".join(out) + "\nEOF\nexit 101\n")
    orch, result, ok, events = _gate(
        repo, suite=f"bash {script}", suite_ok=OK_LINE)
    assert ok is False
    failing = [f"src/demo/prelude.rs:{11 + n}:71: the name `{name}` is "
               "defined multiple times"
               for n, name in enumerate(("DemoName", "DemoFlag"))]
    assert events[0]["failing"] == failing
    assert [d.symbol for d in orch._last_causal_delta.root_new_diagnostics] == [
        "DemoName", "DemoFlag"]
    assert orch._last_attributed_merge_errors == failing
    assert orch._last_gate_reason == "suite gate failed: " + "; ".join(failing)


def test_a_zero_exit_without_the_success_line_is_undecided(tmp_path):
    repo = _counting_repo(tmp_path)
    orch, result, ok, events = _gate(
        repo, suite="echo ran nothing", suite_ok=OK_LINE)
    assert ok is False and result.tests_passed is None
    assert events[0]["outcome"] == "undecided"
    # no feed: nothing says what is wrong, so nothing is proposed
    assert orch._last_causal_delta is None
    assert orch._last_attributed_merge_errors == []
    assert orch._last_tests_compiler_indictment is True   # still no continue
    assert "success line" in orch._last_gate_reason


def test_an_empty_success_line_judges_by_the_exit_code_alone(tmp_path):
    repo = _counting_repo(tmp_path)
    assert _gate(repo, suite="true")[2] is True
    assert _gate(repo, suite="false")[2] is False


def test_a_malformed_success_line_is_not_a_pass(tmp_path):
    repo = _counting_repo(tmp_path)
    orch, result, ok, events = _gate(repo, suite="true", suite_ok="(unclosed")
    assert ok is False and events[0]["outcome"] == "undecided"
    assert "regular expression" in orch._last_gate_reason


def test_a_suite_in_no_known_format_passes_its_failures_on_unread(tmp_path):
    """The suite failed and its output names no test the reader knows. The
    lines that say a failure go where the repair rungs read the suite's
    words, marked unread, and the reason says so; nothing is located, so
    the attribution stays empty and no chain is pointed at a file."""
    repo = _counting_repo(tmp_path)
    orch, result, ok, events = _gate(
        repo, suite="printf 'PASSED t1\\nFAILED t2\\nPASSED t3\\n"
                    "FAILED t2\\n120 tests, 117 passed, 3 failed\\n'; exit 1",
        suite_ok=OK_LINE)
    assert ok is False
    assert orch._last_gate_error_lines == [
        "[unread suite output] FAILED t2",
        "[unread suite output] 120 tests, 117 passed, 3 failed"]
    assert orch._last_gate_reason == (
        "suite gate failed (exit 1): the output names no test this reader "
        "knows; 2 failure-shaped line(s) go on unread")
    assert orch._last_causal_delta is None
    assert orch._last_attributed_merge_errors == []
    assert events[0]["failing"] == orch._last_gate_error_lines
    assert orch._last_tests_compiler_indictment is True


def test_a_suite_that_says_nothing_of_a_failure_still_fails_without_a_feed(
        tmp_path):
    repo = _counting_repo(tmp_path)
    orch, result, ok, events = _gate(
        repo, suite="printf 'bye\\n'; exit 1", suite_ok=OK_LINE)
    assert ok is False
    assert orch._last_gate_error_lines == []
    assert orch._last_gate_reason == (
        "suite gate failed (exit 1) with no readable failure")


def test_a_timed_out_suite_fails_without_a_feed(tmp_path):
    repo = _counting_repo(tmp_path)
    orch, result, ok, events = _gate(
        repo, suite="sleep 20; echo late", suite_ok=OK_LINE, timeout=1)
    assert ok is False and result.tests_passed is None
    assert result.tests_timed_out is True
    assert events[0]["outcome"] == "timeout"
    assert orch._last_causal_delta is None
    assert orch._last_tests_compiler_indictment is True
    assert "timed out" in orch._last_gate_reason


def test_a_suite_that_could_not_launch_is_undecided_not_a_fail(
        tmp_path, monkeypatch):
    # A suite the machine could not start (a fork failure, a vanished
    # working directory) never produced an exit code. Grading the
    # missing code as nonzero read "fail" for a suite that ran no test,
    # and both reopen rungs — they enter on the failed prefix — spent
    # their asks on nothing. The verdict is undecided and the note says
    # what happened.
    import capybase.verification as verification

    def _no_launch(cmd, cwd, timeout, env=None, lift_as_limit=False):
        raise OSError("fork: Resource temporarily unavailable")

    monkeypatch.setattr(verification, "_run_shell_tree", _no_launch)
    repo = _counting_repo(tmp_path)
    orch, result, ok, events = _gate(
        repo, suite=f"echo {OK_LINE}", suite_ok=OK_LINE)
    assert ok is False and result.tests_passed is None
    assert result.tests_timed_out is False
    assert events[0]["outcome"] == "undecided"
    assert orch._last_gate_reason.startswith("suite gate could not run")


def test_a_suite_launch_failure_is_not_memoized_for_the_session(
        tmp_path, monkeypatch):
    # The suite memo records completed runs so a flaky suite cannot pass
    # on a retry. When the command never launched (OSError out of the
    # runner), nothing ran; memoizing that undecided record froze an
    # infrastructure glitch for every later gate on the same bytes.
    import capybase.verification as verification

    calls = [0]
    real_run = verification._run_shell_tree

    def _fail_once(cmd, cwd, timeout, env=None, lift_as_limit=False):
        calls[0] += 1
        if calls[0] == 1:
            raise OSError("fork: Resource temporarily unavailable")
        return real_run(
            cmd, cwd=cwd, timeout=timeout, env=env,
            lift_as_limit=lift_as_limit)

    monkeypatch.setattr(verification, "_run_shell_tree", _fail_once)
    repo = _counting_repo(tmp_path)
    orch, result, ok1, events1 = _gate(
        repo, suite=f"echo {OK_LINE}", suite_ok=OK_LINE)
    assert ok1 is False and events1[0]["outcome"] == "undecided"
    assert calls[0] == 1

    # Second gate on the exact same content must launch the suite rather
    # than replaying the undecided launch failure.
    ok2 = orch._run_suite_stage(
        result, cmd=f"echo {OK_LINE}", merged_paths=["a.py"])
    assert calls[0] == 2
    assert ok2 is True and result.tests_passed is True


def test_a_timed_out_suite_keeps_the_tests_own_last_words(tmp_path):
    # The record says where the suite stood when its budget ran out. The
    # two streams were concatenated and the end kept: compiler notes on
    # stderr outlasted the tests' output, and a suite whose tests had
    # been running read as one still compiling.
    repo = _counting_repo(tmp_path)
    notes = "".join(f"src/test_{i}.c:10:1: note: declared here\n"
                    for i in range(40))
    orch, result, ok, events = _gate(
        repo,
        suite="printf 'running a_test ... ok\\nrunning b_test ... '; "
              f"printf '{notes}' >&2; sleep 20",
        suite_ok=OK_LINE, timeout=1)
    (event,) = events
    assert event["outcome"] == "timeout"
    assert event["tail"].startswith(
        "running a_test ... ok\nrunning b_test ... ")
    assert event["tail"].rstrip().endswith("note: declared here")
    # the row lifts this tail's last 600 characters: both ends fit
    assert len(event["tail"]) <= 600


def test_an_aborted_suite_keeps_the_errors_first_line(tmp_path):
    # A driver that aborts names its error once, at the head of stderr,
    # above its stack and its own summary. The record kept the stream's
    # end: the stack and the summary survived and the error did not
    # (sqlite-history-0053: the row could not say what failed).
    repo = _counting_repo(tmp_path)
    times = "".join(f"Time: t{i:03d}.test {i} ms\n" for i in range(30))
    err = ("snapshot.test: no such option: SNAPSHOT\n"
           "    while executing\n"
           "\"run_test_suite extraquick\"\n"
           "    (file \"./a/long/path/to/the/test/extraquick.test\" line 14)\n"
           "make: *** [Makefile:1087: quicktest] Error 1\n")
    assert len(err) > 190
    orch, result, ok, events = _gate(
        repo,
        suite=f"printf '{times}'; printf '{err}' >&2; exit 2",
        suite_ok=OK_LINE)
    (event,) = events
    assert event["outcome"] == "fail"
    assert "snapshot.test: no such option: SNAPSHOT" in event["tail"]
    assert event["tail"].rstrip().endswith("Error 1")
    # still inside what the row lifts
    assert len(event["tail"]) <= 600


def test_an_aborted_suite_keeps_the_error_below_the_build_s_notes(tmp_path):
    # A suite command that builds before it runs prints the compiler's
    # notes first and its abort below them. The head of the stream is a
    # note; the error is the first line of the stream's last block
    # (sqlite-history-0053, the third run: the record kept a note in
    # test_fs.c and cut the Tcl error).
    repo = _counting_repo(tmp_path)
    times = "".join(f"Time: t{i:03d}.test {i} ms\n" for i in range(30))
    notes = "".join(f"src/test_{i}.c:10:5: warning: unused variable q{i}\n"
                    for i in range(8))
    err = (notes + "\n"
           "snapshot.test: no such option: SNAPSHOT\n"
           "    while executing\n"
           "\"run_test_suite extraquick\"\n"
           "    (file \"./a/long/path/to/the/test/extraquick.test\" line 14)\n"
           "make: *** [Makefile:1087: quicktest] Error 1\n")
    orch, result, ok, events = _gate(
        repo,
        suite=f"printf '{times}'; printf '{err}' >&2; exit 2",
        suite_ok=OK_LINE)
    (event,) = events
    assert event["outcome"] == "fail"
    assert "snapshot.test: no such option: SNAPSHOT" in event["tail"]
    assert "warning: unused variable" not in event["tail"]
    assert event["tail"].rstrip().endswith("Error 1")
    assert len(event["tail"]) <= 600


def test_the_suite_runs_once_per_content(tmp_path):
    repo = _counting_repo(tmp_path)
    orch = _orch(repo, suite=f"echo run >> runs.log; echo {OK_LINE}",
                 suite_ok=OK_LINE)
    first = orch._run_tests("pre_continue", StepResult(step_index=1))
    second = orch._run_tests("pre_continue", StepResult(step_index=1))
    assert first is True and second is True
    events = [e.payload for e in orch.journal.read_events()
              if e.event_type == "suite_gate"]
    assert _runs(repo) == 1
    assert [(e["outcome"], e.get("reused"), e["duration_s"])
            for e in events] == [
        ("pass", None, events[0]["duration_s"]),
        ("pass", f"session:{events[0]['content_sha']}", 0.0)]
    assert events[0]["content_sha"] == events[1]["content_sha"]


def test_new_content_runs_the_suite_again(tmp_path):
    repo = _counting_repo(tmp_path)
    orch = _orch(repo, suite=f"echo run >> runs.log; echo {OK_LINE}",
                 suite_ok=OK_LINE)
    orch._run_tests("pre_continue", StepResult(step_index=1))
    (repo / "a.txt").write_text("two\n")
    git(repo, "add", "a.txt")
    orch._run_tests("pre_continue", StepResult(step_index=1))
    events = [e.payload for e in orch.journal.read_events()
              if e.event_type == "suite_gate"]
    assert _runs(repo) == 2
    assert [e["content_sha"] for e in events][0] != [e["content_sha"]
                                                     for e in events][1]
    assert not any(e.get("reused") for e in events)


def test_a_failed_verdict_and_its_feedback_are_replayed_on_the_same_content(
        tmp_path):
    repo = _counting_repo(tmp_path)
    orch = _orch(repo, suite="echo run >> runs.log; "
                            "printf 'not ok 1 - a_test\\n'; exit 1",
                 suite_ok=OK_LINE)
    orch._run_tests("pre_continue", StepResult(step_index=1))
    # the chains' inputs are cleared, as a later stage of the step would
    orch._last_causal_delta = None
    orch._last_tests_compiler_indictment = False
    orch._last_attributed_merge_errors = []
    result = StepResult(step_index=1)
    assert orch._run_tests("pre_continue", result) is False
    assert _runs(repo) == 1                  # the suite did not run again
    assert orch._last_tests_compiler_indictment is True
    (root,) = orch._last_causal_delta.root_new_diagnostics
    assert root.symbol == "a_test"
    assert orch._last_attributed_merge_errors == ["test failed: a_test"]
    assert result.tests_passed is False


def test_no_suite_configured_leaves_the_gate_as_it_was(tmp_path):
    repo = _counting_repo(tmp_path)
    orch, result, ok, events = _gate(repo)
    assert ok is True and events == []
    orch, result, ok, events = _gate(repo, pre_continue="false")
    assert ok is False and events == []


def test_a_required_gate_with_no_command_names_no_build_that_ran(tmp_path):
    """`tests.required` is set and the label's command is not: the stage
    has no verdict and returns False. It wrote nothing, so the words an
    earlier gate's stage left stood as this gate's build words, and a
    suite failure here was relabelled as a build failure first — the
    reopen rungs enter on the suite's reason alone and declined, and the
    side probe showed the model another step's words as the reason the
    side failed."""
    repo = _counting_repo(tmp_path)
    orch = _orch(repo, pre_continue="false")          # no suite at this gate
    first = StepResult(step_index=1)
    assert orch._run_tests("pre_continue", first) is False
    assert orch._last_test_verdict                   # the build's own words
    # the later gate: required, no build command, a suite that fails
    orch.config.tests.required = True
    orch.config.tests.pre_continue = None
    orch.config.tests.suite = "printf 'not ok 1 - a_test\\n'; exit 1"
    orch.config.tests.suite_ok = OK_LINE
    second = StepResult(step_index=2)
    first.tests_passed = False
    assert orch._run_tests("pre_continue", second) is False
    assert orch._last_gate_reason == "suite gate failed: test failed: a_test"
    events = [e.payload for e in orch.journal.read_events()
              if e.event_type == "suite_gate"]
    assert [e["outcome"] for e in events] == ["fail"]
    assert second.tests_passed is False       # the suite's verdict, this gate's


def test_a_gate_whose_stage_ran_nothing_leaves_no_state_from_the_gate_before(
        tmp_path):
    """The reset a gate opens with cleared the suite verdict and the
    build-first label. The gate before's raw error lines, its command, its
    attributed list, its causal delta and its continuity regressions stood:
    a required gate with no command fires none of the arms that write them,
    and the seam capture and the blame screen read the earlier gate's words
    as this gate's. Every gate starts with the whole verdict empty."""
    repo = _counting_repo(tmp_path)
    orch = _orch(repo, pre_continue="false")          # no suite at this gate
    first = StepResult(step_index=1)
    assert orch._run_tests("pre_continue", first) is False
    # what the gate before left, as its own arms write it
    orch._last_gate_error_lines = ["src/a.c:9:1: error: the gate before"]
    orch._last_gate_cmd = "the gate before's command"
    orch._last_attributed_merge_errors = ["the gate before's error"]
    orch._last_continuity_regressions = ["test failed: before"]
    # the later gate: required, no build command, no suite — nothing runs
    orch.config.tests.required = True
    orch.config.tests.pre_continue = None
    second = StepResult(step_index=2)
    first.tests_passed = False
    assert orch._run_tests("pre_continue", second) is False
    assert orch._last_gate_error_lines is None
    assert orch._last_gate_cmd is None
    assert orch._last_attributed_merge_errors == []
    assert orch._last_causal_delta is None
    assert orch._last_continuity_regressions == []

def _merging_repo(tmp_path: Path) -> Path:
    """A repo whose build compiles one file; the file in the worktree
    does not compile, and it is the file the step resolved."""
    repo = _counting_repo(tmp_path)
    (repo / "src").mkdir()
    (repo / "src" / "x.c").write_text("int f(void) { return 1; }\n")
    (repo / "Makefile").write_text("all:\n\tcc -c src/x.c -o /dev/null\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "a build")
    (repo / "src" / "x.c").write_text("int f(void) { return nope; }\n")
    return repo


def test_a_build_failure_that_indicts_the_candidate_runs_no_suite(tmp_path):
    """The compiler names the file the step resolved: that evidence has
    engaged the repair ladder, and it stands — the suite is not run on a
    tree that does not build."""
    repo = _merging_repo(tmp_path)
    orch = _orch(repo, pre_continue="make",
                 suite=f"echo run >> runs.log; echo {OK_LINE}", suite_ok=OK_LINE)
    result = StepResult(step_index=1)
    result.units_by_path["src/x.c"] = []
    assert orch._run_tests("pre_continue", result) is False
    assert orch._last_tests_compiler_indictment is True
    events = [e.payload for e in orch.journal.read_events()
              if e.event_type == "suite_gate"]
    assert events == [] and _runs(repo) == 0


def test_a_build_failure_nothing_attributed_is_judged_by_the_suite(tmp_path):
    """The build failed without evidence against the merge. Under the
    trial program's advisory gate the step used to be carried through
    that failure; the suite judges it now, and its failure engages the
    repair ladder as a suite failure does."""
    repo = _counting_repo(tmp_path)
    orch, result, ok, events = _gate(
        repo, pre_continue="false",
        suite="echo run >> runs.log; printf 'not ok 1 - a_test\\n'; exit 1",
        suite_ok=OK_LINE)
    assert ok is False and _runs(repo) == 1
    assert [e["outcome"] for e in events] == ["fail"]
    assert orch._last_tests_compiler_indictment is True
    (root,) = orch._last_causal_delta.root_new_diagnostics
    assert root.symbol == "a_test"
    # The build failure comes first: the suite judged a tree whose build
    # failed, and the reason names the cause in the build's own words
    # before the suite's.
    assert orch._last_gate_reason == (
        "pre-continue build failed: test command failed (rc=1); the suite "
        "stage failed on the same tree: suite gate failed: test failed: "
        "a_test")


def test_a_build_that_continued_as_the_pristine_target_fails_is_named_first(
        tmp_path):
    """A build that fails as the pristine target does continues the gate on
    degraded evidence, and the suite then judges the same tree. The
    build's failure stands on every candidate too: the reason names it
    first, with what made the gate continue."""
    repo = _counting_repo(tmp_path)
    orch, result, ok, events = _gate(
        repo, pre_continue="sh -c \"echo 'other/z.cpp:1:1: error: boom' "
                           "&2; exit 1\"",
        suite="echo run >> runs.log; printf 'not ok 1 - a_test\\n'; exit 1",
        suite_ok=OK_LINE)
    assert ok is False and _runs(repo) == 1
    assert any(e.event_type == "causal_gate_continue"
               for e in orch.journal.read_events())
    reason = orch._last_gate_reason
    assert reason.startswith("pre-continue build failed: ")
    assert "no new regression vs the pristine target (degraded evidence)" \
        in reason
    assert reason.endswith("the suite stage failed on the same tree: "
                           "suite gate failed: test failed: a_test")


def test_a_build_failure_the_suite_judged_opens_neither_reopen_rung(
        tmp_path):
    """Both reopen rungs ask the model about a suite that failed on a build
    that passed. After a build failure the suite also judged, that is not
    what happened, and every candidate faced the same failing gate: the
    reason names the build first, and each rung declines on it before any
    ask, a probe or a journal line."""
    from capybase.composition_reopen import try_reopen_composed
    from capybase.side_take_reopen import try_reopen_side_taken
    from tests.test_side_take_reopen import CUR, _result, _take, _unit

    repo = _counting_repo(tmp_path)
    orch, result, ok, events = _gate(
        repo, pre_continue="false",
        suite="echo run >> runs.log; printf 'not ok 1 - a_test\\n'; exit 1",
        suite_ok=OK_LINE)
    assert ok is False
    # a unit one side of which was taken verbatim stands: the side-take
    # rung would have work, were its premise met
    result = _result(_take(_unit(), CUR, "current"))
    orch._seam_entry_reason = orch._last_gate_reason
    before = len(orch.journal.read_events())
    assert try_reopen_side_taken(orch, result) is False
    assert try_reopen_composed(orch, result) is False
    assert len(orch.journal.read_events()) == before


def test_a_passing_suite_does_not_turn_a_failed_build_into_a_pass(tmp_path):
    """The gate has two stages: a tree whose build failed has failed the
    gate, whatever the suite says. The suite's pass is kept — the step is
    carried through an advisory failure, and is not left unverified."""
    repo = _counting_repo(tmp_path)
    orch, result, ok, events = _gate(
        repo, pre_continue="false",
        suite=f"echo run >> runs.log; echo {OK_LINE}", suite_ok=OK_LINE)
    assert ok is False and _runs(repo) == 1
    assert [e["outcome"] for e in events] == ["pass"]
    assert orch._last_tests_compiler_indictment is False
    assert orch._last_causal_delta is None
    assert result.tests_passed is True


def test_the_stage_runs_the_suite_through_a_shell_under_the_lift():
    import inspect

    from capybase.test_execution import TestExecutionMixin
    src = inspect.getsource(TestExecutionMixin._run_suite_stage)
    assert "lift_as_limit=True" in src
    # the label's command still goes through the gate's own runner
    assert "self._run_test_command(cmd, cwd=test_cwd)" in inspect.getsource(
        TestExecutionMixin._run_command_stage)


# ---------------------------------------------------------------------------
# end to end: the gate inside a conflicted rebase
# ---------------------------------------------------------------------------

SUITE = f"python3 caller.py && echo {OK_LINE}"


def _config() -> Config:
    cfg = Config()
    cfg.model.model = "fake"
    cfg.tests.required = False
    cfg.tests.pre_continue = "true"          # this tree has no build
    cfg.tests.final = "true"
    cfg.tests.suite = SUITE
    cfg.tests.suite_ok = OK_LINE
    cfg.future.enable_source_portfolio = False
    return cfg


def _suite_outcomes(report) -> list:
    return [e["payload"]["outcome"] for e in _journal(report)
            if e["event_type"] == "suite_gate"]


def test_a_suite_failure_is_repaired_before_the_commit(tmp_path):
    """The model's merge leaves a caller on the old name. Nothing builds
    this tree, so only the suite sees it. It fails, names the stale call,
    the causal chain repairs the caller, and the re-gate runs the suite
    again — on the repaired content — before the commit is accepted."""
    repo = _golden_repo(tmp_path, "suite")
    report = run_candidate_rebase(
        _config(), repo, "main",
        resolution_engine=ResolutionEngine(
            _config().model, client=ConflictThenRepairClient()))
    assert report.would_succeed, report.summary()
    events = _journal(report)
    kinds = [e["event_type"] for e in events]
    assert _suite_outcomes(report) == ["fail", "pass"]
    assert "causal_repair_succeeded" in kinds
    round_ev = next(e for e in events
                    if e["event_type"] == "causal_repair_round")
    assert round_ev["payload"]["applications"][0]["file"] == "caller.py"
    runs = [e["payload"] for e in events if e["event_type"] == "suite_gate"]
    assert runs[0]["content_sha"] != runs[1]["content_sha"]
    assert not any(r.get("reused") for r in runs)
    # the promoted branch carries the repair (the worktree may sit on the
    # pre-promotion checkout), as in the causal loop's own golden fixture
    from capybase.candidate_ref import promote_candidate
    assert promote_candidate(repo, approve=True).promoted
    text = git(repo, "show", "feat:caller.py").stdout
    assert text.count("GetDefaultDatabase") == 1
    assert "CurrentDefaultDatabase" not in text


def test_a_suite_failure_no_chain_answers_escalates_with_the_suite_named(
        tmp_path):
    repo = _golden_repo_stalled(tmp_path, "suite-stall")

    def _text(s):
        from capybase.adapters.llm_openai import LLMResponse
        return LLMResponse(text=s)

    class GarbageRepairs(ConflictThenRepairClient):
        def complete(self, messages, *, model, temperature, max_tokens,
                     json_mode):
            prompt = messages[-1]["content"] if messages else ""
            if "NOT a re-merge" in prompt:
                return _text("garbage {")
            return _text(json.dumps({
                "resolved_text": "    def dflt(self):\n        return 'x'",
                "explanation": "merge", "self_reported_confidence": 0.9}))

    report = run_candidate_rebase(
        _config(), repo, "main",
        resolution_engine=ResolutionEngine(
            _config().model, client=GarbageRepairs()))
    assert not report.would_succeed and report.escalated
    assert _suite_outcomes(report) and set(_suite_outcomes(report)) == {"fail"}
    assert report.reason.startswith("suite gate failed:"), report.reason


def test_a_build_failure_the_suite_also_judged_escalates_with_the_build_named(
        tmp_path):
    """End to end: the build fails and indicts nobody, the suite fails on
    the same tree, and no repair answers. The step escalates with the build
    failure first and the suite's words after it — and neither reopen rung
    asked, since each speaks of a build that passed."""
    repo = _golden_repo_stalled(tmp_path, "build-then-suite")

    def _text(s):
        from capybase.adapters.llm_openai import LLMResponse
        return LLMResponse(text=s)

    class GarbageRepairs(ConflictThenRepairClient):
        def complete(self, messages, *, model, temperature, max_tokens,
                     json_mode):
            prompt = messages[-1]["content"] if messages else ""
            if "NOT a re-merge" in prompt:
                return _text("garbage {")
            return _text(json.dumps({
                "resolved_text": "    def dflt(self):\n        return 'x'",
                "explanation": "merge", "self_reported_confidence": 0.9}))

    cfg = _config()
    cfg.tests.pre_continue = "false"          # fails, and names no file
    report = run_candidate_rebase(
        cfg, repo, "main",
        resolution_engine=ResolutionEngine(
            cfg.model, client=GarbageRepairs()))
    assert report.escalated and not report.would_succeed
    assert set(_suite_outcomes(report)) == {"fail"}
    assert report.reason.startswith("pre-continue build failed"), report.reason
    assert "the suite stage failed on the same tree: suite gate failed:" \
        in report.reason


def test_a_zero_exit_that_proves_nothing_never_continues(tmp_path):
    """A correct merge makes the caller run cleanly — but the suite's
    command prints no success line, so the gate has no verdict it can
    pass on. The step escalates; it is never read as green. The stall
    fork may probe a side meanwhile (a fresh content, a fresh run); the
    reason still names the step's own verdict, not a probe's."""

    class CleanClient(ConflictThenRepairClient):
        def complete(self, messages, *, model, temperature, max_tokens,
                     json_mode):
            from capybase.adapters.llm_openai import LLMResponse
            return LLMResponse(text=json.dumps({
                "resolved_text": ("    def CurrentDefaultDatabase(self):\n"
                                  "        return 'default'"),
                "explanation": "merge", "self_reported_confidence": 0.9}))

    cfg = _config()
    cfg.tests.suite = "python3 caller.py"     # no success line printed
    repo = _golden_repo(tmp_path, "suite-undecided")
    report = run_candidate_rebase(
        cfg, repo, "main",
        resolution_engine=ResolutionEngine(cfg.model, client=CleanClient()))
    assert not report.would_succeed and report.escalated
    assert _suite_outcomes(report)[0] == "undecided"
    assert "pass" not in _suite_outcomes(report)
    assert "success line" in report.reason, report.reason


def test_without_a_suite_the_gate_is_the_command_alone(tmp_path):
    cfg = _config()
    cfg.tests.suite = None
    repo = _golden_repo(tmp_path, "no-suite")
    report = run_candidate_rebase(
        cfg, repo, "main",
        resolution_engine=ResolutionEngine(
            cfg.model, client=ConflictThenRepairClient()))
    assert _suite_outcomes(report) == []


def test_the_run_loop_names_the_stage_in_its_escalation_reason():
    import inspect

    from capybase.orchestrator import Orchestrator
    src = inspect.getsource(Orchestrator._run_inner)
    entry = src.index("self._seam_entry_diagnostics = ")
    assert "self._seam_entry_reason = getattr(" in src[entry:entry + 600]
    # the indictment is captured beside the reason: a rung's declined
    # re-gate rewrites the live flag, and the reason is composed after
    # every rung has run
    i = src.index("self._seam_entry_reason = getattr(")
    assert "self._seam_entry_indicted = bool(" in src[i:i + 400]
    # the advisory arm reads that capture, never the live flag
    i = src.index('"pre-continue tests failed"')
    arm = src[i:i + 400]
    assert 'getattr(self, "_seam_entry_indicted", False)' in arm
    assert '"_seam_entry_reason", None) or (' in arm
    assert "compiler authority: pre-continue build failed" in arm
    assert "_last_tests_compiler_indictment" not in arm


def test_the_suite_stages_reason_is_named_once():
    """The suite stage writes its reason behind a prefix, and the two reopen
    rungs fire on that prefix. It is the stage's own constant and both
    rungs read it: a wording changed at one end and not the other would
    silence the rungs."""
    import inspect

    from capybase import composition_reopen, side_take_reopen, test_execution
    assert test_execution.SUITE_FAILED == "suite gate failed"
    assert composition_reopen.SUITE_FAILED is test_execution.SUITE_FAILED
    assert side_take_reopen.SUITE_FAILED is test_execution.SUITE_FAILED
    # the stage writes that constant; it has no second spelling of it
    assert inspect.getsource(test_execution).count('"suite gate failed"') == 1


def test_the_verdict_is_one_thing_taken_and_put_back():
    """The gate's verdict is eight loose attributes and every gate rewrites
    them. One tuple names them; a rung takes them as a whole and puts them
    back as a whole. The continuity regressions are one of them: every
    command-stage gate sets them, and a rung that re-gates a candidate and
    puts its bytes back left the candidate's regressions standing as the
    shipped tree's."""
    from capybase.test_execution import GATE_STASH_KEYS, gate_restore, gate_stash
    from tests.gate_verdict import gate_said

    orch = SimpleNamespace(step=1, _last_continuity_regressions=["test_tree"])
    gate_said(orch, "a.c:1:1: error: the tree's own failure")
    entry = gate_stash(orch)
    assert set(entry) == set(GATE_STASH_KEYS) and len(GATE_STASH_KEYS) == 8
    assert entry["_last_gate_error_lines"] == ["a.c:1:1: error: the tree's own failure"]
    assert entry["_last_tests_compiler_indictment"] is True
    assert entry["_last_gate_cmd"] == "true"
    assert entry["_last_continuity_regressions"] == ["test_tree"]
    gate_said(orch, "b.c:9:9: error: a re-gate's")
    orch._last_continuity_regressions = ["test_candidate"]
    assert gate_stash(orch) != entry
    gate_restore(orch, entry)
    assert gate_stash(orch) == entry
    assert orch._last_continuity_regressions == ["test_tree"]
    # an orchestrator that carries none of them yet is stashed as None and
    # put back as None: every reader of the family reads either the same
    bare = SimpleNamespace()
    absent = gate_stash(bare)
    gate_restore(bare, absent)
    assert gate_stash(bare) == absent and set(absent.values()) == {None}


def test_every_command_stage_gate_sets_the_continuity_regressions():
    """The regressions are the drift detector's primary signal, and it
    reads them after the gate. The write sits in the one place every
    command-stage gate ends, and names the stashed attribute."""
    import inspect

    from capybase import test_execution
    src = inspect.getsource(test_execution)
    assert "self._last_continuity_regressions = list(regressions)" in src
    assert "_last_continuity_regressions" in test_execution.GATE_STASH_KEYS


def _is_a_reset(value) -> bool:
    """An assignment that only clears: None, an empty list, ``list()``."""
    import ast

    if value is None:
        return True
    if isinstance(value, ast.Constant) and value.value is None:
        return True
    if isinstance(value, ast.List) and not value.elts:
        return True
    return (isinstance(value, ast.Call) and isinstance(value.func, ast.Name)
            and value.func.id == "list" and not value.args)


def test_no_verdict_attribute_is_read_that_nothing_writes():
    """Five readers took a gate attribute first that no gate ever wrote —
    only stand-in orchestrators in the tests set it — so every live read
    fell to the next arm, and the tests exercised a path production never
    takes. The census reads every module of the package: an attribute the
    gate family names, read through getattr, has an assignment somewhere
    that gives it more than a reset."""
    import ast
    from pathlib import Path

    import capybase
    read: dict[str, list[str]] = {}
    written: set[str] = set()
    for path in sorted(Path(capybase.__file__).parent.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if (isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Name)
                    and node.func.id == "getattr" and len(node.args) >= 2
                    and isinstance(node.args[1], ast.Constant)
                    and isinstance(node.args[1].value, str)
                    and node.args[1].value.startswith("_last_")):
                read.setdefault(node.args[1].value, []).append(
                    f"{path.name}:{node.lineno}")
            if isinstance(node, (ast.Assign, ast.AnnAssign)):
                targets = (node.targets if isinstance(node, ast.Assign)
                           else [node.target])
                for target in targets:
                    if isinstance(target, ast.Attribute) and not _is_a_reset(
                            getattr(node, "value", None)):
                        written.add(target.attr)
    dead = {name: seats for name, seats in read.items()
            if name not in written}
    assert dead == {}
