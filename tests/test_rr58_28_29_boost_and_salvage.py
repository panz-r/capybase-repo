"""RR58-28 + RR58-29 — the two MEDIUMs the trial-stream audit filed
against R65's own fixes (both missed by waves 0-5's scoreboard;
closed here).

RR58-28: the boost cap law ``min(max_tokens * 2, 8192)`` was wrong
at both ends of the config range — at the default max_tokens=8192
the "doubling" returned 8192 unchanged while the trim note claimed
"completion cap doubled" (the false journal at the default), and
for any configured cap above 8192 it actively SHRANK the completion
budget (16384 -> 8192), guaranteeing the identical re-truncation
the once-only medicine exists to break. The law now: the cap
doubles, bounded by the WINDOW, never below the base — and the trim
note prints the same expression the cap returns.

RR58-29: the salvage's member-position anchor salvaged a MID-VALUE
dict literal — a length-cut reply carrying JSON-manipulating source
held a complete ``{"resolved_text": "junk()"}`` INSIDE another
field's broken value, and the first-match anchor took it (wasting
the truncated retry the law arms). The fix: a match sitting inside
a JSON string VALUE (odd unescaped-quote parity before it) is
skipped; the envelope's own member still salvages.
"""
from types import SimpleNamespace as NS

from capybase.resolution_engine import (
    ResolutionEngine, _salvage_closed_resolved_text)


def _engine(max_tokens: int, window: int = 8192):
    e = ResolutionEngine.__new__(ResolutionEngine)
    e.config = NS(max_tokens=max_tokens, context_window=window)
    e._completion_boost = 2
    return e


def test_rr58_28_small_cap_truly_doubles():
    """max_tokens=2048, window 8192: the cap doubles to 4096 (the
    libuv-0018 medicine actually engages)."""
    assert _engine(2048)._effective_max_tokens() == 4096


def test_rr58_28_default_cap_never_shrinks_and_note_is_honest():
    """max_tokens=8192, window 8192: the window is full — the cap
    stays 8192 (no phantom boost), and the NOTE prints the same
    expression (8192t, not a claimed doubling)."""
    e = _engine(8192)
    assert e._effective_max_tokens() == 8192
    assert e._boosted_cap() == 8192      # the note's own number


def test_rr58_28_large_cap_never_shrinks():
    """max_tokens=16384 (the report's arithmetic): the OLD law
    returned 8192 — an active shrink guaranteeing identical
    re-truncation; the new law never goes below the base."""
    assert _engine(16384, window=16384)._effective_max_tokens() == 16384
    assert _engine(16384, window=8192)._effective_max_tokens() == 16384


def test_rr58_28_no_configured_window_bounds_nothing():
    """A config that states no context window states no bound: the cap
    doubles, whole. The boost read an unstated window as 8192 and held a
    16384 cap to it — the shrink this law exists to prevent."""
    assert _engine(8192, window=0)._boosted_cap() == 16384
    assert _engine(2048, window=0)._effective_max_tokens() == 4096
    e = ResolutionEngine.__new__(ResolutionEngine)
    e.config = NS(max_tokens=16384)          # the field absent altogether
    e._completion_boost = 2
    assert e._boosted_cap() == 32768


def test_rr58_28_the_boost_is_once_only():
    """The medicine arms once: the second call returns the base cap."""
    e = _engine(2048)
    assert e._effective_max_tokens() == 4096
    assert e._effective_max_tokens() == 2048


def test_rr58_29_mid_value_dict_literal_declines():
    """THE REPORT'S PROBE: a length-cut reply carrying a complete
    {"resolved_text": "junk()"} INSIDE another field's broken string
    value — the salvage declines (the junk never ships, the
    truncated retry is not wasted)."""
    reply = ('{"explanation": "use json.dumps: '
             'payload = {"resolved_text": "junk()"} then flush(x), '
             'and the tail was cu')
    assert _salvage_closed_resolved_text(reply) is None


def test_rr58_29_the_genuine_closed_value_still_salvages():
    """R65-IC2's own law untouched: the value closed itself, the cut
    landed later in the metadata tail — the merge salvages."""
    reply = ('{"resolved_text": "int merged_side() {\\n'
             '    return cur() + rep();\\n}\\n", "confidence": 0.9, '
             '"note": "the tail was cu')
    assert _salvage_closed_resolved_text(reply) == (
        "int merged_side() {\n    return cur() + rep();\n}\n")


def test_rr58_22_empty_seat_reads_the_derived_finish():
    """RR58-22's IC3 leg: the empty seat carries the DERIVED finish
    signal (response attr, meta, choices — the sibling's derivation),
    not the raw attribute — an adapter exposing finish_reason only in
    meta no longer leaves the empty-with-length arm dark."""
    from types import SimpleNamespace as NS
    from capybase.resolution_engine import ResolutionEngine

    e = ResolutionEngine.__new__(ResolutionEngine)
    e.config = NS(model="fake", max_tokens=2048, temperature=0.0)
    # the reply: empty body, NO finish_reason attribute, meta carries
    # finish_reason=length
    resp = NS(text="", raw={"choices": [{"finish_reason": "length"}]})
    cand = e._candidate_from_response(
        NS(unit_id="u:1:0", path="p.py", language="python"),
        "v1", resp)
    assert (cand.finish_reason or "") == "length"


def test_rr58_22_the_boost_never_leaks_across_units():
    """RR58-22's mirror-leak cure: the boost keyed to the arming
    unit — an unrelated unit's draw gets the BASE cap (the boost
    stays armed), the arming unit's own draw consumes it."""
    e = _engine(2048)
    e._completion_boost = 2
    e._completion_boost_unit = "file_a.c:1:0"
    # the unrelated unit: base cap, boost SURVIVES
    assert e._effective_max_tokens("file_b.c:2:0") == 2048
    assert e._completion_boost == 2
    # the arming unit: the boosted cap, consumed once
    assert e._effective_max_tokens("file_a.c:1:0") == 4096
    assert e._completion_boost == 1
    assert e._effective_max_tokens("file_a.c:1:0") == 2048
