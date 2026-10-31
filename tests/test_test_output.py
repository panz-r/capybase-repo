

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
