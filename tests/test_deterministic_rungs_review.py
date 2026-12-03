"""Tests for deterministic C/C++ repair rungs (fix-it carrier safety,
side-consensus brace signs, and side-consistency deterministic ordering)."""
from __future__ import annotations

import shutil
from types import SimpleNamespace

import pytest

from capybase.conflict_model import CandidateResolution, ConflictSide, ConflictUnit
from capybase.deterministic_rungs import (
    _try_gcc_fixit_repair,
    _try_side_consensus_repair,
    _try_side_consistency_repair,
)

GCC = shutil.which("gcc")


def _wf_unit(path: str, lang: str, cur: str, rep: str, base: str = "") -> ConflictUnit:
    return ConflictUnit(
        session_id="s", step_index=1, path=path, language=lang,
        conflict_type="UU", unit_id=f"{path}:wf", unit_kind="whole_file",
        base=ConflictSide(label="BASE", text=base or cur),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=cur),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=rep),
        original_worktree_text=cur, marker_span=None,
    )


def _cand(unit: ConflictUnit, text: str) -> CandidateResolution:
    return CandidateResolution(
        candidate_id=f"{unit.unit_id}:llm", unit_id=unit.unit_id,
        model_name="m", resolved_text=text,
        prompt_version="v", provenance="plain_llm",
    )


@pytest.mark.skipif(not GCC, reason="gcc not installed")
def test_gcc_fixit_second_write_roundtrips_surrogateescape_carriers():
    """The monotonicity re-check temp write must accept lone-surrogate
    carrier bytes (non-UTF-8 bytes in comments/strings) without raising
    UnicodeEncodeError or leaking temp files."""
    src = (
        "// caf\udce9\n"
        "int foo = 1;\n"
        "int f(void) { return fooo; }\n"
    )
    unit = _wf_unit("src/a.c", "c", src, src)
    cand = _cand(unit, src)
    failures = [SimpleNamespace(
        message="src/a.c:3:22: error: 'fooo' undeclared (first use in this function)"
    )]
    out = _try_gcc_fixit_repair(failures, src, [(unit, cand)], 0)
    assert out is not None
    assert "return foo;" in out[0][1].resolved_text
    assert "\udce9" in out[0][1].resolved_text


def test_side_consensus_brace_arms_append_missing_and_remove_extra():
    """brace_delta is opens - closes: a candidate missing its closing '}' has
    delta +1 (> sides' 0) and must append '}'; one with an extra '}' has
    delta -1 (< sides' 0) and must strip the trailing '}'."""
    balanced = "int f(void) {\n    return 1;\n}\n"
    missing_close = "int f(void) {\n    return 1;\n"
    extra_close = "int f(void) {\n    return 1;\n}\n}\n"
    u = _wf_unit("src/b.c", "c", balanced, balanced)

    out_missing = _try_side_consensus_repair(
        [], missing_close, [(u, _cand(u, missing_close))], 0)
    assert out_missing is not None
    assert out_missing[0][1].resolved_text.count("{") == out_missing[0][1].resolved_text.count("}")

    out_extra = _try_side_consensus_repair(
        [], extra_close, [(u, _cand(u, extra_close))], 0)
    assert out_extra is not None
    assert out_extra[0][1].resolved_text.count("{") == out_extra[0][1].resolved_text.count("}")
