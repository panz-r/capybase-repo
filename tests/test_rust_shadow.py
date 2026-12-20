"""Tests for Rust shadow-test discovery and the cargo-test runner.

Exercises ``_locate_shadow_test`` (the new ``(target, language)`` contract)
and ``_run_rust_shadow_test`` (real cargo, skipped when absent). The dispatch
into ``_run_shadow_tests`` is covered via a stubbed runner.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from capybase.verification import (
    ValidationConfig,
    VerificationEngine,
    _locate_shadow_test,
    _run_rust_shadow_test,
)

CARGO = shutil.which("cargo")
skip_no_cargo = pytest.mark.skipif(CARGO is None, reason="cargo not installed")


# ---------------------------------------------------------------------------
# _locate_shadow_test dispatch
# ---------------------------------------------------------------------------


def test_locate_python_returns_tuple(tmp_path):
    (tmp_path / "tests").mkdir()
    tf = tmp_path / "tests" / "test_app.py"
    tf.write_text("def test_x(): pass\n")
    assert _locate_shadow_test("app.py", str(tmp_path)) == (str(tf), "python")


def test_locate_python_none_when_absent(tmp_path):
    assert _locate_shadow_test("missing.py", str(tmp_path)) is None


def test_locate_rust_none_without_cargo_toml(tmp_path):
    # A .rs file in a non-cargo project → nothing to run.
    assert _locate_shadow_test("src/config.rs", str(tmp_path)) is None


def test_locate_rust_returns_empty_target_with_cargo(tmp_path):
    # Rust runs the whole cargo test suite (no per-module filter) — the
    # reliable choice given crate-structure-dependent test paths.
    (tmp_path / "Cargo.toml").write_text('[package]\nname="x"\nversion="0"\n')
    assert _locate_shadow_test("src/config.rs", str(tmp_path)) == ("", "rust")


def test_locate_unknown_extension_none(tmp_path):
    assert _locate_shadow_test("README.md", str(tmp_path)) is None


# ---------------------------------------------------------------------------
# _run_rust_shadow_test (real cargo)
# ---------------------------------------------------------------------------


def _make_cargo_crate(root: Path, *, failing: bool = False) -> None:
    """Write a minimal cargo crate with one passing (or failing) test."""
    (root / "Cargo.toml").write_text(
        '[package]\nname = "shadowtest"\nversion = "0.1.0"\nedition = "2021"\n'
    )
    (root / "src").mkdir(parents=True)
    assertion = "assert!(false)" if failing else "assert!(true)"
    (root / "src" / "lib.rs").write_text(
        "pub struct Config { pub retries: u32 }\n"
        "impl Config { pub fn new() -> Self { Config { retries: 3 } } }\n"
        "\n"
        "#[cfg(test)]\n"
        "mod tests {\n"
        "    use super::*;\n"
        f"    #[test]\n    fn it_works() {{ let _c = Config::new(); {assertion}; }}\n"
        "}\n"
    )


@skip_no_cargo
def test_run_rust_shadow_passing(tmp_path):
    _make_cargo_crate(tmp_path)
    passed, rc, target = _run_rust_shadow_test("", str(tmp_path))
    assert passed is True
    assert rc == 0
    assert target == ""


@skip_no_cargo
def test_run_rust_shadow_failing(tmp_path):
    _make_cargo_crate(tmp_path, failing=True)
    passed, rc, _ = _run_rust_shadow_test("", str(tmp_path))
    assert passed is False
    assert rc != 0


def _fake_bounded(returncode, out):
    """A bounded runner that answers one fixed result and remembers its call."""
    from types import SimpleNamespace

    def run(argv, *, timeout, cwd, **kw):
        run.argv, run.cwd = list(argv), cwd
        return SimpleNamespace(returncode=returncode, stdout=out, stderr=""), False

    return run


def test_run_rust_shadow_cargo_failure_is_not_run(tmp_path, monkeypatch):
    """cargo itself failing — a compile error, a dependency it cannot fetch —
    is not a failed test. The seat has no baseline and no delta, so it cannot
    tell a failure the merge caused from one the tree already carried; the
    compile gate judges those against its baseline. Not run."""
    monkeypatch.setattr("capybase.process_hygiene._run_bounded", _fake_bounded(
        101, "error: could not compile `x` (lib) due to 1 previous error"))
    assert _run_rust_shadow_test("", str(tmp_path)) == (None, 101, "")
    # a held build lock is progress, not a verdict about the tests either
    monkeypatch.setattr("capybase.process_hygiene._run_bounded", _fake_bounded(
        101, "Blocking waiting for file lock on build directory"))
    assert _run_rust_shadow_test("", str(tmp_path)) == (None, 101, "")


def test_run_rust_shadow_failed_test_is_a_failure(tmp_path, monkeypatch):
    """A failed assertion is the seat's one verdict."""
    monkeypatch.setattr("capybase.process_hygiene._run_bounded", _fake_bounded(
        101, "test it_works ... FAILED\n\ntest result: FAILED. 0 passed; "
             "1 failed\nerror: test failed, to rerun pass `-p x --lib`"))
    assert _run_rust_shadow_test("", str(tmp_path)) == (False, 101, "")


def test_run_rust_shadow_registered_command_runs_in_place_of_cargo(
        tmp_path, monkeypatch):
    """Where the project registers a test command, that command runs, read by
    its own success line; a bare cargo test from the root would judge a tree
    the suite was never asked about."""
    monkeypatch.setattr("shutil.which", lambda cmd: None)  # cargo's absence is no bar
    run = _fake_bounded(0, "ok 12 tests\nALL CHECKS PASSED")
    monkeypatch.setattr("capybase.process_hygiene._run_bounded", run)
    assert _run_rust_shadow_test(
        "", str(tmp_path), command="make check", ok_pattern="ALL CHECKS PASSED"
    ) == (True, 0, "")
    assert run.argv == ["/bin/sh", "-c", "make check"]
    assert run.cwd == str(tmp_path)
    # a zero exit without the success line has not passed the suite
    monkeypatch.setattr("capybase.process_hygiene._run_bounded",
                        _fake_bounded(0, "nothing ran"))
    assert _run_rust_shadow_test(
        "", str(tmp_path), command="make check", ok_pattern="ALL CHECKS PASSED"
    )[0] is None


def test_run_rust_shadow_missing_cargo_none(tmp_path, monkeypatch):
    monkeypatch.setattr("shutil.which", lambda cmd: None)
    passed, rc, _ = _run_rust_shadow_test("", str(tmp_path))
    assert passed is None  # cargo absent → "not run", not a failure
    assert rc == -1


# ---------------------------------------------------------------------------
# _run_shadow_tests dispatch (engine integration, no real subprocess)
# ---------------------------------------------------------------------------


def test_shadow_tests_rust_dispatch_calls_rust_runner(tmp_path, monkeypatch):
    """When a Rust test target is located, the engine dispatches to
    _run_rust_shadow_test and records the outcome in features."""
    (tmp_path / "Cargo.toml").write_text('[package]\nname="x"\nversion="0"\n')
    calls: list[str] = []

    def fake_runner(target, repo_root, *, timeout=180, cargo_path="cargo",
                    command="", ok_pattern=""):
        calls.append(target)
        return (False, 1, target)  # simulate a failing test

    monkeypatch.setattr(
        "capybase.verification._run_rust_shadow_test", fake_runner
    )
    cfg = ValidationConfig(enable_shadow_tests=True)
    eng = VerificationEngine.default(cfg)
    features: dict = {}
    hard: list = []
    eng._run_shadow_tests("src/config.rs", "pub fn x() {}", str(tmp_path), hard, features)
    assert calls == [""]
    assert features["shadow_tests_run"] is True
    assert features["shadow_tests_passed"] is False
    assert any(f.validator == "shadow_tests" for f in hard)


def test_shadow_tests_dispatch_hands_the_registered_command(tmp_path, monkeypatch):
    """The engine's config carries the project's registered test command and
    its success line; the dispatch hands both to the runner."""
    (tmp_path / "Cargo.toml").write_text('[package]\nname="x"\nversion="0"\n')
    seen: dict = {}

    def fake_runner(target, repo_root, *, timeout=180, cargo_path="cargo",
                    command="", ok_pattern=""):
        seen.update(command=command, ok_pattern=ok_pattern)
        return (True, 0, target)

    monkeypatch.setattr(
        "capybase.verification._run_rust_shadow_test", fake_runner
    )
    cfg = ValidationConfig(enable_shadow_tests=True, rust_test_command="make check",
                           rust_test_ok="ALL CHECKS PASSED")
    eng = VerificationEngine.default(cfg)
    features: dict = {}
    hard: list = []
    eng._run_shadow_tests("src/config.rs", "pub fn x() {}", str(tmp_path), hard, features)
    assert seen == {"command": "make check", "ok_pattern": "ALL CHECKS PASSED"}
    assert features["shadow_tests_passed"] is True
    assert hard == []


def test_shadow_tests_rust_none_when_no_cargo_project(tmp_path):
    # No Cargo.toml → _locate_shadow_test returns None → no run recorded.
    cfg = ValidationConfig(enable_shadow_tests=True)
    eng = VerificationEngine.default(cfg)
    features: dict = {}
    hard: list = []
    eng._run_shadow_tests("src/config.rs", "pub fn x() {}", str(tmp_path), hard, features)
    assert features.get("shadow_tests_run") is not True
    assert hard == []



# ---------------------------------------------------------------------------
# the configured cargo_path drives the shadow test
# ---------------------------------------------------------------------------

def test_run_rust_shadow_test_builds_argv_from_the_configured_cargo(
    tmp_path,
):
    """``cargo_path`` — the knob the syntax seats resolve — reaches the
    shadow test: the argv is built from the resolved tool (a stub stands
    in for a configured toolchain that is not on PATH), so the stub's own
    verdict answers: it prints cargo's failed-test summary and exits
    non-zero, which reads as a failed test. A configured tool that does not
    exist is "not run"."""
    stub = tmp_path / "stub-cargo"
    stub.write_text('#!/bin/sh\necho "test result: FAILED. 0 passed; 1 failed"\nexit 3\n')
    stub.chmod(0o755)
    passed, rc, target = _run_rust_shadow_test(
        "", str(tmp_path), cargo_path=str(stub))
    assert (passed, rc, target) == (False, 3, "")


def test_run_rust_shadow_test_absent_configured_cargo_is_not_run(tmp_path):
    """A configured ``cargo_path`` that does not exist answers "not run"
    ((None, -1, target)), never a crash and never a bare-name fallback."""
    passed, rc, target = _run_rust_shadow_test(
        "", str(tmp_path), cargo_path=str(tmp_path / "absent-cargo"))
    assert (passed, rc, target) == (None, -1, "")
