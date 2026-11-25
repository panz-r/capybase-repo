"""The harness's cargo cache does not live where unread files are deleted
(2026-11-25).

/var/tmp carries systemd's ``q /var/tmp 1777 root root 30d`` rule: every file
there that was not accessed for 30 days is deleted, one at a time. The
harness's cargo registry cache lived there. Cargo marks an extracted crate
with ``.cargo-ok`` and trusts it afterwards, so a crate whose library source
the cleaner had removed failed every build that needed it, before the build
started. On this machine the cleaner had removed files from 626 extracted
crates and left 655 without a source.

The cache is not scratch: it now lives under the user's cache directory.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def _load(name: str, rel: str):
    spec = importlib.util.spec_from_file_location(name, REPO / rel)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


_M = _load("live_eval_realworld_cargo_cache", "scripts/live_eval_realworld.py")


def test_the_cache_lives_under_the_users_cache_directory(monkeypatch, tmp_path):
    monkeypatch.delenv("XDG_CACHE_HOME", raising=False)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    assert _M.cargo_cache_home() == tmp_path / ".cache" / "capybase-cargo-cache"
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "xdg"))
    assert _M.cargo_cache_home() == tmp_path / "xdg" / "capybase-cargo-cache"


def test_an_explicit_cache_home_is_the_users_choice(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "xdg"))
    assert _M.cargo_cache_home() == tmp_path / "xdg" / "capybase-cargo-cache"


def test_the_default_cache_is_under_no_pruned_root(monkeypatch, tmp_path):
    """Nothing under /var/tmp or /tmp survives unread for a month."""
    monkeypatch.delenv("XDG_CACHE_HOME", raising=False)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    parts = _M.cargo_cache_home().parts
    assert "/var/tmp" not in parts and "/tmp" not in parts
    assert ".cache" in parts


def test_the_trial_program_uses_it_when_cargo_home_names_none():
    source = (REPO / "scripts" / "live_eval_realworld.py").read_text(
        encoding="utf-8")
    assert 'os.environ.setdefault("CARGO_HOME", str(cargo_cache_home()))' \
        in source
    assert "/var/tmp/capybase-cargo-cache" not in source
