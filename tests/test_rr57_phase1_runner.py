"""REVIEW-REPORT-45 / Round 57 — Phase 1, wave 4: THE RUNNER LAW
(RR57-77/78/79).

- RR57-77: the hard ceiling is runner-wide — the rust-analyzer
  diagnostics seat ran with a plain self.timeout (None from the S30-
  240 constructions) while the ceiling ternary lived at the cargo
  seat alone.
- RR57-78: the session kill — subprocess.run CANNOT recover from a
  timeout whose grandchildren hold the captured pipes (its internal
  communicate() blocks after killing the direct child); every
  runner seat (pyright, cargo, rust-analyzer, clippy, the rust
  shadow test) now rides _run_bounded (start_new_session +
  killpg on expiry).
- RR57-79: the rust shadow test's cap is LIVE (the old None default
  let a candidate `loop {}` #[test] park verify_file forever)."""

from __future__ import annotations

import inspect
import time
from pathlib import Path


def test_rr57_78_the_session_kill_beats_a_pipe_holding_grandchild():
    """A child that spawns a sleeper INHERITING the captured pipes —
    subprocess.run's timeout kill of the direct child parks the run
    on the grandchild's pipe hold; _run_bounded returns within the
    ceiling's ballpark."""
    from capybase.process_hygiene import _run_bounded
    argv = ["/bin/sh", "-c", "sleep 30 & exec sleep 30"]
    t0 = time.monotonic()
    proc, timed_out = _run_bounded(argv, timeout=1, cwd=_ISOLATED_REPO)
    elapsed = time.monotonic() - t0
    assert timed_out is True
    assert elapsed < 10, elapsed  # not parked on the grandchild


def test_a_cargo_check_killed_at_its_ceiling_is_no_verdict(tmp_path):
    """A stand-in cargo that sleeps, under a one-second ceiling. The
    cargo seat read nothing of the flag the bounded runner returns:
    the killed run's empty output parsed into a clean verdict — checked,
    no diagnostics — where the three sibling seats refuse by name. A
    compile that was killed at its ceiling is no compile."""
    from capybase.adapters.lsp import RustAnalyzerRunner
    repo = tmp_path / "crate"
    (repo / "src").mkdir(parents=True)
    (repo / "Cargo.toml").write_text(
        "[package]\nname = 'x'\nversion = '0.1.0'\n")
    (repo / "src" / "lib.rs").write_text("pub fn f() {}\n")
    stand_in = tmp_path / "cargo"
    stand_in.write_text("#!/bin/sh\nexec sleep 30\n")
    stand_in.chmod(0o755)
    runner = RustAnalyzerRunner(cargo_path=str(stand_in), timeout=1)
    t0 = time.monotonic()
    out = runner.check("pub fn f() {}", path="src/lib.rs", repo_root=str(repo))
    assert time.monotonic() - t0 < 20
    assert out.checked is False and out.tool == "cargo"
    assert out.diagnostics == []
    # the file is back as the check found it
    assert (repo / "src" / "lib.rs").read_text() == "pub fn f() {}\n"


def test_rr57_77_the_ceiling_is_runner_wide():
    """The ceiling ternary at BOTH tool seats (the source grain — the
    RR54-01 idiom; the constructions pass timeout=None and only the
    ternary stands between them and an unbounded run)."""
    src = Path("src/capybase/adapters/lsp.py").read_text()
    n = src.count(
        "self.timeout if self.timeout is not None\n"
        "                         else _CARGO_HARD_CEILING_S")
    assert n >= 2, n  # cargo + rust-analyzer


def test_rr57_79_the_shadow_test_cap_is_live():
    """The default is a real cap, not None (a `loop {}` #[test] is the
    belt's strongest hang surface)."""
    from capybase.verification import _run_rust_shadow_test
    sig = inspect.signature(_run_rust_shadow_test)
    assert sig.parameters["timeout"].default == 300


# NEVER pin a bare /tmp repo/cwd (the /tmp/.git incident).
import tempfile as _tmpfile_mod
_ISOLATED_REPO = _tmpfile_mod.mkdtemp(prefix="capybase-test-")

def test_the_bounded_runner_has_one_home_outside_the_adapters():
    """The runner lived in an LSP adapter, and the git backend, the
    lookahead provider, two semantic modules and the verifier imported it
    from there: six modules outside adapters reaching into the adapter
    layer for a process utility, the lowest layer of the codebase among
    them. It lives in process hygiene now, which owns the scratch and the
    stale-process laws, and every importer — the adapter's own runners
    with them — reads it there."""
    import ast
    from collections import defaultdict

    import capybase
    homes: list[str] = []
    imported_from: dict[str, list[str]] = defaultdict(list)
    for path in sorted(Path(capybase.__file__).parent.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef) and node.name == "_run_bounded":
                homes.append(path.name)
            if (isinstance(node, ast.ImportFrom) and node.module
                    and node.module.startswith("capybase")):
                for alias in node.names:
                    if alias.name == "_run_bounded":
                        imported_from[node.module].append(path.name)
    assert homes == ["process_hygiene.py"]
    assert set(imported_from) == {"capybase.process_hygiene"}
