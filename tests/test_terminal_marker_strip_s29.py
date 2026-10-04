"""S29-149/T7 — the gate-less marker-strip terminal fallback.

When a resolution escalates with residual conflict regions and no gate
can run (the prusaslicer GUI-stack class), each region takes its
smaller side and the marker-free buffer is what gets scored, preserved,
and pinned. Malformed markers decline untouched.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path


def _load_module():
    spec = importlib.util.spec_from_file_location(
        "live_eval_realworld_marker_strip",
        Path(__file__).resolve().parent.parent / "scripts"
        / "live_eval_realworld.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["live_eval_realworld_marker_strip"] = mod
    spec.loader.exec_module(mod)
    return mod


_M = _load_module()


def test_single_region_takes_the_smaller_side():
    content = ("int main() {\n"
               "<<<<<<< HEAD\n"
               "    return 1;\n"
               "=======\n"
               "    return 2;\n"
               "    return 3;\n"
               ">>>>>>> replayed\n"
               "}\n")
    out = _M._strip_conflict_regions(content)
    assert out is not None
    stripped, regions = out
    assert regions == 1
    assert "return 1;" in stripped
    assert ">>>>>>>" not in stripped and "=======" not in stripped


def test_multi_region_counts_all():
    content = ("a\n"
               "<<<<<<< x\n"
               "one\n"
               "=======\n"
               "one\n"
               "two\n"
               ">>>>>>> y\n"
               "mid\n"
               "<<<<<<< x\n"
               "three\n"
               "=======\n"
               "three\n"
               "four\n"
               "five\n"
               ">>>>>>> y\n")
    out = _M._strip_conflict_regions(content)
    assert out is not None
    stripped, regions = out
    assert regions == 2
    assert "one\n" in stripped and "three\n" in stripped
    assert "<<<<<<<" not in stripped


def test_malformed_markers_decline_untouched():
    # an unterminated region: don't touch the content
    content = "a\n<<<<<<< HEAD\none\n"
    assert _M._strip_conflict_regions(content) is None
    # a region missing the end marker
    content = "a\n<<<<<<< x\none\n=======\ntwo\n"
    assert _M._strip_conflict_regions(content) is None


def test_no_regions_returns_none():
    assert _M._strip_conflict_regions("clean content\n") is None


def test_equal_sides_takes_ours():
    content = ("x\n"
               "<<<<<<< h\n"
               "same\n"
               "=======\n"
               "same\n"
               ">>>>>>> t\n")
    out = _M._strip_conflict_regions(content)
    assert out is not None
    stripped, regions = out
    assert regions == 1 and "same\n" in stripped
