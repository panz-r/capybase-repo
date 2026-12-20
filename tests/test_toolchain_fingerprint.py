"""The causal evidence's toolchain fingerprint probes the tools it names.

The fingerprint joins each tool's own version line — it rides every
validation evidence record and keys the repair cache. The Rust probe
asked `cargo rustc --version`, which is not a version flag: cargo
refuses it, and no Rust version ever entered the recorded evidence.
"""

from __future__ import annotations

import subprocess

from capybase.orchestrator import Orchestrator


def _answers(monkeypatch, *, rustc_rc=0):
    asked: list[tuple[str, ...]] = []
    lines = {
        ("rustc", "--version"): (rustc_rc, "rustc 1.92.0 (built 2026-12-08)\n"),
        ("gcc", "-dumpfullversion"): (0, "14.2.0\n"),
        ("python3", "--version"): (0, "Python 3.12.3\n"),
    }

    def _run(probe, **_kw):
        asked.append(tuple(probe))
        rc, out = lines.get(tuple(probe), (1, ""))
        return subprocess.CompletedProcess(probe, rc, stdout=out, stderr="")

    monkeypatch.setattr(subprocess, "run", _run)
    return asked


def test_the_rust_probe_asks_rustc_for_its_version(monkeypatch):
    orch = object.__new__(Orchestrator)
    asked = _answers(monkeypatch)
    fp = orch._toolchain_fingerprint()
    assert asked[0] == ("rustc", "--version"), asked
    assert fp.split(" | ") == [
        "rustc 1.92.0 (built 2026-12-08)", "14.2.0", "Python 3.12.3"]


def test_an_absent_rustc_leaves_the_rest_of_the_fingerprint(monkeypatch):
    """The probe is best-effort: a tool that does not answer contributes
    nothing and the others still do."""
    orch = object.__new__(Orchestrator)
    _answers(monkeypatch, rustc_rc=1)
    fp = orch._toolchain_fingerprint()
    assert fp.split(" | ") == ["14.2.0", "Python 3.12.3"]
