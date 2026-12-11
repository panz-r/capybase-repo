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
from enum import Enum

from capybase.patch_map.eligibility import EligibilityKind
from capybase.patch_map.residual import RESIDUAL_REASONS
from capybase.union_text import file_lines
from capybase.patch_map.transport import TransportPlan
from capybase.patch_map.types import span_bounds, span_lines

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
    residual_lines: dict[tuple, tuple[str, ...]],
) -> dict[str, str] | None:
    """The whole-commit reconstruction from pristine T.

    ``residual_lines`` maps each residual ``(path, change_id)`` to its
    resolver-provided resolution lines (RR36-07: never a bare id). Returns ``{path: new_text}`` or None on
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
                rep = residual_lines.get((fp.path, ch.change_id))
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
        t_lines = file_lines(text)  # RR36-04: the transport's axis
        if "\n".join(t_lines) + ("\n" if text.endswith("\n") else "") != text:
            return None  # the grid must round-trip byte-exactly
        # RR25-11: a span outside the file is corrupt, not EOF-
        # clamped — Python slicing silently clamps t_lines[0:98] on
        # a 2-line file, both the walk and _verify reproduce the
        # same clamped arithmetic, and the corruption certifies
        # itself. Non-empty: 1 <= a <= b <= len(t). Empty (an
        # insertion slot): b == a - 1 with 1 <= a <= len(t) + 1.
        n_t = len(t_lines)
        # collision checks: interval overlap OR duplicate empty spans
        seen_spans: set[tuple[int, int]] = set()
        for a1, b1, _r1, _c1 in edits:
            if a1 < 1:
                return None
            if b1 < a1:
                if b1 != a1 - 1 or a1 > n_t + 1:
                    return None
            elif b1 > n_t:
                return None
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
                else:
                    # RR-F-23: an empty span (k, k-1) strictly inside a
                    # non-empty region (a, b) — a < k <= b — drives the
                    # walk's cursor BACKWARD (pos passes b+1, then the
                    # insertion sets it back to k), re-emitting replaced
                    # lines. The boundary insertions are unambiguous and
                    # stay allowed: k == a sorts the empty FIRST (a clean
                    # pre-block insertion), k == b+1 splices exactly at
                    # the cursor (a clean post-block insertion).
                    if empty1:
                        k, na, nb = a1, a2, b2
                    else:
                        k, na, nb = a2, a1, b1
                    if na < k <= nb:
                        return None
        # the one forward pass
        edits.sort(key=lambda e: (e[0], e[1]))
        out: list[str] = []
        pos = 1
        for a, b, rep, _cid in edits:
            if a < pos:
                return None  # RR-F-23 belt: the cursor never moves back
            lo, hi = span_bounds(a, b)
            out.extend(t_lines[pos - 1:lo])
            out.extend(rep)
            pos = hi + 1
        out.extend(t_lines[pos - 1:])
        # the independent re-verification (never trust the walk)
        new_text = "\n".join(out) + ("\n" if text.endswith("\n") else "")
        n_lines = file_lines(new_text)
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
        if a < pos:
            return False  # RR-F-23 belt: the cursor never moves back
        lo, hi = span_bounds(a, b)
        expected.extend(t_lines[pos - 1:lo])
        expected.extend(rep)
        pos = hi + 1
    expected.extend(t_lines[pos - 1:])
    return expected == n_lines


def match_residual_units(evidence: list[dict],
                         units) -> dict[tuple, str] | None:
    """Correspondence between residual triples and git-derived units
    (P17b's wiring helper): a triple matches a unit of ITS OWN FILE —
    path agreement first (RR-N-66: the old content-only matching let a
    two-file side swap permute each file's resolution into the other's
    span, past both existing guards) — iff the unit's current side
    equals the triple's T-region AND its replayed side equals the
    triple's postimage, line-exactly. Whole-file units never match:
    their resolution IS the file and cannot splice into a localized
    span. Returns ``{(path, change_id): unit_id}``, or None when ANY
    residual triple has no unique match — the granularity escape
    hatch (a unit covering two changes, a change spanning part of a
    unit): the caller declines to the resolver's own file, which is
    always correct.

    RR36-07 (RF-726): keyed ``(path, change_id)`` — RR28-13/RR25-30's
    law at the join itself. change_ids embed the SOURCE path, so two
    groups sharing one (a rename away + a re-creation at the old path)
    mint the same id for different TARGET files; the flat inversion
    kept the last writer, the other file's unit read unmatched, and the
    only thing between that and a cross-file splice was the caller's
    completeness check, which states a different law."""
    by_unit: dict[str, list[tuple]] = {}
    for e in evidence:
        epath = e.get("path")
        matched = None
        for u in units:
            if getattr(u, "unit_kind", "") == "whole_file":
                continue  # the whole-file resolution is the FILE — a
                           # localized span cannot hold it
            if epath is not None and getattr(u, "path", None) != epath:
                continue  # never cross-match across files
            cur = tuple(file_lines(u.current.text or ""))
            rep = tuple(file_lines(u.replayed.text or ""))
            if cur == tuple(e["current"]) and rep == tuple(e["replayed"]):
                matched = u.unit_id
                break
            # RR14-02: diff3 refinement narrows the ACTIVE sides —
            # the residual triples are built on the plan's refined
            # spans, so a unit whose markers carry common flanks (the
            # refinement stripped them) matches on refined_sides, not
            # the raw marker text. Order is (current, base, replayed).
            refined = getattr(u, "refined_sides", None)
            if refined is not None:
                cur_ref = tuple(file_lines(refined[0] or ""))
                rep_ref = tuple(file_lines(refined[2] or ""))
                if cur_ref == tuple(e["current"]) and \
                        rep_ref == tuple(e["replayed"]):
                    matched = u.unit_id
                    break
        if matched is None:
            return None
        by_unit.setdefault(matched, []).append((epath, e["change_id"]))
    if any(len(ids) > 1 for ids in by_unit.values()):
        return None  # one unit, two regions: granularity mismatch
    return {key: uid for uid, keys in by_unit.items() for key in keys}


def _embedded_frame(
    inner_current: tuple[str, ...], inner_replayed: tuple[str, ...],
    outer_current: tuple[str, ...], outer_replayed: tuple[str, ...],
) -> tuple[tuple[str, ...], tuple[str, ...]] | None:
    """Where a narrower view of a conflict sits in a wider one: the lines
    the wider view carries before it and after it, when the narrow block
    lies at the same offset on both sides, between lines both sides
    share. None when it lies nowhere — or in more than one place."""
    hits: list[tuple[tuple[str, ...], tuple[str, ...]]] = []
    for k in range(len(outer_current) - len(inner_current) + 1):
        if tuple(outer_current[k:k + len(inner_current)]) != inner_current:
            continue
        if tuple(outer_replayed[k:k + len(inner_replayed)]) != inner_replayed:
            continue
        after = len(outer_current) - k - len(inner_current)
        if len(outer_replayed) - k - len(inner_replayed) != after:
            continue
        before_lines = tuple(outer_current[:k])
        after_lines = (tuple(outer_current[len(outer_current) - after:])
                       if after else ())
        if (tuple(outer_replayed[:k]) != before_lines
                or (after and tuple(outer_replayed[len(outer_replayed) - after:])
                    != after_lines)):
            continue
        hits.append((before_lines, after_lines))
    return hits[0] if len(hits) == 1 else None


def residual_resolution_lines(unit, resolution: str, current, replayed):
    """The resolver's resolution of one unit, placed in the frame of its
    residual triple — or None where no exact placement exists.

    A marker block's sides and the change the plan maps are two views of
    one conflict, and the resolution was written over the marker block.
    It covers the triple's span as it is only where the two views are
    the same lines. Where the unit matched the triple through its refined
    sides they differ, by the lines git's merge and merge-file --diff3
    disagree about — the lines both sides added alike:

    - the change is the wider view (git set those lines outside the
      markers): the target holds them around the marker block's place
      in the span, and the resolution goes between them. Spliced as it
      was, a one-line resolution took a four-line span and the file lost
      three lines the resolver had kept.
    - the markers are the wider view (they still carry flanks the
      refinement stripped): a resolution that still opens and closes with
      the flanks loses them, the target holding them outside the span;
      one written to the change's width is already in place; one carrying
      a single flank is neither, and has no exact placement.

    No such placement — or an ambiguous one — has no business in the
    span: None, and the caller declines to the resolver's own file.
    """
    raw_cur = tuple(file_lines(
        getattr(getattr(unit, "current", None), "text", None) or ""))
    raw_rep = tuple(file_lines(
        getattr(getattr(unit, "replayed", None), "text", None) or ""))
    cur, rep = tuple(current), tuple(replayed)
    lines = tuple(file_lines(resolution or ""))
    if raw_cur == cur and raw_rep == rep:
        return lines
    refined = getattr(unit, "refined_sides", None)
    if not refined or len(refined) != 3:
        return None
    ref_cur = tuple(file_lines(refined[0] or ""))
    ref_rep = tuple(file_lines(refined[2] or ""))
    inside = _embedded_frame(raw_cur, raw_rep, ref_cur, ref_rep)
    around = _embedded_frame(ref_cur, ref_rep, raw_cur, raw_rep)
    if inside is not None and around is None:
        before, after = inside
        return before + lines + after
    if around is not None and inside is None:
        before, after = around
        # A flank counts as carried only where there is one to carry: the
        # top of a frame with no lines before it is not a flank carried.
        opens = bool(before) and lines[:len(before)] == before
        closes = bool(after) and lines[len(lines) - len(after):] == after
        if not (opens or closes):
            return lines        # written to the change's width
        if opens == bool(before) and closes == bool(after):
            # every flank there is, carried and lost
            return lines[len(before):len(lines) - len(after)]
        # one of two flanks: the resolver's frame is neither the block's
        # nor the change's, and nothing says where the rest belongs
        return None
    return None


# ---------------------------------------------------------------------------
# P18: the obligation ledger + the accounting verifier. "Those two
# properties are more important than another hundred happy-path test
# fixtures. They make patch-map compositional." Patch obligations only
# — the generalized obligation graph stays out (the draft's scope).
# ---------------------------------------------------------------------------


class ObligationState(Enum):
    TRANSPORTED = "transported"            # APPLY, materialized from T
    SATISFIED = "satisfied"                # already in T, preserved
    RESOLVED_RESIDUAL = "resolved_residual"  # the resolver's output placed


@dataclass(frozen=True)
class PatchObligation:
    """One original primitive's account: what it was, where it maps in
    T, what lands there in the constructed candidate, and its terminal
    state. ``replacement`` is uniform across states — for SATISFIED it
    equals the postimage T's region already holds (the walk's no-op),
    which keeps the verifier one shape."""

    obligation_id: str
    path: str
    operation: str
    source_span: tuple[int, int]
    target_span: tuple[int, int]
    preimage: tuple[str, ...]
    postimage: tuple[str, ...]
    state: ObligationState
    replacement: tuple[str, ...] = ()


def obligations_from_plan(
    plan: TransportPlan,
    residual_lines: dict[tuple, tuple[str, ...]],
    mapped_by_path: dict[str, list] | None = None,
):
    """The ledger for one plan, or None when any change is blocking
    (the whole-commit boundary) or a residual lacks its resolution."""
    # RR28-13: keyed by (path, change_id), mirroring residual.py's
    # RR25-30 twin — per-file extractors assign per-file sequential
    # ids ("c0", "c1", ...), and the flat change_id keying let a
    # LATER file's "c0" silently overwrite an earlier file's
    # source_span (probe: two files' c0 obligations BOTH carried the
    # second file's span).
    source_spans: dict[tuple, tuple[int, int]] = {}
    for path, mcs in (mapped_by_path or {}).items():
        for mc in mcs:
            source_spans[(path, mc.change_id)] = (
                mc.source_span.start, mc.source_span.end)
    out: list[PatchObligation] = []
    for fp in plan.files:
        for ch in fp.changes:
            if ch.eligibility.kind is EligibilityKind.APPLY:
                state = ObligationState.TRANSPORTED
                rep = ch.postimage
            elif ch.eligibility.kind is EligibilityKind.SATISFIED:
                state = ObligationState.SATISFIED
                rep = ch.postimage
            elif ch.eligibility.reason in RESIDUAL_REASONS:
                rep = residual_lines.get((fp.path, ch.change_id))
                if rep is None:
                    return None
                state = ObligationState.RESOLVED_RESIDUAL
            else:
                return None  # blocking: no partial ledger exists
            out.append(PatchObligation(
                obligation_id=ch.change_id,
                path=fp.path,
                operation=ch.operation.value,
                # RR29-34: the join key is the change's OWN source
                # path (PlannedChange.source_path — the OLD path for
                # a rename, exactly what mapped_by_path keys by);
                # fp.path is the NEW path, and a rename's lookup
                # missed every key, shipping (0, 0) sentinels into
                # the P18 ledger. The fp.path key stays as the
                # fallback for same-path plans (the legacy join).
                source_span=source_spans.get(
                    (getattr(ch, "source_path", None) or fp.path,
                     ch.change_id),
                    source_spans.get((fp.path, ch.change_id), (0, 0))),
                target_span=(ch.target_span.start, ch.target_span.end),
                preimage=ch.preimage,
                postimage=ch.postimage,
                state=state,
                replacement=tuple(rep),
            ))
    if not out:
        return None  # nothing accountable (e.g. a group-level block:
        # unsupported groups contribute no change rows at all)
    return out


def verify_accounting(
    final_text: str, t_text: str, obligations: list[PatchObligation],
) -> bool:
    """The two compositional properties, checked independently of the
    writer:

    1. EXACTLY ONE TERMINAL STATE PER PRIMITIVE, never lost, dupli-
    cated, or silently overwritten: an independent forward rebuild of
    T under the ledger's edits must equal the installed candidate
    byte-for-byte (line-wise + trailing-newline convention) — any
    lost edit, duplicated block, or stomp breaks the equality.
    2. PRESERVATION: the rebuild IS T outside the declared regions,
    so equality proves target-only bytes survived.

    Collision-guarded: overlapping declared regions fail rather than
    trust an ambiguous rebuild."""
    if not obligations:
        return False
    ids = [o.obligation_id for o in obligations]
    if len(ids) != len(set(ids)):
        return False
    if "\r" in t_text:
        return False
    t_lines = file_lines(t_text)
    # RR25-11: span bounds against the real file (see the twin law
    # in construct_partial) and the SATISFIED pre-state — a
    # SATISFIED obligation's claim is that T ALREADY held its
    # replacement at the span ("already in T, preserved"); the
    # rebuild used to SPLICE the replacement in like a TRANSPORT,
    # so a T that never contained the postimage verified True
    # against a final text that merely applied it — a false
    # SATISFIED_BY claim certified onto the fabric. With the
    # pre-state checked, the splice is a verified no-op.
    n_t = len(t_lines)
    for o in obligations:
        a, b = o.target_span
        if a < 1:
            return False
        if b < a:
            if b != a - 1 or a > n_t + 1:
                return False
        elif b > n_t:
            return False
        if o.state == ObligationState.SATISFIED:
            if tuple(span_lines(t_lines, a, b)) != tuple(o.replacement):
                return False
    edits = [(o.target_span[0], o.target_span[1], o.replacement)
             for o in obligations]
    seen: set[tuple[int, int]] = set()
    for a1, b1, _r1 in edits:
        if (a1, b1) in seen:
            return False
        seen.add((a1, b1))
        for a2, b2, _r2 in edits:
            if (a1, b1) != (a2, b2) and not (b1 < a2 or b2 < a1):
                if b1 >= a1 and b2 >= a2:
                    return False  # overlapping non-empty regions
            # RR-F-23: an empty span strictly inside a non-empty region
            # (a < k <= b) drives the rebuild's cursor backward and
            # re-emits replaced lines — the shared walk arithmetic would
            # reproduce the same corruption on both sides of the
            # equality, so the collision must be rejected here.
            empty1, empty2 = b1 < a1, b2 < a2
            # RR15-48: two EMPTY spans anchored at the same boundary
            # (a1 == a2, different b coords) slipped every check — the
            # non-empty overlap needs b >= a, the asymmetric leg needs
            # exactly one empty, and `seen` only catches exact tuple
            # equality — so two concurrent insertions at one boundary
            # verified as unambiguous (probe pre-fix: True).
            if empty1 and empty2 and a1 == a2 \
                    and (a1, b1) != (a2, b2):
                # (a1 == a2 alone also matches the SELF-pair — every
                # single empty insertion would fail; distinct pairs only)
                return False  # concurrent insertions at one boundary
            if empty1 != empty2:
                if empty1:
                    k, na, nb = a1, a2, b2
                else:
                    k, na, nb = a2, a1, b1
                if na < k <= nb:
                    return False
    expected: list[str] = []
    pos = 1
    for a, b, rep in sorted(edits, key=lambda e: (e[0], e[1])):
        if a < pos:
            return False  # RR-F-23 belt: the cursor never moves back
        lo, hi = span_bounds(a, b)
        expected.extend(t_lines[pos - 1:lo])
        expected.extend(rep)
        pos = hi + 1
    expected.extend(t_lines[pos - 1:])
    if expected != file_lines(final_text):
        return False
    if t_text.endswith("\n") != final_text.endswith("\n"):
        return False
    # belt: each obligation's replacement is present in the final text
    final_lines = file_lines(final_text)
    for o in obligations:
        if o.replacement and not _contains_block(final_lines, o.replacement):
            return False
    return True


def _contains_block(lines: list[str], block: tuple[str, ...]) -> bool:
    n = len(block)
    for i in range(len(lines) - n + 1):
        if tuple(lines[i:i + n]) == tuple(block):
            return True
    return False
