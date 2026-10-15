"""S30-85: THE COUNTERFACTUAL PROBE — M13-13's within-horizon
disposition made real: fork at the ONTO side, replay the clean
prefix, realize the ALTERNATIVE at the origin's step, replay the
suffix, observe whether the focal FAILURE materially changed (the
conservative structural rule: the same conflicted paths + the
same marker-hunk counts = unchanged; a vanished conflict, a
different path set, or different hunks = changed; an intermediate
conflict = NOT RUN). The events and the REAL wall-time charge ride
the S30-83 bridge; the teardown through S30-84's lifecycle."""

from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

from capybase.counterfactual_probe import (
    CHANGED,
    UNCHANGED,
    run_counterfactual,
)
from capybase.escalation_snapshot import (
    BRANCH_ATTEMPTED,
    COUNTEREVIDENCE_FOUND,
    DISCARDED,
    BridgedSpeculationJournal,
)
from capybase.rewind_replay import capture_stopped_state
from capybase.series_plan import build_series_plan


def _git(repo, *a, **kw):
    kw.setdefault("check", True)
    return subprocess.run(["git", "-C", str(repo), *a],
                          capture_output=True, text=True, **kw)


def _series(tmp_path, t2_line1="T1"):
    """base -> upstream(line 1) and topic t1(line 4, SEPARATED —
    replays clean; adjacent-line changes CONFLICT in git's merge,
    the fixture's first draft died on exactly that) + t2(line 1,
    the FOCAL conflict)."""
    repo = Path(tempfile.mkdtemp(prefix="s30-85-",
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
    commit("l1\nl2\nl3\nl4X\nl5\n", "t1")
    commit(f"{t2_line1}\nl2\nl3\nl4X\nl5\n", "t2")
    base = _git(repo, "rev-parse", "main").stdout.strip()
    onto = _git(repo, "rev-parse", "upstream").stdout.strip()
    t1 = _git(repo, "rev-parse", "topic^").stdout.strip()
    plan = build_series_plan(repo, base,
                             _git(repo, "rev-parse",
                                  "topic").stdout.strip())
    return repo, plan, base, onto, t1


def _authoritative(repo):
    """Drive the authoritative stop at t2 and capture its state."""
    _git(repo, "checkout", "-q", "topic")
    r = subprocess.run(
        ["git", "-C", str(repo), "rebase", "upstream"],
        capture_output=True, text=True)
    assert r.returncode != 0
    state = capture_stopped_state(repo)
    # the stop IS the focal pick (the LAST topic commit), the
    # honest fixture, not just any stop
    assert state is not None
    tip = _git(repo, "rev-parse", "topic").stdout.strip()
    assert state.rebase_head == tip
    counts = {}
    for path, _s, _m, _b in state.stages:
        try:
            with open(repo / path, "rb") as fh:
                counts[path] = fh.read().count(b"<<<<<<<")
        except OSError:
            counts[path] = -1
    _git(repo, "rebase", "--abort")
    _git(repo, "checkout", "-q", "main")
    return state, counts


def _run(repo, plan, base, onto, alternative):
    state, counts = _authoritative(repo)
    seen = []
    j = BridgedSpeculationJournal("sess", seen.append)
    out = run_counterfactual(
        repo, j, plan, origin_position=0, through_position=1,
        onto_oid=onto, base_oid=base, path="a.py",
        alternative_text=alternative,
        authoritative_state=state,
        authoritative_counts=counts,
        worktree_root=repo.parent / "spec")
    return out, j, seen


def test_unchanged_when_the_alternative_leaves_the_failure_alone(
        tmp_path):
    """A line-2 alternative: the focal line-1 conflict reproduces
    identically (the same path, the same hunk count) — UNCHANGED,
    the branch discarded with the honest reason, the charge
    REAL."""
    repo, plan, base, onto, _ = _series(tmp_path)
    out, j, _seen = _run(
        repo, plan, base, onto,
        "U1\nl2\nl3\nl4ALT\nl5\n")   # the prefix + a different
        #                                 # line-4 realization (the
        #                                 # WHOLE-FILE buffer)
    assert out.outcome == UNCHANGED
    assert "structurally unchanged" in out.reason
    assert out.charged >= 0.0
    kinds = [e.kind for e in j.events()]
    assert kinds == [BRANCH_ATTEMPTED, DISCARDED]


def test_changed_when_the_alternative_anticipates_the_focal(
        tmp_path):
    """The alternative realizes the focal's own line-1 change at
    the origin: the suffix pick becomes a no-op — the focal
    conflict VANISHES. CHANGED, the counterevidence event carries
    the reason."""
    repo, plan, base, onto, _ = _series(tmp_path)
    out, j, _seen = _run(
        repo, plan, base, onto,
        "T1\nl2\nl3\nl4X\nl5\n")  # the whole-file buffer that
        #                            # anticipates t2's line-1 change
    assert out.outcome == CHANGED
    assert "vanished" in out.reason
    kinds = [e.kind for e in j.events()]
    assert kinds == [BRANCH_ATTEMPTED, COUNTEREVIDENCE_FOUND]
    assert "vanished" in j.events()[-1].detail


def test_not_run_when_an_intermediate_pick_conflicts(tmp_path):
    """A wholesale-rewrite alternative makes the suffix's own pick
    conflict BEFORE the focal — the counterfactual is NOT RUN
    (M13-11: '' — never a guessed outcome), the branch discarded
    with the reason. Three commits: t2 (line 3 — normally clean)
    between the origin and the focal t3."""
    repo = Path(tempfile.mkdtemp(prefix="s30-85-de-",
                                 dir=str(tmp_path))) / "r"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")

    def commit(text, msg):
        (repo / "a.py").write_text(text)
        _git(repo, "add", "-A")
        _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
             "commit", "-qm", msg)
    commit("l1\nl2\nl3\nl4\nl5\nl6\n", "base")
    _git(repo, "checkout", "-q", "-b", "upstream")
    commit("U1\nl2\nl3\nl4\nl5\nl6\n", "u1")
    _git(repo, "checkout", "-q", "main")
    _git(repo, "checkout", "-q", "-b", "topic")
    commit("l1\nl2\nl3\nl4X\nl5\nl6\n", "t1")   # line 4 — origin
    commit("l1\nl2\nl3\nl4X\nl5Y\nl6\n", "t2")  # line 5 — middle
    commit("T1\nl2\nl3\nl4X\nl5Y\nl6\n", "t3")  # line 1 — focal
    base = _git(repo, "rev-parse", "main").stdout.strip()
    onto = _git(repo, "rev-parse", "upstream").stdout.strip()
    plan = build_series_plan(repo, base,
                             _git(repo, "rev-parse",
                                  "topic").stdout.strip())
    state, counts = _authoritative(repo)
    seen = []
    j = BridgedSpeculationJournal("sess", seen.append)
    # the alternative rewrites the file so the intermediate pick
    # dies
    out = run_counterfactual(
        repo, j, plan, origin_position=0, through_position=2,
        onto_oid=onto, base_oid=base, path="a.py",
        alternative_text="U1\nREWRITTEN\n",
        authoritative_state=state,
        authoritative_counts=counts,
        worktree_root=repo.parent / "spec")
    assert out.outcome == ""
    assert "not run" in out.reason
    kinds = [e.kind for e in j.events()]
    assert kinds == [BRANCH_ATTEMPTED, DISCARDED]
    assert "intermediate" in j.events()[-1].detail or \
        "prefix" in j.events()[-1].detail or \
        "no counter-evidence" in j.events()[-1].detail


def test_the_fork_never_disturbs_the_authoritative_repo(tmp_path):
    """The authoritative repo's refs and worktree are untouched by
    the probe (the S30-84b live-shape law, at the probe's door)."""
    repo, plan, base, onto, t1 = _series(tmp_path)
    before = _git(repo, "rev-parse", "topic").stdout.strip()
    _run(repo, plan, base, onto, "l1\nl2ALT2\nl3\n")
    assert _git(repo, "rev-parse", "topic").stdout.strip() == before
    assert (repo / "a.py").read_text() == "l1\nl2\nl3\nl4\nl5\n"
    assert not (repo.parent / "spec").exists() or not any(
        (repo.parent / "spec").iterdir())


def test_missing_authoritative_counts_read_not_run(tmp_path):
    """THE S30-85b HONESTY FIX: a MISSING authoritative count must
    read NOT RUN — declaring CHANGED would assert a material
    change on NO evidence (M13-11's never-guessed law)."""
    repo, plan, base, onto, _ = _series(tmp_path)
    state, counts = _authoritative(repo)
    counts.pop("a.py")             # the evidence went missing
    j = BridgedSpeculationJournal("sess", lambda e: None)
    out = run_counterfactual(
        repo, j, plan, origin_position=0, through_position=1,
        onto_oid=onto, base_oid=base, path="a.py",
        alternative_text="U1\nl2\nl3\nl4ALT\nl5\n",
        authoritative_state=state,
        authoritative_counts=counts,
        worktree_root=repo.parent / "spec")
    assert out.outcome == ""
    assert "incomplete" in out.reason
    assert [e.kind for e in j.events()] == [
        "branch_attempted", "discarded"]


def test_the_attempt_event_names_the_probe_semantics(tmp_path):
    """THE S30-85b AUDIT FIX: the fork's attempt event names the
    ONTO (its actual fork point), the ORIGIN, and the THROUGH —
    never lets the default detail call an onto an origin."""
    repo, plan, base, onto, t1 = _series(tmp_path)
    state, counts = _authoritative(repo)
    seen = []
    j = BridgedSpeculationJournal("sess", seen.append)
    run_counterfactual(
        repo, j, plan, origin_position=0, through_position=1,
        onto_oid=onto, base_oid=base, path="a.py",
        alternative_text="U1\nl2\nl3\nl4ALT\nl5\n",
        authoritative_state=state,
        authoritative_counts=counts,
        worktree_root=repo.parent / "spec")
    detail = seen[0].detail
    assert f"onto {onto[:12]}" in detail
    assert f"origin {t1[:12]}" in detail
    assert "counterfactual probe" in detail
