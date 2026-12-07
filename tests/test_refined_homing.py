"""A unit's diff3-refined sides are its own.

``_refine_with_diff3`` homes git's diff3 blocks on the marker parser's
conflict units. The association trusted similarity: each unit took the
block whose current side looked most like its own. Neighbouring conflicts
that differ by one token are near-identical texts and different
conflicts, so look-alikes traded blocks, and a deterministic consumer
composing from the refined sides wrote each unit's neighbour into its
place. A block wider than the unit, or one from elsewhere in the file,
was stamped as long as its line count matched the unit's.

A block is a unit's only if each of its sides is one contiguous run of
the unit's own side: that is the placement law the narrowed case already
kept (``_refined_placement``), and it holds for every stamp now.

The window the prompt shows (``diff3_projected``) answers to the same
law. It was zipped by position after the stamp was homed, and a file
whose look-alike conflict sits a few lines away showed the model that
one instead."""
from __future__ import annotations

from collections import namedtuple

from capybase.conflict_model import ConflictSide, ConflictUnit

Block = namedtuple("Block", ["ours", "theirs", "base"])

#: three neighbouring arms: the same two lines, one type token apart
_ARMS = ("int8_t", "int16_t", "int32_t")


def _arm_sides(t):
    return (f"    {t} value;\n    use({t});\n",
            f"    {t} value{{}};\n    use({t});\n")


def _arm_block(t):
    """diff3's view of one arm: its two lines, whole."""
    cur, rep = _arm_sides(t)
    return Block(ours=cur, theirs=rep, base=f"    {t} value;\n")


#: the base file every block's base is read from
_BASE_TEXT = "".join(b.base for b in (_arm_block(t) for t in _ARMS))


def _unit(uid, cur, rep):
    """A marker-block unit with the whole base file behind it."""
    return ConflictUnit(
        session_id="s", step_index=0, path="src/arm.cpp", language="cpp",
        conflict_type="UU", unit_id=uid, unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text="BASE FILE\n"),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=cur),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=rep),
        original_worktree_text="", marker_span=(0, 0), structural_metadata={})


def test_look_alike_units_take_their_own_blocks():
    """Three arms one token apart. By similarity a unit's own block,
    contained in its side, could score no higher than the shortcut's
    0.9, and the next arm's whole side, scored after it, stood above
    that: the first two arms traded blocks."""
    from capybase.conflict_extractor import _match_blocks_to_units
    units = [_unit(f"a{i}", *_arm_sides(t)) for i, t in enumerate(_ARMS)]
    aligned = _match_blocks_to_units([_arm_block(t) for t in _ARMS], units,
                                     _BASE_TEXT)
    assert [b.ours for b in aligned] == [_arm_block(t).ours for t in _ARMS]


def test_a_unit_without_a_block_of_its_own_keeps_its_raw_sides():
    """No block is a run of this unit's sides: it takes None, and its
    neighbour still takes its own. A block wider than the unit is not
    the unit's: the line it carries above the block lies outside the
    splice."""
    from capybase.conflict_extractor import _match_blocks_to_units
    cur, rep = _arm_sides("int8_t")
    wide = Block(ours="    above();\n" + cur, theirs="    above();\n" + rep,
                 base="    above();\n" + cur.split("\n")[0] + "\n")
    units = [_unit("a0", cur, rep), _unit("a1", *_arm_sides("int16_t"))]
    base_text = "    above();\n" + _BASE_TEXT
    aligned = _match_blocks_to_units([wide, _arm_block("int16_t")], units, base_text)
    assert aligned[0] is None
    assert aligned[1].ours == _arm_block("int16_t").ours


def test_the_stamp_takes_only_the_units_own_block(monkeypatch):
    """Equal counts used to be stamped by position alone. The narrowed
    block is the unit's; the wider one and the foreign one are not, and
    those two units keep their raw marker sides."""
    import capybase.adapters.git_diff3 as D
    from capybase.conflict_extractor import _refine_with_diff3
    units = [
        _unit("a0", "alpha = 1;\nbeta = 2;\n", "alpha = 2;\nbeta = 2;\n"),
        _unit("a1", "gamma = 1;\n", "gamma = 2;\n"),
        _unit("a2", "epsilon = 1;\n", "epsilon = 2;\n"),
    ]
    blocks = [
        Block(ours="alpha = 1;\n", theirs="alpha = 2;\n", base="alpha = 0;\n"),
        Block(ours="delta = 9;\ngamma = 1;\n", theirs="delta = 9;\ngamma = 2;\n",
              base="delta = 9;\ngamma = 0;\n"),
        Block(ours="zeta = 1;\n", theirs="zeta = 2;\n", base="zeta = 0;\n"),
    ]
    monkeypatch.setattr(D, "merge_file_diff3", lambda *a, **k: list(blocks))
    _refine_with_diff3(units, "alpha = 0;\ndelta = 9;\ngamma = 0;\nzeta = 0;\n",
                       "cur", "rep")
    narrowed = units[0].structural_metadata
    assert narrowed["diff3_refined"]["base"] == "alpha = 0;\n"
    # narrower than its block: the stripped common line is its frame
    assert narrowed["refined_placement"] == {"prefix": [], "suffix": ["beta = 2;"]}
    for u in units[1:]:
        assert not u.structural_metadata.get("diff3_refined"), u.unit_id


def test_an_extra_block_ahead_does_not_cross_a_family(monkeypatch):
    """The shape of a stop in the trials: diff3 lists one block more than
    the marker parser, ahead of a family of look-alikes, so every true
    block sits one place after its unit. Each unit's refined base is
    its own."""
    import capybase.adapters.git_diff3 as D
    from capybase.conflict_extractor import _refine_with_diff3
    units = [_unit(f"a{i}", *_arm_sides(t)) for i, t in enumerate(_ARMS)]
    extra = Block(ours="elsewhere = 1;\n", theirs="elsewhere = 2;\n",
                  base="elsewhere = 0;\n")
    blocks = [extra] + [_arm_block(t) for t in _ARMS]
    monkeypatch.setattr(D, "merge_file_diff3", lambda *a, **k: list(blocks))
    _refine_with_diff3(units, "elsewhere = 0;\n" + _BASE_TEXT, "cur", "rep")
    for u, t in zip(units, _ARMS):
        refined = u.structural_metadata["diff3_refined"]
        assert refined["base"] == f"    {t} value;\n", (u.unit_id, refined["base"])
        assert refined["current"] == _arm_sides(t)[0]


def test_the_block_a_unit_takes_is_one_that_places():
    """Two sub-conflicts inside one marker block: both of diff3's blocks
    are runs of the unit's sides. The unit takes the one that can be
    placed in them, not the nearer one the stamp would have to refuse."""
    from capybase.conflict_extractor import _match_blocks_to_units
    unit = _unit("a0", "one\nshared\n", "ONE\nshared\n")
    # its last line against the other side's first: no single frame holds both
    unplaceable = Block(ours="shared\n", theirs="ONE\n", base="shared\n")
    placeable = Block(ours="one\n", theirs="ONE\n", base="one\n")
    aligned = _match_blocks_to_units([unplaceable, placeable], [unit], "one\nshared\n")
    assert aligned[0].ours == "one\n"


def test_an_empty_block_belongs_to_an_empty_unit():
    """A block with both sides empty would be a run of any side at all. It
    places only in a unit whose sides are empty; a unit with lines takes
    none and keeps its raw sides."""
    from capybase.conflict_extractor import _match_blocks_to_units
    units = [_unit("a0", "alpha = 1;\n", "alpha = 2;\n"), _unit("a1", "", "")]
    blocks = [Block(ours="foreign = 1;\n", theirs="foreign = 2;\n", base=""),
              Block(ours="", theirs="", base="")]
    aligned = _match_blocks_to_units(blocks, units, "")
    assert aligned[0] is None
    assert aligned[1] is blocks[1]


def _framed_unit():
    """A marker block of two halves in a worktree that keeps their shared
    closing line right below the block."""
    worktree = "\n".join([
        "int init(void) {",
        "<<<<<<< HEAD",
        "    start(exports);",
        "    end(exports);",
        "=======",
        "    start(plugins);",
        "    end(plugins);",
        ">>>>>>> main",
        "    return 0;",
        "}",
    ]) + "\n"
    unit = _unit("a0", "    start(exports);\n    end(exports);\n",
                 "    start(plugins);\n    end(plugins);\n")
    unit.original_worktree_text = worktree
    unit.marker_span = (1, 7)
    return unit


def test_the_units_conflict_through_a_wider_window_is_still_its_own():
    """Merge-file folds into the conflict a line merge-ort keeps outside
    the marker block: the closer both halves end with. The unit's sides
    are runs of the block's, and the surplus is the line the worktree
    keeps beside the block: the block is this conflict, and its empty
    base is what tells an addition from a modification. A block wider by
    a line the worktree does not keep there is another conflict's."""
    from capybase.conflict_extractor import _match_blocks_to_units
    unit = _framed_unit()
    cur, rep = unit.current.text, unit.replayed.text
    wider = Block(ours=cur + "    return 0;\n", theirs=rep + "    return 0;\n",
                  base="")
    # the closer changed cleanly on one side: the worktree keeps the change
    clean = Block(ours=cur + "    return 0;\n", theirs=rep + "    return -1;\n",
                  base="    return -1;\n")
    foreign = Block(ours=cur + "    elsewhere();\n",
                    theirs=rep + "    elsewhere();\n", base="")
    aligned = _match_blocks_to_units([foreign, wider, clean], [unit], "")
    assert aligned[0] is wider
    assert _match_blocks_to_units([foreign], [unit], "") == [None]
    # without the worktree there is nothing to place the surplus beside
    unit.original_worktree_text = ""
    assert _match_blocks_to_units([wider], [unit], "") == [None]


def test_a_placeable_block_is_preferred_to_a_wider_one():
    """The tighter view is the refinement's purpose: of two blocks that are
    the unit's, the one that fits its sides is taken."""
    from capybase.conflict_extractor import _match_blocks_to_units
    unit = _framed_unit()
    wider = Block(ours=unit.current.text + "    return 0;\n",
                  theirs=unit.replayed.text + "    return 0;\n", base="")
    whole = Block(ours=unit.current.text, theirs=unit.replayed.text, base="")
    aligned = _match_blocks_to_units([wider, whole], [unit], "")
    assert aligned[0] is whole


def test_the_prompt_window_takes_only_the_units_own_block(monkeypatch):
    """The window the prompt shows was zipped by position after the stamp
    was homed. One unit and one block, merge-file's block a look-alike
    overload's fourteen lines below the unit's: the model was shown that
    conflict, answered it, and the answer was spliced into this one. The
    window takes a block of the unit's own, or none."""
    import capybase.adapters.git_diff3 as D
    from capybase.conflict_extractor import _refine_with_diff3
    unit = _unit("a0", "        assert(sax);\n\n"
                       "        auto ia = detail::input_adapter(i);\n", "")
    look_alike = Block(ours="        assert(sax);\n\n        auto ia = i.get();\n",
                       theirs="", base="        assert(sax);\n")
    monkeypatch.setattr(D, "merge_file_diff3", lambda *a, **k: [look_alike])
    _refine_with_diff3([unit], "        assert(sax);\n", "cur", "rep",
                       project_separators=True, language="cpp")
    assert "diff3_projected" not in unit.structural_metadata
    assert "diff3_refined" not in unit.structural_metadata


def test_the_prompt_window_is_homed_by_content_in_the_projected_space(monkeypatch):
    """Two units, and the projected blocks listed in the other order. By
    position each took the other's. A projected block is the unit's when
    each of its sides is one run of the unit's own as the projection
    renders it — a line split at each separator."""
    import capybase.adapters.git_diff3 as D
    import capybase.conflict_extractor as CE
    from capybase.adapters.separator_projection import project_separators
    from capybase.conflict_extractor import _refine_with_diff3
    first = _unit("a0", "    total = count(items);\n", "    total = size(items);\n")
    second = _unit("a1", "    limit = max(rows);\n", "    limit = cap(rows);\n")
    view = lambda text: project_separators(text, "cpp")  # noqa: E731
    # diff3's raw blocks are the units' own; the projected pass lists them reversed
    monkeypatch.setattr(D, "merge_file_diff3", lambda *a, **k: [
        Block(ours=second.current.text, theirs=second.replayed.text, base=""),
        Block(ours=first.current.text, theirs=first.replayed.text, base="")])
    monkeypatch.setattr(CE, "_maybe_use_projected", lambda *a, **k: [
        Block(ours=view(second.current.text), theirs=view(second.replayed.text), base=""),
        Block(ours=view(first.current.text), theirs=view(first.replayed.text), base="")])
    _refine_with_diff3([first, second], "", "cur", "rep",
                       project_separators=True, language="cpp")
    assert first.structural_metadata["diff3_projected"]["current"] == view(first.current.text)
    assert second.structural_metadata["diff3_projected"]["current"] == view(second.current.text)


def test_a_projected_block_fits_the_unit_as_the_projection_renders_it():
    """In the projection's line space a statement is split at each
    separator, and a conflict may open inside a line: the unit seen through
    the projection is fitted by a run of its fragments, wherever the run
    begins. A block of other lines fits nothing."""
    from capybase.adapters.separator_projection import project_separators
    from capybase.conflict_extractor import _match_views_to_units
    unit = _unit("a0", "    if (ready) { run(); }\n", "")
    view = lambda text: project_separators(text, "cpp")  # noqa: E731
    foreign = Block(ours="    other();\n", theirs="", base="")
    # the conflict opens at the brace: the same fragments from the third one
    inside = Block(ours="\n".join(view(unit.current.text).split("\n")[2:]),
                   theirs="", base="")
    assert _match_views_to_units([foreign, inside], [unit], "", view)[0] is inside
    assert _match_views_to_units([foreign], [unit], "", view) == [None]


def test_a_unit_with_one_block_of_its_own_takes_it_first():
    """Two conflicts sit inside the first unit's marker block, and the
    second unit is one of them. With that one's block listed first, one
    greedy pass gave it to the first unit — nearer by its place in the
    list — and the second unit kept its raw sides, though it has no other
    block. A unit with one block of its own takes it before any other is
    asked; the first unit then takes its other one."""
    from capybase.conflict_extractor import _match_blocks_to_units
    # the first unit: one conflict inside an identical frame on both sides
    whole = Block(ours="same = 0;\nbeta = 1;\ntail = 0;\n",
                  theirs="same = 0;\nbeta = 2;\ntail = 0;\n",
                  base="same = 0;\nbeta = 0;\ntail = 0;\n")
    inside = Block(ours="beta = 1;\n", theirs="beta = 2;\n", base="beta = 0;\n")
    units = [_unit("a0", whole.ours, whole.theirs),
             _unit("a1", inside.ours, inside.theirs)]
    aligned = _match_blocks_to_units([inside, whole], units, whole.base)
    assert aligned == [whole, inside]


def test_two_units_with_the_same_single_block_keep_their_order():
    """Two units whose one block of their own is the same: the one first in
    order takes it, as one greedy pass gave it, and the other keeps its
    raw sides."""
    from capybase.conflict_extractor import _match_blocks_to_units
    units = [_unit("a0", *_arm_sides("int16_t")),
             _unit("a1", *_arm_sides("int16_t"))]
    block = _arm_block("int16_t")
    assert _match_blocks_to_units([block], units, _BASE_TEXT) == [block, None]


def test_the_stamp_gives_a_unit_its_only_block(monkeypatch):
    """The same shape at the stamp: the second unit's refined sides are its
    own, where the one pass left it unstamped with the first unit holding
    its block."""
    import capybase.adapters.git_diff3 as D
    from capybase.conflict_extractor import _refine_with_diff3
    whole = Block(ours="same = 0;\nbeta = 1;\ntail = 0;\n",
                  theirs="same = 0;\nbeta = 2;\ntail = 0;\n",
                  base="same = 0;\nbeta = 0;\ntail = 0;\n")
    inside = Block(ours="beta = 1;\n", theirs="beta = 2;\n", base="beta = 0;\n")
    units = [_unit("a0", whole.ours, whole.theirs),
             _unit("a1", inside.ours, inside.theirs)]
    monkeypatch.setattr(D, "merge_file_diff3", lambda *a, **k: [inside, whole])
    _refine_with_diff3(units, whole.base, whole.ours, whole.theirs)
    assert units[1].structural_metadata["diff3_refined"] == {
        "current": inside.ours, "base": inside.base, "replayed": inside.theirs}
    assert units[0].structural_metadata["diff3_refined"]["base"] == whole.base


def test_a_unit_with_one_view_of_its_own_takes_it_first():
    """The window is homed by the same two passes as the stamp."""
    from capybase.conflict_extractor import _match_views_to_units
    whole = Block(ours="same = 0;\nbeta = 1;\ntail = 0;\n",
                  theirs="same = 0;\nbeta = 2;\ntail = 0;\n",
                  base="same = 0;\nbeta = 0;\ntail = 0;\n")
    inside = Block(ours="beta = 1;\n", theirs="beta = 2;\n", base="beta = 0;\n")
    units = [_unit("a0", whole.ours, whole.theirs),
             _unit("a1", inside.ours, inside.theirs)]
    view = lambda text: text  # noqa: E731
    assert _match_views_to_units([inside, whole], units, whole.base, view) == [
        whole, inside]
