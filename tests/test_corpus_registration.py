"""The corpus's registration tables (2026-11-25).

A family is admitted to trials only when it is registered with a test-suite
command and the success line that proves a green run of it. The set of
admitted families is pinned here so that admitting or removing one is a
deliberate, reviewed change: a command is entered only after its suite has
been seen passing on a pristine tree of the family on this machine.
"""

from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
from pathlib import Path

import pytest

import corpus._realworld_build as _B

#: Every family whose suite has been seen green on a pristine tree here.
#: duckdb-history: build/test/unittest on duckdb-history-0447, 2026-11-25.
#: php-history: the PHPT suite minus PHP_SUITE_EXCLUDED, on the tree of
#: php-src at merge 5ee2add76b44, 2026-11-25: 14,080 passed, 6,468 skipped,
#: none failed, exit 0. (That merge's conflict was a version define alone,
#: so it is not a case of the corpus.) Serial since 2026-11-30, by the
#: runner's own switch: php-history-0003 (PHP 8.5.11-dev, 21,905 tests)
#: passed in 228 s and php-history-0150 (PHP 8.5.5-dev, 21,584 tests) in
#: 248 s, one test process alive at a time; the first took 193 s while its
#: workers ran on every core.
#: jsonc-history: ctest on jsonc-history-0006, 22 tests, 2026-11-25. The
#: trees of 2012 to 2016 build with autotools and run their own `make
#: check`: four merges pass it (jsonc-history-0010, -0012, -0013 and -0016,
#: 2026-11-26). Three cases are in corpus/UNBUILDABLE.md.
#: fmt-history: ctest on fmt-history-0001, 15 tests, 2026-11-25. One case of
#: each of the family's 4 merge commits was given it, 2026-11-26: three pass,
#: 5 of the 6 cases. The other is in corpus/UNBUILDABLE.md.
#: flask-history: pytest from its own lock file on flask-history-0001, 492
#: tests, 2026-11-25. Only the three newest of the family's 51 merge
#: commits carry a lock file; one case of each merge was given a suite on
#: its own tree, 2026-11-26: two pass, 2 of the 74 cases. The other 72 are
#: in corpus/UNBUILDABLE.md.
#: clap-history: cargo test over the workspace, on clap-history-0003,
#: 2026-11-25. One case of each of the family's 9 merge commits was given
#: it, 2026-11-26: three pass, 6 of the 19 cases. The other 13 are in
#: corpus/UNBUILDABLE.md.
#: axum-history: the same, on axum-history-0005, 2026-11-25. One case of
#: each of the family's 6 merge commits was given it, 2026-11-26: two pass,
#: 11 of the 17 cases (three merges need PostgreSQL's client library for a
#: workspace example). The other 6 are in corpus/UNBUILDABLE.md.
#: sqlite-history: the repository's quicktest target under the conventional
#: limit on open files, on sqlite-history-0053 (2015) and -0008 (2023), both
#: 2026-11-25. The trees of 2013 and 2014 have no quicktest target.
#: libgit2-history: the repository's three local test runs, on the own tree
#: of four of its thirty-one cases (-0003, -0004, -0005 and -0007),
#: 2026-11-26. The other twenty-seven are in corpus/UNBUILDABLE.md.
#: libuv-history: the tree's own suite inside a terminal (the autotools
#: trees' `make check`, the hand-written Makefile's `make test`). One case of
#: each of the family's 47 merge commits was given it on the case's own tree
#: with the registered commands, 2026-11-27: 28 pass, 49 of the 84 cases. The
#: other 35 are in corpus/UNBUILDABLE.md.
#: tokio-history: cargo test over the workspace, on the trees of
#: tokio-history-0007, -0026, -0087 and -0118 (7 to 224 s), 2026-11-27. One
#: case of each of the family's 17 merge commits was given it: four pass, 4
#: of the 25 cases. The other 21 are in corpus/UNBUILDABLE.md.
#: sea-orm-history: the same, 2026-11-27. One case of each of the family's
#: 20 merge commits was given it (46 to 108 s): eleven pass, 15 of the 29
#: cases. The other 14 are in corpus/UNBUILDABLE.md.
#: serde-history: cargo test over the workspace, today's rustc kept to
#: warnings, 2026-11-27. One case of each of the family's 23 merge commits
#: was given it (12 to 54 s): ten pass, 19 of the 45 cases. The other 26 are
#: in corpus/UNBUILDABLE.md.
#: nlohmann-json-history: the library's own suite, built by the command
#: itself, 2026-11-27. One case of each of the family's 41 merge commits was
#: given it (16 to 313 s): twenty pass, 45 of the 71 cases. The other 26 are
#: in corpus/UNBUILDABLE.md.
#: redis-history: the repository's own Tcl suite with one client, in the
#: layout of its tree, 2026-11-28. One case of each of the family's 44 merge
#: commits was given it on the case's own tree (18 to 1077 s), and again
#: where its suite holds a replication test: 22 pass, 23 of the 54 cases.
#: The other 31 are in corpus/UNBUILDABLE.md.
#: The Rust families' suites run serially since 2026-11-30, by the test
#: binaries' own switch (--test-threads=1; cargo already ran one binary at
#: a time). Seen passing with it: axum-history-0005 (128 s), clap-history-
#: 0004 (311 s), sea-orm-history-0003 (203 s) and tokio-history-0007 (412 s),
#: each in the session of the trial program; serde-history-0006 (61 s) on
#: its own tree.
ADMITTED = frozenset({
    "duckdb-history", "php-history", "jsonc-history", "fmt-history",
    "flask-history", "clap-history", "axum-history",
    "sqlite-history", "libgit2-history", "libuv-history",
    "tokio-history", "sea-orm-history", "serde-history",
    "nlohmann-json-history", "redis-history"})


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


def _fake_php_tree(tmp_path: Path, *, jobs_in_help: bool) -> Path:
    """A tree whose runner records the arguments it was given. ``php``
    takes its own options and runs the script; ``run-tests.php`` prints
    its help on ``-h`` and otherwise one argument a line."""
    tree = tmp_path / ("runner-with-jobs" if jobs_in_help else "runner-serial")
    (tree / "sapi" / "cli").mkdir(parents=True)
    php = tree / "sapi" / "cli" / "php"
    php.write_text(
        "#!/bin/sh\n"
        "while [ $# -gt 0 ]; do\n"
        '  case "$1" in\n'
        "    -n) shift ;;\n"
        "    -d) shift 2 ;;\n"
        "    *) break ;;\n"
        "  esac\n"
        "done\n"
        'exec sh "$@"\n')      # the first argument left is the script
    php.chmod(0o755)
    help_text = ["Synopsis:", "    php run-tests.php [options] [files]"]
    if jobs_in_help:
        help_text.append(
            "    -j<workers> Run up to <workers> simultaneous testing"
            " processes in parallel.")
    help_text.append("    -l <file>   Read the testfiles to be executed from <file>.")
    (tree / "run-tests.php").write_text(
        "#!/bin/sh\n"
        'for a in "$@"; do\n'
        '  case "$a" in -h|--help)\n'
        "    printf '%s\\n' " + " ".join(shlex.quote(x) for x in help_text) + "\n"
        "    exit 0 ;;\n"
        "  esac\n"
        "done\n"
        'printf \'%s\\n\' "$@"\n')
    (tree / "run-tests.php").chmod(0o755)
    return tree


def _what_the_runner_got(tree: Path, cmd: str) -> list:
    """The command run in the fake tree: what reached the runner."""
    run = subprocess.run(["sh", "-c", cmd], cwd=tree, capture_output=True,
                         text=True, timeout=60,
                         env={k: v for k, v in os.environ.items()
                              if k != "CAPYBASE_BUILD_JOBS"})
    assert run.returncode == 0, run.stderr
    return run.stdout.split("\n")


def test_php_suite_runs_one_test_at_a_time_under_a_memory_limit(monkeypatch,
                                                                tmp_path):
    """The machine the trials run on is loaded: one test at a time, and a
    test keeps a memory limit unless it declares a larger one itself.

    One test at a time is the runner's switch to pass, not its default:
    since PHP 7.4 run-tests.php starts one worker per CPU. The switch is
    passed where the runner's help lists an option that starts with -j
    (the trees write it `-j<workers>`); a runner without a parallel mode
    is left its own arguments."""
    monkeypatch.delenv("CAPYBASE_BUILD_JOBS", raising=False)
    cmd = _B.clamp_build_jobs(_B.family_registration("php-history")["test"])
    assert "-d memory_limit=-1" not in cmd
    # the runner's log goes to a file; only its tail is printed, so the
    # summary is what the harness captures
    assert '> "$O" 2>&1' in cmd and 'tail -n 45 "$O"' in cmd
    with_jobs = _what_the_runner_got(
        _fake_php_tree(tmp_path, jobs_in_help=True), cmd)
    without = _what_the_runner_got(
        _fake_php_tree(tmp_path, jobs_in_help=False), cmd)
    assert with_jobs[:3] == ["-n", "-q", "-j1"]
    assert without[:2] == ["-n", "-q"]
    assert not [a for a in without if a.startswith("-j")]


def test_php_suite_names_every_test_it_leaves_out():
    """Each excluded test is in the command, so the list in the table and
    the command cannot drift apart."""
    cmd = _B.family_registration("php-history")["test"]
    assert len(_B.PHP_SUITE_EXCLUDED) == len(set(_B.PHP_SUITE_EXCLUDED))
    for path in _B.PHP_SUITE_EXCLUDED:
        assert f'! -path "$PWD/{path}"' in cmd, path
    assert cmd.count('! -path "$PWD/') == len(_B.PHP_SUITE_EXCLUDED)


def test_php_suite_names_each_test_by_its_full_path():
    """run-tests.php writes the test's directory into {PWD}. By a list of
    relative names the two opcache file cache tests failed on a tree of
    php-history-0002 ("opcache.file_cache must be a full path"), and each
    passed by its full path."""
    cmd = _B.family_registration("php-history")["test"]
    assert 'find "$PWD" -name \'*.phpt\'' in cmd
    assert "find . " not in cmd and "! -path './" not in cmd


def test_ctest_suites_are_read_from_their_summary():
    """ctest's summary, as printed on pristine trees of the three families."""
    green = "100% tests passed, 0 tests failed out of 22"
    for family in ("jsonc-history", "fmt-history", "libgit2-history"):
        assert _B.suite_verdict(family, 0, green) is True
        # a tree that registered no test has not run a suite, and one
        # failed test is not a pass
        empty = "100% tests passed, 0 tests failed out of 0"
        failed = "99% tests passed, 1 tests failed out of 100"
        assert _B.suite_verdict(family, 0, empty) is None
        assert _B.suite_verdict(family, 0, failed) is None
        assert _B.suite_verdict(family, 1, green) is False


def test_jsonc_suite_follows_the_trees_build_system():
    """The cmake trees (2020 on) run ctest. The autotools trees carry no
    CMakeLists.txt and run their own `make check`, under the flag that undoes
    the tree's -Werror, last on make's command line (the tree's configure
    writes its own flags after any CFLAGS the caller exports)."""
    cmd = _B.C_TEST_COMMANDS["jsonc-history"]
    cmake, autotools = cmd.split("; else ")
    assert cmake.startswith("if [ -f CMakeLists.txt ]; then cmake -B build")
    assert cmake.rstrip().endswith("ctest --test-dir build --output-on-failure")
    assert autotools.rstrip(" fi;").startswith("make check CFLAGS=")
    assert autotools.index("sed -n") < autotools.index("-Wno-error")
    assert "-j4" not in cmd and "-j1" in cmd


def test_registered_commands_name_one_job_where_they_name_any():
    """The driver rewrites every jobs token in a registered command to the
    harness's own job count before the command runs, so a registration
    spelling another count said something that never ran. Every entry that
    carries a jobs token names one job, the count the harness uses unless
    the launch names another."""
    for table in (_B.C_BUILD_COMMANDS, _B.C_TEST_COMMANDS):
        for family, cmd in table.items():
            named = _B._JOBS_TOKEN_RE.findall(cmd)
            assert set(named) <= {"-j1"}, (family, named)


def test_jsonc_suite_is_read_from_either_summary():
    """automake's block on an autotools tree, as jsonc-history-0013 printed
    it (12 tests under valgrind). ctest's line is covered with the other
    ctest families. A failing, erroring or empty block is no pass."""
    block = ("Testsuite summary for json-c 0.12.99\n"
             "=====\n# TOTAL: 13\n# PASS:  13\n# SKIP:  0\n# XFAIL: 0\n"
             "# FAIL:  0\n# XPASS: 0\n# ERROR: 0\n=====\n")
    assert _B.suite_verdict("jsonc-history", 0, block) is True
    for broken in (block.replace("# FAIL:  0", "# FAIL:  1"),
                   block.replace("# ERROR: 0", "# ERROR: 1"),
                   block.replace("# TOTAL: 13", "# TOTAL:  0"),
                   block.replace("# PASS:  13", "# PASS:  0")):
        assert _B.suite_verdict("jsonc-history", 0, broken) is None, broken
        assert _B.suite_verdict("jsonc-history", 2, broken) is False


def test_libuv_suite_runs_inside_a_terminal(tmp_path):
    """libuv's tty test asks the terminal it has for a size and asserts a
    width over ten. A harness has no terminal to give it, and on nine trees
    of the family that test was the only one that failed (libuv-history-0056:
    "width=0 height=0"); `script` is no help either, since it hands the child
    a terminal of 0 by 0. The command runs the tree's own suite inside a
    pseudo-terminal of 40 rows and 100 columns: `make check` where the tree
    has a configure.ac, the hand-written Makefile's `make test` elsewhere,
    under the flags of the build."""
    cmd = _B.family_registration("libuv-history")["test"]
    automake, _, makefile = cmd.partition("; else ")
    head = "if [ -f configure.ac ]; then "
    assert automake.startswith(head) and automake.endswith(' "make check"')
    runner = automake[len(head):-len(' "make check"')]
    # the suite is one argument to the runner, on either arm: as two, the
    # runner got `make` alone, and every autotools tree read "Nothing to be
    # done for 'all'"
    assert makefile == runner + " \"make test CFLAGS='-std=gnu99 -fpermissive'\"; fi"

    def tree(name, configure_ac, recipe):
        t = tmp_path / name
        t.mkdir()
        if configure_ac:
            (t / "configure.ac").write_text("AC_INIT([x], [1])\n")
        # `all` first: a plain `make` would stop there and print "built"
        (t / "Makefile").write_text(
            "all:\n\t@echo built\n"
            + ("check" if configure_ac else "test") + ":\n" + recipe)
        return t

    green = "\t@stty size; echo '[% 100|+   4|-   0]: Done.'\n"
    for name, configure_ac in (("hand", False), ("auto", True)):
        p = subprocess.run(["bash", "-c", cmd], cwd=tree(name, configure_ac, green),
                           capture_output=True, text=True)
        assert p.returncode == 0, p.stderr
        assert p.stdout.splitlines()[0].split() == ["40", "100"], p.stdout
        assert _B.suite_verdict("libuv-history", p.returncode, p.stdout) is True
    # the Makefile's flags ride along, and a failing recipe is a failure
    flags = tree("flags", False, "\t@echo CFLAGS=$(CFLAGS)\n")
    p = subprocess.run(["bash", "-c", cmd], cwd=flags, capture_output=True, text=True)
    assert "CFLAGS=-std=gnu99 -fpermissive" in p.stdout, p.stdout
    red = tree("red", False, "\t@exit 3\n")
    p = subprocess.run(["bash", "-c", cmd], cwd=red, capture_output=True, text=True)
    assert p.returncode != 0
    # the shape of the oldest tree: the runner counts its failures and
    # exits 0 all the same
    flat = tree("flat", False, "\t@echo '[% 100|+  96|-   4]: Done.'\n")
    p = subprocess.run(["bash", "-c", cmd], cwd=flat, capture_output=True, text=True)
    assert p.returncode == 0
    assert _B.suite_verdict("libuv-history", p.returncode, p.stdout) is None


def test_libuv_suite_is_read_from_automake_or_the_runner_s_last_count():
    """automake's lines on an autotools tree (libuv-history-0001: "PASS:
    test/run-tests", then "1 test passed"); the count the hand-written
    Makefile's runner prints last, in the format of each of its eras
    (libuv-history-0100: "[% 100|+  96|-   4]: Done."; the 2013 trees count
    the TODO and the skipped tests after the failures). A count with no test
    in it is no suite."""
    block = ("PASS: test/run-tests\n=============\n1 test passed\n"
             "=============\n")
    assert _B.suite_verdict("libuv-history", 0, block) is True
    for green in ("[% 100|+  96|-   0]: Done.",
                  "[% 130|+ 129|-   0|T   0|S   1]: Done."):
        assert _B.suite_verdict("libuv-history", 0, green) is True, green
    for red in ("FAIL: test/run-tests\n=============\n1 test failed\n",
                "[% 100|+  96|-   4]: Done.",
                "[% 130|+ 128|-   1|T   0|S   0]: Done.",
                "[%   0|+   0|-   0]: Done."):
        assert _B.suite_verdict("libuv-history", 0, red) is None, red
        assert _B.suite_verdict("libuv-history", 4, red) is False, red


def test_libgit2_suite_configures_builds_and_runs_its_local_tests_with_one_job():
    """libgit2's suite is built by the same configure as its library, with
    every dependency inside the tree. The command configures the tree
    itself, so it does not depend on how the tree was configured before,
    and builds with one job.

    Its default run also selects the tests that clone from hosts on the
    public network: one of them hung on a host that did not answer. The
    command selects the repository's three local runs instead."""
    reg = _B.family_registration("libgit2-history")
    assert reg["test"] == (
        "cmake -B build -S . -DCMAKE_POLICY_VERSION_MINIMUM=3.5 "
        ">/dev/null 2>&1 && cmake --build build -j1 >/dev/null 2>&1 "
        "&& ctest --test-dir build --output-on-failure "
        "-R '^(offline|invasive|util)$'")
    assert _B.C_BUILD_COMMANDS["libgit2-history"] == "cmake --build build"
    # a tree whose tests the selection does not match has not run a suite
    none = "No tests were found!!!"
    assert _B.suite_verdict("libgit2-history", 0, none) is None


def test_fmt_suite_turns_its_tests_on_and_builds_with_one_job():
    """The harness's own configure of a fmt tree leaves the tests off; the
    suite's command turns them on, and builds serially."""
    cmd = _B.family_registration("fmt-history")["test"]
    assert "-DFMT_TEST=ON" in cmd and "build -j1" in cmd
    assert cmd.endswith("ctest --test-dir build --output-on-failure")


def test_sqlite_suite_is_read_from_the_test_binary_s_summary():
    """The test binary's summary, as printed on pristine trees of
    sqlite-history-0053 and -0027, and under `make test` on the tree of
    sqlite-history-0070, which has no quick target."""
    short = "0 errors out of 137181 tests"
    long = ("0 errors out of 248678 tests "
            "on x670E Linux 64-bit little-endian")
    assert _B.suite_verdict("sqlite-history", 0, short) is True
    assert _B.suite_verdict("sqlite-history", 0, long) is True
    # the fuzzcheck step of `make test` prints a summary of its own before
    # the suite's; it is no proof of the suite
    fuzzcheck = ("fuzzcheck: 0 errors out of 20557 tests in 11.329 seconds\n"
                 + short)
    assert _B.suite_verdict("sqlite-history", 0, fuzzcheck) is True
    fuzzcheck_only = "fuzzcheck: 0 errors out of 20557 tests in 11.329 seconds"
    assert _B.suite_verdict("sqlite-history", 0, fuzzcheck_only) is None
    # a run that counted an error, or no test, has not passed; a count
    # that merely starts with a zero is not a zero
    for out in ("3 errors out of 137182 tests",
                "10 errors out of 137182 tests",
                "0 errors out of 0 tests"):
        assert _B.suite_verdict("sqlite-history", 0, out) is None, out
    assert _B.suite_verdict("sqlite-history", 1, short) is False


def test_sqlite_suite_runs_with_the_conventional_limit_on_open_files():
    """The suite's oserror tests open 2,000 handles and expect to run out of
    descriptors. This machine hands a process half a million open files, and
    on a pristine tree of sqlite-history-0053 those three tests were the
    only failures."""
    cmd = _B.family_registration("sqlite-history")["test"]
    assert cmd.startswith("export NJOB=1; ulimit -n 1024; if make -n quicktest")
    # the Tcl tree reaches the test binary through configure, not the command
    assert "TCL_CONFIG_SH" not in cmd


def test_sqlite_suite_runs_the_target_the_tree_has(tmp_path):
    """The quick target is in the trees from 2015-06-10 on. The 52 merges
    before it have no such rule and offer `make test` instead, which runs
    the same test files and prints the same summary. The command asks make
    for the quick target before it chooses, and runs one target either way,
    under the same flags. On the tree of sqlite-history-0070 (2015-05-27)
    it chose `make test`, and the suite passed."""
    cmd = _B.C_TEST_COMMANDS["sqlite-history"]
    guard, _, run = cmd.partition("; make $T")
    assert guard == ("export NJOB=1; ulimit -n 1024; if make -n quicktest "
                     "CFLAGS='-std=gnu99 -O1' >/dev/null 2>&1; "
                     "then T=quicktest; else T=test; fi")
    assert run == " CFLAGS='-std=gnu99 -O1'"

    def choice(makefile):
        (tmp_path / "Makefile").write_text(makefile)
        p = subprocess.run(["bash", "-c", guard + '; echo "choice=$T"'],
                           cwd=tmp_path, capture_output=True, text=True)
        assert p.returncode == 0, p.stderr
        return p.stdout.strip().splitlines()[-1]

    assert choice("all:\n\ttrue\n") == "choice=test"
    assert choice("quicktest:\n\ttrue\n") == "choice=quicktest"


def test_a_registered_command_is_the_table_s_own(monkeypatch):
    """sqlite's command used to be completed from the environment when a
    case was loaded, and a trial that had not exported the variable ran it
    incomplete. A command now stands whole in the table, whatever the
    environment holds."""
    monkeypatch.setenv("CAPYBASE_TCL_CONFIG_SH", "/p/tcl8.6/tclConfig.sh")
    for dataset in ("sqlite-history", "php-history", "flask-history"):
        assert _B.suite_command(dataset) == _B.C_TEST_COMMANDS[dataset]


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


def test_cargo_suite_is_read_from_a_test_binary_s_summary():
    """cargo's summary lines, as printed on pristine trees of
    clap-history-0003 and axum-history-0005. A workspace holds many test
    binaries, and most of them select no test: those print a zero count."""
    green = ("test result: ok. 0 passed; 0 failed; 0 ignored; 0 measured; "
             "0 filtered out; finished in 0.00s\n"
             "\tRunning tests/examples.rs (target/debug/deps/examples-80)\n"
             "test result: ok. 77 passed; 0 failed; 0 ignored; 0 measured; "
             "0 filtered out; finished in 0.01s\n")
    assert _B.suite_verdict("clap-history", 0, green) is True
    # a workspace where nothing ran a test has not run a suite
    empty = green[:green.index("\tRunning")]
    assert _B.suite_verdict("clap-history", 0, empty) is None
    # a binary that failed keeps its count of passes: the exit code says
    # it did not pass, and so must the read
    failed = green.replace(
        "ok. 77 passed; 0 failed", "FAILED. 76 passed; 1 failed")
    assert _B.suite_verdict("clap-history", 101, failed) is False
    assert _B.suite_verdict("clap-history", 1, green) is False
    assert _B.suite_verdict("axum-history", 0, green) is True
    assert _B.suite_verdict("axum-history", 0, empty) is None


@pytest.mark.parametrize("family",
                         ["clap-history", "axum-history", "tokio-history",
                          "sea-orm-history"])
def test_the_rust_suites_run_serially(family):
    """The harness rewrites a ``-j`` a command carries and adds none; cargo
    without one builds on every core. It runs one test binary at a time,
    but a binary's tests take a thread a core unless the binary is told
    otherwise: the arguments after the second ``--`` are the binaries'."""
    cmd = _B.family_registration(family)["test"]
    assert cmd == "cargo test -j1 --workspace -- --test-threads=1"
    # the harness's clamp leaves the binaries' argument as it is
    assert _B.clamp_build_jobs(cmd) == cmd


def test_serde_suite_caps_the_lints_and_leaves_out_the_nightly_crate():
    """serde's trees deny their own lints, which today's rustc reports, and
    the trees of 2017-04 hold a crate no stable compiler builds. The command
    caps the lints before anything else, names the crate it leaves out by
    its manifest, builds with one job, and is read by cargo's summary."""
    reg = _B.family_registration("serde-history")
    cmd = reg["test"]
    assert cmd.startswith("export RUSTFLAGS=--cap-lints=warn; ")
    assert 'test_suite/no_std/Cargo.toml' in cmd
    assert cmd.endswith(
        'cargo test -j1 --workspace ${N:+--exclude "$N"} -- --test-threads=1')
    assert _B.clamp_build_jobs(cmd) == cmd
    assert reg["test_ok"] == _B._CARGO_OK
    green = "test result: ok. 37 passed; 0 failed; 0 ignored; 0 measured\n"
    assert _B.suite_verdict("serde-history", 0, green) is True
    assert _B.suite_verdict("serde-history", 101, green) is False


#: Every Rust family whose suite is registered — read off the suite table,
#: never written by hand: a family added there and not to the gate table is
#: the case the next test exists to catch.
RUST_SUITES = {d for d, c in _B.C_TEST_COMMANDS.items() if "cargo test" in c}


@pytest.mark.parametrize("family", sorted(d for d in RUST_SUITES
                                          if d != "serde-history"))
def test_the_rust_gate_is_the_suite_under_check(family):
    """The eval harness's own Rust checks — the toolchain-era probe, the
    oracle probe, the pristine baseline — judge a tree by the family's
    registered build: the suite's workspace at one job, and the targets
    ``cargo test`` compiles. A bare ``cargo check`` built the root package's
    library alone, and refused trees the suite builds."""
    suite = _B.family_registration(family)["test"]
    gate = _B.cargo_check_command(family)
    assert suite == "cargo test -j1 --workspace -- --test-threads=1"
    assert gate == "cargo check -j1 --workspace --lib --bins --tests --examples"
    assert _B.clamp_build_jobs(gate) == gate


def test_serde_s_gate_runs_under_its_suite_s_environment():
    """serde's trees deny their own lints, which today's rustc reports. The
    suite caps them before its command, and the gate is composed of the same
    environment: under a bare check every case of the family read "toolchain
    dead" on an unused import."""
    suite = _B.family_registration("serde-history")["test"]
    gate = _B.cargo_check_command("serde-history")
    assert suite[:suite.index("cargo test")] == gate[:gate.index("cargo check")]
    assert gate.endswith(
        "cargo check -j1 --workspace --lib --bins --tests --examples "
        '${N:+--exclude "$N"}')
    assert _B.clamp_build_jobs(gate) == gate


def test_every_rust_family_with_a_suite_registers_its_gate():
    """The gate is entered beside the suite, never left to the bare check:
    a Rust family registered by its suite and not by its gate would be judged
    by the bare check again, with no red test. The membership is the suite
    table's own — a list written beside it would pass the day it mattered."""
    assert RUST_SUITES, "no Rust suite is registered: the table has changed"
    assert RUST_SUITES <= set(_B.CARGO_CHECK_COMMANDS)
    # a family with no gate of its own has none: nothing was verified for it
    assert _B.cargo_check_command("php-history") == ""


def test_nlohmann_suite_is_read_by_either_summary():
    """nlohmann/json's suite builds inside the command, one job, and leaves
    out the test today's C++ library rejects and the tests that fetch from
    the network. It is read by ctest's summary, or by the line of the one
    test program of the 2016-01 trees; a run of no test is no suite."""
    reg = _B.family_registration("nlohmann-json-history")
    cmd = reg["test"]
    assert "cmake --build bt -j1 -- -k" in cmd
    assert "--target download_test_data" in cmd
    assert "[ -e bt/CMakeCache.txt ] && rm -rf bt; " in cmd
    assert cmd.endswith("then bt/json_unit; R=$?; else ctest --test-dir bt "
                        "--output-on-failure -j1 "
                        "-E '^(test-allocator|download_test_data|cmake_)'; "
                        "R=$?; fi; awk '/^ *\\[ *[0-9]+% *\\] / "
                        "{ skip = /test-allocator/ } !skip && "
                        "/: (fatal )?error: |undefined reference/ "
                        "&& !seen[$0]++' $H/build.log | head -n 40; "
                        "rm -rf $H; exit $R")
    assert _B.clamp_build_jobs(cmd) == cmd
    assert _B.suite_verdict(
        "nlohmann-json-history", 0,
        "100% tests passed, 0 tests failed out of 49\n") is True
    assert _B.suite_verdict(
        "nlohmann-json-history", 0,
        "All tests passed (8082 assertions in 27 test cases)\n") is True
    assert _B.suite_verdict(
        "nlohmann-json-history", 8,
        "98% tests passed, 2 tests failed out of 80\n") is False
    for empty in ("100% tests passed, 0 tests failed out of 0\n",
                  "All tests passed (0 assertions in 27 test cases)\n",
                  "No tests were found!!!\n"):
        assert _B.suite_verdict("nlohmann-json-history", 0, empty) is None


_FAKE_CMAKE = (
    "#!/bin/sh\n"
    'case "$1" in\n'
    '  -S) mkdir -p bt; : > bt/CMakeCache.txt; exit 0 ;;\n'
    "  --build)\n"
    '    case " $* " in *" --target download_test_data "*) exit 0 ;; esac\n'
    '    cat "$FAKE_BUILD_LOG"; exit 2 ;;\n'
    "esac\n"
    "exit 99\n")
#: ``FAKE_TESTS`` is how many tests ctest lists; a tree of 2016-01 lists none
_FAKE_CTEST = (
    "#!/bin/sh\n"
    'case " $* " in\n'
    '  *" -N "*) i=1; while [ "$i" -le "${FAKE_TESTS:-1}" ]; do '
    'echo "Test #$i: test-udt"; i=$((i+1)); done; exit 0 ;;\n'
    "esac\n"
    'cat "$FAKE_CTEST_OUT"; exit "$FAKE_CTEST_RC"\n')
#: a build log as cmake's makefiles print it: the test the suite leaves out
#: fails as it always does today; a test the suite needs fails too, in two
#: of its programs; one fails to link
_BUILD_LOG = (
    "[  1%] Building CXX object test/CMakeFiles/test-allocator.dir/src/unit-allocator.cpp.o\n"
    "/usr/include/c++/15/bits/alloc_traits.h:85:31: error: static assertion failed\n"
    "make: *** [test/CMakeFiles/test-allocator.dir/build.make:76: "
    "test/CMakeFiles/test-allocator.dir/src/unit-allocator.cpp.o] Error 1\n"
    "[ 50%] Building CXX object test/CMakeFiles/test-udt.dir/src/unit-udt.cpp.o\n"
    "In file included from /tree/include/nlohmann/json.hpp:58:\n"
    "/tree/include/nlohmann/detail/input/parser.hpp:1234:56: error: "
    "'json_sax_dom_parser' has no member named 'x'\n"
    "/tree/include/nlohmann/detail/input/parser.hpp:1240:5: warning: unused variable\n"
    "/tree/include/nlohmann/detail/input/parser.hpp:1241:5: note: in expansion of macro\n"
    "make: *** [test/CMakeFiles/test-udt.dir/build.make:76: "
    "test/CMakeFiles/test-udt.dir/src/unit-udt.cpp.o] Error 1\n"
    "[ 60%] Linking CXX executable test-unicode\n"
    "/usr/bin/ld: unit-unicode.cpp:(.text+0x10): undefined reference to `foo::bar()'\n"
    "[ 70%] Linking CXX executable test-allocator\n"
    "/usr/bin/ld: unit-allocator.cpp:(.text+0x10): undefined reference to `q::r()'\n"
    "[ 75%] Building CXX object test/CMakeFiles/test-wstring.dir/src/unit-wstring.cpp.o\n"
    "In file included from /tree/include/nlohmann/json.hpp:58:\n"
    "/tree/include/nlohmann/detail/input/parser.hpp:1234:56: error: "
    "'json_sax_dom_parser' has no member named 'x'\n")
_CTEST_FAILED = "Unable to find executable: /tree/bt/test/test-udt\n"
_CTEST_PASSED = "100% tests passed, 0 tests failed out of 49\n"


def _run_suite(tree: Path, monkeypatch, *, build_log: str, ctest_out: str,
               ctest_rc: int, tests: int = 1) -> subprocess.CompletedProcess:
    (tree / "build.log").write_text(build_log)
    (tree / "ctest.out").write_text(ctest_out)
    monkeypatch.setenv("PATH", f"{tree / 'bin'}:/usr/bin:/bin")
    monkeypatch.setenv("TMPDIR", str(tree / "tmp"))
    monkeypatch.setenv("FAKE_BUILD_LOG", str(tree / "build.log"))
    monkeypatch.setenv("FAKE_CTEST_OUT", str(tree / "ctest.out"))
    monkeypatch.setenv("FAKE_CTEST_RC", str(ctest_rc))
    monkeypatch.setenv("FAKE_TESTS", str(tests))
    monkeypatch.delenv("CAPYBASE_BUILD_JOBS", raising=False)
    cmd = _B.clamp_build_jobs(
        _B.family_registration("nlohmann-json-history")["test"])
    return subprocess.run(["sh", "-c", cmd], cwd=tree, capture_output=True,
                          text=True, timeout=60)


def _error_lines(out: str) -> list:
    return [ln for ln in out.split("\n")
            if ": error: " in ln or "undefined reference" in ln]


def test_nlohmann_suite_keeps_the_build_errors(tmp_path, monkeypatch):
    """A test program that does not compile has to reach the gate with its
    error, and has to fail the run even where an earlier build left its
    program behind. The command wrote the build's output to a log and
    deleted it, so a session's gate read "exit 8, Unable to find
    executable" and had nothing to give the repair ladder
    (nlohmann-json-history-0006: build and suite green on either parent's
    whole file, the commit carried through on the merged one); and on a
    tree built before, a later header that kept a test program from
    compiling left the old program in place for ctest to run: the first
    form of this fix printed the errors and still passed.

    The suite's build directory is the command's own: one it configured
    before (a cache in it) is removed first. After the run the command
    prints the build's error lines, each once, those of the test it
    leaves out excepted, and the exit code is still the run's. A green
    run prints none."""
    tree = tmp_path / "json"
    (tree / "bin").mkdir(parents=True)
    (tree / "tmp").mkdir()
    # what an earlier build leaves: the command's cache and a test program
    (tree / "bt").mkdir()
    (tree / "bt" / "CMakeCache.txt").write_text("cache\n")
    (tree / "bt" / "test-udt").write_text("the program of an earlier build\n")
    for name, body in (("cmake", _FAKE_CMAKE), ("ctest", _FAKE_CTEST)):
        (tree / "bin" / name).write_text(body)
        (tree / "bin" / name).chmod(0o755)
    run = _run_suite(tree, monkeypatch, build_log=_BUILD_LOG,
                     ctest_out=_CTEST_FAILED, ctest_rc=8)
    assert run.returncode == 8, run.stderr
    assert _CTEST_FAILED in run.stdout
    # the same error in two test programs is printed once
    assert _error_lines(run.stdout) == [
        "/tree/include/nlohmann/detail/input/parser.hpp:1234:56: error: "
        "'json_sax_dom_parser' has no member named 'x'",
        "/usr/bin/ld: unit-unicode.cpp:(.text+0x10): "
        "undefined reference to `foo::bar()'"]
    # the program of the earlier build is gone
    assert [p.name for p in (tree / "bt").iterdir()] == ["CMakeCache.txt"]
    assert sorted(p.name for p in (tree / "tmp").iterdir()) == []
    green = _BUILD_LOG.replace(
        "/tree/include/nlohmann/detail/input/parser.hpp:1234:56: error: "
        "'json_sax_dom_parser' has no member named 'x'",
        " 1234 |     return sax->x();").replace(
        "unit-unicode.cpp:(.text+0x10): undefined reference to `foo::bar()'",
        "unit-unicode.cpp:(.text+0x10)").replace(
        "unit-allocator.cpp:(.text+0x10): undefined reference to `q::r()'",
        "unit-allocator.cpp:(.text+0x10)")
    run = _run_suite(tree, monkeypatch, build_log=green,
                     ctest_out=_CTEST_PASSED, ctest_rc=0)
    assert (run.returncode, _error_lines(run.stdout)) == (0, [])
    # a directory that carries no cache of the command's is not its own
    shutil.rmtree(tree / "bt")
    (tree / "bt").mkdir()
    (tree / "bt" / "not-mine").write_text("kept\n")
    run = _run_suite(tree, monkeypatch, build_log=green,
                     ctest_out=_CTEST_PASSED, ctest_rc=0)
    assert (run.returncode, sorted(p.name for p in (tree / "bt").iterdir())) \
        == (0, ["CMakeCache.txt", "not-mine"])
    # the trees of 2016-01: one program at the root of the build directory
    # (no cache of the command's there before, as on a tree never built)
    (tree / "bt" / "CMakeCache.txt").unlink()
    (tree / "bt" / "not-mine").unlink()
    program = tree / "bt" / "json_unit"
    program.write_text("#!/bin/sh\necho 'All tests passed (8082 assertions "
                       "in 27 test cases)'\n")
    program.chmod(0o755)
    run = _run_suite(tree, monkeypatch, build_log=green, ctest_out="",
                     ctest_rc=0, tests=0)
    assert (run.returncode, _B.suite_verdict(
        "nlohmann-json-history", run.returncode, run.stdout)) == (0, True)
    program.unlink()
    run = _run_suite(tree, monkeypatch, build_log=_BUILD_LOG, ctest_out="",
                     ctest_rc=0, tests=0)
    assert run.returncode == 127          # bt/json_unit was not built
    assert _error_lines(run.stdout)       # and the errors say why
    assert _B.suite_verdict("nlohmann-json-history", run.returncode,
                            run.stdout) is False


def test_nlohmann_configure_takes_the_integer_header_along():
    """The harness's own configure of a json tree force-includes <cstdint>,
    as the suite's build does: the tree of 2015-01 uses the fixed-width
    integer types without naming the header, and did not build without it
    (nlohmann-json-history-0071, read on its build log)."""
    prep = _B.C_PREPARE_COMMANDS["nlohmann-json-history"]
    assert prep.endswith(
        "-DCMAKE_CXX_FLAGS='-DSIGSTKSZ=32768 -std=c++11 -fpermissive "
        "-Wno-error -include cstdint'")


def test_redis_suite_follows_the_layout_of_its_tree():
    """redis's own Tcl suite runs with one client where its runner takes the
    option, and directly where the launcher would not run. A helper or
    launcher of 2011-09 to 2012-03 names a tclsh8.5 that a host need not
    have (redis-history-0033 and -0034, 2026-11-28): a link of the host's
    tclsh goes under that name for the run. The script of the 2010-03 trees
    connects to the loopback interface's default port whatever it is given
    and empties what it finds: the command starts the tree's own server
    there and runs the suite only once that server has answered. The
    runner's last line, or the count the script prints, is read; a run of
    no test is no suite."""
    reg = _B.family_registration("redis-history")
    cmd = reg["test"]
    assert cmd.startswith(
        "H=tests/test_helper.tcl; "
        "if grep -q tclsh8.5 $H runtest 2>/dev/null; then D=$(mktemp -d); "
        "ln -s \"$(command -v tclsh)\" $D/tclsh8.5; PATH=$D:$PATH; "
        "trap 'rm -rf $D' EXIT; fi; ")
    assert ("if [ -f $H ] && grep -q -- --clients $H; then C='--clients 1'; "
            "else C=''; fi; ") in cmd
    assert ("if [ -f runtest ]; then ./runtest $C; "
            "elif [ -f $H ]; then tclsh $H $C; ") in cmd
    assert cmd.endswith(
        "else C=$(mktemp); { echo bind 127.0.0.1; cat redis.conf; } > $C; "
        "./redis-server $C >/dev/null 2>&1 & P=$!; "
        "for i in $(seq 1 20); do "
        "./redis-cli ping 2>/dev/null | grep -q PONG && break; sleep 0.5; done; "
        "kill -0 $P 2>/dev/null || { echo \"redis: the tree server is gone "
        "before it answered on its default port\" >&2; rm -f $C; exit 1; }; "
        "tclsh test-redis.tcl; rc=$?; "
        "kill $P 2>/dev/null; wait $P 2>/dev/null; rm -f $C dump.rdb; "
        "exit $rc; fi")
    assert _B.clamp_build_jobs(cmd) == cmd
    assert reg["test_timeout"] == 2400
    assert _B.suite_verdict(
        "redis-history", 0, "\\o/ All tests passed without errors!\n") is True
    assert _B.suite_verdict(
        "redis-history", 0, "738 tests, 738 passed, 0 failed\n") is True
    assert _B.suite_verdict(
        "redis-history", 0, "202 tests, 202 passed, 0 failed\n") is True
    assert _B.suite_verdict(
        "redis-history", 1, "\\o/ All tests passed without errors!\n") is False
    for no_suite in ("515 tests, 510 passed, 5 failed\n",
                     "0 tests, 0 passed, 0 failed\n",
                     "couldn't execute \"tclsh8.5\": no such file or directory\n",
                     "couldn't open socket: connection refused\n"):
        assert _B.suite_verdict("redis-history", 0, no_suite) is None


def test_redis_build_wraps_signed_overflow_and_keeps_an_era_warning():
    """redis builds with one job, with signed overflow defined in the compiler
    and in CFLAGS (two fuzz tests of the suite add the least 64-bit integer
    to itself, redis-history-0002), and with today's implicit-declaration
    error kept the warning a tree of 2019 was written under
    (redis-history-0022)."""
    build = _B.C_BUILD_COMMANDS["redis-history"]
    assert build.startswith("make -j1 ")
    assert build.count("-fwrapv") == 2
    assert build.count("-Wno-error=implicit-function-declaration") == 2
    assert _B.clamp_build_jobs(build) == build


def _shell_assignments(command: str) -> set[str]:
    """The ``NAME=value`` words of a shell command, each whole."""
    return {w for w in shlex.split(command) if "=" in w and not w.startswith("-")}


def test_the_per_file_build_is_the_registered_build_narrowed():
    """A family's per-file build is its registered build narrowed to the
    conflict file's object. The narrowing drops the goal, never a variable
    the registered command sets: a bare ``make aof.o`` on a tree of 2011
    builds the vendored allocator the registered command opts out of, which
    today's libc no longer compiles, and the harness read a tree whose
    registered build passed — the oracle's included — as one that does not
    build (redis-history-0033). Every family with a per-file build has a
    registered build, the per-file command names the object's stem, and a
    family without one has none."""
    assert set(_B.C_BUILD_TARGET_COMMANDS) <= set(_B.C_BUILD_COMMANDS)
    for family, target in _B.C_BUILD_TARGET_COMMANDS.items():
        assert "{stem}" in target, family
        assert _shell_assignments(_B.C_BUILD_COMMANDS[family]) \
            <= _shell_assignments(target), family
    assert _B.c_build_target_command("duckdb-history") == ""
