"""REVIEW-REPORT-16 / RR28-13 + RR28-16 — the patch-map ledger keys
source spans by (path, change_id) (the RR25-30 twin finally applied to
obligations_from_plan), and AnchorEvidence.source_text records S's
bytes under its S contract (never T's reindented bytes)."""


def test_rr28_13_cross_file_change_ids_keep_their_own_spans():
    """RR28-13 (fails pre-fix): per-file sequential change ids collide
    across files — obligations_from_plan keyed source_spans by the BARE
    change_id, so a later file's "c0" silently overwrote the earlier
    file's span (probe: BOTH obligations carried the second file's
    (40, 44)). Keyed by (path, change_id), mirroring residual.py's
    RR25-30 twin; an unmapped change keeps the (0, 0) sentinel."""
    from unittest.mock import Mock
    from capybase.patch_map.transport import (
        TransportPlan, FilePlan, PlannedChange, TransportVerdict)
    from capybase.patch_map.partial import obligations_from_plan
    from capybase.patch_map.types import Span
    from capybase.patch_map.eligibility import EligibilityKind

    def _ch(cid, path, s, e):
        return PlannedChange(
            change_id=cid, source_path=path, target_span=Span(s, e),
            operation=Mock(value="replace"),
            eligibility=Mock(kind=EligibilityKind.APPLY),
            preimage=("a",), postimage=("b",),
            preimage_hash="h1", postimage_hash="h2")

    plan = TransportPlan(
        commit="c", target="t", verdict=TransportVerdict.TRANSPORTABLE,
        files=(FilePlan("a.py", (_ch("c0", "a.py", 10, 12),), 1, 0),
               FilePlan("b.py", (_ch("c0", "b.py", 40, 44),), 1, 0)))

    def _mc(cid, s, e):
        m = Mock()
        m.change_id = cid
        m.source_span = Span(s, e)
        m.anchors = ()
        return m

    mpp = {"a.py": [_mc("c0", 10, 12)], "b.py": [_mc("c0", 40, 44)]}
    led = obligations_from_plan(plan, {}, mpp)
    by_path = {o.path: o for o in led}
    assert by_path["a.py"].source_span == (10, 12)
    assert by_path["b.py"].source_span == (40, 44)


def test_rr28_16_source_text_records_s_bytes_not_t():
    """RR28-16 (fails pre-fix): the field contract is "the anchor
    line's content in S" (types.py) — under the whitespace-refill
    mapping (CAPYBASE_PATCH_MAP_WS) the target bytes differ by
    construction, and the shadow audit recorded T's reindented bytes
    under the S contract, so any A/B comparison against the source
    tree disproved the mapper's own evidence. The duplicate window
    stays target-local: a TARGET duplicate still counts, comparing
    T's bytes."""
    from capybase.patch_map.classifier import _anchor_for

    a = _anchor_for("before", 1, {0: 0}, ["    return x;"],
                    frozenset({(0, 0)}), source_lines=["return x;"])
    assert a.source_text == "return x;"
    assert a.match_kind == "myers_lcs_ws"
    assert a.target_line == 1

    # duplicate counting is target-side: three identical TARGET lines
    # in the window still read as duplicates even when S's bytes match
    a2 = _anchor_for("before", 1, {0: 0},
                     ["x", "x", "x", "x", "x"], frozenset(),
                     source_lines=["x"])
    assert a2.source_text == "x"
    assert a2.duplicate_count == 5

    # control: no source_lines provided — T's bytes as before
    a3 = _anchor_for("before", 1, {0: 0}, ["  b;"], None)
    assert a3.source_text == "  b;"
