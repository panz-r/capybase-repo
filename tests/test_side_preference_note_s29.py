"""S29-159/T13 — the fragment-aware side-preference note.

T12's census: the near-one-sided side-pick never reaches the healthy
per-unit flow (libuv-0056: zero side events). T13 arms the existing
note channel EARLY — but the churn-dwarf rule alone INVERTS on the
era-fragment shape (the heuristic picked replayed at churn 651 vs 262
while the oracle is current at ratio 1.000): the high-churn side is a
299-line FRAGMENT of the 820-line base whose churn is deletion of the
newer content. The note fires on near-one-sided AND fragment, and
prefers the other side.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace


def _load_module():
    spec = importlib.util.spec_from_file_location(
        "resolution_engine_spn",
        Path(__file__).resolve().parent.parent / "src"
        / "capybase" / "resolution_engine.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["resolution_engine_spn"] = mod
    spec.loader.exec_module(mod)
    return mod


def _unit(base_lines, cur_lines, rep_lines, flag="1", *, monkeypatch):
    """RR49-17: the env flag rides monkeypatch (the old raw
    os.environ assignment leaked the flag into the session — popped
    in only one of four tests). RR52-14: the raw-env FALLBACK branch
    is deleted and monkeypatch is REQUIRED — it was dead today (all
    callers pass it) but one call from rearming."""
    monkeypatch.setenv("CAPYBASE_SIDE_PREFERENCE_NOTE", flag)
    base = "\n".join(f"b{i}" for i in range(base_lines))
    cur = "\n".join(f"c{i}" for i in range(cur_lines))
    rep = "\n".join(f"r{i}" for i in range(rep_lines))
    return SimpleNamespace(
        structural_metadata={"whole_file_sides": {
            "base": base, "current": cur, "replayed": rep}})


def test_libuv_shape_prefers_current(monkeypatch):
    """The named shape: base 820, current = base-with-edits (shares
    most lines; the churn is the edits), replayed a 299-line fragment
    (a full replacement — deletion-heavy churn). Prefer current."""
    mod = _load_module()
    base = "\n".join(f"b{i}" for i in range(820))
    cur = base.replace("b0", "b0-edited")  # a small edit, most lines shared
    rep = "\n".join(f"r{i}" for i in range(299))  # a full replacement
    monkeypatch.setenv("CAPYBASE_SIDE_PREFERENCE_NOTE", "1")  # RR49-17
    u = SimpleNamespace(
        structural_metadata={"whole_file_sides": {
            "base": base, "current": cur, "replayed": rep}})
    note = mod._side_preference_note(u)
    assert "current" in note and "fragment" in note


def test_symmetric_churn_declines(monkeypatch):
    mod = _load_module()
    u = _unit(100, 140, 135, monkeypatch=monkeypatch)
    assert mod._side_preference_note(u) == ""


def test_non_fragment_high_churn_declines(monkeypatch):
    """High-churn side at full length: genuine intent, no note."""
    mod = _load_module()
    u = _unit(100, 180, 90, monkeypatch=monkeypatch)
    assert mod._side_preference_note(u) == ""


def test_flag_off_declines(monkeypatch):
    mod = _load_module()
    monkeypatch.setenv("CAPYBASE_SIDE_PREFERENCE_NOTE", "0")
    u = _unit(820, 790, 299, flag="0", monkeypatch=monkeypatch)
    assert mod._side_preference_note(u) == ""


def test_missing_stash_declines(monkeypatch):
    mod = _load_module()
    # RR49-17: monkeypatch instead of the raw set + manual pop
    monkeypatch.setenv("CAPYBASE_SIDE_PREFERENCE_NOTE", "1")
    u = SimpleNamespace(structural_metadata={})
    assert mod._side_preference_note(u) == ""
