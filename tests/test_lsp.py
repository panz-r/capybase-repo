"""Tests for the LSP diagnostics validator and shadow tests (Phase B).

These exercise the LSP runner protocol and the verify_file integration. The
PyrightRunner test uses the real pyright binary when installed (it's in the
dev venv); otherwise it skips. The validator logic tests use a fake runner so
they run without any external toolchain.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest

from capybase.adapters.lsp import (
    Diagnostic,
    Diagnostics,
    LspConfig,
    LspRunner,
    PyrightRunner,
    runner_for,
)
from capybase.verification import ValidationConfig, VerificationEngine

# RR51-08: derived, not machine-coupled (the old /w/capybase/.venv/bin/
# pyright literals fed a nonexistent absolute to PyrightRunner on any
# checkout without that exact venv — the skipif only covered the
# BOTH-missing case). Prefer the repo's own venv binary, else PATH.
_REPO_ROOT = Path(__file__).resolve().parent.parent
_PYRIGHT_BIN = str(_REPO_ROOT / ".venv" / "bin" / "pyright") if (
    _REPO_ROOT / ".venv" / "bin" / "pyright").exists() \
    else shutil.which("pyright")


# ---------------------------------------------------------------------------
# LspRunner protocol + dispatch
# ---------------------------------------------------------------------------


class _FakeRunner:
    """Returns canned diagnostics, for deterministic validator tests."""

    def __init__(self, baseline: Diagnostics, after: Diagnostics):
        self._baseline = baseline
        self._after = after
        self.calls = 0

    def check(self, source, *, path, repo_root):
        self.calls += 1
        # First call is the baseline (on the marker-blanked original); second
        # is the resolved file. Distinguish by call order.
        if self.calls == 1:
            return self._baseline
        return self._after


def test_runner_for_python():
    r = runner_for("python", config=LspConfig(pyright_path="pyright"))
    assert isinstance(r, PyrightRunner)


def test_runner_for_rust():
    r = runner_for("rust")
    assert r is not None


def test_runner_for_unknown_language():
    assert runner_for("brainfuck") is None


# ---------------------------------------------------------------------------
# PyrightRunner (real binary, skipped if absent)
# ---------------------------------------------------------------------------


@pytest.mark.skipif(
    _PYRIGHT_BIN is None,
    reason="pyright not installed (no repo venv binary, not on PATH)",
)
def test_pyright_detects_undefined_name():
    r = PyrightRunner(_PYRIGHT_BIN)
    d = r.check("def f():\n    return undefined_var\n", path="x.py", repo_root=_ISOLATED_REPO)
    assert d.checked
    assert d.error_count >= 1
    assert any("undefined_var" in diag.message for diag in d.errors)


@pytest.mark.skipif(
    _PYRIGHT_BIN is None,
    reason="pyright not installed (no repo venv binary, not on PATH)",
)
def test_pyright_clean_source_no_errors():
    r = PyrightRunner(_PYRIGHT_BIN)
    d = r.check("def f():\n    return 1\n", path="x.py", repo_root=_ISOLATED_REPO)
    assert d.checked
    assert d.error_count == 0


def test_pyright_missing_binary_reports_unchecked():
    r = PyrightRunner("definitely-not-a-real-binary-xyz")
    d = r.check("x = 1", path="x.py", repo_root=_ISOLATED_REPO)
    assert not d.checked


# ---------------------------------------------------------------------------
# verify_file LSP integration (fake runner)
# ---------------------------------------------------------------------------


def _config_with_lsp():
    return ValidationConfig(
        enable_lsp_diagnostics=True,
        pyright_path="pyright",
    )


def test_verify_file_lsp_rejects_new_errors(monkeypatch):
    """A candidate introducing a new type error must fail Phase B."""
    original = (
        "def greet():\n<<<<<<< H\n    return 'hi'\n"
        "=======\n    return 'howdy'\n>>>>>>> b\n"
    )
    resolutions = [((1, 5), "    return undefined_thing")]
    baseline = Diagnostics(checked=True, tool="pyright")  # no errors
    after = Diagnostics(
        checked=True,
        tool="pyright",
        diagnostics=[
            Diagnostic(severity="error", message="'undefined_thing' is not defined", line=1)
        ],
    )
    fake = _FakeRunner(baseline, after)
    # Monkeypatch runner_for to return our fake.
    import capybase.adapters.lsp as lsp_mod

    monkeypatch.setattr(lsp_mod, "runner_for", lambda lang, config=None: fake)
    engine = VerificationEngine.default(_config_with_lsp())
    res = engine.verify_file("app.py", "python", original, resolutions, repo_root=_ISOLATED_REPO)
    assert not res.passed
    assert any(f.validator == "lsp_diagnostics" for f in res.hard_failures)
    assert res.features["lsp_checked"] is True
    assert res.features["lsp_new_error_count"] == 1


def test_verify_file_lsp_allows_preexisting_errors(monkeypatch):
    """Pre-existing errors (in the baseline) must NOT fail the merge."""
    original = (
        "def greet():\n<<<<<<< H\n    return 'hi'\n"
        "=======\n    return 'howdy'\n>>>>>>> b\n"
    )
    resolutions = [((1, 5), "    return ('hi', 'howdy')")]
    # Baseline has a pre-existing error; after has the SAME error (no new ones).
    preexisting = Diagnostic(severity="error", message="old problem", line=10)
    baseline = Diagnostics(checked=True, tool="pyright", diagnostics=[preexisting])
    after = Diagnostics(checked=True, tool="pyright", diagnostics=[preexisting])
    fake = _FakeRunner(baseline, after)
    import capybase.adapters.lsp as lsp_mod

    monkeypatch.setattr(lsp_mod, "runner_for", lambda lang, config=None: fake)
    engine = VerificationEngine.default(_config_with_lsp())
    res = engine.verify_file("app.py", "python", original, resolutions, repo_root=_ISOLATED_REPO)
    assert res.passed, [f.message for f in res.hard_failures]
    assert res.features["lsp_new_error_count"] == 0


def test_verify_file_lsp_inert_when_disabled():
    """When LSP is off, features report not-checked and no failures."""
    original = "def f():\n    return 1\n"
    engine = VerificationEngine.default(ValidationConfig())  # lsp off
    res = engine.verify_file("app.py", "python", original, [], repo_root=_ISOLATED_REPO)
    assert res.features["lsp_checked"] is False
    assert res.passed


def test_verify_file_lsp_inert_when_tool_absent(monkeypatch):
    """When the tool is absent (checked=False), no failure is added."""
    original = "def f():\n<<<<<<< H\n1\n=======\n2\n>>>>>>> b\n"
    baseline = Diagnostics(checked=False, tool="pyright")
    after = Diagnostics(checked=False, tool="pyright")
    fake = _FakeRunner(baseline, after)
    import capybase.adapters.lsp as lsp_mod

    monkeypatch.setattr(lsp_mod, "runner_for", lambda lang, config=None: fake)
    engine = VerificationEngine.default(_config_with_lsp())
    res = engine.verify_file("app.py", "python", original, [((1, 3), "3")], repo_root=_ISOLATED_REPO)
    assert res.features["lsp_checked"] is False


# ---------------------------------------------------------------------------
# Shadow tests
# ---------------------------------------------------------------------------


def test_shadow_tests_inert_when_disabled():
    engine = VerificationEngine.default(ValidationConfig())
    res = engine.verify_file("app.py", "python", "x = 1\n", [], repo_root=_ISOLATED_REPO)
    assert res.features.get("shadow_tests_run") is False


def test_locate_shadow_test_finds_conventional_path(tmp_path):
    from capybase.verification import _locate_shadow_test

    (tmp_path / "tests").mkdir()
    test_file = tmp_path / "tests" / "test_app.py"
    test_file.write_text("def test_x(): pass\n")
    found = _locate_shadow_test("app.py", str(tmp_path))
    assert found == (str(test_file), "python")


def test_locate_shadow_test_returns_none_when_absent(tmp_path):
    from capybase.verification import _locate_shadow_test

    assert _locate_shadow_test("missing.py", str(tmp_path)) is None


def test_rr_n38_python_shadow_runs_the_resolved_file(
        tmp_path, monkeypatch):
    """RR-N-38: the python branch never wrote ``whole`` to disk —
    the located test imported the ON-DISK module (the conflict-
    marked baseline during Phase 1), hit the marker SyntaxError, and
    every python candidate's shadow test false-failed. The resolved
    file is written for the run (the law the rust branch already
    followed) and the on-disk bytes restored after — candidate
    evaluation stays strictly side-effect free."""
    from capybase.config import ValidationConfig
    from capybase.verification import VerificationEngine

    # the runner shells out to ``python3`` — put THIS interpreter's
    # bin first on PATH so the inner pytest is importable
    import sys as _sys
    monkeypatch.setenv(
        "PATH", f"{_sys.executable.rsplit('/', 1)[0]}:"
                f"{os.environ.get('PATH', '')}")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_app.py").write_text(
        "from app import add\n\n\ndef test_add():\n    assert add(1) == 2\n")
    marked = "<<<<<<< HEAD\nx = 1\n=======\ny = 2\n>>>>>>> b\n"
    (tmp_path / "app.py").write_text(marked)
    cfg = ValidationConfig()
    cfg.enable_shadow_tests = True
    engine = VerificationEngine.default(cfg)
    hard, features = [], {}
    engine._run_shadow_tests(
        "app.py", "def add(a):\n    return a + 1\n",
        str(tmp_path), hard, features)
    assert features["shadow_tests_run"] is True
    assert features["shadow_tests_passed"] is True, hard
    assert hard == []                      # no false shadow warning
    # side-effect-free: the marked baseline restored byte-exactly
    assert (tmp_path / "app.py").read_text() == marked


def test_locate_shadow_test_ignores_non_python():
    from capybase.verification import _locate_shadow_test

    # Rust file in a directory with no Cargo.toml → no cargo project → None.
    assert _locate_shadow_test("config.rs", "/tmp") is None


def test_locate_shadow_test_docstring_states_both_absent_laws():
    """The docstring answered None "only when the repo has no
    Cargo.toml" — the Rust branch's law alone. A Python file without
    ``tests/test_<stem>.py`` answers None too (both pinned above)."""
    from capybase.verification import _locate_shadow_test

    doc = " ".join(_locate_shadow_test.__doc__.split())
    assert ("for a Python file it is ``None`` whenever "
            "``tests/test_<stem>.py`` is absent") in doc
    assert ("For a Rust file the result is ``None`` only when the repo "
            "has no ``Cargo.toml``") in doc


# ---------------------------------------------------------------------------
# RR57-69: the lsp_failed risk-routing pins are GONE with the
# vocabulary — no emitter anywhere ever minted the kind (the LSP
# technical-retry arm was dead code wearing a routing pin).
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Rust: cargo check + rust-analyzer runner
# ---------------------------------------------------------------------------


def test_rust_runner_returned_for_rust():
    from capybase.adapters.lsp import RustAnalyzerRunner, runner_for

    r = runner_for("rust")
    assert isinstance(r, RustAnalyzerRunner)


def test_parse_cargo_messages_extracts_errors():
    from capybase.adapters.lsp import _parse_cargo_messages

    # Two compiler-message lines: one error, one warning.
    stdout = "\n".join([
        '{"reason":"compiler-message","message":{"level":"error",'
        '"message":"cannot find value `X`","spans":[{"is_primary":true,'
        '"line_start":10,"column_start":5}],"code":{"code":"E0425"}}}',
        '{"reason":"compiler-message","message":{"level":"warning",'
        '"message":"unused variable","spans":[{"is_primary":true,'
        '"line_start":3,"column_start":9}]}}',
        '{"reason":"compiler-artifact"}',  # ignored line
    ])
    diags, _torn = _parse_cargo_messages(stdout, "src/lib.rs")
    assert len(diags) == 2 and _torn == 0
    err = next(d for d in diags if d.severity == "error")
    assert "cannot find value" in err.message
    assert err.line == 9  # cargo is 1-based → 0-based
    assert err.column == 4
    assert err.code == "E0425"
    assert err.source == "cargo"


def test_parse_cargo_messages_tolerates_garbage():
    from capybase.adapters.lsp import _parse_cargo_messages

    # Non-JSON lines and non-compiler-message reasons are skipped, never crash.
    stdout = "not json\n{}\n" + '{"reason":"compiler-artifact"}\n'
    _d, torn = _parse_cargo_messages(stdout, "src/lib.rs")
    # RR43-34: only UNPARSEABLE lines count as torn — {} and the
    # artifact line parse fine and are reason-filtered, not torn.
    assert _d == [] and torn == 1


def test_parse_cargo_messages_handles_null_code():
    """A message with ``"code": null`` (e.g. "aborting due to N errors") must
    not crash the parser. cargo emits null for messages without an error code."""
    from capybase.adapters.lsp import _parse_cargo_messages

    stdout = (
        '{"reason":"compiler-message","message":{"level":"error",'
        '"message":"aborting due to 2 previous errors","code":null}}'
    )
    diags, _ = _parse_cargo_messages(stdout, "src/lib.rs")
    assert len(diags) == 1
    assert diags[0].code == ""  # null → empty, not a crash
    assert "aborting" in diags[0].message


def test_rust_analyzer_reader_keeps_a_wide_boundary_message_whole():
    # The cargo JSON reader's law is this module's law: verdict-gate
    # readers split on "\n" ONLY — splitlines() also tears at U+2028/\x0c.
    # A diagnostic message carrying a wide boundary must not break
    # mid-message: the tail fragment carries no path prefix of its own,
    # so a torn tail is dropped silently and the message ends at the
    # boundary.
    from capybase.adapters.lsp import _parse_rust_analyzer_output

    stdout = "\n".join([
        "src/lib.rs:4:7: error: unresolved name `W`\u2028expected a value here",
        "src/lib.rs:9:3: warning: unused import",
    ])
    diags = _parse_rust_analyzer_output(stdout, "src/lib.rs")
    assert len(diags) == 2
    err, warn = diags
    assert err.severity == "error"
    assert err.line == 3 and err.column == 6
    assert err.message == "unresolved name `W`\u2028expected a value here"
    assert warn.message == "unused import"


def test_rust_analyzer_runner_missing_cargo_reports_unchecked(tmp_path, monkeypatch):
    # When cargo is absent (and no rust-analyzer fallback), the runner reports
    # checked=False rather than raising.
    from capybase.adapters.lsp import RustAnalyzerRunner

    monkeypatch.setattr("capybase.adapters.lsp._resolve", lambda cmd: None)
    monkeypatch.setattr(
        "capybase.adapters.lsp._has_cargo_manifest", lambda root: True
    )
    r = RustAnalyzerRunner()
    d = r.check("pub fn x() {}\n", path="src/lib.rs", repo_root=str(tmp_path))
    assert d.checked is False


def test_has_cargo_manifest_detection(tmp_path):
    from capybase.adapters.lsp import _has_cargo_manifest

    assert _has_cargo_manifest(str(tmp_path)) is False
    (tmp_path / "Cargo.toml").write_text('[package]\nname="x"\n')
    assert _has_cargo_manifest(str(tmp_path)) is True



def _cargo_msg(file_name, text, level="error", primary=True):
    import json as _json
    return _json.dumps({
        "reason": "compiler-message",
        "message": {
            "level": level, "message": text,
            "code": {"code": "E0308"},
            "spans": [{
                "file_name": file_name, "is_primary": primary,
                "line_start": 5, "column_start": 9,
            }],
        },
    })


def test_rr_f29_workspace_errors_stay_in_their_own_file():
    """RR-F-29: cargo emits the WHOLE workspace's compiler messages and
    _parse_cargo_messages ignored its path parameter — a sibling crate's
    pre-existing error was attributed to the resolved file, rejecting
    valid resolutions. Only the target file's messages ride now."""
    from capybase.adapters.lsp import _parse_cargo_messages
    stdout = "\n".join([
        _cargo_msg("/ws/crates/server/src/main.rs", "server broke"),
        _cargo_msg("/ws/crates/core/src/lib.rs", "core real error"),
    ])
    diags, _ = _parse_cargo_messages(stdout, "crates/core/src/lib.rs")
    assert [d.message for d in diags] == ["core real error"]


def test_rr_f29_span_file_matcher_shapes():
    """The matcher's path-shape tolerance: resolved equality, the
    bidirectional boundary suffix (a crate-relative span matches the
    repo-relative target), and the boundary guard (xb.rs != b.rs)."""
    from capybase.adapters.lsp import _span_file_matches
    assert _span_file_matches("crates/core/src/lib.rs",
                              "crates/core/src/lib.rs")
    assert _span_file_matches("src/lib.rs", "crates/core/src/lib.rs")
    # RR43-41: the LHS is True at HEAD (the boundary suffix law) —
    # assert it; `or True` pinned nothing
    assert _span_file_matches("/ws/crates/core/src/lib.rs",
                              "crates/core/src/lib.rs")
    assert not _span_file_matches("xb.rs", "b.rs")
    assert not _span_file_matches("crates/server/src/main.rs",
                                  "crates/core/src/lib.rs")


def test_rr_f29_spanless_messages_are_kept():
    """Span-less compiler messages (linker/summary text) are
    file-agnostic — they ride unfiltered, the old behavior."""
    import json as _json
    from capybase.adapters.lsp import _parse_cargo_messages
    stdout = _json.dumps({
        "reason": "compiler-message",
        "message": {"level": "error",
                    "message": "linking failed", "spans": []},
    })
    diags, _ = _parse_cargo_messages(stdout, "crates/core/src/lib.rs")
    assert [d.message for d in diags] == ["linking failed"]


def test_rr19_54_workspace_clippy_and_nested_module_writes(tmp_path, monkeypatch):
    """RR19-54, both legs: (1) run_clippy gated on a ROOT Cargo.toml —
    a multi-crate workspace without one always declined (checked=False),
    the exact layout nearest_cargo_manifest_dir's docstring names as
    common. Clippy now runs per member manifest dir (NOT from the
    manifest-less root — the blueprint's shape would error cargo and
    read as a run). (2) _check_cargo wrote a candidate module into a
    NEW nested directory without creating the parent — the
    FileNotFoundError was a silent checked=False decline; the parent is
    now created (cleanup unchanged)."""
    import subprocess as _sp
    from capybase.adapters import lsp

    calls: list[str] = []

    def fake_run(argv, **kw):
        calls.append(kw.get("cwd"))
        class _P:
            returncode = 0
            stdout = ('{{"reason":"compiler-message","message":'
                      '{{"level":"warning","message":"w","spans":[]}}}}')
            stderr = ""
        return _P()

    monkeypatch.setattr(lsp, "_run_bounded",
                        lambda argv, **k: (fake_run(argv, **k), False))
    monkeypatch.setattr(lsp, "_resolve", lambda p: "/usr/bin/cargo")
    # a workspace: two member crates, NO root manifest
    root = tmp_path / "ws"
    for c in ("core", "app"):
        d = root / "crates" / c
        d.mkdir(parents=True)
        (d / "Cargo.toml").write_text("[package]\nname = 'x'\n")
    out = lsp.run_clippy(str(root))
    assert out.checked, out
    assert sorted(calls) == [str(root / "crates" / "app"),
                             str(root / "crates" / "core")], calls
    # no manifests at all -> the honest decline
    empty = tmp_path / "empty"
    empty.mkdir()
    assert not lsp.run_clippy(str(empty)).checked
    # leg 2: a nested new module writes and cleans up
    repo = tmp_path / "r"
    repo.mkdir()
    (repo / "src").mkdir()
    (repo / "Cargo.toml").write_text("[package]\nname='y'\n")
    runner = lsp.RustAnalyzerRunner()
    target = repo / "src" / "new" / "deep" / "mod.rs"
    d = runner.check("fn a() {}\n", path="src/new/deep/mod.rs",
                     repo_root=str(repo))
    # RR43-39 (RF-887): the honest pins — the check RAN (cargo invoked,
    # not a silent checked=False decline: reverting RR19-54's parent
    # mkdir keeps these green only if the write still happens; the
    # old `is True or is False` held on the pre-fix outcome too) and
    # the created module's PARENT tree is cleaned up
    assert d.checked is True
    assert not target.exists()  # the created module cleaned up
    assert not (repo / "src" / "new").exists()  # the parent tree too


def test_rr23_18_the_manifest_sweep_prunes_built_trees(
        tmp_path, monkeypatch):
    """RR23-18 (fails pre-fix): run_clippy's workspace member sweep
    globbed '**/Cargo.toml' UNPRUNED — a built Rust tree carries
    hundreds of GENERATED manifests under target/ (build-script out
    dirs), plus vendor/node_modules dependency trees, and each was
    probed with its own clippy run: lock contention and false
    failures (probe pre-fix: 1 real crate + 50 target/ artifacts =
    51 member dirs). The exclusion law follows cargo's OWN package
    discovery — hidden directories and the named build/dependency
    trees are never members; real nested crates still are."""
    import subprocess as _sp
    from capybase.adapters import lsp

    calls: list[str] = []

    def fake_run(argv, **kw):
        calls.append(kw.get("cwd"))

        class _P:
            returncode = 0
            stdout = ""
            stderr = ""
        return _P()

    monkeypatch.setattr(lsp, "_run_bounded",
                        lambda argv, **k: (fake_run(argv, **k), False))
    monkeypatch.setattr(lsp, "_resolve", lambda p: "/usr/bin/cargo")
    root = tmp_path / "ws"
    # one real crate at the top, one nested under a normal directory
    (root / "crate_a").mkdir(parents=True)
    (root / "crate_a" / "Cargo.toml").write_text("[package]\n")
    (root / "libs" / "real_sub").mkdir(parents=True)
    (root / "libs" / "real_sub" / "Cargo.toml").write_text(
        "[package]\n")
    # the artifact trees that must NEVER be probed
    for i in range(50):
        d = root / "target" / "debug" / "build" / f"dep_{i}"
        d.mkdir(parents=True)
        (d / "Cargo.toml").write_text("[package]\n")
    for sub in ("vendor/dep", "node_modules/x", ".git/sub",
                ".cargo/registry"):
        d = root / sub
        d.mkdir(parents=True)
        (d / "Cargo.toml").write_text("[package]\n")
    out = lsp.run_clippy(str(root))
    assert out.checked, out
    assert sorted(calls) == [str(root / "crate_a"),
                             str(root / "libs" / "real_sub")], calls
    # pre-fix: 54+ clippy invocations (the two real crates plus
    # every artifact tree above)
    assert len(calls) == 2


# NEVER pin a bare /tmp repo/cwd (the /tmp/.git incident).
import tempfile as _tmpfile_mod
_ISOLATED_REPO = _tmpfile_mod.mkdtemp(prefix="capybase-test-")
