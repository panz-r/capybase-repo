"""The trial's record files are written whole and never torn.

results.json, the flight manifest and the classification rows are the
trial's resume sources. Each was rewritten whole with write_text, so a
kill inside the write left torn JSON, and a relaunch refused it.
"""

from __future__ import annotations

import importlib.util
import json
import math
import sys
from pathlib import Path

import pytest


def _harness():
    spec = importlib.util.spec_from_file_location(
        "live_eval_realworld_records",
        Path(__file__).resolve().parent.parent / "scripts"
        / "live_eval_realworld.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["live_eval_realworld_records"] = mod
    spec.loader.exec_module(mod)
    return mod


_M = _harness()


def _names(tmp_path: Path) -> list[str]:
    """The record's own files: the harness makes other entries at import."""
    return sorted(p.name for p in tmp_path.iterdir()
                  if p.name.startswith("results.json"))


def test_a_record_is_the_same_bytes_the_plain_write_produced(tmp_path):
    out = tmp_path / "results.json"
    rows = [{"id": "a", "sim": 0.5}, {"id": "b", "sim": None}]
    _M._write_record(out, rows, indent=2)
    assert out.read_text() == json.dumps(rows, indent=2)
    assert _names(tmp_path) == ["results.json"]


def test_the_previous_record_is_kept_as_the_one_backup(tmp_path):
    out = tmp_path / "results.json"
    _M._write_record(out, [1], indent=2)
    _M._write_record(out, [1, 2], indent=2)
    _M._write_record(out, [1, 2, 3], indent=2)
    assert json.loads(out.read_text()) == [1, 2, 3]
    assert json.loads((tmp_path / "results.json.bak").read_text()) == [1, 2]
    assert _names(tmp_path) == ["results.json", "results.json.bak"]


def test_a_serialization_that_fails_leaves_the_record_standing(tmp_path):
    """The file is the trial's own record of hours of rows. A payload that
    cannot be serialized raises before anything is replaced, and leaves
    no temporary behind."""
    out = tmp_path / "results.json"
    _M._write_record(out, [1], indent=2)
    with pytest.raises(TypeError):
        _M._write_record(out, [1, {"a_set": {1, 2}}], indent=2)
    assert json.loads(out.read_text()) == [1]
    assert _names(tmp_path) == ["results.json", "results.json.bak"]


def test_a_non_finite_number_is_written_as_it_always_was(tmp_path):
    """Python's json has always written these tokens and read them back.
    The strict default would stop the trial at the write, after the case
    had run."""
    out = tmp_path / "results.json"
    _M._write_record(
        out, [{"sim": float("nan"), "ratio": float("inf")}], indent=2)
    row, = json.loads(out.read_text())
    assert math.isnan(row["sim"]) and row["ratio"] == float("inf")
