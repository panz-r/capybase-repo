"""P14 (the M3 arc, S29-210): the MappedConflict triple — the bridge
data for residualization.

For every planned primitive whose target region legitimately diverged
(``TARGET_DIVERGED``) or whose insertion slot is occupied
(``INSERTION_SLOT_OCCUPIED``) — the RESIDUAL-precursor classes — the
byte gate is CORRECT to refuse transport, but the located region is
precise enough to hand the exact micro-three-way to the rest of the
stack:

    base     = the change's own preimage (its deleted lines)
    current  = the mapped target region's current content
    replayed = the change's own postimage (its inserted lines)

That is the same (P, T, R) shape :class:`ConflictUnit` already carries
— data, not a decision: this module never composes, orders, or
resolves anything (the composer is P15; the resolver bridge is P16).
Pure: built from a plan + target blob texts + the mapper's enriched
changes; no git, no mutation.
"""

from __future__ import annotations

from dataclasses import dataclass

from capybase.patch_map.eligibility import EligibilityReason
from capybase.patch_map.transport import TransportPlan
from capybase.union_text import file_lines

#: The residual-precursor reasons: the target diverged from both the
#: preimage and the postimage, or an insertion's mapped slot holds
#: independently-introduced material. Every other BLOCKED reason
#: (one-sided boundary, spans overlap) says the REGION is not precise
#: enough to triple — those stay whole-commit concerns.
RESIDUAL_REASONS = frozenset({
    EligibilityReason.TARGET_DIVERGED,
    EligibilityReason.INSERTION_SLOT_OCCUPIED,
})


@dataclass(frozen=True)
class MappedConflict:
    """One mapped micro-three-way (the M3 draft's bridge type).

    Lines, not blobs: the spans are line coordinates in the same
    convention the whole patch-map layer uses (1-based inclusive;
    ``target_span`` the located region in the TARGET, ``source_span``
    the change's origin in the SOURCE). ``change_id`` joins back to
    both the plan and the mapper's enriched changes.
    """

    change_id: str
    path: str
    operation: str
    reason: str
    base: tuple[str, ...]        # P: the preimage
    current: tuple[str, ...]     # T: the mapped region's content
    replayed: tuple[str, ...]    # R: the postimage
    source_span: tuple[int, int]
    target_span: tuple[int, int]
    #: The mapping evidence that located the region (the draft's
    #: anchors): (side, source_line, target_line|None, match_kind,
    #: duplicate_count) per anchor — provenance the bridge (P16) rides
    #: on the triple instead of re-plumbing the mapper join.
    anchors: tuple[tuple[str, int, int | None, str, int], ...] = ()


def extract_residuals(
    plan: TransportPlan,
    mapped_by_path: dict[str, list],
    target_texts: dict[str, str],
) -> list[MappedConflict]:
    """Every residual-precursor primitive of ``plan`` as a triple.

    ``current`` is sliced with the SAME guarded formula the byte gate
    used (the plan's spans, 1-based inclusive; the empty span slices
    empty), so the triple's current side is byte-for-byte the region
    eligibility compared — never a re-derivation that could disagree
    with the gate. Changes whose target text is unknown yield no
    triple (the caller falls through); UNSUPPORTED changes are never
    triples (their class blocks the whole commit until P17).
    """
    # join by change_id for the source span + the anchor evidence (the
    # plan preserves the mapper's ids; the mapper owns source-side
    # coordinates and the anchors)
    # RR25-30: keyed by (path, change_id) — per-file extractors
    # assign per-file sequential ids ("c0", "c1", ...), and the
    # flat change_id keying let a LATER file's "c0" silently
    # overwrite an earlier file's source_span and anchors (the
    # cross-file collision class)
    source_spans: dict[tuple, tuple[int, int]] = {}
    anchor_ev: dict[tuple, tuple[tuple[str, int, int | None, str, int], ...]] = {}
    for path, mcs in mapped_by_path.items():
        for mc in mcs:
            source_spans[(path, mc.change_id)] = (
                mc.source_span.start, mc.source_span.end)
            anchor_ev[(path, mc.change_id)] = tuple(
                (a.side, a.source_line, a.target_line, a.match_kind,
                 a.duplicate_count)
                for a in mc.anchors)
    out: list[MappedConflict] = []
    for fp in plan.files:
        text = target_texts.get(fp.path)
        for ch in fp.changes:
            if ch.eligibility.reason not in RESIDUAL_REASONS:
                continue
            if text is None:
                continue  # unknown target text: not a triple
            lines = file_lines(text)
            # RR25-30: the SAME guarded formula the byte gate used
            # (eligibility/transport) — without max(0, ...) a
            # start=0 span sliced lines[-1:hi], Python read the -1
            # from the END, and the triple's current side went
            # empty against the docstring's byte-for-byte promise
            lo = max(0, ch.target_span.start - 1)
            hi = max(lo, ch.target_span.end)
            out.append(MappedConflict(
                change_id=ch.change_id,
                path=fp.path,
                operation=ch.operation.value,
                reason=ch.eligibility.reason.value,
                base=tuple(ch.preimage),
                current=tuple(lines[lo:hi]),
                replayed=tuple(ch.postimage),
                # RR29-34 (partial.py's twin): the change's OWN source
                # path first — a rename's fp.path lookup missed every
                # key and shipped (0, 0) sentinels; fp.path stays as
                # the same-path fallback.
                source_span=source_spans.get(
                    (getattr(ch, "source_path", None) or fp.path,
                     ch.change_id),
                    source_spans.get((fp.path, ch.change_id), (0, 0))),
                target_span=(ch.target_span.start, ch.target_span.end),
                anchors=anchor_ev.get(
                    (getattr(ch, "source_path", None) or fp.path,
                     ch.change_id),
                    anchor_ev.get((fp.path, ch.change_id), ())),
            ))
    return out
