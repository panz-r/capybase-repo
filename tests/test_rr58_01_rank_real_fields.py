"""RR58-01 (HIGH) — the RR57-85 ranking dead-on-arrival: fixed on
REAL MarkerBlock fields, pinned through the REAL producer.

The disease: `_rank` read `b.replayed_end`, a field MarkerBlock does
not have (start/divider/end + texts + span only) — `build_prompt` on
a real >6-block conflict with composed ranges RAISED AttributeError,
both context-merge doors swallowed it, the context-merge leg silently
declined on exactly the shape RR57-85 targets, and the gate stayed
green via a pin whose fake class INVENTED the field (RF-977's law:
a fix whose law reads a field is pinned through the real producer's
output — the emulated fake kept a dead fix green).

The fix: rank on the whole-block span `b.span` (start..end). The pin
builds a REAL 8-block conflict through parse_marker_blocks (the
producer), drives build_prompt with a composed range over block 8,
and asserts block 8's sides are ranked into the prompt while a far
block's sides are not. Parent-RED: the AttributeError itself.
"""
import pytest

from capybase.adapters.parsers import parse_marker_blocks
from capybase.context_builder import MergeContextBuilder


def _block(i: int, filler: int = 12) -> str:
    return (
        f"<<<<<<< HEAD\n"
        f"cur_side_{i}();" + ("\n" * filler) +
        f"=======\n"
        f"rep_side_{i}();" + ("\n" * filler) +
        f">>>>>>> replayed\n")


def _world(n_blocks: int = 8):
    conflict = "\n".join(f"line_{i}();" for i in range(10)) + "\n"
    conflict += "\n".join(_block(i) for i in range(n_blocks))
    # a composed buffer: the resolved file with marker blocks removed
    composed_lines = []
    for ln in conflict.splitlines():
        if ln.startswith(("<<<<<<<", "=======", ">>>>>>>")):
            continue
        composed_lines.append(ln)
    composed = "\n".join(composed_lines) + "\n"
    return conflict, composed


class _Fail:
    def __init__(self, message):
        self.message = message


def _regions_over_block8(conflict, composed):
    """Composed ranges (0-based, split('\\n') space) covering block 8's
    post-composition neighborhood: find rep_side_7 (block 8's replayed
    marker, 0-indexed 7) in the composed buffer."""
    lines = composed.split("\n")
    idx = next(i for i, l in enumerate(lines) if "rep_side_7" in l)
    return [(max(0, idx - 1), idx + 1)]


def test_rr58_01_the_ranking_runs_on_real_producer_output():
    """The real-producer probe: >6 blocks + a composed range over the
    LAST block — build_prompt returns (no AttributeError) and ranks
    the overlapping block's sides into the prompt, not block 1's."""
    conflict, composed = _world()
    # sanity: the producer's blocks carry NO replayed_end
    for b in parse_marker_blocks(conflict):
        assert not hasattr(b, "replayed_end")
    lines = composed.split("\n")
    idx = next(i for i, l in enumerate(lines) if "rep_side_7" in l)
    b = MergeContextBuilder()
    prompt = b.build_prompt(
        "f.cpp", "cpp", conflict, composed,
        failures=[_Fail(f"f.cpp:{idx + 1}:5: error: boom")],
        composed_ranges=[(max(0, idx - 1), idx + 1)],
        budget=0, context_k=2)
    assert prompt is not None
    assert "rep_side_7" in prompt        # the ranked-in overlapping block
    assert "cur_side_7" in prompt
    assert "rep_side_0" not in prompt    # a far block lost the ranking
    assert "cur_side_0" not in prompt


def test_rr58_01_six_or_fewer_blocks_render_unranked():
    """The ranking only engages above 6 blocks — at exactly 6, every
    block's sides render (file order, no selection)."""
    conflict, composed = _world(n_blocks=6)
    lines = composed.split("\n")
    idx = next(i for i, l in enumerate(lines) if "rep_side_5" in l)
    b = MergeContextBuilder()
    prompt = b.build_prompt(
        "f.cpp", "cpp", conflict, composed,
        failures=[_Fail("f.cpp:1:1: error: boom")],
        composed_ranges=[(max(0, idx - 1), idx + 1)],
        budget=0, context_k=2)
    assert prompt is not None
    assert "rep_side_0" in prompt and "rep_side_5" in prompt
