"""Transport eligibility (P8): MAY this edit be applied mechanically?

The second domain, deliberately separate from mapping (S29-190): a
MappedChange says WHERE; eligibility compares the mapped target REGION
against both sides of the original change and says whether the edit
can be applied as-is.

TWO GATES, counted separately by the funnel (S29-190c):
- SUPPORT (scope, deterministic): is this op/mapping combination in
  v1's transport scope at all? REPLACE/DELETE/INSERT with a defined
  target region — EXACT or TWO_SIDED_ANCHOR — are supported; one-sided
  mappings, binary files, creations/deletions, mode-only groups are
  UNSUPPORTED with a reason code.
- ELIGIBILITY (comparison, for supported changes): region == preimage
  -> APPLY; region == postimage -> SATISFIED; else BLOCKED. The
  preimage is the deleted lines, the postimage the inserted lines (an
  insertion's preimage is the empty interval, a deletion's postimage
  is empty — the uniform rule covers all three ops).
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from capybase.patch_map.types import (
    ChangeGroup,
    ChangeOp,
    MappingKind,
    MappedChange,
    span_lines,
)


class EligibilityKind(Enum):
    APPLY = "apply"
    SATISFIED = "satisfied"
    BLOCKED = "blocked"
    UNSUPPORTED = "unsupported"


class EligibilityReason(Enum):
    TARGET_MATCHES_PREIMAGE = "target_matches_preimage"
    TARGET_MATCHES_POSTIMAGE = "target_matches_postimage"
    TARGET_DIVERGED = "target_diverged"
    INSERTION_SLOT_OCCUPIED = "insertion_slot_occupied"
    TARGET_SPANS_OVERLAP = "target_spans_overlap"
    ONE_SIDED_BOUNDARY = "one_sided_boundary"
    NOT_UNIQUELY_LOCATABLE = "not_uniquely_locatable"
    FILE_MAPPING_UNSUPPORTED = "file_mapping_unsupported"
    BINARY = "binary"
    MODE_CHANGE = "mode_change"
    CREATE_DELETE = "create_delete"
    DIFF_BUDGET_EXCEEDED = "diff_budget_exceeded"
    FINAL_NEWLINE_FLIP = "final_newline_flip"


@dataclass(frozen=True)
class Eligibility:
    kind: EligibilityKind
    reason: EligibilityReason
    detail: str = ""


#: The mapping kinds whose target region is defined strongly enough to
#: compare (renamed from the P7-era "transport-grade": locatability,
#: not authority — S29-190's hard rule).
UNIQUELY_LOCATABLE = frozenset({MappingKind.EXACT,
                                MappingKind.TWO_SIDED_ANCHOR})


def group_unsupported(group: ChangeGroup) -> "Eligibility | None":
    """The GROUP-level UNSUPPORTED classes, one spelling for both
    readers: binary, created/deleted, no changes — the same classes,
    reasons and order the support gate and the transport planner's
    pre-loop block must carry. None when the group carries the line
    changes the per-change gates judge."""
    if group.binary:
        return Eligibility(EligibilityKind.UNSUPPORTED,
                           EligibilityReason.BINARY)
    if group.created or group.deleted:
        return Eligibility(EligibilityKind.UNSUPPORTED,
                           EligibilityReason.CREATE_DELETE)
    if not group.changes:
        return Eligibility(EligibilityKind.UNSUPPORTED,
                           EligibilityReason.MODE_CHANGE)
    return None


def is_supported(mc: MappedChange, group: ChangeGroup) -> Eligibility:
    """The SUPPORT gate (scope): UNSUPPORTED with a reason code for
    everything v1's transport does not attempt."""
    group_block = group_unsupported(group)
    if group_block is not None:
        return group_block
    if mc.mapping_kind not in UNIQUELY_LOCATABLE:
        # the funnel's reason distribution distinguishes one-sided
        # (a neighbor survived) from not-uniquely-locatable (AMBIGUOUS/
        # UNMAPPED — the locatable stage's rejects)
        reason = (EligibilityReason.ONE_SIDED_BOUNDARY
                  if mc.mapping_kind is MappingKind.ONE_SIDED_ANCHOR
                  else EligibilityReason.NOT_UNIQUELY_LOCATABLE)
        return Eligibility(EligibilityKind.UNSUPPORTED, reason,
                           f"mapping kind {mc.mapping_kind.value}")
    return Eligibility(EligibilityKind.APPLY,
                       EligibilityReason.TARGET_MATCHES_PREIMAGE)


def classify_eligibility(
    mc: MappedChange, hc, target_lines: list[str],
) -> Eligibility:
    """The comparison gate: the mapped target region vs the change's
    preimage (deleted lines) and postimage (inserted lines). Requires a
    non-empty, in-bounds target span — the caller has passed the SUPPORT
    gate.

    A change that adds or removes the file's final newline is BLOCKED
    before the comparison: its deleted and inserted lines can be equal,
    so the region would read APPLY, and the transport lands lines under
    the target's own terminator — it would land nothing and certify a
    transport. The reason is not a residual's: a terminator is not a
    line, and the micro-three-way carries lines. A hunk that does not
    say it flips the final newline does not: callers hand-build hunks."""
    if getattr(hc, "flips_final_newline", False):
        return Eligibility(
            EligibilityKind.BLOCKED,
            EligibilityReason.FINAL_NEWLINE_FLIP,
            "the change adds or removes the file's final newline")
    # the empty span (end == start-1) must slice EMPTY — a naive
    # [start-1:end] goes negative-bounds and silently reads wrong lines.
    # The clamp is span_lines': a start-0 span is pipeline-unreachable
    # (EXACT and TWO_SIDED anchors both build start >= 1, and the SUPPORT
    # gate excludes one-sided anchors) but the span is a hand-buildable
    # type, and unclamped it wrapped, read lines[-1:hi], and let an
    # empty-preimage INSERT through as a false APPLY (RR20-14).
    region = span_lines(
        target_lines, mc.target_span.start, mc.target_span.end)
    preimage = list(hc.deleted_lines)
    postimage = list(hc.inserted_lines)
    if region == preimage:
        return Eligibility(EligibilityKind.APPLY,
                           EligibilityReason.TARGET_MATCHES_PREIMAGE)
    # an empty region against an empty postimage (a deletion T already
    # lacks) is legitimately SATISFIED — the mapped region represents
    # the empty postimage, per the draft's delete caution
    if region == postimage:
        return Eligibility(EligibilityKind.SATISFIED,
                           EligibilityReason.TARGET_MATCHES_POSTIMAGE)
    if hc.op is ChangeOp.INSERT:
        return Eligibility(EligibilityKind.BLOCKED,
                           EligibilityReason.INSERTION_SLOT_OCCUPIED)
    return Eligibility(EligibilityKind.BLOCKED,
                       EligibilityReason.TARGET_DIVERGED)
