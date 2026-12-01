"""Tests for disk-backed scratch placement and owned-worktree cleanup rosters."""
from __future__ import annotations

import subprocess
from pathlib import Path

from capybase.cleanup import OWNED_ADMIN_PREFIXES, _under_capybase_root
from capybase.lookahead import _Scratch
from capybase.process_hygiene import scratch_dir, worktree_root
from capybase.worktree_content import worktree_content_sha


def test_scratch_dir_uses_session_root_or_worktree_root(tmp_path, monkeypatch):
    wt_root = tmp_path / "wt-root"
    sess_root = tmp_path / "sess-root"
    monkeypatch.setenv("CAPYBASE_WORKTREE_DIR", str(wt_root))

    assert scratch_dir() == str(wt_root)
    assert wt_root.is_dir()
    assert scratch_dir(sess_root) == str(sess_root)
    assert sess_root.is_dir()


def test_owned_admin_prefixes_and_placement_cover_causal_and_lookahead(
    tmp_path, monkeypatch
):
    assert "capybase-causal-" in OWNED_ADMIN_PREFIXES
    assert "capybase-lookahead-" in OWNED_ADMIN_PREFIXES

    wt_root = tmp_path / "wt-root"
    wt_root.mkdir()
    monkeypatch.setenv("CAPYBASE_WORKTREE_DIR", str(wt_root))
    assert worktree_root() == str(wt_root)

    main = tmp_path / "repo"
    main.mkdir()
    child = wt_root / "capybase-causal-abc123"
    child.mkdir()
    nested = wt_root / "nested" / "capybase-causal-user"
    nested.mkdir(parents=True)

    assert _under_capybase_root(str(child), main, main) is True
    assert _under_capybase_root(str(nested), main, main) is False


def test_lookahead_scratch_and_worktree_content_stay_under_scratch_root(
    tmp_path, monkeypatch
):
    wt_root = tmp_path / "scratch-root"
    monkeypatch.setenv("CAPYBASE_WORKTREE_DIR", str(wt_root))

    repo = tmp_path / "repo"
    repo.mkdir()
    for cmd in (
        ["init", "-q", "-b", "main"],
        ["config", "user.email", "t@t"],
        ["config", "user.name", "t"],
    ):
        subprocess.run(["git", "-C", str(repo), *cmd], check=True)
    (repo / "a.txt").write_text("hello\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "a.txt"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-qm", "init"], check=True)

    sc = _Scratch(repo)
    try:
        assert Path(sc.path).parent.resolve() == wt_root.resolve()
    finally:
        sc.close()

    seen_dirs = []
    import tempfile as _tf
    real_mkstemp = _tf.mkstemp

    def spy_mkstemp(*a, **kw):
        seen_dirs.append(kw.get("dir"))
        return real_mkstemp(*a, **kw)

    monkeypatch.setattr(_tf, "mkstemp", spy_mkstemp)
    sha = worktree_content_sha(repo)
    assert sha is not None
    assert seen_dirs == [str(wt_root)]
