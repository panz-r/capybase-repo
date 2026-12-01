"""Conflict-shape normalization for retrieval + exact reuse (#9 steps 4/5).

A "conflict shape" is a content-agnostic fingerprint of HOW a conflict is
structured: how many lines each side added/removed/changed vs base, and the
overall edit structure. Two conflicts with the same shape (e.g. both "each side
appends one distinct line") are structurally equivalent even if their text
differs — which is exactly what exact reuse (#9 step 4) and same-shape retrieval
explanation (#9 step 5) need to reason about.

This is deliberately NOT a hash of the text itself (that would only match
identical conflicts). It's a hash of the SHAPE: a compact representation of the
per-side edit opcodes normalized so whitespace/cosmetic differences don't
distinguish structurally-identical conflicts.
"""

from __future__ import annotations

import hashlib
import re
from typing import Any

_WS_RE = re.compile(r"\s+")


def _normalize(text: str) -> str:
    """Normalize whitespace WITHIN each line, preserving line boundaries.

    Cosmetic reformatting (extra spaces, trailing whitespace) shouldn't change
    the shape, but NEWLINES must be preserved — the shape is defined by per-line
    edit counts, and collapsing newlines would erase the structure (a 2-line
    append would look identical to a 1-line modify).
    """
    if not text:
        return ""
    # RR24-01: splitlines() — split("\n") manufactured a PHANTOM
    # trailing "" for every POSIX-terminated buffer ("a\n" read as
    # 2 lines, an empty file "\n" as 2), so an extraction pathway
    # whose slice carried the trailing newline against one that
    # didn't counted a phantom add/remove line and the SAME edit
    # hashed apart. Interior blank lines are still LINES (RR17-32's
    # law — splitlines keeps every line the buffer actually has;
    # only the trailing artifact collapses).
    # RR38-38: the PHYSICAL axis — the pipeline's views (exact_reuse,
    # common_spans, plan_simulate) all split("\n"); splitlines
    # manufactured phantom breaks on \x0c/\x1c/U+2028 and identical-
    # shape siblings missed reuse/pattern hits.
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()   # RR24-01: the trailing terminator is not a line
    return "\n".join(_WS_RE.sub(" ", ln.strip()) for ln in lines)


def _side_shape(base_norm: str, side_norm: str) -> tuple[int, int, int]:
    """The (added, removed, changed) line counts of a side vs base.

    Uses histogram diff on the normalized lines (cheap; the sides are small blocks).
    ``added`` = lines in side not in base; ``removed`` = base lines not in side;
    ``changed`` = replace-opcode pairs. These three numbers capture the edit
    structure independent of the actual content.
    """
    from capybase.diff import line_matcher

    if not side_norm and not base_norm:
        return (0, 0, 0)
    # RR24-01: splitlines() on both sides — no phantom trailing ""
    # (an asymmetric trailing newline between base and a side read
    # as a +/-1 line edit that no extraction pathway difference
    # should see).
    b_lines = base_norm.splitlines() if base_norm else []
    s_lines = side_norm.splitlines() if side_norm else []
    sm = line_matcher(b_lines, s_lines)
    added = removed = changed = 0
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "insert":
            added += j2 - j1
        elif tag == "delete":
            removed += i2 - i1
        elif tag == "replace":
            d_b = i2 - i1
            d_s = j2 - j1
            # The paired portion is the min; excess goes to add/remove.
            paired = min(d_b, d_s)
            changed += paired
            if d_s > d_b:
                added += d_s - d_b
            elif d_b > d_s:
                removed += d_b - d_s
    return (added, removed, changed)


def conflict_shape_hash(
    *, base: str, current: str, replayed: str
) -> str:
    """A short hash of a conflict's structural shape (#9 steps 4/5).

    The shape = (current side's added/removed/changed, replayed side's
    added/removed/changed) computed against the normalized base. Two conflicts
    hash the same iff both sides edit base in the same line-count structure,
    regardless of the actual content. Returns a 12-char hex digest (short is
    fine — collisions across the same path/language are vanishingly unlikely and
    the candidate re-validation is the backstop).
    """
    base_n = _normalize(base)
    cur_shape = _side_shape(base_n, _normalize(current))
    rep_shape = _side_shape(base_n, _normalize(replayed))
    from capybase.carrier import carrier_key
    blob = f"cur={cur_shape}|rep={rep_shape}"
    return hashlib.sha1(carrier_key(blob)).hexdigest()[:12]


def shape_for_unit(unit: Any) -> str:
    """Convenience: compute the conflict shape from a ConflictUnit."""
    base = getattr(getattr(unit, "base", None), "text", "") or ""
    current = getattr(getattr(unit, "current", None), "text", "") or ""
    replayed = getattr(getattr(unit, "replayed", None), "text", "") or ""
    return conflict_shape_hash(base=base, current=current, replayed=replayed)
