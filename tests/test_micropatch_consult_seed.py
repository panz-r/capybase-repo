"""The micro-patch investigator consult must brief on the unit the
base-context scan SELECTED — or on none.

The micro-patch repair's base-context scan walks the accepted units
looking for the one whose marker span contains the error line. When no
span contains it (every whole-file unit — the oversized-seat home turf
this repair serves), the loop must leave the seed UNSET: the consult
then declines (``_m15_merge_brief`` returns "" for a None seed unit).
Binding the loop variable to the last iterated unit instead hands the
consult a unit the scan did not select, and the merge brief (and the
mechanism bracket it keys) is built for the wrong region — with no
event saying the scan missed.
"""
from types import SimpleNamespace as NS

from capybase.conflict_model import (
    CandidateResolution,
    ConflictSide,
    ConflictUnit,
)
from capybase.orchestrator import Orchestrator

PATH = "big.py"
TEXT = "line1\nline2\nerr = (#\nline4\nline5\n"
FAILURE = "big.py:3:5: error: something bad"


def _unit(span):
    return ConflictUnit(
        session_id="s", step_index=0, path=PATH, language="python",
        conflict_type="UU", unit_id=f"{PATH}:1:0",
        unit_kind="whole_file" if span is None else "text_marker_block",
        base=ConflictSide(label="BASE", text="a = 1\n"),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text="b = 2\n"),
        replayed=ConflictSide(
            label="REPLAYED_COMMIT_SIDE", text="c = 3\n"),
        original_worktree_text="a = 1\n", marker_span=span,
        structural_metadata={})


class _Journal:
    def emit(self, *a, **k):
        pass


def _orch():
    orch = Orchestrator.__new__(Orchestrator)
    orch.journal = _Journal()
    orch.step = 0
    orch.config = NS(model=NS(context_window=0))
    orch._m15_investigator = object()  # the consult seam is armed
    orch.resolution_engine = NS(raw_complete=lambda *a, **k: NS(text=""))
    return orch


def test_scan_leftover_never_seeds_the_consult():
    """No unit's marker span contains the error index (whole-file
    units): the consult must receive NO seed unit."""
    orch = _orch()
    seen = []
    orch._m15_merge_brief = (
        lambda path_arg, seed: seen.append((path_arg, seed)) or "")
    unit = _unit(None)
    cand = CandidateResolution(
        candidate_id="c1", unit_id=unit.unit_id, model_name="m",
        prompt_version="p", resolved_text=TEXT)
    out = orch._micro_patch_repair(
        PATH, TEXT, [(unit, cand)],
        [NS(message=FAILURE)])
    assert out is None  # the model call declines; the consult already ran
    assert seen, "the consult seam never ran"
    path_arg, seed = seen[0]
    assert seed is None, (
        "the consult was seeded with a unit the base-context scan "
        f"did not select: {seed!r}")
    assert path_arg == ""


def test_selected_unit_still_seeds_the_consult():
    """A unit whose marker span contains the error index is still the
    consult's seed (the scan's own selection is untouched)."""
    orch = _orch()
    seen = []
    orch._m15_merge_brief = (
        lambda path_arg, seed: seen.append((path_arg, seed)) or "")
    unit = _unit((1, 4))
    cand = CandidateResolution(
        candidate_id="c1", unit_id=unit.unit_id, model_name="m",
        prompt_version="p", resolved_text=TEXT)
    orch._micro_patch_repair(
        PATH, TEXT, [(unit, cand)],
        [NS(message=FAILURE)])
    assert seen and seen[0][1] is unit
