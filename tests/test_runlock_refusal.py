"""s27-86: a LIVE run lock must produce a clean `capybase: error:`
refusal — the s27-86 catch guarded the run_lock_guard constructor
(cannot raise) instead of __enter__, and the refusal escaped as a raw
traceback (stillborn fix #9 in the series).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from capybase.runlock import _acquire_lock_file


def test_live_lock_refusal_is_clean(tmp_path: Path, monkeypatch,
                                    real_profile_loader):
    repo = tmp_path / "r"
    repo.mkdir()
    subprocess.run(["git", "-C", str(repo), "init", "-q", "-b", "main"],
                   capture_output=True)
    # forge a lock naming THIS live process with THIS repo:
    # live_lock() must classify it as live.
    from capybase.runlock import live_lock
    assert _acquire_lock_file(repo) is True
    record = live_lock(repo)
    assert record is not None, "fixture lock must classify as live"
    assert record["pid"] == os.getpid()

    import io
    # The calibration gate resolves the provider + profile BEFORE the lock —
    # the twelfth-pass reviewer verified both pre-lock gates fire first.
    # A minimal valid provider + profile pair satisfies them.
    prov_dir = tmp_path / "xdg-config" / "capybase" / "providers"
    prov_dir.mkdir(parents=True, exist_ok=True)
    (prov_dir / "ci-lock-probe.json").write_text(json.dumps({
        "name": "ci-lock-probe", "model": "chat",
        "base_url": "http://127.0.0.1:9/v1", "api_key": "sk-test",
        "profile": "test",
    }))
    (tmp_path / "xdg-config" / "capybase" / "model_profile.test.json").write_text(
        json.dumps({
            "model": "chat",
            "max_tokens": 8192,
            "prompt": {"output_layout": "json_v6"},
        }))

    from capybase.cli import main
    err = io.StringIO()
    import contextlib
    err_cap = contextlib.redirect_stderr(err)
    with err_cap:
        rc = main(["--repo", str(repo), "--provider", "ci-lock-probe",
                   "rebase", "main"])
    assert rc == 2
    assert "another capybase run is live" in err.getvalue(), (
        err.getvalue())


def test_rr16_53_reentrancy_and_atomic_write(tmp_path: Path):
    """RR16-53: two diseases in the guard. (1) SELF-REFUSAL: a nested
    run_lock_guard in the same process met its OWN lock and raised
    'another capybase run is live (pid <own pid>)' AT ITSELF — and
    its __exit__ then DELETED the outer run's liveness beacon
    mid-run. (2) TOCTOU: write_lock's direct write_text truncates
    and fills non-atomically; a concurrent live_lock reader catching
    the partial JSON read NO live run and both processes entered the
    same worktree. Re-entrancy is PROVEN by the held-depth table
    (this process actually holds the guard), not pid equality — a
    forged own-pid lock with nothing held still refuses (the
    refusal fixture above is exactly that shape)."""
    from capybase.runlock import live_lock, run_lock_guard

    # the nested victim: enters freely, and the OUTER lock survives
    # the nested exit (pre-fix: RuntimeError at the inner __enter__)
    with run_lock_guard(tmp_path):
        with run_lock_guard(tmp_path):
            pass
        record = live_lock(tmp_path)
        assert record is not None, (
            "the nested exit stripped the outer run's lock")
        assert record["pid"] == os.getpid()
    assert live_lock(tmp_path) is None

    # the write is atomic: no .tmp sibling survives a clean write,
    # and the lock content is complete JSON
    import json
    from capybase.runlock import lock_path
    with run_lock_guard(tmp_path):
        pass
    tmp_siblings = list(
        lock_path(tmp_path).parent.glob("*.tmp.*"))
    assert not tmp_siblings, tmp_siblings
    record = json.loads(lock_path(tmp_path).read_text(encoding="utf-8")) \
        if lock_path(tmp_path).exists() else None
    assert record is None  # cleared by the guard — the atomic form
    # left no partial artifacts behind


def test_rr18_45_stale_no_proc_lock_reads_dead(tmp_path):
    """RR18-45 (fails pre-fix): without /proc, write_lock records
    start_time null and live_lock degraded to a bare pid-alive
    test — a crashed run whose pid was recycled by ANY daemon
    (probe pre-fix: pid 1, init itself) held the repo forever
    ('another capybase run is live... Refusing to start'). The
    bound: a null-start lock older than the staleness window is
    DEAD; a fresh one still holds."""
    import json
    import time

    from capybase.runlock import live_lock, lock_path

    (tmp_path / ".rebase-agent").mkdir(parents=True)
    rec = {"pid": 1, "start_time": None,
           "created_at": time.time() - 90000,
           "repo": str(tmp_path.resolve())}
    lock_path(tmp_path).write_text(json.dumps(rec))
    assert live_lock(tmp_path) is None          # stale → dead
    rec["created_at"] = time.time()
    lock_path(tmp_path).write_text(json.dumps(rec))
    assert live_lock(tmp_path) is not None      # fresh → holds
    # a legacy lock without created_at — pin leg EVOLVED by RR23-04:
    # this shape pinned the bare pid test as "no regression", but an
    # unprovable timestamp cannot bound the refusal, and a recycled
    # pid then certified a DEAD run forever (the permanent CI
    # deadlock — the report's exact finding). The honest verdict for
    # an unprovable lock is DEAD.
    del rec["created_at"]
    lock_path(tmp_path).write_text(json.dumps(rec))
    assert live_lock(tmp_path) is None


def test_rr20_11_acquisition_is_atomic_under_the_race(tmp_path):
    """RR20-11 (fails pre-fix: the second entrant CLOBBERS — no
    raise, both 'hold' the exclusive guard): the check-then-write
    window between live_lock() and write_lock() let two simultaneous
    entrants both pass. The interleaving is simulated faithfully:
    the pre-check sees nothing, but by acquisition time a live lock
    exists (the other process won). os.link create-or-fail refuses;
    __enter__ raises the standard refusal. The blueprint's re-check
    was rejected — a check-then-write is still a check-then-write."""
    from capybase.runlock import _acquire_lock_file, live_lock, \
        run_lock_guard

    repo = tmp_path / "race"
    repo.mkdir()
    assert _acquire_lock_file(repo) is True  # the OTHER process's live lock
    assert live_lock(repo) is not None

    real_live = live_lock
    calls = {"n": 0}

    def _racy_live(r):
        calls["n"] += 1
        if calls["n"] == 1:          # __enter__'s pre-check: too early
            return None
        return real_live(r)          # acquire-time: the winner exists
    import capybase.runlock as mod
    orig = mod.live_lock
    mod.live_lock = _racy_live
    try:
        guard = run_lock_guard(repo)
        try:
            guard.__enter__()
            raise AssertionError("the race must refuse, not clobber")
        except RuntimeError as exc:
            assert "another capybase run is live" in str(exc)
    finally:
        mod.live_lock = orig
    # the direct primitive refuses too (the loser's view)
    assert _acquire_lock_file(repo) is False


def test_rr20_11_stale_lock_is_evicted_and_taken(tmp_path):
    """The stale-recovery contract survives the atomic acquire: a
    lock naming a DEAD process must not block the next run — evicted
    and taken in one pass."""
    import json
    import os
    from capybase.runlock import _acquire_lock_file, lock_path, \
        run_lock_guard
    repo = tmp_path / "stale"
    repo.mkdir()
    p = lock_path(repo)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"pid": 999999999, "start_time": "?",
                             "created_at": 0, "repo": str(repo)}),
                 encoding="utf-8")
    with run_lock_guard(repo):
        data = json.loads(p.read_text(encoding="utf-8"))
        assert data["pid"] == os.getpid()   # OUR lock replaced the stale
    assert not p.exists()                    # outermost exit cleared


def test_rr23_03_refused_create_never_grants_the_lock(tmp_path):
    """RR23-03 (CRITICAL; fails pre-fix — the ENOTSUP link escaped to
    the best-effort `return True`, granting the lock with NO file on
    disk, both concurrent runs holding the 'exclusive' guard): the
    tmp+os.link protocol assumed link support; NFS/FAT32/9p/virtiofs
    container mounts refuse it. O_CREAT|O_EXCL is the create-or-fail
    primitive everywhere, and a create refused for a NON-existence
    reason (EPERM/ENOTSUP/EROFS) DECLINES — never claims a lock that
    is not on disk. The blueprint's write+replace fallback was
    REJECTED: replace() overwrites, the RR20-11 TOCTOU clobber."""
    import errno
    import os
    from unittest.mock import patch

    import capybase.runlock as RL
    real_open = os.open

    def refusing_open(path, flags, *a, **k):
        if flags & os.O_EXCL:
            raise OSError(errno.EPERM, "Operation not permitted")
        return real_open(path, flags, *a, **k)

    with patch.object(os, "open", refusing_open):
        assert RL._acquire_lock_file(tmp_path) is False
    # normal acquisition creates the file; a live second entrant loses
    assert RL._acquire_lock_file(tmp_path) is True
    assert RL.lock_path(tmp_path).exists()
    assert RL._acquire_lock_file(tmp_path) is False  # same-pid = live


def test_rr23_04_unprovable_timestamp_reads_dead(tmp_path):
    """RR23-04 (fails pre-fix — the corrupt lock read LIVE forever):
    on no-/proc systems the staleness window is the only bound on a
    recycled pid, and a missing/non-numeric created_at silently
    SKIPPED the bound — an unprovable lock certified alive, deadlocking
    every future run until a human deleted run.lock (the report's CI
    scenario). An unprovable timestamp now reads DEAD."""
    import json
    import os

    from capybase.runlock import live_lock, lock_path
    (tmp_path / ".rebase-agent").mkdir(parents=True)
    for bad in (None, "yesterday", 123, {"t": 1}):
        rec = {"pid": os.getpid(), "start_time": None,
               "created_at": bad, "repo": str(tmp_path.resolve())}
        lock_path(tmp_path).write_text(json.dumps(rec))
        assert live_lock(tmp_path) is None, bad
