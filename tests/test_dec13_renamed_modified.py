"""Pin: a one-sided rename of a unit the other side modified is a conflict.

One side renames a function and leaves its body equal to base; the other
side changes the function's body under the ORIGINAL name. The rename pass
fuses both into ONE RENAMED alignment (the keeper's modification rides the
opposite leg), which the conflict kinds ignored: the summary printed
"Structural conflicts: NONE (modifications are in separate units)" and the
model was told the two changes touch separate units when they touch one.

The decided behavior: the summary carries the shape under its own label
("renamed by one side, modified by the other" — not folded into the
modified-both count, never NONE), and the unit stays required (under the
renaming side's name; the conflicts line carries both names so the model
can synthesize the keeper's modification into the renamed unit).
"""

# The adapter stack loads in dependency order: the context module and the
# diff import each other through the parser, so the parser is imported
# first, as the product's own import path does.
import capybase.adapters.abstract_parser  # noqa: F401
from capybase.adapters.structural_context import render_structural_context
from capybase.adapters.structural_diff import (
    AlignedUnit,
    StructuralUnit,
    _CHANGE_KIND_ADDED_BOTH_CONFLICT,
    _CHANGE_KIND_MODIFIED_BOTH,
    _CHANGE_KIND_RENAMED,
    compute_structural_diff_3way,
)


def _summary_line(text: str) -> str:
    return next(
        (ln for ln in text.split("\n") if ln.startswith("Structural conflicts:")),
        "",
    )


# Synthetic code of the card's shape: left renames alpha->beta with the body
# untouched, right modifies alpha in place under the original name.
_RENAME_BASE = "def alpha():\n    return 1\n    return 2\n"
_RENAME_LEFT = "def beta():\n    return 1\n    return 2\n"
_RENAME_RIGHT = "def alpha():\n    return 1\n    return 9\n"

# The mirror: right renames, left modifies.
_MIRROR_BASE = "def alpha():\n    return 1\n    return 2\n"
_MIRROR_LEFT = "def alpha():\n    return 1\n    return 9\n"
_MIRROR_RIGHT = "def beta():\n    return 1\n    return 2\n"

# A mixed set: one unit modified by both sides, one renamed by one side and
# modified by the other — the summary must count each kind separately.
_MIXED_BASE = (
    "def alpha():\n    return 1\n    return 2\n"
    "\ndef gamma():\n    return 3\n    return 4\n"
)
_MIXED_LEFT = (
    "def beta():\n    return 1\n    return 2\n"
    "\ndef gamma():\n    return 33\n    return 4\n"
)
_MIXED_RIGHT = (
    "def alpha():\n    return 1\n    return 9\n"
    "\ndef gamma():\n    return 44\n    return 4\n"
)


def _renamed_entry(diff):
    entries = [a for a in diff.aligned if a.change_kind == _CHANGE_KIND_RENAMED]
    assert len(entries) == 1, (
        f"expected one RENAMED alignment, got "
        f"{[(a.change_kind, a.name) for a in diff.aligned]}")
    return entries[0]


def test_rename_of_unit_other_side_modified_is_a_conflict():
    diff = compute_structural_diff_3way(
        _RENAME_BASE, _RENAME_LEFT, _RENAME_RIGHT, language="python")
    assert diff is not None
    entry = _renamed_entry(diff)
    assert entry.left is not None and entry.left.name == "beta"
    assert entry.right is not None and entry.right.name == "alpha"  # keeper rides
    # The alignment IS a structural conflict (red pre-fix: the conflict kinds
    # held only modified_both and added_both_conflict).
    conflicts = diff.structural_conflicts
    assert len(conflicts) == 1 and conflicts[0].change_kind == _CHANGE_KIND_RENAMED, (
        f"a rename of a unit the other side modified must be a conflict; "
        f"got kinds={[a.change_kind for a in diff.aligned]}")
    text = render_structural_context(diff)
    # Red pre-fix: the summary read NONE ("modifications are in separate
    # units") for two changes that touch one unit.
    assert "Structural conflicts: NONE" not in text, text
    line = _summary_line(text)
    assert "1 renamed by one side, modified by the other" in line, text
    # Its own label — not folded into the modified-both count.
    assert "modified by both sides" not in line, text
    # Both names, with the rename's direction, so the model can resolve.
    assert "alpha->beta" in line, text
    # The unit stays required (under the renaming side's name).
    assert "beta" in diff.required_units, diff.required_units


def test_mirror_rename_of_unit_other_side_modified_is_a_conflict():
    diff = compute_structural_diff_3way(
        _MIRROR_BASE, _MIRROR_LEFT, _MIRROR_RIGHT, language="python")
    assert diff is not None
    entry = _renamed_entry(diff)
    assert entry.left is not None and entry.left.name == "alpha"  # keeper rides
    assert entry.right is not None and entry.right.name == "beta"
    assert len(diff.structural_conflicts) == 1, (
        f"a rename of a unit the other side modified must be a conflict; "
        f"got kinds={[a.change_kind for a in diff.aligned]}")
    text = render_structural_context(diff)
    assert "Structural conflicts: NONE" not in text, text
    line = _summary_line(text)
    assert "1 renamed by one side, modified by the other" in line, text
    assert "alpha->beta" in line, text
    assert "beta" in diff.required_units, diff.required_units


def test_mixed_conflict_set_counts_each_kind():
    diff = compute_structural_diff_3way(
        _MIXED_BASE, _MIXED_LEFT, _MIXED_RIGHT, language="python")
    assert diff is not None
    kinds = {a.change_kind for a in diff.aligned}
    assert _CHANGE_KIND_RENAMED in kinds and _CHANGE_KIND_MODIFIED_BOTH in kinds, kinds
    conflicts = diff.structural_conflicts
    assert len(conflicts) == 2, kinds
    assert sum(1 for c in conflicts
               if c.change_kind == _CHANGE_KIND_RENAMED) == 1
    assert sum(1 for c in conflicts
               if c.change_kind == _CHANGE_KIND_MODIFIED_BOTH) == 1
    text = render_structural_context(diff)
    assert "Structural conflicts: NONE" not in text, text
    line = _summary_line(text)
    assert "1 modified by both sides" in line, text
    assert "1 renamed by one side, modified by the other" in line, text


def test_clean_rename_shapes_stay_non_conflicts():
    """The conflict shape needs a MODIFIED keeper leg. An agreed both-sides
    rename (identical bodies) is not a conflict and still renders NONE; a
    one-sided rename whose other side kept the unit unchanged never pairs
    into RENAMED at all (conservative — pinned elsewhere)."""
    base = "def alpha():\n    return 1\n    return 2\n"
    side = "def beta():\n    return 1\n    return 2\n"
    diff = compute_structural_diff_3way(base, side, side, language="python")
    assert diff is not None
    assert diff.structural_conflicts == [], (
        "an agreed rename with identical bodies is not a conflict")
    text = render_structural_context(diff)
    assert "renamed by one side, modified by the other" not in text, text
    assert "Structural conflicts: NONE" in text, text


def test_rename_conflict_needs_a_body_that_differs_from_base():
    """The condition is the alignment's own shape: the leg OPPOSITE the
    renaming side must differ from base. A keeper whose body equals base is
    a clean rename, not a conflict; both legs renamed (agreed) and a missing
    keeper leg are not the shape either."""
    from capybase.adapters.structural_diff import _rename_modify_conflict

    base = StructuralUnit(kind="function", name="alpha", span=(0, 3),
                          body="x = 1")
    renamed = StructuralUnit(kind="function", name="beta", span=(0, 3),
                             body="x = 1")
    clean = StructuralUnit(kind="function", name="alpha", span=(0, 3),
                           body="x = 1")
    modified = StructuralUnit(kind="function", name="alpha", span=(0, 3),
                              body="x = 2")
    assert _rename_modify_conflict(AlignedUnit(
        base=base, left=renamed, right=modified,
        change_kind=_CHANGE_KIND_RENAMED))
    assert not _rename_modify_conflict(AlignedUnit(
        base=base, left=renamed, right=clean,
        change_kind=_CHANGE_KIND_RENAMED))
    assert not _rename_modify_conflict(AlignedUnit(
        base=base, left=renamed,
        right=StructuralUnit(kind="function", name="beta", span=(0, 3),
                             body="x = 1"),
        change_kind=_CHANGE_KIND_RENAMED))
    assert not _rename_modify_conflict(AlignedUnit(
        base=base, left=renamed, right=None,
        change_kind=_CHANGE_KIND_RENAMED))
    assert not _rename_modify_conflict(AlignedUnit(
        base=base, left=renamed, right=modified,
        change_kind=_CHANGE_KIND_ADDED_BOTH_CONFLICT))
