"""REVIEW-REPORT-18 Phase 3+4 pins — the accept-path symmetry and
deterministic-repair family (RR30-09/10/11/24/25).

Every victim pin was stash-verified RED pre-fix on the four-file stash
(verification.py, orchestrator.py, decision_seats.py, member_lookup.py);
controls are green on both sides.
"""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from capybase.conflict_model import (
    CandidateResolution,
    ConflictSide,
    ConflictUnit,
    VerificationWarning,
)
from capybase.verification import (
    PreservationHeuristicValidator,
    VerificationContext,
    _try_repair_string_literal,
    _try_repair_struct_semicolon,
)

REPO = Path(__file__).resolve().parents[1]


# ---------------------------------------------------------------- 09
# The victim texts: both sides changed the SAME statement — the dropped
# side's alternative is the one exclusive obligation, so the missing set
# is all-exclusive and the proof class decides pass-vs-escalate.
_S9_BASE = "fn f() {\n    let x: u32 = 1;\n}\n"
_S9_CUR = "fn f() {\n    let x: u32 = 2;\n}\n"   # the copied side
_S9_REP = "fn f() {\n    let x: u64 = 3;\n}\n"   # the dropped alternative


def _s9_ctx(meta: dict) -> VerificationContext:
    unit = ConflictUnit(
        session_id="s", step_index=1, path="src/f.rs", language="rust",
        unit_id="f.rs:0:0", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=_S9_BASE),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=_S9_CUR),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=_S9_REP),
        original_worktree_text=_S9_BASE, marker_span=(0, 1),
        structural_metadata=meta,
    )
    return VerificationContext(
        unit=unit,
        candidate=CandidateResolution(
            candidate_id="c1", unit_id="f.rs:0:0", model_name="test",
            prompt_version="t", resolved_text=_S9_CUR),
        config=SimpleNamespace(preservation_deletion_carveout=True,
                               reject_if_copies_one_side=True),
    )


def test_rr30_09_unsafe_class_survives_the_warning_boundary():
    """RR30-09 (fails pre-fix): a DELETE_MODIFY all-exclusive choice
    falls through to the generic one-side flag — the class identity
    rode only on the PASS path, so the failed warning carried no
    exclusive_proof_class and the hatch read validator NAMES alone."""
    res = PreservationHeuristicValidator().verify(
        _s9_ctx({"merge_direction": {"kind": "modify_delete"}}))
    assert res.passed is False
    # the class rides BOTH channels of the failed warning — detail is
    # the one VerificationWarning preserves (features are dropped at
    # that boundary).
    assert res.detail.get("exclusive_proof_class") == "DELETE_MODIFY"
    assert res.features.get("exclusive_proof_class") == "DELETE_MODIFY"


def test_rr30_09_structural_code_class_equally_visible():
    """RR30-09 leg 2: STRUCTURAL_CODE (rust + touches_definition) is
    the hatch docstring's own originally-scoped class."""
    res = PreservationHeuristicValidator().verify(
        _s9_ctx({"conflict_features": {"touches_definition": True}}))
    assert res.passed is False
    assert res.detail.get("exclusive_proof_class") == "STRUCTURAL_CODE"


def test_rr30_09_hatch_gate_reads_the_real_warning_channel():
    """RR30-09 (fails pre-fix): the real hatch gate declines the
    WARNING-converted result — VerificationWarning(validator, message,
    detail) is the exact conversion the runner performs, and the gate
    must read detail, not the features the conversion drops."""
    from capybase.orchestrator import _hatch_blocks_unsafe_exclusive
    res = PreservationHeuristicValidator().verify(
        _s9_ctx({"merge_direction": {"kind": "modify_delete"}}))
    w = VerificationWarning(validator=res.name, message=res.message,
                            detail=res.detail)
    assert _hatch_blocks_unsafe_exclusive([w]) is True
    # controls: the safe classes never trip the gate
    assert _hatch_blocks_unsafe_exclusive([
        VerificationWarning(validator="preservation_heuristic", message="m",
                            detail={"exclusive_proof_class":
                                    "SAFE_SCALAR"})]) is False
    assert _hatch_blocks_unsafe_exclusive([
        VerificationWarning(validator="preservation_heuristic", message="m",
                            detail={})]) is False


def test_rr30_09_safe_exclusive_still_passes_choice_required():
    """RR30-09 control (green both sides): the unrecognized exclusive
    shape keeps its defensible-choice PASS — the class gate hardens
    only the two escalation classes."""
    res = PreservationHeuristicValidator().verify(_s9_ctx({}))
    assert res.passed is True
    assert res.features.get("preservation_result") == "choice_required"
    assert res.features.get("exclusive_proof_class") == "GENERIC_EXCLUSIVE"


def test_rr30_09_hatch_wiring_gates_before_the_share_bar():
    """RR30-09 wiring: the hatch consults the real gate and the
    unsafe-class decline fires BEFORE the side-share bar — no share
    measurement can authorize a dangerous exclusive choice."""
    src = (REPO / "src/capybase/orchestrator.py").read_text()
    gate = "_hatch_blocks_unsafe_exclusive(blocking)"
    call = src.find(gate)
    decline = src.find("if _unsafe_exclusive:")
    share = src.find("elif _hatch_share < 0.5")
    assert call != -1 and decline != -1 and share != -1
    assert call < decline < share


# ---------------------------------------------------------------- 10

def test_rr30_10_zero_retention_side_is_not_a_mutual_rewrite():
    """RR30-10 (fails pre-fix): retention is set-similarity — a side
    that DELETED the block scores exactly 0.0, numerically
    indistinguishable from a full rewrite, and 0.0 satisfied <= MAX:
    the deterministic band labeled REMOVAL_VS_MODIFICATION evidence as
    MUTUAL_REWRITE and seat B softened the risk rejection without the
    wire ever being asked. An empty (deleted) side routes to the wire."""
    from capybase.decision_seats import measure_conflict_shape
    base = "\n".join(f"line {i} of the base block"
                     for i in range(12)) + "\n"
    rep = "line 3 of the base block\nbrand new rewrite line\n"
    shape, m = measure_conflict_shape(base, "", rep)
    assert shape is None
    assert m["retention_current"] == 0.0          # the deletion, recorded
    assert m["retention_replayed"] > 0            # the rewrite, kept
    # both sides deleted → likewise wire-only
    assert measure_conflict_shape(base, "", "")[0] is None
    # a blank-only side is a deletion too (no substantive lines)
    assert measure_conflict_shape(base, "  \n\n", rep)[0] is None


def test_rr30_10_genuine_mutual_rewrite_still_classifies():
    """RR30-10 control (green both sides): both sides DISCARDED the
    base but kept writing (non-empty, low retention — including
    retention exactly 0.0) — the stark band still fires
    deterministically; the floored-bound blueprint would have lost
    this shape."""
    from capybase.decision_seats import measure_conflict_shape
    base = "\n".join(f"line {i} of the base block"
                     for i in range(12)) + "\n"
    cur = "line 5 of the base block\ntotally different\n"
    rep = "line 3 of the base block\nbrand new rewrite line\n"
    shape, m = measure_conflict_shape(base, cur, rep)
    assert shape == "MUTUAL_REWRITE"
    assert 0 < m["retention_current"] <= 0.1
    # the zero-retention rewrite pair (both sides all-new content)
    cur0 = "\n".join(f"cur_{i}();" for i in range(10))
    rep0 = "\n".join(f"rep_{i}();" for i in range(8))
    assert measure_conflict_shape(base, cur0, rep0)[0] == "MUTUAL_REWRITE"


# ---------------------------------------------------------------- 11

def test_rr30_11_apostrophe_comment_no_longer_kills_the_repair():
    """RR30-11 (fails pre-fix): detection ran masked but the post-
    repair re-verify scanned RAW parity — any comment line with an odd
    apostrophe count forced return None AFTER a correct repair, making
    the rung silently unavailable on essentially every realistic C/C++
    candidate. Masked re-verify (raw only on the repaired line) lets
    the repair through."""
    victim = ("int main() {\n"
              "    char c = 'a;\n"
              "    return 0;\n"
              "}\n"
              "// the user's config\n")
    out = _try_repair_string_literal(victim, "c")
    assert out is not None
    assert "char c = 'a;'" in out          # the terminator appended
    assert "// the user's config" in out   # the comment untouched


def test_rr30_11_repaired_line_keeps_its_raw_exception():
    """RR30-11 control (green both sides; guards the naive all-masked
    fix): the repaired 'a;' shape masks unevenly — the repaired line
    itself must stay raw or the rung false-fails its own fix."""
    out = _try_repair_string_literal(
        "int main() {\n    char c = 'a;\n    return 0;\n}\n", "c")
    assert out is not None and "char c = 'a;'" in out


# ---------------------------------------------------------------- 24

def test_rr30_24_semicolon_walk_back_reads_masked_lines():
    """RR30-24 (fails pre-fix): the walk-back bound the first RAW line
    ending in '}' — a box-comment's decorative ' * }' between the
    error line and the struct's closer stole the anchor and the ';'
    landed inside the comment (reparse fails unchanged-cause; the
    escalation cites a repair that never had a chance)."""
    text = ("struct S {\n"
            "    int a;\n"
            "}\n"
            "/* trailing note:\n"
            " * }\n"
            " */\n"
            "int x;\n")
    out = _try_repair_struct_semicolon(
        text, "f.h:6:1: error: expected ';' after struct definition")
    # the ';' lands on the REAL closer; the comment line is untouched
    assert out is not None
    assert "};\n/* trailing note:" in out
    assert " * };\n" not in out


def test_rr30_24_clean_shape_still_repairs():
    """RR30-24 control (green both sides)."""
    out = _try_repair_struct_semicolon(
        "struct S {\n    int a;\n}\nint x;\n",
        "f.h:4:1: error: expected ';' after struct definition")
    assert out is not None and out.split("\n")[2] == "};"


# ---------------------------------------------------------------- 25

def test_rr30_25_include_anchor_reads_masked_lines():
    """RR30-25 anchor leg (fails pre-fix): the insertion anchor was an
    unmasked '#include'-prefixed scan — a block comment whose line
    starts with '#include' bound the LAST anchor and the restore
    landed INSIDE the comment."""
    from capybase.member_lookup import apply_include_rows
    whole = ('#include "a.h"\n'
             '/* legacy section:\n'
             '   #include "z.h"\n'
             '*/\n'
             'int x;\n')
    out = apply_include_rows(whole, ["b.h"])
    assert out is not None
    lines = out.split("\n")
    # the insert follows the REAL include, never the comment's
    assert lines[1] == '#include "b.h"'
    assert lines[3] == '   #include "z.h"'   # comment interior untouched


def test_rr30_25_membership_is_indentation_insensitive():
    """RR30-25 duplicate leg (green both sides since S30-123's
    normalized dedup — pinned here so the leg cannot regress): a
    col-0 include in the buffer suppresses the indented variant of
    the same header; the genuinely-missing case still restores."""
    from capybase.member_lookup import apply_include_rows
    assert apply_include_rows(
        '#include "g.h"\nint main() { return 0; }\n', ["g.h"]) is None
    out = apply_include_rows('#include "a.h"\nint x;\n', ["b.h"])
    assert out is not None and '#include "b.h"' in out
