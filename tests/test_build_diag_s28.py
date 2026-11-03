"""S28-225 — the harness build telemetry (the S28-217 follow-up).

The fmt-0003 slices contradicted each other (one slice's runner build
PASS on the tree, the next slice's 0.6s FAIL) and the rows carried no
OUTPUT to attribute it. The last failing build's output head now rides
the row's harness_builds entry.
"""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace


def _load_module():
    spec = importlib.util.spec_from_file_location(
        "live_eval_build_diag_s28",
        Path(__file__).resolve().parent.parent / "scripts" / "live_eval_realworld.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["live_eval_build_diag_s28"] = mod
    spec.loader.exec_module(mod)  # type: ignore[arg-type]
    return mod


def test_failing_build_leaves_a_diagnostic(monkeypatch, tmp_path):
    mod = _load_module()
    mod._LAST_C_BUILD_DIAG.pop("case-d", None)
    mod._DETECTED_BUILD_CMD["case-d"] = "make"

    def _fake_run(cmd, cwd, timeout, env=None):
        return subprocess.CompletedProcess(
            cmd, 2, stdout="", stderr="test/chrono-test.cc:304:6: error: redefinition")

    monkeypatch.setattr(mod, "_run_shell_tree", _fake_run)
    case = SimpleNamespace(id="case-d", dataset="d",
                           path="test/chrono-test.cc")
    assert mod._c_builds(tmp_path, case) is False
    diag = mod._LAST_C_BUILD_DIAG.get("case-d", "")
    assert "redefinition" in diag
    mod._DETECTED_BUILD_CMD.pop("case-d", None)
    mod._LAST_C_BUILD_DIAG.pop("case-d", None)


def test_passing_build_records_no_diagnostic(monkeypatch, tmp_path):
    mod = _load_module()
    mod._LAST_C_BUILD_DIAG.pop("case-p", None)
    mod._DETECTED_BUILD_CMD["case-p"] = "make"

    def _fake_run(cmd, cwd, timeout, env=None):
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(mod, "_run_shell_tree", _fake_run)
    case = SimpleNamespace(id="case-p", dataset="d", path="a.cpp")
    assert mod._c_builds(tmp_path, case) is True
    assert "case-p" not in mod._LAST_C_BUILD_DIAG
    mod._DETECTED_BUILD_CMD.pop("case-p", None)


# -- R34-F2: the toolchain probe's walls + the loop-killed skip ---------

def _r34f2_case(tmp_path, lang="c"):
    M = _load_module()
    repo = tmp_path / "r"
    repo.mkdir()
    (repo / "src.c").write_text("int main(void){return 0;}\n")
    case = SimpleNamespace(
        id="probe-case", language=lang, dataset="php-history",
        path="src.c", current="int a;\n", replayed="int b;\n",
        expected_resolved="int c;\n")
    return M, repo, case


def test_r34f2_the_loop_killed_prepare_skips_the_probe(tmp_path):
    """php-0102/0129 burned their entire case wall inside the probe
    (2287s, no session) re-running the gate on a tree whose prepare the
    S30-240 soft wall had just loop-killed. A loop-killed prepare means
    the gate is unprobeable BY CONSTRUCTION — the probe skips to the
    degraded session, recorded for the census, and NO gate runs."""
    M, repo, case = _r34f2_case(tmp_path)
    M._DETECTED_BUILD_CMD[case.id] = "make"
    called = []
    M_orig = M._run_shell_tree
    M._run_shell_tree = lambda *a, **k: called.append(a) or None
    try:
        M._PREPARE_DIAG[case.id] = {"timed_out": True, "rc": None}
        out = M._toolchain_era_probe(repo, case, has_crate=False)
    finally:
        M._run_shell_tree = M_orig
        M._PREPARE_DIAG.pop(case.id, None)
    assert out == {"skipped": "prepare_loop_killed", "prepare_rc": None}
    assert called == []


def test_r34f2_the_gate_run_is_walled_not_none(tmp_path):
    """The probe's gate carries a real timeout (the R34-F2 root cause:
    timeout=None let a configure re-exec loop run to the case wall). A
    wall breach rides the EXISTING per-side rc=None error path —
    toolchain_dead stays False and the case runs normally."""
    import subprocess as _sp
    M, repo, case = _r34f2_case(tmp_path)
    M._DETECTED_BUILD_CMD[case.id] = "make"
    seen = {}
    M_orig = M._run_shell_tree

    def _fake(cmd, cwd=None, timeout=None, **k):
        seen["timeout"] = timeout
        if seen.get("calls", 0) == 0:
            seen["calls"] = 1
            raise _sp.TimeoutExpired(cmd, timeout or 0)
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    M._run_shell_tree = _fake
    try:
        out = M._toolchain_era_probe(repo, case, has_crate=False)
    finally:
        M._run_shell_tree = M_orig
    assert seen["timeout"] == M._TOOLCHAIN_PROBE_RUN_WALL
    assert seen["timeout"] is not None
    # the timed-out side degraded gracefully; the passing sides carry rc 0
    assert out["probes"]["current"]["rc"] is None
    assert "TimeoutExpired" in out["probes"]["current"]["error"]
    assert out["probes"]["replayed"]["rc"] == 0
    assert out.get("toolchain_dead") is False
