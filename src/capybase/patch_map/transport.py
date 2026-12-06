"""The pure transport planner and materializer (P9).

STILL no Git mutation: `plan_transport` folds parsed change groups
through the support and eligibility gates into a whole-commit verdict
(TRANSPORTABLE only when EVERY primitive is APPLY or SATISFIED —
9 safe + 1 blocked = do nothing, per the design), and `materialize`
turns an accepted plan into result texts by FORWARD CONSTRUCTION from
the target lines (preservation provable by construction; never
top-down offset adjustment).

The plan is SELF-CONTAINED — per change it carries the preimage and
postimage lines (with audit hashes) — so materialization re-verifies
preconditions against the CURRENT target and builds the result without
re-deriving anything.

The proof obligations pinned in tests: effect completeness, target
preservation, precondition consistency (APPLY re-verifies its
preimage at materialization time — stale plans are never trusted),
identity (T==S => the result is S'), idempotence (transport against
the result -> all SATISFIED, bytes unchanged), determinism.
"""

from __future__ import annotations

import hashlib
from capybase.union_text import file_lines
from dataclasses import dataclass
from enum import Enum

from capybase.patch_map.eligibility import (
    Eligibility,
    EligibilityKind,
    EligibilityReason,
    classify_eligibility,
    is_supported,
)
from capybase.patch_map.types import (
    ChangeGroup,
    ChangeOp,
    MappedChange,
    Span,
    span_bounds,
)


class TransportVerdict(Enum):
    TRANSPORTABLE = "transportable"
    INELIGIBLE_WHOLE_COMMIT = "ineligible_whole_commit"


def _lines_hash(lines: tuple[str, ...] | list[str]) -> str:
    # RR61-05: surrogatepass (the R66-IC1 injective-on-text hash law,
    # mechanism_attempt's cured _digest the precedent one family
    # over) — the hunk lines are carrier-faithful since the fifth
    # byte-fidelity wave; the strict seat raised at PLAN BUILD for
    # any carrier hunk, and the whole constructed-content rescue
    # tier (guarded fail-open everywhere) silently declined for
    # exactly the files the wave exists to rescue.
    return hashlib.sha256(
        "\n".join(lines).encode("utf-8",
                                "surrogatepass")).hexdigest()[:16]


@dataclass(frozen=True)
class PlannedChange:
    change_id: str
    source_path: str
    target_span: Span
    operation: ChangeOp
    eligibility: Eligibility
    preimage: tuple[str, ...]
    postimage: tuple[str, ...]
    preimage_hash: str
    postimage_hash: str


@dataclass(frozen=True)
class FilePlan:
    path: str
    changes: tuple[PlannedChange, ...]
    applies: int
    satisfied: int


@dataclass(frozen=True)
class TransportPlan:
    commit: str
    target: str
    files: tuple[FilePlan, ...]
    verdict: TransportVerdict
    reject_reason: EligibilityReason | None = None

    def counts(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for fp in self.files:
            for ch in fp.changes:
                k = ch.eligibility.kind.value
                counts[k] = counts.get(k, 0) + 1
        return counts


def plan_transport(
    groups: list[ChangeGroup],
    mapped_by_path: dict[str, list[MappedChange]],
    target_texts: dict[str, str],
    *,
    commit: str = "",
    target: str = "",
) -> TransportPlan:
    """The whole-commit plan: TRANSPORTABLE only when every primitive
    of every group is APPLY or SATISFIED (effect completeness by
    construction); any UNSUPPORTED/BLOCKED -> INELIGIBLE_WHOLE_COMMIT
    with the first blocking reason. ``target_texts`` maps paths to the
    target BLOB TEXTS (the draft's target_blobs) — the line split is
    the planner's job, never the caller's: a str slices as characters,
    and a caller pre-splitting wrongly would silently mis-map."""
    files: list[FilePlan] = []
    blocking: Eligibility | None = None
    for group in groups:
        src_path = group.old_path or group.new_path or ""
        mapped = mapped_by_path.get(src_path, [])
        # RR15-07: effect-completeness guard — zip silently truncates a
        # short mapped list, and a MISSING dict entry yields an empty
        # one; either way unseen changes would make the commit read
        # TRANSPORTABLE with nothing planned for them (probe: a group
        # with changes and no mapping entry -> TRANSPORTABLE, no plan).
        # The mapper's contract is 1:1 (classifier emits one stub per
        # change even when unmapped); any mismatch blocks the commit.
        if len(group.changes) != len(mapped):
            if blocking is None:
                blocking = Eligibility(
                    EligibilityKind.UNSUPPORTED,
                    EligibilityReason.FILE_MAPPING_UNSUPPORTED)
        target_lines = file_lines(target_texts.get(group.new_path or src_path)
                                  or "")
        # THE GROUP-LEVEL UNSUPPORTED CLASSES block BEFORE the change
        # loop: a binary-only (or mode-only, or empty-created) commit
        # has NO line changes, so the per-change gates would never fire
        # and the verdict would read TRANSPORTABLE with nothing done —
        # the effect-completeness hole. One unsupported group -> the
        # whole commit takes the normal replay path (the draft's rule).
        group_blocking: Eligibility | None = None
        if group.binary:
            group_blocking = Eligibility(EligibilityKind.UNSUPPORTED,
                                         EligibilityReason.BINARY)
        elif group.created or group.deleted:
            group_blocking = Eligibility(EligibilityKind.UNSUPPORTED,
                                         EligibilityReason.CREATE_DELETE)
        elif not group.changes:
            group_blocking = Eligibility(EligibilityKind.UNSUPPORTED,
                                         EligibilityReason.MODE_CHANGE)
        if group_blocking is not None and blocking is None:
            blocking = group_blocking
        planned: list[PlannedChange] = []
        applies = satisfied = 0
        group_blocking: Eligibility | None = None
        for hc, mc in zip(group.changes, mapped):
            sup = is_supported(mc, group)
            if sup.kind is EligibilityKind.UNSUPPORTED:
                if group_blocking is None:
                    group_blocking = sup
            else:
                elig = classify_eligibility(mc, hc, target_lines)
                if elig.kind is EligibilityKind.BLOCKED and \
                        group_blocking is None:
                    group_blocking = elig
                if elig.kind is EligibilityKind.APPLY:
                    applies += 1
                elif elig.kind is EligibilityKind.SATISFIED:
                    satisfied += 1
            planned.append(PlannedChange(
                change_id=mc.change_id,
                source_path=mc.source_path,
                # RF-759/RR38-30: the ONE unmapped-span sentinel is
                # (0, 0) — the checker's own span-less contract. The
                # old fabricated (1, 0) anchor reached the checker as
                # a USABLE head-of-file site, and unplaceable
                # obligations were certified against the file head
                # (one occurrence near line 1 is precisely the
                # lookalike class the span-less law declines).
                target_span=mc.target_span or Span(0, 0),
                operation=hc.op,
                eligibility=(sup if sup.kind is EligibilityKind.UNSUPPORTED
                             else elig),
                preimage=tuple(hc.deleted_lines),
                postimage=tuple(hc.inserted_lines),
                preimage_hash=_lines_hash(hc.deleted_lines),
                postimage_hash=_lines_hash(hc.inserted_lines),
            ))
        files.append(FilePlan(
            path=group.new_path or src_path,
            changes=tuple(planned), applies=applies, satisfied=satisfied))
        if group_blocking is not None and blocking is None:
            blocking = group_blocking
    # RR15-08: collision checking is a PLANNING invariant, not a
    # materialization surprise — the collision test lived only inside
    # materialize(), so overlapping APPLY spans (or duplicated
    # insertion points) read TRANSPORTABLE and the accounting trusted
    # a plan that could never construct.
    if blocking is None:
        all_applies = [
            (fp.path, ch.target_span)
            for fp in files
            for ch in fp.changes
            if ch.eligibility.kind is EligibilityKind.APPLY
        ]
        collision = _check_collisions(all_applies)
        if collision is not None:
            blocking = collision
    verdict = (TransportVerdict.TRANSPORTABLE if blocking is None
               else TransportVerdict.INELIGIBLE_WHOLE_COMMIT)
    return TransportPlan(commit=commit, target=target, files=tuple(files),
                         verdict=verdict,
                         reject_reason=blocking.reason if blocking else None)


def _plan_changes_for(plan: TransportPlan, path: str) -> list[PlannedChange]:
    for fp in plan.files:
        if fp.path == path:
            return list(fp.changes)
    return []


def _check_collisions(
    applies: list[tuple[str, Span]],
) -> Eligibility | None:
    """Two APPLY operations at the same insertion boundary or on
    overlapping regions -> BLOCKED (ordering semantics deferred).
    Empty spans are insertion POINTS: a duplicated point, or a point
    strictly inside another change's region, collides. RR-N-33: the
    BOUNDARY insertions are unambiguous and stay allowed — an empty
    span (k, k-1) immediately BEFORE a region (a, b) (k == a) or
    immediately AFTER it (k == b+1) touches the block without
    entering it; only a < k <= b collides (partial.py's own law —
    the point form is plo < point < phi, with point = k - 1)."""
    regions: list[tuple[str, int, int]] = []
    points: list[tuple[str, int]] = []
    for path, span in applies:
        if span.is_empty:
            point = span.start - 1
            for ppath, plo, phi in regions:
                if ppath == path and plo < point < phi:
                    return Eligibility(
                        EligibilityKind.BLOCKED,
                        EligibilityReason.TARGET_SPANS_OVERLAP)
            for ppath, ppoint in points:
                if ppath == path and ppoint == point:
                    return Eligibility(
                        EligibilityKind.BLOCKED,
                        EligibilityReason.TARGET_SPANS_OVERLAP)
            points.append((path, point))
        else:
            lo, hi = span.start - 1, span.end
            for ppath, plo, phi in regions:
                if ppath == path and lo < phi and plo < hi:
                    return Eligibility(
                        EligibilityKind.BLOCKED,
                        EligibilityReason.TARGET_SPANS_OVERLAP)
            for ppath, ppoint in points:
                if ppath == path and lo < ppoint < hi:
                    return Eligibility(
                        EligibilityKind.BLOCKED,
                        EligibilityReason.TARGET_SPANS_OVERLAP)
            regions.append((path, lo, hi))
    return None


def materialize(
    plan: TransportPlan,
    target_texts: dict[str, str],
    target_bytes: dict[str, bytes],
) -> dict[str, str] | None:
    """Forward construction from the target lines. Re-verifies every
    APPLY's preimage against the CURRENT target (stale plans are never
    trusted) and rejects collisions; returns {path: new_text} for the
    files with APPLY changes (an EMPTY dict for a fully-SATISFIED
    commit — nothing to write), or None on any violation.
    ``target_texts`` maps paths to the target BLOB TEXTS."""
    if plan.verdict is not TransportVerdict.TRANSPORTABLE:
        return None
    results: dict[str, str] = {}
    for fp in plan.files:
        if fp.applies == 0:
            continue
        path = fp.path
        target_text = target_texts.get(path)
        target_raw = target_bytes.get(path)
        if target_text is None or target_raw is None:
            return None
        if "\r" in target_text:
            return None  # non-uniform/CRLF endings: v0 refuses
        target_lines = file_lines(target_text)
        # RR36-04's tripwire: the grid must round-trip the target byte-
        # exactly, or the rejoin below would rewrite bytes no edit touched
        if ("\n".join(target_lines)
                + ("\n" if target_text.endswith("\n") else "")) != target_text:
            return None
        changes = [ch for ch in fp.changes
                   if ch.eligibility.kind is EligibilityKind.APPLY]
        if not changes:
            continue
        # PRECONDITION CONSISTENCY: re-verify every APPLY's preimage
        # against the CURRENT target lines (never trust a stale plan)
        for ch in changes:
            # RR18-60: start 0 must not wrap — a negative slice bound
            # reads from the file's END (the empty-preimage insertion
            # then passed the bogus check and the forward walk
            # DUPLICATED the whole file: probe 'l1\nl2\nhdr\nl1\nl2\nl3\n').
            # The bounds are span_bounds', clamped; the walk below reads
            # the same ones.
            lo, hi = span_bounds(ch.target_span.start, ch.target_span.end)
            if target_lines[lo:hi] != list(ch.preimage):
                return None
        collision = _check_collisions(
            [(path, ch.target_span) for ch in changes])
        if collision is not None:
            return None
        # FORWARD CONSTRUCTION: the preserved target lines flow through,
        # each APPLY's postimage materialized at its mapped position.
        # RR-N-33: the (start, end) key — partial.py's own — puts an
        # empty span (k, k-1) BEFORE a replacement (k, b) at the same
        # start (the clean pre-block insertion the boundary law now
        # permits); start-only ordering left the pair in input order
        # and a replacement-first walk would slice empty at prev > s0
        # (silent corruption — transport's walk has no cursor-backward
        # guard).
        ordered = sorted(
            changes,
            key=lambda ch: (ch.target_span.start,
                            ch.target_span.end))
        out: list[str] = []
        prev = 0
        for ch in ordered:
            s0, e0 = span_bounds(ch.target_span.start, ch.target_span.end)
            out.extend(target_lines[prev:s0])
            out.extend(ch.postimage)
            prev = e0
        out.extend(target_lines[prev:])
        # RR18-60's second leg (RF-193): an EMPTY target carries no
        # newline convention to preserve — the insertion's lines are
        # the whole file, and POSIX/git convention terminates the
        # last line (probe pre-fix: inserting into b'' produced
        # 'hdr\nl1' with no trailing newline). A target that
        # deliberately lacks one keeps lacking it.
        trailing = target_raw.endswith(b"\n") or not target_raw
        results[path] = "\n".join(out) + ("\n" if out and trailing else "")
    return results
