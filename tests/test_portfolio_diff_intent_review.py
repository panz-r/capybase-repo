"""Tests for portfolio merge_file_union carrier safety, HistogramMatcher
pair-sum OOM guard, and beyond_upstream multiset accounting."""
from __future__ import annotations

from capybase.adapters.git_diff3 import merge_file_union
from capybase.diff import line_matcher
from capybase.merge_intent import ResurrectedBlock, beyond_upstream


def test_merge_file_union_roundtrips_surrogateescape_carriers():
    """merge_file_union must handle non-UTF-8 surrogateescape carriers in
    input sides and output without raising or leaking temp files."""
    base = "a\n"
    ours = "a\ncaf\udce9_ours\n"
    theirs = "a\ncaf\udcff_theirs\n"
    out = merge_file_union(base, ours, theirs)
    assert out is not None
    assert "caf\udce9_ours" in out
    assert "caf\udcff_theirs" in out
