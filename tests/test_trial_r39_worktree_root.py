"""TRIAL-R39's second catch — the stale-run hygiene never followed the
worktree root's relocation.

The live trial ran with CAPYBASE_WORKTREE_DIR=/var/tmp/m15abc-worktrees
(the documented big-tree relocation lever) and finished with eleven
php-src worktrees (3.0G) from killed Nov 3-4 runs still on disk: both
creation seats honor the env root, but the startup sweep globbed only
/tmp and /var/tmp, and the orphan reaper's deleted-cwd arm matched only
those two prefixes — a killed relocated run leaked its trees forever and
its orphaned compilers escaped the arm built for exactly them.
"""

from __future__ import annotations

import importlib.util
import shutil
import subprocess
import sys
import time
from pathlib import Path

from capybase.process_hygiene import kill_stale_build_processes, worktree_root

_HARNESS = (Path(__file__).resolve().parent.parent / "scripts"
            / "live_eval_realworld.py")


def _harness():
    spec = importlib.util.spec_from_file_location(
        "live_eval_realworld_trial_r39", _HARNESS)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["live_eval_realworld_trial_r39"] = mod
    spec.loader.exec_module(mod)  # type: ignore[union-attr]
    return mod


def test_startup_sweep_covers_the_relocated_worktree_root(
        monkeypatch, tmp_path):
    """The sweep lists capy-rw-* dirs under the env root (the trial's
    eleven survivors' shape) and only the harness's own prefix; an
    empty override reads as unset — tempfile.mkdtemp(dir="") plants the
    worktree in the CALLER'S cwd (the repo root), where no sweep looks."""
    h = _harness()
    stale = tmp_path / "capy-rw-killed1"
    stale.mkdir()
    bystander = tmp_path / "keep-me"
    bystander.mkdir()
    monkeypatch.setenv("CAPYBASE_WORKTREE_DIR", str(tmp_path))
    assert worktree_root() == str(tmp_path)
    found = h._stale_worktree_dirs()
    assert str(stale) in found
    assert str(bystander) not in found
    assert len(found) == len(set(found))
    monkeypatch.setenv("CAPYBASE_WORKTREE_DIR", "/tmp/")
    found_default = h._stale_worktree_dirs()
    assert len(found_default) == len(set(found_default))
    monkeypatch.setenv("CAPYBASE_WORKTREE_DIR", "")
    # RR51-10: the default moved off the tmpfs (the /tmp-is-RAM law)
    assert worktree_root() == "/var/tmp/capy-rw"
    monkeypatch.delenv("CAPYBASE_WORKTREE_DIR")
    assert worktree_root() == "/var/tmp/capy-rw"
    # one spelling: every harness seat reads the root through the helper
    assert 'os.environ.get("CAPYBASE_WORKTREE_DIR"' not in _HARNESS.read_text()


def test_orphan_in_a_relocated_deleted_worktree_is_reaped(
        monkeypatch, tmp_path):
    """The SAME orphan (gcc argv0, cwd a DELETED capy-rw-* worktree)
    survives while its root is unknown and is reaped once the root is
    the configured one — the env root is the causal variable, and the
    arm stays scoped to worktree roots (it never became a reaper of
    every deleted-cwd compiler). RR26-07's law rides along: a shell in
    the same shape is spared."""
    relocated = tmp_path / "relocated"
    root = relocated / "capy-rw-trial-r39-pin"
    root.mkdir(parents=True)
    monkeypatch.delenv("CAPYBASE_WORKTREE_DIR", raising=False)
    shell = subprocess.Popen(
        ["bash", "-c", f"cd {root} && sleep 300"],
        stderr=subprocess.DEVNULL)
    gcc = subprocess.Popen(
        ["bash", "-c", f"cd {root} && exec -a gcc tail -f /dev/null"],
        stderr=subprocess.DEVNULL)
    try:
        time.sleep(0.4)
        shutil.rmtree(root)
        time.sleep(0.3)
        for _ in range(2):
            kill_stale_build_processes()
        assert gcc.poll() is None, (
            "an orphan outside every worktree root was reaped")
        monkeypatch.setenv("CAPYBASE_WORKTREE_DIR", str(relocated))
        deadline = time.monotonic() + 15
        while gcc.poll() is None and time.monotonic() < deadline:
            kill_stale_build_processes()
            time.sleep(0.2)
        gcc_alive = gcc.poll() is None
        shell_alive = shell.poll() is None
        assert shell_alive, "the sweep killed a non-build-tool shell"
        assert not gcc_alive, (
            "the relocated-root orphan survived the deleted-cwd arm")
    finally:
        for p in (shell, gcc):
            if p.poll() is None:
                p.kill()
                p.wait()


def test_startup_reaps_after_the_dir_sweep():
    """Order law: the reaper's orphan signature is a DELETED cwd, and
    the startup dir sweep is what deletes a killed run's trees — a reap
    that runs only BEFORE the sweep spares every orphan still compiling
    inside them until the atexit reap, hours later. main() reaps again
    right after the sweep."""
    body = _HARNESS.read_text().split("def main():", 1)[1]
    sweep_at = body.index("_stale_worktree_dirs()")
    reap_after = body.find("_kill_stale_build_processes()", sweep_at)
    assert reap_after != -1 and reap_after - sweep_at < 800


def test_a_fresh_relocated_root_is_created_not_crashed(monkeypatch, tmp_path):
    """mkdtemp never creates its parent: a FRESH CAPYBASE_WORKTREE_DIR (the
    documented relocation lever) crashed the first case with a
    FileNotFoundError traceback (the TRIAL-R39 forensic-fix verification
    run, EXIT=1 before any case ran). Both creation seats ask
    _worktree_dir, which creates the root on demand."""
    import tempfile

    h = _harness()
    fresh = tmp_path / "never" / "made"
    monkeypatch.setenv("CAPYBASE_WORKTREE_DIR", str(fresh))
    td = tempfile.mkdtemp(prefix="capy-rw-", dir=h._worktree_dir())
    assert Path(td).is_dir() and Path(td).parent == fresh
    src = _HARNESS.read_text()
    # MOVED LAW (RR36-13): THREE creation seats — the two per-case
    # worktrees and the era classifier's tree (the seat 6e5995cf missed)
    assert src.count("dir=_worktree_dir())") == 3
    assert "dir=worktree_root())" not in src


def test_rr36_13_classifier_trees_follow_the_one_root(monkeypatch, tmp_path):
    """RR36-13: the era classifier created its whole-tree scratch under a
    hardcoded /tmp/capy-cl-* — no sweep globbed it, no reaper arm matched
    it, and the classify-only branch exited BEFORE the signal handlers
    existed (a `timeout` kill leaked one tree per kill, permanently; a
    big-tree classify sweep ignored the relocation and hit ENOSPC on the
    tmpfs as false setup_failed rows). One prefix tuple, every seat."""
    import os

    from capybase.process_hygiene import (
        CLASSIFIER_PREFIX, SCRATCH_PREFIXES, WORKTREE_PREFIX)

    h = _harness()
    assert SCRATCH_PREFIXES == (WORKTREE_PREFIX, CLASSIFIER_PREFIX)
    monkeypatch.setenv("CAPYBASE_WORKTREE_DIR", str(tmp_path))
    planted = tmp_path / (CLASSIFIER_PREFIX + "killed")
    planted.mkdir()
    assert str(planted) in h._stale_worktree_dirs()
    src = _HARNESS.read_text()
    seat = src.split("def _classify_case(", 1)[1].split("\ndef ", 1)[0]
    assert "dir=_worktree_dir()" in seat and 'dir="/tmp"' not in seat
    assert "prefix=CLASSIFIER_PREFIX" in seat
    branch = src.split("if args.classify_only:", 1)[1].split("return 0", 1)[0]
    assert "_classify_signal_cleanup" in branch and "SIGTERM" in branch
    hyg = (Path(__file__).resolve().parent.parent / "src" / "capybase"
           / "process_hygiene.py").read_text()
    assert "for p in SCRATCH_PREFIXES" in hyg
    assert "any(p in t for p in SCRATCH_PREFIXES)" in hyg


def test_rr36_13_orphan_in_a_deleted_classifier_tree_is_reaped(
        monkeypatch, tmp_path):
    """The cwd arm covers the classifier prefix: a gcc-argv0 orphan whose
    cwd was a deleted capy-cl-* tree under the configured root is reaped
    (pre-fix: the arm matched <root>/capy-rw- only)."""
    from capybase.process_hygiene import CLASSIFIER_PREFIX

    relocated = tmp_path / "relocated"
    root = relocated / (CLASSIFIER_PREFIX + "pin")
    root.mkdir(parents=True)
    monkeypatch.setenv("CAPYBASE_WORKTREE_DIR", str(relocated))
    gcc = subprocess.Popen(
        ["bash", "-c", f"cd {root} && exec -a gcc tail -f /dev/null"],
        stderr=subprocess.DEVNULL)
    try:
        time.sleep(0.4)
        shutil.rmtree(root)
        time.sleep(0.3)
        deadline = time.monotonic() + 15
        while gcc.poll() is None and time.monotonic() < deadline:
            kill_stale_build_processes()
            time.sleep(0.2)
        assert gcc.poll() is not None, "the classifier-tree orphan survived"
    finally:
        if gcc.poll() is None:
            gcc.kill()
            gcc.wait()
