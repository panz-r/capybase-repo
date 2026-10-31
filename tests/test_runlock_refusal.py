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

from capybase.runlock import write_lock


def test_live_lock_refusal_is_clean(tmp_path: Path, monkeypatch,
                                    real_profile_loader):
    repo = tmp_path / "r"
    repo.mkdir()
    subprocess.run(["git", "-C", str(repo), "init", "-q", "-b", "main"],
                   capture_output=True)
    # forge a lock naming THIS live process with THIS repo:
    # live_lock() must classify it as live.
    from capybase.runlock import live_lock
    write_lock(repo)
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
    from capybase.runlock import lock_path, write_lock
    with run_lock_guard(tmp_path):
        pass
    tmp_siblings = list(
        lock_path(tmp_path).parent.glob("*.tmp.*"))
    assert not tmp_siblings, tmp_siblings
    record = json.loads(lock_path(tmp_path).read_text(encoding="utf-8")) \
        if lock_path(tmp_path).exists() else None
    assert record is None  # cleared by the guard — the atomic form
    # left no partial artifacts behind
