"""The repository's info/exclude is the user's own file: a take-back
of a rule capybase appended goes down by the artifact-write law.

Two seats rewrite the file to remove one line — the populate loop
taking back the hide rule of a failed extraction, and clean removing
the state directory's rule. Both wrote in place: the open truncates
before a byte lands, so on a failing disk the user's remaining rules
were lost. Both take the bytes twin of the artifact write now.
"""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest


_RULES = b"# the user's own\n/build/\n/ext/lib/\n*.o\n"


def _no_space(monkeypatch) -> None:
    def _full(src, dst):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(os, "replace", _full)


def _landed(monkeypatch) -> list[str]:
    """Every destination the artifact write's replace is headed for."""
    destinations: list[str] = []
    real = os.replace
    monkeypatch.setattr(os, "replace",
                        lambda s, d: (destinations.append(str(d)),
                                      real(s, d))[1])
    return destinations


def test_the_bytes_twin_leaves_the_old_file_whole_when_the_replace_fails(
        tmp_path, monkeypatch):
    from capybase.atomic_io import atomic_write_bytes
    target = tmp_path / "a.bin"
    target.write_bytes(_RULES)
    _no_space(monkeypatch)

    with pytest.raises(OSError, match="No space left"):
        atomic_write_bytes(target, b"new\n")

    assert target.read_bytes() == _RULES
    # the conftest parks the config dir beside it; a tmp of the file's
    # own is what the write has to answer for
    assert [p.name for p in tmp_path.iterdir()
            if p.name.startswith("a.bin")] == ["a.bin"]


def test_the_bytes_twin_carries_the_mode_across_the_replace(tmp_path):
    """A file its owner made private stays private: a fresh inode under
    the default mode would open it."""
    from capybase.atomic_io import atomic_write_bytes
    target = tmp_path / "exclude"
    target.write_bytes(_RULES)
    target.chmod(0o600)
    atomic_write_bytes(target, b"fewer rules\n")
    assert target.read_bytes() == b"fewer rules\n"
    assert os.stat(target).st_mode & 0o777 == 0o600


def test_the_failed_extraction_s_take_back_leaves_the_users_rules_whole(
        tmp_path, monkeypatch):
    """The hide rule of an extraction that failed goes; the rest of the
    file is the user's. A write that fails there leaves every rule that
    stood standing — the in-place write had truncated them away."""
    from capybase import submodule_content as sc
    repo = tmp_path / "case"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repo, check=True)
    gitdir = Path(subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "--absolute-git-dir"],
        capture_output=True, text=True, check=True).stdout.strip())
    exclude = gitdir / "info" / "exclude"
    exclude.parent.mkdir(parents=True, exist_ok=True)
    exclude.write_bytes(_RULES)
    _no_space(monkeypatch)

    with pytest.raises(OSError, match="No space left"):
        sc._unhide(gitdir, "ext/lib")

    assert exclude.read_bytes() == _RULES


def test_the_take_back_lands_through_the_artifact_write(tmp_path, monkeypatch):
    from capybase import submodule_content as sc
    repo = tmp_path / "case"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repo, check=True)
    gitdir = Path(subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "--absolute-git-dir"],
        capture_output=True, text=True, check=True).stdout.strip())
    exclude = gitdir / "info" / "exclude"
    exclude.parent.mkdir(parents=True, exist_ok=True)
    exclude.write_bytes(_RULES)
    destinations = _landed(monkeypatch)

    sc._unhide(gitdir, "ext/lib")

    assert destinations == [str(exclude)]
    assert exclude.read_bytes() == b"# the user's own\n/build/\n*.o\n"


def test_clean_removes_its_rule_through_the_artifact_write(
        tmp_path, monkeypatch):
    from capybase.cleanup import clean_capybase_state
    repo = tmp_path / "case"
    repo.mkdir()
    for cmd in (["git", "init", "-q", "-b", "main"],
                ["git", "config", "user.email", "t@example.com"],
                ["git", "config", "user.name", "t"]):
        subprocess.run(cmd, cwd=repo, check=True)
    (repo / "f.txt").write_text("one\n")
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-qm", "c1"], cwd=repo, check=True)
    exclude = repo / ".git" / "info" / "exclude"
    exclude.parent.mkdir(parents=True, exist_ok=True)
    exclude.write_bytes(b".rebase-agent/\n" + _RULES)
    destinations = _landed(monkeypatch)

    clean_capybase_state(repo)

    assert str(exclude) in destinations
    assert exclude.read_bytes() == _RULES
