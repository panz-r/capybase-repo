"""The memory store's feature patch writes by the atomic-write law.

``patch_step_features`` rewrites the whole JSONL store under a new
name. It had the pid-tagged temporary and the replace, but wrote the
temporary without the fsync that rides every other artifact write, and
left the partial file behind when the write failed. A power loss after
the replace could land an empty or garbage store under the real name; a
failed write left its temporary for the next run to trip on.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from capybase.memory.store import ExperienceStore

UNREADABLE = b"not json at all, kept byte for byte\n"


def _store(tmp_path: Path) -> tuple[ExperienceStore, Path, bytes]:
    path = tmp_path / "experiences.jsonl"
    row = {"session_id": "s-feat", "unit_id": "u1",
           "validator_features": {"kept": 1}}
    path.write_bytes((json.dumps(row) + "\n").encode() + UNREADABLE)
    return ExperienceStore(path), path, path.read_bytes()


def _result():
    return SimpleNamespace(
        tests_passed=False,
        outcomes=[SimpleNamespace(
            superseded=False, unit=SimpleNamespace(unit_id="u1"))])


def test_the_patch_reaches_the_disk_before_the_name_moves(tmp_path,
                                                          monkeypatch):
    store, path, before = _store(tmp_path)
    calls = []
    fsync, replace = os.fsync, os.replace
    monkeypatch.setattr(
        os, "fsync",
        lambda fd: (calls.append("fsync"), fsync(fd))[1])
    monkeypatch.setattr(
        os, "replace",
        lambda a, b: (calls.append("replace"), replace(a, b))[1])
    assert store.patch_step_features("s-feat", _result()) == 1
    assert calls == ["fsync", "replace"]
    patched, unreadable = path.read_bytes().splitlines(keepends=True)
    assert json.loads(patched) == {
        "session_id": "s-feat", "unit_id": "u1",
        "validator_features": {"kept": 1, "tests_passed": False}}
    assert unreadable == UNREADABLE
    assert before != path.read_bytes()


def test_a_failed_write_leaves_the_store_and_no_temporary(tmp_path,
                                                          monkeypatch):
    store, path, before = _store(tmp_path)

    def _no_space(fd):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(os, "fsync", _no_space)
    with pytest.raises(OSError):
        store.patch_step_features("s-feat", _result())
    # the store's own names only: the suite's fixture puts its config
    # directory in the same place
    assert [p.name for p in tmp_path.iterdir()
            if p.name.startswith(path.name)] == [path.name]
    assert path.read_bytes() == before
