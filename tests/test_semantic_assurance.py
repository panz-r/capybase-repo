"""M9 / SA1 (S29-313f, M9-A + M9-S): the BehaviorObservation
record + the four-version executor — the same probe against
S/R/T/C in the session-ODB scratch; deterministic classification;
teardown ALWAYS discards.
"""

from __future__ import annotations

import subprocess
import sys

import pytest

from corpus._gitshim import git
from capybase.semantic_assurance import (
    BehaviorObservation,
    BehaviorVector,
    BehaviorVersion,
    ResultKind,
    _classify,
    run_behavior_probe,
)


def _oid(repo, *args):
    return subprocess.run(["git", *args], cwd=repo,
                          capture_output=True, text=True,
                          check=True).stdout.strip()


@pytest.fixture
def four_versions(repo):
    """S/R/T/C with a REAL behavioral difference: f() returns 1 in
    S and T, 2 in R — a replay-only contribution the candidate
    must preserve."""
    (repo / "m.py").write_text("def f():\n    return 1\n")
    (repo / "probe.py").write_text(
        "import m\n"
        "print(m.f())\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "base (S)")
    s = _oid(repo, "rev-parse", "HEAD")
    git(repo, "checkout", "-q", "-b", "feat")
    (repo / "m.py").write_text("def f():\n    return 2\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "R: f -> 2")
    r = _oid(repo, "rev-parse", "HEAD")
    git(repo, "checkout", "-q", "main")
    (repo / "g.py").write_text("G = 1\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "T: g added (f still 1)")
    t = _oid(repo, "rev-parse", "HEAD")
    return {"repo": repo, "git": __import__(
        "capybase.git_backend", fromlist=["GitBackend"]
    ).GitBackend(repo),
        BehaviorVersion.SOURCE: s, BehaviorVersion.REPLAY: r,
        BehaviorVersion.TARGET: t}


def test_the_four_version_run_captures_the_difference(four_versions):
    sim = four_versions
    # C = T + R's change (the correct candidate: f -> 2, g kept)
    git(sim["repo"], "checkout", "-q", "-b", "cand", "feat")
    git(sim["repo"], "checkout", "-q", "main")
    git(sim["repo"], "checkout", "-q", "-b", "merge-sim",
        "main")
    (sim["repo"] / "m.py").write_text("def f():\n    return 2\n")
    git(sim["repo"], "add", "-A")
    git(sim["repo"], "commit", "-qm", "C (simulated)")
    c = _oid(sim["repo"], "rev-parse", "HEAD")
    obs = run_behavior_probe(
        sim["git"], probe_id="p1",
        command=[sys.executable, "probe.py"],
        versions={BehaviorVersion.SOURCE: sim[
            BehaviorVersion.SOURCE],
            BehaviorVersion.REPLAY: sim[BehaviorVersion.REPLAY],
            BehaviorVersion.TARGET: sim[BehaviorVersion.TARGET],
            BehaviorVersion.CANDIDATE: c})
    assert set(obs) == {BehaviorVersion.SOURCE,
                        BehaviorVersion.REPLAY,
                        BehaviorVersion.TARGET,
                        BehaviorVersion.CANDIDATE}
    # the behavioral table's raw reading: S=1, R=2, T=1, C=2 —
    # a replay-only contribution the candidate preserved
    assert obs[BehaviorVersion.SOURCE].raw_observation.stdout \
        .strip() == "1"
    assert obs[BehaviorVersion.REPLAY].raw_observation.stdout \
        .strip() == "2"
    assert obs[BehaviorVersion.TARGET].raw_observation.stdout \
        .strip() == "1"
    assert obs[BehaviorVersion.CANDIDATE].raw_observation.stdout \
        .strip() == "2"
    # all four classified OUTPUT; the normalizations agree within
    # a version class (same kind, same digest per behavior)
    assert all(o.result_kind is ResultKind.OUTPUT
               for o in obs.values())
    assert obs[BehaviorVersion.REPLAY].normalized_observation != \
        obs[BehaviorVersion.SOURCE].normalized_observation
    assert obs[BehaviorVersion.CANDIDATE].normalized_observation \
        == obs[BehaviorVersion.REPLAY].normalized_observation


def test_the_record_fields_and_the_dict_round_trip(four_versions):
    sim = four_versions
    obs = run_behavior_probe(
        sim["git"], probe_id="rec",
        command=[sys.executable, "probe.py"],
        versions={BehaviorVersion.SOURCE:
                  sim[BehaviorVersion.SOURCE],
                  BehaviorVersion.TARGET:
                  sim[BehaviorVersion.TARGET]})
    o = obs[BehaviorVersion.SOURCE]
    # the draft's fields, verbatim
    assert o.probe_id == "rec"
    assert o.version is BehaviorVersion.SOURCE
    assert o.input_fingerprint
    assert o.result_kind is ResultKind.OUTPUT
    assert o.normalized_observation
    assert isinstance(o.raw_observation, BehaviorVector)
    assert o.environment_fingerprint
    d = o.to_dict()
    assert d["version"] == "source"
    assert d["result_kind"] == "output"
    assert d["raw"]["stdout"].strip() == "1"


def test_the_classification_kinds():
    # EXIT_STATUS: rc!=0 without a parsed exception
    assert _classify(BehaviorVector(exit_code=3)) is \
        ResultKind.EXIT_STATUS
    # EXCEPTION: rc!=0 with a parsed traceback class
    v = BehaviorVector(exit_code=1,
                       stderr="Traceback (most recent call "
                              "last):\n  File ...\nValueError: "
                              "bad\n")
    assert _classify(v) is ResultKind.EXCEPTION
    # TIMEOUT: the sentinel (rc -1, nothing captured)
    assert _classify(BehaviorVector(exit_code=-1)) is \
        ResultKind.TIMEOUT
    # UNKNOWN: rc=0 with nothing on stdout
    assert _classify(BehaviorVector(exit_code=0)) is \
        ResultKind.UNKNOWN
    # the executor NEVER guesses VALUE/STATE_DELTA (later layers'
    # kinds)
    assert _classify(BehaviorVector(exit_code=0,
                                    stdout="x")) is ResultKind.OUTPUT


def test_a_failing_probe_classifies_exception(four_versions):
    sim = four_versions
    (sim["repo"] / "bad.py").write_text("raise ValueError('x')\n")
    git(sim["repo"], "add", "-A")
    git(sim["repo"], "commit", "-qm", "bad probe")
    bad = _oid(sim["repo"], "rev-parse", "HEAD")
    obs = run_behavior_probe(
        sim["git"], probe_id="bad",
        command=[sys.executable, "bad.py"],
        versions={BehaviorVersion.SOURCE: bad,
                  BehaviorVersion.TARGET:
                  sim[BehaviorVersion.TARGET]})
    o = obs[BehaviorVersion.SOURCE]
    assert o.result_kind is ResultKind.EXCEPTION
    assert o.raw_observation.exception_class == "ValueError"


def test_the_timeout_kinds_honestly(four_versions):
    sim = four_versions
    (sim["repo"] / "slow.py").write_text(
        "import time\ntime.sleep(30)\n")
    git(sim["repo"], "add", "-A")
    git(sim["repo"], "commit", "-qm", "slow probe")
    slow = _oid(sim["repo"], "rev-parse", "HEAD")
    obs = run_behavior_probe(
        sim["git"], probe_id="slow",
        command=[sys.executable, "slow.py"],
        versions={BehaviorVersion.SOURCE: slow,
                  BehaviorVersion.TARGET:
                  sim[BehaviorVersion.TARGET]},
        timeout=2.0)
    o = obs[BehaviorVersion.SOURCE]
    assert o.result_kind is ResultKind.TIMEOUT


def test_the_classification_sentinels_hold_under_partial_output():
    # the review's catch, pinned: a timeout WITH partial output is
    # still a timeout — the old empty-streams requirement let
    # partial stdout escape to EXIT_STATUS; and the infra
    # sentinel (-2: the command never ran) is UNKNOWN, never a
    # behavior kind
    assert _classify(BehaviorVector(exit_code=-1,
                                    stdout="partial")) is \
        ResultKind.TIMEOUT
    assert _classify(BehaviorVector(exit_code=-2,
                                    stderr="[Errno 2] No such "
                                           "file")) is \
        ResultKind.UNKNOWN


def test_the_removed_file_does_not_linger(four_versions):
    # the review's live catch, pinned: checkout-index WRITES but
    # never DELETES — a file present in S and absent from R
    # lingered in R's workdir and the probe imported it
    # (cross-version contamination, the pycache hazard's
    # sibling); the executor cleans the residue between versions
    sim = four_versions
    repo = sim["repo"]
    (repo / "leftover.py").write_text("X = 'lingered'\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "S gains leftover")
    s = _oid(repo, "rev-parse", "HEAD")
    git(repo, "checkout", "-q", "-b", "nore", "main")
    import os
    os.remove(repo / "leftover.py")
    (repo / "probe.py").write_text("print('A')\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "R removes leftover")
    r = _oid(repo, "rev-parse", "HEAD")
    git(repo, "checkout", "-q", "main")
    obs = run_behavior_probe(
        sim["git"], probe_id="linger",
        command=[sys.executable, "-c",
                 "import leftover; print(leftover.X)"],
        versions={BehaviorVersion.SOURCE: s,
                  BehaviorVersion.REPLAY: r,
                  BehaviorVersion.TARGET:
                  sim[BehaviorVersion.TARGET]})
    o = obs[BehaviorVersion.REPLAY]
    # R's tree has no leftover.py: the probe must NOT import it
    assert o.result_kind is ResultKind.EXCEPTION
    assert o.raw_observation.exception_class == "ModuleNotFoundError"


def test_a_missing_version_is_an_honest_unknown(four_versions):
    sim = four_versions
    obs = run_behavior_probe(
        sim["git"], probe_id="partial",
        command=[sys.executable, "probe.py"],
        versions={BehaviorVersion.SOURCE:
                  sim[BehaviorVersion.SOURCE],
                  BehaviorVersion.TARGET:
                  sim[BehaviorVersion.TARGET],
                  BehaviorVersion.REPLAY: "0" * 40})
    # the bogus oid materializes nothing: UNKNOWN with the failure
    # in stderr — never a crash, never a silent skip
    o = obs[BehaviorVersion.REPLAY]
    assert o.result_kind is ResultKind.UNKNOWN
    assert "did not materialize" in o.normalized_observation


def test_the_anchors_are_required():
    with pytest.raises(ValueError, match="anchors are required"):
        run_behavior_probe(None, probe_id="x",
                           command=["true"], versions={})


def test_the_teardown_leaves_zero_persistent_objects(four_versions):
    sim = four_versions
    repo = sim["repo"]

    def object_count():
        out = subprocess.run(["git", "count-objects", "-v"],
                             cwd=repo, capture_output=True,
                             text=True, check=True).stdout
        counts = dict(line.split(": ") for line in
                      out.splitlines() if ": " in line)
        return int(counts["count"]) + int(counts["in-pack"])

    before = object_count()
    head = sim["git"].head_oid()
    run_behavior_probe(
        sim["git"], probe_id="clean",
        command=[sys.executable, "probe.py"],
        versions={BehaviorVersion.SOURCE:
                  sim[BehaviorVersion.SOURCE],
                  BehaviorVersion.TARGET:
                  sim[BehaviorVersion.TARGET]})
    from capybase.candidate_ref import ANCHORS_NAMESPACE
    anchors = subprocess.run(
        ["git", "for-each-ref", ANCHORS_NAMESPACE], cwd=repo,
        capture_output=True, text=True, check=True).stdout.strip()
    sessions = repo / ".rebase-agent" / "sessions"
    assert object_count() == before
    assert sim["git"].head_oid() == head
    assert anchors == ""
    assert not sessions.exists() or not any(sessions.iterdir())
