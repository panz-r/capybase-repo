

def test_rr16_12_summary_errors_with_passed_tests_are_runtime_failures():
    """RR16-12: parse_pytest ignored the summary line's error count —
    '=== 1 error, 5 passed ===' (a fixture/teardown error, tests RAN)
    hit the 'error in text and failed == 0' gate and classified as
    compile_error ('collection/import error before tests ran'), routing
    runtime failures to the SYNTAX-repair ladder (probe pre-fix:
    compile_error). The error count is extracted; passed > 0 keeps the
    runtime classification; a collection crash (errors, NO passed)
    stays compile_error."""
    from capybase.test_output import parse_pytest

    v = parse_pytest("=== 1 error, 5 passed in 0.45s ===", "",
                     returncode=1)
    assert v.kind == "failed"
    assert "1 error" in v.summary
    # collection/import crash: errors but NOTHING ran — compile ladder
    v2 = parse_pytest("ImportError: cannot import name\n"
                      "=== 1 error in 0.1s ===", "", returncode=2)
    assert v2.kind == "compile_error"
    # assertion failures and clean runs unchanged
    assert parse_pytest("=== 2 failed, 3 passed ===", "",
                        returncode=1).kind == "failed"
    assert parse_pytest("=== 5 passed ===", "",
                        returncode=0).kind == "passed"


def test_rr20_39_nonzero_rc_never_certifies_a_pass():
    """RR20-39 (fails pre-fix: rc=2 with 3 tests already green read
    kind="passed" — an interrupted/aborted run promoted an unverified
    candidate): pytest's rc 2 (interrupt), 3 (internal error),
    4 (usage error) classify unknown with the honest summary; rc 0
    with green tests still passes; rc 1 and counted failures still
    fail (controls)."""
    from capybase.test_output import parse_pytest

    out = "test_a.py ...\n=== 3 passed in 0.45s ===\nKeyboardInterrupt"
    for rc in (2, 3, 4):
        v = parse_pytest(out, "", returncode=rc)
        assert v.kind == "unknown", rc
        assert f"rc={rc}" in v.summary
        assert "3 test(s) had passed" in v.summary
    # rc=5 (no tests collected) keeps its own honest earlier verdict
    assert parse_pytest("", "", returncode=5).kind == "no_tests"
    assert parse_pytest(out, "", returncode=0).kind == "passed"
    assert parse_pytest("=== 2 failed ===\n", "", returncode=1).kind \
        == "failed"
    assert parse_pytest("", "", returncode=1).kind == "failed"


def test_rr21_27_spaced_parameter_ids_join_the_baseline():
    """RR21-27 (fails pre-fix): _PYTEST_NODEID_RE's node group was
    \\S+ — parameterized ids embed parameter reprs VERBATIM
    (test_login[valid token]), the match halted at the first
    whitespace, the outcome never matched, and the PASSING test was
    silently dropped from the continuity baseline (probe pre-fix: a
    four-line -v output yielded only the non-parameterized test) —
    a later regression in the parameterized suite then read as NO
    CHANGE against the incomplete baseline. The node tail is now
    lazy up to the outcome word."""
    from capybase.test_output import parse_passing_node_ids
    out = ("tests/test_service.py::test_login[valid token] PASSED\n"
           "tests/test_service.py::test_login[expired token] FAILED\n"
           "tests/test_service.py::test_health PASSED\n"
           "tests/test_q.py::test_filter[WHERE id = 1] PASSED [ 99%]\n")
    assert parse_passing_node_ids(out, tool="pytest") == {
        "tests/test_service.py::test_login[valid token]",
        "tests/test_service.py::test_health",
        "tests/test_q.py::test_filter[WHERE id = 1]",
    }
    # the FAILED spaced id stays excluded (outcome parsing intact)
    out2 = "tests/x.py::t[a b] FAILED\n"
    assert parse_passing_node_ids(out2, tool="pytest") == set()
