"""R72-IC1 — the union bar's THIRD landing: the side-collapse accept
arm (TRIAL-R72's registration, completed).

_check_side_collapse escalates when the adjudicator says "keep" (the
dropped rewrite matters — prusaslicer-0091 escalated this way); the
ACCEPT arm (superseded verdicts, unanswered adjudications) used to
continue staging in silence. Under CAPYBASE_TAKEOVER_UNION_BAR, a
union-poor accepted collapse now flags the step — the write stands,
the honesty rides the same event the other two landings use.
"""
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


def _orch(armed: bool, events: list):
    o = Orchestrator.__new__(Orchestrator)
    o.config = NS(features=NS(takeover_union_bar=armed))
    o.journal = NS(emit=lambda name, payload, **kw: events.append(
        (name, payload)))
    o.step = 1
    o.git = NS(repo="stub-repo")   # _true_stage_sides is monkeypatched,
    o.paths = None                 # but self.git must exist to reach it
    o._adjudicate_subsumption = lambda *a, **k: None   # the accept arm
    return o


def test_r72_ic1_union_poor_accepted_collapse_flags(monkeypatch):
    """The accept arm (adjudication unanswered) under the flag: the
    collapse is ACCEPTED (returns False — the write stands) but the
    step flags with the bar's event."""
    events: list = []
    monkeypatch.setattr(
        orch_mod, "_true_stage_sides",
        lambda git, path: ({"current": "C", "replayed": "R"}, "BASE"))
    monkeypatch.setattr(
        orch_mod, "_detect_side_collapse",
        lambda base, cur, rep, buf: {"collapsed_to": "current",
                                     "current_churn": 10,
                                     "replayed_churn": 30})
    res = NS(escalated=False, reason="")
    orch = _orch(True, events)
    # _check_side_collapse references write_review_bundle only on the
    # keep path; the accept arm must not need it
    ret = _run_into(orch, res)
    assert ret is False                    # the accept stands
    assert res.escalated is True           # but the step flags
    assert any(n == "takeover_union_bar" for n, _ in events)


def _run_into(orch, res):
    units = [NS(unit_id="u", original_worktree_text=ORIGINAL)]
    return orch._check_side_collapse(
        "p.cpp", "cpp", units, CURRENT_TAKE, res,
        accepted=[(units[0], NS(provenance="plain_llm",
                                 model_name="m"))])


def test_r72_ic1_flag_off_accept_stays_silent(monkeypatch):
    """RR51-13: graduated fb081396 (the zero-flags law) — default ON; the env kill switch off-hands it. The accepted collapse continues staging exactly as
    before — no escalation, no event."""
    events: list = []
    monkeypatch.setattr(
        orch_mod, "_true_stage_sides",
        lambda git, path: ({"current": "C", "replayed": "R"}, "BASE"))
    monkeypatch.setattr(
        orch_mod, "_detect_side_collapse",
        lambda base, cur, rep, buf: {"collapsed_to": "current",
                                     "current_churn": 10,
                                     "replayed_churn": 30})
    res = NS(escalated=False, reason="")
    orch = _orch(False, events)
    assert _run_into(orch, res) is False
    assert res.escalated is False
    # the probe journals (standing observability) — but no BAR event
    assert not any(n == "takeover_union_bar" for n, _ in events)


def test_r72_ic1_superseded_verdict_accept_also_flags(monkeypatch):
    """RR58-38's coverage half: the accept condition's OTHER entry —
    a SUPERSEDED verdict at confidence >= the floor (not just the
    unanswered adjudication) — accepts the collapse AND flags it
    under the bar (the same contract, the other silent-accept door)."""
    monkeypatch.setattr(
        orch_mod, "_true_stage_sides",
        lambda git, path: ({"current": "C", "replayed": "R"}, "BASE"))
    monkeypatch.setattr(
        orch_mod, "_detect_side_collapse",
        lambda base, cur, rep, buf: {"collapsed_to": "current",
                                     "current_churn": 10,
                                     "replayed_churn": 30})
    events: list = []
    orch = _orch(True, events)
    orch._adjudicate_subsumption = lambda *a, **k: {
        "verdict": "superseded", "confidence": 0.9}
    res = NS(escalated=False, reason="")
    ret = _run_into(orch, res)
    assert ret is False                    # the superseded accept stands
    assert res.escalated is True           # but the step flags
    assert any(n == "takeover_union_bar" for n, _p in events)
