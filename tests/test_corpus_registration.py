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
ADMITTED = frozenset()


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
