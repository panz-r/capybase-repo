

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


def test_rr22_17_semicolon_terminated_calls_parse():
    """RR22-17 (fails pre-fix — both shapes None): the call shape
    demanded a bare ')' at end-of-line and the multi-line block
    demanded rest end ')' — every C/C++/Rust/Java call STATEMENT
    ends ';' and sibling evidence mining was blind to the entire
    corpora's call-site transformations. The terminator is optional
    (python/ruby call expressions keep their parse)."""
    from capybase.sibling_evidence import _parse_call, _parse_call_block
    assert _parse_call(
        "    dispatch_request(req, timeout_ms);") == \
        ("    ", "dispatch_request", "req, timeout_ms")
    assert _parse_call(
        "    client.send_heartbeat(Duration::from_secs(5));") == \
        ("    ", "client.send_heartbeat",
         "Duration::from_secs(5)")
    # controls (green both sides): terminator-less expressions
    assert _parse_call("    dispatch_request(req, t)") == \
        ("    ", "dispatch_request", "req, t")
    assert _parse_call_block(
        "    dispatch_request(\n        req,\n        timeout_ms,\n    );") \
        == ("    ", "dispatch_request",
            "\n        req,\n        timeout_ms,\n    ")
    assert _parse_call_block(
        "    dispatch_request(\n        req,\n    )") is not None
    # a block ending in something that is neither ')' nor ');' declines
    assert _parse_call_block(
        "    dispatch_request(\n        req,\n    , x") is None
    # the statement-keyword guard survives the terminator
    assert _parse_call("    return(x);") is None
