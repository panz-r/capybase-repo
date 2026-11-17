"""R71-IC2 — the weave (prusaslicer-0012's cure, the second layer).

The re-proof of R71-IC1 exposed the deeper wall: BOTH whole-side
splices failed verification on the SAME duplicate ("method
'custom_options' defined more than once") — the preference had no
passer to prefer. The eradication rung built for exactly this
declined with no_name_in_diagnostic: the validator's phrasing says
METHOD, the kind pattern knew (variable|function|class). Two layers:
'method' joins the vocabulary, and the portfolio (flag-gated under
the union bar) feeds a union-rich duplicate-failing side through the
eradication BEFORE declining it — the weave the collapse adjudication
explicitly requested.
"""
from types import SimpleNamespace as NS

from capybase.conflict_model import ConflictSide, ConflictUnit
from capybase.deterministic_rungs import _try_duplicate_eradication_repair

MSG = ("line 51: method 'custom_options' defined more than once in "
       "the same scope (at lines 50, 51)")


def _unit():
    # the span is the marker block's inclusive 0-based LINE range —
    # the splice replaces those lines with the side text, leaving the
    # buffer marker-free
    _lines = ORIGINAL.split("\n")
    _start = next(i for i, l in enumerate(_lines)
                  if l.startswith("<<<<<<<"))
    _end = next(i for i, l in enumerate(_lines)
                if l.startswith(">>>>>>>"))
    return ConflictUnit(
        session_id="s", step_index=1, path="w.hpp", language="cpp",
        conflict_type="UU", unit_id="u", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=""),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=""),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=""),
        original_worktree_text=ORIGINAL, marker_span=(_start, _end),
    )


def _side_cands(text: str):
    return [(_unit(), NS(candidate_id="u:x", model_name="m",
                         resolved_text=text))]


# the splice shape: the side text re-includes a definition that also
# sits outside the marker span — after splicing, custom_options twice
SIDE_TEXT = """    void custom_options()
    {
        int a = 1;
    }
"""

ORIGINAL = """class W {
    void custom_options()
    {
        int a = 1;
    }
<<<<<<< H
=======
    void custom_options()
    {
        int a = 1;
    }
>>>>>>> b
};
"""


def test_r71_ic2_method_joins_the_kind_vocabulary():
    """The validator's METHOD phrasing names the entity (the rung
    declined no_name_in_diagnostic before — the R68-IC1/R69-IC1
    vocabulary family, third member)."""
    out = _try_duplicate_eradication_repair(
        [NS(message=MSG)], ORIGINAL, _side_cands(SIDE_TEXT), 0)
    assert out is not None


def test_r71_ic2_the_weave_erases_one_duplicate():
    """The live shape: the side splice duplicates custom_options; the
    eradication deletes ONE region (the verbatim-in-original copy),
    the survivor is unique, and the result carries the method once."""
    out = _try_duplicate_eradication_repair(
        [NS(message=MSG)], ORIGINAL, _side_cands(SIDE_TEXT), 0)
    assert out is not None
    repaired = out[0][1].resolved_text
    assert repaired.count("void custom_options()") == 1


def test_r71_ic2_non_duplicate_failure_still_declines():
    """Control: a failure the rung cannot name declines — the weave
    never fires on anything but the duplicate class."""
    out = _try_duplicate_eradication_repair(
        [NS(message="error: expected ';' before 'x'")], ORIGINAL,
        _side_cands(SIDE_TEXT), 0)
    assert out is None
