"""Build subprocess hygiene — orphaned-tree reaping + ccache wiring.

Two production defects found while investigating a load-92 box after the
sprint-19 D7 live legs (2026-08-19):

1. ``subprocess.run(shell=True, timeout=...)`` kills only the direct
   child. Every timed-out full build leaked its whole make/libtool/ccache
   tree into a worktree the harness then deleted, where it compiled
   against nothing for hours (six+ leaked generations between 02:38 and
   17:11). ``_run_shell_tree`` runs the child in its own session and
   SIGKILLs the process group on timeout.

2. ``_ccache_env`` set CC/CXX=``ccache gcc``/``ccache g++`` AND put a
   PATH shim in front whose script exec'ed ``ccache gcc`` by bare name.
   ccache resolves the compiler through PATH, found its own shim, marked
   the call uncacheable ("Result: disabled" — 995/995 calls), then
   "fell back" to executing the shim — re-entering ccache in an infinite
   loop. A one-line TU failed to compile within 90s. The shims now exec
   ``ccache <absolute-compiler>`` and CC/CXX are left alone.
"""

from __future__ import annotations

import os
import sys
import shutil
import subprocess
import time

import pytest

from capybase.verification import _ccache_env, _run_shell_tree


def _proc_cmdline(pid: int) -> str:
    with open(f"/proc/{pid}/cmdline", "rb") as f:
        return f.read().decode("utf-8", errors="replace").replace("\0", " ")


class TestRunShellTree:
    def test_returns_completed_process_contract(self, tmp_path):
        proc = _run_shell_tree("echo hi; exit 3", cwd=str(tmp_path), timeout=30)
        assert proc.returncode == 3
        assert proc.stdout.strip() == "hi"

    def test_timeout_kills_entire_descendant_tree(self, tmp_path):
        # Two sleeps (one backgrounded): a bare kill of the shell leaves
        # both alive — only a process-group kill reaps them.
        marker = "sleep 3999"  # unique on the box for the scan below
        with pytest.raises(subprocess.TimeoutExpired):
            _run_shell_tree(f"{marker} & {marker}", cwd=str(tmp_path), timeout=1.0)
        time.sleep(0.5)  # let SIGKILLs land
        leaked = []
        for pid_dir in os.listdir("/proc"):
            if not pid_dir.isdigit():
                continue
            try:
                if marker in _proc_cmdline(int(pid_dir)):
                    leaked.append(pid_dir)
            except OSError:
                continue
        assert not leaked, f"descendants survived the timeout: {leaked}"

    def test_a_finished_command_s_leftover_tree_is_reaped_too(self, tmp_path):
        # A command that exits on its own can still leave children in its
        # group: a suite's runner stops the shell it started a hung test
        # with, not the test. Nothing timed out, so the old runner reaped
        # nothing, and the leftovers outlived their worktree by hours
        # (php-history-0084, six processes of one hung test). The leftover
        # writes nowhere: the command's pipes close when it exits.
        marker = "sleep 3998"  # unique on the box for the scan below
        proc = _run_shell_tree(
            f"{marker} >/dev/null 2>&1 & sleep 0.3; exit 3",
            cwd=str(tmp_path), timeout=30)
        assert proc.returncode == 3
        leaked = []
        for _ in range(20):      # a killed process may linger as a zombie
            leaked = []
            for pid_dir in os.listdir("/proc"):
                if not pid_dir.isdigit():
                    continue
                try:
                    if marker in _proc_cmdline(int(pid_dir)):
                        leaked.append(pid_dir)
                except OSError:
                    continue
            if not leaked:
                break
            time.sleep(0.1)
        for pid in leaked:       # the pin's own leftovers never outlive it
            try:
                os.kill(int(pid), 9)
            except OSError:
                pass
        assert not leaked, f"descendants survived a finished command: {leaked}"


class TestCcacheEnv:
    def test_shim_references_absolute_compiler(self, tmp_path, monkeypatch):
        fake_bin = tmp_path / "bin"
        fake_bin.mkdir()
        for name in ("gcc", "g++"):
            compiler = fake_bin / name
            compiler.write_text("#!/bin/sh\nexit 0\n")
            compiler.chmod(0o755)
        monkeypatch.setattr("capybase.verification._ccache_available", True)
        monkeypatch.setenv("PATH", str(fake_bin))

        # A stale self-referential shim must be rewritten, not reused.
        shim_dir = tmp_path / "shim"
        shim_dir.mkdir()
        (shim_dir / "gcc").write_text('#!/bin/sh\nexec ccache gcc "$@"\n')
        (shim_dir / "g++").write_text('#!/bin/sh\nexec ccache g++ "$@"\n')

        env = _ccache_env(shim_dir=shim_dir)

        for name in ("gcc", "g++"):
            content = (shim_dir / name).read_text()
            assert f'exec ccache "{fake_bin / name}"' in content, content
            # The old self-referential form is exactly the recursion bug.
            assert f"exec ccache {name} " not in content, content
        assert env["PATH"].startswith(f"{shim_dir}:")
        # The double wrap re-triggers the loop; the shim alone must carry it.
        assert env.get("CC") != "ccache gcc"
        assert env.get("CXX") != "ccache g++"

    def test_no_ccache_leaves_env_untouched(self, tmp_path, monkeypatch):
        monkeypatch.setattr("capybase.verification._ccache_available", False)
        shim_dir = tmp_path / "shim"
        env = _ccache_env(shim_dir=shim_dir)
        assert not shim_dir.exists()
        assert env == os.environ.copy()

    def test_cross_worktree_keys_present(self, tmp_path, monkeypatch):
        # The eval re-materializes a fresh /var/tmp/capy-rw-* worktree per
        # case and per majority repeat; without NOHASHDIR the compilation
        # directory poisons the hash and every worktree misses (verified
        # live). Temp must also leave the 6G /run/user tmpfs.
        monkeypatch.setattr("capybase.verification._ccache_available", True)
        env = _ccache_env(shim_dir=tmp_path / "shim")
        assert env.get("CCACHE_NOHASHDIR") == "1"
        assert env.get("CCACHE_BASEDIR") == "/var/tmp"
        assert str(env.get("CCACHE_TEMPDIR", "")).startswith("/var/tmp")

    @pytest.mark.skipif(
        shutil.which("ccache") is None or shutil.which("g++") is None,
        reason="needs ccache and g++ on PATH",
    )
    def test_cross_worktree_cache_hit(self, tmp_path, monkeypatch):
        """Same content, two worktree dirs, -g build: the second must HIT.

        This is the property the eval's economics depend on (fresh
        worktree per case/repeat). Fails without CCACHE_NOHASHDIR.
        """
        monkeypatch.setenv("CCACHE_DIR", str(tmp_path / "ccache"))
        env = _ccache_env(shim_dir=tmp_path / "shim")
        env["CCACHE_BASEDIR"] = str(tmp_path)  # cover this test's trees
        for wt in ("wt-a", "wt-b"):
            src = tmp_path / wt / "src"
            src.mkdir(parents=True)
            (src / "t.cc").write_text("int f() { return 41; }\n")
        first = subprocess.run(
            ["g++", "-g", "-O2", "-c", "t.cc", "-o", "t.o"],
            cwd=tmp_path / "wt-a" / "src", env=env,
            capture_output=True, text=True, timeout=120,
        )
        assert first.returncode == 0, first.stderr
        env["CCACHE_LOGFILE"] = str(tmp_path / "second.log")
        env["CCACHE_DEBUG"] = "1"
        second = subprocess.run(
            ["g++", "-g", "-O2", "-c", "t.cc", "-o", "t.o"],
            cwd=tmp_path / "wt-b" / "src", env=env,
            capture_output=True, text=True, timeout=120,
        )
        assert second.returncode == 0, second.stderr
        log = (tmp_path / "second.log").read_text()
        assert "Succeeded getting cached result" in log, log[-2000:]

    @pytest.mark.skipif(
        shutil.which("ccache") is None or shutil.which("g++") is None,
        reason="needs ccache and g++ on PATH",
    )
    def test_compile_completes_and_hits_cache(self, tmp_path, monkeypatch):
        """The live-fire regression: pre-fix, this compile livelocks.

        A 1-line TU through the shim PATH failed to finish in 90s (ccache
        re-entering itself forever). Post-fix it completes, and a second
        identical compile is served from the cache.
        """
        monkeypatch.setenv("CCACHE_DIR", str(tmp_path / "ccache"))
        (tmp_path / "t.cc").write_text("int main() { return 0; }\n")
        env = _ccache_env(shim_dir=tmp_path / "shim")

        # Compile exactly as a Makefile would: bare g++ resolved via PATH.
        first = subprocess.run(
            ["g++", "-c", "t.cc", "-o", "t.o"], cwd=tmp_path, env=env,
            capture_output=True, text=True, timeout=120,
        )
        assert first.returncode == 0, first.stderr
        assert (tmp_path / "t.o").exists()

        (tmp_path / "t.o").unlink()
        # File logging needs debug level to record cache events.
        env["CCACHE_LOGFILE"] = str(tmp_path / "second.log")
        env["CCACHE_DEBUG"] = "1"
        second = subprocess.run(
            ["g++", "-c", "t.cc", "-o", "t.o"], cwd=tmp_path, env=env,
            capture_output=True, text=True, timeout=120,
        )
        assert second.returncode == 0, second.stderr
        log = (tmp_path / "second.log").read_text()
        assert "Succeeded getting cached result" in log, log[-2000:]
        # The recursion signature must never reappear.
        assert "Result: disabled" not in log, log[-2000:]


def test_r34f1_capture_is_bounded_under_a_firehose_child():
    """R34-F1 (the TRIAL-R34 double-OOM): php-0102's configure re-exec
    loop streamed GBs of output; communicate()'s unbounded buffer grew
    the harness ~1.4GB/s to 22-26GB and the kernel OOM-killer took the
    process AND the desktop session's — twice. The capped reader keeps
    each stream at _CAPTURE_CAP_BYTES (discarding the rest so the child
    never blocks), stamps the truncation, and lets the timeout/killpg
    contract alone decide a runaway's death."""
    import resource
    import sys as _sys
    import tempfile
    from capybase.verification import _CAPTURE_CAP_BYTES, _run_shell_tree
    spew_dir = tempfile.mkdtemp()
    spew_file = os.path.join(spew_dir, "spew.py")
    with open(spew_file, "w") as fh:
        fh.write(
            "import sys\n"
            "for _ in range(8_000):\n"
            "    sys.stdout.write('x' * 65_536)\n"
            "    sys.stderr.write('y' * 65_536)\n"
        )  # ~500MB per stream
    before = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    res = _run_shell_tree(
        f"{_sys.executable} {spew_file}", cwd=spew_dir, timeout=600)
    after = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    assert res.returncode == 0
    assert len(res.stdout) <= _CAPTURE_CAP_BYTES + 200
    assert "capture truncated" in res.stdout
    assert "capture truncated" in res.stderr
    assert res.stdout.startswith("x" * 64)      # the HEAD survives
    # the harness's own high-water RSS moved by well under the spew
    # (~500MB/stream unbounded would show ~1GB; the cap holds it to
    # ~64MB per stream)
    assert (after - before) < 600_000  # kB; the unbounded reader would show ~1.1GB


def test_r34f1_small_output_unchanged():
    import tempfile
    from capybase.verification import _run_shell_tree
    res = _run_shell_tree("echo hello; echo err >&2",
                       cwd=tempfile.mkdtemp(), timeout=30)
    assert res.stdout.strip() == "hello"
    assert res.stderr.strip() == "err"
    assert res.returncode == 0
    assert "truncated" not in (res.stdout + res.stderr)


def test_r34f1b_the_deadline_fires_on_a_slow_trickle_child():
    """R34-F1b (the php-0102 certificates' failure): a TEXT-mode
    read(N) blocks until N characters arrive — a slow-trickle child
    (php's configure re-exec loop emits slowly) parked the reader
    inside read() past every deadline and NO wall ever fired (the
    2287s case walls). Byte-level os.read returns partial data
    immediately; the deadline fires on time."""
    import tempfile
    import time as _t
    spew_dir = tempfile.mkdtemp()
    trickle = os.path.join(spew_dir, "trickle.py")
    with open(trickle, "w") as fh:
        fh.write(
            "import sys, time\n"
            "for _ in range(200):\n"
            "    sys.stdout.write('x')\n"
            "    sys.stdout.flush()\n"
            "    time.sleep(0.2)\n"
        )  # 40s of one-byte trickles; the wall is 2s
    from capybase.verification import _run_shell_tree
    t0 = _t.monotonic()
    try:
        _run_shell_tree(f"{sys.executable} {trickle}",
                        cwd=spew_dir, timeout=2)
        raised = False
    except Exception:
        raised = True
    elapsed = _t.monotonic() - t0
    assert raised, "the trickle child must hit the wall"
    assert elapsed < 10, f"the wall fired late ({elapsed:.1f}s)"


def test_r35_the_session_gate_runner_is_capture_bounded(tmp_path):
    """R35 (the R34-F3 root cause, second home): the session's own
    TestRunner ran every build gate through Popen(PIPE) + an UNBOUNDED
    communicate() — the exact R34-F1 bug class in the runner the
    orchestrator uses — and php-0042's session ballooned the harness to
    16.7GB inside its gate window (the first R35 run's kill). The
    runner now routes through the shared capped reader: bounded
    capture, byte-level reads, deadline correctness."""
    import sys as _sys
    from capybase.adapters.tests import TestRunner
    from capybase.verification import _CAPTURE_CAP_BYTES
    d = tmp_path / "g"
    d.mkdir()
    spew = d / "spew.py"
    spew.write_text(
        "import sys\n"
        "for _ in range(8_000):\n"
        "    sys.stdout.write('x' * 65_536)\n"
        "    sys.stderr.write('y' * 65_536)\n"
        "sys.stdout.write('\\nDONE\\n')\n")

    class _Git:
        repo = str(d)

    runner = TestRunner(_Git(), timeout_seconds=600)
    run = runner.run(f"{_sys.executable} {spew}", cwd=str(d))
    assert len(run.stdout) <= _CAPTURE_CAP_BYTES + 200
    assert "capture truncated" in run.stdout
    assert "capture truncated" in run.stderr
    assert run.stdout.startswith("x" * 64)
    assert run.returncode == 0


def test_bounded_runner_capture_is_bounded_under_a_firehose_child(tmp_path):
    """The bounded runner's capture was plain communicate(): a child
    streaming a firehose grew the parent without limit until the wall
    or the OOM killer ended it — the same disease the capped reader
    was built to close for _run_shell_tree (the double-OOM class).
    The runner reads through that reader: each stream held at
    _CAPTURE_CAP_BYTES, the overflow DISCARDED so the child never
    blocks, the truncation stamped, the head kept — and the call
    returns. The length and the truncation stamp are the proof; the
    spew is bounded just past the cap so even the pre-fix run stays
    safe to execute under a memory-capped scope."""
    import sys as _sys
    from capybase.process_hygiene import _run_bounded
    from capybase.verification import _CAPTURE_CAP_BYTES
    spew = tmp_path / "spew.py"
    spew.write_text(
        "import sys\n"
        "for _ in range(1_100):\n"
        "    sys.stdout.write('x' * 65_536)\n"
        "    sys.stderr.write('y' * 65_536)\n")  # ~72MB per stream —
    # past the 64MiB cap (the discard engages) but far under what the
    # UNBOUNDED reader of a pre-fix run could safely buffer inside a
    # memory-capped test scope; the sibling _run_shell_tree test
    # spews ~500MB/stream against the capped reader
    proc, expired = _run_bounded(
        [_sys.executable, str(spew)], timeout=60, cwd=str(tmp_path))
    assert expired is False
    assert proc.returncode == 0
    assert len(proc.stdout) <= _CAPTURE_CAP_BYTES + 200
    assert "capture truncated" in proc.stdout
    assert "capture truncated" in proc.stderr
    assert proc.stdout.startswith("x" * 64)      # the HEAD survives


def test_r35_the_runner_wall_fires_on_a_trickle(tmp_path):
    """The same runner's wall: a slow-trickle child under a 2s runner
    timeout must read the timeout path promptly (R34-F1b's class in
    the runner's seat)."""
    import time as _t
    import sys as _sys
    from capybase.adapters.tests import TestRunner
    d = tmp_path / "t"
    d.mkdir()
    trickle = d / "trickle.py"
    trickle.write_text(
        "import sys, time\n"
        "for _ in range(200):\n"
        "    sys.stdout.write('x')\n"
        "    sys.stdout.flush()\n"
        "    time.sleep(0.2)\n")

    class _Git:
        repo = str(d)

    runner = TestRunner(_Git(), timeout_seconds=2)
    t0 = _t.monotonic()
    run = runner.run(f"{_sys.executable} {trickle}", cwd=str(d))
    elapsed = _t.monotonic() - t0
    assert run.returncode == -1  # the timeout path's structured verdict
    assert elapsed < 15, f"the wall fired late ({elapsed:.1f}s)"
