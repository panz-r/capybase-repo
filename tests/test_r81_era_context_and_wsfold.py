"""TRIAL-R81's two commissioned fixes.

1. THE UNION BAR'S ERA-CONTEXT ATTRIBUTION (the duckdb window,
   0357/0369/0453): the f1 ladder MEASURED the current side itself
   unbuildable in the tree (the merge-blob sibling resolution of the
   R58 doctrine regressing APIs the pristine upstream text uses —
   sha-verified at 0369: AggregateStateField has no is_list at the
   sha, the sha's own cpp never calls it, only our materialized
   current side does). The union-keeping answer was never available;
   the takeover is the only buildable state. The bar's flag still
   fires (the honesty), but the REASON now attributes the cause to
   the tree (the sibling-era shape), not the resolution's capability.

2. THE NBSP FOLD (duckdb-0357's second defect): the model wove a
   U+00A0 into an identifier — in NO input text — and every repair
   rung declined (no rung owned the extended-character class). The
   fold rung replaces U+00A0 with a plain space; the ladder's own
   accept re-gates (a wrong fold declines at the build probe).

Pins are behavioral, parent-RED (both seats absent before).
"""
import sys
from pathlib import Path
from types import SimpleNamespace as NS

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

REPO = Path(__file__).resolve().parents[1]


class _Journal:
    def __init__(self):
        self.events = []

    def emit(self, et, payload, **kw):
        self.events.append((et, payload))


def _bar_setup(unbuildable):
    from capybase.orchestrator import _takeover_union_bar_flag
    orch = NS(journal=_Journal(), step=1,
              config=NS(features=NS(takeover_union_bar=True)))
    if unbuildable:
        orch._f1_unbuildable_sides = {"f.cpp": {"current"}}
    # a marker original whose union the buffer barely keeps
    original = ("<<<<<<< A\nX\nY\nZ\n=======\nQ\n>>>>>>> B\n")
    buffer = "X\n"           # keeps ~1/4 of the union — below the bar
    result = NS(escalated=False, reason="")
    _takeover_union_bar_flag(orch, "f.cpp", "replayed", original,
                             buffer, result)
    return orch, result


def test_the_bar_attributes_the_era_when_the_opposite_side_cannot_build():
    """THE LIVE SHAPE: the replayed takeover flags below the bar WHILE
    the current side was measured unbuildable — the reason names the
    sibling-era context (the flag stands, the cause is the tree)."""
    orch, result = _bar_setup(unbuildable=True)
    assert result.escalated
    assert "sibling-era shape" in result.reason
    assert "does not build in this tree" in result.reason
    assert "informational" in result.reason
    payload = next(p for et, p in orch.journal.events
                   if et == "takeover_union_bar")
    assert payload.get("opposite_side_unbuildable") is True


def test_the_bar_reason_is_unchanged_without_the_measurement():
    """No f1 unbuildable record → the plain capability flag (the
    R68-IC2 law's original text, unchanged)."""
    orch, result = _bar_setup(unbuildable=False)
    assert result.escalated
    assert result.reason.startswith("takeover union bar:")
    assert "sibling-era" not in result.reason
    payload = next(p for et, p in orch.journal.events
                   if et == "takeover_union_bar")
    assert "opposite_side_unbuildable" not in payload


# ---------------------------------------------------------------- fix 2

def _fold_case(nbsp: bool):
    from capybase.conflict_model import CandidateResolution, ConflictSide, ConflictUnit
    from capybase.deterministic_rungs import \
        _try_deterministic_unicode_ws_fold
    B, C, R = "BASE", "CURRENT_UPSTREAM_SIDE", "REPLAYED_COMMIT_SIDE"
    unit = ConflictUnit(
        session_id="pin", step_index=1, path="g.cpp", language="cpp",
        unit_id="g.cpp:1:1",
        base=ConflictSide(label=B, text="int old;\n"),
        current=ConflictSide(label=C, text="int cur;\n"),
        replayed=ConflictSide(label=R, text="int rep;\n"),
        original_worktree_text=(
            "<<<<<<< A\nint cur;\n=======\nint rep;\n>>>>>>> B\n"),
        marker_span=(0, 4))
    cand = CandidateResolution(
        candidate_id="g.cpp:1:1:x", unit_id="g.cpp:1:1",
        model_name="m", resolved_text=(
            "int a\u00a0b;\n" if nbsp else "int a b;\n"),
        prompt_version="v", provenance="plain_llm")
    failures = [NS(message=("g.cpp:1:1: error: extended character "
                            "\\u00a0 is not valid in an identifier"))]
    return _try_deterministic_unicode_ws_fold(
        failures, unit.original_worktree_text, [(unit, cand)], 0)


def test_the_fold_repairs_the_nbsp_artifact():
    out = _fold_case(nbsp=True)
    assert out is not None
    wu, wc = out[0]
    assert "\u00a0" not in wc.resolved_text
    assert "int a b;" in wc.resolved_text
    assert wc.provenance == "deterministic_unicode_ws_fold"
    assert wc.candidate_id.endswith(":wsfold")
    assert wu.unit_kind == "whole_file"


def test_the_fold_declines_without_the_artifact():
    assert _fold_case(nbsp=False) is None


def test_the_fold_declines_on_other_failure_shapes():
    from capybase.deterministic_rungs import \
        _try_deterministic_unicode_ws_fold
    out = _fold_case(nbsp=True)
    assert out is not None  # sanity: the shape engages
    failures = [NS(message="error: mismatched closing delimiter")]
    unit_cand = None
    # rebuild the pair from the engaging case for the negative
    from capybase.conflict_model import CandidateResolution, ConflictSide, ConflictUnit
    B, C, R = "BASE", "CURRENT_UPSTREAM_SIDE", "REPLAYED_COMMIT_SIDE"
    unit = ConflictUnit(
        session_id="pin", step_index=1, path="g.cpp", language="cpp",
        unit_id="g.cpp:1:1",
        base=ConflictSide(label=B, text="int old;\n"),
        current=ConflictSide(label=C, text="int cur;\n"),
        replayed=ConflictSide(label=R, text="int rep;\n"),
        original_worktree_text=(
            "<<<<<<< A\nint cur;\n=======\nint rep;\n>>>>>>> B\n"),
        marker_span=(0, 4))
    cand = CandidateResolution(
        candidate_id="g.cpp:1:1:x", unit_id="g.cpp:1:1",
        model_name="m", resolved_text="int a\u00a0b;\n",
        prompt_version="v", provenance="plain_llm")
    assert _try_deterministic_unicode_ws_fold(
        failures, unit.original_worktree_text, [(unit, cand)], 0) is None


def test_the_fold_repairs_c_mode_stray_302_nbsp_and_skips_original_nbsp():
    from capybase.conflict_model import CandidateResolution, ConflictSide, ConflictUnit
    from capybase.deterministic_rungs import _try_deterministic_unicode_ws_fold

    B, C, R = "BASE", "CURRENT_UPSTREAM_SIDE", "REPLAYED_COMMIT_SIDE"
    unit = ConflictUnit(
        session_id="pin", step_index=1, path="ext/f.c", language="c",
        unit_id="ext/f.c:1:1",
        base=ConflictSide(label=B, text="int old;\n"),
        current=ConflictSide(label=C, text="int cur;\n"),
        replayed=ConflictSide(label=R, text="int rep;\n"),
        original_worktree_text=(
            "<<<<<<< A\nint cur;\n=======\nint rep;\n>>>>>>> B\n"),
        marker_span=(0, 4))
    cand = CandidateResolution(
        candidate_id="ext/f.c:1:1:x", unit_id="ext/f.c:1:1",
        model_name="m", resolved_text="\u00a0\u00a0int x = 1;\n",
        prompt_version="v", provenance="plain_llm")
    for diag in (
        "ext/f.c:1:1: error: stray '\\302' in program",
        "ext/f.c:1:2: error: stray '\\240' in program",
    ):
        out = _try_deterministic_unicode_ws_fold(
            [NS(message=diag)], unit.original_worktree_text, [(unit, cand)], 0)
        assert out is not None
        assert out[0][1].resolved_text == "  int x = 1;\n"

    # If the original buffer already carried U+00A0 (e.g. a fixture string),
    # do not blindly rewrite it.
    orig_with_nbsp = (
        'const char *s = "\u00a0";\n'
        "<<<<<<< A\nint cur;\n=======\nint rep;\n>>>>>>> B\n"
    )
    unit2 = unit.model_copy(
        update={"original_worktree_text": orig_with_nbsp, "marker_span": (1, 5)})
    assert _try_deterministic_unicode_ws_fold(
        [NS(message="ext/f.c:2:1: error: stray '\\302' in program")],
        orig_with_nbsp, [(unit2, cand)], 0) is None
