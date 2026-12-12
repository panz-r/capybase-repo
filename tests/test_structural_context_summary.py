"""The structural-conflict summary counts each conflict kind by name.

``render_structural_context`` renders each conflict unit under its own
kind's label, then collapsed the summary line to one of two texts:
"added by both sides (different bodies)" when EVERY conflict is an
addition, and otherwise "modified by both sides". One modified unit in
the set made the summary call an added-both unit modified — the same
lumping the sub-classification was written to stop (the per-unit lines
one line above said "added", the summary said "modified").
"""

from capybase.adapters.abstract_parser import StructuralUnit
from capybase.adapters.structural_context import render_structural_context
from capybase.adapters.structural_diff import (
    AlignedUnit,
    StructuralDiff3Way,
    _CHANGE_KIND_ADDED_BOTH_CONFLICT,
    _CHANGE_KIND_MODIFIED_BOTH,
)


def _unit(name: str, body: str) -> StructuralUnit:
    return StructuralUnit(kind="function", name=name, span=(0, 3), body=body)


def _mixed_diff() -> StructuralDiff3Way:
    """One both-sides modification and one divergent both-sides addition."""
    return StructuralDiff3Way(
        base_units=[],
        left_units=[],
        right_units=[],
        aligned=[
            AlignedUnit(
                base=_unit("shared", "a = 1"),
                left=_unit("shared", "a = 2"),
                right=_unit("shared", "a = 3"),
                change_kind=_CHANGE_KIND_MODIFIED_BOTH,
            ),
            AlignedUnit(
                base=None,
                left=_unit("fresh_left", "b = 1"),
                right=_unit("fresh_right", "b = 2"),
                change_kind=_CHANGE_KIND_ADDED_BOTH_CONFLICT,
            ),
        ],
        family="family_a",
        language="rust",
    )


def test_mixed_conflict_summary_counts_each_kind():
    """A mixed conflict set must not describe an added-both unit as
    modified: the summary carries a count per kind."""
    text = render_structural_context(_mixed_diff())
    assert "1 modified by both sides" in text, text
    assert "1 added by both sides (different bodies)" in text, text
