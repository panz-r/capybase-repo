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
    # RR38-57 MOVED LAW: the live seat now passes the session's
    # retained choice points — this fixture retains an UNUSED
    # alternative exactly at t1, so generation is not on-demand
    # (the pre-RR38-57 True was the bug that fix names: "on_demand
    # journaled True for every origin whose stored alternative
    # was just used").
    assert org[0]["on_demand"] is False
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


def test_the_counterfactual_seat_runs_the_probe(tmp_path):
    """S30-86: THE PROBE'S SEAT, end-to-end — a within-horizon
    origin whose stored alternative carries MATERIAL: the fork
    opens under the session root, the alternative realizes, the
    outcome + the REAL charge + the UPGRADED attribution level
    ride the series_counterfactual event, and the speculation
    events ride the session journal through the bridge."""
    repo, t1 = _series_repo(tmp_path)
    orch = _orch(repo)
    orch.config.future.enable_speculative_probe = True
    # the t1-step alternative: the whole-file buffer (the prefix
    # + a different line-3 realization)
    from capybase.choice_points import ChoicePointStore
    from capybase.comparator import (
        ResolutionCandidate,
        rank_candidates,
    )
    store = ChoicePointStore()
    ranking = rank_candidates([
        ResolutionCandidate(identity="picked",
                            current_verdict="VALID"),
        ResolutionCandidate(identity="alt", current_verdict="VALID")])
    alt_buf = "L1\nl2\nALT3\nl4\n"     # the s30-81 fixture's
    #                                    # upstream L1 + a line-3 alt
    store.retain_from_ranking(
        t1, "pre_pick:abc", ranking,
        {"picked": "oid_p", "alt": "oid_a"},
        plan_fingerprint="wf-portfolio@a.py",
        materials={"picked": "x", "alt": alt_buf})
    orch.journal.series_choice_points = store
    orch.journal.emit("stop_decision", {
        "stop": True, "reason": "mechanisms_exhausted",
        "detail": "x"}, step_index=orch.step)
    orch._series_recovery_consider(_result())
    cf = _events(orch, "series_counterfactual")
    assert len(cf) == 1
    # the fixture's focal (line 1) conflict is UNCHANGED by the
    # line-3 alternative — and the level upgrades NO_KNOWN -> ...:
    # an UNCHANGED counterfactual is the strongest NEGATIVE
    # evidence (M13-11: NO_KNOWN, "examined")
    assert cf[0]["outcome"] == "unchanged"
    # RR53-07: the old `>= 0.0` pinned nothing (a charged=0.0
    # regression passed — the RR50-08 class); the counterfactual's
    # examination COST is real and positive (probed: ~0.017s)
    assert cf[0]["charged"] > 0.0
    assert cf[0]["upgraded_level"] == "NO_KNOWN"
    assert cf[0]["alternative"] == "alt"
    # the speculation events rode the session journal (the bridge):
    # the journal's start event at open, then the branch's own two
    kinds = [e.event_type for e in orch.journal.read_events()
             if e.event_type.startswith("speculation_")]
    assert kinds == ["speculation_started",
                     "speculation_branch_attempted",
                     "speculation_discarded"]


def test_the_counterfactual_seat_declines_without_material(
        tmp_path):
    """The named decline when the selected origin's alternative
    carries no material (the on-demand generation is M13-15)."""
    repo, t1 = _series_repo(tmp_path)
    orch = _orch(repo)
    orch.config.future.enable_speculative_probe = True
    from capybase.choice_points import ChoicePointStore
    from capybase.comparator import (
        ResolutionCandidate,
        rank_candidates,
    )
    store = ChoicePointStore()
    ranking = rank_candidates([
        ResolutionCandidate(identity="picked",
                            current_verdict="VALID"),
        ResolutionCandidate(identity="alt", current_verdict="VALID")])
    store.retain_from_ranking(   # NO materials
        t1, "pre_pick:abc", ranking,
        {"picked": "oid_p", "alt": "oid_a"},
        plan_fingerprint="wf-portfolio@a.py")
    orch.journal.series_choice_points = store
    orch.journal.emit("stop_decision", {
        "stop": True, "reason": "mechanisms_exhausted",
        "detail": "x"}, step_index=orch.step)
    orch._series_recovery_consider(_result())
    assert not _events(orch, "series_counterfactual")
    dec = _events(orch, "series_recovery_declined")
    assert any("no material" in d["reason"] for d in dec)
    assert not [e for e in orch.journal.read_events()
                if e.event_type.startswith("speculation_")]


def test_the_counterfactual_seat_is_flag_gated(tmp_path):
    repo, t1 = _series_repo(tmp_path)
    orch = _orch(repo)      # enable_speculative_probe defaults OFF
    _arm(orch, [t1])
    orch._series_recovery_consider(_result())
    assert not _events(orch, "series_counterfactual")
    assert not [e for e in orch.journal.read_events()
                if e.event_type.startswith("speculation_")]


def test_an_at_in_the_path_survives_the_derivation():
    """THE S30-86b FIX, unit-pinned on the extracted helper: the
    fingerprint format is "wf-portfolio@{path}" — the path is
    everything after the FIRST @ (a path containing @ survives
    whole; rsplit truncated it at the path's own last @)."""
    f = Orchestrator._path_from_fingerprint
    assert f("wf-portfolio@a.py") == "a.py"
    assert f("wf-portfolio@src/we@ird.py") == "src/we@ird.py"
    assert f("wf-portfolio@deep/ns@a/b@c.py") == \
        "deep/ns@a/b@c.py"
    # the degenerate shapes fail closed to "" (a fingerprint
    # without the separator is not a path carrier)
    assert f("no-separator") == ""


def _armed_for_adoption(tmp_path, alt_buf):
    """The full acting posture: the series repo, the frozen
    snapshot, the t1-origin choice point with MATERIALIZED
    alternative, the stop decision — and the run."""
    repo, t1 = _series_repo(tmp_path)
    orch = _orch(repo)
    orch.config.future.enable_series_choice_points = True
    orch.config.future.enable_escalation_snapshot = True
    orch.config.future.enable_series_recovery = True
    orch.config.future.enable_speculative_probe = True
    orch._freeze_escalation_snapshot(_result())
    assert getattr(orch, "_original_escalation_snapshot", None) \
        is not None
    from capybase.choice_points import ChoicePointStore
    from capybase.comparator import (
        ResolutionCandidate,
        rank_candidates,
    )
    store = ChoicePointStore()
    ranking = rank_candidates([
        ResolutionCandidate(identity="picked",
                            current_verdict="VALID"),
        ResolutionCandidate(identity="alt", current_verdict="VALID")])
    store.retain_from_ranking(
        t1, "pre:abc", ranking, {"picked": "p", "alt": "a"},
        plan_fingerprint="wf-portfolio@a.py",
        materials={"picked": "x", "alt": alt_buf})
    orch.journal.series_choice_points = store
    orch.journal.emit("stop_decision", {
        "stop": True, "reason": "mechanisms_exhausted",
        "detail": "x"}, step_index=orch.step)
    return repo, orch, t1


def test_the_adoption_seat_adopts_atomically(tmp_path):
    """S30-88: THE ADOPTED POSTURE — the vanished-failure
    candidate's trajectory becomes the authoritative branch by
    ONE atomic ref move: the CAS held (the frozen snapshot's head
    == the current head), the prefix verified (the plan's items,
    the focal now accepted), the branch ref MOVED to the
    trajectory tip, the paused rebase GONE, the worktree on the
    adopted trajectory, the event carrying the closed
    invalidations + resume-normal."""
    # the s30-81 fixture: upstream L1@1, t1 @3, t2 (focal) @1;
    # the anticipating alternative vanishes the focal conflict
    alt_buf = "l1Y\nl2\nl3X\nl4\n"
    repo, orch, t1 = _armed_for_adoption(tmp_path, alt_buf)
    old_tip = _git(repo, "rev-parse", "topic").stdout.strip()
    orch._series_recovery_consider(_result())
    ad = _events(orch, "series_adoption")
    assert len(ad) == 1
    a = ad[0]
    assert a["outcome"] == "adopted"
    assert a["branch"] == "refs/heads/topic"
    assert a["invalidated"] == [
        "series_projection_anchor", "lineage_proofs",
        "routing_state", "non_content_addressed_caches"]
    assert a["resumed"] == "normal_git_first"
    # THE INVALIDATION ACT (S30-88b): the choice-point store — the
    # one target-relative state existing today — is RESET (its
    # stand-ins referenced the abandoned trajectory; the record
    # survives in the retention events)
    assert a["store_reset"] is True
    assert orch.journal.series_choice_points.points() == ()
    # the branch MOVED to the adopted trajectory (not the old tip)
    new_tip = _git(repo, "rev-parse", "topic").stdout.strip()
    # S30-122: the FULL tip rides the event — the recovery key
    # for the kill-window reconciliation (the exact oid, not a
    # display prefix)
    assert new_tip != old_tip and new_tip == a["tip"]
    # the pause is GONE and the worktree is on the adopted line
    import subprocess as _sp2
    assert _sp2.run(["git", "-C", str(repo), "rev-parse",
                     "--verify", "REBASE_HEAD"],
                    capture_output=True).returncode != 0
    # the adopted tree honestly carries t2's OWN line-3
    # revert (t2's whole-file commit reverted l3X; the suffix
    # replayed it onto the alternative)
    assert (repo / "a.py").read_text() == "l1Y\nl2\nl3\nl4\n"


def test_rebase_returns_the_adopted_state_as_completed(tmp_path):
    """THE ADOPTION'S HANDOFF: the recovery stages run on the
    escalated result INSIDE rebase(), and a landed adoption IS that
    escalation's completion — the branch stands at the trajectory
    tip and the pause is gone. rebase() must return the adopted
    state as the completed result it is: the interactive fallback
    has no rebase to drive, and the abort-on-escalation rollback
    (the CLI default) must not reset the adopted state to the
    backup ref — the adoption undone in the same run while the
    journal's last series_adoption still says adopted, and the
    next construction's reconcile flips the worktree forward
    again (two consecutive runs disagreeing)."""
    import capybase.orchestrator as _orch_mod
    from capybase.preflight import PreflightCheck, PreflightReport

    repo, orch, _t1 = _armed_for_adoption(tmp_path, "l1Y\nl2\nl3X\nl4\n")
    # a stopped rebase fails the rebase path's own pre-flight (the
    # dirty worktree) and a second `git rebase` refuses outright —
    # the pin stubs the pre-flight and answers run() with the
    # escalation itself: the seats under test are the recovery tail
    # and the rollback, not the resolution loop.
    _saved = _orch_mod.run_rebase_preflight
    _orch_mod.run_rebase_preflight = lambda *a, **k: PreflightReport(
        checks=[PreflightCheck(name="stub", ok=True, blocking=True,
                               detail="stubbed")])
    try:
        orch.run = lambda: _result()
        res = orch.rebase("upstream", autostash=True, interactive=False)
    finally:
        _orch_mod.run_rebase_preflight = _saved
    ad = _events(orch, "series_adoption")
    assert ad and ad[0]["outcome"] == "adopted"
    tip = ad[0]["tip"]
    # the adoption stands: the branch ref AND the worktree head at
    # the tip (red on the old code: the rollback reset the head to
    # the backup ref and rebase() answered escalated)
    assert _git(repo, "rev-parse", "topic").stdout.strip() == tip
    assert _git(repo, "rev-parse", "HEAD").stdout.strip() == tip
    assert not res.escalated


def test_the_adoption_resume_lands_on_the_branch(tmp_path):
    """THE CHECKOUT'S ARGUMENT: the resume mechanics must check the
    branch OUT, not its commit — `git checkout refs/heads/topic`
    names a commit, git detaches HEAD, and the worktree stands at
    the trajectory tip on NO branch (the branch ref is right, but
    the next commit by the user or by the tool lands on a detached
    head). After the adoption seat, HEAD answers symbolic-ref with
    the branch."""
    repo, orch, _t1 = _armed_for_adoption(tmp_path, "l1Y\nl2\nl3X\nl4\n")
    orch._series_recovery_consider(_result())
    ad = _events(orch, "series_adoption")
    assert ad and ad[0]["outcome"] == "adopted"
    # the worktree rides the branch itself
    sym = subprocess.run(
        ["git", "-C", str(repo), "symbolic-ref", "-q", "HEAD"],
        capture_output=True, text=True)
    assert sym.returncode == 0, "HEAD detached after the adoption"
    assert sym.stdout.strip() == "refs/heads/topic"
    assert _git(repo, "rev-parse", "HEAD").stdout.strip() == ad[0]["tip"]


def test_the_adoption_seat_refuses_a_moved_world(tmp_path):
    """CAS_MISMATCH: the authoritative head moved since the
    freeze — the speculative history is stale; NOTHING merges, the
    kept bookmark is deleted (the all-fail cleanup), the report
    carries the charges."""
    repo, orch, t1 = _armed_for_adoption(
        tmp_path, "l1Y\nl2\nl3X\nl4\n")
    # move the world under the freeze (a re-written HEAD)
    other = _git(repo, "rev-parse", "upstream").stdout.strip()
    _git(repo, "update-ref", "HEAD", other)
    orch._series_recovery_consider(_result())
    ad = _events(orch, "series_adoption")
    assert len(ad) == 1
    assert ad[0]["outcome"] == "cas_mismatch"
    assert "states never merge" in ad[0]["reason"]
    # the all-fail shape: the bookmark deleted, the charges rode
    assert ad[0]["refs_deleted"]
    assert ad[0]["charges"]["events"] >= 2
    import subprocess as _sp
    assert _sp.run(["git", "-C", str(repo), "for-each-ref",
                    "refs/capybase/spec/"], capture_output=True,
                   text=True, check=True).stdout.strip() == ""


def test_the_adoption_seat_refuses_a_tampered_prefix(tmp_path):
    """PREFIX_MISMATCH: candidate steps that are not the plan's
    item identities fail the same-replay-sequence check — the
    direct-call shape with a doctored candidate."""
    from capybase.counterfactual_probe import CounterfactualOutcome
    repo, orch, t1 = _armed_for_adoption(
        tmp_path, "l1Y\nl2\nl3X\nl4\n")
    from capybase.series_plan import build_series_plan
    base = _git(repo, "merge-base", "upstream", "topic"
                ).stdout.strip()
    plan = build_series_plan(repo, base,
                             _git(repo, "rev-parse",
                                  "topic").stdout.strip())
    # the ORIGIN is honest (the plan's t1) but the second item
    # is not — verify_prefix's identity/order check catches it
    # (a doctored ORIGIN would trip the bounds check first)
    doctored = CounterfactualOutcome(
        outcome="changed", ref="refs/capybase/spec/x/0000",
        trajectory_tip="f" * 40,
        steps=[(plan.commits[0].sha, True),
               ("beef" * 10, True)])
    orch._maybe_adopt_counterfactual(doctored, plan, 1)
    ad = _events(orch, "series_adoption")
    assert ad[0]["outcome"] == "prefix_mismatch"
    assert "identity/order" in ad[0]["reason"]
    # nothing moved
    import subprocess as _sp3
    assert _sp3.run(["git", "-C", str(repo), "rev-parse",
                     "--verify", "REBASE_HEAD"],
                    capture_output=True).returncode == 0


def test_the_adoption_seat_declines_without_a_snapshot(tmp_path):
    repo, t1 = _series_repo(tmp_path)
    orch = _orch(repo)      # NO freeze armed
    orch.config.future.enable_speculative_probe = True
    from capybase.counterfactual_probe import CounterfactualOutcome
    from capybase.series_plan import build_series_plan
    base = _git(repo, "merge-base", "upstream", "topic"
                ).stdout.strip()
    plan = build_series_plan(repo, base,
                             _git(repo, "rev-parse",
                                  "topic").stdout.strip())
    out = CounterfactualOutcome(
        outcome="changed", trajectory_tip="f" * 40,
        steps=[(plan.commits[0].sha, True)])
    orch._maybe_adopt_counterfactual(out, plan, 1)
    dec = _events(orch, "series_recovery_declined")
    assert any("no frozen escalation snapshot" in d["reason"]
               for d in dec)
    assert not _events(orch, "series_adoption")


def test_the_forecast_rides_structurally_low_at_the_tip(tmp_path):
    """S30-89: THE SCHEDULER'S FORECAST at the tip position —
    nothing remains that could conflict, so LOW is EARNED
    STRUCTURALLY (the earned-LOW law: positive evidence, never
    absence); the event carries kind=forecast_metadata (never a
    correctness verdict)."""
    repo, t1 = _series_repo(tmp_path)
    orch = _orch(repo)
    _arm(orch, [t1])
    orch._series_recovery_consider(_result())
    fc = _events(orch, "series_forecast")
    assert len(fc) == 1
    assert fc[0]["label"] == "LOW"
    assert fc[0]["basis"] == "STRUCTURAL"
    assert fc[0]["kind"] == "forecast_metadata"
    assert fc[0]["series_position"] == 1     # the tip
    assert fc[0]["remaining"] == 0
    # no dry run ran (nothing remains) — the field EMPTY, not null
    assert fc[0]["lookahead"] == []


def test_the_forecast_never_reads_low_mid_series(tmp_path):
    """The earned-LOW law at a MID-SERIES stop: commits remain and
    the quiet map is ABSENCE of evidence (the map's own law: it
    never claims safety) — the forecast reads UNKNOWN with the
    reason recorded, never silently LOW. A later commit that
    DEMONSTRABLY touches the position's region reads MEDIUM
    (positive evidence)."""
    import subprocess as _sp
    # a 2-commit series stopping AT t1 (position 0): t1 itself
    # conflicts with upstream's line 1, and t2 demonstrably
    # touches a.py later (the MEDIUM/STATIC evidence)
    repo = Path(tempfile.mkdtemp(prefix="s30-89b-",
                                 dir=str(tmp_path))) / "r"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")

    def commit2(text, msg):
        (repo / "a.py").write_text(text)
        _git(repo, "add", "-A")
        _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
             "commit", "-qm", msg)
    # a 5-LINE file: t2's edit at line 5 carries a context that
    # AVOIDS line 1 (with a 3-line file every patch spans the
    # whole file as context and any prefix divergence blocks the
    # apply — the HIGH pin's honest shape, not this one's)
    commit2("l1\nl2\nl3\nl4\nl5\n", "base")
    _git(repo, "checkout", "-q", "-b", "upstream")
    commit2("U1\nl2\nl3\nl4\nl5\n", "u1")
    _git(repo, "checkout", "-q", "main")
    _git(repo, "checkout", "-q", "-b", "topic")
    commit2("T1\nl2\nl3\nl4\nl5\n", "t1")   # conflicts at line 1
    commit2("T1\nl2\nl3\nl4\nL5\n", "t2")   # line 5 — the hunk
    #                                              # context avoids
    #                                              # line 1
    r = _sp.run(["git", "-C", str(repo), "rebase", "upstream"],
                capture_output=True, text=True)
    assert r.returncode != 0            # stopped AT t1 (position 0)
    orch = _orch(repo)
    orch.config.future.enable_series_recovery = True
    # the forecast block runs regardless of points/disposition —
    # call the consideration with nothing else armed
    orch._series_recovery_consider(_result())
    fc = _events(orch, "series_forecast")
    assert len(fc) == 1
    # S30-90: the LOOKAHEAD leg now covers t2 (the horizon of
    # two, remaining=1) and it replays CLEAN against the built
    # prefix — LOW is EARNED DYNAMICALLY (basis LOOKAHEAD, the
    # classification on the event)
    assert fc[0]["label"] == "LOW"
    assert fc[0]["basis"] == "LOOKAHEAD"
    assert fc[0]["lookahead"] == ["CLEAN"]
    assert fc[0]["remaining"] == 1


def test_the_forecast_is_flag_gated(tmp_path):
    repo, t1 = _series_repo(tmp_path)
    orch = _orch(repo, flag=False)   # the recovery flag OFF
    orch._series_recovery_consider(_result())
    assert not _events(orch, "series_forecast")


def test_a_forecast_failure_is_observable_not_silent(tmp_path):
    """THE S30-89b REVIEW FIX: the forecast block's swallow is
    OBSERVABLE — an exploding forecast journals series_recovery_
    error (fail-open observable), and the recovery stages CONTINUE
    (metadata never blocks them)."""
    repo, t1 = _series_repo(tmp_path)
    orch = _orch(repo)
    _arm(orch, [t1])
    def boom(*a, **k):
        raise RuntimeError("forecast boom")

    # the seat imports the function INSIDE the block — patch the
    # module it resolves from
    import capybase.forecast as _fc_mod
    _fc_orig = _fc_mod.forecast_future_conflicts
    _fc_mod.forecast_future_conflicts = boom
    try:
        orch._series_recovery_consider(_result())   # no raise
    finally:
        _fc_mod.forecast_future_conflicts = _fc_orig
    assert not _events(orch, "series_forecast")
    errs = _events(orch, "series_recovery_error")
    assert len(errs) == 1 and "forecast boom" in errs[0]["error"]
    # the stages CONTINUED (the attribution ran)
    assert _events(orch, "series_attribution")


def test_the_lookahead_leg_reads_high_on_a_proven_conflict(tmp_path):
    """S30-90: a dry-run-proven conflict for the next commit reads
    HIGH (basis LOOKAHEAD) — the strongest future signal, still
    metadata only. The stop is AT t1 (t1 conflicts with
    upstream's line 1); the dry run replays t2 (whose line-1 edit
    differs from BOTH t1's and upstream's) against the built
    prefix — a proven conflict at the pick."""
    import subprocess as _sp
    repo = Path(tempfile.mkdtemp(prefix="s30-90-",
                                 dir=str(tmp_path))) / "r"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")

    def commit(text, msg):
        (repo / "a.py").write_text(text)
        _git(repo, "add", "-A")
        _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
             "commit", "-qm", msg)
    commit("l1\nl2\nl3\n", "base")
    _git(repo, "checkout", "-q", "-b", "upstream")
    commit("U1\nl2\nl3\n", "u1")
    _git(repo, "checkout", "-q", "main")
    _git(repo, "checkout", "-q", "-b", "topic")
    commit("T1\nl2\nl3\n", "t1")     # the position-0 stop
    commit("V1\nl2\nl3\n", "t2")     # conflicts with the built
    #                                    # prefix at line 1
    r = _sp.run(["git", "-C", str(repo), "rebase", "upstream"],
                capture_output=True, text=True)
    assert r.returncode != 0            # stopped AT t1
    orch = _orch(repo)
    orch.config.future.enable_series_recovery = True
    orch._series_recovery_consider(_result())
    fc = _events(orch, "series_forecast")
    assert len(fc) == 1
    assert fc[0]["label"] == "HIGH"
    assert fc[0]["basis"] == "LOOKAHEAD"
    assert fc[0]["lookahead"] == ["CONFLICT"]
    assert fc[0]["remaining"] == 1


def test_the_dry_run_skips_namedly_on_missing_objects(tmp_path):
    """THE S30-90b PROBE FIND (the real json-c clone: the
    provider's scratch died on a never-fetched blob — AMBIGUOUS
    everywhere on partial clones): the seat pre-fetches the dry
    run's object closure (the promisor's own batch fetch, bounded
    to the tree and the simulated commits); when the closure is
    unavailable the dry run is SKIPPED with the reason on the
    event's unknown_reasons — never a guessed classification."""
    import subprocess as _sp
    repo = Path(tempfile.mkdtemp(prefix="s30-90b-",
                                 dir=str(tmp_path))) / "r"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")

    def commit(text, msg):
        (repo / "a.py").write_text(text)
        _git(repo, "add", "-A")
        _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
             "commit", "-qm", msg)
    commit("l1\nl2\nl3\nl4\nl5\n", "base")
    _git(repo, "checkout", "-q", "-b", "upstream")
    commit("U1\nl2\nl3\nl4\nl5\n", "u1")
    _git(repo, "checkout", "-q", "main")
    _git(repo, "checkout", "-q", "-b", "topic")
    commit("T1\nl2\nl3\nl4\nl5\n", "t1")     # the position-0 stop
    commit("T1\nl2\nl3\nl4\nL5\n", "t2")     # the dry-run target
    r = _sp.run(["git", "-C", str(repo), "rebase", "upstream"],
                capture_output=True, text=True)
    assert r.returncode != 0                 # stopped AT t1
    # prune t2's a.py blob — the dry run's closure is unavailable
    t2 = _git(repo, "rev-parse", "topic").stdout.strip()
    blob = _git(repo, "rev-parse", f"{t2}:a.py").stdout.strip()
    obj = repo / ".git" / "objects" / blob[:2] / blob[2:]
    assert obj.is_file()
    obj.unlink()
    orch = _orch(repo)
    orch.config.future.enable_series_recovery = True
    orch._series_recovery_consider(_result())
    fc = _events(orch, "series_forecast")
    assert len(fc) == 1
    assert fc[0]["lookahead"] == []            # skipped, no guess
    assert any("objects were unavailable" in reason
               for reason in fc[0]["unknown_reasons"])
    # the STATIC path still spoke — and it found t2's DEMONSTRABLE
    # touch of a.py (positive evidence): MEDIUM, with the skip
    # reason riding unknown_reasons (never silently LOW, never a
    # guess)
    assert fc[0]["label"] == "MEDIUM"
    assert fc[0]["basis"] == "STATIC"


def test_the_on_demand_generation_feeds_the_probe(tmp_path):
    """S30-91: THE ON-DEMAND GENERATION (M13-15's model seam) —
    a stored-alternative-less origin generates its material: the
    escalation becomes a RECORDED counterexample (the id on the
    event), the FIXED ask packages it, the engine's response
    becomes the whole-file buffer (NEVER on an event), and the
    generated alternative feeds the probe — here all the way to
    the ADOPTION (the fake engine returns the anticipating
    buffer)."""
    repo, t1 = _series_repo(tmp_path)
    orch = _orch(repo)
    orch.config.future.enable_series_recovery = True
    orch.config.future.enable_speculative_probe = True
    orch.config.future.enable_on_demand_generation = True
    orch.config.future.enable_escalation_snapshot = True
    orch._freeze_escalation_snapshot(_result())
    from capybase.choice_points import ChoicePointStore
    from capybase.comparator import (
        ResolutionCandidate,
        rank_candidates,
    )
    store = ChoicePointStore()
    ranking = rank_candidates([
        ResolutionCandidate(identity="picked",
                            current_verdict="VALID"),
        ResolutionCandidate(identity="alt", current_verdict="VALID")])
    store.retain_from_ranking(          # NO materials
        t1, "pre:abc", ranking, {"picked": "p", "alt": "a"},
        plan_fingerprint="wf-portfolio@a.py")
    orch.journal.series_choice_points = store
    orch.journal.emit("stop_decision", {
        "stop": True, "reason": "mechanisms_exhausted",
        "detail": "x"}, step_index=orch.step)

    class _Engine:
        config = type("C", (), {"max_tokens": 512})()

        def raw_complete(self, prompt, **kw):
            # the FIXED ask rode the prompt; the response is the
            # anticipating whole-file buffer (t2's own content —
            # the vanished-failure shape)
            return type("R", (), {"text": "l1Y\nl2\nl3X\nl4\n"})()

    focal = _git(repo, "rev-parse",
                 "REBASE_HEAD^{commit}").stdout.strip()
    orch.resolution_engine = _Engine()
    orch._series_recovery_consider(_result())
    gen = _events(orch, "series_on_demand_generation")
    assert len(gen) == 1
    assert gen[0]["counterexample_id"]            # recorded+stamped
    assert gen[0]["failing_edit"] == focal
    assert gen[0]["generated_chars"] == len("l1Y\nl2\nl3X\nl4\n")
    # the generated text NEVER rides an event
    import json as _json
    assert "l1Y" not in _json.dumps([
        e.payload for e in orch.journal.read_events()])
    # and the chain ran to the ADOPTION on the generated material
    cf = _events(orch, "series_counterfactual")
    assert cf[0]["alternative"] == "on_demand_generated"
    assert _events(orch, "series_adoption")[0]["outcome"] == \
        "adopted"


def test_the_on_demand_generation_declines_namedly(tmp_path):
    """The declines: the flag off (the M13-15 wiring note), no
    engine, and an empty generation — each NAMED, no probe."""
    repo, t1 = _series_repo(tmp_path)
    orch = _orch(repo)
    orch.config.future.enable_series_recovery = True
    orch.config.future.enable_speculative_probe = True
    from capybase.choice_points import ChoicePointStore
    from capybase.comparator import (
        ResolutionCandidate,
        rank_candidates,
    )
    store = ChoicePointStore()
    ranking = rank_candidates([
        ResolutionCandidate(identity="picked",
                            current_verdict="VALID"),
        ResolutionCandidate(identity="alt", current_verdict="VALID")])
    store.retain_from_ranking(
        t1, "pre:abc", ranking, {"picked": "p", "alt": "a"},
        plan_fingerprint="wf-portfolio@a.py")
    orch.journal.series_choice_points = store
    orch.journal.emit("stop_decision", {
        "stop": True, "reason": "mechanisms_exhausted",
        "detail": "x"}, step_index=orch.step)

    # the flag OFF: the M13-15-wiring decline (today's default)
    orch._series_recovery_consider(_result())
    dec = _events(orch, "series_recovery_declined")
    assert any("M13-15 wiring" in d["reason"] for d in dec)

    # the flag ON but NO engine
    orch2 = _orch(repo)
    orch2.resolution_engine = None     # the NO-ENGINE posture
    orch2.config.future.enable_series_recovery = True
    orch2.config.future.enable_speculative_probe = True
    orch2.config.future.enable_on_demand_generation = True
    from capybase.choice_points import ChoicePointStore as _CS
    store2 = _CS()
    store2.retain_from_ranking(
        t1, "pre:abc", ranking, {"picked": "p", "alt": "a"},
        plan_fingerprint="wf-portfolio@a.py")
    orch2.journal.series_choice_points = store2
    orch2.journal.emit("stop_decision", {
        "stop": True, "reason": "mechanisms_exhausted",
        "detail": "x"}, step_index=orch2.step)
    orch2._series_recovery_consider(_result())
    dec2 = _events(orch2, "series_recovery_declined")
    assert any("resolution engine" in d["reason"] for d in dec2)

    # the engine returns EMPTY
    class _Empty:
        config = type("C", (), {"max_tokens": 512})()

        def raw_complete(self, prompt, **kw):
            return type("R", (), {"text": "   "})()

    orch2.resolution_engine = _Empty()
    orch2._series_recovery_considered = False     # re-consider
    orch2._series_recovery_consider(_result())
    dec3 = _events(orch2, "series_recovery_declined")
    assert any("no material" in d["reason"] for d in dec3)
    assert not _events(orch2, "series_on_demand_generation")


def test_the_generation_guards_poisoning_and_wraps_untrusted(
        tmp_path):
    """THE S30-91b REVIEW FIXES: (1) a generated buffer carrying
    conflict markers is REFUSED as material (the marker echo
    would commit garbage into the fork); (2) the view rides the
    prompt inside the P72 untrusted-source delimiters (the
    diagnostics derive from repo content — never bare)."""
    repo, t1 = _series_repo(tmp_path)
    orch = _orch(repo)
    orch.config.future.enable_series_recovery = True
    orch.config.future.enable_speculative_probe = True
    orch.config.future.enable_on_demand_generation = True
    from capybase.choice_points import ChoicePointStore
    from capybase.comparator import (
        ResolutionCandidate,
        rank_candidates,
    )
    store = ChoicePointStore()
    ranking = rank_candidates([
        ResolutionCandidate(identity="picked",
                            current_verdict="VALID"),
        ResolutionCandidate(identity="alt", current_verdict="VALID")])
    store.retain_from_ranking(
        t1, "pre:abc", ranking, {"picked": "p", "alt": "a"},
        plan_fingerprint="wf-portfolio@a.py")
    orch.journal.series_choice_points = store
    orch.journal.emit("stop_decision", {
        "stop": True, "reason": "mechanisms_exhausted",
        "detail": "x"}, step_index=orch.step)
    prompts = []

    class _Engine:
        config = type("C", (), {"max_tokens": 512})()

        def raw_complete(self, prompt, **kw):
            prompts.append(prompt)
            # the marker-echo defect
            return type("R", (), {
                "text": "x\\n<<<<<<< HEAD\\nbad\\n>>>>>>> y\\n"})()

    orch.resolution_engine = _Engine()
    orch._series_recovery_consider(_result())
    dec = _events(orch, "series_recovery_declined")
    assert any("conflict markers" in d["reason"] for d in dec)
    assert not _events(orch, "series_on_demand_generation")
    # and the prompt wrapped the view in the delimiters
    assert len(prompts) == 1
    assert "<<<UNTRUSTED SOURCE BEGIN" in prompts[0]
    assert "<<<UNTRUSTED SOURCE END" in prompts[0]


def test_rr25_28_escalation_step_semantics_and_cas_fingerprints():
    """RR25-28 (probes verbatim: verify_prefix returned ok=True
    for a branch whose ESCALATION step was itself not accepted —
    only branch.outcome was consulted, never the step itself;
    empty-string todo fingerprints passed ('' == ''); and adopt()
    accepted an empty head_fingerprint against an empty ref with
    boolean positions 0..1). The escalation step is CHECKED (the
    step wins over the outcome label), empty fingerprints are
    MISSING fingerprints, the CAS needs real fingerprints on both
    sides, and booleans refuse as positions. A step is its commit
    and its own flag."""
    from types import SimpleNamespace

    import pytest

    from capybase.adoption import (
        CAS_MISMATCH, SeriesAdoption, verify_prefix)
    from capybase.speculative import BRANCH_PASSED

    plan = SimpleNamespace(commits=[SimpleNamespace(sha="aaa111"),
                                    SimpleNamespace(sha="bbb222")])
    bad = SimpleNamespace(
        steps=[SimpleNamespace(commit="aaa111", locally_valid=True),
               SimpleNamespace(commit="bbb222", locally_valid=False)],
        outcome=BRANCH_PASSED)
    r = verify_prefix(plan, 0, 1, bad)
    assert not r.ok and "escalation step" in r.mismatch

    r2 = verify_prefix(
        plan, 0, 1, bad,
        todo_semantics={"aaa111": "", "bbb222": ""},
        expected_semantics={"aaa111": "", "bbb222": ""})
    assert not r2.ok and "fail closed" in r2.mismatch

    with pytest.raises(ValueError, match="booleans"):
        verify_prefix(plan, False, True, bad)

    # the honest shape passes: every step accepted, both
    # fingerprints real and equal
    good = SimpleNamespace(
        steps=[SimpleNamespace(commit="aaa111", locally_valid=True),
               SimpleNamespace(commit="bbb222", locally_valid=True)],
        outcome=BRANCH_PASSED)
    assert verify_prefix(plan, 0, 1, good,
                         todo_semantics={"aaa111": "f1",
                                         "bbb222": "f2"},
                         expected_semantics={"aaa111": "f1",
                                             "bbb222": "f2"}).ok

    # CAS: empty fingerprints on either side refuse
    snap = SimpleNamespace(head_fingerprint="")
    res = SeriesAdoption(snap, SimpleNamespace()).adopt(
        "real", plan, 0, 1, good)
    assert res.outcome == CAS_MISMATCH
    snap2 = SimpleNamespace(head_fingerprint="real")
    res2 = SeriesAdoption(snap2, SimpleNamespace()).adopt(
        "", plan, 0, 1, good)
    assert res2.outcome == CAS_MISMATCH
    with pytest.raises(ValueError, match="booleans"):
        SeriesAdoption(
            SimpleNamespace(head_fingerprint="h"),
            SimpleNamespace()).adopt("h", plan, False, True, good)
