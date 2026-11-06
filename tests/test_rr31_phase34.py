"""REVIEW-REPORT-19 Round 31 — Phase 3+4 pins (guards/keys and the
census-truthfulness family): RR31-09, 10, 11, 12, 30, 31, 32, 33,
34, 35."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace as NS

from capybase.outcome_latch import OutcomeLatch

REPO = Path(__file__).resolve().parent.parent


# ---------------------------------------------------------------- 32

def test_rr31_32_endorsement_is_path_keyed_across_steps():
    """RR31-32 wiring (fails pre-fix): the endorsement records and
    the fork's decline check key on the PATH alone — the step-keyed
    record could never block a later step's fork while the spent
    question latch guaranteed no re-ask, so the fork side-swapped a
    decision the seat could never re-make."""
    src = (REPO / "src/capybase/orchestrator.py").read_text()
    assert src.count("_decided.add(path)") == 2, src.count(
        "_decided.add(path)")
    i = src.index("declined_intent_consult_decided")
    seg = src[i - 400:i]
    assert "if path in getattr(self" in seg


def test_rr31_32_later_step_fork_declines(tmp_path):
    """RR31-32 behavior (fails pre-fix): a step-N decided path
    re-conflicting at step N+1 with an armed fork — the fork
    declines on the session-scoped endorsement."""
    from tests.test_r33_f1 import _fork_orch, _result
    orch, repo, endorsed = _fork_orch(tmp_path, endorsed=True)
    orch.step = orch.step + 1        # the NEXT step, same path
    took = orch._try_stall_frame_fork(_result())
    assert took is False
    outs = [e.payload.get("outcome") for e in orch.journal.read_events()
            if e.event_type == "stall_coherence_decision"]
    assert "declined_intent_consult_decided" in outs, outs


# ---------------------------------------------------------------- 33

def test_rr31_33_human_review_taint_blocks_the_reopen_leg():
    """RR31-33 (fails pre-fix): the code_reopen leg ran before the
    terminal human_review route on a mixed outcome case — a full
    CEGIS re-entry on a case the latch condemns. The sibling leg's
    taint guard, cloned: reopen runs only when NO human_review
    taints the case."""
    from capybase.jury_enforce import (
        CodeReopenOutcome, HumanReviewOutcome)
    from capybase.orchestrator import Orchestrator
    from tests.test_jury_enforce import _JOrch

    orch = _JOrch(blocks=True)
    ran = []
    orch._resolve_comment_contract_conflicts = (
        lambda *a, **k: ran.append(a) or "MUTATED\n")
    reopen = CodeReopenOutcome(
        route="code_reopen", claim_id="C1", lineage_id="LC1",
        effective_verdict="unknown",
        reason="t", contract_text="must hold", anchor_symbol="f")
    hr = HumanReviewOutcome(
        route="human_review", claim_id="C2", lineage_id="LC2",
        effective_verdict="unknown", reason="t")
    out = Orchestrator._apply_jury_enforcement(
        orch, "src/f.py", "buf = 1\n", [], [], "python", "orig",
        [reopen, hr])
    assert out is None                       # the terminal route
    assert ran == []                         # the reopen never ran
    assert orch._jury_blocked_paths == {"src/f.py"}
    # control (green both sides): an UNTAINTED reopen still re-enters
    orch2 = _JOrch(blocks=True)
    ran2 = []
    orch2._resolve_comment_contract_conflicts = (
        lambda *a, **k: ran2.append(a) or "REPAIRED\n")
    Orchestrator._apply_jury_enforcement(
        orch2, "src/f.py", "buf = 1\n", [], [], "python", "orig",
        [reopen])
    assert ran2, "the untainted reopen still runs"


# ---------------------------------------------------------------- 09

def test_rr31_09_base_regroup_gates_on_fragment_counts():
    """RR31-09 (fails pre-fix): the base-regroup gate compared POINT
    counts while _fragment_at_points filters 0/EOF points AFTER — an
    EOF-minted point kept the gate green with one fewer fragment and
    _apply_keep truncated the tail base or raised IndexError. The
    gate now compares the post-filter FRAGMENT count (points+1, and
    at least n_subs for the keep-mask)."""
    from capybase.conflict_extractor import _fragment_at_points
    # the filter demonstrably drops a 0/EOF point
    assert len(_fragment_at_points("a\nb\nc", [0, 2])) == 2  # not 3
    src = (REPO / "src/capybase/conflict_extractor.py").read_text()
    i = src.index("_base_frags = _fragment_at_points(_base_txt, _base_pts)")
    seg = src[i:i + 1400]
    assert "len(_base_frags) == len(_base_pts) + 1" in seg
    # RR32-31 tightened the second leg to the EXACT keep-mask length
    # (the >= n_subs form missed len(keep) > n_subs after absorption
    # — the truncation half of the class survived)
    assert "len(_base_frags) == len(keep)" in seg
    assert "len(base_kept) != n_subs" in seg   # the post-hoc guard kept


# ---------------------------------------------------------------- 10

def test_rr31_10_none_read_grant_holds_the_counter():
    """RR31-10 wiring (fails pre-fix): only a REAL advance (a clean
    continue, head movement, or the known position moving) resets
    _stuck_continues — the None-read tolerance (the s27-67 glitch
    grant) HOLDS the counter; at frozen HEAD an alternating
    None/known read pair used to oscillate stuck 1,0,1,0 forever and
    the escalation never fired."""
    src = (REPO / "src/capybase/orchestrator.py").read_text()
    i = src.index("rebase --continue repeatedly failed")
    seg = src[i:i + 900]
    assert "elif cont.returncode == 0 or _pos_now is not None:" in seg
    assert "_stuck_continues = 0" in seg
    # the tolerated-glitch hold is explicit
    assert "HOLDS the counter" in seg


# ---------------------------------------------------------------- 11

def test_rr31_11_throttle_reason_counts_the_trailing_run():
    """RR31-11 wiring (fails pre-fix): the throttle reason counted
    EVERY occurrence of the last message in the untrimmed history
    ([A,B,A,A] read '3x' for a run of 2) — the walk-back-from-the-
    tail form now counts the observed run."""
    src = (REPO / "src/capybase/orchestrator.py").read_text()
    i = src.index("syntax-class draw throttle")
    seg = src[i - 500:i]
    assert "_thr_count = 1" in seg
    assert "_thr_lst.count(" not in seg       # the total-count form gone


# ---------------------------------------------------------------- 12

def test_rr31_12_skip_channels_are_cause_distinct():
    """RR31-12 (fails pre-fix): no-resolved-entry skips rode the
    blast-radius channel — the bundle rendered '0 lines > 40-line
    cap' for an entry that never existed. The skip tuple carries its
    CAUSE and the two classes render under their own headers."""
    from capybase.comment_reconciler import (
        COMMENT_ACTION_MAX_LINES, CommentAction, CommentPlan,
        apply_comment_plan, render_reconciliation_report)
    # the absent-entry skip names its own cause in the bundle
    plan = CommentPlan(actions=[
        CommentAction(lineage_id="LC9", operation="delete",
                      reason_code="STALE_NARRATION")])
    result, skipped = apply_comment_plan(
        "def f():\n    return 1\n", [], plan, "python")
    assert skipped and skipped[0][0] == "no_resolved_entry", skipped
    report = render_reconciliation_report(
        plan=plan, succeeded=True, attempts=1, skipped_actions=skipped)
    assert "no resolved ledger entry" in report
    assert "0 lines >" not in report
    # control (green both sides): the cap skip keeps its wording
    report2 = render_reconciliation_report(
        plan=plan, succeeded=True, attempts=1,
        skipped_actions=[("region_cap", "LC5", "delete",
                          COMMENT_ACTION_MAX_LINES + 100)])
    assert f"{COMMENT_ACTION_MAX_LINES}-line cap" in report2


# ---------------------------------------------------------------- 30

def test_rr31_30_funnel_projects_from_the_one_reader():
    """RR31-30 (fails pre-fix): the SA funnel hand-rolled a fourth
    tolerant journal reader catching only JSONDecodeError — a
    deeply-nested line raising RecursionError crashed it where the
    canonical iterator skips — and keyed the event on a bare
    literal. Projected from iter_journal_events now, keyed on the
    shared SA_SHADOW_EVENT constant."""
    import tempfile
    from capybase.semantic_enforcement import shadow_rows_from_roots
    with tempfile.TemporaryDirectory() as td:
        sess = Path(td) / "j"
        sess.mkdir()
        deep = "[" * 60000 + "]" * 60000   # the RecursionError class
        good = json.dumps({
            "event_type": "semantic_assurance_shadow",
            "session_id": "s1",
            "payload": {"subject": "step-1", "verdict_kind": "agree",
                        "measured_at": "2026-01-01T00:00:00+00:00"}})
        (sess / "journal.jsonl").write_text(
            deep + "\n" + good + "\n", encoding="utf-8")
        rows, unreadable = shadow_rows_from_roots([td])   # no crash
        assert unreadable == 2            # the hostile line + the
        # minimal-payload row both counted, never a crash
    src = (REPO / "src/capybase/semantic_enforcement.py").read_text()
    assert "iter_journal_events(journal)" in src
    assert src.count('"semantic_assurance_shadow"') == 0   # no literal


# ---------------------------------------------------------------- 31

def test_rr31_31_interior_spacing_joins_one_independent_site():
    """RR31-31 (fails pre-fix): the stored family identity stripped
    OUTER spacing only — foo(a,b) and foo(a, b) counted as two
    independent sites, inflating the independence denominator the
    tiering reads; the multi-line miner already normalized. The
    stored identity joins per-argument, comma-normalized."""
    from capybase.sibling_evidence import mine_call_families
    # the victim class is INTERIOR spacing (the outer strip already
    # joined " x "): "x , y" vs "x, y" split the identity pre-fix
    before = ("def a():\n    old_call(x, y)\n\n"
              "def b():\n    old_call(x , y)\n\n"
              "def c():\n    old_call(x, y)\n")
    after = ("def a():\n    new_call(x, y, cfg)\n\n"
             "def b():\n    new_call(x , y, cfg)\n\n"
             "def c():\n    new_call(x, y, cfg)\n")
    fams = mine_call_families("m.py", before, after, min_repeats=3)
    assert fams, "the family mines"
    assert fams[0].independent == 1, [f.arguments for f in fams[0].sites]
    # control (green both sides): genuinely distinct arguments
    # still count (the m14 V-shape)
    before2 = ("def a():\n    old_call(x)\n\n"
               "def b():\n    old_call(y)\n\n"
               "def c():\n    old_call(z)\n")
    after2 = ("def a():\n    new_call(x, cfg)\n\n"
              "def b():\n    new_call(y, cfg)\n\n"
              "def c():\n    new_call(z, cfg)\n")
    fams2 = mine_call_families("m.py", before2, after2, min_repeats=3)
    assert fams2 and fams2[0].independent == 3, \
        [f.arguments for f in fams2[0].sites]


# ---------------------------------------------------------------- 34

def test_rr31_34_unparseable_key_unresolves_attribution():
    """RR31-34 (fails pre-fix): attribution DROPPED unparseable claim
    keys and certified the decision over the surviving subset, while
    replay broke-and-reported the whole decision unresolved — one
    parsing law now (parse_claim_keys): any bad key makes the
    decision UNRESOLVED at every site of the trio."""
    from unittest.mock import Mock
    from capybase.evidence_attribution import _derive
    from capybase.evidence_fabric import Fabric

    class EchoPolicy:
        name = "echo"
        version = "1"

        def decide_keys(self, fab, keys, *, current=None):
            from capybase.evidence_fabric import Decision
            return Decision(
                result="ok:" + "|".join(k[0] for k in keys),
                policy_name=self.name, policy_version=self.version,
                input_claims=tuple(keys), evidence_ids=(),
                rule_path="r")

    dec = Mock(policy_name="echo",
               input_claims=("validates|plan:1|patch:2",
                             "not-a-claim-key"),
               result="ok:validates", rule_path="r")
    derived = _derive(Fabric(), [dec], {"echo": EchoPolicy})
    assert derived[0]["result"] is None, derived[0]   # unresolved
    # control (green both sides): the all-parseable decision still
    # certifies
    dec2 = Mock(policy_name="echo",
                input_claims=("validates|plan:1|patch:2",),
                result="ok:validates", rule_path="r")
    derived2 = _derive(Fabric(), [dec2], {"echo": EchoPolicy})
    assert derived2[0]["result"] == ("ok:validates", "r")


# ---------------------------------------------------------------- 35

def test_rr31_35_add_add_asked_path_declines_the_intent_seat():
    """RR31-35 (fails pre-fix): the add/add take and the intent
    consult chained on one write seat with the disjointness claimed
    in documentation only — the due-law declines now when the add/add
    seat already asked the path's side question, and the decline is
    journaled."""
    from capybase.composition_guard import intent_contradiction_consult
    orch = NS(
        config=NS(features=NS(intent_contradiction_consult=True),
                  model=NS(model="m")),
        _step_file_era={"f.py": {"vote": "current",
                                 "cur_churn": 100.0,
                                 "rep_churn": 900.0}},
        # RR32-28: the decline keys on the DECIDED latch (TRIED is
        # written before the ask — an add/add abstain or wire error
        # permanently blocked the still-due consult under the old
        # keying)
        _intent_consult_decided={"f.py"},
        # MOVED-LAW PIN (RF-702): OutcomeLatch now
        _intent_consult_tried=OutcomeLatch(),
        _step_file_sides={})
    unit = NS(original_worktree_text="l\n" * 50)
    accepted = [(unit, NS(model_name="other", provenance="x"))]
    # the due facts need the era shape; patch the due fn to force due
    import capybase.composition_guard as cg
    real_due = cg.intent_contradiction_due
    cg.intent_contradiction_due = (
        lambda *a, **k: {"high_side": "replayed",
                         "low_side": "current"})
    try:
        out = intent_contradiction_consult(orch, "f.py", accepted, "b")
    finally:
        cg.intent_contradiction_due = real_due
    assert out is not None and out[0] is None      # no buffer change
    assert out[1] == "intent_consult_declined"
    assert out[2]["reason"] == "consult_decided_for_path"
    # control (green both sides): an un-asked path proceeds PAST the
    # disjointness gate — the question latch spends (the question
    # itself fails on the seat-less fake; the latch is the observable)
    orch2 = NS(
        config=orch.config,
        _step_file_era=orch._step_file_era,
        _add_add_consult_tried={"f.py"},   # RR32-28: a TRIED-but-
        _intent_consult_decided=set(),     # abstained add/add no
        # MOVED-LAW PIN (RF-702): OutcomeLatch now
        _intent_consult_tried=OutcomeLatch(),       # longer blocks the ask
        _step_file_sides={})
    cg.intent_contradiction_due = (
        lambda *a, **k: {"high_side": "replayed", "low_side": "current",
                         "base_lines": 50, "union_share": 0.1,
                         "high_churn": 900.0, "low_churn": 100.0,
                         "vote": "current"})
    try:
        intent_contradiction_consult(orch2, "f.py", accepted, "b")
    except Exception:
        pass          # the fake has no decisions seat
    finally:
        cg.intent_contradiction_due = real_due
    assert "f.py" in orch2._intent_consult_tried
