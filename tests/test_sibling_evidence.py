

def test_rr16_16_direct_giant_input_declines_fast():
    """RR16-16: MAX_LINES was documented as the size bound and every
    CALLER honored it, but mine_repeated_sites itself never checked —
    a direct harness call on a 25k-line file hit the quadratic
    SequenceMatcher unguarded. The bound is enforced at the function
    boundary now: oversized inputs decline INSTANTLY, reported
    (ambiguous + note), never silently dropped."""
    import time
    from capybase.sibling_evidence import MAX_LINES, mine_repeated_sites

    big = "".join(f"line {i}\n" for i in range(MAX_LINES + 5000))
    t0 = time.monotonic()
    r = mine_repeated_sites("huge.rs", big, big + "extra\n")
    assert r.ambiguous is True
    assert str(MAX_LINES) in r.note
    assert time.monotonic() - t0 < 5.0   # instant, not quadratic
    # the bound boundary itself still mines
    ok = "".join(f"l{i}\n" for i in range(100))
    r2 = mine_repeated_sites("a.rs", ok, ok + "x\n")
    assert "size bound" not in (r2.note or "")
