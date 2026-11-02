"""M9 / SA19 (S29-313f, M9-X): historical-resolution
comparison — C != the historical H is not automatically wrong;
run the probes against BOTH; the evaluator is four kinds of
evidence, not one golden-file metric.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from corpus._gitshim import git
from capybase.differ import LossShape
from capybase.git_backend import GitBackend
from capybase.historical import (
    ComparisonReport,
    Finding,
    ProbePair,
    compare_with_history,
)
from capybase.semantic_assurance import BehaviorVersion
from capybase.semantic_probes import ProbeSpec

P = LossShape.PRESERVED
RL = LossShape.REPLAY_BEHAVIOR_LOST
AL = LossShape.AGREED_BEHAVIOR_LOST
NR = LossShape.NOT_RELATABLE


def test_the_finding_table():
    """The names say who PRESERVED and who LOST — the build's
    live probe caught the two branches inverted and this table
    pins every shape, including the not-relatable boundary (no
    authority is not a loss)."""
    cases = [
        (P, RL, Finding.C_PRESERVES_H_LOSES),   # the headline
        (RL, P, Finding.H_PRESERVES_C_LOSES),
        (RL, RL, Finding.EQUIVALENT),
        (AL, AL, Finding.EQUIVALENT),
        (P, P, Finding.BOTH_CLEAN),
        (RL, AL, Finding.BOTH_LOSE),
        (AL, RL, Finding.BOTH_LOSE),
        # the not-relatable boundary: no authority is not a
        # loss, so a one-sided loss still names its side
        (NR, P, Finding.BOTH_CLEAN),
        (P, NR, Finding.BOTH_CLEAN),
        (NR, RL, Finding.C_PRESERVES_H_LOSES),
        (RL, NR, Finding.H_PRESERVES_C_LOSES),
        (NR, NR, Finding.BOTH_CLEAN),
    ]
    for c, h, want in cases:
        assert ProbePair("p", c, h).finding is want, \
            (c.value, h.value)


def _oid(repo, *args):
    return subprocess.run(["git", *args], cwd=repo,
                          capture_output=True, text=True,
                          check=True).stdout.strip()


@pytest.fixture
def history_repo():
    """S: f=1. R: f=2 (the replay-only contribution). T: g
    added. The historical H is a HAND-merge that dropped the
    replay's behavior (= T's tree); the candidate C kept it
    (= R's tree) — the registration's headline: the golden
    file flags C, the behavioral evidence favors C."""
    repo = Path(subprocess.run(
        ["mktemp", "-d"], capture_output=True, text=True,
        check=True).stdout.strip())
    git(repo, "init", "-q", "-b", "main")
    (repo / "m.py").write_text("def f():\n    return 1\n")
    (repo / "probe.py").write_text("import m\nprint(m.f())\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "S")
    git(repo, "checkout", "-q", "-b", "feat")
    (repo / "m.py").write_text("def f():\n    return 2\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "R")
    git(repo, "checkout", "-q", "main")
    (repo / "g.py").write_text("G = 1\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "T")
    return {"repo": repo, "git": GitBackend(repo),
            "versions": {
                BehaviorVersion.SOURCE: _oid(
                    repo, "rev-parse", "main~1"),
                BehaviorVersion.REPLAY: _oid(
                    repo, "rev-parse", "feat"),
                BehaviorVersion.TARGET: _oid(
                    repo, "rev-parse", "main")},
            "historical": _oid(repo, "rev-parse", "main"),
            "candidate": _oid(repo, "rev-parse", "feat")}


def _probe():
    return ProbeSpec(probe_id="pr-f",
                     command=(sys.executable, "probe.py"),
                     cwd_rel="", focus="f", input_value=None,
                     input_class="none",
                     origin_kind="type_constraint",
                     provenance="", region="", detail="")


def test_the_golden_file_disagrees(history_repo):
    """The registration's headline, live: the candidate kept
    the behavior the historical hand-merge dropped — the
    golden-file metric flags C, the behavioral evidence favors
    C — and the evaluator carries FOUR rows, the semantic one
    computed from the probe pairs."""
    pr = history_repo
    report = compare_with_history(
        pr["git"], [_probe()], versions=pr["versions"],
        candidate_oid=pr["candidate"],
        historical_oid=pr["historical"],
        similarity="0.62 (below the historical answer)",
        build_test="both compile",
        obligations="both satisfy the structural set")
    assert [(p.c_shape, p.h_shape)
            for p in report.probe_pairs] == [(P, RL)]
    assert report.findings == {"c_preserves_h_loses": 1}
    assert report.golden_file_disagrees is True
    assert len(report.counterexamples_h) == 1   # H's loss
    assert report.counterexamples_c == ()       # C kept it
    evaluator = report.to_dict()["evaluator"]
    assert set(evaluator) == {"historical_similarity",
                              "build_test",
                              "obligation_preservation",
                              "semantic_witnesses"}
    assert evaluator["semantic_witnesses"] == \
        {"c_preserves_h_loses": 1}
    # the strict roundtrip: the pairs and both CX sets whole
    d = report.to_dict()
    assert d["probes"][0]["finding"] == \
        "c_preserves_h_loses"
    assert json.dumps(d)     # serializable whole
    rt = ComparisonReport.from_dict(
        json.loads(json.dumps(d)))
    assert rt == report
    assert rt.golden_file_disagrees is True

    # a TAMPERED stored finding (the shapes say preserved-vs-
    # lost, the row claims both_clean) is rejected, not carried
    d["probes"][0]["finding"] = "both_clean"
    with pytest.raises(ValueError, match="does not agree"):
        ComparisonReport.from_dict(d)
    d = report.to_dict()
    del d["probes"][0]["h"]
    with pytest.raises(ValueError, match="required field"):
        ComparisonReport.from_dict(d)
    d = report.to_dict()
    d["evaluator"]["build_test"] = 7
    with pytest.raises(ValueError, match="must be a string"):
        ComparisonReport.from_dict(d)
    with pytest.raises(ValueError, match="LossShape"):
        ProbePair.from_dict({"probe_id": "p", "c": "preserved",
                             "h": "mostly_fine"})


def test_the_mirror_and_the_collision(history_repo):
    """The mirror (H kept, C lost — a real finding against C),
    and the same-tree collision (a comparison against itself
    teaches nothing)."""
    pr = history_repo

    mirror = compare_with_history(
        pr["git"], [_probe()], versions=pr["versions"],
        candidate_oid=pr["historical"],
        historical_oid=pr["candidate"])
    assert mirror.findings == {"h_preserves_c_loses": 1}
    assert mirror.golden_file_disagrees is False
    assert len(mirror.counterexamples_c) == 1

    with pytest.raises(ValueError, match="same tree"):
        compare_with_history(
            pr["git"], [_probe()], versions=pr["versions"],
            candidate_oid=pr["candidate"],
            historical_oid=pr["candidate"])

    stripped = {k: v for k, v in pr["versions"].items()
                if k is not BehaviorVersion.TARGET}
    with pytest.raises(ValueError, match="anchor"):
        compare_with_history(
            pr["git"], [_probe()], versions=stripped,
            candidate_oid=pr["candidate"],
            historical_oid=pr["historical"])


def test_rr16_61_generator_probes_and_asymmetric_runs(history_repo):
    """RR16-61: a GENERATOR probes stream (streaming discovery is the
    natural shape) exhausted on the first _one_run — the historical
    run saw an empty stream, h_by_probe was {}, and the pair walk
    KeyError'd on the first record, crashing the comparison and
    losing its telemetry. Probes materialize ONCE now; and a probe
    with no historical counterpart (diverged/failed on one side) is
    a probe without a pair, not a crash."""
    pr = history_repo
    probe_list = [_probe()]
    # the victim leg: a generator, not a list (pre-fix: KeyError)
    report = compare_with_history(
        pr["git"], (p for p in probe_list), versions=pr["versions"],
        candidate_oid=pr["candidate"],
        historical_oid=pr["historical"])
    assert [(p.c_shape, p.h_shape)
            for p in report.probe_pairs] == [(P, RL)]

    # the asymmetric leg: the historical side records nothing for a
    # probe — skipped, no crash (pre-fix: KeyError on the lookup)
    from capybase import historical as H
    real_one_run = H._one_run
    calls = {"n": 0}

    import dataclasses

    def _one_run(git, probes, versions, oid, top_k, timeout):
        calls["n"] += 1
        run = real_one_run(git, probes, versions, oid,
                           top_k, timeout)
        if calls["n"] == 2:          # the historical side
            run = dataclasses.replace(run, records=())
        return run

    import capybase.historical as mod
    orig = mod._one_run
    mod._one_run = _one_run
    try:
        rep2 = compare_with_history(
            pr["git"], list(probe_list), versions=pr["versions"],
            candidate_oid=pr["candidate"],
            historical_oid=pr["historical"])
    finally:
        mod._one_run = orig
    # RR20-09 supersedes the silent drop: the asymmetric pair now
    # RIDES the report stamped NOT_RELATABLE on the missing side (the
    # old inner join truncated it — a probe without a counterpart is
    # a pair, visible, not a hole). No crash either way (RR16-61's law).
    from capybase.differ import LossShape as LS
    assert [(p.c_shape, p.h_shape) for p in rep2.probe_pairs] \
        == [(LS.PRESERVED, LS.NOT_RELATABLE)]
    assert rep2.findings == {"both_clean": 1}


def test_rr20_09_unilateral_records_pair_symmetrically(history_repo):
    """RR20-09 (fails pre-fix: the H-only probe vanished — the inner
    join walked c_run.records only): a probe that executed on ONE
    side (timeout/crash/divergence on the other) keeps its pair, the
    missing side stamped NOT_RELATABLE per the SA19 boundary law (no
    authority is not a loss; a one-sided loss still names its side).
    The report can no longer score 100% parity over the survivors of
    a candidate that crashed half the probes."""
    import dataclasses
    from capybase import historical as H
    from capybase.differ import LossShape as LS

    pr = history_repo
    probes = [_probe(),
              dataclasses.replace(_probe(), probe_id="pr-only-h")]
    real_one_run = H._one_run
    calls = {"n": 0}

    def _one_run(git, pl, versions, oid, top_k, timeout):
        calls["n"] += 1
        run = real_one_run(git, pl, versions, oid, top_k, timeout)
        if calls["n"] == 1:          # the CANDIDATE side
            run = dataclasses.replace(
                run, records=tuple(
                    r for r in run.records
                    if r.probe_id != "pr-only-h"))
        return run

    orig = H._one_run
    H._one_run = _one_run
    try:
        rep = compare_with_history(
            pr["git"], probes, versions=pr["versions"],
            candidate_oid=pr["candidate"],
            historical_oid=pr["historical"])
    finally:
        H._one_run = orig
    by_id = {p.probe_id: (p.c_shape, p.h_shape)
             for p in rep.probe_pairs}
    # the fixture probe replays pr-f's shapes: H recorded a REPLAY
    # loss — the one-sided loss still names its side (the pinned law)
    assert by_id["pr-only-h"] == (LS.NOT_RELATABLE,
                                  LS.REPLAY_BEHAVIOR_LOST)
    assert rep.findings.get("c_preserves_h_loses") == 2
    # determinism: sorted probe ids
    assert [p.probe_id for p in rep.probe_pairs] == \
        sorted(p.probe_id for p in rep.probe_pairs)


def test_rr20_10_not_relatable_boundary_is_the_pinned_law():
    """RR20-10 DISPOSITIONED — pinned conservative design (SA19's own
    boundary law, b6f0cac): NOT_RELATABLE means NO AUTHORITY, not a
    loss — the abstention doctrine. The blueprint would fabricate
    losses the evidence does not support (H indeterminate ->
    'H_LOSES' is confidence AUTHORIZING, the exact anti-pattern the
    decision seats' law names) and would read two-unmeasurable as
    EQUIVALENT (verified equivalence from no evidence at all). The
    twelve-shape table above already pins every NR combination; this
    marker makes the RR20-10 disposition greppable."""
    from capybase.differ import LossShape as LS
    assert ProbePair("p", LS.PRESERVED, LS.NOT_RELATABLE).finding \
        is Finding.BOTH_CLEAN
    assert ProbePair("p", LS.NOT_RELATABLE, LS.NOT_RELATABLE).finding \
        is Finding.BOTH_CLEAN


def test_rr26_33_string_anchor_keys_ride_and_config_errors_are_loud():
    """RR26-33 (Leg B adopted — fails pre-fix at the anchor door; Leg A
    REJECTED as previously adjudicated): a JSON round-trip hands back
    STRING anchor keys ({'source': oid, ...}) — the anchor check read
    the caller's complete map as MISSING ('the comparison needs the
    source anchor' with source standing right there). A parseable enum
    VALUE now rides as its member (an unparseable key keeps the
    descriptive anchor error). And misconfiguration is LOUD at the
    door (the function's own style — it raises on missing anchors): a
    non-positive/bool top_k or a non-finite/non-positive timeout
    refuses with its own name instead of crashing a differential run
    downstream.

    LEG A (NOT_RELATABLE → BOTH_CLEAN) is NOT a defect: RR20-10
    adjudicated exactly this claim as the abstention doctrine pinned
    by the twelve-shape table and test_rr20_10's marker — NOT_RELATABLE
    means NO AUTHORITY, not a loss; reading an unmeasurable side as
    LOSING would be confidence AUTHORITING (the decision seats' law),
    and two-unmeasurable as EQUIVALENT would be verified equivalence
    from no evidence at all."""
    import pytest
    from capybase.historical import compare_with_history

    # string anchor keys ride past the anchor door: with NO probes the
    # null git is never touched and the comparison completes (pre-fix:
    # ValueError 'the comparison needs the source anchor' with source
    # standing right there in the map)
    rep = compare_with_history(
        None, [],
        versions={"source": "o1", "replay": "o2", "target": "o3"},
        candidate_oid="a", historical_oid="b")
    assert rep.probe_pairs == ()

    # the door's own errors: config values refuse by name
    for kw, msg in ((dict(top_k=0), "positive int"),
                    (dict(top_k=True), "positive int"),
                    (dict(timeout=float("nan")), "finite positive"),
                    (dict(timeout=-1.0), "finite positive")):
        with pytest.raises(ValueError, match=msg):
            compare_with_history(None, [], versions={},
                                 candidate_oid="a",
                                 historical_oid="b", **kw)
    # a missing anchor still names it (unparseable keys included)
    with pytest.raises(ValueError, match="replay anchor"):
        compare_with_history(None, [],
                             versions={"source": "o1",
                                       "garbage_key": "x"},
                             candidate_oid="a", historical_oid="b")
