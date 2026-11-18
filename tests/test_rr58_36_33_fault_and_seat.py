"""RR58-36 + RR58-33 — the fault contract's completion and the seat
the R71-IC2 wiring never pinned.

RR58-36: the union bar's three landings disagreed on what a
measurement FAULT means — silent skip at F1, a fabricated 1.0 at
phase2 (RR58-30's cure), and a pre-measure veto at the accept arm.
The consolidation: the accept arm calls the helper BARE (the helper
IS the gate; no double-parse), and the helper journals
``takeover_union_bar_fault`` on the EXCEPTION arm only — a None
RETURN (a non-marker original) stays R68-IC2's clean decline.

RR58-33: the R71-IC2 seat pin — the wiring through
``_portfolio_dup_weave`` (the union-rich duplicate-failing side gets
its eradication pass; a non-duplicate control still declines).
"""
from types import SimpleNamespace as NS

import capybase.orchestrator as orch_mod
from capybase.orchestrator import (
    Orchestrator, _portfolio_dup_weave, _takeover_union_bar_flag)


ORIGINAL = (
    "pre();\n"
    "<<<<<<< H\n"
    "cur_one();\n"
    "=======\n"
    "rep_one();\n"
    "rep_two();\n"
    "rep_three();\n"
    "rep_four();\n"
    ">>>>>>> b\n"
    "post();\n"
)
CURRENT_TAKE = "pre();\ncur_one();\npost();\n"


def _orch(events: list):
    o = Orchestrator.__new__(Orchestrator)
    o.config = NS(features=NS(takeover_union_bar=True))
    o.journal = NS(emit=lambda name, payload, **kw: events.append(
        (name, payload)))
    o.step = 1
    return o


def test_rr58_36_measure_fault_journals_and_writes_stand(monkeypatch):
    """The helper's EXCEPTION arm: the fault is JOURNALED (the
    honesty layer's failure visible at every landing), the step does
    NOT escalate, and the write stands."""
    import capybase.merge_intent as mi

    def _boom(original, buffer):
        raise RuntimeError("measure failed")
    monkeypatch.setattr(mi, "conflict_union_presence", _boom)
    events: list = []
    res = NS(escalated=False, reason="")
    _takeover_union_bar_flag(_orch(events), "p", "current",
                             ORIGINAL, CURRENT_TAKE, res)
    assert res.escalated is False           # the write stands
    assert [e[0] for e in events] == ["takeover_union_bar_fault"]
    assert events[0][1]["side"] == "current"


def test_rr58_33_the_dup_weave_seat_repairs_and_controls_decline():
    """THE R71-IC2 SEAT (the prusaslicer-0012 shape — the rung is
    C/C++-scoped): a union-rich buffer failing ONLY on the duplicate
    class weaves past it (the duplicate erased); a non-duplicate
    failure declines with the standing outcome."""
    dup = ("class Options {\n"
           "public:\n"
           "    int custom_options() { return 42; }\n"
           "    void other();\n"
           "    int custom_options() { return 42; }\n"
           "};\n")
    from capybase.conflict_model import (
        CandidateResolution, ConflictSide, ConflictUnit)
    import capybase.marker_sides as ms_mod
    unit = ConflictUnit(
        session_id="s", step_index=1, path="p.cpp", language="cpp",
        unit_id="p:1:0", conflict_type="UU",
        unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=""),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=dup),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=dup),
        original_worktree_text=dup, marker_span=(0, 0))
    cand = CandidateResolution(
        candidate_id="p:1:0:llm", unit_id=unit.unit_id,
        model_name="m", resolved_text=dup, prompt_version="t")
    events: list = []
    o = _orch(events)
    o.git = NS(repo="stub")
    o.verification = NS(verify_file=lambda *a, **k: NS(
        passed=True, hard_failures=[], resolved_text=None))
    # the resolved-buffer seam: the repaired list's own text
    _orig_rb = ms_mod._resolved_buffer
    ms_mod._resolved_buffer = (
        lambda original, accepted: accepted[0][1].resolved_text)
    # marker-free original: the rung's INTERNAL splice (its own
    # _resolved_buffer binding) composes from this text — markers
    # here would trip its markers_in_repaired guard.
    out = _portfolio_dup_weave(
        o, "p.cpp", "cpp", "pre();\npost();\n",
        [(unit, cand)],
        NS(passed=False, hard_failures=[
            NS(message="p.cpp:5:9: error: method 'custom_options' "
                       "defined more than once")]))
    assert out is not None, "the union-rich duplicate weaves"
    assert out[0].count("int custom_options()") == 1

    # the non-duplicate control: the same shape failing on an
    # unrelated class declines (None — the standing outcome)
    out2 = _portfolio_dup_weave(
        o, "p.cpp", "cpp", "pre();\npost();\n",
        [(unit, cand)],
        NS(passed=False, hard_failures=[
            NS(message="p.cpp:3:9: error: expected ',' found '}'")]))
    assert out2 is None
    ms_mod._resolved_buffer = _orig_rb


def test_rr58_33_the_landing_wiring_end_to_end():
    """RR58-33's WIRING pin (the loop landing, extracted into
    _portfolio_land_pick): the collected passers flow through the
    REAL pick → the journal carries union_share + picked_by → the
    union bar flag fires at THIS landing on a union-poor pick. The
    gate → pick → journal → flag chain, one seat."""
    from capybase.orchestrator import _portfolio_land_pick

    ORIGINAL_WIRING = (
        "pre();\n<<<<<<< H\ncur_line();\n=======\nrep_one();\nrep_two();\n"
        "rep_three();\nrep_four();\n>>>>>>> b\npost();\n")
    # the live shape: a vacuous current passer vs a union-rich replayed
    CUR_TAKE = "pre();\ncur_line();\npost();\n"
    REP_TAKE = ("pre();\nrep_one();\nrep_two();\nrep_three();\n"
                "rep_four();\npost();\n")
    passers = [
        ("current", 0.04, [NS(unit_id="c")], CUR_TAKE, NS(passed=True)),
        ("replayed", 0.98, [NS(unit_id="r")], REP_TAKE, NS(passed=True)),
    ]
    events: list = []
    o = _orch(events)
    res = NS(escalated=False, reason="")
    side, share, cands, buf, _val = _portfolio_land_pick(
        o, "p.cpp", res, ORIGINAL_WIRING, passers)
    assert side == "replayed" and share == 0.98
    assert "rep_four" in buf
    assert res.escalated is False           # union-rich: no flag
    wfp = [p for n, p in events if n == "whole_file_portfolio"]
    assert wfp and wfp[0]["picked_by"] == "union_share"
    assert wfp[0]["union_share"] == 0.98

    # the union-poor single passer: the SAME seat flags (the write
    # stands — the bar's law at this landing)
    events2: list = []
    o2 = _orch(events2)
    res2 = NS(escalated=False, reason="")
    side2, share2, _c, buf2, _v = _portfolio_land_pick(
        o2, "p.cpp", res2, ORIGINAL_WIRING,
        [("current", 0.25, [NS(unit_id="c")], CUR_TAKE,
          NS(passed=True))])
    assert (side2, share2) == ("current", 0.25)
    assert res2.escalated is True
    assert any(n == "takeover_union_bar" for n, _p in events2)
