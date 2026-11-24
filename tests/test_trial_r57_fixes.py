"""TRIAL-R57 fixes — the two registered contributions from the
duckdb-0139 forensics (the `no declaration matches` class):

IC-DECLDEF-MISMATCH, the WEAVE half — the marker span is the def's
parameter tail; BOTH arms are dead against the header's declaration
(current = the arm that ADDS a trailing parameter and carries
`const`, replayed = the arm with neither, the declaration =
replayed's parameter list WITH `const` — a form neither arm
carries). The compiling answer is the cross-arm sub-line weave
(replayed's parameter list wearing current's qualifier) — the
flight's shapes, re-created below in synthetic code, pin the rung's
output to the ORACLE's span byte-for-byte.

IC-DECLDEF-MISMATCH, the ALIGNMENT half — the header's declaration
is the authority the compiler enforces; the definition is rewritten
to the declared parameter list + qualifiers when the body never names
the difference (the dropped-parameter class declines into the weaver's
territory instead of shipping a candidate the gate would refuse).
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from capybase.conflict_model import (
    ConflictSide, ConflictUnit, CandidateResolution)
from capybase.deterministic_rungs import (
    _signature_tail_weave_decline_reason, _try_signature_tail_weave,
    _decldef_alignment_decline_reason, _try_decldef_mismatch_repair)

# ---- the duckdb-history-0139 shapes, re-created in synthetic code
# (an irrigation controller stands in for the case's parser; only the
# parameter path stays the case's own) ----
_IND = " " * 44
CUR_ARM = (_IND + "Pump &pump,\n"
           + _IND + "millivolts &probe_level) const {\n"
           + "\tsamples.push_back(probe_level);")
REP_ARM = (_IND + "Pump &pump) {\n"
           + "\treturn pump.NominalRate();")
ORACLE_SPAN = (_IND + "Pump &pump) const {\n"
               + "\treturn pump.NominalRate();")
ERR_0139 = (
    "../../../../../src/parser/peg/transformer/peg_transformer_factory"
    ".cpp:90:26: error: no declaration matches 'greenhouse::unique_ptr<"
    "greenhouse::WateringPlan> greenhouse::ValveScheduler::"
    "PlanCycle(greenhouse::Pump&, greenhouse::Valve&, "
    "greenhouse::Probe&, greenhouse::millivolts&)'")


def _unit(arms=True):
    s = lambda label, t: ConflictSide(label=label, text=t)
    return ConflictUnit(
        session_id="s", step_index=1,
        path="src/parser/peg/transformer/peg_transformer_factory.cpp",
        unit_id="f.cpp:1:0", language="cpp",
        base=s("BASE", REP_ARM),
        current=s("CURRENT_UPSTREAM_SIDE", CUR_ARM),
        replayed=s("REPLAYED_COMMIT_SIDE", REP_ARM),
        original_worktree_text="x", marker_span=(1, 4))


def _cand(text):
    return CandidateResolution(
        candidate_id="f.cpp:1:0:current_only", unit_id="f.cpp:1:0",
        model_name="deterministic", resolved_text=text,
        prompt_version="x", provenance="deterministic_source_current_only",
        self_reported_confidence=0.0, explanation="")


def test_signature_tail_weave_recovers_the_oracle_span():
    """THE flight's shape: the take used current's arm (the added
    parameter + `const`, dead); the weave splices current's qualifier
    onto REPLAYED's arm — byte-for-byte ORACLE_SPAN (the oracle's
    shape, in this file's synthetic text)."""
    det = _try_signature_tail_weave(
        [SimpleNamespace(message=ERR_0139)], "orig",
        [(_unit(), _cand(CUR_ARM))], 0)
    assert det is not None
    unit, cand = det[0]
    assert cand.provenance == "deterministic_signature_tail_weave"
    assert cand.resolved_text == ORACLE_SPAN
    assert "const" in cand.explanation
    # the decline reason agrees the rung should fire
    assert _signature_tail_weave_decline_reason(
        [SimpleNamespace(message=ERR_0139)],
        [(_unit(), _cand(CUR_ARM))]) is None


def test_signature_tail_weave_reverse_direction():
    """The take used REPLAYED's arm (no added parameter, no `const`,
    dead the other way): the weave takes replayed's OWN quals (none)
    onto CURRENT's arm — the mirrored candidate; the re-gate decides
    which lives."""
    det = _try_signature_tail_weave(
        [SimpleNamespace(message=ERR_0139)], "orig",
        [(_unit(), _cand(REP_ARM))], 0)
    assert det is not None
    woven = det[0][1].resolved_text
    assert woven.startswith(_IND + "Pump &pump,")
    assert woven.splitlines()[1].rstrip() == _IND + "millivolts &probe_level) {"


def test_signature_tail_weave_declines():
    """The vocabulary: wrong diagnostic class, identical qualifiers,
    a resolution that is not an arm verbatim (already a weave)."""
    u, c = _unit(), _cand(CUR_ARM)
    pair = [(u, c)]
    no_diag = [SimpleNamespace(message="error: 'x' undeclared")]
    assert _try_signature_tail_weave(no_diag, "o", pair, 0) is None
    assert _signature_tail_weave_decline_reason(
        no_diag, pair) == "not_the_mismatch_class"

    same = ConflictUnit(**{
        **u.model_dump(),
        "current": ConflictSide(label="CURRENT_UPSTREAM_SIDE",
                                text=REP_ARM),
        "replayed": ConflictSide(label="REPLAYED_COMMIT_SIDE",
                                 text=REP_ARM)})
    assert _signature_tail_weave_decline_reason(
        [SimpleNamespace(message=ERR_0139)],
        [(same, _cand(REP_ARM))]) == "no_weavable_unit"

    chimera = _cand(REP_ARM.replace("pump", "pump_x"))
    assert _signature_tail_weave_decline_reason(
        [SimpleNamespace(message=ERR_0139)],
        [(u, chimera)]) == "no_weavable_unit"


# ---- the alignment half ----

_HDR_DECL = ("class Cls {\n"
             "    unique_ptr<Step> method(Valve &valve, "
             "Probe &probe) const;\n"
             "};\n")


def _align_unit():
    s = lambda label, t: ConflictSide(label=label, text=t)
    return ConflictUnit(
        session_id="s", step_index=1, path="src/x.cpp",
        unit_id="x.cpp:1:0", language="cpp",
        base=s("BASE", "b"), current=s("CURRENT_UPSTREAM_SIDE", "c"),
        replayed=s("REPLAYED_COMMIT_SIDE", "r"),
        original_worktree_text="X", marker_span=None)


_ORIG_ALIGN = ("#include \"x.hpp\"\n"
               "unique_ptr<Step> Cls::method(Valve &valve, "
               "Probe &probe) {\n"
               "    return step(valve, probe);\n"
               "}\n")


def test_decldef_alignment_rewrites_to_the_declaration():
    """The header declares `(Valve&, Probe&) const`; the buffer's def
    lacks `const` — the def is rewritten to the declared form, body
    untouched."""
    def read(rel):
        assert rel in ("src/x.hpp", "src/x.h"), rel
        return _HDR_DECL.encode()

    det = _try_decldef_mismatch_repair(
        [SimpleNamespace(message=ERR_0139.replace(
            "PlanCycle", "method"))],
        _ORIG_ALIGN, [(_align_unit(), _cand(_ORIG_ALIGN))], 0,
        read_file=read)
    assert det is not None
    cand = det[0][1]
    assert cand.provenance == "deterministic_decldef_alignment"
    assert ("Probe &probe) const {" in cand.resolved_text)
    assert "return step(valve, probe);" in cand.resolved_text


def test_decldef_alignment_declines_dropped_param_bodies():
    """The 0139 body class LAW-MOVED by IC-DECLDEF-V2 (TRIAL-R60):
    the def's parameter list matches NO declared overload — the old
    decline was for the ALIGNMENT rewrite (keeping a body that names
    dropped params under a rewritten signature); V2 drives the
    REMOVAL arm instead (def+body leave together — coherent by
    construction, the re-gate is the rail). The decline survives for
    the MATCHING-overload-with-dropped-params shape."""
    orig = ("#include \"x.hpp\"\n"
            "S Cls::method(Valve &valve, Extra &e) {\n"
            "    return use(e);\n"
            "}\n")

    def read(rel):
        return ("class Cls {\n"
                "    S method(Valve &valve) const;\n"
                "};\n").encode()

    det = _try_decldef_mismatch_repair(
        [SimpleNamespace(message=ERR_0139.replace(
            "PlanCycle", "method"))],
        orig, [(_align_unit(), _cand(orig))], 0, read_file=read)
    # V2: the unlisted overload is REMOVED (body and all)
    assert det is not None
    txt = det[0][1].resolved_text
    assert "use(e)" not in txt and "Extra &e" not in txt


def test_decldef_alignment_decline_vocabulary():
    """no diagnostic -> not_the_mismatch_class; no reader -> the
    honest no_reader."""
    no_diag = [SimpleNamespace(message="error: 'x' undeclared")]
    assert _decldef_alignment_decline_reason(
        no_diag, []) == "not_the_mismatch_class"
    assert _decldef_alignment_decline_reason(
        [SimpleNamespace(message=ERR_0139)], [], read_file=None
    ) == "no_reader"


def test_the_two_seats_wired_in_the_ladder():
    """The RR54-01 source idiom (the repair ladder is undiscoverable
    in a unit pin): both seats wired before parameter coherence, the
    tried-tags, the decline events, and the staging through
    _accept_wf_deterministic_repair with the registered provenances."""
    src = (Path(__file__).resolve().parent.parent
           / "src" / "capybase" / "orchestrator.py").read_text()
    for needle in ('f"sigtail:{_sig}"', 'f"decldef:{_sig}"',
                   '"signature_tail_weave_skipped"',
                   '"decldef_alignment_skipped"',
                   '"deterministic_signature_tail_weave"',
                   '"deterministic_decldef_alignment"'):
        assert needle in src, needle
    # both seats sit BEFORE the paramsig seat (the more specific
    # signature classes engage first)
    i_sig = src.index('f"sigtail:{_sig}"')
    i_dd = src.index('f"decldef:{_sig}"')
    i_pc = src.index('f"paramsig:{_sig}"')
    assert i_sig < i_pc and i_dd < i_pc
    # the provenances are registered (the gate's taxonomy law)
    from capybase.provenance import PROVENANCE_VALUES
    assert "deterministic_signature_tail_weave" in PROVENANCE_VALUES
    assert "deterministic_decldef_alignment" in PROVENANCE_VALUES
