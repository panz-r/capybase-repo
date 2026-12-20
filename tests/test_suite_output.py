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


def test_tester_tcl_names_what_failed_on_its_summary_line():
    """The harness ends a failing run with one line: its own mark, the
    heading, and then each failed test's name. What follows the line is
    not names — a warning the harness prints after the list, and its
    memory accounting."""
    text = ("3 errors out of 10 tests on x86_64 Linux 64-bit little-endian\n"
            "!Failures on these tests: alter-9.2 select-4.1 select-4.2\n"
            "Warning: a warning printed after the list\n"
            "All memory allocations freed - no leaks\n"
            "Number of malloc()  : -1 calls\n")
    assert [d.symbol for d in parse_suite_output(text)] == [
        "alter-9.2", "select-4.1", "select-4.2"]


def test_tester_tcl_names_what_failed_without_its_mark_too():
    """The harness prints that line with its mark in some eras of SQLite
    and without it in others. sqlite-history-0056's suite printed it bare
    — "4 errors out of 136945 tests", the heading, four names — and a
    reader pinned on the marked form alone named nothing: the gate failed
    with an empty feed, and the repair chain never started. What follows
    the line is not names in either form."""
    text = ("4 errors out of 136945 tests\n"
            "Failures on these tests: hook-7.1.4 hook-7.1.5 hook-7.3.4 hook-7.3.5\n"
            "All memory allocations freed - no leaks\n"
            "Maximum memory usage: 207200 bytes\n")
    assert [d.symbol for d in parse_suite_output(text)] == [
        "hook-7.1.4", "hook-7.1.5", "hook-7.3.4", "hook-7.3.5"]


def test_tester_tcl_names_what_failed_as_it_runs():
    """The harness prints each failing test's name on a line of its own,
    with the diagnosis under it: "Expected:" and "Got:" when the result
    differed, "Error:" when the test raised. A run that reaches its end
    repeats them under its summary heading; one that dies on an error of
    its own never does, and these lines are the only names it prints
    (sqlite-history-0059: the session tests failing one after another,
    then "invalid command name", and an empty feed to the gate). A passing
    test's line ends with "Ok" and names nothing."""
    text = ("sessA-4.0... Ok\n"
            "sessA-4.2...\n"
            "Expected: [{WRITE t1 0 X. {a b c d} {{} {} e f}}]\n"
            "     Got: []\n"
            "sessA-4.3...\n"
            "Expected: [{REMOVE t1 0 X. {a b c value} {}}]\n"
            "     Got: []\n"
            "Time: sessA.test 685 ms\n"
            "sessB-1.1...\n"
            "Error: row content differs\n"
            "1 2468\n"
            "\n"
            "sessB-1.2...\n"
            "Error: row content differs\n"
            "sessB-2.1...\n"
            "Error: no such row: 7\n"
            "\n")
    diags = parse_suite_output(text)
    assert [d.symbol for d in diags] == [
        "sessA-4.2", "sessA-4.3", "sessB-1.1", "sessB-1.2", "sessB-2.1"]
    assert diags[0].message == (
        "test failed: sessA-4.2\n"
        "Expected: [{WRITE t1 0 X. {a b c d} {{} {} e f}}]\n"
        "     Got: []")
    assert diags[2].message == ("test failed: sessB-1.1\n"
                                "Error: row content differs\n"
                                "1 2468")
    assert diags[4].message == "test failed: sessB-2.1\nError: no such row: 7"


def test_a_test_the_harness_only_started_is_not_a_failure():
    """A name alone on its line says a test began. It is a failure only
    with the harness's diagnosis under it; the line a dying harness leaves
    behind is read as nothing."""
    assert parse_suite_output("sessB-3.1...\nSegmentation fault\n") == []
    assert parse_suite_output("running\nsessB-3.1...\n") == []


def test_the_inline_names_and_the_summary_name_each_test_once():
    text = ("sessB-1.1...\n"
            "Error: row content differs\n"
            "\n"
            "1 errors out of 40 tests\n"
            "Failures on these tests: sessB-1.1 sessC-2.2\n")
    assert [d.symbol for d in parse_suite_output(text)] == [
        "sessB-1.1", "sessC-2.2"]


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


def test_an_unread_output_hands_its_failure_shaped_lines_on():
    """A harness whose format no reading covers: numbered lines of PASSED
    and FAILED and a count at the end. No test is named; the lines that
    say a failure still go on the record, marked as what they are, so a
    repair is shown the suite's own words instead of asked blind."""
    from capybase.suite_output import UNREAD_SUITE_PREFIX, unread_failure_lines

    text = ("[ok] 1\nPASSED test-1\nFAILED test-2\nPASSED test-3\n"
            "FAILED test-2\n120 tests, 117 passed, 3 failed\n")
    assert parse_suite_output(text) == []
    assert unread_failure_lines(text) == [
        f"{UNREAD_SUITE_PREFIX} FAILED test-2",
        f"{UNREAD_SUITE_PREFIX} 120 tests, 117 passed, 3 failed"]
    # a clean count is no failure, and nothing said yields nothing
    assert unread_failure_lines(
        "All tests passed\n120 tests, 120 passed, 0 failed\n") == []
    assert unread_failure_lines("") == []
    # the last lines stand, each once, at a bounded length
    many = "\n".join(f"FAILED test-{i}" for i in range(20))
    lines = unread_failure_lines(many)
    assert len(lines) == 12 and lines[-1].endswith("FAILED test-19")
    assert len(unread_failure_lines("x" * 500 + " failed")[0]) == (
        len(UNREAD_SUITE_PREFIX) + 1 + 200)


def test_doctest_names_the_check_and_its_file():
    diag = _one("src/x.cpp:123: ERROR: CHECK( x == y ) is NOT correct!\n"
                "  values: CHECK( 1 == 2 )\n")
    assert diag.path == "src/x.cpp"
    assert diag.symbol == "CHECK( x == y ) is NOT correct!"


def test_ctest_counts_its_lines_and_sets_its_labels_in_a_column():
    """Since 3.21 ctest counts each line (" 2/49 Test  #2: ..."), and its
    closing list sets the tests' labels in a column when they carry any.
    The parser read neither form, so a failed test of every ctest family
    went unnamed (nlohmann-json-history-0006: forty-nine "Not Run" lines
    and a closing list, and no diagnostic)."""
    counted = _one("      Start  2: b\n"
                   "  2/49 Test  #2: b ..................***Failed    0.02 sec\n"
                   "assertion x\n")
    assert counted.symbol == "b"
    assert "assertion x" in counted.message
    first, second = parse_suite_output(
        "The following tests FAILED:\n"
        "\t  2 - b (Failed)                         all\n"
        "\t  3 - c (Timeout)                        all\n")
    assert (first.symbol, second.symbol) == ("b", "c")


def test_ctest_names_a_test_that_never_ran_once_as_fallout():
    """A test whose program was not built is listed twice, in its line and
    in the closing list: one diagnostic, named after the test, and not a
    repair objective of its own — it did not run, and what kept it from
    running is elsewhere in the output."""
    diags = parse_suite_output(
        "      Start  1: a\n"
        "  1/49 Test  #1: a ...................***Not Run    0.00 sec\n"
        "      Start  2: b\n"
        "  2/49 Test  #2: b ...................***Not Run    0.00 sec\n"
        "\n"
        "The following tests FAILED:\n"
        "\t  1 - a (Not Run)                           all\n"
        "\t  2 - b (Not Run)                           all\n")
    assert [(d.symbol, d.role, d.message) for d in diags] == [
        ("a", "derivative", "test not run: a"),
        ("b", "derivative", "test not run: b")]
    # from the closing list alone
    (diag,) = parse_suite_output(
        "The following tests FAILED:\n\t  2 - b (Failed)   all\n"
        "\t  3 - c (Not Run)     all\n")[1:]
    assert (diag.symbol, diag.role) == ("c", "derivative")


def test_ctest_s_output_stops_at_the_next_counted_line():
    """The next test's counted line ends the excerpt of the one before."""
    diag = _one("  2/49 Test  #2: b .....***Failed  0.02 sec\n"
                "first line of its output\n"
                "  3/49 Test  #3: c .....   Passed    0.01 sec\n"
                "not part of b's output\n")
    assert diag.message == "test failed: b\nfirst line of its output"


def test_run_tests_php_s_progress_line_is_not_a_failure():
    """run-tests.php prints a line as each test starts, with the count for
    a name, and lists the failures under "FAILED TEST SUMMARY" at the end.
    The start lines read as failures with "TEST 21884/21905" for the test:
    a failing suite's list named no test that failed (php-history-0003)."""
    assert [(d.symbol, d.path) for d in parse_suite_output(
            "TEST 21893/21905 [ext/a/tests/x.phpt]\n"
            "PASS a passing test [ext/a/tests/x.phpt]\n"
            "FAILED TEST SUMMARY\n"
            "-----------------------------------------------------------------\n"
            "a failing test [ext/a/tests/y.phpt]\n")] == [
        ("a failing test", "ext/a/tests/y.phpt")]


def _numbered(number: int, title: str, outcome: str = "PASSED") -> str:
    """A line of redis's helper: a test's number and title as the test
    begins, padded, and its outcome at the end of the line once it is done."""
    return f"#{number:03d} {title:<68} {outcome}"


def test_redis_numbered_lines_name_the_tests_that_did_not_pass():
    """redis's helper before it kept a list of the failed tests: every
    test's number and title as it begins, PASSED at the line's end when it
    passed. A test that raised ends EXCEPTION, with what was caught under
    it; a reply that differed ends "!! ERROR expected", with the two replies
    under it. The titles of passing tests are not findings, whatever words
    they hold."""
    text = "\n".join([
        _numbered(1, "PING answers a fresh connection"),
        _numbered(2, "a command that needs an argument answers an error"),
        _numbered(3, "a ranked set is scored as it is filled", "EXCEPTION"),
        "Caught error: the peer closed the connection",
        "",
        "3 tests, 2 passed, 1 failed",
        "*** WARNING!!! 1 FAILED TESTS ***"])
    diag = _one(text)
    assert diag.symbol == "a ranked set is scored as it is filled"
    assert diag.message == (
        "test failed: a ranked set is scored as it is filled\n"
        "Caught error: the peer closed the connection")
    diag = _one("\n".join([
        _numbered(7, "a set pops a member that is present", "!! ERROR expected"),
        "'one'",
        "but got",
        "'two'",
        _numbered(8, "a set pops its last member"),
        "",
        "2 tests, 1 passed, 1 failed"]))
    assert diag.symbol == "a set pops a member that is present"
    assert diag.message == ("test failed: a set pops a member that is present\n"
                            "'one'\nbut got\n'two'")


def test_redis_a_numbered_title_with_no_outcome_did_not_pass():
    """The older helper printed nothing for a failed assertion and left the
    line open, so the next test's number follows on the same line; the
    newer one writes the assertion's text there. A run that dies inside a
    test leaves its title as the last one, the error under it. A skipped
    test is no failure."""
    older = (f"#004 {'a counter is one after two steps':<68} "
             + _numbered(5, "a counter is read back"))
    (diag,) = parse_suite_output(older)
    assert diag.symbol == "a counter is one after two steps"
    assert diag.message == "test failed: a counter is one after two steps"
    newer = (f"#009 {'a counter is one after two steps':<68}"
             "assertion:Expected '2' to be the same as '1'")
    (diag,) = parse_suite_output(newer)
    assert diag.symbol == "a counter is one after two steps"
    assert diag.message == ("test failed: a counter is one after two steps\n"
                            "assertion:Expected '2' to be the same as '1'")
    dead = "\n".join([
        f"#011 {'a key expires while it is being read':<68}",
        "[stderr]",
        "Bad protocol, '' as reply type byte",
        "    while executing",
        "\"main $::host $::port\""])
    (diag,) = parse_suite_output(dead)
    assert diag.symbol == "a key expires while it is being read"
    assert "Bad protocol" in diag.message
    assert parse_suite_output(
        _numbered(12, "a test this era cannot run", "SKIPPED")) == []


def test_redis_a_test_is_named_once_from_its_line_and_its_closing_list():
    """The helper that kept a list prints a failed test's title twice: on
    its numbered line, with the assertion's text, and in the closing list
    as "[err]: title in file". One diagnostic, from the line that carries
    the output."""
    text = "\n".join([
        f"#002 {'a list keeps its order':<68}"
        "assertion:Expected 'b' to be the same as 'a'",
        _numbered(3, "a list answers its length"),
        "\x1b[0;31m[err]\x1b[0m: a list keeps its order in tests/unit/type/list.tcl",
        "2 tests, 1 passed, 1 failed"])
    (diag,) = parse_suite_output(text)
    assert diag.symbol == "a list keeps its order"
    assert "assertion:" in diag.message
    # a closing list alone is read as it was
    (diag,) = parse_suite_output("\x1b[0;31m[err]\x1b[0m: a title in t.tcl\n")
    assert diag.symbol == "a title in t.tcl"


def test_catch2_names_the_case_above_a_failed_check():
    """Catch2 prints a case's name between two rules, then the file and
    line of the check that failed, then "FAILED:" and the check — and,
    where the case raised, "due to unexpected exception with message:".
    Its closing counts are not tests."""
    text = ("--------------------------------------------\n"
            "a key that is absent is not a null\n"
            "  a key that is out of range\n"
            "--------------------------------------------\n"
            "test/unit.cpp:412\n"
            "...................................................................\n"
            "\n"
            "test/unit.cpp:412: FAILED:\n"
            "  REQUIRE( j.at(\"absent\") == nullptr )\n"
            "due to unexpected exception with message:\n"
            "  out_of_range at 1, key 'absent' not found\n"
            "\n"
            "====================================================\n"
            "test cases:   27 |   26 passed | 1 failed\n"
            "assertions: 8082 | 8080 passed | 2 failed\n")
    diag = _one(text)
    assert diag.symbol == "a key that is absent is not a null / a key that is out of range"
    assert diag.path == "test/unit.cpp"
    assert diag.message == (
        "test failed: a key that is absent is not a null / "
        "a key that is out of range\n"
        "  REQUIRE( j.at(\"absent\") == nullptr )\n"
        "due to unexpected exception with message:\n"
        "  out_of_range at 1, key 'absent' not found")
