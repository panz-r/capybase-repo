"""M9 / SA10 (S29-313f, M9-L): candidate portfolio adjudication
— behavioral probes decide deterministically when candidates
tie structurally (B preserves both wins); a deterministic
winner needs no model call.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from corpus._gitshim import git
from capybase.adjudicate import (
    Adjudication,
    AdjudicationReport,
    CandidateVerdicts,
    adjudicate,
    decide,
)
from capybase.differ import LossShape
from capybase.git_backend import GitBackend
from capybase.semantic_assurance import BehaviorVersion
from capybase.semantic_probes import ProbeSpec

P = LossShape.PRESERVED
RL = LossShape.REPLAY_BEHAVIOR_LOST
AL = LossShape.AGREED_BEHAVIOR_LOST
NR = LossShape.NOT_RELATABLE


def test_decision_table():
    """The pure decision: the three-part key (total losses,
    agreed losses, not-relatable) with a UNIQUE minimum winning
    and everything else tying — order-independent, explainable,
    and honest about a winner that still carries losses."""
    # the registration's literal case: B preserves both wins
    report = decide([CandidateVerdicts("A", (RL, P)),
                     CandidateVerdicts("B", (P, P)),
                     CandidateVerdicts("C", (P, AL))])
    assert report.decision is Adjudication.WINNER
    assert report.winner == "B"

    # an AGREED loss is the worst single loss at equal totals
    assert decide([CandidateVerdicts("A", (RL,)),
                   CandidateVerdicts("C", (AL,))]).winner == "A"

    # proven-clean beats unknown-clean (a flaky profile may be
    # hiding its losses behind UNKNOWN probes)
    assert decide([CandidateVerdicts("flaky", (NR, NR, P)),
                   CandidateVerdicts("proven", (P, P, P))]) \
        .winner == "proven"

    # a true tie is the model chooser's case, named as such
    tie = decide([CandidateVerdicts("A", (P,)),
                  CandidateVerdicts("B", (P,))])
    assert tie.decision is Adjudication.TIE
    assert tie.winner == ""
    assert "no candidate is distinguished" in tie.reason

    # best of the field still carrying losses — named, blessed
    # never
    least_bad = decide([CandidateVerdicts("A", (RL, RL)),
                        CandidateVerdicts("B", (RL,))])
    assert least_bad.winner == "B"
    assert "still carrying" in least_bad.reason

    # order independence, reason included
    a = decide([CandidateVerdicts("A", (RL,)),
                CandidateVerdicts("B", (P,))])
    b = decide([CandidateVerdicts("B", (P,)),
                CandidateVerdicts("A", (RL,))])
    assert a.winner == b.winner == "B"
    assert a.reason == b.reason

    with pytest.raises(ValueError, match="empty portfolio"):
        decide([])
    # duplicate labels are a producer bug — one label, one
    # profile (the tie path would otherwise answer "['A', 'A']")
    with pytest.raises(ValueError, match="duplicate candidate"):
        decide([CandidateVerdicts("A", (P,)),
                CandidateVerdicts("A", (RL,))])
    # a zero-evidence stream ties honestly: no probe, no
    # authority, no winner
    no_evidence = decide([CandidateVerdicts("A", ()),
                          CandidateVerdicts("B", ())])
    assert no_evidence.decision is Adjudication.TIE


def _oid(repo, *args):
    return subprocess.run(["git", *args], cwd=repo,
                          capture_output=True, text=True,
                          check=True).stdout.strip()


@pytest.fixture
def portfolio_repo():
    """S: f=1, h=0. R (the replay): f=2, h=5. T (the target):
    f=1, h=5. The portfolio: A is the fumble (its tree IS the
    target's — keeps f=1, loses the replay; the auto-rebase
    failure mode is literally 'look like main'); B preserves
    both (its tree IS the replay's, the trivially-correct merge
    here); C keeps f=2 but breaks the agreed h. The recurring
    fixture lesson applied: a candidate identical to an anchor
    uses the anchor's oid — there is nothing to commit on a
    fumbled branch."""
    repo = Path(subprocess.run(
        ["mktemp", "-d"], capture_output=True, text=True,
        check=True).stdout.strip())
    git(repo, "init", "-q", "-b", "main")
    (repo / "m.py").write_text(
        "def f():\n    return 1\n\ndef h():\n    return 0\n")
    (repo / "pf.py").write_text("import m\nprint(m.f())\n")
    (repo / "ph.py").write_text("import m\nprint(m.h())\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "S")
    s = _oid(repo, "rev-parse", "HEAD")
    git(repo, "checkout", "-q", "-b", "feat")
    (repo / "m.py").write_text(
        "def f():\n    return 2\n\ndef h():\n    return 5\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "R")
    r = _oid(repo, "rev-parse", "HEAD")
    git(repo, "checkout", "-q", "main")
    (repo / "m.py").write_text(
        "def f():\n    return 1\n\ndef h():\n    return 5\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "T")
    t = _oid(repo, "rev-parse", "HEAD")
    git(repo, "checkout", "-q", "-b", "candC", "main")
    (repo / "m.py").write_text(
        "def f():\n    return 2\n\ndef h():\n    return 0\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "C: breaks the agreed h")
    c = _oid(repo, "rev-parse", "HEAD")
    return {"repo": repo, "git": GitBackend(repo),
            "versions": {BehaviorVersion.SOURCE: s,
                         BehaviorVersion.REPLAY: r,
                         BehaviorVersion.TARGET: t},
            "candidates": {"A": t, "B": r, "C": c}}


def _spec(probe_id, script, focus):
    return ProbeSpec(probe_id=probe_id,
                     command=(sys.executable, script),
                     cwd_rel="", focus=focus, input_value=None,
                     input_class="none",
                     origin_kind="type_constraint", provenance="",
                     region="", detail="")


def test_b_preserves_both_wins(portfolio_repo):
    """The registration's story end to end on a real repo: the
    probe stream (f and h) against S/R/T plus each candidate
    through SA9's driver; B wins with zero losses; A's
    counterexample names the lost replay, C's the broken
    agreement — the losers' evidence is the winner's audit."""
    report = adjudicate(
        portfolio_repo["git"],
        [_spec("pr-f", "pf.py", "f"),
         _spec("pr-h", "ph.py", "h")],
        versions=portfolio_repo["versions"],
        candidates=portfolio_repo["candidates"])
    assert report.decision is Adjudication.WINNER
    assert report.winner == "B"
    profiles = {c.candidate: c for c in report.candidates}
    assert profiles["A"].shapes == (RL, P)
    assert profiles["B"].shapes == (P, P)
    assert profiles["C"].shapes == (P, AL)
    assert profiles["A"].losses_by_shape() == \
        {"replay_behavior_lost": 1}
    (cx_f, cx_h) = report.counterexamples
    assert cx_f.involved_entities == ("f",)
    assert cx_f.classification.value == "replay_only"
    assert cx_h.involved_entities == ("h",)
    assert cx_h.classification.value == "both_agree"
    # the store roundtrip, candidates and counterexamples whole
    rt = AdjudicationReport.from_dict(
        json.loads(json.dumps(report.to_dict())))
    assert rt.decision == report.decision
    assert rt.winner == report.winner
    assert rt.candidates == report.candidates
    assert rt.counterexamples == report.counterexamples


def test_tie_and_gates(portfolio_repo):
    """Two identical clean candidates tie (the model chooser's
    case); the producer gates raise; a missing S/R/T anchor
    surfaces SA9's anchor check."""
    pr = portfolio_repo
    probes = [_spec("pr-f", "pf.py", "f")]
    report = adjudicate(pr["git"], probes,
                        versions=pr["versions"],
                        candidates={"B1": pr["candidates"]["B"],
                                    "B2": pr["candidates"]["B"]})
    assert report.decision is Adjudication.TIE
    assert report.winner == ""

    with pytest.raises(ValueError, match="empty portfolio"):
        adjudicate(pr["git"], probes, versions=pr["versions"],
                   candidates={})
    with pytest.raises(ValueError, match="supplies the "
                                         "candidate side"):
        adjudicate(
            pr["git"], probes,
            versions={**pr["versions"],
                      BehaviorVersion.CANDIDATE:
                          pr["candidates"]["A"]},
            candidates={"A": pr["candidates"]["A"]})
    stripped = {k: v for k, v in pr["versions"].items()
                if k is not BehaviorVersion.REPLAY}
    with pytest.raises(ValueError, match="four version anchors"):
        adjudicate(pr["git"], probes, versions=stripped,
                   candidates={"A": pr["candidates"]["A"]})

    # the closed vocabularies reject garbled entries
    with pytest.raises(ValueError, match="LossShape"):
        CandidateVerdicts.from_dict(
            {"candidate": "x", "shapes": ["mostly_lost"]})
    with pytest.raises(ValueError, match="string 'candidate'"):
        CandidateVerdicts.from_dict({"shapes": []})
    with pytest.raises(ValueError, match="'decision'"):
        AdjudicationReport.from_dict({"reason": "no decision"})

    # the review's store findings: reason/winner must be
    # strings, and the decision/winner pair must be CONSISTENT
    # (a winner names its candidate; a tie never does)
    with pytest.raises(ValueError, match="reason must be"):
        AdjudicationReport.from_dict(
            {"decision": "winner", "reason": 7, "winner": "A"})
    with pytest.raises(ValueError, match="inconsistent"):
        AdjudicationReport.from_dict(
            {"decision": "winner", "reason": "r", "winner": ""})
    with pytest.raises(ValueError, match="inconsistent"):
        AdjudicationReport.from_dict(
            {"decision": "tie", "reason": "r", "winner": "A"})
    ok = AdjudicationReport.from_dict(
        {"decision": "winner", "reason": "r", "winner": "B"})
    assert ok.winner == "B"


def test_one_shot_iterator_stream(portfolio_repo):
    """The review's headline find: a ONE-SHOT iterator (a
    generator of ranked probes) consumed per candidate gave the
    first candidate the evidence and every later one an EMPTY
    stream — a spurious tie that threw away a deterministic
    winner. The stream is materialized once; the generator
    path crowns the preserving candidate."""
    pr = portfolio_repo

    def ranked():
        yield _spec("pr-f", "pf.py", "f")

    report = adjudicate(pr["git"], ranked(),
                        versions=pr["versions"],
                        candidates={"B": pr["candidates"]["B"],
                                    "A": pr["candidates"]["A"]})
    assert report.decision is Adjudication.WINNER
    assert report.winner == "B"


def test_rr15_17_duplicate_witness_ids_deduped(portfolio_repo):
    """RR15-17 (fails pre-fix): two candidates failing the same probe
    with the same observable violation produce CONTENT-DERIVED
    counterexample ids that collide — adjudicate() concatenated them
    blindly, and cegis_gate's one-id-one-witness law (the store
    integrity guard) then RAISED ValueError on the report's own
    witnesses. The extension dedups by counterexample_id (first
    stands — the second is the same evidence twice)."""
    from capybase.cegis import cegis_gate
    pr = portfolio_repo
    probes = [_spec("pr-f", "pf.py", "f"), _spec("pr-h", "ph.py", "h")]
    # two candidates failing the SAME probe with the same observable
    report = adjudicate(pr["git"], probes, versions=pr["versions"],
                        candidates={"A1": pr["candidates"]["A"],
                                    "A2": pr["candidates"]["A"]})
    assert report.counterexamples
    ids = [cx.counterexample_id for cx in report.counterexamples]
    assert len(ids) == len(set(ids)), ids
    # the deduped witnesses pass the gate's one-id-one-witness law
    cegis_gate(pr["git"], list(report.counterexamples),
               versions={**pr["versions"],
                         BehaviorVersion.CANDIDATE:
                             pr["candidates"]["A"]},
               candidate_oid=pr["candidates"]["A"])


def test_rr17_51_the_winners_residual_is_not_the_losers_evidence(
        portfolio_repo):
    """RR17-51 (fails pre-fix): the report collected counterexamples
    from EVERY candidate including the one decide picks — the
    winner's accepted residual losses rode the CEGIS channel, and
    the repair loop was told to repair against the evidence of the
    candidate it was just told to keep. The winner is excluded
    post-decide (its losses stay NAMED in the reason — 'best of the
    field, not blessed'); a TIE keeps every label's evidence."""
    pr = portfolio_repo
    repo = pr["repo"]
    # D: fails BOTH probes with observables DISTINCT from the
    # winner's (f=3, h=0) — 2 losses; A (the target fumble: f=1,
    # h passes) has 1 loss and WINS CARRYING its f-loss
    git(repo, "checkout", "-q", "-b", "candD", "main")
    (repo / "m.py").write_text(
        "def f():\n    return 3\n\ndef h():\n    return 0\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "D: loses both, distinct observables")
    d = _oid(repo, "rev-parse", "HEAD")
    probes = [_spec("pr-f", "pf.py", "f"), _spec("pr-h", "ph.py", "h")]
    report = adjudicate(
        pr["git"], probes, versions=pr["versions"],
        candidates={"D": d, "A": pr["candidates"]["A"]})
    assert report.decision is Adjudication.WINNER
    assert report.winner == "A"            # A carries its RL on f
    # ONLY the loser's evidence rides the channel: D's f (f=3) and
    # D's h — the winner's own f-loss (f=1) must NOT (pre-fix it
    # rode beside D's, three witnesses for the repair loop)
    f_cxs = [cx for cx in report.counterexamples
             if cx.involved_entities == ("f",)]
    assert len(report.counterexamples) == 2   # pre-fix: 3
    assert len(f_cxs) == 1                      # pre-fix: 2
    # the surviving f-witness is D's, never the winner's: its id
    # matches D-alone's f-counterexample and not A-alone's (the
    # ids are content-derived — f=3 vs f=1 observables differ)
    d_alone = adjudicate(pr["git"], probes, versions=pr["versions"],
                         candidates={"D": d, "B": pr["candidates"]["B"]})
    a_alone = adjudicate(pr["git"], probes, versions=pr["versions"],
                         candidates={"A": pr["candidates"]["A"],
                                     "B": pr["candidates"]["B"]})
    d_f = {cx.counterexample_id for cx in d_alone.counterexamples
           if cx.involved_entities == ("f",)}
    a_f = {cx.counterexample_id for cx in a_alone.counterexamples
           if cx.involved_entities == ("f",)}
    assert d_f and a_f and d_f != a_f
    assert f_cxs[0].counterexample_id in d_f      # D's evidence
    assert f_cxs[0].counterexample_id not in a_f  # never A's
    # the winner's residual is still NAMED in the reason (the audit)
    assert "A" in report.reason

    # a TIE (no winner) keeps every label's evidence — identical
    # candidates tie, and the channel still carries their losses
    tie = adjudicate(
        pr["git"], probes, versions=pr["versions"],
        candidates={"A1": pr["candidates"]["A"],
                    "A2": pr["candidates"]["A"]})
    assert tie.decision is Adjudication.TIE
    assert not tie.winner              # '' on a tie — no one stands
    assert {cx.involved_entities[0]
            for cx in tie.counterexamples} == {"f"}


def test_rr20_63_top_k_buys_distinct_probes(portfolio_repo):
    """RR20-63 (fails pre-fix: the slice-then-dedup starved the
    budget — top_k=4 over [dup,dup,p1,p2,p3] bought TWO distinct
    probes while p3 waited; RR19-12's disease in the adjudication
    seat): dedup first, cap after."""
    pr = portfolio_repo
    specs = [_spec("dup", "probe.py", "f"),
             _spec("dup", "probe.py", "f"),
             _spec("p1", "probe.py", "f"),
             _spec("p2", "const.py", "f"),
             _spec("p3", "const.py", "f")]
    report = adjudicate(pr["git"], iter(specs), versions=pr["versions"],
                        candidates=pr["candidates"], top_k=4)
    # the verdicts' shapes ride in STREAM order — the probe set each
    # candidate saw is observable through the run count (the verdict
    # carries shapes; dedup-first means 4 DISTINCT probes ran)
    shapes = [len(c.shapes) for c in report.candidates]
    assert all(n == 4 for n in shapes), shapes


def test_rr20_63_zero_cap_buys_nothing(portfolio_repo):
    """The zero-cap law (a896532's own) in the adjudication seat."""
    pr = portfolio_repo
    report = adjudicate(pr["git"], iter([_spec("z", "probe.py", "f")]),
                        versions=pr["versions"],
                        candidates=pr["candidates"], top_k=0)
    assert all(len(c.shapes) == 0 for c in report.candidates)


def test_rr24_49_unkeyed_probes_do_not_collapse_into_one_sentinel():
    """RR24-49 (fails pre-fix): the in-stream dedup keyed every
    probe lacking a probe_id as None — the first unkeyed probe
    seeded the sentinel and every LATER unkeyed probe read as its
    duplicate (probe pre-fix through the real adjudicate: two
    distinct unkeyed probes, ONE fed to the differential run).
    An unkeyed probe dedups only against ITSELF; production
    ProbeSpecs validate a real string probe_id and never take
    this leg."""
    from types import SimpleNamespace
    from unittest.mock import patch
    from capybase.adjudicate import adjudicate
    from capybase.semantic_assurance import BehaviorVersion

    captured = {}

    def fake_run(git, probes, **kw):
        captured["probes"] = list(probes)
        return SimpleNamespace(records=[], candidates=[])

    versions = {v: "oid" for v in BehaviorVersion
                if v is not BehaviorVersion.CANDIDATE}
    p1 = SimpleNamespace(probe_id=None, name="a")
    p2 = SimpleNamespace(probe_id=None, name="b")
    with patch("capybase.adjudicate.differential_run", fake_run):
        adjudicate(None, [p1, p2], versions=versions,
                   candidates={"c1": "x", "c2": "y"}, top_k=8)
    assert [p.name for p in captured["probes"]] == ["a", "b"]

    # keyed duplicates still collapse; the SAME unkeyed object
    # twice still collapses (self-identity); distinct keys flow
    with patch("capybase.adjudicate.differential_run", fake_run):
        adjudicate(None, [
            SimpleNamespace(probe_id="k", name="k1"),
            SimpleNamespace(probe_id="k", name="k1b"),
            p1, p1], versions=versions,
            candidates={"c1": "x", "c2": "y"}, top_k=8)
    assert [p.name for p in captured["probes"]] == ["k1", "a"]


def test_review_catch_empty_string_probe_ids_do_not_collapse():
    """RR24-49 review catch (fails pre-catch): probe_id='' passes
    ProbeSpec validation (a string, not a non-empty one), and the
    dedup keyed on it — every empty-id probe collapsed into ONE
    sentinel, the original disease in miniature for the ''
    spelling. An empty id is unkeyed: distinct probes flow, the
    same object twice still collapses."""
    from types import SimpleNamespace
    from unittest.mock import patch
    from capybase.adjudicate import adjudicate
    from capybase.semantic_assurance import BehaviorVersion

    captured = {}

    def fake_run(git, probes, **kw):
        captured["probes"] = list(probes)
        return SimpleNamespace(records=[], candidates=[])

    versions = {v: "oid" for v in BehaviorVersion
                if v is not BehaviorVersion.CANDIDATE}
    p1 = SimpleNamespace(probe_id="", name="a")
    p2 = SimpleNamespace(probe_id="", name="b")
    with patch("capybase.adjudicate.differential_run", fake_run):
        adjudicate(None, [p1, p2], versions=versions,
                   candidates={"c1": "x", "c2": "y"}, top_k=8)
    assert [p.name for p in captured["probes"]] == ["a", "b"]
    with patch("capybase.adjudicate.differential_run", fake_run):
        adjudicate(None, [p1, p1], versions=versions,
                   candidates={"c1": "x", "c2": "y"}, top_k=8)
    assert [p.name for p in captured["probes"]] == ["a"]
