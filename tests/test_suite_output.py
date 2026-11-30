"""What the suite stage reads out of a failing suite's output.

The session gate's suite stage turns a failed test into one diagnostic
that names the test and carries the test's own output. These drive the
result formats in new text; no repository's output is reproduced here.
"""
from __future__ import annotations

from capybase.suite_output import parse_suite_output


def _one(text: str, roots: tuple = ()):
    (diag,) = parse_suite_output(text, roots)
    return diag


def test_tap_names_the_failed_test_and_keeps_its_output():
    diag = _one(
        "1..2\n"
        "ok 1 - passes\n"
        "not ok 2 - closes_a_socket\n"
        "# output from test `closes_a_socket'\n"
        "# the socket was not closed\n"
        "# \n"
        "ok 3 - also passes\n")
    assert diag.tool == "suite" and diag.role == "root_cause"
    assert diag.failure_class == "test_failed"
    assert diag.symbol == "closes_a_socket"
    assert diag.message == (
        "test failed: closes_a_socket\n"
        "output from test `closes_a_socket'\n"
        "the socket was not closed")


def test_a_tap_skip_or_todo_directive_is_no_failure():
    assert parse_suite_output("not ok 2 - off_platform # SKIP not here\n") == []
    assert parse_suite_output("not ok 2 - later # TODO\n") == []


def test_automake_lists_fail_and_error_and_never_xfail():
    text = ("PASS: test-a\nFAIL: test-b\nXFAIL: test-c\nERROR: test-d\n")
    assert [d.symbol for d in parse_suite_output(text)] == ["test-b", "test-d"]


def test_gtest_states_the_failure_before_its_verdict_line():
    diag = _one(
        "[ RUN      ] Util.Version\n"
        "Util.cpp:12: Failure\n"
        "Value: 3\n"
        "[  FAILED  ] Util.Version (0 ms)\n"
        "[==========] 3 tests ran.\n"
        "[  FAILED  ] Util.Version\n")        # the closing list repeats it
    assert diag.symbol == "Util.Version"
    assert diag.message == ("test failed: Util.Version\n"
                            "Util.cpp:12: Failure\nValue: 3")


def test_cargo_read_the_block_under_the_tests_heading():
    diag = _one(
        "test a ... ok\ntest tests::b ... FAILED\n"
        "test result: FAILED. 1 passed; 1 failed; 0 ignored\n"
        "failures:\n\n---- tests::b stdout ----\n"
        "thread panicked at 'boom'\n---- tests::b stdout ----\n"
        "failures:\n    tests::b\n")
    assert diag.symbol == "tests::b"
    assert diag.message == ("test failed: tests::b\n"
                            "thread panicked at 'boom'")


def test_ctest_reads_its_per_test_line_and_its_closing_list():
    per_line = _one("Test  #1: a ...   Passed    0.01 sec\n"
                    "Test  #2: b .....***Failed  0.02 sec\nassertion x\n")
    assert per_line.symbol == "b"
    assert "assertion x" in per_line.message
    first, second = parse_suite_output(
        "The following tests FAILED:\n\t  2 - b (Failed)\n\t  3 - c (Timeout)\n")
    assert (first.symbol, second.symbol) == ("b", "c")


def test_run_tests_php_lists_a_failed_test_with_its_file():
    text = ("FAILED TEST SUMMARY:\n-----\n"
            "Bug #7 a title [ext/standard/tests/bug7.phpt]\n"
            "PASS Bug #8 [ext/x.phpt]\n")
    (diag,) = parse_suite_output(text)
    assert diag.symbol == "Bug #7 a title"
    assert diag.path == "ext/standard/tests/bug7.phpt"


def test_tester_tcl_names_what_failed_after_its_heading():
    text = ("Failures on these tests: alter-9.2\n"
            "   select-4.1 select-4.2\n\n0 errors out of 10 tests\n")
    assert [d.symbol for d in parse_suite_output(text)] == [
        "alter-9.2", "select-4.1", "select-4.2"]


def test_redis_titles_are_read_without_their_colour_codes():
    diag = _one("\x1b[0;31m[err]\x1b[0m: a test title\n")
    assert diag.symbol == "a test title"


def test_an_assertion_line_is_a_finding_when_no_result_names_it():
    diag = _one("running\nx.c:4: f: Assertion `p' failed.\n")
    assert "Assertion `p' failed." in diag.message


def test_an_assertion_line_inside_a_tests_output_is_not_a_second_finding():
    text = ("not ok 1 - a\n# x.c:4: f: Assertion `p' failed.\n")
    assert len(parse_suite_output(text)) == 1


def test_a_passing_output_yields_nothing():
    assert parse_suite_output(
        "ok 1 - a\nPASS: b\n[  PASSED  ] 3 tests.\n"
        "100% tests passed, 0 tests failed out of 3\n") == []


def test_an_output_in_no_known_shape_yields_nothing():
    """The gate then fails without a repair feed; nothing is guessed."""
    assert parse_suite_output("something went wrong\n*** 1 failure\n") == []


def test_doctest_names_the_check_and_its_file():
    diag = _one("src/x.cpp:123: ERROR: CHECK( x == y ) is NOT correct!\n"
                "  values: CHECK( 1 == 2 )\n")
    assert diag.path == "src/x.cpp"
    assert diag.symbol == "CHECK( x == y ) is NOT correct!"
