"""RR-F-05 (REVIEW-REPORT): the sub-unit splitters.

Leg 2 (the LIVE defect): _try_member_split_decline passed the FULL
class conflict's side texts to EVERY sub-unit (duplicating it N
times) and inherited the parent's whole-file base — the entity
splitter's cur_kept/rep_kept/base_kept model exists to avoid exactly
this. Each sub-unit now carries ITS member's texts, sliced at its
own side's member points, with fragment-or-empty bases.

Leg 1: the statement-split block was dead since birth (8 positional
args to a 7-param _build_sub_unit; the blanket except swallowed the
TypeError) — removed explicitly; the redesign is FU-RR-F05.
"""

from __future__ import annotations

from capybase.conflict_model import ConflictSide, ConflictUnit


def _class_unit(cur: str, rep: str, base: str = "") -> ConflictUnit:
    wt = f"<<<<<<< H\n{cur}=======\n{rep}>>>>>>> b\n"
    return ConflictUnit(
        session_id="s", step_index=1, path="src/a.cpp",
        language="cpp", unit_id="src/a.cpp:1:0",
        base=ConflictSide(label="BASE", text=base),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=cur),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=rep),
        original_worktree_text=wt,
        marker_span=(0, wt.count("\n") - 1),
    )


# a 3-member class body per side (member boundaries at the access
# specifiers / signature lines the C++ detector recognizes)
_MEMBERS = (
    "class X {\n"
    "public:\n"
    "    int a() { return 1; }\n"
    "    int b() { return 2; }\n"
    "private:\n"
    "    int c() { return 3; }\n"
    "};\n"
)


def test_member_split_slices_sides_not_duplicates():
    """Each sub-unit carries ITS member's texts — no sub-unit's sides
    equal the full class conflict (the N-times duplication is gone)."""
    from capybase.conflict_extractor import _try_member_split_decline
    unit = _class_unit(_MEMBERS, _MEMBERS.replace("return 2", "return 20"))
    subs = _try_member_split_decline(unit, _MEMBERS,
                                     _MEMBERS.replace("return 2", "return 20"),
                                     "cpp")
    assert subs is not None and len(subs) >= 2
    full = _MEMBERS
    for s in subs:
        assert s.current.text != full and s.replayed.text != full, (
            "a sub-unit carries the FULL class conflict")
        # the side texts are now small slices, and the base is NOT the
        # whole-file inheritance
        assert len((s.current.text or "").splitlines()) < len(full.splitlines())
    # the spans still cover the parent range exactly (the splice contract)
    spans = sorted(s.marker_span for s in subs)
    assert spans[0][0] == unit.marker_span[0]
    assert spans[-1][1] == unit.marker_span[1]
    for (a1, b1), (a2, _b2) in zip(spans, spans[1:]):
        assert a2 == b1 + 1  # contiguous, no gaps or overlaps


def test_member_split_does_not_inherit_the_whole_file_base():
    """The other half of leg 2: the base is fragment-or-empty per
    _fragment_base — never the parent's whole-file text inherited
    verbatim (which defeats the deterministic cascade per the entity
    splitter's rationale)."""
    from capybase.conflict_extractor import _try_member_split_decline
    # a REAL base (the merge-base class body): _fragment_base either
    # fragments it in parallel (symmetric counts) or empties it —
    # either way no sub-unit carries the base verbatim unless it IS
    # one fragment
    unit = _class_unit(_MEMBERS, _MEMBERS.replace("return 2", "return 20"),
                       base=_MEMBERS)
    subs = _try_member_split_decline(
        unit, _MEMBERS, _MEMBERS.replace("return 2", "return 20"), "cpp")
    assert subs is not None
    for s in subs:
        b = s.base.text or ""
        if b.strip():
            # a genuine fragment: strictly smaller than the whole base
            assert len(b.splitlines()) < len(_MEMBERS.splitlines())


def test_member_split_asymmetric_counts_pad_empty_sides():
    """cur with 3 members vs rep with 1: the shorter side's tail chunks
    are EMPTY (the empty_side shape, resolved deterministically by the
    fork) — never the full text."""
    from capybase.conflict_extractor import _try_member_split_decline
    one = "class X {\npublic:\n    int only() { return 9; }\n};\n"
    unit = _class_unit(_MEMBERS, one)
    subs = _try_member_split_decline(unit, _MEMBERS, one, "cpp")
    assert subs is not None and len(subs) >= 2
    empties = [s for s in subs if not (s.replayed.text or "").strip()]
    assert empties, "expected padded-empty tail sub-units on the short side"
    for s in empties:
        assert s.current.text.strip()  # the current side still carries content


def test_statement_split_block_is_gone_not_dead_code():
    """The never-ran block (8 args to a 7-param _build_sub_unit; every
    firing TypeError'd into the blanket except) is REMOVED — the
    ladder keeps oversized subs intact explicitly, and no _build_sub_unit
    call site exists in the splitter ladder outside the entity and
    member-split implementations."""
    import inspect
    from capybase.conflict_extractor import ConflictExtractor
    ladder = inspect.getsource(ConflictExtractor._split_units)
    assert "_build_sub_unit(" not in ladder, (
        "the ladder must build sub-units only via the splitters' own "
        "slicing implementations")
    # FU-RR-F05 landed: the statement finder was rebuilt in SIDE-TEXT
    # coordinates inside _split_unit_at_entities (the old
    # worktree-coordinate helper is gone); the ladder still builds
    # nothing directly — the fallback feeds the splitter's own slicing
    import capybase.conflict_extractor as m
    assert hasattr(m, "_statement_split_points_side")
    assert not hasattr(m, "_find_statement_split_points")


def test_rr4_19_semicolon_scan_reads_masked_lines():
    """RR4-19 (fails pre-fix): the ;-termination scan read RAW lines, so
    a comment ending in ';' minted a FALSE statement terminator — the
    docstring always claimed the masked law ("a ; inside either never
    mints a point"). The victim side: no real terminators at all, one
    comment ending ';' — pre-fix minted a split point; post-fix the
    side carries no structure (points []). A string literal's trailing
    ';' (OUTSIDE the quotes) stays a legitimate terminator: the masker
    blanks string CONTENT, not the terminating semicolon."""
    import capybase.conflict_extractor as m
    # VICTIM: the only raw-';' line is a comment — no structure exists
    victim = "\n".join(
        ["int f(void) {", "    // setup;", "    return g(1)", "}"]
        + [f"    /* filler {i} note */" for i in range(30)])
    assert m._statement_split_points_side(
        victim, "c", max_lines=10, min_splits=1) == []
    # CONTROL: the terminator is real (a string's ';' inside quotes is
    # blanked by the masker; the terminating ; outside survives)
    real = "\n".join(
        ["int f(void) {", '    const char *s = "x;";', "    return s", "}"]
        + [f"    /* filler {i} */" for i in range(30)])
    pts = m._statement_split_points_side(real, "c", max_lines=10, min_splits=1)
    assert pts, "a real terminator must still mint split points"
    # and the string-internal ';' alone (nothing outside the quotes)
    # mints nothing:
    internal = "\n".join(
        ["int f(void) {", '    const char *t = "ends;inside"', "    return t", "}"]
        + [f"    /* filler {i} */" for i in range(30)])
    assert m._statement_split_points_side(
        internal, "c", max_lines=10, min_splits=1) == []


def test_rr5_26_initializer_seams_are_symmetric():
    """RR5-26 (fails pre-fix): the oversized-C-table seam gate watches
    the larger SIDE (either side may carry the table) but minted seams
    for cur_pts ONLY — a REPLAYED-side initializer stayed structureless
    and the split declined whole (the oversized unit exhausted LLM
    windows), and both-sides initializers hit the count-mismatch
    decline through pure asymmetry. Both sides now get their own
    seams."""
    from capybase.conflict_extractor import _split_unit_at_entities
    rows = "\n".join(
        f"    /* ePragTyp: */ {{{i}, {i + 1}}}," for i in range(240))
    table = "static const struct T tbl[] = {\n" + rows + "\n};\n"
    # VICTIM: the table rides the REPLAYED side — pre-fix unsplit
    subs = _split_unit_at_entities(
        _class_unit("#include <new.h>\n", table),
        min_region_lines=40, min_sub_lines=4)
    assert len(subs) > 1, "a replayed-side initializer must split at seams"
    # CONTROL: both sides carry the table — symmetric seams align
    subs2 = _split_unit_at_entities(
        _class_unit(table, table),
        min_region_lines=40, min_sub_lines=4)
    assert len(subs2) > 1
