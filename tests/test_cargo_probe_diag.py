"""Tests for diagnostic_text.rust_cargo_probe_diag subprocess & env hygiene."""
from __future__ import annotations

import subprocess
from types import SimpleNamespace

from capybase.adapters.lsp import _CARGO_HARD_CEILING_S
from capybase.diagnostic_text import rust_cargo_probe_diag


def test_cargo_probe_uses_stdin_devnull_finite_timeout_and_filters_secrets(
    tmp_path, monkeypatch
):
    seen = {}

    def fake_run(argv, **kw):
        seen["argv"] = argv
        seen["kw"] = kw
        return SimpleNamespace(returncode=1, stderr="error[E0425]: boom\n")

    monkeypatch.setattr(subprocess, "run", fake_run)
    monkeypatch.setenv("CARGO_HOME", "/var/tmp/cargo")
    monkeypatch.setenv("CARGO_REGISTRY_TOKEN", "secret-tok")
    monkeypatch.setenv("RUST_SIGNING_KEY", "secret-key")
    monkeypatch.setenv("CC_PROXY_PASSWORD", "secret-pw")
    monkeypatch.setenv("RUSTFLAGS", "-Dwarnings")

    out = rust_cargo_probe_diag(tmp_path)

    assert seen["argv"] == ["cargo", "check", "--message-format=short"]
    assert seen["kw"]["stdin"] is subprocess.DEVNULL
    assert seen["kw"]["timeout"] == _CARGO_HARD_CEILING_S
    assert seen["kw"]["timeout"] is not None
    assert out["diag_rc"] == 1
    assert "error[E0425]" in out["diag_tail"]
    assert out["env"]["CARGO_HOME"] == "/var/tmp/cargo"
    assert out["env"]["RUSTFLAGS"] == "-Dwarnings"
    assert "CARGO_REGISTRY_TOKEN" not in out["env"]
    assert "RUST_SIGNING_KEY" not in out["env"]
    assert "CC_PROXY_PASSWORD" not in out["env"]


def test_cargo_probe_returns_empty_on_timeout(tmp_path, monkeypatch):
    def fake_run(argv, **kw):
        raise subprocess.TimeoutExpired(argv, kw.get("timeout"))

    monkeypatch.setattr(subprocess, "run", fake_run)
    assert rust_cargo_probe_diag(tmp_path) == {}


def test_cargo_probe_diag_runs_the_configured_cargo(tmp_path):
    """``cargo_path`` — the knob the syntax seats resolve — reaches the
    probe diagnostic: a configured toolchain off PATH is run where it
    stands, and its output lands in the payload (the bare-name spawn
    answered an empty mapping for exactly this setup)."""
    stub = tmp_path / "stub-cargo"
    stub.write_text("#!/bin/sh\necho 'stub check' >&2\nexit 0\n")
    stub.chmod(0o755)
    out = rust_cargo_probe_diag(str(tmp_path), cargo_path=str(stub))
    assert out["diag_rc"] == 0
    assert "stub check" in out["diag_tail"]


def test_cargo_probe_diag_absent_configured_cargo_is_empty(tmp_path):
    """A configured ``cargo_path`` that does not exist stays best-effort
    empty — diagnostics never block a probe."""
    out = rust_cargo_probe_diag(
        str(tmp_path), cargo_path=str(tmp_path / "absent-cargo"))
    assert out == {}
