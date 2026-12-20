"""The convergence reason's obligation suffix reads the base the union
rules read.

A marker unit's base side is the whole stage-1 file while its other two
sides are the block's. The suffix re-derived the block's base with diff3
against the whole file — which returns the file's OUT-of-hunk lines, the
opposite region — so a line the dropped side added went unnamed whenever
that region carried a line of its own like it.
"""

from __future__ import annotations

from types import SimpleNamespace

from capybase.conflict_model import ConflictSide, ConflictUnit
from capybase.orchestrator import _obligation_suffix


def _unit():
    lines = [f"def g{i}():" for i in range(40)]
    lines[10] = "def f():"
    lines[11] = "    return 1"
    lines[20] = "import os"          # the file's own, outside the block
    return ConflictUnit(
        session_id="s", step_index=0, path="f.py", language="python",
        conflict_type="UU", unit_id="f.py:10:1", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text="\n".join(lines) + "\n"),
        current=ConflictSide(
            label="CURRENT_UPSTREAM_SIDE", text="def f():\n    return 2\n"),
        replayed=ConflictSide(
            label="REPLAYED_COMMIT_SIDE",
            text="def f():\n    return 5\nimport os\n"),
        original_worktree_text="", marker_span=(0, 0),
    )


_COPIED_CURRENT = SimpleNamespace(resolved_text="def f():\n    return 2\n")


def test_a_dropped_addition_the_file_also_holds_is_named():
    """The candidate copies current; replayed's `import os` is gone. The
    out-of-hunk base carries the file's own `import os`, so diffing
    against it read the side's line as unchanged."""
    suffix = _obligation_suffix(_unit(), _COPIED_CURRENT)
    assert "'import os'" in suffix
    assert "stalled on 2 unaccounted branch change(s)" in suffix


def test_the_refined_unit_names_the_same_two():
    """A recorded refinement is the first tier of the same extractor: the
    suffix it yields is the one an unrefined unit now recovers."""
    unit = _unit()
    unit.structural_metadata["diff3_refined"] = {
        "base": "def f():\n    return 1\n",
        "current": "def f():\n    return 2\n",
        "replayed": "def f():\n    return 5\nimport os\n"}
    suffix = _obligation_suffix(unit, _COPIED_CURRENT)
    assert "'import os'" in suffix
    assert "stalled on 2 unaccounted branch change(s)" in suffix


def test_a_genuine_merge_carries_no_suffix():
    merged = SimpleNamespace(
        resolved_text="def f():\n    return 7\nimport os\n")
    assert _obligation_suffix(_unit(), merged) == ""
