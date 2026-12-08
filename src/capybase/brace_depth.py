"""The net brace depth of a conflict region against its arms' agreement.

php-history-0037: both arms of a block left it at net brace depth +2 (they
open an ``if {`` and an inner ``if {`` that the three lines AFTER the block
close); the model's region was self-contained at 0, so those lines
over-closed and the whole-file coherence check failed on a line outside
the unit. The failure read as context-owned, the ladder re-asked nothing,
and the repair rungs had a weave they could not explain.

When both arms agree on their net depth, the lines around the block are
known to expect exactly that much from the region; a region with another
net depth cannot sit between them balanced. This states that fact and
nothing about what either side meant.

Two readers. The whole-file repair names by it the unit whose region
disagrees, and the gate stays the judge. The unit validation
(``verification.BraceDepthValidator``) refuses an answer on it where the
answer stands, on the whole-file brace gate's own terms — a unit gate
that could not see the slip passed php-history-0095 and fmt-history-0005.
"""
from __future__ import annotations


def net_brace_depth(text: str, language: str | None) -> int:
    """Opening minus closing braces outside strings and comments."""
    from capybase.verification import _mask_strings_and_comments

    if not (text or "").strip():
        return 0
    masked = _mask_strings_and_comments(text, language)
    return masked.count("{") - masked.count("}")


def agreed_arms_depth(unit, language: str | None) -> int | None:
    """The net brace depth both arms of a marker unit leave the block at,
    when they agree on it. ``None`` otherwise.

    An arm that is blank, or arms that disagree with each other (one side
    restructured the block's braces), leave the surrounding lines'
    expectation unknown and yield nothing. Whole-file units have no arms
    to appeal to. The text's depths alone: whether the brace counter can
    be trusted on the file is the caller's to establish."""
    if getattr(unit, "marker_span", None) is None:
        return None
    cur = getattr(getattr(unit, "current", None), "text", "") or ""
    rep = getattr(getattr(unit, "replayed", None), "text", "") or ""
    if not cur.strip() or not rep.strip():
        return None
    d_cur = net_brace_depth(cur, language)
    if d_cur != net_brace_depth(rep, language):
        return None
    return d_cur


def depth_disagreements(accepted: list, language: str | None) -> list[tuple]:
    """``(index, arms_depth, region_depth)`` for every marker unit whose two
    arms AGREE on their net brace depth while the accepted region's depth
    differs — the shape that cannot splice balanced."""
    out: list[tuple[int, int, int]] = []
    for i, (unit, cand) in enumerate(accepted or ()):
        d_arms = agreed_arms_depth(unit, language)
        if d_arms is None:
            continue
        d_got = net_brace_depth(getattr(cand, "resolved_text", "") or "",
                                language)
        if d_got != d_arms:
            out.append((i, d_arms, d_got))
    return out


def depth_feedback(arms_depth: int, region_depth: int) -> str:
    """The failure handed to the unit's re-resolve, in the gate's own
    words: what the region does against what the block's surroundings
    expect."""
    return (
        f"splice coherence: this region's net brace depth is "
        f"{region_depth:+d} but both sides leave the block at "
        f"{arms_depth:+d}; the lines after the block close what the block "
        f"opens — keep the region's net depth at {arms_depth:+d}")
