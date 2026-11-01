"""P8: transport eligibility — the preimage/postimage comparison.

The centerpiece is the draft's canonical counterexample: the value
conflict (stable surroundings, diverged target line) locates perfectly
TWO_SIDED but MUST classify BLOCKED/TARGET_DIVERGED — locating an edit
and deciding what can safely be propagated are separate concerns.
"""

from __future__ import annotations

from capybase.patch_map.eligibility import (
    EligibilityKind,
    EligibilityReason,
    classify_eligibility,
    is_supported,
)
from capybase.patch_map.types import (
    ChangeGroup,
    ChangeOp,
    HunkChange,
    MappingKind,
    MappedChange,
    Span,
)


def _mapped(op, src_span, tgt_span, kind=MappingKind.TWO_SIDED_ANCHOR,
            path="f.py"):
    return MappedChange(
        change_id=f"{path}:{op.value}", source_path=path,
        source_span=src_span, target_path=path, target_span=tgt_span,
        operation=op, anchors=(), mapping_kind=kind, reject_reason=None)


def _replace(src_lines, tgt_lines):
    return HunkChange(
        op=ChangeOp.REPLACE, source_span=Span(2, 2), target_span=Span(2, 2),
        deleted_lines=tuple(src_lines), inserted_lines=tuple(tgt_lines))


def test_canonical_value_conflict_is_blocked():
    """The draft's case: target = 30; neither the preimage (10) nor the
    postimage (20) — BLOCKED/TARGET_DIVERGED, transport not attempted."""
    mc = _mapped(ChangeOp.REPLACE, Span(2, 2), Span(2, 2))
    hc = _replace(["timeout = 10"], ["timeout = 20"])
    e = classify_eligibility(mc, hc, ["timeout = 30"])
    assert e.kind is EligibilityKind.BLOCKED
    assert e.reason is EligibilityReason.TARGET_DIVERGED


def test_replace_three_targets():
    """The draft's three REPLACE targets: 10 -> APPLY, 20 -> SATISFIED,
    30 -> BLOCKED."""
    hc = _replace(["timeout = 10"], ["timeout = 20"])
    mc = _mapped(ChangeOp.REPLACE, Span(2, 2), Span(2, 2))
    for target, kind, reason in (
        (["header", "timeout = 10", "footer"], EligibilityKind.APPLY,
         EligibilityReason.TARGET_MATCHES_PREIMAGE),
        (["header", "timeout = 20", "footer"], EligibilityKind.SATISFIED,
         EligibilityReason.TARGET_MATCHES_POSTIMAGE),
        (["header", "timeout = 30", "footer"], EligibilityKind.BLOCKED,
         EligibilityReason.TARGET_DIVERGED),
    ):
        e = classify_eligibility(mc, hc, target)
        assert e.kind is kind and e.reason is reason, target


def test_delete_preimage_and_empty_postimage():
    """DELETE: region == deleted lines -> APPLY; region already empty
    (the mapped empty postimage) -> SATISFIED; anything else -> BLOCKED
    — through the mapped region, never by search-failure."""
    hc = HunkChange(op=ChangeOp.DELETE, source_span=Span(3, 4),
                    target_span=Span(1, 0), deleted_lines=("doom", "yard"),
                    inserted_lines=())
    # the target span is the pair's TRUE position in T (lines 2-3),
    # not a mirror of the source span — S29-179's positional discipline
    mc = _mapped(ChangeOp.DELETE, Span(3, 4), Span(2, 3))
    e = classify_eligibility(mc, hc, ["keep", "doom", "yard", "tail"])
    assert e.kind is EligibilityKind.APPLY
    assert e.reason is EligibilityReason.TARGET_MATCHES_PREIMAGE
    # T already lacks precisely that region (the mapped empty interval)
    mc2 = _mapped(ChangeOp.DELETE, Span(3, 4), Span(2, 1))
    e2 = classify_eligibility(mc2, hc, ["keep", "tail"])
    assert e2.kind is EligibilityKind.SATISFIED
    assert e2.reason is EligibilityReason.TARGET_MATCHES_POSTIMAGE
    # the mapped region holds OTHER material -> blocked
    mc3 = _mapped(ChangeOp.DELETE, Span(3, 4), Span(2, 3))
    e3 = classify_eligibility(mc3, hc, ["keep", "rewritten", "tail"])
    assert e3.kind is EligibilityKind.BLOCKED


def test_insert_slot_occupied_is_blocked():
    """INSERT: empty slot -> APPLY; slot == desired content -> SATISFIED;
    unrelated material in the slot -> BLOCKED/INSERTION_SLOT_OCCUPIED
    (upstream-vs-replayed ordering is NOT decided in v1)."""
    hc = HunkChange(op=ChangeOp.INSERT, source_span=Span(3, 2),
                    target_span=Span(3, 4), deleted_lines=(),
                    inserted_lines=("new()",))
    mc = _mapped(ChangeOp.INSERT, Span(3, 2), Span(3, 2))
    e = classify_eligibility(mc, hc, ["a", "b", "c"])  # empty slot after b
    assert e.kind is EligibilityKind.APPLY
    mc2 = _mapped(ChangeOp.INSERT, Span(3, 2), Span(3, 3))
    e2 = classify_eligibility(mc2, hc, ["a", "b", "new()", "c"])
    assert e2.kind is EligibilityKind.SATISFIED
    mc3 = _mapped(ChangeOp.INSERT, Span(3, 2), Span(3, 3))
    e3 = classify_eligibility(mc3, hc, ["a", "b", "upstream()", "c"])
    assert e3.kind is EligibilityKind.BLOCKED
    assert e3.reason is EligibilityReason.INSERTION_SLOT_OCCUPIED


def _group(binary=False, created=False, deleted=False, changes=True):
    ch = (HunkChange(op=ChangeOp.REPLACE, source_span=Span(2, 2),
                     target_span=Span(2, 2), deleted_lines=("x",),
                     inserted_lines=("y",),) if changes else None)
    return ChangeGroup(old_path=None if created else "f.py",
                       new_path=None if deleted else "f.py",
                       binary=binary, created=created, deleted=deleted,
                       changes=(ch,) if changes else ())


def test_support_gate_scope():
    mc = _mapped(ChangeOp.REPLACE, Span(2, 2), Span(2, 2))
    # supported: replace with a two-sided mapping
    e = is_supported(mc, _group())
    assert e.kind is EligibilityKind.APPLY
    # unsupported: the out-of-scope classes, each with its reason
    assert is_supported(mc, _group(binary=True)).reason \
        is EligibilityReason.BINARY
    assert is_supported(mc, _group(created=True)).reason \
        is EligibilityReason.CREATE_DELETE
    assert is_supported(mc, _group(deleted=True)).reason \
        is EligibilityReason.CREATE_DELETE
    assert is_supported(mc, _group(changes=False)).reason \
        is EligibilityReason.MODE_CHANGE
    one_sided = _mapped(ChangeOp.REPLACE, Span(2, 2), Span(2, 1),
                        kind=MappingKind.ONE_SIDED_ANCHOR)
    assert is_supported(one_sided, _group()).reason \
        is EligibilityReason.ONE_SIDED_BOUNDARY
    # the funnel's reason distribution distinguishes one-sided from
    # the locatable stage's rejects (AMBIGUOUS/UNMAPPED)
    ambiguous = _mapped(ChangeOp.REPLACE, Span(2, 2), Span(2, 2),
                        kind=MappingKind.AMBIGUOUS)
    assert is_supported(ambiguous, _group()).reason \
        is EligibilityReason.NOT_UNIQUELY_LOCATABLE


def test_rr22_47_one_sided_delete_replace_never_transports():
    """RR22-47 DISPOSITIONED OBSERVATION-FALSE (freeze pin, green both
    sides; the blueprint REJECTED — it would collapse the pinned
    ONE_SIDED_BOUNDARY vs NOT_UNIQUELY_LOCATABLE funnel distinction):
    the claim was that a one-sided anchor's empty span turns a
    multi-line DELETE/REPLACE into a zero-width insertion and partial
    transport resurrects the deleted code. Unreachable: ONE_SIDED_
    ANCHOR mappings are not UNIQUELY_LOCATABLE — is_supported returns
    UNSUPPORTED (ONE_SIDED_BOUNDARY) before any transport, so the
    empty span never reaches construct_partial; it is the boundary
    MARKER of an unmapped-but-anchored change, not a transport plan."""
    from capybase.patch_map.eligibility import (
        EligibilityKind, is_supported,
    )
    from capybase.patch_map.types import (
        ChangeOp, MappingKind, Span,
    )
    mc_del = _mapped(ChangeOp.DELETE, Span(2, 21), Span(101, 100),
                     kind=MappingKind.ONE_SIDED_ANCHOR)
    e = is_supported(mc_del, _group())
    assert e.kind is EligibilityKind.UNSUPPORTED
    assert e.reason is EligibilityReason.ONE_SIDED_BOUNDARY
    mc_rep = _mapped(ChangeOp.REPLACE, Span(2, 21), Span(101, 100),
                     kind=MappingKind.ONE_SIDED_ANCHOR)
    e2 = is_supported(mc_rep, _group())
    assert e2.kind is EligibilityKind.UNSUPPORTED
    # the funnel keeps its reason distinction (the pinned census law)
    amb = _mapped(ChangeOp.DELETE, Span(2, 21), Span(2, 2),
                  kind=MappingKind.AMBIGUOUS)
    assert is_supported(amb, _group()).reason \
        is EligibilityReason.NOT_UNIQUELY_LOCATABLE
