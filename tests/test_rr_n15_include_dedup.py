"""RR-N-15 (REVIEW-REPORT round 2, HIGH): _try_include_local_dedup
classified includes against ``accepted[0][0].base.text`` — a member-split
SLICE that lacks the file header's include block, so every file-header
include read as ADDED and a pre-existing include whose header declares a
locally-defined class could be REMOVED (the rung breaking the build while
"fixing" a redefinition).
"""

from __future__ import annotations

import inspect

from capybase.conflict_model import (
    CandidateResolution,
    ConflictSide,
    ConflictUnit,
)
from capybase.orchestrator import (
    Orchestrator,
    _try_include_local_dedup,
)


# The spliced buffer: the PRE-EXISTING file-header include plus a full
# local definition of the very class the header declares.
_ORIGINAL = (
    '#include "widget.h"\n'
    '<<<<<<< H\n'
    "int local_a = 1;\n"
    "=======\n"
    "int local_b = 2;\n"
    ">>>>>>> b\n"
    "class Widget {\n"
    "    int x;\n"
    "};\n"
)
_RESOLVED = "int local_a = 1;\n"
_FULL_BASE = (
    '#include "widget.h"\n'
    "int preamble = 0;\n"
    "class Widget {\n"
    "    int x;\n"
    "};\n"
)
_SLICE_BASE = "int local_a = 0;\n"     # the member-split slice: NO includes


def _unit():
    return ConflictUnit(
        session_id="s", step_index=1, path="src/w.cpp", language="cpp",
        conflict_type="UU", unit_id="src/w.cpp:1:0",
        unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=_SLICE_BASE),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=_RESOLVED),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text="int local_b = 2;\n"),
        original_worktree_text=_ORIGINAL, marker_span=(1, 5),
    )


def _cand():
    return CandidateResolution(
        candidate_id="c0", unit_id="src/w.cpp:1:0", model_name="t",
        prompt_version="v", resolved_text=_RESOLVED,
        provenance="plain_llm")


def _failures():
    from capybase.verification import VerificationFailure
    return [VerificationFailure(
        validator="syntax", severity="error",
        message="src/w.cpp:8:1: error: redefinition of 'Widget'")]


def _repo(tmp_path):
    hdr = tmp_path / "widget.h"
    hdr.write_text("#pragma once\nclass Widget {\n    int y;\n};\n")
    return str(tmp_path)


def test_rr_n15_slice_base_misclassifies_the_include_as_added(tmp_path):
    """The OLD behavior, locked as the gate's function: with only the
    member-split slice as base (no include block), the pre-existing
    include reads as ADDED and the rung REMOVES it — the exact
    misclassification (kept as the contrast leg; the repair's own
    revalidation may catch the damage downstream, but the classification
    itself is what RR-N-15 fixes)."""
    det, diag = _try_include_local_dedup(
        _failures(), _ORIGINAL, [(_unit(), _cand())], repo_root=_repo(tmp_path))
    assert det is not None and diag == "include_local"
    assert '#include "widget.h"' not in det[0][1].resolved_text


def test_rr_n15_whole_file_base_keeps_the_pre_existing_include(tmp_path):
    """THE fix: the caller-supplied stage-1 whole-file base carries the
    header include → it is pre-existing → the rung declines and the
    include survives."""
    det, diag = _try_include_local_dedup(
        _failures(), _ORIGINAL, [(_unit(), _cand())],
        repo_root=_repo(tmp_path), base_text=_FULL_BASE)
    assert det is None and diag == "no_collision"


def test_rr_n15_caller_supplies_the_stage_one_base():
    """The wiring: _whole_file_repair's call feeds base_text=_il_base,
    read from read_stage_blob(path, 1) just above — the RR-N-14 idiom."""
    src = inspect.getsource(Orchestrator._whole_file_repair)
    assert "base_text=_il_base" in src
    block = src[src.index("RR-N-15: the rung's base classification"):]
    assert "read_stage_blob(path, 1)" in block[:block.index("_try_include")]
