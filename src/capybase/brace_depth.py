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
nothing about what either side meant: it names the unit whose region
disagrees, and the gate stays the judge.
"""
from __future__ import annotations


def net_brace_depth(text: str, language: str | None) -> int:
    """Opening minus closing braces outside strings and comments."""
    from capybase.verification import _mask_strings_and_comments

    if not (text or "").strip():
        return 0
    masked = _mask_strings_and_comments(text, language)
    return masked.count("{") - masked.count("}")


def depth_disagreements(accepted: list, language: str | None) -> list[tuple]:
    """``(index, arms_depth, region_depth)`` for every marker unit whose two
    arms AGREE on their net brace depth while the accepted region's depth
    differs — the shape that cannot splice balanced.

    An arm that is blank, or arms that disagree with each other (one side
    restructured the block's braces), leave the surrounding lines'
    expectation unknown and yield nothing. Whole-file units have no arms
    to appeal to."""
    out: list[tuple[int, int, int]] = []
    for i, (unit, cand) in enumerate(accepted or ()):
        if getattr(unit, "marker_span", None) is None:
            continue
        cur = getattr(getattr(unit, "current", None), "text", "") or ""
        rep = getattr(getattr(unit, "replayed", None), "text", "") or ""
        if not cur.strip() or not rep.strip():
            continue
        d_cur = net_brace_depth(cur, language)
        d_rep = net_brace_depth(rep, language)
        if d_cur != d_rep:
            continue
        d_got = net_brace_depth(getattr(cand, "resolved_text", "") or "",
                                language)
        if d_got != d_cur:
            out.append((i, d_cur, d_got))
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
