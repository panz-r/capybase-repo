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

import pytest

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


def test_a_wall_killed_command_keeps_the_head_it_printed(tmp_path):
    """The text runner's own form on expiry: returncode -1, the captured
    head in stdout, "git command timed out" over the captured stderr.
    The bytes runner dropped the head — what a command printed before
    the wall killed it is the only account of what it was doing."""
    repo = tmp_path / "r"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    alias = ("!sh -c 'echo captured-head; echo half-written >&2; "
             "exec sleep 30'")
    r = run_git_bytes(str(repo), "-c", f"alias.probe={alias}", "probe",
                      timeout=1)
    assert r.returncode == -1
    assert r.stdout == b"captured-head\n"
    # _run's own form: the stderr tail is stripped, the head is as printed
    assert r.stderr == b"git command timed out\nhalf-written"


def test_a_substituted_runner_s_timeout_keeps_the_head_too(tmp_path, monkeypatch):
    """The plain call's arm, when a test substitutes the runner: the
    exception carries the head the same way."""
    import capybase.git_backend as gb

    def stalled(cmd, *a, **k):
        raise subprocess.TimeoutExpired(
            cmd, k.get("timeout") or 1, output=b"head", stderr=b"tail")

    monkeypatch.setattr(gb.subprocess, "run", stalled)
    r = gb.run_git_bytes(str(tmp_path), "status", timeout=3)
    assert (r.returncode, r.stdout, r.stderr) == (
        -1, b"head", b"git command timed out\ntail")


def test_a_healthy_command_is_unchanged(tmp_path):
    repo = tmp_path / "r"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    r = run_git_bytes(str(repo), "rev-parse", "--git-dir", timeout=20)
    assert r.returncode == 0
    assert r.stdout.strip() == b".git"


_WHO = ("-c", "user.name=test", "-c", "user.email=test@example.invalid")


def test_a_cut_stream_is_refused_as_the_text_runner_refuses_it(tmp_path,
                                                               monkeypatch):
    """The capped reader holds each stream at the capture cap and appends
    its truncation marker while the command's exit code stays 0. The text
    runner refuses that shape — a cut patch must not parse as whole. The
    byte runner handed it back as a success: every equality a truncated
    side entered failed silently, and at the sibling-resolution seat the
    bytes went into the index as a resolution. The cap is lowered for the
    test; the reader, the runner and the blob reader are the real ones."""
    import capybase.process_hygiene as hygiene
    from capybase.materialization import read_blob

    monkeypatch.setattr(hygiene, "_CAPTURE_CAP_BYTES", 4096)
    repo = tmp_path / "r"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    small = "int a;\n"
    big = "".join(f"int b{i};\n" for i in range(600))       # past the cap
    #: a short stream whose text spells the marker is not a cut one
    spelled = "/* [... capture truncated, 99 bytes dropped] */\n"
    for name, text in (("small.c", small), ("big.c", big), ("spelled.c", spelled)):
        (repo / name).write_text(text)
    git(repo, "add", "-A")
    git(repo, *_WHO, "commit", "-q", "-m", "three blobs")

    r = run_git_bytes(str(repo), "cat-file", "blob", "HEAD:big.c", timeout=20)
    assert r.returncode != 0, (r.returncode, len(r.stdout))
    assert r.stdout == b""
    assert b"capture cap" in r.stderr
    assert read_blob(str(repo), "HEAD", "big.c") is None
    assert read_blob(str(repo), "HEAD", "small.c") == small.encode()
    assert read_blob(str(repo), "HEAD", "spelled.c") == spelled.encode()


def test_the_result_returning_git_runner_refuses_a_cut_stream_too(tmp_path,
                                                                  monkeypatch):
    """`GitBackend._run` answers with a result rather than raising. A
    stream the capped reader cut must come back not ok and name the
    cap, and a checked call must refuse, as the two byte runners do;
    its bounded arm answered ok with the cut head. A short stream that
    merely spells the marker still succeeds. The cap is lowered for the
    test; the reader and the runner are the real ones."""
    import capybase.process_hygiene as hygiene
    from capybase.git_backend import GitBackend, GitError

    monkeypatch.setattr(hygiene, "_CAPTURE_CAP_BYTES", 4096)
    repo = tmp_path / "r"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    big = "".join(f"line {i}\n" for i in range(600))            # past the cap
    spelled = "/* [... capture truncated, 99 bytes dropped] */\n"
    for name, text in (("big.txt", big), ("spelled.txt", spelled)):
        (repo / name).write_text(text)
    git(repo, "add", "-A")
    git(repo, *_WHO, "commit", "-q", "-m", "two blobs")
    gb = GitBackend(repo)

    cut = gb._run(["show", "HEAD:big.txt"])
    assert cut.ok is False, len(cut.stdout)
    assert "capture cap" in cut.stderr
    with pytest.raises(GitError, match="capture cap"):
        gb._run(["show", "HEAD:big.txt"], check=True)
    # the checked door that returns the stdout must not return the head
    with pytest.raises(GitError, match="capture cap"):
        gb._run_ok(["show", "HEAD:big.txt"])

    fine = gb._run(["show", "HEAD:spelled.txt"])
    assert fine.ok is True and fine.stdout == spelled
