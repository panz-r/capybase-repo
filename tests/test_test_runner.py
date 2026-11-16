"""Tests for the test runner's verdict-aware retry behavior.

The runner parses cargo/pytest output into a verdict and the orchestrator retries
on transient lock contention instead of aborting a correct rebase. These mock
subprocess (no real cargo) to drive the verdict → retry path.
"""

from __future__ import annotations

from unittest.mock import patch

from capybase.adapters.tests import TestRunner
from capybase.config import Config
from capybase.orchestrator import Orchestrator


class _Proc:
    """A fake Popen: communicate() returns the canned output (s27-74 —
    the runner drives Popen+communicate so a timeout can killpg the
    whole process tree)."""

    def __init__(self, rc: int, out: str, err: str):
        self._rc = rc
        self._out = out
        self._err = err
        self.pid = 0

    def communicate(self, timeout=None):
        self.returncode = self._rc
        return self._out, self._err

    def kill(self):
        pass


def _orch(repo) -> Orchestrator:
    return Orchestrator(Config(), repo=str(repo), out=lambda *_a, **_k: None)


def test_runner_parses_cargo_pass(repo):
    """A passing cargo run gets verdict kind=passed."""
    runner = TestRunner(_orch(repo).git)
    with patch("capybase.adapters.tests.subprocess.Popen") as mock:
        mock.return_value = _Proc(0, "test result: ok. 5 passed; 0 failed\n", "")
        r = runner.run("cargo test")
    assert r.passed
    assert r.verdict.kind == "passed"
    assert r.verdict.tool == "cargo"


def test_runner_parses_cargo_lock_contention(repo):
    """``Blocking waiting for file lock`` → verdict kind=lock_contention (transient)."""
    runner = TestRunner(_orch(repo).git)
    with patch("capybase.adapters.tests.subprocess.Popen") as mock:
        mock.return_value = _Proc(
            -1, "",
            "   Blocking waiting for file lock on build directory\n",
        )
        r = runner.run("cargo test")
    assert r.verdict.kind == "lock_contention"
    assert r.verdict.is_transient


def test_runner_parses_compile_error(repo):
    runner = TestRunner(_orch(repo).git)
    with patch("capybase.adapters.tests.subprocess.Popen") as mock:
        mock.return_value = _Proc(
            101, "",
            "error[E0433]: could not find `tools`\ncould not compile `x`\n",
        )
        r = runner.run("cargo test")
    assert not r.passed
    assert r.verdict.kind == "compile_error"


def test_orchestrator_retries_on_lock_contention_then_succeeds(repo):
    """Lock contention on the first two attempts, then success → no abort.

    The orchestrator should retry transient lock contention (bounded) rather
    than abort a correct rebase when another cargo process holds the build lock.
    """
    orch = _orch(repo)
    seq = [
        _Proc(-1, "", "   Blocking waiting for file lock on build directory\n"),  # retry
        _Proc(-1, "", "   Blocking waiting for file lock on build directory\n"),  # retry
        _Proc(0, "test result: ok. 5 passed\n", ""),  # success
    ]
    with patch("capybase.adapters.tests.subprocess.Popen", side_effect=seq), \
         patch("time.sleep"):  # don't actually backoff in the test
        run = orch._run_test_command("cargo test")
    assert run.passed
    assert run.verdict.kind == "passed"


def test_orchestrator_gives_up_after_max_lock_retries(repo):
    """Persistent lock contention exhausts retries → returns the (failed) run."""
    orch = _orch(repo)
    locked = _Proc(-1, "", "   Blocking waiting for file lock on build directory\n")
    with patch("capybase.adapters.tests.subprocess.Popen", return_value=locked), \
         patch("time.sleep"):
        run = orch._run_test_command("cargo test")
    assert not run.passed
    assert run.verdict.kind == "lock_contention"


def test_orchestrator_does_not_retry_non_transient_failure(repo):
    """A compile error is NOT retried (it's a real failure, not transient)."""
    orch = _orch(repo)
    with patch("capybase.adapters.tests.subprocess.Popen") as mock:
        mock.return_value = _Proc(
            101, "", "error[E0433]: could not find `tools`\ncould not compile\n"
        )
        run = orch._run_test_command("cargo test")
    assert mock.call_count == 1  # no retry
    assert run.verdict.kind == "compile_error"


def test_lock_verdict_requires_real_transient_phrasing():
    """s27-76: the ninth pass wired _PYTEST_LOCK_RE with the BROAD form —
    bare 'lock' matched 'blocked'/'block' in ordinary failing output and
    burned 3 full-suite retries on non-transient failures. Only real
    transient-resource phrasing classifies as contention now."""
    from capybase.test_output import classify_test_output
    v_fail = classify_test_output(
        "pytest", "FAILED test_blocked.py::test_block - assert 0\n",
        "", returncode=1)
    assert v_fail.kind == "failed"
    v_lock = classify_test_output(
        "pytest", "OSError: [Errno 98] address already in use\n",
        "", returncode=1)
    assert v_lock.kind == "lock_contention"
    assert v_lock.is_transient


def test_runner_never_retries_a_passed_run(repo):
    """s27-76: a passing run whose output merely CONTAINS transient-looking
    text must not burn retries."""
    from unittest.mock import patch
    orch = _orch(repo)
    ok = _Proc(0, "test_x.py::test_lock PASSED\n"
                   "warning: resource temporarily unavailable\n", "")
    with patch("capybase.adapters.tests.subprocess.Popen",
               return_value=ok) as mock:
        run = orch._run_test_command("pytest -q")
    assert run.passed
    assert mock.call_count == 1


def test_rr19_58_empty_command_and_binary_output_are_structured():
    """RR19-58 (fails pre-fix on both legs): an empty/whitespace command
    (an unset config value) crashed Popen with IndexError; and strict
    text decoding raised UnicodeDecodeError out of communicate() on
    binary output (a core dump, raw memory prints), skipping the killpg
    cleanup and leaking the whole process session as an orphaned daemon
    holding locks and ports. Both shapes now return structured results —
    the empty command an unknown verdict naming the configuration
    problem (the not-found arm's own pattern), the binary output
    replaced-encoding output that flows through the normal verdict
    path."""
    import subprocess as _sp
    from capybase.adapters.tests import TestRunner

    class _G:
        repo = _ISOLATED_REPO
    r = TestRunner(_G(), timeout_seconds=10)
    res = r.run("   ")
    assert res.passed is False
    assert res.verdict.kind == "unknown"
    assert "empty" in res.verdict.summary
    # binary output: a real subprocess printing non-UTF-8 bytes
    cmd = ("import sys; sys.stdout.buffer.write(b'ok\\xff\\xfe')"
           "; sys.stdout.flush()")
    import sys
    res2 = r.run(f"{sys.executable} -c {cmd!r}")
    assert res2.returncode == 0, res2
    assert res2.passed is True
    assert "\\ufffd" in res2.stdout or "ok" in res2.stdout  # replaced, decoded


def test_rr22_30_unexecutable_runner_is_a_verdict_not_a_crash(repo):
    """RR22-30 (fails pre-fix): Popen was guarded only against
    FileNotFoundError — a present-but-unexecutable runner (chmod -x)
    raised PermissionError and a bad ELF/shebang raised OSError,
    both escaping run() and crashing the rebase run. Each is now a
    structured failed TestRunResult with a named summary."""
    class _G:
        repo = _ISOLATED_REPO

    r = TestRunner(_G())
    with patch("subprocess.Popen",
               side_effect=PermissionError(
                   "[Errno 13] Permission denied: './scripts/test.sh'")):
        res = r.run("./scripts/test.sh")
    assert res.passed is False and res.returncode == -1
    assert "not executable" in res.verdict.summary

    with patch("subprocess.Popen",
               side_effect=OSError(
                   8, "Exec format error", "./tools/test.py")):
        res2 = r.run("./tools/test.py")
    assert res2.passed is False and res2.returncode == -1
    assert "failed to start" in res2.verdict.summary

    # control (green both sides): the not-found verdict unchanged
    with patch("subprocess.Popen",
               side_effect=FileNotFoundError("No such file: pytest")):
        res3 = r.run("pytest -q")
    assert "test command not found" in res3.verdict.summary


def test_rr26_26_unparseable_commands_decline_and_degenerate_timeouts_clamp():
    """RR26-26 (fails pre-fix on all three legs): (A) shlex.split sat
    OUTSIDE every try — an unclosed quote in the configured test
    command crashed run() with a bare ValueError, violating the
    module's own contract (no launcher failure escapes; RR19-58 and
    RR22-30 built exactly this wall for the empty-command, not-found,
    not-executable, and ENOEXEC arms). The unparseable command now
    returns the structured unknown verdict. (B) a NaN timeout crashed
    communicate() with a ValueError the TimeoutExpired handler never
    sees, and 0/negative timed out every VALID run at once (probe:
    `echo hello` read timed_out=True). A degenerate timeout reads as
    'no configured opinion' — the documented 300s default carries."""
    from capybase.adapters.tests import TestRunner

    class _Git:
        repo = _ISOLATED_REPO

    # Leg A: the unclosed quote declines structurally (pre-fix:
    # ValueError 'No closing quotation' escaped run())
    r = TestRunner(_Git()).run('pytest -k "unclosed_test')
    assert r.passed is False and r.returncode == -1
    assert r.verdict.kind == "unknown"
    assert "unparseable" in r.verdict.summary
    assert "No closing quotation" in r.stderr

    # Leg B: NaN and non-positive timeouts clamp to the default — a
    # passing echo is a PASS, not a timeout (pre-fix: NaN crashed
    # communicate, 0 read timed_out=True)
    for bad in (float("nan"), 0, -5, float("inf"), True, "soon"):
        runner = TestRunner(_Git(), timeout_seconds=bad)
        assert runner.timeout == 300, bad
        res = runner.run("echo hello")
        assert res.passed is True and res.timed_out is False
    # a genuine timeout still fires (the contract the clamp protects)
    slow = TestRunner(_Git(), timeout_seconds=1).run("sleep 5")
    assert slow.timed_out is True and slow.passed is False
    # review residual (fails pre-residual-fix): a SUB-SECOND float
    # timeout must NOT truncate to 0 (int(0.5) == 0 — the immediate
    # false-timeout this fix exists to prevent); it rides as-is and a
    # fast command completes under it
    sub = TestRunner(_Git(), timeout_seconds=0.5)
    assert sub.timeout == 0.5
    ok_sub = sub.run("echo subsecond")
    assert ok_sub.passed is True and ok_sub.timed_out is False
    # the empty-command arm is untouched (control)
    empty = TestRunner(_Git()).run("")
    assert empty.verdict.kind == "unknown"


# NEVER pin repo=_ISOLATED_REPO: git operations then create /tmp/.git, which
# pollutes the host's SHARED tmp ancestry for unrelated tooling (the
# api-gateway credential-boundary incident). An isolated per-module
# temp dir serves the same purpose. Defined at the file tail — test
# functions resolve it at call time.
import tempfile as _tmpfile_mod
_ISOLATED_REPO = _tmpfile_mod.mkdtemp(prefix="capybase-test-")
