"""Failed tests in a suite's output, as diagnostics.

The suite stage of the session gate reads a failing run two ways. Compile
and link errors of the test targets are build diagnostics, and the gate's
own parser finds them. A test that ran and failed leaves a result line
instead, in the format of whichever harness ran it; each such line becomes
one root diagnostic that names the test and carries the test's own output
below it, so a repair has more to go on than a name.

The formats are the public ones — TAP, automake's harness, gtest, cargo,
ctest, run-tests.php, doctest, Catch2, tester.tcl, redis's Tcl helper —
read by their shape. Nothing here knows a repository, and an output that
carries none of these lines yields nothing: the gate then fails without a
repair feed rather than on a guess.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from capybase.causal_validation import (
    ROLE_DERIVATIVE,
    ROLE_ROOT,
    Diagnostic,
    normalize_path,
)

#: A failing result line. ``line`` names the test in its ``name`` group; a
#: ``path`` group, when present, holds the test's own file.
@dataclass(frozen=True)
class _Format:
    name: str
    line: "re.Pattern[str]"
    path_group: str | None = None


_ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")

_FORMATS = (
    # TAP: "not ok 3 - a test name". A directive makes it no failure:
    # "not ok 3 - a test name # SKIP not on this platform" is a skip.
    _Format("tap", re.compile(
        r"^\s*not ok\b[ \t]*(?:\d+)?[ \t*-]*(?P<name>[^#\n]*?)"
        r"[ \t]*(?P<directive>#\s*\S.*)?$")),
    # automake's harness: "FAIL: test-name", "ERROR: test-name" (XFAIL is
    # an expected failure and never listed here)
    _Format("automake", re.compile(
        r"^(?:FAIL|ERROR|XPASS):\s+(?P<name>\S.*)$")),
    # gtest and its imitators: "[  FAILED  ] Suite.Name (12 ms)"
    _Format("gtest", re.compile(
        r"^\[\s*(?:FAILED|TIMEOUT)\s*\]\s*(?P<name>\S.*?)"
        r"(?:\s+\(\d+\s*m?s\))?$")),
    # cargo: "test tests::a_name ... FAILED"
    _Format("cargo", re.compile(
        r"^test\s+(?P<name>\S+)\s+\.\.\.\s+FAILED\s*$")),
    # ctest's per-test line: "Test  #12: a name .....***Failed   1.2s";
    # since 3.21 each line is counted, " 12/49 Test  #12: ..."
    _Format("ctest", re.compile(
        r"^\s*(?:\d+/\d+\s+)?Test\s+#\d+:\s*(?P<name>\S.*?)"
        r"\s*\.{2,}\s*\*\*\*(?P<state>\S.*)$")),
    # run-tests.php lists a failed test as "A name [path/to/x.phpt]"
    _Format("phpt", re.compile(
        r"^(?:FAIL\s+)?(?P<name>.+?)\s+\[(?P<path>\S+?\.phpt)\]\s*$"),
        path_group="path"),
    # doctest: "src/file.cpp:123: ERROR: CHECK( x == y ) is NOT correct!"
    _Format("doctest", re.compile(
        r"^(?P<path>[^:\s]+):\d+:\s+"
        r"(?:ERROR|FATAL ERROR|TEST_CASE_THROWN):"
        r"\s*(?P<name>.*)$"),
        path_group="path"),
    # Catch2: "test/unit.cpp:412: FAILED:" — the case's name is not on this
    # line; it stands in the header above (_catch2_case reads it)
    _Format("catch2", re.compile(
        r"^(?P<path>\S+?):\d+:\s+FAILED:?\s*$"),
        path_group="path"),
    # redis's Tcl helper: "[err] a test title"
    _Format("redis", re.compile(
        r"^\[err\][: \t]*(?P<name>\S.*)$")),
)

#: run-tests.php prints a line per test while it runs; only a failing one
#: is a finding.
_PHPT_NOT_FAILED = ("PASS", "SKIP", "XFAIL", "WARN", "UNABLE", "LEAKED",
                    "EXTRA", "BROKEN")
#: ... and a line as each test starts, with the count for a name ("TEST
#: 21884/21905 [path]"): the shape of a result, and not one.
_PHPT_PROGRESS_RE = re.compile(r"TEST \d+/\d+$")

#: ctest's closing list: "The following tests FAILED:" then "  12 - a name
#: (Failed)", in a column of labels when the tests carry any; tests that
#: never ran are listed the same way, "(Not Run)".
_CTEST_SUMMARY = re.compile(r"^\s*The following tests \S.*:$")
_CTEST_ENTRY = re.compile(
    r"^\s*\d+\s+-\s+(?P<name>\S.*?)\s+\((?P<state>[^()\s]+(?: \S+)?)\)"
    r"(?:\s+\S.*)?$")
_CTEST_NOT_RUN = "not run"

#: tester.tcl ends a failing run with ONE line: this heading — behind the
#: harness's mark in some eras of SQLite and bare in others — and then each
#: failed test's name, set off by blanks. The lines after it are not names
#: — a warning the harness prints after the list, its memory accounting —
#: so nothing is read beyond the line. A reader pinned on the marked form
#: alone named nothing from a bare one (sqlite-history-0056: twenty-odd
#: tests named in the summary, an empty feed to the gate).
_FAILURES_HEADING = "Failures on these tests:"
_FAILURES_MARK = "!"

#: tester.tcl also names each test as it runs: "name... Ok" on one line
#: for a pass; for a failure the name alone on its line, and the diagnosis
#: under it — "Expected:" and "Got:" when the result differed, "Error:"
#: when the test raised. A run that reaches its end repeats the failures
#: under the heading; one that dies on an error of its own never does, and
#: the inline lines are the only names it prints (sqlite-history-0059: the
#: session tests failing one after another, then "invalid command name",
#: and an empty feed to the gate). A name alone with no diagnosis under it
#: is not read: it says a test began, not that it failed.
_TCL_TEST_LINE = re.compile(r"^(\S+)\.\.\.(?: Ok)?\s*$")
_TCL_DIAGNOSIS = ("Expected:", "Error:")

#: redis's helper before it kept a list of the failed tests prints a test's
#: number and title as the test begins, on a line it leaves open, and the
#: outcome at the line's end once the test is done. PASSED and SKIPPED are
#: no finding. The others are: EXCEPTION, with what was caught under it;
#: "!! ERROR expected", with the two replies under it; FAILED; an
#: assertion's text, where the helper writes it. An older helper printed
#: nothing for a failed assertion and left the line open, so the next
#: test's number follows on the same line; a run that dies inside a test
#: leaves its title as the last one. A numbered title with no outcome did
#: not pass.
_REDIS_TEST_START = re.compile(r"(?:^|(?<=\s))#\d{3,}\s+(?=\S)")
_REDIS_NOT_FAILED = ("PASSED", "SKIPPED")
_REDIS_FAILED = ("FAILED", "EXCEPTION", "!! ERROR expected")
_REDIS_ASSERTION = "assertion:"

#: Catch2 sets a case's name between two rules and prints, under the second,
#: the file and line of the check that failed; the check's result line is
#: that file and line again, under a line of dots.
_CATCH2_LOCATION = re.compile(r"^\S+:\d+$")
_CATCH2_RULE = re.compile(r"^-{5,}\s*$")

#: A line that says an assertion failed, in the wording of the C assert
#: ("prog: file.c:42: func: Assertion `x' failed.") and of the runners
#: that print their own ("Assertion failed in test/x.c on line 42: ...").
#: The whole line is the finding.
_ASSERTION_RE = re.compile(r"\bAssertion\b.*\bfailed\b")

_SKIP_DIRECTIVE_RE = re.compile(r"#\s*(?:SKIP|TODO)\b", re.IGNORECASE)

#: A line that ends a test's own output: the next result, or a summary.
_RESULT_LINE_RE = re.compile(
    r"^\s*(?:not ok|ok\b|PASS:|FAIL:|ERROR:|XFAIL:|XPASS:|\[\s*(?:FAILED|"
    r"TIMEOUT|RUN|OK|PASSED|==========|----------)\s*\]|test\s+\S+\s+\.\.\.|"
    r"(?:\d+/\d+\s+)?Test\s+(?:#\d+:|\d+(-|:))|Start\s+\d+:|\d+\s+-\s+|"
    r"1\.\.\d+|# TOTAL:|"
    r"The following tests |failures:|---- .* ----\s*$|"
    r"\S+\.\.\.(?: Ok)?\s*$|"
    r"#\d{3,}\s+\S|[-=]{5,}\s*$|"
    r"make(?:\[\d+\])?: \*\*\*|Tests (?:passed|failed))")

_MAX_DIAGNOSTICS = 40
_EXCERPT_LINES = 12
_EXCERPT_CHARS = 1500


def _tidy(ln: str) -> str:
    """One line of a test's output, as the test printed it."""
    s = ln.rstrip()
    # TAP carries a test's output as "# " comment lines; a bare "#" is
    # its empty line
    if s == "#":
        return ""
    if s.startswith("# "):
        s = s[2:]
    s = s.rstrip()
    if len(s) > 200:
        s = s[:200] + "..."
    return s


def _keep(kept: list[str], s: str) -> bool:
    """Add ``s`` to the excerpt; False once the excerpt is full."""
    kept.append(s)
    return sum(len(k) + 1 for k in kept) <= _EXCERPT_CHARS \
        and len(kept) < _EXCERPT_LINES


def _excerpt(lines: list[str], start: int) -> str:
    """The test's own output: the lines after its result line, up to the
    next result or summary line."""
    kept: list[str] = []
    for ln in lines[start:start + _EXCERPT_LINES * 3]:
        if _RESULT_LINE_RE.match(ln):
            break
        s = _tidy(ln)
        if not s:
            if kept:
                break
            continue
        if not _keep(kept, s):
            break
    return "\n".join(kept)


def _excerpt_before(lines: list[str], end: int) -> str:
    """The lines a harness prints BEFORE its result line — gtest states
    the failure as it happens and the verdict afterwards — back to the
    previous result line."""
    kept: list[str] = []
    for ln in reversed(lines[max(0, end - _EXCERPT_LINES * 3):end]):
        if _RESULT_LINE_RE.match(ln):
            break
        s = _tidy(ln)
        if s:
            kept.append(s)
    kept.reverse()
    out: list[str] = []
    for s in kept:
        if not _keep(out, s):
            break
    return "\n".join(out)


def _cargo_stdout(lines: list[str], test: str) -> str:
    """cargo repeats a failed test's output under its own heading:
    "---- tests::a_name stdout ----"."""
    head = f"---- {test} stdout ----"
    for i, ln in enumerate(lines):
        if ln.strip() == head:
            return _excerpt(lines, i + 1)
    return ""


def _redis_numbered(line: str) -> "list[tuple[str, str, str]] | None":
    """The tests a line of redis's numbered output names, each as (title,
    outcome, what stands after it on the line); None for any other line.
    The outcome is "pass", or the helper's own word for what went wrong."""
    starts = list(_REDIS_TEST_START.finditer(line))
    if not starts or starts[0].start() != 0:
        return None
    tests: list[tuple[str, str, str]] = []
    for k, m in enumerate(starts):
        end = starts[k + 1].start() if k + 1 < len(starts) else len(line)
        field = line[m.end():end].strip()
        for outcome in _REDIS_FAILED:
            if field.endswith(outcome):
                tests.append((field[:-len(outcome)].rstrip(), outcome, ""))
                break
        else:
            title, _sep, text = field.partition(_REDIS_ASSERTION)
            if _sep:
                after = field[len(title):].lstrip()
                tests.append((title.rstrip(), _REDIS_ASSERTION, after))
            elif field.endswith(_REDIS_NOT_FAILED):
                tests.append((field, "pass", ""))
            else:
                tests.append((field, "", ""))
    return tests


def _catch2_case(lines: list[str], end: int) -> str:
    """The name Catch2 gives the case a failed check is in: the lines
    between two rules above the check's result line — the case, and a
    section under it. Between the rule and the result line stand the
    check's file and line and, as the case ran, a line of dots. "" where
    no such header stands."""
    j = end - 1
    while j >= 0 and (not lines[j].strip()
                      or set(lines[j].strip()) == {"."}):
        j -= 1
    if j >= 0 and _CATCH2_LOCATION.match(lines[j]):
        j -= 1
    if j < 0 or not _CATCH2_RULE.match(lines[j]):
        return ""
    k = j - 1
    while k >= 0 and not _CATCH2_RULE.match(lines[k]):
        k -= 1
    return " / ".join(s.strip() for s in lines[k + 1:j] if s.strip())


def parse_suite_output(text: str, roots: tuple[str, ...] = ()) -> list:
    """One root Diagnostic per failed test named in ``text`` (each test
    once), in output order; a test ctest lists as never run is one
    derivative Diagnostic. A passing output yields nothing."""
    lines = [_ANSI_RE.sub("", ln).rstrip() for ln in (text or "").splitlines()]
    # name, excerpt, path, whether the test ran and failed (a test that
    # never ran did not fail: ctest lists it, and the reason it did not run
    # is elsewhere in the output)
    found: list[tuple[str, str, str | None, bool]] = []
    seen: set[str] = set()

    def _add(name: str, excerpt: str, path: str | None,
             failed: bool = True) -> None:
        name = name.strip()
        if not name or name in seen:
            return
        seen.add(name)
        found.append((name, excerpt, path, failed))

    in_ctest_summary = False
    last_result = -10 ** 6
    numbered_failed: set[str] = set()
    for i, ln in enumerate(lines):
        if ln.startswith(_FAILURES_MARK + _FAILURES_HEADING):
            ln = ln[len(_FAILURES_MARK):]
        if ln.startswith(_FAILURES_HEADING):
            for name in ln[len(_FAILURES_HEADING):].split():
                _add(name, "", None)
            continue
        # tester.tcl's inline form: a test's name alone on its line is a
        # failure when the harness's diagnosis follows.
        tcl = _TCL_TEST_LINE.match(ln)
        if (tcl and not ln.endswith("Ok") and i + 1 < len(lines)
                and lines[i + 1].startswith(_TCL_DIAGNOSIS)):
            _add(tcl.group(1), _excerpt(lines, i + 1), None)
            last_result = i
            continue
        # redis's numbered line: each test on it is read from its outcome
        numbered = _redis_numbered(ln)
        if numbered:
            last_result = i
            numbered_failed.update(
                title for title, outcome, _text in numbered
                if outcome != "pass")
            for k, (title, outcome, text) in enumerate(numbered):
                if outcome == "pass":
                    continue
                # only the last test on the line has the lines under it
                below = (_excerpt(lines, i + 1)
                         if k == len(numbered) - 1 else "")
                _add(title, "\n".join(p for p in (text, below) if p), None)
            continue
        if _CTEST_SUMMARY.match(ln):
            in_ctest_summary = True
            continue
        if in_ctest_summary:
            if not ln.strip():
                in_ctest_summary = False
                continue
            m = _CTEST_ENTRY.match(ln)
            if m:
                _add(m.group("name"), "", None,
                     failed=_CTEST_NOT_RUN not in m.group("state").lower())
            continue
        for fmt in _FORMATS:
            m = fmt.line.match(ln)
            if not m:
                continue
            directive = (m.groupdict().get("directive") or "")
            if directive and _SKIP_DIRECTIVE_RE.search(directive):
                last_result = i
                break
            name = m.groupdict().get("name", "")
            if (fmt.name == "phpt"
                    and (name.split(" ", 1)[0].upper() in _PHPT_NOT_FAILED
                         or _PHPT_PROGRESS_RE.match(name))):
                break
            if (fmt.name == "redis"
                    and name.split(" in ", 1)[0] in numbered_failed):
                # the helper's closing list names a test its line named
                last_result = i
                break
            if fmt.name == "gtest":
                excerpt = _excerpt_before(lines, i)
            elif fmt.name == "cargo":
                excerpt = _cargo_stdout(lines, name)
            else:
                if fmt.name == "catch2":
                    name = _catch2_case(lines, i) or m.group(0)
                excerpt = _excerpt(lines, i + 1)
            path = m.group(fmt.path_group) if fmt.path_group else None
            failed = (fmt.name != "ctest"
                      or _CTEST_NOT_RUN not in m.group("state").lower())
            _add(name, excerpt, path, failed=failed)
            last_result = i
            break
        else:
            # An assertion line is a finding of its own only when it is
            # not the output of a result line just above it.
            if (not ln.startswith("#")
                    and i - last_result >= _EXCERPT_LINES * 3
                    and _ASSERTION_RE.search(ln)):
                _add(ln.strip(), _excerpt(lines, i + 1), None)

    diags: list = []
    for name, excerpt, path, failed in found[:_MAX_DIAGNOSTICS]:
        message = f"test failed: {name}" if failed else f"test not run: {name}"
        if excerpt:
            message += f"\n{excerpt}"
        diags.append(Diagnostic(
            tool="suite", message=message,
            symbol=name[:120],
            path=normalize_path(path, roots) if path else None,
            failure_class="test_failed" if failed else "test_not_run",
            # fallout of what kept the test from running, never a repair
            # objective of its own
            role=ROLE_ROOT if failed else ROLE_DERIVATIVE))
    return diags


#: The mark of a line the reader could not read and passes on: the suite
#: failed, its output names no test in a format the reader knows, and this
#: line says a failure in the output's own words. Nothing downstream may
#: read a location into a marked line: it is not a located diagnostic.
UNREAD_SUITE_PREFIX = "[unread suite output]"

#: A line that says a failure, in no harness's own format.
_FAILURE_WORDS_RE = re.compile(
    r"(?i)\bfailed\b|\bfailures?\b|\berrors?\b|\bexception\b|\bfatal\b"
    r"|\bassert\w*|\bnot ok\b|\babort(?:ed|ing)?\b|\bsegv\b"
    r"|segmentation fault|core dumped|\bsignal\s+\d+\b|\[err\]")
#: a count of nothing — a clean summary's words are not a failure's
_ZERO_COUNT_RE = re.compile(
    r"(?i)\b0\s+(?:failed|failures?|errors?|exceptions?)\b")
_UNREAD_LINE_CHARS = 200
_UNREAD_LINES = 12


def unread_failure_lines(text: str, limit: int = _UNREAD_LINES) -> list[str]:
    """The lines of a failing suite's output that say a failure, for a run
    whose output names no test the reader knows.

    The output is still evidence: a repair shown nothing of a failing
    suite is asked blind, and over one trial fifty failing gates named no
    test — a harness whose format no reading covers, numbered lines of
    PASSED and FAILED and a count at the end. Each line comes back as it
    stood under :data:`UNREAD_SUITE_PREFIX`. A clean count ("0 failed") is
    not a failure; a line the run prints again stands once, where it last
    printed; the last ``limit`` stand, where a run's failures and its
    summary are. An output that says no failure yields nothing: the gate
    then fails without a feed, as before."""
    kept: list[str] = []
    for raw in (text or "").splitlines():
        ln = _ANSI_RE.sub("", raw).strip()
        if not ln:
            continue
        if not _FAILURE_WORDS_RE.search(_ZERO_COUNT_RE.sub("", ln)):
            continue
        ln = ln[:_UNREAD_LINE_CHARS]
        if ln in kept:
            kept.remove(ln)
        kept.append(ln)
    return [f"{UNREAD_SUITE_PREFIX} {ln}" for ln in kept[-limit:]]
