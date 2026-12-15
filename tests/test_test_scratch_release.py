"""The suite's own scratch goes with the session.

A test module makes a repository at import, and tests make directories
through ``tempfile.mkdtemp``. Pytest removes its own root, at the next
run; nothing removed the rest, and the full suite left its directories
by the hundred under its scratch root. Under a hand run's default root
the same directories land on the RAM disk.

The shared configuration remembers every directory the process makes
through ``mkdtemp`` and removes them when the session ends. Which
filesystem holds them plays no part, so the pins depend on none.
"""

from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

import pytest

from tests import conftest


def test_a_directory_mktemp_makes_is_remembered_and_released():
    made = tempfile.mkdtemp(prefix="capy-release-probe-")
    (Path(made) / "nested").mkdir()
    (Path(made) / "nested" / "file").write_text("x", encoding="utf-8")
    assert made in conftest.SCRATCH_MADE
    assert conftest.release_scratch(made) is True
    assert not Path(made).exists()
    assert made not in conftest.SCRATCH_MADE


def test_a_directory_never_made_through_mktemp_is_not_touched(tmp_path):
    """Only what the session made is the session's to remove."""
    assert conftest.release_scratch(str(tmp_path)) is False
    assert tmp_path.is_dir()


def test_a_directory_the_session_removed_itself_releases_quietly():
    made = tempfile.mkdtemp(prefix="capy-release-probe-")
    shutil.rmtree(made)
    assert conftest.release_scratch(made) is True
    assert made not in conftest.SCRATCH_MADE


def test_the_remembering_mktemp_still_answers_a_directory():
    made = conftest._mkdtemp_remembered(prefix="capy-release-probe-")
    assert Path(made).is_dir()
    assert conftest.SCRATCH_MADE[-1] == made
    assert conftest.release_scratch(made) is True


def test_the_session_end_releases_the_remembered_directories(
        tmp_path, monkeypatch: pytest.MonkeyPatch):
    """The hook releases what is remembered at that moment, and nothing
    else: the list is replaced with this test's own two directories."""
    made = [tempfile.mkdtemp(prefix="capy-release-probe-", dir=str(tmp_path))
            for _ in range(2)]
    kept = tempfile.mkdtemp(prefix="capy-release-kept-", dir=str(tmp_path))
    for path in [kept, *made]:
        conftest.SCRATCH_MADE.remove(path)
    monkeypatch.setattr(conftest, "SCRATCH_MADE", list(made))
    conftest.pytest_sessionfinish(None, 0)
    assert [Path(path).exists() for path in made] == [False, False]
    assert conftest.SCRATCH_MADE == []
    assert Path(kept).is_dir()
    shutil.rmtree(kept)
