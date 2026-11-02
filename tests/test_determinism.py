"""M9 / SA15 (S29-313f, M9-R): the determinism profile —
unstable probes run multiple times before any semantic
authority; v1: unstable -> UNKNOWN (the flaky gate feeding
SA2's poison rule).
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from corpus._gitshim import git
from capybase.determinism import (
    DeterminismProfile,
    ProfiledObservation,
    classify_determinism,
    profile_probe,
)
from capybase.git_backend import GitBackend
from capybase.semantic_assurance import (
    BehaviorObservation,
    BehaviorVector,
    BehaviorVersion,
    ResultKind,
    classify_behavior,
)


def _obs(normalized, *, kind="output", raw_extra=""):
    k = ResultKind[kind.upper()]
    return BehaviorObservation(
        probe_id="p", version=BehaviorVersion.SOURCE,
        input_fingerprint="i", result_kind=k,
        normalized_observation=normalized,
        raw_observation=BehaviorVector(
            0 if kind == "output" else -2, "out", raw_extra),
        environment_fingerprint="e")


def test_classifier_table():
    """The pure four-profile table: identical raws ->
    DETERMINISTIC; raws differing OUTSIDE the stable digest
    (serialized results, state deltas) with normalized agreeing
    -> NORMALIZABLE; normalized differing -> VARIABLE; any
    UNKNOWN -> UNUSABLE."""
    assert classify_determinism(
        [_obs("A"), _obs("A"), _obs("A")]) \
        is DeterminismProfile.DETERMINISTIC
    assert classify_determinism(
        [_obs("A", raw_extra="r1"), _obs("A", raw_extra="r2")])\
        is DeterminismProfile.NORMALIZABLE
    assert classify_determinism([_obs("A"), _obs("B")]) \
        is DeterminismProfile.VARIABLE
    assert classify_determinism(
        [_obs("A"), _obs("?", kind="unknown")]) \
        is DeterminismProfile.UNUSABLE
    with pytest.raises(ValueError, match="at least one"):
        classify_determinism([])
    # the identity doctrine, mirrored: a mix of two probes'
    # observations (or two versions', or two fingerprints')
    # would profile garbage as confidence — rejected
    other_probe = _obs("A")
    object.__setattr__(other_probe, "probe_id", "OTHER")
    with pytest.raises(ValueError, match="ONE probe"):
        classify_determinism([_obs("A"), other_probe])
    other_version = _obs("A")
    object.__setattr__(other_version, "version",
                       BehaviorVersion.TARGET)
    with pytest.raises(ValueError, match="ONE probe"):
        classify_determinism([_obs("A"), other_version])


def _oid(repo, *args):
    return subprocess.run(["git", *args], cwd=repo,
                          capture_output=True, text=True,
                          check=True).stdout.strip()


@pytest.fixture
def profile_repo():
    """S: f=1 (+ stable and flaky probe scripts). R: f=2. T: g
    added. The flaky script prints fresh randomness each run —
    VARIABLE under repetition; the stable script is a
    constant."""
    repo = Path(subprocess.run(
        ["mktemp", "-d"], capture_output=True, text=True,
        check=True).stdout.strip())
    git(repo, "init", "-q", "-b", "main")
    (repo / "m.py").write_text("def f():\n    return 1\n")
    (repo / "stable.py").write_text("import m\nprint(m.f())\n")
    (repo / "flaky.py").write_text(
        "import os\nprint(os.urandom(8))\n")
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
    return {"repo": repo, "git": GitBackend(repo),
            "versions": {BehaviorVersion.SOURCE: s,
                         BehaviorVersion.REPLAY: r,
                         BehaviorVersion.TARGET: t}}


def test_end_to_end_profiles(profile_repo):
    """The three live shapes: a constant probe is DETERMINISTIC
    with its observation standing; a randomness probe is
    VARIABLE with the UNKNOWN replacement (normalized
    'unstable-probe::variable' — never authority); a
    non-spawning command is UNUSABLE. One repeat verifies
    nothing — rejected at the door."""
    pr = profile_repo
    stable = profile_probe(
        pr["git"], probe_id="p-stable",
        command=[sys.executable, "stable.py"],
        versions=pr["versions"], repeats=3)
    for version, po in stable.items():
        assert po.profile is DeterminismProfile.DETERMINISTIC
        assert po.distinct_normalized == 1
        assert po.observation.result_kind is ResultKind.OUTPUT

    flaky = profile_probe(
        pr["git"], probe_id="p-flaky",
        command=[sys.executable, "flaky.py"],
        versions=pr["versions"], repeats=3)
    for version, po in flaky.items():
        assert po.profile is DeterminismProfile.VARIABLE
        assert po.distinct_normalized == 3
        assert po.observation.result_kind is ResultKind.UNKNOWN
        assert po.observation.normalized_observation == \
            "unstable-probe::variable"

    bogus = profile_probe(
        pr["git"], probe_id="p-bogus",
        command=["definitely-not-a-binary", "--x"],
        versions=pr["versions"], repeats=2)
    for version, po in bogus.items():
        assert po.profile is DeterminismProfile.UNUSABLE
        assert po.observation.result_kind is ResultKind.UNKNOWN

    for bad in (1, 0, True, "3"):
        with pytest.raises(ValueError,
                           match=">= 2"):
            profile_probe(pr["git"], probe_id="x",
                          command=["a"],
                          versions=pr["versions"],
                          repeats=bad)


def test_the_flaky_gate_feeds_sa2(profile_repo):
    """The composition, honestly: ONE probe profiled across all
    four versions (mixing probes trips SA2's identity check —
    the guard, working). All-unstable -> the classification is
    UNKNOWN (the poison rule refuses authority); the stable
    probe across the four -> the real replay_only violation
    found ON PROFILED OBSERVATIONS."""
    pr = profile_repo
    four = {**pr["versions"],
            BehaviorVersion.CANDIDATE:
                pr["versions"][BehaviorVersion.SOURCE]}

    flaky = profile_probe(
        pr["git"], probe_id="p-flaky",
        command=[sys.executable, "flaky.py"],
        versions=four, repeats=3)
    poisoned = classify_behavior(
        *[flaky[v].observation for v in BehaviorVersion])
    assert poisoned.classification.value == "unknown"

    stable = profile_probe(
        pr["git"], probe_id="p-stable",
        command=[sys.executable, "stable.py"],
        versions=four, repeats=3)
    real = classify_behavior(
        *[stable[v].observation for v in BehaviorVersion])
    assert real.classification.value == "replay_only"
    assert real.candidate_preserved is False


def test_store_roundtrip(profile_repo):
    """The P73 roundtrip, strict: the profile is a real
    DeterminismProfile, repeats and distinct_normalized are
    integers (bools rejected — the recurring lesson), the
    observation is SA1's dict form."""
    pr = profile_repo
    stable = profile_probe(
        pr["git"], probe_id="p-stable",
        command=[sys.executable, "stable.py"],
        versions=pr["versions"], repeats=2)
    po = stable[BehaviorVersion.SOURCE]
    rt = ProfiledObservation.from_dict(
        json.loads(json.dumps(po.to_dict())))
    assert rt.profile is po.profile
    assert rt.repeats == po.repeats
    assert rt.distinct_normalized == po.distinct_normalized
    assert rt.observation.normalized_observation == \
        po.observation.normalized_observation

    d = po.to_dict()
    d["profile"] = "mostly_stable"
    with pytest.raises(ValueError, match="DeterminismProfile"):
        ProfiledObservation.from_dict(d)
    d = po.to_dict()
    d["repeats"] = True
    with pytest.raises(ValueError, match="integer"):
        ProfiledObservation.from_dict(d)
    d = po.to_dict()
    d["observation"] = "not a dict"
    with pytest.raises(ValueError, match="observation dict"):
        ProfiledObservation.from_dict(d)
    # a PRESENT-but-truncated observation dict must not
    # silently fabricate a full UNKNOWN candidate observation
    d = po.to_dict()
    d["observation"] = {"probe_id": "p"}
    with pytest.raises(ValueError, match="missing 'version'"):
        ProfiledObservation.from_dict(d)


def test_rr18_62_absent_version_entry_skips_not_crashes(monkeypatch):
    """RR18-62 (fails pre-fix): run_behavior_probe skips falsy
    version values (a caller's optional state — a cherry-pick with
    no replay tree passes {SOURCE: oid, TARGET: oid, REPLAY:
    None}), but profile_probe indexed p[version] directly over ALL
    caller keys — the absent key raised KeyError through the
    profiler (probe pre-fix: KeyError <BehaviorVersion.REPLAY>)."""
    import capybase.determinism as D
    from capybase.semantic_assurance import BehaviorVersion

    class _Obs:
        normalized_observation = "n"

    monkeypatch.setattr(
        D, "run_behavior_probe",
        lambda git, **kw: {v: _Obs() for v in kw["versions"]
                           if kw["versions"].get(v)})
    monkeypatch.setattr(D, "classify_determinism",
                        lambda runs: "stable")
    versions = {BehaviorVersion.SOURCE: "s",
                BehaviorVersion.TARGET: "t",
                BehaviorVersion.REPLAY: None}
    out = D.profile_probe(None, probe_id="p", command=["x"],
                          versions=versions, repeats=2)
    assert set(out) == {BehaviorVersion.SOURCE,
                        BehaviorVersion.TARGET}


def test_rr25_36_flaky_gate_door_and_timeout_unusable():
    """RR25-36 (probe verbatim: from_dict accepted profile=
    VARIABLE with result_kind=VALUE and repeats=1 — the V1 flaky
    gate exists only in the live profiler, so a DESERIALIZED
    unstable observation carried FULL semantic authority (SA2's
    poison rule never fired); and classify_determinism read
    repeated TIMEOUTs as DETERMINISTIC — 'the same timeout' is
    the absence of an observation, not its strongest verdict).
    The door invariants ride from_dict (repeats >= 2, distinct in
    [1, repeats], unstable-profile-means-UNKNOWN) and TIMEOUT
    classifies UNUSABLE; 'raw': null is garbled data handled
    without a crash."""
    import pytest

    from capybase.determinism import (
        DeterminismProfile, ProfiledObservation, classify_determinism)
    from capybase.semantic_assurance import (
        BehaviorObservation, BehaviorVector, BehaviorVersion,
        ResultKind)

    obs = {"probe_id": "p1", "version": "candidate",
           "result_kind": "value", "normalized_observation": "42",
           "input_fingerprint": "in1",
           "environment_fingerprint": "env1"}

    # the flaky-gate bypass refuses: an unstable profile paired
    # with a VALUE observation (full authority around the poison)
    with pytest.raises(ValueError, match="flaky gate"):
        ProfiledObservation.from_dict({
            "profile": "variable", "repeats": 2,
            "distinct_normalized": 2,
            "observation": obs})
    # repeats < 2 refuses (the overclaim)
    with pytest.raises(ValueError, match=">= 2"):
        ProfiledObservation.from_dict({
            "profile": "deterministic", "repeats": 1,
            "distinct_normalized": 1, "observation": obs})
    # distinct outside [1, repeats] refuses
    for bad in (0, 3):
        with pytest.raises(ValueError, match=r"\[1, repeats\]"):
            ProfiledObservation.from_dict({
                "profile": "deterministic", "repeats": 2,
                "distinct_normalized": bad, "observation": obs})
    # the honest shape still round-trips, raw: null included
    good = ProfiledObservation.from_dict({
        "profile": "deterministic", "repeats": 2,
        "distinct_normalized": 1,
        "observation": {**obs, "raw": None}})
    assert good.profile is DeterminismProfile.DETERMINISTIC
    assert good.observation.raw_observation.exit_code == 0

    # repeated TIMEOUTs are UNUSABLE, never DETERMINISTIC
    t = BehaviorObservation(
        probe_id="p1", version=BehaviorVersion.CANDIDATE,
        input_fingerprint="in1", result_kind=ResultKind.TIMEOUT,
        normalized_observation="timeout",
        raw_observation=BehaviorVector(
            exit_code=124, stdout="", stderr=""),
        environment_fingerprint="env1")
    assert classify_determinism([t, t]) \
        is DeterminismProfile.UNUSABLE
    # the honest deterministic shape is unchanged
    v = BehaviorObservation(
        probe_id="p1", version=BehaviorVersion.CANDIDATE,
        input_fingerprint="in1", result_kind=ResultKind.VALUE,
        normalized_observation="42",
        raw_observation=BehaviorVector(
            exit_code=0, stdout="42", stderr=""),
        environment_fingerprint="env1")
    assert classify_determinism([v, v]) \
        is DeterminismProfile.DETERMINISTIC
