"""Process hygiene — sweep of stale build processes from prior runs.

Timed-out or killed eval/orchestrator runs can orphan their build trees:
``subprocess.run(shell=True, timeout=...)`` (and any kill that only
targets the direct child) leaves make/libtool/ccache descendants alive,
reparented to the session reaper, compiling inside capy-rw-* worktrees
(under /tmp, /var/tmp, or the CAPYBASE_WORKTREE_DIR relocation) the
harness has already deleted. Observed live (2026-08-19):
~274 such processes across seven leaked generations pinning the box at
load ~92 for hours.

The canonical fix is ``verification._run_shell_tree`` (own session +
process-group SIGKILL on timeout) at every spawn site; this sweep is the
DEFENSE-IN-DEPTH net, shared by every entry point (the live eval script
at startup/exit, the CLI at startup).

Matching is on BOTH cmdline markers and the process working directory:
the leaked population is mostly bare ``make`` / ``ccache g++`` / libtool
command lines that carry no marker string, but every one of them runs
with its cwd inside a capy-rw-* eval worktree under one of
``worktree_roots()`` (which outlives
the worktree itself — the dir shows as deleted). Uses /proc scanning
(not pkill, which can hang on large process tables) with a hard 5s
budget. Best-effort — never raises, never blocks the caller.
"""

from __future__ import annotations

import os
import signal
import subprocess
import time


_BUILD_TOOLS = frozenset({
    "make", "gmake", "ccache", "gcc", "g++", "cc1", "cc1plus", "ld",
    "libtool", "cargo", "rustc", "ninja",
})

WORKTREE_PREFIX = "capy-rw-"
#: RR36-13: the era classifier's per-case tree (S28-360, --classify-only)
CLASSIFIER_PREFIX = "capy-cl-"
#: EVERY scratch-tree prefix the harness creates. The startup dir sweep,
#: this module's cwd arm, and its argv marker all iterate this tuple, and
#: creation seats import their own constant — a new scratch kind is swept
#: by construction (the one-root law once landed one prefix short).
SCRATCH_PREFIXES = (WORKTREE_PREFIX, CLASSIFIER_PREFIX)


def worktree_root() -> str:
    """The ONE reader of the eval's per-case worktree root. RR51-10:
    the default moved OFF the tmpfs (/tmp is RAM — the AGENTS.md law,
    2026-11-19's OOM) to the disk-backed /var/tmp/capy-rw;
    CAPYBASE_WORKTREE_DIR still relocates big-tree corpora.
    Creation, the ENOSPC diagnosis, the startup dir sweep, and this
    module's cwd arm all ask here — the sweeps once hardcoded the
    default roots and a relocated run's killed trees leaked forever
    (TRIAL-R39: eleven php-src worktrees, 3.0G). An EMPTY override
    reads as unset: tempfile.mkdtemp(dir="") plants the tree in the
    caller's cwd, where no sweep looks."""
    return os.environ.get("CAPYBASE_WORKTREE_DIR") or "/var/tmp/capy-rw"


def scratch_dir(session_scratch: "str | os.PathLike[str] | None" = None) -> str:
    """Disk-backed scratch directory for temp files, indexes, and throwaway
    worktrees (never the default /tmp tmpfs when TMPDIR is unset).

    Uses ``session_scratch`` when a session provides one, otherwise
    :func:`worktree_root`. Falls back to ``tempfile.gettempdir()`` only if
    the configured root cannot be created.
    """
    root = str(session_scratch) if session_scratch is not None else worktree_root()
    try:
        os.makedirs(root, exist_ok=True)
        return root
    except OSError:
        import tempfile
        return tempfile.gettempdir()


def worktree_roots() -> tuple[str, ...]:
    """Every root a capy-rw-* worktree can live under: the pre-law
    /tmp trees, /var/tmp (the law's home), and the configured one —
    realpath'd, since /proc/<pid>/cwd reports the resolved path
    (RR51-10: the sweep still covers both eras' trees)."""
    return tuple(dict.fromkeys(
        os.path.realpath(r) for r in ("/tmp", "/var/tmp", worktree_root())))


def kill_stale_build_processes() -> int:
    """SIGKILL stale compiler/ccache processes from previous runs.

    Returns the number of processes signalled. Never raises.
    """
    deadline = time.monotonic() + 5.0
    killed = 0
    try:
        pid_dirs = os.listdir("/proc")
    except OSError:
        return 0
    me = os.getpid()
    my_parent = os.getppid()
    # RR26-07: uptime reads ONCE — re-opening /proc/uptime per
    # matching PID inside the 5s deadline loop burned fds and
    # could expire the sweep before the stale compilers were
    # reached
    try:
        system_uptime_s = float(
            open("/proc/uptime").read().split()[0])
    except (OSError, ValueError):
        system_uptime_s = 0.0
    cwd_prefixes = tuple(os.path.join(r, p) for r in worktree_roots()
                         for p in SCRATCH_PREFIXES)
    for pid_dir in pid_dirs:
        if not pid_dir.isdigit():
            continue
        if time.monotonic() > deadline:
            break
        pid = int(pid_dir)
        # s27-85: NEVER signal ourselves or our parent — `capybase status`
        # run from inside an eval worktree killed ITSELF at startup (the
        # cwd rule matched the caller's own shell).
        if pid == me or pid == my_parent:
            continue
        try:
            with open(f"/proc/{pid_dir}/cmdline", "rb") as f:
                argv = f.read().split(b"\0")
            cwd = os.readlink(f"/proc/{pid_dir}/cwd")
        except (OSError, ValueError, SystemExit):
            # FU-RR45d: SystemExit arrives as a SIGNAL HANDLER's raise
            # injected mid-read (live_eval's _signal_cleanup raises
            # 128+signum from whatever frame is executing — during the
            # atexit sweep that frame is THIS loop, and the injected
            # exit aborted the sweep mid-scan, leaving the stale
            # processes it existed to kill). Swallow it per-pid: the
            # sweep finishes (< 5s budget) and the exit proceeds
            # after; "never raises" holds.
            continue
        # Strip the kernel's " (deleted)" suffix so the cwd prefix match
        # and the orphan test below see the original path (orphaned build
        # tools have a DELETED cwd — the worktree the harness removed).
        cwd = str(cwd).replace(" (deleted)", "")
        # s27-85: marker matching on whole ARGV TOKENS, not a substring of
        # the joined cmdline — `bash -c '<text mentioning capy-rw->'` (a
        # grep/log command) matched the substring form and was SIGKILLed.
        tokens = [t.decode("utf-8", errors="replace") for t in argv if t]
        marker_hit = any(
            "capybase-ccache-shim" in t
            or any(p in t for p in SCRATCH_PREFIXES)
            or "ccache-tmp/cpp_stdout" in t
            for t in tokens)
        cwd_hit = cwd.startswith(cwd_prefixes) or (
            "/.rebase-agent/sessions/" in cwd
            and ("/wt/" in cwd or cwd.endswith("/wt"))
        )
        if not (marker_hit or cwd_hit):
            continue
        # s27-89: the cwd rule requires the directory to be DELETED — that
        # is the pure orphan signature (the worktree the harness removed is
        # gone). A LIVE tree means a live eval owns these processes; its own
        # watchdog handles them, and a second CLI invocation's startup sweep
        # must not kill a running eval's compilers.
        if cwd_hit and os.path.isdir(str(cwd)):
            continue
        # s27-85: recency bound for marker-only matches — a days-old `tail
        # -f` on a build log has the marker in argv and must not be killed.
        # (A deleted-cwd orphan is killed at any age: it is burning CPU with
        # no worktree to return to.)
        # RR26-07: BUILD-TOOL OWNERSHIP for EVERY kill path — the
        # deleted-cwd branch skipped all verification and SIGKILLed
        # whatever sat in a removed capy-rw worktree (a shell, an
        # editor agent, a test runner whose cwd outlived its
        # directory); this sweep's charter is compiler/ccache
        # processes, and argv0 says which those are
        argv0 = tokens[0].rsplit("/", 1)[-1] if tokens else ""
        if argv0 not in _BUILD_TOOLS:
            continue
        if not cwd_hit:
            try:
                with open(f"/proc/{pid_dir}/stat") as f:
                    stat = f.read()
                # RR16-32: a marker-only match must ALSO be an orphan
                # — the argv marker alone is not ownership. A LIVE
                # process with a live parent (a developer's `make
                # CXXFLAGS=...capy-rw-...` in another terminal)
                # matched every prior gate and was SIGKILLed
                # unconditionally; a crashed run's compilers, the
                # thing this sweep exists for, are REPARENTED when
                # the harness dies. The adopter is PID 1 in
                # containers/CI, but systemd user sessions reparent
                # to `systemd --user` — the canonical reapers, not
                # PID 1 alone (the blueprint's ppid==1-only gate
                # would make this leg dead code on systemd machines).
                # Any other parent (a shell, a live eval's supervisor)
                # is a plausible OWNER: skip.
                ppid = int(stat[stat.rindex(")") + 2:].split()[1])
                if ppid != 1:
                    try:
                        with open(f"/proc/{ppid}/comm") as f:
                            pcomm = f.read().strip()
                    except OSError:
                        continue
                    if pcomm not in ("systemd", "init"):
                        continue
                start_ticks = int(stat[stat.rindex(")") + 2:].split()[19])
                age_s = (system_uptime_s
                         - start_ticks / os.sysconf("SC_CLK_TCK"))
                if age_s > 12 * 3600:
                    continue
            except (OSError, ValueError, IndexError):
                continue
        # RR35-35: re-read the identity IMMEDIATELY before the kill
        # — the pid can be freed and REUSED between the last read and
        # the signal (the sweep runs at every CLI start, table-wide,
        # on exactly the loaded boxes its charter cites); the kernel
        # gives the number to an innocent process and the SIGKILL
        # hits it. A mismatch (or a vanished /proc entry) skips: the
        # file's own gate pattern, one last time.
        try:
            with open(f"/proc/{pid_dir}/cmdline", "rb") as f:
                _now_argv = f.read().split(b"\0")
        except OSError:
            continue
        if _now_argv != argv:
            continue
        try:
            os.kill(pid, signal.SIGKILL)
            killed += 1
        except (OSError, ValueError):
            continue
    return killed


def _run_bounded(argv, *, timeout, cwd, stdin=subprocess.DEVNULL,
                 env=None, text=True, input=None):
    """RR57-78: the runner-wide bounded subprocess — start_new_session
    + killpg on expiry. subprocess.run CANNOT recover from a timeout
    whose grandchildren hold the captured pipes (its internal
    communicate() blocks after killing the direct child: a candidate
    build.rs spawning a sleeper parked the engine past every ceiling,
    defeating the stdin wall and the hard ceilings alike). The child
    leads its own session; on expiry the WHOLE GROUP dies before the
    pipes are read. Returns the CompletedProcess and a flag that is True
    when the run was killed at its ceiling; a caller reads the flag and
    refuses on it, since the killed run's output is no verdict. The
    caller's FileNotFoundError/UnicodeError handling is unchanged."""
    import signal
    proc = subprocess.Popen(
        argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=text, start_new_session=True, cwd=cwd,
        stdin=subprocess.PIPE if input is not None else stdin,
        env=env)
    try:
        out, err = proc.communicate(timeout=timeout, input=input)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except Exception:  # noqa: BLE001 — the group may be gone
            proc.kill()
        try:
            out, err = proc.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            out = "" if text else b""
            err = "" if text else b""
        return subprocess.CompletedProcess(
            argv, proc.returncode, stdout=out, stderr=err), True
    return subprocess.CompletedProcess(
        argv, proc.returncode, stdout=out, stderr=err), False
