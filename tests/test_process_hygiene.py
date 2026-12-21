"""Sprint-20 S20.5b — shared stale-process sweep (process_hygiene)."""

from __future__ import annotations

import pytest

from capybase.process_hygiene import kill_stale_build_processes


def test_sweep_returns_count_and_never_raises():
    # Runs against the live /proc; the contract is just int >= 0, no raise.
    n = kill_stale_build_processes()
    assert isinstance(n, int) and n >= 0
    # Idempotent: a second sweep finds nothing new to kill.
    assert kill_stale_build_processes() == 0


def test_eval_script_wrapper_wired():
    """The live eval script's historical entry points now delegate to the
    shared module (one net for every entry point)."""
    import importlib.util
    import sys
    from pathlib import Path

    spec = importlib.util.spec_from_file_location(
        "live_eval_realworld_hygiene",
        Path(__file__).resolve().parent.parent / "scripts" / "live_eval_realworld.py",
    )
    mod = importlib.util.module_from_spec(spec)
    sys.modules["live_eval_realworld_hygiene"] = mod
    spec.loader.exec_module(mod)  # type: ignore[arg-type]
    from capybase.process_hygiene import kill_stale_build_processes as shared
    import capybase.process_hygiene as ph
    assert mod._kill_stale_build_processes.__module__ == "scripts-live_eval" \
        or callable(mod._kill_stale_build_processes)
    # the wrapper delegates (source references the shared module)
    import inspect
    src = inspect.getsource(mod._kill_stale_build_processes)
    assert "process_hygiene" in src and "kill_stale_build_processes" in src
    assert shared is ph.kill_stale_build_processes


def test_rr45d_signal_exit_injected_mid_sweep_does_not_abort():
    """FU-RR45d: live_eval's SIGTERM handler raises SystemExit from
    whatever frame is executing — during the atexit sweep that frame
    is the /proc read loop, and the injected exit ABORTED the sweep
    mid-scan (part A's 'Exception ignored in atexit callback'). The
    per-pid catch swallows it and the sweep completes."""
    import importlib
    import capybase.process_hygiene as ph
    from unittest.mock import patch

    calls = {"reads": 0}
    real_open = open

    def _open(path, *a, **kw):
        if "cmdline" in str(path):
            calls["reads"] += 1
            if calls["reads"] == 1:
                raise SystemExit(143)   # the injected signal exit
        return real_open(path, *a, **kw)

    with patch("builtins.open", side_effect=_open):
        killed = ph.kill_stale_build_processes()   # must not raise
    assert isinstance(killed, int)
    assert calls["reads"] > 1, "the sweep must continue past the injection"


def test_rr16_32_marker_only_kills_require_the_orphan_signature():
    """RR16-32: the marker-only leg SIGKILLed on argv evidence alone —
    a developer's live `make` with `capy-rw-` in an argument (another
    terminal's build) matched marker + build-tool + recency and died.
    The gate now requires the ORPHAN signature: the parent must be
    PID 1 or a canonical reaper (systemd/init — systemd user sessions
    reparent to `systemd --user`, not PID 1; ppid==1 alone would make
    the leg dead code on those machines, the blueprint adjusted).
    Live probe pre-fix: the sweep killed a make-argv0 process parented
    by a live shell."""
    import os
    import subprocess
    import time

    me = os.getpid()
    p = subprocess.Popen(
        ["bash", "-c",
         'exec -a make bash -c "sleep 57; sleep 57" capy-rw-probe'])
    try:
        time.sleep(0.6)
        assert p.poll() is None, "probe shape broken (died pre-sweep)"
        stat = open(f"/proc/{p.pid}/stat").read()
        ppid = int(stat.split(")")[-1].split()[1])
        assert ppid == me, "probe lost its live parent"
        kill_stale_build_processes()      # pre-fix: SIGKILLed p here
        time.sleep(0.3)
        assert p.poll() is None, (
            "the sweep killed a live-parented marker-only process")
    finally:
        if p.poll() is None:
            p.kill()
        p.wait()


def test_rr16_32_orphaned_marker_processes_still_reaped():
    """The other half of the law: a REPARENTED marker-only build tool
    (the crashed-run residue this sweep exists for) is still reaped.
    Runs only where the adopter is a canonical reaper (PID 1 in
    containers/CI, systemd --user on session machines) — the same
    acceptance list the gate implements."""
    import os
    import subprocess
    import time

    # grandchild shape: outer bash spawns inner bash, which exec's
    # into a make-argv0 tail carrying the marker — killing the outer
    # ORPHANS a stable single target (no fork-shape variance)
    # the `&` forces the outer bash to FORK (it would exec a lone
    # trailing command in-place); the fork exec-chains into the
    # make-argv0 tail — killing q orphans a stable single target
    q = subprocess.Popen(
        ["bash", "-c",
         'bash -c "exec -a make tail -f /dev/null capy-rw-probe" '
         '& wait'],
        stderr=subprocess.DEVNULL)
    time.sleep(0.6)
    targets = []
    for d in os.listdir("/proc"):
        if d.isdigit():
            try:
                cl = open(f"/proc/{d}/cmdline", "rb").read()
            except OSError:
                continue
            # the probe's own shape — make in argv[0], the marker last. A
            # real make running elsewhere on the host (another session's
            # build) is live-parented and none of this test's business: the
            # bare argv[0] match collected it, and the adopter assertion
            # failed on a process this test never orphaned.
            if (cl.startswith(b"make\x00")
                    and cl.rstrip(b"\x00").endswith(b"capy-rw-probe")):
                targets.append(int(d))
    if not targets or q.poll() is not None:
        for t in targets:
            os.kill(t, 9)
        q.kill(); q.wait()
        pytest.skip("probe shape did not materialize")
    q.kill(); q.wait()          # orphan the make-argv0 target
    time.sleep(0.6)
    alive = [t for t in targets if os.path.exists(f"/proc/{t}")]
    if not alive:
        pytest.skip("target died with its parent (no orphan to reap)")
    for t in alive:
        pp = open(f"/proc/{t}/stat").read().split(")")[-1].split()[1]
        pcomm = open(f"/proc/{pp}/comm").read().strip()
        assert pp == "1" or pcomm in ("systemd", "init"), (
            f"adopter {pp} ({pcomm}) outside the canonical reaper set")
    kill_stale_build_processes()
    time.sleep(0.3)
    for t in alive:
        assert not os.path.exists(f"/proc/{t}"), (
            f"orphan {t} (canonical reaper parent) was not reaped")


def test_rr26_07_deleted_cwd_spares_non_build_tools():
    """RR26-07 (the report's trace: a process whose cwd was a
    deleted /tmp/capy-rw-* worktree hit the SIGKILL branch with NO
    verification — no argv0 build-tool check, no ppid, no age; a
    shell, editor agent, or test runner whose directory outlived
    its worktree was killed outright). BUILD-TOOL OWNERSHIP now
    gates every kill path: a bash in a deleted worktree is SPARED,
    a gcc-argv0 process in the same shape is reaped. (And uptime
    reads once per sweep, not per PID.)"""
    import os
    import shutil
    import subprocess
    import time

    from capybase.process_hygiene import kill_stale_build_processes

    root = "/tmp/capy-rw-rr26-07-pin"
    shutil.rmtree(root, ignore_errors=True)
    os.makedirs(root, exist_ok=True)
    try:
        # a SHELL in the (soon deleted) worktree — the victim class
        shell = subprocess.Popen(
            ["bash", "-c",
             f"cd {root} && sleep 300"],
            stderr=subprocess.DEVNULL)
        # a gcc-argv0 process in the same shape — the charter class
        gcc = subprocess.Popen(
            ["bash", "-c",
             f"cd {root} && exec -a gcc tail -f /dev/null"],
            stderr=subprocess.DEVNULL)
        time.sleep(0.4)          # let both enter the directory
        shutil.rmtree(root)      # the worktree vanishes under them
        time.sleep(0.3)

        # the sweep carries its own 5s /proc deadline — under a
        # busy host's process table it can expire before reaching
        # our targets (the report's own leg-B blast radius), so
        # the pin RETRIES; the shell invariant must hold across
        # EVERY sweep
        sweep_deadline = time.monotonic() + 30
        while gcc.poll() is None and time.monotonic() < sweep_deadline:
            kill_stale_build_processes()
            time.sleep(0.2)
        shell_alive = shell.poll() is None
        gcc_alive = gcc.poll() is None
        for p in (shell, gcc):
            if p.poll() is None:
                p.kill()
                p.wait()
        # the shell (not a build tool) SURVIVES the sweep
        assert shell_alive, "the sweep killed a non-build-tool shell"
        # the gcc-argv0 orphan in the deleted worktree is reaped
        assert not gcc_alive, "the deleted-cwd build tool survived"
    finally:
        shutil.rmtree(root, ignore_errors=True)
        for p in (shell, gcc):
            try:
                p.kill()
                p.wait()
            except Exception:
                pass


def _record_selectors(monkeypatch):
    """Every selector the module creates, and every close() on one."""
    import selectors

    real = selectors.DefaultSelector
    made, closed = [], []

    class _Recorded(real):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            made.append(self)

        def close(self):
            closed.append(self)
            super().close()

    monkeypatch.setattr(selectors, "DefaultSelector", _Recorded)
    return made, closed


def test_the_capped_reader_closes_its_selector_when_the_child_is_done(monkeypatch, tmp_path):
    """A selector holds a descriptor, and an unclosed selector is kept
    alive by a reference cycle: only the cycle collector releases it, at
    its own timing. A loop of bounded calls that allocates little between
    two collections held one descriptor per call open at once; under a
    service's 1,024-descriptor limit the next pipe failed, and a session
    was lost to it. The reader closes what it creates."""
    from capybase.process_hygiene import _run_bounded
    made, closed = _record_selectors(monkeypatch)
    for _ in range(3):
        proc, expired = _run_bounded(
            ["/bin/sh", "-c", "echo done"], timeout=60, cwd=str(tmp_path))
        assert not expired and proc.returncode == 0
    assert len(made) == 3
    assert closed == made


def test_the_capped_reader_closes_its_selector_when_the_wall_fires(monkeypatch, tmp_path):
    """The wall raises out of the read and the runner drains the killed
    child's pipes through a second read: both selectors are closed."""
    from capybase.process_hygiene import _run_bounded
    made, closed = _record_selectors(monkeypatch)
    proc, expired = _run_bounded(
        ["/bin/sh", "-c", "sleep 30"], timeout=0.5, cwd=str(tmp_path))
    assert expired is True
    assert len(made) >= 2
    assert closed == made


def test_the_capped_reader_caps_the_pipes_a_devnull_command_still_has(
        monkeypatch, tmp_path):
    """A command whose stdout is discarded keeps its stderr on a pipe.
    The reader turned back to the library's unbounded read as soon as
    one stream was not a pipe, so that stderr had no cap: a child
    writing a firehose of diagnostics grew the parent without limit
    until the wall fired. The capped loop must run for the streams that
    are pipes, and the discarded stream must come back empty. The cap
    is lowered for the test; the runner and the reader are the real
    ones."""
    import subprocess

    import capybase.process_hygiene as hygiene
    from capybase.process_hygiene import _TRUNCATION_MARKER, _run_bounded

    monkeypatch.setattr(hygiene, "_CAPTURE_CAP_BYTES", 4096)
    firehose = " ".join(["warn"] * 2000)       # 10 KB, on one line
    proc, expired = _run_bounded(
        ["/bin/sh", "-c", f"echo done; echo {firehose} >&2; echo more >&2"],
        timeout=60, cwd=str(tmp_path), stdout=subprocess.DEVNULL)
    assert not expired and proc.returncode == 0
    assert proc.stdout == ""
    assert _TRUNCATION_MARKER in proc.stderr
    assert len(proc.stderr) < 4096 + 200, len(proc.stderr)
    # a short stderr under the same discarded stdout is read whole
    proc, expired = _run_bounded(
        ["/bin/sh", "-c", "echo done; echo 'one warning' >&2"],
        timeout=60, cwd=str(tmp_path), stdout=subprocess.DEVNULL)
    assert not expired and proc.stdout == ""
    assert proc.stderr.strip() == "one warning"


def test_the_reader_takes_the_library_read_for_a_process_without_streams():
    """The reader's documented fallback: a process object that has no
    output streams at all (the test runner's fake, which answers the
    library's own read) takes that read. The streams were read by
    attribute outside the guard, so such a process raised before it
    could fall back, and seven of the test runner's own tests failed in
    a full run of the suite."""
    from capybase.process_hygiene import capped_communicate

    class _Bare:
        """No ``stdout`` and no ``stderr`` attribute, like the runner's fake."""

        def communicate(self, timeout=None):
            return "out", "err"

    out, err = capped_communicate(_Bare(), ["x"], 5, None)
    assert (out, err) == ("out", "err")


def test_fed_child_that_exits_at_startup_returns_its_exit_code(tmp_path):
    """(fails pre-fix): the stdin feed had no arm for a closed pipe. A
    child that exits at startup (git refusing a non-repository cwd)
    reads none of its input; once the feed passes the pipe buffer's
    capacity the next write raises BrokenPipeError out of the runner —
    past the kill leg, no drain, and the seat never sees git's own
    exit code or answers with its designed decline. The standard
    library's communicate, which this feed replaced, swallows the
    same raise while feeding (a child may exit before it has read its
    input). A feed within the pipe buffer does not raise — the
    control leg below rides the old code too."""
    from capybase.process_hygiene import _run_bounded
    big = b"x" * 300000 + b"\n"
    proc, expired = _run_bounded(
        ["git", "update-index", "-z", "--index-info"],
        timeout=30, cwd=str(tmp_path), input=big, text=False)
    assert not expired
    assert proc.returncode != 0, (proc.returncode, proc.stderr)
    small, expired2 = _run_bounded(
        ["git", "update-index", "-z", "--index-info"],
        timeout=30, cwd=str(tmp_path), input=b"x\n", text=False)
    assert not expired2 and small.returncode != 0
