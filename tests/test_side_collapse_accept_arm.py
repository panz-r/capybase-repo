"""The side-collapse accept arm.

``_check_side_collapse`` escalates when the adjudicator says "keep"
(the dropped rewrite matters — one recorded case escalated this way).
The accept arm — an adjudication that answered nothing, or a
superseded verdict at or above the confidence floor — continues: the
write stands and the step is not escalated. A config feature was once
read here (the takeover union bar) and flagged a union-poor collapse
for review; it is removed, and the arm consults no config.
"""
import inspect
from types import SimpleNamespace as NS

import capybase.orchestrator as orch_mod
from capybase.orchestrator import Orchestrator

ORIGINAL = (
    "pre();\n"
    "<<<<<<< H\n"
    "cur_one();\n"
    "cur_two();\n"
    "=======\n"
    "rep_one();\n"
    "rep_two();\n"
    "rep_three();\n"
    "rep_four();\n"
    "rep_five();\n"
    "rep_six();\n"
    ">>>>>>> b\n"
    "post();\n"
)
CURRENT_TAKE = "pre();\ncur_one();\ncur_two();\npost();\n"   # 25% union


def _orch(adjudication):
    o = Orchestrator.__new__(Orchestrator)
    o.journal = NS(emit=lambda name, payload, **kw: None)
    o.step = 1
    o.git = NS(repo="stub-repo")   # _true_stage_sides is monkeypatched,
    o.paths = None                 # but self.git must exist to reach it
    o._adjudicate_subsumption = lambda *a, **k: adjudication
    return o


def _run_into(orch, res):
    units = [NS(unit_id="u", original_worktree_text=ORIGINAL)]
    return orch._check_side_collapse(
        "p.cpp", "cpp", units, CURRENT_TAKE, res,
        accepted=[(units[0], NS(provenance="plain_llm",
                                 model_name="m"))])


def _collapse(monkeypatch):
    monkeypatch.setattr(
        orch_mod, "_true_stage_sides",
        lambda git, path: ({"current": "C", "replayed": "R"}, "BASE"))
    monkeypatch.setattr(
        orch_mod, "_detect_side_collapse",
        lambda base, cur, rep, buf: {"collapsed_to": "current",
                                     "current_churn": 10,
                                     "replayed_churn": 30})


def test_an_adjudication_that_answered_nothing_accepts_the_collapse(monkeypatch):
    """The collapse is accepted: False returns, the write stands and the
    step is not escalated. The keep path alone names a review bundle;
    the accept arm must not need one."""
    _collapse(monkeypatch)
    res = NS(escalated=False, reason="")
    assert _run_into(_orch(None), res) is False
    assert res.escalated is False and res.reason == ""


def test_a_superseded_verdict_at_the_floor_accepts_and_below_it_keeps(monkeypatch):
    """The accept condition's other entry: a superseded verdict at or
    above the confidence floor accepts as an unanswered adjudication
    does. Below the floor the verdict is too weak to trust: the dropped
    rewrite is kept for review and the step escalates."""
    _collapse(monkeypatch)
    res = NS(escalated=False, reason="")
    assert _run_into(_orch({"verdict": "superseded", "confidence": 0.9}),
                     res) is False
    assert res.escalated is False

    monkeypatch.setattr(orch_mod, "write_review_bundle", lambda *a, **k: None)
    kept = NS(escalated=False, reason="", step_index=1)
    weak = _orch({"verdict": "superseded", "confidence": 0.1})
    weak._recent_advisories = lambda: []
    assert _run_into(weak, kept) is True
    assert kept.escalated is True and "replayed side's rewrite" in kept.reason


def test_no_landing_reads_the_union_bar():
    """The bar is gone with its helper: no seat of the orchestrator
    escalates a step on the share of the conflict union a takeover
    keeps, and its config field is named nowhere in the orchestrator:
    the two mechanisms that shared its flag in the portfolio loop run
    on their own."""
    src = inspect.getsource(orch_mod)
    assert "_takeover_union_bar_flag" not in src
    assert "takeover union bar" not in src
    assert "takeover_union_bar" not in src


def test_the_record_of_unbuildable_sides_is_gone_with_its_reader():
    """The ladder recorded which side could not build, for the union
    bar to word its escalation by. The bar is removed; nothing read the
    record after it, and the journal's own event at each seat names the
    side and the file already."""
    src = inspect.getsource(orch_mod)
    assert "_f1_unbuildable_sides" not in src
