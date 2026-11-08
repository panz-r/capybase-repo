"""Marker-span side reconstruction (RF-811): rebuilding the resolved buffer from marker blocks. The deterministic rungs' shared substrate; stage 3's side-marshalling family joins here.

Moved VERBATIM from orchestrator.py (byte-identical
bodies; the 2,000,000-byte tracked-file cap forced the split).
Extraction only — no behavior, contract, or journaling change.
The names stay re-importable from capybase.orchestrator (the
compatibility surface for the test suite's imports and the
monkeypatch seams that resolve through orchestrator's globals).
"""

from __future__ import annotations

from capybase.conflict_model import CandidateResolution, ConflictUnit

def _resolved_buffer(
    original: str, accepted: list[tuple[ConflictUnit, CandidateResolution]]
) -> str:
    """Build the resolved file buffer for one path's accepted units.

    Marker-block units splice their resolution into the span within
    ``original`` (the marker-laden worktree text). A ``whole_file`` unit
    (modify/delete) has ``marker_span=None``: its resolved text IS the file —
    empty for an accepted deletion, the keeper's full text for keep_block — so
    there is nothing to splice. Mixing the two in one path isn't meaningful;
    when any unit is whole-file we take the (single) accepted resolution's
    text verbatim.
    """
    from capybase.adapters.parsers import (
        splice_all_resolutions, splice_all_resolutions_with_ranges,
    )

    if any(unit.marker_span is None for unit, _ in accepted):
        # Find the whole-file unit's resolution — it may not be at index 0
        # (the orchestrator sorts by marker_span start, skipping None-span units).
        for unit, cand in accepted:
            if unit.marker_span is None:
                return cand.resolved_text
        # Fallback: shouldn't happen (the any() above confirmed one exists)
        return accepted[0][1].resolved_text
    spans_and_texts = [
        (unit.marker_span, cand.resolved_text) for unit, cand in accepted
    ]
    return splice_all_resolutions(original, spans_and_texts)
