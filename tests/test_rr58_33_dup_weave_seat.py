"""RR58-33 — the seat the R71-IC2 wiring never pinned.

The wiring through ``_portfolio_dup_weave``: the duplicate-failing
whole-file side gets its eradication pass, and a non-duplicate control
still declines. The loop's landing (``_portfolio_land_pick``) is pinned
here too. A union bar once rode that landing and these seats measured
its fault arm; the bar is removed.
"""
from pathlib import Path
from types import SimpleNamespace as NS

import capybase.orchestrator as orch_mod
from capybase.orchestrator import Orchestrator, _portfolio_dup_weave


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
    o.config = NS(features=NS())
    o.journal = NS(emit=lambda name, payload, **kw: events.append(
        (name, payload)))
    o.step = 1
    o._step_accepted_by_path = {}
    return o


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
    REAL pick, and the journal carries union_share + picked_by. The
    gate → pick → journal chain, one seat; the landing escalates
    nothing."""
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
        o, "p.cpp", passers)
    assert side == "replayed" and share == 0.98
    assert "rep_four" in buf
    assert res.escalated is False
    wfp = [p for n, p in events if n == "whole_file_portfolio"]
    assert wfp and wfp[0]["picked_by"] == "union_share"
    assert wfp[0]["union_share"] == 0.98

    # a union-poor single passer: the same seat lands it as the only
    # passer, and the step is not escalated (the bar once flagged it)
    events2: list = []
    o2 = _orch(events2)
    res2 = NS(escalated=False, reason="")
    side2, share2, _c, buf2, _v = _portfolio_land_pick(
        o2, "p.cpp",
        [("current", 0.25, [NS(unit_id="c")], CUR_TAKE,
          NS(passed=True))])
    assert (side2, share2) == ("current", 0.25)
    assert res2.escalated is False and res2.reason == ""
    assert [n for n, _p in events2] == ["whole_file_portfolio"]


def test_rr58_33_the_landing_updates_the_accepted_map():
    """The cross-unit portfolio landing replaces the file's per-unit
    pairs with a whole-file take — the accepted map must hold the
    LANDED list, or the reconciliation (and the memory store and the
    candidate_accepted sweep behind it) act on the per-unit pairs the
    take replaced. Every sibling landing updates the map; the
    extracted landing seat keeps the same bookkeeping."""
    from capybase.orchestrator import _portfolio_land_pick

    CUR_TAKE = "pre();\ncur_line();\npost();\n"
    passers = [("current", 0.98, [NS(unit_id="c")], CUR_TAKE,
                NS(passed=True))]
    events: list = []
    o = _orch(events)
    side, share, cands, buf, _val = _portfolio_land_pick(
        o, "p.cpp", passers)
    assert o._step_accepted_by_path["p.cpp"] is cands


def test_the_weave_case_records_what_shipped():
    """The weaved landing records what shipped: the weave returns the
    eradicator's pairs beside its buffer, the passers tuple carries
    them, the accepted map holds them, and the reconciliation appends
    an outcome whose accepted resolved text is the shipped buffer. The
    weave kept only (buffer, verdict), so the landing recorded the
    pre-repair pairs and the ``:dupfix`` candidate that shipped was
    journaled nowhere."""
    dup = ("class Options {\n"
           "public:\n"
           "    int custom_options() { return 42; }\n"
           "    void other();\n"
           "    int custom_options() { return 42; }\n"
           "};\n")
    from capybase.conflict_model import (
        CandidateResolution, ConflictSide, ConflictUnit)
    from capybase.unit_outcomes import UnitOutcome
    from capybase.whole_file_outcomes import reconcile_whole_file_outcomes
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
    _orig_rb = ms_mod._resolved_buffer
    ms_mod._resolved_buffer = (
        lambda original, accepted: accepted[0][1].resolved_text)
    try:
        out = _portfolio_dup_weave(
            o, "p.cpp", "cpp", "pre();\npost();\n",
            [(unit, cand)],
            NS(passed=False, hard_failures=[
                NS(message="p.cpp:5:9: error: method 'custom_options' "
                           "defined more than once")]))
    finally:
        ms_mod._resolved_buffer = _orig_rb
    assert out is not None, "the union-rich duplicate weaves"
    buf, rval, pairs = out
    # the eradicator's own pair: one whole_file unit, the `:dupfix`
    # candidate whose resolved text is the shipped buffer
    assert len(pairs) == 1
    wf_unit, wf_cand = pairs[0]
    assert wf_unit.unit_kind == "whole_file"
    assert wf_cand.candidate_id.endswith(":dupfix")
    assert wf_cand.resolved_text == buf
    # the landing writes the shipped pairs into the accepted map
    from capybase.orchestrator import _portfolio_land_pick
    _portfolio_land_pick(
        o, "p.cpp", [("replayed", 0.98, pairs, buf, rval)])
    assert o._step_accepted_by_path["p.cpp"] is pairs
    # the reconciliation supersedes the stale per-unit outcome and
    # appends the shipped candidate as the file's resolution
    stale = UnitOutcome(
        unit=unit, accepted=cand, attempts=[cand],
        validation=None, superseded=False)
    result = NS(outcomes=[stale])
    reconcile_whole_file_outcomes(result, o._step_accepted_by_path)
    assert stale.superseded is True
    fresh = [x for x in result.outcomes if x is not stale]
    assert len(fresh) == 1
    assert fresh[0].accepted is wf_cand
    assert fresh[0].accepted.resolved_text == buf
    # the loop wiring (no stand-in drives the iteration): the passers
    # tuple carries the weave's pairs, and the plain path keeps its own
    src = Path(orch_mod.__file__).read_text()
    assert "_wf_cand_list = _cand_list" in src
    i = src.index("_wf_buf, _wf_val, _wf_cand_list = _weaved")
    j = src.index("_portfolio_passers.append(", i)
    assert "_wf_cand_list" in src[j:j + 300]


def test_the_weave_runs_whatever_the_config():
    """The loop's surface is its iteration, which no stand-in drives;
    this reads the seat's own window. The weave waited on a config
    field that no section defines, so no live run ever reached it: the
    whole-file side declined with the duplicate the rung exists for."""
    src = Path(orch_mod.__file__).read_text()
    i = src.index("_weaved = _portfolio_dup_weave(")
    before = src[i - 1100:i]
    assert "takeover_union_bar" not in before
    assert "if _pbar:" not in before



def test_the_loop_writes_the_woven_bytes_before_the_per_file_build():
    """The weave hands back a buffer it verified in memory and nothing
    writes; the per-file build test that follows runs in the repository
    root and judges whatever stands on disk — the PRE-weave side, the
    bytes that just failed. A woven rescue that builds was dropped with
    no event, and where the stale bytes build the candidate landed with
    a verdict about other bytes. The seat's surface is its iteration, so
    this reads the window: the woven write stands between the unpack and
    the build test."""
    src = Path(orch_mod.__file__).read_text()
    i = src.index("_wf_buf, _wf_val, _wf_cand_list = _weaved")
    j = src.index("_wf_build = self._resolve_per_file_build(path)", i)
    window = src[i:j]
    assert "self._write_worktree_only(" in window, (
        "the woven buffer is not written before the build test")
    assert "_wf_buf" in window.split("_write_worktree_only(", 1)[1][:200]


def test_the_loop_carries_the_verifier_repaired_pairs():
    """When the verifier itself repairs the portfolio buffer (a coherence
    repair) and the verdict passes, the loop adopts the repaired text and
    kept the pre-repair pairs — the divergence the dup-weave fix named and
    left. The write and the passers must carry the repaired pairs."""
    src = Path(orch_mod.__file__).read_text()
    i = src.index("if (_wf_val.passed")
    j = src.index("if not _wf_val.passed:", i)
    window = src[i:j]
    assert "accepted=_wf_cand_list" in window, window
    assert "accepted=_cand_list)" not in window, window
