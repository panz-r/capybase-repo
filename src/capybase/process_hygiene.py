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
import selectors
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


#: R34-F1: per-stream capture ceiling for the capped reader (bytes).
_CAPTURE_CAP_BYTES = 64 * 1024 * 1024
#: the head the capped reader appends when it discarded overflow — ONE
#: spelling, shared by the text and bytes renders and by any caller
#: that must refuse a cut stream instead of parsing it as whole.
_TRUNCATION_MARKER = "[... capture truncated, "


def capped_communicate(proc, cmd, timeout, deadline, *, text=True,
                       input=None):
    """R34-F1/F1b (R35-shared): byte-level, capture-capped, deadline-
    correct read of BOTH pipes — the ONE reader (moved beside the
    bounded runner it serves; verification.capped_communicate and the
    test-runner seats delegate here).

    R34-F1: BOUNDED CAPTURE. communicate() buffers a child's
    output without limit; a runaway child that streams a firehose
    (php-0102's configure re-exec loop spewed GBs at ~1.4GB/s —
    the harness OOM'd at 22-26GB twice, taking the desktop
    session's processes with it) kills the HOST before any
    timeout can engage. Cap each stream at _CAPTURE_CAP_BYTES
    (far above any legitimate build's diagnostics; downstream
    consumers bound their tails at 300 chars and parse the HEAD),
    then keep reading and DISCARDING so the child never blocks
    and the existing timeout/killpg contract alone decides when
    a runaway dies. The marker names the truncation for the
    census. R34-F1b: the read is BYTE-LEVEL os.read — a
    TEXT-mode read(N) blocks until N characters arrive, so a
    slow-TRICKLE child (php's configure re-exec loop emits slowly)
    parked the reader inside read() past every deadline and the
    walls never fired (the php-0102 certificates' 2287s walls);
    os.read after select-readable returns PARTIAL data
    immediately and the deadline is re-checked every chunk.

    ``text`` names the caller's Popen mode: str returns decode
    replace (never a raw-byte strict-decode crash), bytes returns
    pass through undecoded. ``input`` rides the read the way the
    stdlib's own communicate feeds stdin — writable-selected,
    chunked os.write — so a large stdin can never deadlock a
    child that fills its pipes without reading. A child that
    exits before reading its input ends the feed the way
    communicate ends it: the broken pipe closes the writer and
    the read runs on to the child's end of output, so the caller
    sees the child's own exit code."""
    # read by name, once: a process object with no stream attributes at
    # all (the test runner's fake, which answers the library's own
    # read) has neither, and must reach the fallback below
    _stdout = getattr(proc, "stdout", None)
    _stderr = getattr(proc, "stderr", None)
    pipes = []
    for _stream in (_stdout, _stderr):
        try:
            _stream.fileno()
        except (AttributeError, ValueError, OSError):
            continue        # no stream, or a non-pipe slot (DEVNULL)
        pipes.append(_stream)
    if not pipes:
        # non-pipe procs (the runner tests' fakes): the legacy
        # bounded-timeout communicate path. ONE real pipe is enough to
        # take the capped loop — a DEVNULL stdout demoted a child whose
        # stderr was a pipe to the library's unbounded read.
        _remaining = (None if deadline is None
                      else deadline - time.monotonic())
        if _remaining is not None and _remaining <= 0:
            raise subprocess.TimeoutExpired(cmd, timeout)
        if input is not None:
            out, err = proc.communicate(
                timeout=_remaining if _remaining is not None else None,
                input=input)
        else:
            out, err = proc.communicate(
                timeout=_remaining if _remaining is not None else None)
        _empty = "" if text else b""
        return out or _empty, err or _empty
    bufs = {_stdout: [], _stderr: []}
    trunc = {_stdout: 0, _stderr: 0}
    feed = input
    if isinstance(feed, str):
        feed = feed.encode("utf-8")
    feed_pos = 0

    def _close_stdin():
        # the feed is done (or the wall fires mid-feed): close the
        # writer so the kill leaves no parent-held fd behind — through
        # the wrapper (flush-then-close), never a raw os.close, or the
        # buffered writer's GC flush trips on the dead fd
        nonlocal feed_pos
        if proc.stdin is not None:
            try:
                proc.stdin.close()
            except OSError:
                pass
            proc.stdin = None
        feed_pos = len(feed or b"")

    def _render(stream):
        out_b = b"".join(bufs.get(stream) or [])
        t = trunc.get(stream, 0)
        if text:
            out_s = out_b.decode("utf-8", errors="replace")
            if t:
                out_s += (f"\n{_TRUNCATION_MARKER}"
                          f"{t} bytes discarded ...]\n")
            return out_s
        if t:
            out_b += (f"\n{_TRUNCATION_MARKER}"
                      f"{t} bytes discarded ...]\n").encode()
        return out_b

    drained_total = [0]
    # The with-statement closes the selector on every way out (the wall's
    # raise included). A selector holds a descriptor, and an unclosed one
    # is released only by the cycle collector: a loop of bounded calls that
    # allocates little between two collections held one descriptor per call
    # open at once.
    with selectors.DefaultSelector() as sel:
        for _stream in pipes:
            sel.register(_stream, selectors.EVENT_READ)
        stdin_key = None
        if feed is not None:
            try:
                proc.stdin.fileno()
                stdin_key = sel.register(proc.stdin, selectors.EVENT_WRITE)
            except (AttributeError, ValueError, OSError):
                stdin_key = None
        open_streams = len(pipes)
        while open_streams:
            remaining = (None if deadline is None
                         else deadline - time.monotonic())
            if remaining is not None and remaining <= 0:
                if stdin_key is not None:
                    _close_stdin()
                # RR28-21: subprocess.run's contract attaches the output
                # captured SO FAR — the accumulated head (up to the cap,
                # with the same truncation-marker rendering the return
                # path uses), never a bare raise that drops the buffers
                # on the floor (every wall-killed prepare lost the
                # configure output that explains the wall).
                raise subprocess.TimeoutExpired(
                    cmd, timeout, output=_render(_stdout),
                    stderr=_render(_stderr))
            for key, _mask in sel.select(
                    timeout=max(0.05, remaining)
                    if remaining is not None else None):
                stream = key.fileobj
                if stream is proc.stdin:
                    # the stdin feed: chunked writes, only while the
                    # pipe takes them (select-writable), then EOF
                    chunk = feed[feed_pos:feed_pos + 32768]
                    if chunk:
                        try:
                            feed_pos += os.write(stream.fileno(), chunk)
                        except BrokenPipeError:
                            # the reader is gone: a child may exit
                            # before it has read its input (git refuses
                            # at startup — a stale index.lock, a
                            # non-repository cwd — and reads nothing).
                            # The stdlib's communicate, which this feed
                            # replaced, swallows the same raise while
                            # feeding; without that arm the exception
                            # left the runner past the kill leg, with
                            # no drain, and the seat never saw the
                            # child's exit code. Close the input and
                            # keep reading to the child's end of
                            # output: the seat sees the exit code and
                            # answers with its designed decline.
                            sel.unregister(stream)
                            _close_stdin()
                            stdin_key = None
                            continue
                    if feed_pos >= len(feed):
                        sel.unregister(stream)
                        _close_stdin()
                        stdin_key = None
                    continue
                # R35b: 1MB reads (16x fewer transient objects) — the 64KB
                # churn over minutes of GB/s firehose grew glibc arenas the
                # allocator never returns (the post-R35 certificate still
                # hit the 16G cap WITH bounded capture); and every 256MB
                # drained, malloc_trim(0) hands freed arenas back to the OS.
                chunk = os.read(stream.fileno(), 1 << 20)
                if not chunk:
                    sel.unregister(stream)
                    open_streams -= 1
                    continue
                drained_total[0] += len(chunk)
                if drained_total[0] >= (256 << 20):
                    drained_total[0] = 0
                    try:
                        import ctypes
                        ctypes.CDLL("libc.so.6").malloc_trim(0)
                    except Exception:  # noqa: BLE001 — advisory
                        pass
                kept = sum(len(b) for b in bufs[stream])
                if kept < _CAPTURE_CAP_BYTES:
                    bufs[stream].append(
                        chunk[:_CAPTURE_CAP_BYTES - kept])
                    trunc[stream] += max(
                        0, len(chunk) - (_CAPTURE_CAP_BYTES - kept))
                else:
                    trunc[stream] += len(chunk)
    if stdin_key is not None:
        _close_stdin()
    return _render(_stdout), _render(_stderr)


def _run_bounded(argv, *, timeout, cwd, stdin=subprocess.DEVNULL,
                 env=None, text=True, input=None,
                 stdout=subprocess.PIPE):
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
    caller's FileNotFoundError/UnicodeError handling is unchanged.

    The capture rides capped_communicate (this module — the reader
    _run_shell_tree reads): each stream is held at _CAPTURE_CAP_BYTES
    and the overflow DISCARDED, so a firehose child cannot grow the
    parent past the cap while the wall runs. ``stdout`` passes
    through: under a DEVNULL stdout the reader caps the stderr pipe
    alone (a stream that is not a pipe is not registered)."""
    proc = subprocess.Popen(
        argv, stdout=stdout, stderr=subprocess.PIPE,
        text=text, start_new_session=True, cwd=cwd,
        stdin=subprocess.PIPE if input is not None else stdin,
        env=env)
    deadline = None if timeout is None else time.monotonic() + timeout
    try:
        out, err = capped_communicate(
            proc, argv, timeout, deadline, text=text, input=input)
        try:
            proc.wait(timeout=(None if deadline is None
                               else deadline - time.monotonic()))
        except subprocess.TimeoutExpired as _wait_exc:
            # the pipes closed but the process lingers (a child that
            # sheds its output and keeps running): the wall still
            # fires, with the captured head riding the raise
            _wait_exc.stdout = out
            _wait_exc.stderr = err
            raise
    except subprocess.TimeoutExpired as exc:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except Exception:  # noqa: BLE001 — the group may be gone
            proc.kill()
        # RR28-21: the pre-kill HEAD (attached at the raise) and the
        # post-kill drain are the same pipes in temporal order —
        # append, never replace; and a drain that itself times out
        # keeps the head (the old code nulled both).
        _head_out, _head_err = exc.stdout, exc.stderr
        _empty = "" if text else b""
        try:
            _d_out, _d_err = capped_communicate(
                proc, argv, timeout, time.monotonic() + 10, text=text)
            out = (_head_out or _empty) + (_d_out or _empty)
            err = (_head_err or _empty) + (_d_err or _empty)
        except subprocess.TimeoutExpired:
            out = _head_out if _head_out is not None else _empty
            err = _head_err if _head_err is not None else _empty
        proc.wait()
        return subprocess.CompletedProcess(
            argv, proc.returncode, stdout=out, stderr=err), True
    return subprocess.CompletedProcess(
        argv, proc.returncode, stdout=out, stderr=err), False
