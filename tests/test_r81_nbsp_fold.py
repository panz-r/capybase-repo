"""THE NBSP FOLD (a recorded case's second defect): the model wove a
U+00A0 into an identifier — in no input text — and every repair rung
declined (no rung owned the extended-character class). The fold rung
replaces U+00A0 with a plain space; the ladder's own accept re-gates
(a wrong fold declines at the build probe).

This file also pinned a union bar's reason on the takeover landings;
the bar is removed, and with it those pins.
"""
import sys
from pathlib import Path
from types import SimpleNamespace as NS

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))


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
