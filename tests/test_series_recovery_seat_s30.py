"""S30-81: THE RECOVERY LOOP'S READ-ONLY STAGES at the escalation
tail — the series discovery over the C-0A substrate (the refs + the
stopped state), the M13-11 eligibility gate + attribution over the
session's retained choice points, and the M13-13 origin selection.
Every decline NAMED and journaled; NOTHING ACTS; never blocks;
considered once per session; flag-gated via config.FUTURE.

THE TWO IDENTITIES (S30-81's finding, UPGRADED at S30-82): the
retention seats now key points by the pick's SERIES sha
(REBASE_HEAD — the plan and the attribution are COMMIT-keyed, so
the points are too), with the path identity as the fail-closed
fallback. The interaction signal reads the PLAN's file extraction
(a point's commit touching a still-unmerged path). The
full-read-only-posture pin keeps the path-keyed point as the
FALLBACK demonstration; the live-identity pin shows the payoff
(same-item PLAUSIBLE, the earlier item as the origin)."""

from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

from capybase.config import Config
from capybase.orchestrator import Orchestrator, StepResult


def _git(repo, *a):
    return subprocess.run(["git", "-C", str(repo), *a], check=True,
                          capture_output=True, text=True)


def _series_repo(tmp_path):
    """A series-shaped STOPPED rebase: upstream edits line 1; t1
    edits line 3 (disjoint — replays cleanly); t2 edits line 1
    (conflicts — the stop). The plan then carries a DEPENDENT edge
    t2 -> t1 over the shared file."""
    repo = Path(tempfile.mkdtemp(prefix="s30-81-",
                                 dir=str(tmp_path))) / "r"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")

    def commit(text, msg):
        (repo / "a.py").write_text(text)
        _git(repo, "add", "-A")
        _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
             "commit", "-qm", msg)
    commit("l1\nl2\nl3\nl4\n", "base")
    _git(repo, "checkout", "-q", "-b", "upstream")
    commit("L1\nl2\nl3\nl4\n", "u1")
    _git(repo, "checkout", "-q", "main")
    _git(repo, "checkout", "-q", "-b", "topic")
    commit("l1\nl2\nl3X\nl4\n", "t1")
    commit("l1Y\nl2\nl3\nl4\n", "t2")
    r = subprocess.run(
        ["git", "-C", str(repo), "rebase", "upstream"],
        capture_output=True, text=True)
    assert r.returncode != 0            # stopped at t2's conflict
    t1 = _git(repo, "rev-parse", "topic^").stdout.strip()
    return repo, t1


def _flattened_repo(tmp_path):
    """The C-0A1 shape: the synthetic refs, no series."""
    repo = Path(tempfile.mkdtemp(prefix="s30-81-flat-",
                                 dir=str(tmp_path))) / "r"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    for msg, text in (("base", "a\n"), ("current", "b\n"),
                      ("replayed", "c\n")):
        if msg == "base":
            (repo / "a.py").write_text(text)
            _git(repo, "add", "-A")
            _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
                 "commit", "-qm", msg)
            continue
        if msg == "current":
            _git(repo, "checkout", "-q", "-b", "current")
        else:
            _git(repo, "checkout", "-q", "main")
            _git(repo, "checkout", "-q", "-b", "replayed")
        (repo / "a.py").write_text(text)
        _git(repo, "add", "-A")
        _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
             "commit", "-qm", msg)
    _git(repo, "checkout", "-q", "replayed")
    subprocess.run(["git", "-C", str(repo), "rebase", "current"],
                   capture_output=True)
    return repo


def _orch(repo, flag=True):
    cfg = Config()
    cfg.model.model = "fake"
    cfg.future.enable_series_recovery = flag
    cfg.journal.store_snapshots = False
    return Orchestrator(cfg, repo=str(repo),
                        resolution_engine=None)


def _result():
    r = StepResult(step_index=1)
    r.escalated = True
    r.reason = "could not resolve a.py:1:0"
    return r


def _point(store, replay_item):
    from capybase.comparator import (
        ResolutionCandidate,
        rank_candidates,
    )
    ranking = rank_candidates([
        ResolutionCandidate(identity="current",
                            current_verdict="VALID"),
        ResolutionCandidate(identity="replayed",
                            current_verdict="VALID")])
    return store.retain_from_ranking(
        replay_item, "pre_pick:abc", ranking,
        {"current": "oid_cur", "replayed": "oid_rep"})


def _events(orch, kind):
    return [e.payload for e in orch.journal.read_events()
            if e.event_type == kind]


def _arm(orch, points, reason="mechanisms_exhausted"):
    from capybase.choice_points import ChoicePointStore
    store = ChoicePointStore()
    for p in points:
        _point(store, p)
    orch.journal.series_choice_points = store
    # the stop decision AT the escalation's own step (the S30-81b
    # step filter: an earlier step's decision is not the cause)
    orch.journal.emit("stop_decision", {
        "stop": True, "reason": reason,
        "detail": "every eligible mechanism already ran"},
        step_index=orch.step)


def test_the_full_read_only_posture(tmp_path):
    """The series discovery, the gate, the attribution, the origin:
    the PATH-keyed point carries the interaction signal and
    attributes NO_KNOWN; the COMMIT-keyed point at the earlier
    item attributes PLAUSIBLE over the file-overlap edge and IS
    the selected origin (distance 1, within the dry-replay
    horizon, on-demand)."""
    repo, t1 = _series_repo(tmp_path)
    orch = _orch(repo)
    _arm(orch, ["a.py", t1])       # the path identity + the commit
    orch._series_recovery_consider(_result())
    att = _events(orch, "series_attribution")
    assert len(att) == 1
    a = att[0]
    assert a["disposition"] == "RESOLUTION_EXHAUSTED"
    assert a["structural_reason"] == "mechanisms_exhausted"
    assert a["interaction_evidence"] is True
    assert a["gate"] == "eligible"
    assert a["records"] == 2
    assert a["levels"] == {"NO_KNOWN": 1,
                           "PLAUSIBLE_INTERACTION": 1}
    assert a["series_position"] == 1      # the escalation at t2
    assert a["series_length"] == 2
    org = _events(orch, "series_origin_selection")
    assert len(org) == 1
    assert org[0]["selected"] == t1
    assert org[0]["distance"] == 1
    assert org[0]["probe"] == "within_horizon"
    assert org[0]["on_demand"] is True
    assert org[0]["refused"] == 1         # the path-keyed point


def test_the_flattened_shape_declines_by_name(tmp_path):
    """THE C-0A1 LAW, live: the flattened materialization has no
    series refs — the named decline, never a silent skip."""
    orch = _orch(_flattened_repo(tmp_path))
    _arm(orch, ["a.py"])
    orch._series_recovery_consider(_result())
    dec = _events(orch, "series_recovery_declined")
    assert len(dec) == 1
    assert "no series context" in dec[0]["reason"]
    assert "flattened" in dec[0]["reason"]
    assert not _events(orch, "series_attribution")


def test_no_points_and_no_disposition_decline(tmp_path):
    repo, _ = _series_repo(tmp_path)
    # no points AND no stop_decision: the points decline fires
    # first (the ordering is the seat's own)
    orch = _orch(repo)
    orch._series_recovery_consider(_result())
    dec = _events(orch, "series_recovery_declined")
    assert any("no retained choice points" in d["reason"]
               for d in dec)
    # points but NO stop_decision: the disposition is undecidable
    # — fail-closed, never a guessed class
    orch2 = _orch(repo)
    from capybase.choice_points import ChoicePointStore
    store = ChoicePointStore()
    _point(store, "a.py")
    orch2.journal.series_choice_points = store
    orch2._series_recovery_consider(_result())
    dec2 = _events(orch2, "series_recovery_declined")
    assert any("disposition is undecidable" in d["reason"]
               for d in dec2)


def test_the_budget_disposition_never_opens_effort(tmp_path):
    """BUDGET maps from the structural reason and the M13-11 gate
    refuses: 'a hard budget failure must never initiate a
    mechanism whose purpose is to spend more budget' — observable
    on the attribution event, zero records, NO origin."""
    repo, t1 = _series_repo(tmp_path)
    orch = _orch(repo)
    from capybase.choice_points import ChoicePointStore
    store = ChoicePointStore()
    _point(store, "a.py")
    orch.journal.series_choice_points = store
    orch.journal.emit("stop_decision", {
        "stop": True, "reason": "budget_exhausted",
        "detail": "the hard budget is spent"},
        step_index=orch.step)
    orch._series_recovery_consider(_result())
    att = _events(orch, "series_attribution")
    assert len(att) == 1
    assert att[0]["disposition"] == "BUDGET"
    assert att[0]["records"] == 0
    assert "must never initiate" in att[0]["gate"]
    assert not _events(orch, "series_origin_selection")


def test_never_blocks_and_considered_once(tmp_path):
    repo, _ = _series_repo(tmp_path)
    orch = _orch(repo)
    _arm(orch, ["a.py"])
    # an exploding substrate read must not escape the seat
    import capybase.rewind_replay as _rr
    orig = _rr.capture_stopped_state
    _rr.capture_stopped_state = lambda r: (_ for _ in ()).throw(
        RuntimeError("substrate boom"))
    try:
        orch._series_recovery_consider(_result())   # no raise
    finally:
        _rr.capture_stopped_state = orig
    err = _events(orch, "series_recovery_error")
    assert len(err) == 1 and "substrate boom" in err[0]["error"]
    # the once-guard: a later escalation does not re-consider
    orch._series_recovery_consider(_result())
    assert len(_events(orch, "series_recovery_error")) == 1


def test_the_flag_off_seat_is_silent(tmp_path):
    repo, _ = _series_repo(tmp_path)
    orch = _orch(repo, flag=False)
    orch._series_recovery_consider(_result())
    assert not _events(orch, "series_recovery_declined")
    assert not _events(orch, "series_attribution")
    assert not _events(orch, "series_origin_selection")


def test_the_run_loop_calls_the_seat():
    """The wiring: the escalation tail in run() invokes the
    consideration right after the freeze (before the success/
    interactive handling) — first-occurrence-based, loud if it
    breaks."""
    import inspect
    src = inspect.getsource(Orchestrator)
    i = src.index("self._series_recovery_consider")
    tail = src[i:i + 200]
    assert "self._series_recovery_consider(result)" in tail
    # and it sits AFTER the freeze (the recovery stages follow the
    # entry move)
    assert src.index("self._freeze_escalation_snapshot(result)") < i


def test_a_stale_step_stop_decision_does_not_attribute(tmp_path):
    """THE S30-81b PROBE FIND, pinned: a stop=True from an EARLIER
    step (a session can absorb a unit-level stop via a fallback
    and continue) is NOT this escalation's cause — the disposition
    is UNDECIDABLE (fail-closed), never the stale class."""
    repo, t1 = _series_repo(tmp_path)
    orch = _orch(repo)
    _arm(orch, ["a.py", t1])       # also emits at orch.step (1)
    orch.step = 4                  # the escalation moved on
    orch._series_recovery_consider(_result())
    dec = _events(orch, "series_recovery_declined")
    assert any("undecidable" in d["reason"] for d in dec)
    assert not _events(orch, "series_attribution")
    # and the SAME-step decision still attributes (the filter
    # keeps the causal one)
    orch2 = _orch(repo)
    _arm(orch2, ["a.py", t1])
    orch2._series_recovery_consider(_result())
    att = _events(orch2, "series_attribution")
    assert att and att[0]["disposition"] == "RESOLUTION_EXHAUSTED"


def test_the_pick_identity_accessor(tmp_path):
    """S30-82: _current_replay_item — REBASE_HEAD at the stopped
    rebase; '' on a clean repo (fail-closed, never a guess)."""
    repo, t1 = _series_repo(tmp_path)
    orch = _orch(repo)
    t2 = _git(repo, "rev-parse",
              "REBASE_HEAD^{commit}").stdout.strip()
    assert orch._current_replay_item() == t2
    assert t2 != t1
    clean = Path(tempfile.mkdtemp(prefix="s30-82-clean-",
                                  dir=str(tmp_path))) / "r"
    clean.mkdir()
    _git(clean, "init", "-q", "-b", "main")
    (clean / "x.txt").write_text("x\n")
    _git(clean, "add", "-A")
    _git(clean, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "c")
    assert _orch(clean)._current_replay_item() == ""


def test_the_live_identity_attribution(tmp_path):
    """S30-82's PAYOFF, end-to-end at the seat: points keyed by the
    REAL pick shas — the same-item point (the escalation's own
    pick) attributes PLAUSIBLE ('the escalation is at this item'),
    and the earlier-item point attributes PLAUSIBLE over the
    dependency edge and IS the origin. No NO_KNOWN-by-identity-gap;
    the same-item point is honestly REFUSED as an origin ('not an
    earlier replay item')."""
    repo, t1 = _series_repo(tmp_path)
    t2 = _git(repo, "rev-parse",
              "REBASE_HEAD^{commit}").stdout.strip()
    orch = _orch(repo)
    _arm(orch, [t2, t1])
    orch._series_recovery_consider(_result())
    att = _events(orch, "series_attribution")[0]
    assert att["interaction_evidence"] is True
    assert att["levels"] == {"PLAUSIBLE_INTERACTION": 2}
    org = _events(orch, "series_origin_selection")[0]
    assert org["selected"] == t1
    assert org["refused"] == 1          # the same-item point
