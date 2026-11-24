"""TRIAL-R60 fixes — the two registered ICs from the deep forensics:

IC-DID-YOU-MEAN (duckdb-0083): the rename rung's one-line variant
cleared the diagnostic's line and the re-gate failed on the NEXT use
of the era-retired symbol — the class is a whole-symbol rename and
the compiler's `did you mean 'Node4'?` is a free rename map. The
file-wide variant rewrites every word-boundary occurrence, gated.

IC-DECLDEF-V2 (duckdb-0120): the 0139 class INVERTED — the refactor
REMOVED the declaration (and the oracle's def); our buffer kept the
def. V2: the header search covers the INCLUDE TREE (0120's header
lived at src/include/duckdb/... while the same-dir-only search
silently missed it), every internal decline names itself through the
out-param (the two live events carried an EMPTY reason), and a
header declaring no such method drives the REMOVAL arm.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from capybase.conflict_model import (
    ConflictSide, ConflictUnit, CandidateResolution)
from capybase.deterministic_rungs import (
    _file_wide_rename_buffer, _try_decldef_mismatch_repair,
    _decldef_alignment_decline_reason)


def test_file_wide_rename_rewrites_every_boundary():
    """0083's shape: many `Node` uses, `NodePtr`/`Node4` untouched,
    every word-boundary Node becomes the compiler's hint."""
    buf = ("Node *n = Node::get();\n"
           "NodePtr p;\n"
           "return Node::leaf(n);\n")
    out = _file_wide_rename_buffer(buf, "Node", "Node4")
    assert out == ("Node4 *n = Node4::get();\n"
                   "NodePtr p;\n"
                   "return Node4::leaf(n);\n")
    assert _file_wide_rename_buffer(buf, "Node", "Node") is None
    assert _file_wide_rename_buffer("x = 1;\n", "Node", "Node4") is None


# ---- the 0120 shapes, re-created in synthetic code (a depot scale
# stands in for the case's class; the file paths stay the case's own —
# they are what drives the include-tree search) ----

_CG_ERR = ("src/parser/peg/compiled_grammar.cpp:14:1: error: "
           "no declaration matches \u2018depot::ParcelScale::"
           "ParcelScale()\u2019")

_CG_BUF = ("#include \"x.hpp\"\n"
           "ParcelScale::ParcelScale() : tare_offset(0) {\n"
           "\tzero_without_sheet();\n"
           "}\n"
           "ParcelScale::ParcelScale(const CalibrationSheet &sheet) {\n"
           "\tzero_with(sheet);\n"
           "}\n")

_CG_HDR_NO_DEFAULT = ("class ParcelScale {\n"
                      "public:\n"
                      "\tParcelScale(const CalibrationSheet &sheet);\n"
                      "};\n")


def _align_unit():
    s = lambda label, t: ConflictSide(label=label, text=t)
    return ConflictUnit(
        session_id="s", step_index=1,
        path="src/parser/peg/g.cpp", unit_id="g.cpp:1:0",
        language="cpp", base=s("BASE", "b"),
        current=s("CURRENT_UPSTREAM_SIDE", "c"),
        replayed=s("REPLAYED_COMMIT_SIDE", "r"),
        original_worktree_text="", marker_span=None)


def _cg_unit():
    s = lambda label, t: ConflictSide(label=label, text=t)
    return ConflictUnit(
        session_id="s", step_index=1,
        path="src/parser/peg/compiled_grammar.cpp",
        unit_id="cg.cpp:1:0", language="cpp",
        base=s("BASE", "b"), current=s("CURRENT_UPSTREAM_SIDE", "c"),
        replayed=s("REPLAYED_COMMIT_SIDE", "r"),
        original_worktree_text=_CG_BUF, marker_span=None)


def _cand(text):
    return CandidateResolution(
        candidate_id="cg.cpp:1:0:cand", unit_id="cg.cpp:1:0",
        model_name="deterministic", resolved_text=text,
        prompt_version="x", provenance="deterministic_source_current_only",
        self_reported_confidence=0.0, explanation="")


def _reader(files: dict):
    def read(rel):
        if rel in files:
            return files[rel].encode()
        raise FileNotFoundError(rel)
    return read


_INC_HDR = "src/include/duckdb/parser/peg/compiled_grammar.hpp"


def _drive(read_file, buf=_CG_BUF):
    why = []
    det = _try_decldef_mismatch_repair(
        [SimpleNamespace(message=_CG_ERR)], buf,
        [(_cg_unit(), _cand(buf))], 0, read_file=read_file, decline=why)
    return det, why


def test_the_0120_removal_arm_via_the_include_tree():
    """The header (found through src/include/duckdb/...) declares NO
    default ctor — the def follows the declaration out; the kept ctor
    survives; the decline notes the arm."""
    det, why = _drive(_reader({_INC_HDR: _CG_HDR_NO_DEFAULT}))
    assert det is not None
    cand = det[0][1]
    assert cand.provenance == "deterministic_decldef_alignment"
    txt = cand.resolved_text
    assert "ParcelScale::ParcelScale()" not in txt
    assert "zero_without_sheet" not in txt
    assert ("ParcelScale::ParcelScale(const CalibrationSheet &sheet)"
            in txt)
    assert "zero_with(sheet)" in txt
    assert why == ["removed_undeclared_definition"]


def test_include_tree_header_alignment_arm():
    """V2's overload law: the header DECLARES the def's exact
    parameter list under DIFFERENT qualifiers — the alignment rewrite
    fires with the quals restored (the 0139 class through the header
    path, not the removal)."""
    hdr = ("class G {\n"
           "public:\n"
           "\tvoid method(CalibrationSheet &sheet) const;\n"
           "};\n")
    buf = ("#include \"g.hpp\"\n"
           "void G::method(CalibrationSheet &sheet) {\n"
           "\tbody(sheet);\n"
           "}\n")
    err = _CG_ERR.replace(
        "depot::ParcelScale::ParcelScale()", "G::method()")
    err = err.replace("ParcelScale()", "method()")
    why = []
    from capybase.deterministic_rungs import _try_decldef_mismatch_repair
    det = _try_decldef_mismatch_repair(
        [SimpleNamespace(message=err)], buf,
        [(_align_unit(), _cand(buf))], 0,
        read_file=_reader({"src/include/duckdb/parser/peg/g.hpp": hdr}),
        decline=why)
    assert det is not None, why
    txt = det[0][1].resolved_text
    assert "void G::method(CalibrationSheet &sheet) const {" in txt
    assert "body(sheet);" in txt


def test_internal_declines_name_themselves():
    """The empty-reason bug pinned: every internal decline appends its
    reason to the out-param (the wiring journals it)."""
    det, why = _drive(_reader({}))
    assert det is None and why == ["no_declaration_found"]
    # the vocabulary wrapper still classifies the class correctly
    assert _decldef_alignment_decline_reason(
        [SimpleNamespace(message=_CG_ERR)], [],
        read_file=lambda p: b"x") is None


def test_the_wiring_wires_both_fixes():
    """The RR54-01 source idiom (both seats are inline in the deep
    repair ladder): the file-wide rename variant rides after the
    single-line gate_still_fails; the decldef wiring passes the
    decline out-param and journals its first entry."""
    src = (Path(__file__).resolve().parent.parent
           / "src" / "capybase" / "orchestrator.py").read_text()
    for needle in ("_file_wide_rename_buffer as _fwr",
                   '"variant": "file"',
                   'decline=_dd_why',
                   "(_dd_why[0] if _dd_why",
                   "else _dd_reason)"):
        assert needle in src, needle
