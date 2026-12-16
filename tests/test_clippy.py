"""Tests for the opt-in Clippy lint check (cargo clippy) in Phase B.

Clippy is a quality check (not a compile check — the cargo floor already
proved the merge compiles). These verify: a merge that INTRODUCES a clippy
finding is flagged; the baseline excludes pre-existing findings; error vs
warning severity; the disabled state; and the loose-file/no-cargo no-op.
Cargo-backed tests skip on CI without cargo.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from capybase.verification import ValidationConfig, VerificationEngine

CARGO = shutil.which("cargo")
skip_no_cargo = pytest.mark.skipif(CARGO is None, reason="cargo not installed")

_CRATE_LIB = "pub mod config;\n"
_CRATE_CONFIG = (
    "pub struct Config { pub port: u16 }\n"
    "impl Config { pub fn new() -> Self { Config { port: 8080 } } }\n"
)


@pytest.fixture
def clippy_crate(tmp_path: Path) -> Path:
    """A minimal cargo crate for clippy tests."""
    (tmp_path / "Cargo.toml").write_text(
        '[package]\nname = "clippytest"\nversion = "0.1.0"\nedition = "2021"\n'
    )
    src = tmp_path / "src"
    src.mkdir()
    (src / "lib.rs").write_text(_CRATE_LIB)
    (src / "config.rs").write_text(_CRATE_CONFIG)
    return tmp_path


def _span(original: str) -> tuple[int, int]:
    lines = original.split("\n")
    start = next(i for i, l in enumerate(lines) if l.startswith("<<<<<<<"))
    end = next(i for i, l in enumerate(lines) if l.startswith(">>>>>>>"))
    return (start, end)


# A conflict where the correct merge compiles cleanly, but a merge that adds
# `+ 0` introduces a clippy identity_op finding.
def _config_conflict() -> str:
    return (
        "pub struct Config { pub port: u16 }\n"
        "impl Config {\n"
        "<<<<<<< H\n"
        "    pub fn new() -> Self { Config { port: 8080 } }\n"
        "=======\n"
        "    pub fn new() -> Self { Config { port: 9090 } }\n"
        ">>>>>>> b\n"
        "}\n"
    )


@skip_no_cargo
def test_clippy_flags_new_finding_at_warning(clippy_crate):
    """A merge introducing a clippy finding is flagged but not hard-rejected."""
    finding = "    pub fn new() -> Self { Config { port: 8080 + 0 } }"
    eng = VerificationEngine.default(
        ValidationConfig(enable_clippy=True, clippy_severity="warning")
    )
    res = eng.verify_file(
        "src/config.rs", "rust", _config_conflict(),
        [(_span(_config_conflict()), finding)], repo_root=str(clippy_crate),
    )
    # Compiles fine (cargo floor passed)...
    assert res.features["syntax_passed"] is True
    # ...but clippy found the introduced identity_op.
    assert res.features["clippy_checked"] is True
    assert res.features["clippy_new_finding_count"] >= 1
    # Warning severity → no hard failure (the merge compiles).
    assert not any(f.validator == "clippy" for f in res.hard_failures)


@skip_no_cargo
def test_clippy_error_severity_hard_rejects(clippy_crate):
    """At error severity, a lint-introducing merge is hard-rejected."""
    finding = "    pub fn new() -> Self { Config { port: 8080 + 0 } }"
    eng = VerificationEngine.default(
        ValidationConfig(enable_clippy=True, clippy_severity="error")
    )
    res = eng.verify_file(
        "src/config.rs", "rust", _config_conflict(),
        [(_span(_config_conflict()), finding)], repo_root=str(clippy_crate),
    )
    assert not res.passed
    assert any(f.validator == "clippy" for f in res.hard_failures)


@skip_no_cargo
def test_clippy_clean_merge_no_findings(clippy_crate):
    """A merge that introduces no new clippy finding passes cleanly."""
    clean = "    pub fn new() -> Self { Config { port: 9090 } }"
    eng = VerificationEngine.default(
        ValidationConfig(enable_clippy=True, clippy_severity="error")
    )
    res = eng.verify_file(
        "src/config.rs", "rust", _config_conflict(),
        [(_span(_config_conflict()), clean)], repo_root=str(clippy_crate),
    )
    assert res.features["clippy_checked"] is True
    assert res.features["clippy_new_finding_count"] == 0
    assert res.passed, [f.message for f in res.hard_failures]


def test_clippy_disabled_is_not_checked(clippy_crate):
    """When enable_clippy is off, clippy is not checked (default state)."""
    finding = "    pub fn new() -> Self { Config { port: 8080 + 0 } }"
    eng = VerificationEngine.default(ValidationConfig())  # clippy off
    res = eng.verify_file(
        "src/config.rs", "rust", _config_conflict(),
        [(_span(_config_conflict()), finding)], repo_root=str(clippy_crate),
    )
    assert res.features["clippy_checked"] is False
    assert res.features["clippy_new_finding_count"] == 0
    assert not any(f.validator == "clippy" for f in res.hard_failures)


@skip_no_cargo
def test_clippy_no_cargo_manifest_is_noop(tmp_path):
    """A loose .rs with no Cargo.toml → clippy can't run → not checked."""
    # No Cargo.toml written.
    eng = VerificationEngine.default(ValidationConfig(enable_clippy=True))
    res = eng.verify_file(
        "cfg.rs", "rust", "pub fn x() {}\n", [], repo_root=str(tmp_path)
    )
    assert res.features["clippy_checked"] is False


def test_clippy_not_run_for_python(tmp_path):
    """Clippy is a Rust-only check; Python files never invoke it."""
    (tmp_path / "Cargo.toml").write_text('[package]\nname="x"\nversion="0.1.0"\n')
    eng = VerificationEngine.default(ValidationConfig(enable_clippy=True))
    res = eng.verify_file(
        "app.py", "python", "def f():\n    return 1\n", [], repo_root=str(tmp_path)
    )
    # The clippy gate is `if language == 'rust'`, so for Python the check is
    # never invoked — the key is absent (not checked, not a failure).
    assert not res.features.get("clippy_checked")
    assert not any(f.validator == "clippy" for f in res.hard_failures)


def test_clippy_pristine_side_suppressed_against_the_marker_file(
        tmp_path, monkeypatch):
    """The clippy check gets the pristine-side exemption its three siblings
    in the block carry: a whole the caller names as a pristine side is its
    own baseline, whatever ``original`` holds. The baseline is the blanked
    original — the FIRST side's lines live, the SECOND side's commented out
    — so a probed second side's own lint is absent from it and reads as
    merge-introduced, a hard veto at error severity. A merged whole is
    still measured against the blanked base."""
    import capybase.adapters.lsp as lsp_mod

    def _stub_clippy(repo_root, *, cargo_path="cargo", deny_warnings=True,
                     timeout=180):
        source = (Path(repo_root) / "src" / "config.rs").read_text()
        diags = [
            lsp_mod.Diagnostic(
                severity="error", line=i,
                message="identity operation on port (`+ 0` applied)")
            for i, line in enumerate(source.splitlines())
            if "+ 0" in line and not line.lstrip().startswith("//")
        ]
        return lsp_mod.Diagnostics(checked=True, tool="stub",
                                   diagnostics=diags)

    monkeypatch.setattr(lsp_mod, "run_clippy", _stub_clippy)
    side = (
        "pub struct Config { pub port: u16 }\n"
        "impl Config {\n"
        "    pub fn new() -> Self { Config { port: 9090 + 0 } }\n"
        "}\n"
    )
    marked = (
        "pub struct Config { pub port: u16 }\n"
        "impl Config {\n"
        "<<<<<<< H\n"
        "    pub fn new() -> Self { Config { port: 8080 } }\n"
        "=======\n"
        "    pub fn new() -> Self { Config { port: 9090 + 0 } }\n"
        ">>>>>>> b\n"
        "}\n"
    )
    _clippy = lambda res: [f for f in res.hard_failures
                           if f.validator == "clippy"]
    engine = VerificationEngine.default(
        ValidationConfig(enable_clippy=True, clippy_severity="error"))
    # the side named among the pristine side texts (the whole-side probes)
    res = engine.verify_file("src/config.rs", "rust", marked, [],
                             whole_text=side, pristine_side_texts=[side],
                             repo_root=str(tmp_path))
    assert not _clippy(res), [str(f.message) for f in _clippy(res)]
    assert res.features["clippy_checked"] is True
    assert res.features["clippy_new_finding_count"] == 0
    # the side named by its own keyword (the F1 gates)
    res = engine.verify_file("src/config.rs", "rust", marked, [],
                             whole_text=side, whole_is_pristine_side=True,
                             repo_root=str(tmp_path))
    assert not _clippy(res), [str(f.message) for f in _clippy(res)]
    assert res.features["clippy_checked"] is True
    assert res.features["clippy_new_finding_count"] == 0
    # control: a MERGED whole is still measured against the blanked base
    res = engine.verify_file("src/config.rs", "rust", marked, [],
                             whole_text=side, repo_root=str(tmp_path))
    assert _clippy(res), "a side's own lint stopped flagging"
    assert res.features["clippy_new_finding_count"] == 1
