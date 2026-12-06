"""REVIEW-REPORT-21 Round 33 — Phase 3 group D pins (the
speculative/series subsystem): RR33-24 (the landed-event re-journal),
25 (dryrun's double append), 26 (alias-blind mention guards),
27 (the vanished-file lineage hit), 28 (the flat cost unit and the
failure that never ran)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace as NS

REPO = Path(__file__).resolve().parent.parent


def test_rr33_24_a_teardown_raise_never_re_journals(tmp_path, monkeypatch):
    """RR33-24 (fails pre-fix): the closing event LANDS, the
    teardown raises, and closed flips only at the end — the caller's
    belt re-close passed the guard (closed still False) and
    re-journalled the same charges: counterevidence_found + later
    discarded for one ref, charge_summary double-counting. The flag
    flips the moment the append lands."""
    import capybase.speculative_branch as sb
    from capybase.speculative_branch import (
        SpeculativeBranch, close_speculative_branch)

    class _J:
        def __init__(self):
            self.events: list = []

        def append(self, kind, *, branch_ref, detail, resources):
            self.events.append(kind)

    (tmp_path / "wt").mkdir()
    b = SpeculativeBranch(ref="refs/x", origin_oid="a",
                          worktree=str(tmp_path / "wt"))
    b.charge(2.0)
    j = _J()

    def _raising_git(repo, *args):
        raise OSError("teardown boom")

    monkeypatch.setattr(sb, "_git", _raising_git)
    # MOVED LAW (RR42-06): a teardown git raise is now REPORTED, never
    # raised (the close docstring's own contract — the escaping raise
    # used to skip the rmtree belt, the prune and the ref deletion);
    # RR33-24's law is carried intact: closed True over the landed
    # event, exactly one charge, the belt retry refused.
    rep = close_speculative_branch(tmp_path, j, b)
    assert rep["ref_deleted"] is False   # the raising leg is reported
    assert not (tmp_path / "wt").exists()  # the belt still ran
    assert b.closed is True              # pre-fix: False over a LANDED event
    assert j.events == ["discarded"]     # exactly one charge
    # the belt retry hits the guard — no re-journal
    try:
        close_speculative_branch(tmp_path, j, b)
        assert False, "the double-close guard did not fire"
    except ValueError:
        pass
    assert j.events == ["discarded"]     # pre-fix: re-journalled


def test_rr33_25_dryrun_dedups_the_stepresult_reason():
    """RR33-25 (wiring; fails pre-fix): the StepResult leg appended
    result.reason unconditionally while the sibling dedups — the
    orchestrator emits BOTH the journal event and the StepResult
    with the same string, so report.errors held the escalation
    reason twice."""
    src = (REPO / "src/capybase/dryrun.py").read_text()
    i = src.index("if result.escalated and result.reason:")
    seg = src[i:i + 500]
    assert "if result.reason not in report.errors:" in seg
    assert "report.errors.append(result.reason)" in seg


def test_rr33_26_the_mention_guards_know_the_alias():
    """RR33-26 (wiring; fails pre-fix): the two mention-scan
    exclusion guards compared bare path equality — after a
    downstream rename the renamed file's own body minted 'mention'
    touches on its own regions (the RR17-19 false-dependency shape).
    Both guards now skip the alias-mapped file too."""
    src = (REPO / "src/capybase/series_plan.py").read_text()
    n = src.count("f_obl in current_to_orig.get(")
    assert n == 2, n


def test_rr33_27_a_vanished_file_fits_nothing(tmp_path):
    """RR33-27 (fails pre-fix): the consult's fit gate used the
    RR16-43-diseased split("\\n") — a vanished file fit [""] and a
    tag-less foreign record with a matching original span counted
    hits += 1: lineage-avoidance credit for a correspondence whose
    file no longer exists. The convention's own _lines helper: a
    missing file fits nothing; no digest, no hit."""
    import json
    from capybase.orchestrator import Orchestrator

    store = tmp_path / "lineage.jsonl"
    rec = {"series_id": "s", "version": 1,
           "original": {"repo": "", "path": "old.py", "span": [1, 1]},
           "current": {"repo": "", "path": "GONE.py", "span": [1, 1]},
           "evidence": []}
    store.write_text(json.dumps(rec) + "\n")
    orch = object.__new__(Orchestrator)
    orch._series_store_path = lambda: store
    orch.step = 1
    emitted: list = []
    orch._shadow_emit = (
        lambda ev, payload, step: emitted.append((ev, payload)))
    view = {"stopped": "c1", "target_texts": {},
            "obligations": [NS(path="old.py", source_span=(1, 1))]}
    Orchestrator._consult_series_lineage(orch, view)
    ev, payload = emitted[0]
    assert ev == "series_lineage_used"
    assert payload["hits"] == 0        # pre-fix: 1 (the vanished file
    assert payload["stale"] == 1       # fit [""] and hit)


def test_rr33_28_a_novelty_refusal_is_not_a_failure(tmp_path):
    """RR33-28 (fails pre-fix): the cost counter added a flat 1.0
    per branch (branch COUNT, not cost — a fake unit for work that
    never ran is the symmetric lie of a fake zero for work that
    did) and a NO_DISTINCT_ALTERNATIVE result (the novelty gate
    refused BEFORE any replay) incremented
    speculative_branches_failed_before_original_point — a counter
    asserting a failure that never ran."""
    from capybase.attribution import CHANGED
    from tests.test_series_backtracking_m13 import _rec, _series
    from capybase.series_backtracking import run_backtracking_session
    from capybase.speculative import SpeculativeOutcome

    plan, shas = _series(tmp_path, prefix="rr33-28-")
    records = [_rec(plan, shas, "C1", "C5", CHANGED)]
    rep = run_backtracking_session(
        plan, 5, "RESOLUTION_EXHAUSTED", True, records,
        alternatives_for=lambda sha: [("alt-B", "tree-B", 0.9)],
        branch_runner=lambda *a: SpeculativeOutcome(
            outcome="no_distinct_alternative"))
    m = rep.metrics
    assert m.backtracks_attempted == 1     # the runner DID run
    assert m.speculative_branches_failed_before_original_point == 0
    assert m.total_speculative_cost == 0.0
    # the cost is the branch's own work: a runner that replayed
    # three commits charges three units, not one
    rep3 = run_backtracking_session(
        plan, 5, "RESOLUTION_EXHAUSTED", True, records,
        alternatives_for=lambda sha: [("alt-C", "tree-C", 0.9)],
        branch_runner=lambda *a: SpeculativeOutcome(
            outcome="dead_end", steps=[1, 2, 3]))
    assert rep3.metrics.total_speculative_cost == 3.0
