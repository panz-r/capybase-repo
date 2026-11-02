"""RR26-12: the freshness cache — capacity validation, key
discipline, and the clear() seam.
"""



def test_rr26_12_capacity_key_and_clear():
    """RR26-12 (probe verbatim: max_entries=0 admitted every put
    and evicted it in the same breath — every get a miss, the
    eviction counter THRASHING while every digest recomputed; a
    list key crashed get with TypeError 'unhashable type'; and no
    clear() existed for session resets). The capacity validates,
    non-string/empty keys read misses (get/in) or refuse loudly
    (put), and clear() empties the store while preserving the
    audit counters."""
    import pytest

    from capybase.freshness_cache import FreshnessCache

    for bad in (0, -5, True, 1.5):
        with pytest.raises(ValueError, match="positive integer"):
            FreshnessCache("t", max_entries=bad)
    with pytest.raises(ValueError, match="non-empty string"):
        FreshnessCache("  ")

    c = FreshnessCache("t")
    assert c.get(["x"]) is None          # a miss, never a crash
    assert c.get("") is None
    assert ["x"] not in c and "" not in c
    with pytest.raises(ValueError, match="non-empty string"):
        c.put(["x"], 1)
    with pytest.raises(ValueError, match="non-empty string"):
        c.put("", 1)

    # clear() empties the store, preserves the counters
    c.put("k", "v")
    got = c.get("k")
    assert got == "v"
    c.clear()
    assert c.get("k") is None
    st = c.stats()
    assert st["entries"] == 0
    assert st["hits"] == 1 and st["misses"] >= 1
