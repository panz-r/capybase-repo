"""The shared deterministic-primitive model (reuse-design stage 2).

EditTransaction's universal rules: hash match, bounds, no overlap,
descending apply, atomicity. The collection primitives adopt this
incrementally; the model is pinned independently.
"""

from __future__ import annotations

import pytest

from capybase.deterministic_model import (
    EditTransaction,
    OutcomeKind,
    PrimitiveResult,
    PrimitiveStatus,
    SourceSpan,
    TextEdit,
    text_hash,
)


def _tx(source: str, *edits: TextEdit) -> EditTransaction:
    return EditTransaction(
        source_hash=text_hash(source), edits=edits, mechanism_id="test/v1")


def test_apply_single_edit():
    src = "hello world"
    out, applied = _tx(src, TextEdit(SourceSpan(0, 5), "goodbye")).apply(src)
    assert out == "goodbye world"
    assert len(applied) == 1


def test_apply_descending_order_preserves_offsets():
    src = "aaa bbb ccc"
    out, _ = _tx(
        src,
        TextEdit(SourceSpan(0, 3), "XXX"),
        TextEdit(SourceSpan(4, 7), "YYY"),
        TextEdit(SourceSpan(8, 11), "ZZZ"),
    ).apply(src)
    assert out == "XXX YYY ZZZ"


def test_source_hash_mismatch_refuses():
    tx = _tx("hello world", TextEdit(SourceSpan(0, 5), "goodbye"))
    with pytest.raises(ValueError, match="mismatch"):
        tx.apply("different text entirely")


def test_out_of_bounds_refuses():
    tx = _tx("short", TextEdit(SourceSpan(0, 100), "x"))
    with pytest.raises(ValueError, match="bounds"):
        tx.apply("short")


def test_overlapping_edits_refuse():
    tx = _tx("hello world", TextEdit(SourceSpan(0, 5), "a"),
             TextEdit(SourceSpan(3, 8), "b"))
    with pytest.raises(ValueError, match="overlap"):
        tx.apply("hello world")


def test_empty_edits_is_identity():
    src = "unchanged"
    out, applied = _tx(src).apply(src)
    assert out == src
    assert applied == []


def test_primitive_result_shapes():
    r = PrimitiveResult(
        status=PrimitiveStatus.APPLIED, outcome=OutcomeKind.PROPOSED,
        candidate="text", closed_obligations=["ob1"])
    assert r.applied
    declined = PrimitiveResult(
        status=PrimitiveStatus.NOT_APPLICABLE,
        outcome=OutcomeKind.NOT_APPLICABLE)
    assert not declined.applied


def test_rr19_36_rule6_already_edited_text_is_a_noop():
    """RR19-36 (fails pre-fix): the class docstring's rule 6 promised
    'Idempotency: applying to the ALREADY-EDITED text is a no-op
    (detected by the output hash matching)' — but apply() only compared
    the SOURCE hash, so a re-apply in verification/replay raised
    'source hash mismatch', reading a valid edit as a failed mutation.
    CALIBRATED for the frozen dataclass: the blueprint's lazy
    self.output_hash mutation would raise FrozenInstanceError — the
    hash is EAGER, passed at the construction seam (keyed_collection
    computes it from its authoritative sequential output), and None
    keeps today's behavior for hand-built transactions."""
    from capybase.deterministic_model import (
        EditTransaction, SourceSpan, TextEdit)
    e = TextEdit(span=SourceSpan(0, 0), replacement="x = 1\n", reason="ins")
    tx = EditTransaction(
        source_hash=text_hash("a = 0\n"), edits=(e,), mechanism_id="m",
        output_hash=text_hash("x = 1\na = 0\n"))
    # the pre-edit source applies normally
    out, applied = tx.apply("a = 0\n")
    assert out == "x = 1\na = 0\n" and len(applied) == 1
    # rule 6: the already-edited text is a NO-OP, not an error
    out2, applied2 = tx.apply("x = 1\na = 0\n")
    assert out2 == "x = 1\na = 0\n" and applied2 == []
    # back-compat: without an output_hash, today's mismatch stands
    import pytest
    tx2 = EditTransaction(
        source_hash=text_hash("a = 0\n"), edits=(e,), mechanism_id="m")
    with pytest.raises(ValueError, match="source hash mismatch"):
        tx2.apply("x = 1\na = 0\n")


def test_rr20_25_coincident_zero_length_insertions_collide():
    """RR20-25 (fails pre-fix: both spliced at the same offset in
    arbitrary submission order, no raise): two DISTINCT zero-length
    insertions at one coordinate are an ambiguous pair — which lands
    first changes the output syntax — and the transaction's own
    overlap law must refuse them. Adjacent legal shapes still pass:
    an insertion at a replacement's end boundary, and distinct
    offsets."""
    import pytest
    from capybase.deterministic_model import (
        EditTransaction, SourceSpan, TextEdit, text_hash)

    def E(a, b, r):
        return TextEdit(span=SourceSpan(a, b), replacement=r)

    src = "abcdef"
    tx = EditTransaction(
        source_hash=text_hash(src),
        edits=(E(3, 3, "X"),
               E(3, 3, "Y")),
        mechanism_id="m")
    with pytest.raises(ValueError, match="overlapping edits"):
        tx.apply(src)
    # an insertion at a replacement's END boundary is legal (not an overlap)
    ok = EditTransaction(
        source_hash=text_hash(src),
        edits=(E(1, 3, "BC"),
               E(3, 3, "!")),
        mechanism_id="m")
    out, edits = ok.apply(src)
    assert out == "aBC!def" and len(edits) == 2
    # distinct offsets unchanged
    ok2 = EditTransaction(
        source_hash=text_hash(src),
        edits=(E(2, 2, "1"),
               E(5, 5, "2")),
        mechanism_id="m")
    out2, _ = ok2.apply(src)
    assert out2 == "ab1cde2f"
