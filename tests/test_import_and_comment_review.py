"""Tests for Rust glob import rendering round-trip and Python comment delete
pass-guard backward scan."""
from __future__ import annotations

from capybase.import_union import _render_leaf_line, parse_use_leaves


def test_glob_import_leaves_roundtrip_for_single_and_multi_segment_modules():
    """_leaf_full_tail must preserve every segment of leaf.path before '::*'
    so both 'use foo::*;' and 'use std::io::*;' round-trip identically."""
    for src in ("use foo::*;", "use std::io::*;"):
        leaves = parse_use_leaves(src)
        assert leaves and len(leaves) == 1
        rendered = _render_leaf_line(leaves[0])
        assert rendered == src
        reparsed = parse_use_leaves(rendered)
        assert reparsed == leaves


def test_python_delete_pass_guard_does_not_inject_pass_in_nonempty_suite():
    """Deleting a trailing comment in a Python suite that already has a
    preceding statement must return None, while deleting a sole comment in
    an otherwise empty suite still returns 'pass'."""
    from types import SimpleNamespace
    from capybase.comment_reconciler import _python_delete_pass_guard

    non_empty = "def f():\n    x = 1\n    # stale\ny = 2\n"
    start = non_empty.index("# stale")
    entry = SimpleNamespace(start=start, end=start + len("# stale"))
    assert _python_delete_pass_guard(non_empty, entry) is None

    sole = "def f():\n    # sole\ny = 2\n"
    start2 = sole.index("# sole")
    entry2 = SimpleNamespace(start=start2, end=start2 + len("# sole"))
    assert _python_delete_pass_guard(sole, entry2) == "pass"
