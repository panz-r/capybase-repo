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


def is_supported(mc: MappedChange, group: ChangeGroup) -> Eligibility:
    """The SUPPORT gate (scope): UNSUPPORTED with a reason code for
    everything v1's transport does not attempt."""
    if group.binary:
        return Eligibility(EligibilityKind.UNSUPPORTED,
                           EligibilityReason.BINARY)
    if group.created or group.deleted:
        return Eligibility(EligibilityKind.UNSUPPORTED,
                           EligibilityReason.CREATE_DELETE)
    if not group.changes:
        return Eligibility(EligibilityKind.UNSUPPORTED,
                           EligibilityReason.MODE_CHANGE)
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
    gate."""
    # the empty span (end == start-1) must slice EMPTY — a naive
    # [start-1:end] goes negative-bounds and silently reads wrong lines
    # RR20-14: the clamp the comment always promised — a start-0 span
    # (pipeline-unreachable: EXACT and TWO_SIDED anchors both build
    # start >= 1, and the SUPPORT gate excludes one-sided anchors —
    # but the span is a hand-buildable type) wrapped lo to -1 and
    # Python's negative indexing read lines[-1:hi]; on a non-empty
    # file that is [] and an empty-preimage INSERT sailed through as
    # a false APPLY that materialize (which DOES clamp) then
    # silently aborted.
    lo = max(0, mc.target_span.start - 1)
    hi = max(lo, mc.target_span.end)
    region = target_lines[lo:hi]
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
