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
    # TIMEOUT: the EXPLICIT flag (MOVED-LAW PIN, RR34-11: the -1
    # SENTINEL collided with SIGHUP deaths — a bare -1 vector is a
    # signal death now, UNKNOWN, never behavior; the timeout is
    # the timed_out=True the executor sets on TimeoutExpired)
    assert _classify(BehaviorVector(
        exit_code=-1, timed_out=True)) is ResultKind.TIMEOUT
    assert _classify(BehaviorVector(exit_code=-1)) is \
        ResultKind.UNKNOWN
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


def test_a_stdin_reading_probe_hits_a_uniform_eof(four_versions):
    """THE S29-347b REVIEW FIND: a probe that reads stdin
    (input() in a test file — L0's direct execution makes the
    seam reachable) must hit an immediate, UNIFORM EOFError
    (stdin=DEVNULL), never inherit the parent's terminal and
    block until the timeout."""
    import time

    sim = four_versions
    (sim["repo"] / "ask.py").write_text("input()\n")
    git(sim["repo"], "add", "-A")
    git(sim["repo"], "commit", "-qm", "stdin-reading probe")
    asker = _oid(sim["repo"], "rev-parse", "HEAD")
    started = time.monotonic()
    obs = run_behavior_probe(
        sim["git"], probe_id="ask",
        command=[sys.executable, "ask.py"],
        versions={BehaviorVersion.SOURCE: asker,
                  BehaviorVersion.TARGET:
                  sim[BehaviorVersion.TARGET]},
        timeout=30.0)
    o = obs[BehaviorVersion.SOURCE]
    # immediate (no hang until the timeout) and uniform (the
    # same EOFError everywhere — a deterministic observation,
    # never a terminal-blocking inherited stdin)
    assert time.monotonic() - started < 10.0
    assert o.result_kind is ResultKind.EXCEPTION
    assert o.raw_observation.exit_code != 0
    assert "EOF" in o.raw_observation.stderr \
        or "input" in o.raw_observation.stderr


def test_the_classification_sentinels_hold_under_partial_output():
    # the review's catch, pinned: a timeout WITH partial output is
    # still a timeout — the old empty-streams requirement let
    # partial stdout escape to EXIT_STATUS; and the infra sentinel
    # (the command never ran) is UNKNOWN, never a behavior kind.
    # MOVED-LAW (RR34-11): the timeout rides timed_out=True; a bare
    # -1/-2 is a SIGNAL death (SIGHUP/SIGINT) — infra, UNKNOWN.
    assert _classify(BehaviorVector(exit_code=-1, timed_out=True,
                                    stdout="partial")) is \
        ResultKind.TIMEOUT
    assert _classify(BehaviorVector(
        exit_code=-2, stderr="[Errno 2] No such file")) is \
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


# ---------------------------------------------------------------------------
# SA2 (M9-C): the classification table
# ---------------------------------------------------------------------------

from capybase.semantic_assurance import (  # noqa: E402
    BehaviorClass,
    classify_behavior,
)

P = "p1"


def _obs(version, normalized, kind=ResultKind.OUTPUT):
    return BehaviorObservation(
        probe_id=P, version=version,
        input_fingerprint="f", result_kind=kind,
        normalized_observation=normalized,
        raw_observation=BehaviorVector(stdout=normalized),
        environment_fingerprint="e")


def test_the_five_classes_and_the_automatic_expectations():
    S, R, T, C = (BehaviorVersion.SOURCE,
                  BehaviorVersion.REPLAY,
                  BehaviorVersion.TARGET,
                  BehaviorVersion.CANDIDATE)
    # 1. replay-only: S!=R, S==T -> expect R
    v = classify_behavior(_obs(S, "out:aaa"), _obs(R, "out:bbb"),
                          _obs(T, "out:aaa"), _obs(C, "out:bbb"))
    assert v.classification is BehaviorClass.REPLAY_ONLY
    assert v.expected == "out:bbb"
    assert v.candidate_preserved is True
    # 2. target-only: S==R, S!=T -> expect T
    v = classify_behavior(_obs(S, "out:aaa"), _obs(R, "out:aaa"),
                          _obs(T, "out:ccc"), _obs(C, "out:ccc"))
    assert v.classification is BehaviorClass.TARGET_ONLY
    assert v.expected == "out:ccc"
    assert v.candidate_preserved is True
    # 3. both agree (strongest): S!=R, R==T
    v = classify_behavior(_obs(S, "out:aaa"), _obs(R, "out:zzz"),
                          _obs(T, "out:zzz"), _obs(C, "out:zzz"))
    assert v.classification is BehaviorClass.BOTH_AGREE
    assert v.expected == "out:zzz"
    # 4. no behavior: S==R==T -> expect the same
    v = classify_behavior(_obs(S, "out:aaa"), _obs(R, "out:aaa"),
                          _obs(T, "out:aaa"), _obs(C, "out:aaa"))
    assert v.classification is BehaviorClass.NO_BEHAVIOR
    assert v.expected == "out:aaa"
    # 5. interaction: S, R, T ALL differ -> witness, NOTHING inferred
    v = classify_behavior(_obs(S, "out:aaa"), _obs(R, "out:bbb"),
                          _obs(T, "out:ccc"), _obs(C, "out:qqq"))
    assert v.classification is BehaviorClass.INTERACTION
    assert v.expected == ""
    assert v.candidate_preserved is None
    assert v.semantic_residual is True
    assert v.witness["normalized"]["replay"] == "out:bbb"


def test_the_candidate_violation_marks_a_semantic_witness():
    S, R, T, C = (BehaviorVersion.SOURCE,
                  BehaviorVersion.REPLAY,
                  BehaviorVersion.TARGET,
                  BehaviorVersion.CANDIDATE)
    v = classify_behavior(_obs(S, "out:1"), _obs(R, "out:2"),
                          _obs(T, "out:1"), _obs(C, "out:1"))
    assert v.classification is BehaviorClass.REPLAY_ONLY
    assert v.candidate_preserved is False
    assert v.semantic_residual is True     # the witness rides
    assert "diverges" in v.note
    d = v.to_dict()
    assert d["candidate_preserved"] is False
    assert d["semantic_residual"] is True


def test_mixed_probe_observations_are_rejected():
    # the review's probe, pinned: observations from TWO different
    # probe runs classified as one clean verdict under one probe's
    # name — a laundering seam; the identity (probe_id +
    # input_fingerprint + environment_fingerprint) must agree
    import pytest as _pytest
    S, R, T, C = (BehaviorVersion.SOURCE,
                  BehaviorVersion.REPLAY,
                  BehaviorVersion.TARGET,
                  BehaviorVersion.CANDIDATE)
    with _pytest.raises(ValueError, match="ONE probe run"):
        classify_behavior(
            _obs(S, "out:aaa"), _obs(R, "out:bbb"),
            BehaviorObservation(
                probe_id="other", version=T,
                input_fingerprint="other-in",
                result_kind=ResultKind.OUTPUT,
                normalized_observation="out:aaa",
                raw_observation=BehaviorVector(stdout="x"),
                environment_fingerprint="e"),
            _obs(C, "out:bbb"))
    # the same identity across all four classifies fine
    v = classify_behavior(
        _obs(S, "out:aaa"), _obs(R, "out:bbb"),
        _obs(T, "out:aaa"), _obs(C, "out:bbb"))
    assert v.classification is BehaviorClass.REPLAY_ONLY


def test_the_no_behavior_violation_is_its_own_regression():
    # the NO_BEHAVIOR class's violation case: the candidate
    # diverges from a behavior NO branch changed — its own
    # regression class (the reason no_behavior is distinct from
    # both-agree), and the witness rides
    S, R, T, C = (BehaviorVersion.SOURCE,
                  BehaviorVersion.REPLAY,
                  BehaviorVersion.TARGET,
                  BehaviorVersion.CANDIDATE)
    v = classify_behavior(_obs(S, "out:aaa"), _obs(R, "out:aaa"),
                          _obs(T, "out:aaa"), _obs(C, "out:zzz"))
    assert v.classification is BehaviorClass.NO_BEHAVIOR
    assert v.candidate_preserved is False
    assert v.semantic_residual is True


def test_unknown_inputs_poison_authority():
    S, R, T, C = (BehaviorVersion.SOURCE,
                  BehaviorVersion.REPLAY,
                  BehaviorVersion.TARGET,
                  BehaviorVersion.CANDIDATE)
    for poison in (S, R, T, C):
        obs = {S: _obs(S, "out:a"), R: _obs(R, "out:b"),
               T: _obs(T, "out:a"), C: _obs(C, "out:b")}
        obs[poison] = _obs(poison, "unknown:...",
                           kind=ResultKind.UNKNOWN)
        v = classify_behavior(obs[S], obs[R], obs[T], obs[C])
        assert v.classification is BehaviorClass.UNKNOWN
        assert v.candidate_preserved is None
        assert "poison" in v.note


def test_the_table_over_the_real_executor(four_versions):
    # the SA1 fixture's behavioral table end-to-end: S=1, R=2,
    # T=1, C=2 => replay-only, preserved — and the BROKEN
    # candidate (C kept T's 1) violates with the witness riding
    sim = four_versions
    repo = sim["repo"]
    git(repo, "checkout", "-q", "-b", "good", "feat")
    git(repo, "checkout", "-q", "main")
    git(repo, "checkout", "-q", "-b", "bad", "main")
    (repo / "m.py").write_text("def f():\n    return 99\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "bad C (lost R's change)")
    bad = _oid(repo, "rev-parse", "HEAD")
    from capybase.semantic_assurance import (
        run_behavior_probe as _run,
    )
    run = lambda oid_map: _run(
        sim["git"], probe_id="table",
        command=[sys.executable, "probe.py"],
        versions=oid_map)
    good_map = {BehaviorVersion.SOURCE:
                sim[BehaviorVersion.SOURCE],
                BehaviorVersion.REPLAY:
                sim[BehaviorVersion.REPLAY],
                BehaviorVersion.TARGET:
                sim[BehaviorVersion.TARGET]}
    good_c = git(repo, "rev-parse", "good").stdout.strip()
    good_map[BehaviorVersion.CANDIDATE] = good_c
    good = run(good_map)
    v_good = classify_behavior(good[BehaviorVersion.SOURCE],
                               good[BehaviorVersion.REPLAY],
                               good[BehaviorVersion.TARGET],
                               good[BehaviorVersion.CANDIDATE])
    assert v_good.classification is BehaviorClass.REPLAY_ONLY
    assert v_good.candidate_preserved is True
    bad_map = dict(good_map)
    bad_map[BehaviorVersion.CANDIDATE] = bad
    bad = run(bad_map)
    v_bad = classify_behavior(bad[BehaviorVersion.SOURCE],
                              bad[BehaviorVersion.REPLAY],
                              bad[BehaviorVersion.TARGET],
                              bad[BehaviorVersion.CANDIDATE])
    assert v_bad.candidate_preserved is False
    assert v_bad.semantic_residual is True


# ---------------------------------------------------------------------------
# SA3 (M9-B): the behavioral obligation
# ---------------------------------------------------------------------------

from capybase.semantic_assurance import (  # noqa: E402
    behavioral_obligation_from,
)


def _classified(s_n, r_n, t_n, c_n):
    S, R, T, C = (BehaviorVersion.SOURCE,
                  BehaviorVersion.REPLAY,
                  BehaviorVersion.TARGET,
                  BehaviorVersion.CANDIDATE)
    return classify_behavior(_obs(S, s_n), _obs(R, r_n),
                             _obs(T, t_n), _obs(C, c_n))


def test_the_violated_replay_only_creates_the_o17_shape():
    # the registration's example: parse('') changed ValueError ->
    # None BECAUSE S!=R, S==T — expected relation: candidate ==
    # replay; the structural obligations ride (extends, never
    # replaces)
    # C kept S/T's ValueError — R's change (the None return) was
    # LOST: S!=R, S==T, C!=R
    v = _classified("exc:ValueError:ff", "out:none:aa",
                    "exc:ValueError:ff", "exc:ValueError:ff")
    assert v.classification is BehaviorClass.REPLAY_ONLY
    assert v.candidate_preserved is False
    ob = behavioral_obligation_from(
        v, source_obligations=("O17",), obligation_id="bo-1")
    assert ob is not None
    assert ob.obligation_id == "bo-1"
    assert ob.probe_id == v.probe_id
    assert ob.expected_relation == "candidate == replay"
    assert ob.classification is BehaviorClass.REPLAY_ONLY
    assert ob.expected_behavior == "out:none:aa"
    # the candidate's ACTUAL behavior — the lost change's witness
    assert ob.candidate_behavior == "exc:ValueError:ff"
    assert ob.source_obligations == ("O17",)
    assert ob.witness is not None
    d = ob.to_dict()
    assert d["expected_relation"] == "candidate == replay"
    assert d["source_obligations"] == ["O17"]


def test_the_relations_per_class():
    v = _classified("out:a", "out:a", "out:b", "out:z")
    assert v.classification is BehaviorClass.TARGET_ONLY
    ob = behavioral_obligation_from(v)
    assert ob.expected_relation == "candidate == target"
    v2 = _classified("out:a", "out:b", "out:b", "out:z")
    assert v2.classification is BehaviorClass.BOTH_AGREE
    ob2 = behavioral_obligation_from(v2)
    assert ob2.expected_relation == \
        "candidate == the agreed behavior"
    v3 = _classified("out:a", "out:a", "out:a", "out:z")
    assert v3.classification is BehaviorClass.NO_BEHAVIOR
    ob3 = behavioral_obligation_from(v3)
    assert ob3.expected_relation == \
        "candidate == the unchanged behavior"


def test_nothing_creates_without_observable_evidence():
    S, R, T, C = (BehaviorVersion.SOURCE,
                  BehaviorVersion.REPLAY,
                  BehaviorVersion.TARGET,
                  BehaviorVersion.CANDIDATE)
    # preserved: nothing to repair
    v_ok = _classified("out:a", "out:b", "out:a", "out:b")
    assert behavioral_obligation_from(v_ok) is None
    # UNKNOWN: no authority
    poisoned = classify_behavior(
        _obs(S, "out:a"), _obs(R, "out:b"),
        _obs(T, "out:a"),
        _obs(C, "out:zz", kind=ResultKind.UNKNOWN))
    assert behavioral_obligation_from(poisoned) is None
    # interaction: no inferable relation — the witness is a
    # residual, not an obligation
    v_int = _classified("out:a", "out:b", "out:c", "out:q")
    assert v_int.classification is BehaviorClass.INTERACTION
    assert behavioral_obligation_from(v_int) is None
    # the default id derives from the probe
    ob = behavioral_obligation_from(
        _classified("out:a", "out:b", "out:a", "out:z"))
    assert ob.obligation_id == f"bo-{ob.probe_id}"


def test_rr24_35_silent_materialization_failure_stderr_is_str():
    """RR24-35 (fails pre-fix): the materialization-failure sentinel
    was a BYTES literal b"" — when all three git stderrs were empty
    strings (a silent clean failure), the or-chain fell through to
    b"", BehaviorVector.stderr went bytes, and json.dumps of the
    observation died with 'Object of type bytes is not JSON
    serializable'. GitBackend._run always decodes stderr to str;
    the sentinel must match."""
    import json
    from pathlib import Path
    from types import SimpleNamespace
    from capybase.semantic_assurance import _run_one_version, BehaviorVersion

    calls = iter([
        SimpleNamespace(ok=True, stderr=""),
        SimpleNamespace(ok=True, stderr=""),
        SimpleNamespace(ok=False, stderr=""),
    ])
    stub = SimpleNamespace(_run=lambda *a, **k: next(calls))
    obs = _run_one_version(
        stub, Path("/tmp/scratch"), BehaviorVersion.CANDIDATE,
        "oid", "probe_1", ["true"], 1.0, "", None, "infp", "envfp")
    assert isinstance(obs.raw_observation.stderr, str)
    assert obs.raw_observation.stderr == ""
    json.dumps(obs.to_dict())   # telemetry/journal sinks never crash

    # a spoken stderr still carries through the same sentinel chain
    calls2 = iter([
        SimpleNamespace(ok=False, stderr="fatal: bad tree"),
        SimpleNamespace(ok=True, stderr=""),
        SimpleNamespace(ok=True, stderr=""),
    ])
    stub2 = SimpleNamespace(_run=lambda *a, **k: next(calls2))
    obs2 = _run_one_version(
        stub2, Path("/tmp/s"), BehaviorVersion.CANDIDATE,
        "oid", "p", ["true"], 1.0, "", None, "i", "e")
    assert obs2.raw_observation.stderr == "fatal: bad tree"


def test_a_traceback_on_stdout_classifies_as_an_exception():
    """pytest and unittest print failure tracebacks to STDOUT. The
    exception regex reads BOTH streams: a stderr-only search normalized
    both to a bare exit status, and a KeyError -> ValueError fix then
    read as no behavioral change — the false-equivalence blindspot."""
    from capybase.semantic_assurance import (
        BehaviorVector, ResultKind, _classify)

    v = BehaviorVector(exit_code=1, stdout="",
                       stderr="Traceback (most recent call last):\n"
                              "KeyError: 'timeout'\n")
    assert _classify(v) is ResultKind.EXCEPTION        # stderr leg
    # python/unittest tracebacks end with a BARE exception line on
    # stdout (the regex is line-anchored; pytest's 'E   ' prefix never
    # matched on EITHER stream — unchanged)
    v2 = BehaviorVector(exit_code=1,
                        stdout="Traceback (most recent call last):\n"
                               "  File \"t.py\", line 3, in <module>\n"
                               "AssertionError: Expected 200, got 404\n",
                        stderr="")
    assert _classify(v2) is ResultKind.EXCEPTION
    # no traceback anywhere stays a bare exit status
    v3 = BehaviorVector(exit_code=1, stdout="panic-like noise",
                        stderr="")
    assert _classify(v3) is ResultKind.EXIT_STATUS
