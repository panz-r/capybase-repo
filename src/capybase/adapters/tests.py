"""Test-command runner.

Runs the configured pre-continue / final test command (e.g. ``pytest``) in
the repo, with a timeout, and answers with a structured result — never
raises: no launcher failure escapes ``run()`` (an unparseable command, an
empty command, a missing binary, a spawn refusal and a timeout all come
back as a structured ``TestRunResult`` the orchestrator journals and
feeds to risk policy).

The result carries a parsed :class:`~capybase.test_output.TestVerdict` so the
orchestrator can act on *what happened* (transient lock contention vs. a real
compile error vs. a test failure) rather than the bare return code.
"""

from __future__ import annotations

import math
import os
import shlex
import subprocess
from dataclasses import dataclass, field

from capybase.git_backend import GitBackend
from capybase.test_output import TestVerdict, classify_test_output


@dataclass
class TestRunResult:
    passed: bool
    returncode: int
    stdout: str
    stderr: str
    command: str
    timed_out: bool = False
    # The parsed verdict (cargo/pytest output classification). Set by run();
    # an empty TestVerdict (kind "unknown") when parsing didn't run.
    verdict: TestVerdict = field(default_factory=lambda: TestVerdict(kind="unknown"))


class TestRunner:
    def __init__(self, git: GitBackend, *, timeout_seconds: int = 300) -> None:
        self.git = git
        # RR26-26: the timeout must be a finite positive number — a
        # NaN crashed communicate() with a ValueError that escapes the
        # TimeoutExpired handler, and 0/negative timed out every VALID
        # run at once (probe: `echo hello` read as timed_out=True).
        # A degenerate value reads as "no configured opinion": the
        # documented default carries. The value rides WITHOUT an
        # int() cast — communicate accepts floats, and the cast
        # truncated a sub-second timeout (0.5s) to 0, the immediate
        # false-timeout this fix exists to prevent (review's catch).
        if (isinstance(timeout_seconds, bool)
                or not isinstance(timeout_seconds, (int, float))
                or not math.isfinite(timeout_seconds)
                or timeout_seconds <= 0):
            self.timeout = 300
        else:
            self.timeout = timeout_seconds

    def run(self, command: str, *, cwd: str | None = None) -> TestRunResult:
        # RR26-26: the module's own contract is that NO launcher
        # failure escapes run() — shlex.split sat OUTSIDE every try and
        # an unclosed quote crashed the rebase run outright (probe:
        # ValueError 'No closing quotation'), leaving the worktree and
        # run locks behind. The structured unknown verdict, same as the
        # empty-command and not-found arms — the orchestrator's
        # verdict-aware path surfaces the malformed command.
        try:
            argv = shlex.split(command)
        except ValueError as exc:
            return TestRunResult(
                passed=False,
                returncode=-1,
                stdout="",
                stderr=f"command parse error: {exc}",
                command=command,
                verdict=TestVerdict(
                    kind="unknown", tool="",
                    summary=f"test command unparseable: {exc}",
                ),
            )
        # RR19-58: an empty/whitespace command (an unset config value)
        # crashed Popen with IndexError — the structured unknown verdict,
        # same as the not-found arm below, so the orchestrator's
        # verdict-aware path surfaces the configuration problem.
        if not argv:
            return TestRunResult(
                passed=False,
                returncode=-1,
                stdout="",
                stderr="empty test command",
                command=command,
                verdict=TestVerdict(
                    kind="unknown", tool="",
                    summary="empty test command",
                ),
            )
        # s27-74 (ninth pass): reap the WHOLE process tree on timeout —
        # subprocess.run(timeout=...) kills only the direct child, and a
        # test suite that spawns servers/daemons (pytest fixtures, cargo
        # test binaries) leaves orphans holding ports/locks; the next
        # attempt then fails "address already in use" permanently. Same
        # session+killpg pattern as verification.py's build-command runner.
        import signal
        try:
            proc = subprocess.Popen(
                argv,
                # RR37-50 (s27-85 at the spawn): an interactive test
                # command (pytest --pdb, a suite calling input())
                # inherited the orchestrator's terminal and degraded a
                # real verdict to a timeout
                stdin=subprocess.DEVNULL,
                cwd=cwd or str(self.git.repo),
                # R35: BINARY pipes — the capture is the shared capped
                # reader below (R34-F1/F1b's law: unbounded communicate()
                # OOM'd the host at 16-24GB on firehose children — the
                # php session gates; byte reads so trickle children
                # cannot park the deadline). The RR19-58 decode concern
                # lives in the reader's errors="replace".
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                start_new_session=True,
            )
        except FileNotFoundError as exc:
            # The command itself wasn't found (e.g. pytest missing in a Rust
            # repo). classify as unknown so the orchestrator's verdict-aware
            # path surfaces the real problem rather than a bare "tests failed".
            err = str(exc)
            return TestRunResult(
                passed=False,
                returncode=-1,
                stdout="",
                stderr=err,
                command=command,
                verdict=TestVerdict(
                    kind="unknown", tool="",
                    summary=f"test command not found: {err}",
                ),
            )
        except PermissionError as exc:
            # RR22-30: a present-but-unexecutable runner (chmod -x on a
            # checked-in script) crashed the whole rebase run out of
            # run() — a structured failed verdict, never an escape.
            err = str(exc)
            return TestRunResult(
                passed=False,
                returncode=-1,
                stdout="",
                stderr=err,
                command=command,
                verdict=TestVerdict(
                    kind="unknown", tool="",
                    summary=f"test command not executable: {err}",
                ),
            )
        except OSError as exc:
            # RR22-30: ENOEXEC (bad ELF header, missing shebang
            # interpreter, architecture mismatch) — same structured
            # decline, the launcher's own failure named.
            err = str(exc)
            return TestRunResult(
                passed=False,
                returncode=-1,
                stdout="",
                stderr=err,
                command=command,
                verdict=TestVerdict(
                    kind="unknown", tool="",
                    summary=f"test command failed to start: {exc}",
                ),
            )
        import time as _tests_time
        from capybase.verification import capped_communicate
        # RR30-41: bound up front — the first capped_communicate can
        # itself raise TimeoutExpired (a pipes-open hang), and the
        # killpg leg's append must not NameError on an unbound head.
        out, err = "", ""
        try:
            _deadline = _tests_time.monotonic() + self.timeout
            out, err = capped_communicate(
                proc, command, self.timeout, _deadline)
            if hasattr(proc, "wait"):
                # RR29-02: capped_communicate returns the moment both
                # pipes hit EOF — its deadline dies with it. A child
                # that closes its pipes and hangs (detaching launch
                # tools, stuck cleanup) used to park this wait forever:
                # no verdict, no killpg — the exact child class the
                # deadline exists for (the old communicate(timeout=)
                # waited the child under it). The REMAINING budget
                # covers the wait; expiry routes into the killpg leg.
                proc.wait(timeout=max(0.0, _deadline
                                       - _tests_time.monotonic()))
            returncode = proc.returncode
        except subprocess.TimeoutExpired as _te:
            # RR31-22: the exception's payload APPENDS, never replaces —
            # two raise sites reach this handler with different heads:
            # the FIRST communicate itself timing out (pipes-open
            # child; capped_communicate's RR28-21 contract attaches the
            # output captured so far, and the pre-bind ("", "") head
            # would discard it) vs. a pipes-closed child hanging past
            # proc.wait (RR29-02 — the head is ALREADY in out/err from
            # the successful communicate and the wait's TimeoutExpired
            # carries no payload; a replace rebind would blank it, the
            # exact RR30-41 regression).
            out = (out or "") + (_te.stdout or "")
            err = (err or "") + (_te.stderr or "")
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                proc.kill()
            # RR30-41: APPEND, never replace — RR28-21's law at the
            # sibling runner (_run_shell_tree), verbatim: the pre-kill
            # head and the post-kill drain are the same pipes in
            # temporal order. The first capped_communicate only returns
            # when BOTH pipes hit EOF, so the child's complete failure
            # output (prints the verdict, closes pipes, hangs — the
            # exact class RR29-02 targets) is already IN out/err; the
            # old re-bind on the drained pipes got immediate EOF and
            # overwrote it with ("", "") — a real failure and a silent
            # hang became indistinguishable and classify_test_output
            # ran on zero diagnostics.
            try:
                _post_out, _post_err = capped_communicate(
                    proc, command, self.timeout,
                    _tests_time.monotonic() + 10)
                out = (out or "") + (_post_out or "")
                err = (err or "") + (_post_err or "")
            except subprocess.TimeoutExpired:
                # a grandchild that escaped the session holds the pipes —
                # close them rather than blocking run() forever (the
                # pre-kill head survives; only the drain is empty)
                proc.stdout.close()
                proc.stderr.close()
            # RR29-25: reap the SIGKILLed direct child (best-effort,
            # bounded) — the old communicate(timeout=10) waited it; the
            # port returned with a zombie per gate timeout in exactly
            # the long-lived session this runner serves.
            try:
                proc.wait(timeout=5)
            except Exception:  # noqa: BLE001 — reaping is best-effort
                pass
            return TestRunResult(
                passed=False,
                returncode=-1,
                stdout=out or "",
                stderr=err or "",
                command=command,
                timed_out=True,
                verdict=classify_test_output(
                    command, out or "", err or "", returncode=-1, timed_out=True
                ),
            )
        passed = returncode == 0
        verdict = classify_test_output(
            command, out, err, returncode=returncode
        )
        return TestRunResult(
            passed=passed,
            returncode=returncode,
            stdout=out,
            stderr=err,
            command=command,
            verdict=verdict,
        )
