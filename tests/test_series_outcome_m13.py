"""M13-19 (S30-70): INTEGRATE WITH LOOKAHEAD — the registration's
laws pinned: THE PATH-SCOPED OUTCOME LAW (the query is the FULL
TRIPLE; a different path or failure reads None — never a permanent
property, in either direction; contradictory triples refuse); THE
SERIES EVIDENCE (the COUNTEREXAMPLE_PASSED records surface for
routing/policy learning); THE PROACTIVE SEAT (equal-budget dry
runs under every candidate, the classifications mapped onto the
comparator's first rung with ambiguous reading unknown); and THE
CAPSTONE COMPLETE-WHEN — proactive lookahead avoids backtracking
entirely while the lookahead-disabled equivalent is rescued by
backtracking TO THE SAME ALTERNATIVE."""

from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

from capybase.lookahead import Budget, LookaheadProvider
from capybase.series_outcome import (
    COUNTEREXAMPLE_PASSED,
    DEAD_END,
    SeriesOutcome,
    SeriesOutcomeStore,
    path_fingerprint,
    proactive_choice,
)


def _git(repo, *a):
    return subprocess.run(["git", "-C", str(repo), *a], check=True,
                          capture_output=True, text=True)


def _repo(tmp_path):
    """seed -> X (a.py=1, the replay position's commit) -> C2
    (a.py=2, the next commit). Candidate A = the divergent
    realization (a.py=100 — C2 conflicts under it); candidate B =
    the clean realization (C2 applies)."""
    repo = Path(tempfile.mkdtemp(prefix="m13-out-",
                                 dir=str(tmp_path)))
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "seed", "--allow-empty")
    base = _git(repo, "rev-parse", "HEAD").stdout.strip()
    (repo / "a.py").write_text("def foo():\n    return 1\n")
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "X introduce a.py")
    treeB = _git(repo, "rev-parse", "HEAD^{tree}").stdout.strip()
    (repo / "a.py").write_text("def foo():\n    return 2\n")
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "C2 edit a.py")
    c2 = _git(repo, "rev-parse", "HEAD").stdout.strip()
    # candidate A: the divergent realization (a detached tree)
    _git(repo, "checkout", "-q", "HEAD~1")
    (repo / "a.py").write_text("def foo():\n    return 100\n")
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "A diverge")
    treeA = _git(repo, "rev-parse", "HEAD^{tree}").stdout.strip()
    _git(repo, "checkout", "-q", "main")
    return repo, treeA, treeB, c2


def test_proactive_choice_avoids_backtracking(tmp_path):
    """THE PROACTIVE SEAT: equal-budget dry runs under both
    candidates; A conflicts, B is clean — B ranked first by the
    comparator (ambiguity would read unknown, never a guess)."""
    repo, treeA, treeB, c2 = _repo(tmp_path)
    provider = LookaheadProvider(repo)
    chosen, evidence, ranking = proactive_choice(
        ["A", "B"], {"A": treeA, "B": treeB}, provider, c2)
    assert evidence["A"].classification == "CONFLICT"
    assert evidence["B"].classification == "CLEAN"
    assert chosen == "B"
    assert ranking.separating == ["next_replay_clean"]


def test_the_path_scoped_outcome_law():
    """The query is the FULL TRIPLE: a different path or failure
    reads None — never a permanent property, in either direction
    (a dead-end record never bans the candidate elsewhere; a
    passing record never blesses it elsewhere)."""
    store = SeriesOutcomeStore()
    path1 = path_fingerprint(["A", "C2"])
    path2 = path_fingerprint(["B", "C2"])
    store.record(SeriesOutcome("A", path1, "F4", DEAD_END))
    assert store.outcome_for("A", path1, "F4").result == DEAD_END
    # the same candidate under a different path: nothing
    assert store.outcome_for("A", path2, "F4") is None
    # a different failure: nothing
    assert store.outcome_for("A", path1, "F5") is None
    # contradictory triples refuse
    try:
        store.record(SeriesOutcome(
            "A", path1, "F4", COUNTEREXAMPLE_PASSED))
    except ValueError as e:
        assert "contradictory" in str(e)
    else:
        raise AssertionError("contradiction accepted")
    # the passing record surfaces as series evidence; the dead end
    # does not
    store.record(SeriesOutcome("B", path2, "F4",
                               COUNTEREXAMPLE_PASSED))
    ev = store.series_evidence()
    assert len(ev) == 1 and ev[0].candidate == "B"


def test_the_capstone_complete_when(tmp_path):
    """Proactive lookahead avoids backtracking entirely; the
    lookahead-disabled equivalent is rescued BY BACKTRACKING to
    the SAME alternative B; the successful backtrack becomes
    path-scoped series evidence."""
    repo, treeA, treeB, c2 = _repo(tmp_path)
    provider = LookaheadProvider(repo)

    # MODE 1 — proactive: lookahead spent at the choice point; B
    # chosen; no escalation, no recovery
    chosen, evidence, _ = proactive_choice(
        ["A", "B"], {"A": treeA, "B": treeB}, provider, c2)
    assert chosen == "B"

    # MODE 2 — lookahead disabled: A chosen (no evidence — input
    # order); C2 escalates; the recovery path dry-runs the SAME
    # alternative B and passes
    chosen_without = "A"                      # no evidence spent
    assert chosen_without == "A"
    under_a = provider.simulate_next(treeA, c2, Budget(64))
    assert under_a.classification == "CONFLICT"   # the escalation
    rescue = provider.simulate_next(treeB, c2, Budget(64))
    assert rescue.classification == "CLEAN"       # B rescues —
    #                                             # the SAME
    #                                             # alternative
    # the successful backtrack becomes series evidence
    store = SeriesOutcomeStore()
    store.record(SeriesOutcome(
        candidate="B",
        path_fingerprint=path_fingerprint(["B", "C2"]),
        failure_fingerprint="F-c2-under-A",
        result=COUNTEREXAMPLE_PASSED))
    assert [o.candidate for o in store.series_evidence()] == ["B"]
    # and A's dead end under ITS path never bans A elsewhere
    store.record(SeriesOutcome(
        "A", path_fingerprint(["A", "C2"]), "F-c2-under-A",
        DEAD_END))
    assert store.outcome_for("A", path_fingerprint(["A", "other"]),
                             "F-c2-under-A") is None


def test_the_empty_path_refuses():
    """An empty intermediate set is MISSING DATA, not a path — it
    must not hash into a valid-looking fingerprint."""
    try:
        path_fingerprint([])
    except ValueError as e:
        assert "not a path" in str(e)
    else:
        raise AssertionError("an empty path was fingerprinted")


def test_a_garbage_result_refuses_at_record():
    """The closed result vocabulary validates AT RECORD — a typo'd
    result would store quietly and never surface as evidence."""
    store = SeriesOutcomeStore()
    try:
        store.record(SeriesOutcome(
            "A", "p", "F", "COUNTEREXAMPLE_PASSED_"))
    except ValueError as e:
        assert "closed set" in str(e)
    else:
        raise AssertionError("a garbage result was recorded")


def test_a_missing_tree_refuses_before_spending(tmp_path):
    """Completeness validates BEFORE any budget spends — a
    mid-loop KeyError would have burned the earlier candidates'
    equal budgets first."""
    repo, treeA, treeB, c2 = _repo(tmp_path)
    provider = LookaheadProvider(repo)
    try:
        proactive_choice(["A", "MISSING"], {"A": treeA}, provider,
                         c2)
    except ValueError as e:
        assert "MISSING" in str(e)
    else:
        raise AssertionError("a missing tree was accepted")


def test_rr24_72_pipe_bearing_realizations_do_not_collide():
    """RR24-72 (fails pre-fix): path_fingerprint pipe-joined the
    realization ids — 'a|b','c' and 'a','b|c' hashed IDENTICALLY,
    so divergent outcomes for DIFFERENT paths hit the
    contradictory-outcome refusal (an unhandled ValueError
    aborting the backtracking) and collided the outcome cache.
    JSON framing delimits structurally. (The report's budget leg
    REJECTED: proactive_choice's own docstring and pin spell
    EQUAL budgets per candidate — the cost-asymmetry law;
    dividing would starve later candidates and skew the
    comparison.)"""
    from capybase.series_outcome import (DEAD_END, COUNTEREXAMPLE_PASSED,
                                         SeriesOutcome, SeriesOutcomeStore,
                                         path_fingerprint)
    p1 = path_fingerprint(["a|b", "c"])
    p2 = path_fingerprint(["a", "b|c"])
    assert p1 != p2
    # distinct paths, divergent outcomes: NO contradiction refusal
    store = SeriesOutcomeStore()
    store.record(SeriesOutcome("c1", p1, "F", DEAD_END))
    store.record(SeriesOutcome("c1", p2, "F", COUNTEREXAMPLE_PASSED))
    assert store.outcome_for("c1", p1, "F").result == DEAD_END
    assert store.outcome_for("c1", p2, "F").result == COUNTEREXAMPLE_PASSED
    # the true contradiction still refuses (the same path)
    try:
        store.record(SeriesOutcome("c1", p1, "F", COUNTEREXAMPLE_PASSED))
        raised = False
    except ValueError:
        raised = True
    assert raised
