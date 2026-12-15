"""M9 / SA9 (S29-313f, M9-G): differential/property fuzzing —
the relationship oracle (the three loss shapes + the fourth SA2
owns), the stream driver over SA8's ranked probes, and the
counterexample candidates any relationship change produces.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from corpus._gitshim import git
from capybase.differ import (
    DifferentialRecord,
    DifferentialReport,
    LossShape,
    diff_observations,
    differential_run,
)
from capybase.git_backend import GitBackend
from capybase.semantic_assurance import (
    BehaviorClass,
    BehaviorObservation,
    BehaviorVector,
    BehaviorVersion,
    ResultKind,
)
from capybase.semantic_probes import ProbeSpec


def _obs(version, normalized):
    return BehaviorObservation(
        probe_id="p", version=version, input_fingerprint="infx",
        result_kind=ResultKind.OUTPUT,
        normalized_observation=normalized,
        raw_observation=BehaviorVector(exit_code=0,
                                       stdout=normalized),
        environment_fingerprint="envf")


def _shape(s, r, t, c) -> LossShape:
    return diff_observations(
        _obs(BehaviorVersion.SOURCE, s),
        _obs(BehaviorVersion.REPLAY, r),
        _obs(BehaviorVersion.TARGET, t),
        _obs(BehaviorVersion.CANDIDATE, c)).shape


def test_the_verdict_table():
    """The registration's three loss shapes + the fourth SA2
    owns + the two non-verdicts — every class of SA2's table
    read through the differ's vocabulary."""
    # S==T != R and C != R: the replayed branch's contribution
    # vanished (the O17 story)
    assert _shape("E", "N", "E", "E") is \
        LossShape.REPLAY_BEHAVIOR_LOST
    assert _shape("E", "N", "E", "N") is LossShape.PRESERVED
    # S==R != T and C != T: the evolved target's contribution
    assert _shape("E", "E", "X", "E") is \
        LossShape.TARGET_BEHAVIOR_LOST
    # R==T and C differs: BOTH histories agree — the strongest
    assert _shape("E", "B", "B", "E") is \
        LossShape.AGREED_BEHAVIOR_LOST
    # S==R==T and C differs: nobody introduced anything
    assert _shape("S", "S", "S", "C") is \
        LossShape.UNCHANGED_BEHAVIOR_LOST
    # the honest non-verdicts
    assert _shape("a", "b", "c", "x") is LossShape.NOT_RELATABLE
    inter = diff_observations(
        _obs(BehaviorVersion.SOURCE, "a"),
        _obs(BehaviorVersion.REPLAY, "b"),
        _obs(BehaviorVersion.TARGET, "c"),
        _obs(BehaviorVersion.CANDIDATE, "x"))
    assert inter.classification.semantic_residual is True

    def unk(version):
        return BehaviorObservation(
            probe_id="p", version=version,
            input_fingerprint="infx",
            result_kind=ResultKind.UNKNOWN,
            normalized_observation="u",
            raw_observation=BehaviorVector(exit_code=-2),
            environment_fingerprint="envf")

    verdict = diff_observations(*(unk(v)
                                  for v in BehaviorVersion))
    assert verdict.shape is LossShape.NOT_RELATABLE
    assert verdict.classification.classification \
        is BehaviorClass.UNKNOWN

    # mixed probe observations raise (SA2's identity check
    # rides through — the differ never launders)
    with pytest.raises(ValueError, match="ONE probe"):
        diff_observations(
            BehaviorObservation(
                probe_id="OTHER",
                version=BehaviorVersion.SOURCE,
                input_fingerprint="infx",
                result_kind=ResultKind.OUTPUT,
                normalized_observation="a",
                raw_observation=BehaviorVector(0, "a"),
                environment_fingerprint="envf"),
            _obs(BehaviorVersion.REPLAY, "b"),
            _obs(BehaviorVersion.TARGET, "c"),
            _obs(BehaviorVersion.CANDIDATE, "d"))


def _oid(repo, *args):
    return subprocess.run(["git", *args], cwd=repo,
                          capture_output=True, text=True,
                          check=True).stdout.strip()


@pytest.fixture
def o17_repo():
    """S/R/T/C with a REAL replay-only contribution the
    candidate fumbles: f() is 1 in S and T, 2 in R, and the
    candidate keeps 1 (the behavior the replay introduced is
    lost). The repository is the fixture's to remove once the
    test is done."""
    repo = Path(subprocess.run(
        ["mktemp", "-d"], capture_output=True, text=True,
        check=True).stdout.strip())
    try:
        yield _build_o17_repo(repo)
    finally:
        shutil.rmtree(repo, ignore_errors=True)


def _build_o17_repo(repo: Path) -> dict:
    git(repo, "init", "-q", "-b", "main")
    (repo / "m.py").write_text("def f():\n    return 1\n")
    (repo / "probe.py").write_text("import m\nprint(m.f())\n")
    (repo / "const.py").write_text("print(7)\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "S")
    s = _oid(repo, "rev-parse", "HEAD")
    git(repo, "checkout", "-q", "-b", "feat")
    (repo / "m.py").write_text("def f():\n    return 2\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "R")
    r = _oid(repo, "rev-parse", "HEAD")
    git(repo, "checkout", "-q", "main")
    (repo / "g.py").write_text("G = 1\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "T")
    t = _oid(repo, "rev-parse", "HEAD")
    git(repo, "checkout", "-q", "-b", "cand", "main")
    (repo / "m.py").write_text(
        "def f():\n    return 1\n# the fumbled candidate\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "C")
    c = _oid(repo, "rev-parse", "HEAD")
    return {"repo": repo, "git": GitBackend(repo),
            "versions": {BehaviorVersion.SOURCE: s,
                         BehaviorVersion.REPLAY: r,
                         BehaviorVersion.TARGET: t,
                         BehaviorVersion.CANDIDATE: c}}


def _spec(probe_id, script, focus="f"):
    return ProbeSpec(probe_id=probe_id,
                     command=(sys.executable, script),
                     cwd_rel="", focus=focus, input_value=None,
                     input_class="none",
                     origin_kind="type_constraint", provenance="",
                     region="", detail="")


def test_end_to_end_replay_lost(o17_repo):
    """The O17 story as a real four-version run: the probe that
    witnesses the lost replay produces a counterexample
    candidate (classification, relation, entity, the command as
    the pre-SA7 reproducer); the constant probe preserves."""
    report = differential_run(
        o17_repo["git"],
        [_spec("pr-lost", "probe.py"),
         _spec("pr-kept", "const.py")],
        versions=o17_repo["versions"])
    assert [rec.shape for rec in report.records] == [
        "replay_behavior_lost", "preserved"]
    assert report.counts == {"replay_behavior_lost": 1,
                             "preserved": 1}
    (cx,) = report.candidates
    assert cx.classification is BehaviorClass.REPLAY_ONLY
    assert cx.expected_relation == "candidate == replay"
    assert cx.involved_entities == ("f",)
    assert cx.minimal_input["command"] == [
        sys.executable, "probe.py"]
    # S==T (same digest), R differs, C matches S — the lost
    # replay, in one line of evidence
    assert cx.source_behavior.normalized \
        == cx.target_behavior.normalized \
        == cx.candidate_behavior.normalized
    assert cx.replay_behavior.normalized \
        != cx.source_behavior.normalized
    assert report.records[0].candidate_id \
        == cx.counterexample_id
    assert report.records[1].candidate_id == ""


def test_top_k_and_anchors(o17_repo):
    """Focused, not coverage-driven: the budget takes the first
    top_k of the ranked order the caller provides; and a
    differential run without all four anchors is meaningless."""
    probes = [_spec("pr-1", "probe.py"),
              _spec("pr-2", "const.py")]
    report = differential_run(o17_repo["git"], probes,
                              versions=o17_repo["versions"],
                              top_k=1)
    assert [r.probe_id for r in report.records] == ["pr-1"]

    stripped = {k: v for k, v in
                o17_repo["versions"].items()
                if k is not BehaviorVersion.CANDIDATE}
    with pytest.raises(ValueError, match="four version anchors"):
        differential_run(o17_repo["git"], probes,
                         versions=stripped)


def test_report_roundtrip_strict(o17_repo):
    """The report is DATA: the JSON roundtrip is exact, and the
    closed vocabularies reject garbled shapes/classes rather
    than carrying them. A truncated row is GARBLED — the
    review's find was a bare KeyError('shape') leaking to the
    caller."""
    report = differential_run(
        o17_repo["git"], [_spec("pr-lost", "probe.py")],
        versions=o17_repo["versions"])
    rt = DifferentialReport.from_dict(report.to_dict())
    assert rt.records == report.records
    assert rt.candidates == report.candidates
    assert rt.counts == report.counts

    d = {"probe_id": "p", "shape": "mostly_lost",
         "classification": "replay_only"}
    with pytest.raises(ValueError, match="LossShape"):
        DifferentialRecord.from_dict(d)
    d = {"probe_id": "p", "shape": "preserved",
         "classification": "sorta_replay"}
    with pytest.raises(ValueError, match="BehaviorClass"):
        DifferentialRecord.from_dict(d)
    with pytest.raises(ValueError,
                       match="required field 'shape'"):
        DifferentialRecord.from_dict({"probe_id": "p"})


def test_stream_gates(o17_repo):
    """The review's two driver finds: a stream with DUPLICATE
    probe ids would emit duplicate audit rows and two candidates
    under ONE counterexample id — rejected, one id one run; and
    an empty focus names NO entity, so the candidate's
    diagnostic falls back to the probe id instead of carrying a
    falsy '' symbol."""
    # RR15-12: duplicate ids DEDUP first-wins — one id still one
    # probe run (the audit-integrity law the raise guarded), but the
    # run no longer aborts when a generator emits repeated ids.
    probes = [_spec("pr-1", "probe.py"),
              _spec("pr-1", "probe.py")]
    report = differential_run(o17_repo["git"], probes,
                              versions=o17_repo["versions"])
    assert len(report.records) == 1
    assert all(r.probe_id == "pr-1" for r in report.records)

    report = differential_run(
        o17_repo["git"], [_spec("pr-nofocus", "probe.py",
                                focus="")],
        versions=o17_repo["versions"])
    (cx,) = report.candidates
    assert cx.involved_entities == ()
    assert cx.to_diagnostic().symbol == "pr-nofocus"


def test_rr15_12_duplicate_probe_ids_dedup_not_crash(o17_repo):
    """RR15-12 (fails pre-fix with ValueError): the uniqueness law
    raised unhandled — a generator emitting repeated ids (test
    discovery, parameter sweeps) aborted the ENTIRE differential run
    and the adjudication pipeline above it. The stream dedups
    first-wins: the probe still runs ONCE (the audit-integrity
    rationale the raise guarded — one id, one run, no duplicate
    rows), and the run proceeds."""
    probes = [_spec("dup-1", "probe.py"), _spec("dup-1", "probe.py"),
              _spec("dup-2", "probe.py")]
    report = differential_run(o17_repo["git"], probes,
                              versions=o17_repo["versions"])
    ids = [r.probe_id for r in report.records]
    assert sorted(ids) == ["dup-1", "dup-2"]


def test_rr19_12_top_k_buys_distinct_probes(o17_repo):
    """RR19-12 leg 1 (fails pre-fix): the stream was sliced to
    top_k BEFORE dedup — duplicates inside the first top_k of the
    ranked stream ate the budget's slots ([A,A,B,B,C,C,D,D] with
    top_k=8 ran FOUR probes while distinct candidates waited
    behind them). Dedup first, cap after: top_k buys top_k
    DISTINCT runs."""
    specs = [_spec("dup", "const.py"), _spec("dup", "const.py"),
             _spec("p1", "probe.py"), _spec("p2", "const.py"),
             _spec("p3", "const.py")]
    report = differential_run(
        o17_repo["git"], iter(specs), versions=o17_repo["versions"],
        top_k=4)
    ids = [r.probe_id for r in report.records]
    assert len(ids) == 4 and len(set(ids)) == 4
    assert ids[0] == "dup"          # the duplicate runs ONCE
    assert {"p1", "p2", "p3"} <= set(ids)


def test_rr19_12_review_zero_cap_runs_nothing(o17_repo):
    """RR19-12 review catch (fails on the round's first-cut fix):
    the cap check sat AFTER the append, so the first distinct probe
    was appended before the break fired — top_k=0 (and negatives,
    clamped by the same max(0, top_k)) ran ONE probe where the old
    slice semantics (probes[:0]) ran none. A zero budget buys
    nothing: no records, no candidates."""
    specs = [_spec("z1", "const.py"), _spec("z2", "probe.py")]
    report = differential_run(
        o17_repo["git"], specs, versions=o17_repo["versions"],
        top_k=0)
    assert report.records == ()
    assert report.candidates == ()
    report_neg = differential_run(
        o17_repo["git"], specs, versions=o17_repo["versions"],
        top_k=-3)
    assert report_neg.records == ()
