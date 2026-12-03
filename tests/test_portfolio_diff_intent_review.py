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


def test_histogram_matcher_guards_pair_sum_on_pathological_repeated_lines():
    """20,000 lines with 10,000 identical '}' lines has 100M cross-product
    pairs and used to OOM at 7 GB despite being under the 30k-line guard.
    The pair-sum guard must drop the pathological repeated element in
    milliseconds while still aligning all unique lines."""
    import time

    a = ["}" if i % 2 == 0 else f"unique_line_{i}" for i in range(20_000)]
    b = [x for x in a if x != "unique_line_9999"]
    t0 = time.monotonic()
    m = line_matcher(a, b)
    blocks = m.get_matching_blocks()
    elapsed = time.monotonic() - t0
    assert elapsed < 5.0
    assert len(blocks) >= 2
    # Every unique line except the deleted one stays matched.
    matched = sum(bl.size for bl in blocks)
    assert matched >= 9_999


def test_beyond_upstream_uses_multiset_counts_for_duplicate_lines():
    """Deleting one copy of a duplicated upstream line (return SUCCESS; twice
    in upstream, once in buffer) must report missing=1 rather than (0, 0)."""
    upstream = "int f() {\n    return SUCCESS;\n    return SUCCESS;\n}\n"
    buf_deleted_copy = "int f() {\n    return SUCCESS;\n}\n"
    assert beyond_upstream(buf_deleted_copy, upstream, []) == (0, 1)

    buf_extra_copy = (
        "int f() {\n    return SUCCESS;\n    return SUCCESS;\n"
        "    return SUCCESS;\n}\n"
    )
    assert beyond_upstream(buf_extra_copy, upstream, []) == (1, 0)
    assert beyond_upstream(upstream, upstream, []) == (0, 0)
