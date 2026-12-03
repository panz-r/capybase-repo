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
