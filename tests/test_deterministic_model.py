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


def test_rr26_24_same_start_spans_contend_in_any_order_and_none_refuses():
    """RR26-24 (fails pre-fix on both legs): (A) the overlap walk
    sorted by start ONLY — same-start spans kept submission order, so
    (replacement [5,10) submitted BEFORE insertion [5,5)) read the
    zero-length insertion as `earlier`, its 5 > 5 end-check passed,
    and BOTH applied: the insertion spliced INSIDE the replaced
    region ('01234AB', probe pre-fix), while the reverse submission
    order refused — order-dependent overlap detection. The sort is a
    TOTAL order now (start desc, end desc) and same-start spans with
    different ends contend explicitly: any two edits at the same
    offset conflict, whichever way they were submitted. (B)
    text_hash(None) == text_hash(""), so an empty-source transaction
    passed the hash check on a None source and crashed at len(source);
    the type door runs FIRST — before the rule-6 no-op check, which
    would otherwise hand the None back unedited."""
    import pytest
    from capybase.deterministic_model import (
        EditTransaction, SourceSpan, TextEdit, text_hash,
    )

    src = "0123456789"
    h = text_hash(src)
    ins = TextEdit(SourceSpan(5, 5), "A")
    rep = TextEdit(SourceSpan(5, 10), "B")

    # Leg A: BOTH submission orders refuse (pre-fix: (rep, ins)
    # applied both — '01234AB')
    for order in ((rep, ins), (ins, rep)):
        with pytest.raises(ValueError, match="overlapping"):
            EditTransaction(h, order, "m").apply(src)

    # controls: distinct offsets still apply; RR20-25's coincident
    # insertion pair still refuses; adjacent [3,5)+[5,7) stay legal
    tx = EditTransaction(h, (TextEdit(SourceSpan(0, 0), "<"),
                             TextEdit(SourceSpan(10, 10), ">")), "m")
    assert tx.apply(src)[0] == "<0123456789>"
    with pytest.raises(ValueError, match="overlapping"):
        EditTransaction(h, (TextEdit(SourceSpan(3, 3), "x"),
                            TextEdit(SourceSpan(3, 3), "y")),
                        "m").apply(src)
    ok = EditTransaction(
        h, (TextEdit(SourceSpan(3, 5), "XY"),
            TextEdit(SourceSpan(5, 7), "ZW")), "m").apply(src)
    assert ok[0] == "012XYZW789"

    # Leg B: a None source refuses at the type door (pre-fix: passed
    # the empty hash check, crashed TypeError at len) — and a genuine
    # empty-string apply still works
    tx_none = EditTransaction(text_hash(""), (TextEdit(SourceSpan(0, 0), "x"),), "m")
    with pytest.raises(ValueError, match="source must be a str"):
        tx_none.apply(None)
    assert EditTransaction(
        text_hash(""), (TextEdit(SourceSpan(0, 0), "x"),),
        "m").apply("")[0] == "x"
