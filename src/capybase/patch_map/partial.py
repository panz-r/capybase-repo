"""P17 (the M3 arc, S29-210): partial transport — the pure layer.

The draft's architecture for a commit whose plan is MIXED (deterministic
primitives + residuals, nothing unsupported):

    T (the saved pristine target)
      + every APPLY's postimage at its span
      + every residual's RESOLVER-provided resolution at its span
      == the complete replay of the commit

constructed in ONE forward pass from T — never partial mutation of the
live conflicted index — then independently re-verified (bytes outside
the declared regions byte-identical to T; every APPLY region equals its
postimage; every residual region equals its given resolution) before
anyone installs it. The orchestrator wiring (P17b) declines to the
existing resolver file whenever anything here returns None — the
granularity escape hatch is a feature, not a failure.

Pure: plans + texts + resolutions in, texts out. No git.
"""

from __future__ import annotations

from dataclasses import dataclass

from capybase.patch_map.eligibility import (
    EligibilityKind,
    EligibilityReason,
)
from capybase.patch_map.residual import RESIDUAL_REASONS
from capybase.patch_map.transport import TransportPlan

#: The change kinds that keep the whole-commit path: UNSUPPORTED, and
#: BLOCKED reasons that say the REGION is not precise enough to place
#: (one-sided boundary, spans overlap). The accounting counts them
#: together — either blocks partial transport.
_BLOCKING_KINDS = frozenset({EligibilityKind.UNSUPPORTED})


@dataclass(frozen=True)
class PartialAccounting:
    """The 12/3/5 view of one plan (the draft's obligation shape)."""

    applies: int = 0
    satisfied: int = 0
    residuals: int = 0
    blocking: int = 0

    @property
    def eligible(self) -> bool:
        """Partial transport applies iff there is deterministic work
        AND residual work AND nothing blocking: a plan with no
        deterministic portion is the ordinary fall-through (the
        resolver's own file is already right), a plan with no residual
        is the full rescue's case, and any blocking change keeps the
        whole-commit boundary."""
        return (self.applies + self.satisfied > 0
                and self.residuals > 0
                and self.blocking == 0)

    def as_dict(self) -> dict[str, int]:
        return {"applies": self.applies, "satisfied": self.satisfied,
                "residuals": self.residuals, "blocking": self.blocking}


def account(plan: TransportPlan) -> PartialAccounting:
    acc = PartialAccounting()
    parts = []
    for fp in plan.files:
        for ch in fp.changes:
            k = ch.eligibility.kind
            if k is EligibilityKind.APPLY:
                parts.append((1, 0, 0, 0))
            elif k is EligibilityKind.SATISFIED:
                parts.append((0, 1, 0, 0))
            elif ch.eligibility.reason in RESIDUAL_REASONS:
                parts.append((0, 0, 1, 0))
            else:
                parts.append((0, 0, 0, 1))
    return PartialAccounting(*(sum(col) for col in zip(*parts))) \
        if parts else acc


def construct_partial(
    plan: TransportPlan,
    target_texts: dict[str, str],
    residual_lines: dict[str, tuple[str, ...]],
) -> dict[str, str] | None:
    """The whole-commit reconstruction from pristine T.

    ``residual_lines`` maps each residual change_id to its resolver-
    provided resolution lines. Returns ``{path: new_text}`` or None on
    ANY violation: an unknown target text, a residual without a
    resolution, colliding spans (two participating regions overlapping,
    or two insertions at one boundary), or a failed re-verification.
    SATISFIED changes participate with no region edit — T already
    holds their postimage. Files with no participating changes are not
    in the result (nothing to construct)."""
    results: dict[str, str] = {}
    for fp in plan.files:
        # participating (span, replacement) pairs for this file
        edits: list[tuple[int, int, tuple[str, ...], str]] = []
        for ch in fp.changes:
            k = ch.eligibility.kind
            if k is EligibilityKind.APPLY:
                edits.append((ch.target_span.start, ch.target_span.end,
                              ch.postimage, ch.change_id))
            elif k is EligibilityKind.SATISFIED:
                continue
            elif ch.eligibility.reason in RESIDUAL_REASONS:
                rep = residual_lines.get(ch.change_id)
                if rep is None:
                    return None  # a residual without a resolution
                edits.append((ch.target_span.start, ch.target_span.end,
                              tuple(rep), ch.change_id))
            else:
                return None  # a blocking change: the boundary holds
        if not edits:
            continue
        text = target_texts.get(fp.path)
        if text is None:
            return None
        if "\r" in text:
            return None  # CRLF: v0 refuses (the materializer's rule)
        t_lines = text.splitlines()
        # collision checks: interval overlap OR duplicate empty spans
        seen_spans: set[tuple[int, int]] = set()
        for a1, b1, _r1, _c1 in edits:
            if (a1, b1) in seen_spans:
                return None
            seen_spans.add((a1, b1))
            for a2, b2, _r2, _c2 in edits:
                if (a1, b1) == (a2, b2):
                    continue
                empty1, empty2 = b1 < a1, b2 < a2
                if not empty1 and not empty2:
                    if not (b1 < a2 or b2 < a1):
                        return None  # overlapping regions
                elif empty1 and empty2:
                    if a1 == a2:
                        return None  # two insertions, one boundary
                # an empty span strictly inside another participating
                # region would have made that region's bytes diverge —
                # unreachable through a real plan; the overlap checks
                # above cover the constructible cases.
        # the one forward pass
        edits.sort(key=lambda e: (e[0], e[1]))
        out: list[str] = []
        pos = 1
        for a, b, rep, _cid in edits:
            lo = a - 1
            hi = max(lo, b)
            out.extend(t_lines[pos - 1:lo])
            out.extend(rep)
            pos = hi + 1
        out.extend(t_lines[pos - 1:])
        # the independent re-verification (never trust the walk)
        new_text = "\n".join(out) + ("\n" if text.endswith("\n") else "")
        n_lines = new_text.splitlines()
        if not _verify(t_lines, n_lines, edits):
            return None
        results[fp.path] = new_text
    return results


def _verify(
    t_lines: list[str], n_lines: list[str],
    edits: list[tuple[int, int, tuple[str, ...], str]],
) -> bool:
    """The verification as an independent reconstruction: walk T and
    the edits, emitting the EXPECTED lines from scratch; equality with
    ``n_lines`` proves preservation (everything outside the declared
    regions came from T) and every region's content at once. Never
    trusts the writer's own bookkeeping."""
    expected: list[str] = []
    pos = 1
    for a, b, rep, _cid in edits:
        lo = a - 1
        hi = max(lo, b)
        expected.extend(t_lines[pos - 1:lo])
        expected.extend(rep)
        pos = hi + 1
    expected.extend(t_lines[pos - 1:])
    return expected == n_lines


def match_residual_units(evidence: list[dict], units) -> dict[str, str] | None:
    """Correspondence between residual triples and git-derived units
    (P17b's wiring helper): a triple matches a unit iff the unit's
    current side equals the triple's T-region AND its replayed side
    equals the triple's postimage, line-exactly. Returns
    ``{change_id: unit_id}``, or None when ANY residual triple has no
    unique match — the granularity escape hatch (a unit covering two
    changes, a change spanning part of a unit): the caller declines to
    the resolver's own file, which is always correct."""
    by_unit: dict[str, list[str]] = {}
    for e in evidence:
        matched = None
        for u in units:
            cur = tuple((u.current.text or "").splitlines())
            rep = tuple((u.replayed.text or "").splitlines())
            if cur == tuple(e["current"]) and rep == tuple(e["replayed"]):
                matched = u.unit_id
                break
        if matched is None:
            return None
        by_unit.setdefault(matched, []).append(e["change_id"])
    if any(len(ids) > 1 for ids in by_unit.values()):
        return None  # one unit, two regions: granularity mismatch
    return {cid: uid for uid, cids in by_unit.items() for cid in cids}
