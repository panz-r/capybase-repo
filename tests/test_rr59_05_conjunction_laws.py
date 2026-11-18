"""RR59-05 — the conjunction laws (Phase C): the zero-flags law's
dual, now pinned. "A mechanism that doesn't know when to be on is
not acceptable" has one: TWO mechanisms that are both on must know
which wins — and until this file, the precedence existed only as
accidental code order (the graduation's six fixtures resolved
collisions by DISABLING mechanisms, never by pinning the winner).

THE STATED PRECEDENCE (each pair pinned through its real seats):

1. THE ESCALATION LADDER (the inner nesting, S31T7-F1's own words:
   "FIRST at this site, signal-driven, the specific diagnosis,
   before the regen"): context-fault repair → regeneration →
   zero-resolution-clean → escalate. The context round consumes the
   shape when it can repair; regeneration sees only what the
   context round declined; the escalation is the remainder.

2. THE GENERATED-FILE COLLIDER (the report's named fixture — both
   graduated flags ON): the file-level churn arm owns the buffer
   (the churn-winner side file is the take); the regeneration rung
   sees only the escalation path (its decline journals AFTER the
   take). The fixture's isolated fallback arm stays pinned beside
   the conjunction, not instead of it.

3. THE WRITE-SEAT CONSULTS (R35-F1's disjoint-space rule, stated in
   code since the graduation era, pinned here jointly): the seat
   asks add_add FIRST (empty-base files are its space), the intent
   contradiction consult second — and the two predicates OVERLAP on
   the empty-base dominant-churn shape (the order is load-bearing,
   not decorative); a TAKEN add_add latches the consult-decision
   record (RR30-28) so the stall-frame fork can never overwrite it.

4. COMPOSITION vs THE UNION BAR: the composition fallback ACTS
   (rewrites the buffer at the write); the union bar OBSERVES (its
   flag measures the LANDED buffer at the landing). Never the
   reverse: the bar measures the composition's product, not the
   lossy buffer the composition replaced.
"""
import sys
import unittest.mock as mock
from pathlib import Path
from types import SimpleNamespace as NS

sys.path.insert(0, ".")

import capybase.decisions as decisions_mod
import capybase.orchestrator as orch_mod
from capybase.composition_guard import (
    _model_made, add_add_consult, add_add_due, composition_fallback,
    intent_contradiction_due)
from capybase.conflict_model import (
    CandidateResolution, ConflictSide, ConflictUnit)
from capybase.orchestrator import (
    Orchestrator, _takeover_union_bar_flag)
from capybase.resolution_engine import ResolutionEngine

from tests.test_generated_file_side import _file_level_repo, _orch

_BLK = ("ZEND_BEGIN_ARG_INFO_EX(arginfo_x, 0, 0, 1)\n"
        "ZEND_ARG_INFO(0, a)\nZEND_END_ARG_INFO()\n")
_SIDES = ({"current": "/* newer regen */\n" + _BLK
           + "ZEND_ARG_INFO(0, extra)\n",
           "replayed": "/* older regen */\n" + _BLK},
          "/* base */\n" + _BLK)


def _unit_and_result():
    unit = ConflictUnit(
        session_id="s", step_index=0, path="gen.h", language="c",
        unit_id="gen.h:0", base=ConflictSide(label="BASE", text="x"),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text="y"),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text="z"),
        original_worktree_text="y\nz\n", marker_span=(0, 1))

    class _R:
        escalated = False
        units_by_path = {"gen.h": [unit]}
        skipped = []
        outcomes = []
        step_index = 0
    return unit, _R


def _run_step(orch):
    unit, result = _unit_and_result()
    with mock.patch.object(
            orch_mod, "_true_stage_sides", return_value=_SIDES), \
         mock.patch.object(orch, "_gather_step", return_value=result):
        orch._resolve_step()
    return result


def test_rr59_05_the_generated_file_collider_both_flags_on(tmp_path):
    """PAIR 2 (the report's named collider): with BOTH graduated
    flags ON — the defaults, the configuration every trial since R77
    runs — the file-level churn arm owns the shape: the churn-winner
    side file is TAKEN (journaled), the regeneration rung sees only
    the escalation path (its decline journals AFTER the take), and
    the escalation never fires. The isolated fallback arm
    (test_file_level_arm_...) stays green beside this — the
    conjunction holds the law, not two disabled flags."""
    repo = _file_level_repo(tmp_path)
    orch = _orch(repo)
    baseline = len(orch.journal.read_events())
    _run_step(orch)
    step_events = orch.journal.read_events()[baseline:]
    names = [e.event_type for e in step_events]
    assert "generated_file_take" in names
    take_ix = names.index("generated_file_take")
    if "artifact_regeneration" in names:
        # the rung ran on the escalation path — AFTER the take
        assert names.index("artifact_regeneration") > take_ix
    # the take is the churn winner
    take = [e for e in step_events
            if e.event_type == "generated_file_take"][-1]
    assert take.payload["side"] == "current"
    assert "<<<<<<<" not in (repo / "gen.h").read_text()


def test_rr59_05_the_ladder_context_fault_consumes_before_regen(tmp_path):
    """PAIR 1 (the inner ladder's nesting): when the context-fault
    round CAN repair (its revalidate-passing return), regeneration
    never runs — the context round consumed the shape FIRST (the
    S31T7-F1 order); when it declines, the regeneration rung is the
    next arm (its success event fires). The stub answers True only
    for the INNER call (the one that carries the revalidate kwarg —
    the outer stall ladder's call shape is bare)."""
    repo = _file_level_repo(tmp_path)
    orch = _orch(repo)

    def _cfr(result, revalidate=None):
        return revalidate is not None      # only the inner call repairs
    with mock.patch.object(orch, "_try_context_fault_round", _cfr):
        _run_step(orch)
    names = [e.event_type for e in orch.journal.read_events()]
    assert "generated_file_take" in names
    assert "artifact_regeneration" not in names, \
        "the context round's repair consumes the shape before regen"

    # the declined arm: the context round fails, regeneration runs
    second = tmp_path / "second"
    second.mkdir()
    repo2 = _file_level_repo(second)
    orch2 = _orch(repo2)
    baseline2 = len(orch2.journal.read_events())

    def _cfr_no(result, revalidate=None):
        return False

    def _regen(path, _paths):
        # the real rung journals its own outcome — the stub honors
        # the producer's contract so the conjunction is observable
        orch2.journal.emit(
            "artifact_regeneration",
            {"path": path, "outcome": "succeeded"},
            step_index=orch2.step, path=path)
        (repo2 / "gen.h").write_text("/* regen product */\n")
        return True
    with mock.patch.object(orch2, "_try_context_fault_round", _cfr_no), \
         mock.patch.object(orch2, "_try_artifact_regeneration", _regen):
        _run_step(orch2)
    step2 = orch2.journal.read_events()[baseline2:]
    names2 = [e.event_type for e in step2]
    assert "artifact_regeneration" in names2
    ev = [e for e in step2
          if e.event_type == "artifact_regeneration"][-1]
    assert ev.payload["path"] == "gen.h"


# ---- the write-seat consults (pair 3) ----

SCAFFOLD = "pre();\nshared_setup();\npost();\n"
CUR_HUNK = "".join(f"cur_line_{i}();\n" for i in range(6))
REP_HUNK = "".join(f"rep_line_{i}();\n" for i in range(6))
MARKER = ("pre();\nshared_setup();\n<<<<<<< H\n" + CUR_HUNK
          + "=======\n" + REP_HUNK + ">>>>>>> b\npost();\n")
# union-poor ON THE HUNK UNION (keeps one current hunk line), while
# the scaffold outside the hunk is preserved (the floor stays quiet)
POOR_TAKE = "pre();\nshared_setup();\ncur_line_0();\npost();\n"


def _consult_orch(repo: Path) -> Orchestrator:
    o = _orch(repo)
    o._step_file_sides = {
        "m.c": {"current": SCAFFOLD + CUR_HUNK,
                "replayed": SCAFFOLD + REP_HUNK,
                "base": ""}}                 # add/add: no base stage
    o._step_file_era = {"m.c": {"vote": "replayed",
                                "cur_churn": 993.0, "rep_churn": 183.0}}
    return o


def _accepted():
    unit = ConflictUnit(
        session_id="s", step_index=0, path="m.c", language="c",
        unit_id="m.c:0", base=ConflictSide(label="BASE", text=""),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE",
                             text=CUR_HUNK),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE",
                              text=REP_HUNK),
        original_worktree_text=MARKER, marker_span=(2, 11))
    cand = CandidateResolution(
        candidate_id="m.c:0:llm", unit_id="m.c:0", model_name="other",
        resolved_text=POOR_TAKE, prompt_version="t",
        provenance="deterministic")
    return [(unit, cand)]


def test_rr59_05_the_consult_predicates_overlap_order_is_load_bearing():
    """The disjointness is the DESIGN CLAIM, not a predicate fact: on
    the empty-base dominant-churn shape BOTH due-laws return facts —
    add_add (the empty base) and intent-contradiction (the dominant
    rewrite vs the marker file, union-poor take, era vote on the low
    side). The seat's order (add_add first) is what arbitrates."""
    sides = {"current": SCAFFOLD + CUR_HUNK,
             "replayed": SCAFFOLD + REP_HUNK, "base": ""}
    assert add_add_due(sides) is not None
    assert intent_contradiction_due(
        _accepted(), POOR_TAKE,
        {"vote": "replayed", "cur_churn": 993.0, "rep_churn": 183.0},
        "m") is not None


def test_rr59_05_the_write_seat_asks_add_add_first_and_latches(
        tmp_path, monkeypatch):
    """PAIR 3 through the REAL write seat: on the overlap shape the
    add/add question is asked FIRST (the empty base is its space);
    a confident take rewrites the buffer (the wholesale side lands on
    disk) and latches the consult-decision record — the stall-frame
    fork can never overwrite an enacted add/add (RR30-28's law at
    the conjunction seat)."""
    repo = _file_level_repo(tmp_path)
    (repo / "m.c").write_text(POOR_TAKE)
    orch = _consult_orch(repo)
    asked: list = []

    def _fake_ask(client, question, *, unit_key=None):
        asked.append(question.key)
        if question.key == "add_add_wholesale_take":
            return NS(ok=True, answer=NS(
                choice="take_current_file",
                probabilities={"take_current_file": 0.9,
                               "take_replayed_file": 0.1}))
        return NS(ok=True, answer=NS(
            choice="NONE_OF_THE_ABOVE", probabilities=None))

    monkeypatch.setattr(decisions_mod, "ask_question", _fake_ask)
    monkeypatch.setattr(decisions_mod, "build_client",
                        lambda cfg: NS())
    result = NS(escalated=False, units_by_path={}, reason="")
    orch._write_and_stage("m.c", POOR_TAKE, result,
                          accepted=_accepted())
    assert asked, "the seat consulted"
    assert asked[0] == "add_add_wholesale_take"
    if "intent_contradiction_wholesale_rewrite" in asked:
        assert asked.index("intent_contradiction_wholesale_rewrite") \
            > asked.index("add_add_wholesale_take")
    names = [e.event_type for e in orch.journal.read_events()]
    assert "add_add_file_taken" in names
    # the wholesale side landed on disk (the take is the buffer)
    assert "cur_line_5" in (repo / "m.c").read_text()
    # the enacted decision latched (the fork-collision law)
    assert "m.c" in getattr(orch, "_intent_consult_decided", set())


def test_rr59_05_composition_acts_the_bar_observes(tmp_path):
    """PAIR 4 through both real helpers in the flow's order: the
    composition fallback REWRITES a both-lossy buffer (its wholesale
    era-voted side); the union bar then measures the LANDED buffer —
    the composition's product (union-rich: no flag) — never the
    lossy buffer it replaced (union-poor: would flag). The bar
    observes landings; it never re-judges the composition's choice."""
    # the both-lossy shape: the buffer drops every hunk line of both
    # sides, the era vote names a side
    lossy = "pre();\nshared_setup();\npost();\n"
    unit = ConflictUnit(
        session_id="s", step_index=0, path="m.c", language="c",
        unit_id="m.c:0", base=ConflictSide(label="BASE", text=""),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE",
                             text=CUR_HUNK),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE",
                              text=REP_HUNK),
        original_worktree_text=MARKER, marker_span=(2, 11))
    take_cand = CandidateResolution(
        candidate_id="m.c:0:c", unit_id="m.c:0", model_name="structural",
        resolved_text=SCAFFOLD + CUR_HUNK, prompt_version="t",
        provenance="deterministic")
    rep_cand = CandidateResolution(
        candidate_id="m.c:0:r", unit_id="m.c:0", model_name="structural",
        resolved_text=SCAFFOLD + REP_HUNK, prompt_version="t",
        provenance="deterministic")
    # composition_fallback's structural leg + the era vote: the
    # wholesale REPLAYED construction is the designed chooser's take
    _fb = composition_fallback(
        lossy, [(unit, rep_cand)],
        {"vote": "replayed"}, model_id="m")
    assert _fb is not None and _fb[0] is not None, \
        "the composition rewrites the both-lossy buffer"

    events: list = []
    orch = NS(
        config=NS(features=NS(takeover_union_bar=True)),
        journal=NS(emit=lambda name, payload, **kw: events.append(
            (name, payload))),
        step=1)
    # the bar on the COMPOSITION'S product: union-rich — no flag
    res_landed = NS(escalated=False, reason="")
    _takeover_union_bar_flag(
        orch, "m.c", "replayed", MARKER, _fb[0], res_landed)
    assert res_landed.escalated is False
    # the bar on the PRE-composition lossy buffer: union-poor — flags
    res_lossy = NS(escalated=False, reason="")
    _takeover_union_bar_flag(
        orch, "m.c", "replayed", MARKER, lossy, res_lossy)
    assert res_lossy.escalated is True
    assert any(n == "takeover_union_bar" for n, _p in events)
