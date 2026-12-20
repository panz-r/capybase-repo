"""A torn lock file bounds its refusal.

A writer killed between the exclusive create and the buffered write
leaves a non-empty file that does not parse. The young one is a
possible mid-write winner and is never evicted (the recorded mid-write
law); one older than the module's staleness bound is a dead run's
leftover and is evicted like every other provably stale lock.
"""

from __future__ import annotations

import os
import time

from capybase import runlock
from capybase.runlock import _acquire_lock_file, lock_path


def _torn_lock(repo, age):
    p = lock_path(repo)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text('{"pid": not-json-yet', encoding="utf-8")
    old = time.time() - age
    os.utime(p, (old, old))
    return p


def test_a_young_torn_lock_is_never_evicted(tmp_path):
    p = _torn_lock(tmp_path, age=6.0)
    assert _acquire_lock_file(tmp_path) is False
    assert p.read_text(encoding="utf-8").startswith('{"pid"')


def test_a_torn_lock_past_the_staleness_bound_is_evicted(tmp_path):
    p = _torn_lock(tmp_path, age=runlock._STALE_NO_PROC_LOCK_SECONDS + 60)
    assert _acquire_lock_file(tmp_path) is True
    assert runlock.live_lock(tmp_path) is not None


def test_a_torn_lock_below_the_bound_still_refuses(tmp_path):
    p = _torn_lock(tmp_path, age=runlock._STALE_NO_PROC_LOCK_SECONDS - 3600)
    assert _acquire_lock_file(tmp_path) is False
    assert p.exists()
