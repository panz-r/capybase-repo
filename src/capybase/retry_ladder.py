"""R5 (sprint-23): alternate-presentation retry ladder.

The pre-R5 measurement (prompt similarity 0.85-0.95 across
retries, presentation static) is history: ``retry_profile_variant``
rotates the presentation per retry at production (the engine and the
orchestrator's retry sites). R5 rotates the PRESENTATION along
the calibrated prompt-factor axes on each retry, simultaneously with
the accumulated feedback (CEGIS × presentation).

The ladder reuses the existing PromptProfile machinery — no new
renderers. Each attempt gets a profile variant; the axes rotate:
  attempt 1: side_ordering flipped (CURRENT_FIRST ↔ BASE_FIRST)
  attempt 2: output_layout changed (JSON_V6 ↔ MARKDOWN_CODE)
  attempt 3: instruction_position changed (BOTTOM ↔ TOP_HEAVY)
  attempts 4+: the cumulative corners (RR17-58) — so+ol, so+ip,
  ol+ip, so+ol+ip, then the cycle wraps (RR23-35: the SEVEN
  non-base corners before any repeat — the BASE presentation is
  never re-served as a retry corner; no two consecutive attempts
  share a presentation)
"""
from __future__ import annotations

from capybase.prompt_profile import (
    InstructionPosition,
    OutputLayout,
    PromptProfile,
    SideOrdering,
)


def retry_profile_variant(base_profile: PromptProfile, attempt: int) -> PromptProfile:
    """Return a profile variant for the given retry attempt.

    attempt 0 returns the calibrated default (no change).
    attempt 1+ rotates one orthogonal axis per attempt, drawing from
    the same palette the calibration DOE explored (every point is
    known-parseable — the parser handles both levels of each axis)."""
    if attempt <= 0:
        return base_profile

    if attempt == 1:
        # Flip side ordering — anchoring effects are real for small models
        new_so = (SideOrdering.BASE_FIRST
                  if base_profile.side_ordering == SideOrdering.CURRENT_FIRST
                  else SideOrdering.CURRENT_FIRST)
        return base_profile.with_variant(side_ordering=new_so)
    elif attempt == 2:
        # Change output layout (json ↔ markdown-code)
        new_ol = (OutputLayout.MARKDOWN_CODE
                  if base_profile.output_layout == OutputLayout.JSON_V6
                  else OutputLayout.JSON_V6)
        return base_profile.with_variant(output_layout=new_ol)
    elif attempt == 3:
        # Change instruction position (bottom ↔ top-heavy)
        new_ip = (InstructionPosition.TOP_HEAVY
                  if base_profile.instruction_position == InstructionPosition.BOTTOM
                  else InstructionPosition.BOTTOM)
        return base_profile.with_variant(instruction_position=new_ip)

    # RR17-58: attempts 4+ cycle the palette CUMULATIVELY — the
    # three axes span 8 corners and the single-axis ladder explored
    # only 3 of them, so every attempt past 3 used to repeat
    # attempt 3's presentation byte-for-byte (the exact 'retry
    # buys nothing' condition this module exists to remove, reborn
    # one floor up). RR23-35: the cycle is the SEVEN non-base
    # corners (so, ol, ip, then the combos) then wraps — base's
    # corner was already consumed by attempt 0 itself, so the old
    # 8-slot cycle re-presented the EXACT failed base at attempt 8,
    # the one retry that buys nothing BY CONSTRUCTION; wrapping
    # after seven repeats a VARIANT corner (a fresh sample at a
    # different presentation), never the unrotated base. No two
    # consecutive attempts share a presentation, and all seven
    # variants are visited before any repeats.
    _CORNER_ORDER = (1, 2, 4, 3, 5, 6, 7)  # masks: so, ol, ip,
    #                                       # then the combos
    mask = _CORNER_ORDER[(attempt - 1) % len(_CORNER_ORDER)]
    prof = base_profile
    if mask & 1:
        prof = retry_profile_variant(prof, 1)
    if mask & 2:
        prof = retry_profile_variant(prof, 2)
    if mask & 4:
        prof = retry_profile_variant(prof, 3)
    return prof
