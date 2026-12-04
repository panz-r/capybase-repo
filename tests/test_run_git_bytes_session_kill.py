"""The bytes git runner kills the whole process group when its wall expires.

run_git_bytes ran a bare subprocess.run. A timeout there kills the direct
child only, so a git command that left a grandchild behind (a hook's
helper, a credential askpass) outlived the wall. The child now leads its
own session and the wall kills the group, as GitBackend._run already did.
"""

from __future__ import annotations

import os
import subprocess
import time

from capybase.git_backend import run_git_bytes

from tests.conftest import git


#: The states of a process that has exited: a zombie awaiting its reap,
#: and the dead state between its exit and its release. Neither can run.
_EXITED = "ZX"


def _state(pid: int) -> str:
    """``gone`` without a proc entry, ``dead`` for a process that has
    exited, else the live state letter.

    Gone has two shapes: a pid with no entry refuses the open (ENOENT),
    and a process its reaper takes between the open and the read refuses
    the read (ESRCH). A sleeper the wall has just killed is reaped
    within the helper's own open-to-read gap. Dead is read at the exit,
    not at the reap: a zombie lingers for as long as its parent withholds
    the reap, and is as dead the whole time."""
    try:
        with open(f"/proc/{pid}/stat") as fh:
            stat = fh.read()
    except (FileNotFoundError, ProcessLookupError):
        return "gone"
    letter = stat[stat.rindex(")") + 2]
    return "dead" if letter in _EXITED else letter


def _in_session(sid: int) -> list[tuple[int, str]]:
    """Live (pid, state) pairs of the processes in session ``sid``: one
    that has exited is not live."""
    out = []
    for name in os.listdir("/proc"):
        if not name.isdigit():
            continue
        try:
            with open(f"/proc/{name}/stat") as fh:
                fields = fh.read().rpartition(")")[2].split()
        except (OSError, ValueError):
            continue
        # after the comm: state ppid pgrp session ...
        if (len(fields) > 3 and int(fields[3]) == sid
                and fields[0] not in _EXITED):
            out.append((int(name), fields[0]))
    return sorted(out)


def _wait_dead(pid: int, seconds: float = 10.0) -> str:
    deadline = time.monotonic() + seconds
    while _state(pid) not in ("gone", "dead") and time.monotonic() < deadline:
        time.sleep(0.1)
    return _state(pid)


def test_the_wall_kills_the_whole_group_the_git_command_started(tmp_path):
    """A git alias runs a shell that starts a sleeper in the background and
    then sleeps itself. The wall expires, and nothing of the command
    survives: not the sleeper, which a kill of the direct child alone
    never reached."""
    repo = tmp_path / "r"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    git_pid, bg_pid = tmp_path / "git.pid", tmp_path / "bg.pid"
    alias = (f"!sh -c 'sleep 30 & echo $! > {bg_pid}; "
             f"echo $PPID > {git_pid}; exec sleep 30'")
    started = time.monotonic()
    r = run_git_bytes(str(repo), "-c", f"alias.probe={alias}", "probe",
                      timeout=1)
    assert time.monotonic() - started < 20
    assert (r.returncode, r.stdout, r.stderr) == (
        -1, b"", b"git command timed out")
    try:
        assert _wait_dead(int(bg_pid.read_text())) in ("gone", "dead"), (
            "the background sleeper outlived the wall")
        # every other process of the command is gone with it
        assert _in_session(int(git_pid.read_text())) == []
    finally:
        # a failed run must not leave the sleeper behind for 30 seconds
        try:
            os.kill(int(bg_pid.read_text()), 9)
        except (OSError, ValueError):
            pass


def test_a_substituted_runner_still_receives_the_call(tmp_path, monkeypatch):
    """GitBackend._run's own guard: a substituted subprocess.run keeps the
    plain call. That is what the suite's stalled-git fakes intercept."""
    import capybase.git_backend as gb

    seen: list = []

    def stalled(cmd, *a, **k):
        seen.append((cmd, k))
        raise subprocess.TimeoutExpired(cmd, k.get("timeout") or 1)

    monkeypatch.setattr(gb.subprocess, "run", stalled)
    r = gb.run_git_bytes(str(tmp_path), "status", timeout=3)
    assert (r.returncode, r.stderr) == (-1, b"git command timed out")
    (cmd, kw), = seen
    assert cmd == ["git", "-C", str(tmp_path), "status"]
    assert kw["timeout"] == 3 and kw["stdin"] == subprocess.DEVNULL


def test_a_healthy_command_is_unchanged(tmp_path):
    repo = tmp_path / "r"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    r = run_git_bytes(str(repo), "rev-parse", "--git-dir", timeout=20)
    assert r.returncode == 0
    assert r.stdout.strip() == b".git"
