"""The repair side fallback, and the build exit code.

One half pins ``_empty_repair_side_fallback``: when a repair re-resolution
dies on empty model output, the file's majority side is taken instead of
escalating the whole rebase.

The other half used to pin the opposite of today's law. A build that
failed because the build system was not there was classified as an
unavailable check and the file passed; that classification is gone — a
build command is judged by its exit code (tests/test_build_exit_code.py).
"""

from __future__ import annotations

from capybase.conflict_model import CandidateResolution, ConflictSide, ConflictUnit
from capybase.orchestrator import _empty_repair_side_fallback


# ---------------------------------------------------------------------------
# _empty_repair_side_fallback
# ---------------------------------------------------------------------------

def _unit(uid, cur_text, rep_text):
    return ConflictUnit(
        session_id="s", step_index=0, path="f.cc", language="cpp",
        unit_id=uid, unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=""),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=cur_text),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=rep_text),
        original_worktree_text="x", marker_span=(0, 0),
    )


def _cand(uid, text, provenance="llm"):
    return CandidateResolution(
        candidate_id=f"{uid}:c", unit_id=uid, model_name="t",
        prompt_version="t", resolved_text=text, provenance=provenance)


def test_fallback_takes_majority_side():
    units = [
        _unit("u0", "cur0", "rep0"),
        _unit("u1", "cur1", "rep1"),
        _unit("u2", "cur2", "rep2"),
    ]
    accepted = [
        (units[0], _cand("u0", "cur0", "deterministic_source_current_only")),
        (units[1], _cand("u1", "cur1", "deterministic_source_current_only")),
        # The escalated unit's LLM text differs from both sides.
        (units[2], _cand("u2", "mixed junk")),
    ]
    out = _empty_repair_side_fallback(accepted)
    assert out is not None
    assert [c.resolved_text for _, c in out] == ["cur0", "cur1", "cur2"]
    # Only the swapped unit gets fallback provenance; units already on the
    # majority side keep their original candidates untouched.
    assert "current_only_fallback" in out[2][1].provenance
    assert out[0][1] is accepted[0][1]
    assert out[1][1] is accepted[1][1]


def test_fallback_tie_breaks_to_current():
    units = [_unit("u0", "cur0", "rep0"), _unit("u1", "cur1", "rep1")]
    accepted = [
        (units[0], _cand("u0", "junk", "deterministic_source_current_only")),
        (units[1], _cand("u1", "junk", "deterministic_source_replayed_only")),
    ]
    out = _empty_repair_side_fallback(accepted)
    assert out is not None
    assert [c.resolved_text for _, c in out] == ["cur0", "cur1"]


def test_fallback_declines_when_already_that_side():
    units = [_unit("u0", "cur0", "rep0")]
    accepted = [(units[0], _cand("u0", "cur0"))]
    assert _empty_repair_side_fallback(accepted) is None
