"""P15 (the M3 arc, S29-210): the micro-three-way composer.

The deterministic half of residualization — and ONLY the provable
half. Given one :class:`~capybase.patch_map.residual.MappedConflict`
triple (P = base/preimage, T = current/mapped target region, R =
replayed/postimage), derive the two transformations

    δupstream = P → T
    δreplay   = P → R

and answer ONE of:

    COMPOSED   the footprints of the two scripts on P are disjoint —
               both apply, order-free (the draft's commutation case:
               "that should never reach an LLM")
    SATISFIED  T already realizes R's transformation (T == R — the
               pipeline's gate usually catches this first; the
               composer's standalone contract covers it anyway)
    RESIDUAL   anything else — same line, overlapping runs, or two
               insertions at the same boundary (concurrent insertion
               is P16's ordering problem, NEVER chosen here)

Line-level, pure, no git. The block correspondence comes from the
same Myers LCS the mapper owns; blocks are maximal unmatched segments
between consecutive matched pairs. Disjointness is the ONLY
composition authority: a block's P-footprint is the closed interval of
base lines it replaces (a pure insertion's footprint is empty, at a
boundary); footprints may not share a base line, and two empty
footprints may not share a boundary.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from capybase.patch_map.lcs import DiffBudgetExceeded, map_lines
from capybase.patch_map.residual import MappedConflict


class ComposeVerdict(Enum):
    COMPOSED = "composed"
    SATISFIED = "satisfied"
    RESIDUAL = "residual"


class ComposeReason(Enum):
    DISJOINT = "disjoint"
    EQUIVALENT = "equivalent"
    OVERLAP = "overlap"
    CONCURRENT_INSERTION = "concurrent_insertion"
    BUDGET = "diff_budget_exceeded"


@dataclass(frozen=True)
class Composed:
    """The composer's answer for one triple.

    ``lines`` carries the composed region iff the verdict is COMPOSED
    (for SATISFIED the region already stands; for RESIDUAL there is
    nothing to say — the triple goes to the bridge unchanged)."""

    verdict: ComposeVerdict
    reason: ComposeReason
    lines: tuple[str, ...] = ()


def _blocks(
    pairs: list[tuple[int, int]], n_p: int, n_q: int,
) -> list[tuple[int, int, int, int]]:
    """Maximal changed segments between consecutive matches: inclusive
    0-based ``(p_a, p_b, q_a, q_b)`` where either side may be empty
    (``p_b < p_a`` = a pure insertion at boundary ``p_a``)."""
    blocks: list[tuple[int, int, int, int]] = []
    prev_p = prev_q = -1
    for i, j in [*pairs, (n_p, n_q)]:
        if i > prev_p + 1 or j > prev_q + 1:
            blocks.append((prev_p + 1, i - 1, prev_q + 1, j - 1))
        prev_p, prev_q = i, j
    return blocks


def _conflict(u: tuple[int, int], v: tuple[int, int]) -> bool:
    """Do two P-footprints (inclusive ``(a, b)``; ``b < a`` = a pure
    insertion at boundary ``a``) forbid deterministic composition?"""
    ua, ub = u
    va, vb = v
    u_empty, v_empty = ub < ua, vb < va
    if u_empty and v_empty:
        return ua == va           # two insertions, same boundary
    if u_empty:
        ua, ub, va, vb = va, vb, ua, ub   # normalize: v is the empty one
    if v_empty:
        # insertion at boundary va sits between P[va-1] and P[va]:
        # strictly inside [ua..ub] iff ua < va <= ub
        return ua < va <= ub
    return not (ub < va or vb < ua)       # shared base line


def compose_triple(mc: MappedConflict) -> Composed:
    """The provable composition of one mapped triple — or the honest
    refusal. Never orders, never heuristics; the bridge (P16) receives
    whatever this leaves residual."""
    p, t, r = mc.base, mc.current, mc.replayed
    if tuple(t) == tuple(r):
        return Composed(ComposeVerdict.SATISFIED, ComposeReason.EQUIVALENT)
    try:
        up = _blocks(map_lines(list(p), list(t)), len(p), len(t))
        rp = _blocks(map_lines(list(p), list(r)), len(p), len(r))
    except DiffBudgetExceeded:
        return Composed(ComposeVerdict.RESIDUAL, ComposeReason.BUDGET)
    for u in up:
        for v in rp:
            if _conflict((u[0], u[1]), (v[0], v[1])):
                reason = (ComposeReason.CONCURRENT_INSERTION
                          if (u[1] < u[0] and v[1] < v[0])
                          else ComposeReason.OVERLAP)
                return Composed(ComposeVerdict.RESIDUAL, reason)
    # Disjoint: one order-free forward walk over P's lines, emitting
    # each side's replacement blocks at their own footprints.
    tagged = sorted(
        [(a, b, tuple(t[c:d + 1])) for a, b, c, d in up]
        + [(a, b, tuple(r[c:d + 1])) for a, b, c, d in rp],
        key=lambda blk: (blk[0], blk[1]))
    out: list[str] = []
    pos = 0
    for a, b, repl in tagged:
        out.extend(p[pos:a])
        out.extend(repl)
        pos = max(pos, b + 1)
    out.extend(p[pos:])
    return Composed(ComposeVerdict.COMPOSED, ComposeReason.DISJOINT,
                    tuple(out))
