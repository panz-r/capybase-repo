"""RR-F-43 (REVIEW-REPORT): the patch-map empty-span convention.

Span is "1-based inclusive; end == start - 1 is empty" — a pure
insertion is (start, start-1), and the plan view copies it verbatim.
The simulator's fit guard rejected lo > hi outright, failing every
plan carrying a pure-insertion transport op (the commonest change
class) at the structural stage — _plan_rescue declined, the oracle
read a spurious MISMATCH. The guard now accepts the convention; the
application slice (lines[lo-1:hi]) always implemented it.
"""

from __future__ import annotations

from types import SimpleNamespace


def _op(oid, file, span, content):
    return SimpleNamespace(
        obligation_id=oid, file=file, span=span,
        content=tuple(content.split("\n")))


def test_mid_file_insertion_applies():
    from capybase.plan_simulate import _apply_operations
    texts = {"f.c": [f"line {i}" for i in range(1, 11)]}
    ops = [_op("i1", "f.c", (5, 4), "new a\nnew b\nnew c")]
    out, reasons = _apply_operations(texts, ops)
    assert reasons == []
    lines = out["f.c"]
    assert lines[4:7] == ["new a", "new b", "new c"]  # 1-based lines 5-7
    assert lines[0] == "line 1" and lines[-1] == "line 10"
    assert len(lines) == 13


def test_end_of_file_insertion_applies():
    from capybase.plan_simulate import _apply_operations
    texts = {"f.c": [f"line {i}" for i in range(1, 11)]}
    ops = [_op("i2", "f.c", (11, 10), "tail")]
    out, reasons = _apply_operations(texts, ops)
    assert reasons == []
    assert out["f.c"][-1] == "tail" and len(out["f.c"]) == 11


def test_malformed_spans_still_reject():
    from capybase.plan_simulate import _apply_operations
    texts = {"f.c": [f"line {i}" for i in range(1, 11)]}
    for bad in ((5, 3), (12, 11), (0, -1), (3, 11)):
        _, reasons = _apply_operations(
            texts, [_op("b", "f.c", bad, "x")])
        assert reasons and "does not fit" in reasons[0], bad


def test_insertion_beside_replacement_applies_cleanly():
    from capybase.plan_simulate import _apply_operations
    texts = {"f.c": [f"line {i}" for i in range(1, 11)]}
    ops = [
        _op("r1", "f.c", (5, 6), "replaced"),
        _op("i1", "f.c", (5, 4), "inserted above"),
    ]
    out, reasons = _apply_operations(texts, ops)
    assert reasons == []
    lines = out["f.c"]
    assert lines[4] == "inserted above"
    assert lines[5] == "replaced"
    assert lines[6] == "line 7"
