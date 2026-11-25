"""The corpus's registration tables (2026-11-25).

A family is admitted to trials only when it is registered with a test-suite
command and the success line that proves a green run of it. The set of
admitted families is pinned here so that admitting or removing one is a
deliberate, reviewed change: a command is entered only after its suite has
been seen passing on a pristine tree of the family on this machine.
"""

from __future__ import annotations

import re

import corpus._realworld_build as _B

#: Every family whose suite has been seen green on a pristine tree here.
#: duckdb-history: build/test/unittest on duckdb-history-0447, 2026-11-25.
#: php-history: the PHPT suite minus PHP_SUITE_EXCLUDED, on php-history-0188,
#: 2026-11-25: 14,080 passed, 6,468 skipped, none failed, exit 0.
#: jsonc-history: ctest on jsonc-history-0006, 22 tests, 2026-11-25.
#: fmt-history: ctest on fmt-history-0001, 15 tests, 2026-11-25.
#: flask-history: pytest from its own lock file on flask-history-0001, 492
#: tests, 2026-11-25.
ADMITTED = frozenset({
    "duckdb-history", "php-history", "jsonc-history", "fmt-history",
    "flask-history"})


def admitted_families() -> frozenset:
    return frozenset(f for f in _B.C_TEST_COMMANDS
                     if _B.family_registration(f) is not None)


def test_the_admitted_families_are_exactly_the_verified_ones():
    assert admitted_families() == ADMITTED


def test_a_success_line_never_lacks_its_command():
    assert set(_B.C_TEST_OK) <= set(_B.C_TEST_COMMANDS)


def test_a_registered_budget_is_a_positive_number_of_seconds():
    for family, seconds in _B.C_TEST_TIMEOUT.items():
        assert isinstance(seconds, int) and seconds > 0, family
    assert set(_B.C_TEST_TIMEOUT) <= set(_B.C_TEST_COMMANDS)


def test_every_success_line_compiles():
    for family, pattern in _B.C_TEST_OK.items():
        re.compile(pattern)


def test_duckdb_suite_is_read_from_its_summary_line():
    """The runner's own summary, as printed on a pristine tree."""
    green = ("All tests passed (377 skipped tests, 999633 assertions in "
             "4361 test cases)")
    assert _B.suite_verdict("duckdb-history", 0, green) is True
    # a run that selected no test case has not passed a suite
    empty = "All tests passed (0 skipped tests, 0 assertions in 0 test cases)"
    assert _B.suite_verdict("duckdb-history", 0, empty) is None
    assert _B.suite_verdict("duckdb-history", 1, green) is False
    assert _B.family_registration("duckdb-history")["test"].endswith(
        "build/test/unittest")


def test_php_suite_is_read_from_its_summary():
    """The runner's summary, as printed on a pristine tree."""
    green = ("Number of tests : 20555             14087\n"
             "Tests skipped   :  6468 ( 31.5%) --------\n"
             "Tests warned    :     0 (  0.0%) (  0.0%)\n"
             "Tests failed    :     0 (  0.0%) (  0.0%)\n"
             "Expected fail   :     7 (  0.0%) (  0.0%)\n"
             "Tests passed    : 14080 ( 68.5%) (100.0%)")
    assert _B.suite_verdict("php-history", 0, green) is True
    # a run that counted a failure, or selected no test, has not passed
    failed = green.replace(
        "Tests failed    :     0 (  0.0%) (  0.0%)",
        "Tests failed    :     1 (  0.0%) (  0.0%)")
    empty = green.replace("Tests passed    : 14080", "Tests passed    :     0")
    assert _B.suite_verdict("php-history", 0, failed) is None
    assert _B.suite_verdict("php-history", 0, empty) is None
    assert _B.suite_verdict("php-history", 1, green) is False


def test_php_suite_runs_one_test_at_a_time_under_a_memory_limit():
    """The machine the trials run on is loaded: one test at a time, and a
    test keeps a memory limit unless it declares a larger one itself."""
    cmd = _B.family_registration("php-history")["test"]
    assert "-j" not in cmd
    assert "-d memory_limit=-1" not in cmd
    # the runner's log goes to a file; only its tail is printed, so the
    # summary is what the harness captures
    assert '> "$O" 2>&1' in cmd and 'tail -n 45 "$O"' in cmd


def test_php_suite_names_every_test_it_leaves_out():
    """Each excluded test is in the command, so the list in the table and
    the command cannot drift apart."""
    cmd = _B.family_registration("php-history")["test"]
    assert len(_B.PHP_SUITE_EXCLUDED) == len(set(_B.PHP_SUITE_EXCLUDED))
    for path in _B.PHP_SUITE_EXCLUDED:
        assert f"! -path './{path}'" in cmd, path
    assert cmd.count("! -path './") == len(_B.PHP_SUITE_EXCLUDED)


def test_ctest_suites_are_read_from_their_summary():
    """ctest's summary, as printed on pristine trees of both families."""
    green = "100% tests passed, 0 tests failed out of 22"
    for family in ("jsonc-history", "fmt-history"):
        assert _B.suite_verdict(family, 0, green) is True
        # a tree that registered no test has not run a suite, and one
        # failed test is not a pass
        empty = "100% tests passed, 0 tests failed out of 0"
        failed = "99% tests passed, 1 tests failed out of 100"
        assert _B.suite_verdict(family, 0, empty) is None
        assert _B.suite_verdict(family, 0, failed) is None
        assert _B.suite_verdict(family, 1, green) is False


def test_fmt_suite_turns_its_tests_on_and_builds_with_one_job():
    """The harness's own configure of a fmt tree leaves the tests off; the
    suite's command turns them on, and builds serially."""
    cmd = _B.family_registration("fmt-history")["test"]
    assert "-DFMT_TEST=ON" in cmd and "build -j1" in cmd
    assert cmd.endswith("ctest --test-dir build --output-on-failure")


def test_sqlite_suite_takes_its_tcl_config_when_a_case_is_loaded(monkeypatch):
    """The trial program extracts the Tcl dev tree after the tables are
    imported. A string built at import carried an empty path."""
    monkeypatch.delenv("CAPYBASE_TCL_CONFIG_SH", raising=False)
    assert _B.C_TEST_COMMANDS["sqlite-history"].endswith("TCL_CONFIG_SH=")
    assert _B.suite_command("sqlite-history").endswith("TCL_CONFIG_SH=")
    monkeypatch.setenv("CAPYBASE_TCL_CONFIG_SH", "/real/tclConfig.sh")
    assert _B.suite_command("sqlite-history").endswith(
        "TCL_CONFIG_SH=/real/tclConfig.sh")
    # no other family's command depends on the environment
    assert _B.suite_command("php-history") == _B.C_TEST_COMMANDS["php-history"]


def test_pytest_suite_is_read_from_its_last_line():
    """pytest's last line on a pristine tree of flask-history-0001."""
    green = "492 passed in 0.99s"
    assert _B.suite_verdict("flask-history", 0, green) is True
    mixed = "100 passed, 3 skipped, 1 xfailed in 4.1s"
    assert _B.suite_verdict("flask-history", 0, mixed) is True
    # a failure, an empty run or a collection error is not a pass, even
    # when the exit code says otherwise
    for line in ("1 failed, 491 passed in 2.26s", "no tests ran in 0.01s",
                 "ERROR tests/test_basic.py", "2 passed, 1 error in 1.0s"):
        assert _B.suite_verdict("flask-history", 0, line) is None, line
    assert _B.suite_verdict("flask-history", 1, green) is False


def test_flask_suite_installs_from_the_lock_file_and_runs_there():
    cmd = _B.family_registration("flask-history")["test"]
    assert cmd.startswith("uv sync --frozen ")
    assert "uv run --no-sync pytest" in cmd
