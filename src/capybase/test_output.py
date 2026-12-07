"""Structured parsing of test-command output (cargo / pytest).

The orchestrator used to treat a test run as a bare ``returncode == 0`` boolean,
which conflates several genuinely different outcomes: a real test failure, a
compile error, a transient build-lock contention, a timeout, and a clean pass.
This module classifies the combined stdout+stderr of a test command into a
:class:`TestVerdict` so the orchestrator can act on *what happened* rather than
the exit code alone — notably retrying on transient lock contention instead of
aborting a correct rebase.

Pure functions over text; no I/O, no subprocess. Each parser recognizes its
tool's distinctive signals (cargo's ``Blocking waiting for file lock``,
``error[EXXXX]``, ``test result: FAILED.``; pytest's ``FAILED``/``ERROR``/
``error:``). Unknown tools fall back to a returncode-based verdict.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Literal

TestVerdictKind = Literal[
    "passed",        # tests ran and passed
    "failed",        # tests ran, at least one assertion failed
    "compile_error", # the build failed before tests could run
    "lock_contention", # transient: another process holds the build lock
    "timed_out",     # the run hit the wall-clock timeout
    "no_tests",      # the command ran but matched/ran no tests (inconclusive)
    "unknown",       # couldn't classify — caller falls back to returncode
]


@dataclass
class TestVerdict:
    """A classified test-run outcome parsed from stdout/stderr.

    ``kind`` drives the orchestrator's decision (retry on lock contention;
    report compile vs. test failures distinctly; pass on passed/no_tests).
    ``diagnostics`` carries the extracted signal lines (error codes, failed test
    names, the lock message) for the journal/bundle so the human sees *why*.
    """

    kind: TestVerdictKind
    tool: str = ""  # "cargo" | "pytest" | "" (unrecognized)
    diagnostics: list[str] = field(default_factory=list)
    # A one-line human summary suitable for the orchestrator's status output.
    summary: str = ""

    @property
    def is_transient(self) -> bool:
        """Whether the failure is transient and a retry is worthwhile.

        Lock contention is the canonical transient case: the merge is fine,
        another process just holds the build directory. Retrying (after a short
        backoff) is correct; aborting would reject a correct rebase.
        """
        return self.kind == "lock_contention"


# ---------------------------------------------------------------------------
# Cargo (cargo test / cargo check)
# ---------------------------------------------------------------------------

# ``Blocking waiting for file lock on build directory`` — cargo emits this to
# stderr while another cargo invocation holds the target/ lock. Transient.
_CARGO_LOCK_RE = re.compile(r"Blocking waiting for file lock", re.IGNORECASE)
# A compile error: ``error[E0433]: ...`` or a bare ``error: ...`` from rustc.
# Cargo's structured errors carry a bracketed code; bare ``error:`` is rarer but
# also indicates a build failure.
_CARGO_COMPILE_ERROR_RE = re.compile(r"^\s*error(?:\[[A-Z]\d+\])?:\s", re.MULTILINE)
# ``could not compile `crate` ...`` — cargo's build-abort line.
_CARGO_COULD_NOT_COMPILE_RE = re.compile(r"could not compile", re.IGNORECASE)
# The test-suite result line: ``test result: FAILED.`` / ``test result: ok.``.
# Multiple targets (lib/bin) each emit one; FAILED wins if any is present.
_CARGO_TEST_RESULT_RE = re.compile(r"test result:\s*(ok|FAILED|ignored)", re.IGNORECASE)


def parse_cargo(stdout: str, stderr: str, *, returncode: int) -> TestVerdict:
    """Classify cargo test/check output into a :class:`TestVerdict`.

    Precedence (first match wins):
      1. ``lock_contention`` — transient, always checked first so a build-lock
         never reads as a real failure.
      2. ``compile_error`` — the build failed (``error[E0XXX]`` / ``could not
         compile``); tests never ran. Distinct from a test failure because the
         cause is the merge not compiling, not a behavioral regression.
      3. ``failed`` — tests compiled and ran but at least one failed
         (``test result: FAILED.`` / a panic).
      4. ``passed`` — ``test result: ok.`` present and no failure.
      5. ``no_tests`` — cargo ran but emitted no ``test result:`` line (e.g. a
         ``cargo check`` that doesn't run tests, or zero tests collected).
      6. ``unknown`` — nothing recognized; the caller falls back to returncode.
    """
    combined = f"{stdout}\n{stderr}"
    diags: list[str] = []

    # RR34-33: the lock line is PROGRESS, not the verdict — a run
    # that waited on the lock, then ran and FAILED prints BOTH the
    # phrase and ``test result: FAILED.``; the old always-first
    # return reported the completed failure as transient (retries
    # burned, the real regression never named). The lock verdict
    # stands only when NO completion signal exists. R34 REVIEW
    # PASS: a COMPILE failure is a completed verdict too — it never
    # prints ``test result:``, so the round's ``test result:``-only
    # completion set still mislabeled a lock-waited run that then
    # failed to compile as transient (live-probed: lock phrase +
    # ``error[E0432]`` -> lock_contention); the compile signals
    # join the set and the downstream compile classification names
    # the real verdict.
    if _CARGO_LOCK_RE.search(combined) \
            and not _CARGO_TEST_RESULT_RE.search(combined) \
            and not _CARGO_COMPILE_ERROR_RE.search(combined) \
            and not _CARGO_COULD_NOT_COMPILE_RE.search(combined):
        diags.append("build directory is locked by another cargo process")
        return TestVerdict(
            kind="lock_contention", tool="cargo", diagnostics=diags,
            summary="transient: cargo build lock held by another process",
        )

    # Compile errors. Collect the distinctive error lines (capped) for the report.
    compile_errs = _CARGO_COMPILE_ERROR_RE.findall(combined)
    # RR37-35: the completion-signal veto the lock branch already
    # carries (RR34-33's law) — cargo prints a failing test's captured
    # stdout at column 0, and one `error:` line there (clap usage
    # errors) won the precedence: a behavioral regression read as
    # compile_error and the continuity diff was suppressed
    if (compile_errs or _CARGO_COULD_NOT_COMPILE_RE.search(combined)) \
            and not _CARGO_TEST_RESULT_RE.search(combined):
        # Extract up to 5 actual error lines for the journal/bundle.
        for line in combined.splitlines():
            if _CARGO_COMPILE_ERROR_RE.match(line):
                diags.append(line.strip())
            if len(diags) >= 5:
                break
        return TestVerdict(
            kind="compile_error", tool="cargo", diagnostics=diags,
            summary=f"cargo build failed: {len(compile_errs) or 1} compile error(s)",
        )

    # Test outcomes. FAILED dominates: any failing target means the suite failed.
    results = _CARGO_TEST_RESULT_RE.findall(combined)
    if any(r.strip().upper() == "FAILED" for r in results):
        # Extract panicked/failed test names if present. Match the per-test
        # ``... FAILED`` line (cargo's inline failure marker) and panics.
        for line in combined.splitlines():
            if "panicked at" in line or "... FAILED" in line:
                diags.append(line.strip())
            if len(diags) >= 5:
                break
        return TestVerdict(
            kind="failed", tool="cargo", diagnostics=diags,
            summary="cargo test: at least one test failed",
        )

    if any(r.strip().upper() == "OK" for r in results):
        return TestVerdict(
            kind="passed", tool="cargo", summary="cargo test: all targets passed",
        )

    # No ``test result:`` line at all: either zero tests ran or this was a
    # check-only invocation. Returncode 0 → no_tests (inconclusive-but-clean);
    # non-zero → unknown (let the caller decide).
    if returncode == 0:
        return TestVerdict(
            kind="no_tests", tool="cargo",
            summary="cargo: ran but emitted no test-result line",
        )
    return TestVerdict(kind="unknown", tool="cargo", diagnostics=diags)


# ---------------------------------------------------------------------------
# pytest
# ---------------------------------------------------------------------------

# pytest's summary line: ``===== 2 failed, 5 passed in 0.3s =====`` etc.
_PYTEST_SUMMARY_RE = re.compile(r"(=+)\s*(.*?)\s*\1\s*$", re.MULTILINE)
_PYTEST_LOCK_RE = re.compile(
    # s27-76: the ninth pass wired this regex with the BROAD form
    # (bare "lock" matched "block"/"blocked"; "in use" matched prose),
    # misclassifying ordinary failing/passing pytest runs as transient
    # contention and burning 3 full-suite retries. Match only real
    # transient-resource phrasing.
    r"(address already in use|database is locked|error while acquiring|"
    r"resource temporarily unavailable|EBUSY)", re.IGNORECASE)

#: RR39-13 (RF-781): the completion-signal sets — one shared pair
#: gating every lock arm, RR34-33's law ("the lock line is PROGRESS,
#: not the verdict") at the seats it missed. A run that COMPLETED (a
#: test-result line, a pytest summary, a compile error) carries a real
#: verdict even when its output QUOTES a lock phrase verbatim —
#: sqlite-quorum tests assert "database is locked" inside FAILING
#: assertions, and a panic names "address already in use". The old
#: ungated arms burned three full-suite retries and demoted the real
#: diagnostics. TOOL-AWARE by necessity: pytest's own ``ERROR: ...``
#: collection lines are NOT a completion signal (the run never
#: finished — exactly the lock shape RR23-01 pins), while rustc's
#: ``error[...]:`` lines ARE (a compile failure completed).
# The review pass anchors the banner on a DIGIT and drops bare
# "error": pytest's own `=== ERRORS ===` section header matched
# ("errors" contains "error") and a collection-ABORTED run prints
# `=== 1 error in 0.05s ===` — gating the RR23-01 lock arm OFF for
# exactly the transient population it exists to catch. Completion
# means tests RAN: failed/passed counts only.
_PYTEST_COMPLETED_RE = re.compile(
    r"===\s*\d+[^=\n]*?(?:failed|passed)"
    r"|^\d+ (?:failed|passed)",
    re.IGNORECASE | re.MULTILINE)
_CARGO_COMPLETED_RE = re.compile(
    r"test result:\s*(?:ok|FAILED|ignored)"        # cargo's harness
    r"|^\s*error(?:\[[A-Z]\d+\])?:\s"              # rustc diagnostics
    r"|could not compile",
    re.IGNORECASE | re.MULTILINE)
#: the dispatch's tool-agnostic lock leg consults BOTH sets (either
#: harness's verdict means the run completed). Built from the two
#: patterns: each alternative grouped, so the leg is what the harnesses
#: say and nothing of its own.
_ANY_COMPLETED_RE = re.compile(
    "|".join(f"(?:{pattern.pattern})"
             for pattern in (_PYTEST_COMPLETED_RE, _CARGO_COMPLETED_RE)),
    _PYTEST_COMPLETED_RE.flags & _CARGO_COMPLETED_RE.flags)


def parse_pytest(stdout: str, stderr: str, *, returncode: int) -> TestVerdict:
    """Classify pytest output into a :class:`TestVerdict`.

    pytest exit codes: 0 = pass, 1 = some tests failed, 2 = test execution
    interrupted, 5 = no tests collected. The summary line (``N failed, M
    passed``) is the reliable signal; returncode disambiguates the rest.
    """
    combined = f"{stdout}\n{stderr}"
    diags: list[str] = []

    # RR23-01: parse_cargo carries its own lock check; parse_pytest
    # never did — a direct caller (analyzer, probe, eval script) read
    # transient contention as a permanent collection error.
    # RR39-13: gated by the completion-signal set — a COMPLETED
    # failure quoting a lock phrase ("database is locked" asserted
    # verbatim by sqlite-quorum tests) is a verdict, not contention.
    if _PYTEST_LOCK_RE.search(combined) \
            and not _PYTEST_COMPLETED_RE.search(combined):
        return TestVerdict(
            kind="lock_contention", tool="pytest",
            diagnostics=["test collection hit a lock/port-in-use "
                         "(transient; retry)"],
        )

    if returncode == 5:
        return TestVerdict(
            kind="no_tests", tool="pytest",
            summary="pytest: no tests collected (rc=5)",
        )

    # Scan for the final summary line (``=== N failed, M passed ===``).
    failed = passed = errors = 0
    for m in _PYTEST_SUMMARY_RE.finditer(combined):
        summary = m.group(2).lower()
        if "failed" in summary or "passed" in summary or "error" in summary:
            fm = re.search(r"(\d+)\s*failed", summary)
            pm = re.search(r"(\d+)\s*passed", summary)
            em = re.search(r"(\d+)\s*error", summary)
            if fm:
                failed = max(failed, int(fm.group(1)))
            if pm:
                passed = max(passed, int(pm.group(1)))
            if em:
                errors = max(errors, int(em.group(1)))

    # RR16-12: a SUMMARY-LINE error count with PASSED tests is a runtime
    # fixture/teardown error (tests RAN) — the old 'error in text and
    # failed == 0' gate routed it to compile_error and the syntax-repair
    # ladder. passed == 0 keeps the true collection/import crash shape.
    if ("error" in combined.lower() and returncode != 0
            and failed == 0 and passed == 0):
        # A collection/import error (not a test assertion failure).
        for line in combined.splitlines():
            if "error" in line.lower() and len(diags) < 5:
                diags.append(line.strip())
        return TestVerdict(
            kind="compile_error", tool="pytest", diagnostics=diags,
            summary="pytest: collection/import error before tests ran",
        )

    if failed > 0 or errors > 0 or returncode == 1:
        return TestVerdict(
            kind="failed", tool="pytest",
            summary=f"pytest: {failed} test(s) failed"
                    + (f", {errors} error(s)" if errors else ""),
        )

    # RR20-39: rc 2/3/4/5 (interrupted, internal error, usage error,
    # no tests collected) NEVER certify a pass — the old `passed > 0`
    # disjunction read a run interrupted after 3 green tests as
    # kind="passed" and promoted an unverified candidate.
    if returncode != 0:
        return TestVerdict(
            kind="unknown", tool="pytest", diagnostics=diags,
            summary=f"pytest: run incomplete/aborted (rc={returncode}); "
                    f"{passed} test(s) had passed when it stopped",
        )

    if passed == 0 and returncode == 0 and not failed:
        # RR37-51: rc==0 with ZERO tests parsed (the all-skipped run —
        # pytest exits 0) is no_tests, never passed; the old disjunct
        # was dead (rc!=0 returned above) and certified green
        return TestVerdict(
            kind="no_tests", tool="pytest",
            summary="pytest: no tests executed (all skipped or none "
                   "collected)")
    if passed > 0 or returncode == 0:
        return TestVerdict(
            kind="passed", tool="pytest",
            summary=f"pytest: {passed} test(s) passed",
        )

    return TestVerdict(kind="unknown", tool="pytest", diagnostics=diags)


# ---------------------------------------------------------------------------
# Dispatch
# ---------------------------------------------------------------------------


def classify_test_output(
    command: str,
    stdout: str,
    stderr: str,
    *,
    returncode: int,
    timed_out: bool = False,
) -> TestVerdict:
    """Classify a test command's output into a :class:`TestVerdict`.

    Dispatches to the right parser by command (cargo → :func:`parse_cargo`,
    pytest → :func:`parse_pytest`), with a timeout short-circuit (a timed-out
    run is ``timed_out`` regardless of partial output — though a lock contention
    detected in the partial output is still transient and wins). Unknown
    commands fall back to a returncode-based verdict so non-cargo/pytest test
    suites still work.
    """
    # Lock contention wins even on timeout: the build never started compiling
    # because another process held the lock — retrying is correct, and the
    # timeout was just the wall clock while blocked.
    # RR34-33: the dispatch rides the TOOL — a pytest command whose
    # output happens to carry the cargo phrase went to parse_cargo
    # and came back tool="cargo" (parse_cargo's own lock gate now
    # requires the missing completion signal, so the completed-fail
    # misroute is dead at both seats).
    combined = f"{stdout}\n{stderr}"
    if _CARGO_LOCK_RE.search(combined) \
            and _tool_of(command) == "cargo":
        return parse_cargo(stdout, stderr, returncode=returncode)

    # s27-74 (ninth pass): the pytest lock/port-in-use regex was defined
    # and never consulted — an orphaned test server (the timed-out-run
    # class the TestRunner just stopped creating, but also any external
    # holder) failed the NEXT attempt permanently instead of engaging the
    # retry loop as transient lock contention.
    # RR23-01: the lock regex is CONTENT-based and tool-agnostic —
    # the old "pytest" in command literal missed py.test dispatch,
    # custom wrapper scripts invoking pytest internally, and any
    # unknown runner hitting the same transient-resource phrasing
    # (the regex is already the narrowed s27-76 form, so no prose
    # false-positives). Matched content -> transient contention,
    # whatever the command line.
    # RR39-13: gated by the completion-signal set — this arm fired for
    # ANY tool BEFORE the tool dispatch, so a cargo FAILED result whose
    # panic said "address already in use" read as contention while
    # parse_cargo on the identical text said failed (the bypass the
    # dispatch's own comment claimed was dead).
    if _PYTEST_LOCK_RE.search(combined) \
            and not _ANY_COMPLETED_RE.search(combined):
        return TestVerdict(
            kind="lock_contention", tool=_tool_of(command) or "pytest",
            diagnostics=["test collection hit a lock/port-in-use "
                         "(transient; retry)"],
        )

    if timed_out:
        # Distinguish a timeout mid-compile (slow, retry-friendly) from a
        # timeout mid-test-run (a hanging test). Without structured signals we
        # report ``timed_out``; the orchestrator decides retry vs. escalate.
        still_compiling = bool(re.search(r"^\s*Compiling\s", combined, re.MULTILINE))
        return TestVerdict(
            kind="timed_out", tool=_tool_of(command),
            diagnostics=["timed out" + (" during compilation" if still_compiling else "")],
            summary=(
                "timed out during compilation (slow build)"
                if still_compiling
                else "timed out"
            ),
        )

    tool = _tool_of(command)
    if tool == "cargo":
        return parse_cargo(stdout, stderr, returncode=returncode)
    if tool == "pytest":
        return parse_pytest(stdout, stderr, returncode=returncode)

    # Unknown command: returncode-based fallback.
    if returncode == 0:
        return TestVerdict(kind="passed", tool=tool, summary="test command passed")
    return TestVerdict(
        kind="unknown", tool=tool,
        summary=f"test command failed (rc={returncode})",
    )


def _tool_of(command: str) -> str:
    """The tool name for dispatch: 'cargo' / 'pytest' / '' .

    Checks the full command string (not just the first token) so invocations
    like ``python -m pytest`` or ``/path/to/python -m pytest`` are recognized —
    the first token is the interpreter, but ``pytest`` appears as a later arg.
    """
    cmd = (command or "").strip()
    if not cmd:
        return ""
    tokens = cmd.split()
    # ``cargo`` as the invoked binary (first token), e.g. ``cargo test``.
    if tokens[0].endswith("cargo"):
        return "cargo"
    # ``pytest`` anywhere (handles ``python -m pytest``, bare ``pytest``, and
    # path-prefix variants), plus the legacy ``py.test`` invocation.
    if any("pytest" in t for t in tokens) or "py.test" in cmd:
        return "pytest"
    return ""


# ---------------------------------------------------------------------------
# Per-test node-ID extraction (test-continuity invariant,
# ---------------------------------------------------------------------------

# pytest -v line: ``tests/test_x.py::test_name PASSED`` / ``... FAILED``.
# RR21-27: the node id may carry SPACES — parameterized ids embed
# parameter reprs verbatim (test_login[valid token]) — and the old
# \S+ halted at the first whitespace so the outcome never matched
# and the passing test was silently DROPPED from the continuity
# baseline (a regression in a parameterized suite then read as no
# change). Lazy tail up to the outcome word; the outcome is the
# line's last outcome-shaped token in pytest -v format.
_PYTEST_NODEID_RE = re.compile(r"^\s*(?P<nodeid>\S+::(?:\[.*?\]|\S+.*?))\s+(?P<outcome>PASSED|FAILED)\b")
# cargo test line: ``test path::test_name ... ok`` / ``... FAILED``.
_CARGO_TEST_RE = re.compile(r"^\s*test\s+(?P<name>\S+)\s+\.\.\.\s+(?P<outcome>ok|FAILED)\b")


def parse_passing_node_ids(stdout: str, tool: str) -> set[str]:
    """The set of PASSING test node-IDs from a test command's ``stdout``.

    Powers the test-continuity invariant: the set captured
    pre-rebase (the baseline) is diffed against the post-merge set — any
    baseline-passing test absent from the post-merge set is a behavioral
    regression the merge introduced (a counterexample for the CEGIS loop).

    - **pytest** (``-v`` output): ``tests/test_x.py::test_name PASSED``. Without
      ``-v``, pytest emits no per-test lines → empty set (the invariant degrades
      to inert; callers run pytest with ``-v`` when continuity is on).
    - **cargo**: ``test path::test_name ... ok``.

    Returns the empty set when the tool is unrecognized, the output has no
    per-test lines, or no tests passed. Pure function over stdout; no I/O.
    """
    passing: set[str] = set()
    if tool == "pytest":
        for line in stdout.splitlines():
            m = _PYTEST_NODEID_RE.match(line)
            if m and m.group("outcome") == "PASSED":
                passing.add(m.group("nodeid"))
    elif tool == "cargo":
        for line in stdout.splitlines():
            m = _CARGO_TEST_RE.match(line)
            if m and m.group("outcome") == "ok":
                passing.add(m.group("name"))
    return passing

