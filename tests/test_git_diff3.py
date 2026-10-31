"""The git merge-file diff3 adapter."""
from __future__ import annotations


def test_rr17_46_surrogate_bytes_merge_without_crashing():
    """RR17-46 (fails pre-fix): the house reads git content with
    surrogateescape, but merge_file_diff3 wrote the temp files with
    strict utf-8 (UnicodeEncodeError — a ValueError the except never
    caught) AND subprocess text=True strict-decoded git's echoed
    bytes (UnicodeDecodeError). A legacy-encoded file hard-crashed
    the 3-way merge instead of declining/falling back. Both sites
    now round-trip with surrogateescape; UnicodeError joins the
    belt either way."""
    from capybase.adapters.git_diff3 import (
        merge_file_diff3, merge_file_diff3_with_skeleton)
    raw = b"header \x80\xff data"
    t = raw.decode("utf-8", errors="surrogateescape")
    # identical sides: a clean merge, not a crash
    assert merge_file_diff3(t, t, t) == []
    # a genuine conflict parses with the raw bytes preserved
    blocks = merge_file_diff3(
        t, t.replace("data", "X"), t.replace("data", "Y"))
    assert len(blocks) == 1
    assert blocks[0].base == t               # surrogates round-tripped
    # the skeleton variant rides the same law
    assert merge_file_diff3_with_skeleton(
        t, t.replace("data", "X"), t.replace("data", "Y")) is not None
