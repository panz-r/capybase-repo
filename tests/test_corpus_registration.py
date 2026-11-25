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
ADMITTED = frozenset({"duckdb-history"})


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
