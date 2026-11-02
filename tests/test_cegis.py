"""M9 / SA11 (S29-313f, M9-J): repair-loop integration — the
counterexample's cluster construction (attempt_cluster_
repairs' own key convention) and the CEGIS order: the exact
witness reruns FIRST, broader validation only after.
"""

from __future__ import annotations

import dataclasses
import json
import subprocess
import sys
from pathlib import Path

import pytest

from corpus._gitshim import git
from capybase.cegis import (
    WitnessCheck,
    cegis_gate,
    rerun_witness,
)
from capybase.counterexample import Counterexample
from capybase.differ import differential_run
from capybase.git_backend import GitBackend
from capybase.repair_graph import ClusterFile
from capybase.semantic_assurance import BehaviorVersion
from capybase.semantic_probes import ProbeSpec


def _oid(repo, *args):
    return subprocess.run(["git", *args], cwd=repo,
                          capture_output=True, text=True,
                          check=True).stdout.strip()


@pytest.fixture
def o17_repo():
    """S: f=1. R: f=2 (the replay-only contribution). T: f=1, g
    added. The fumble is T's tree (loses the replay); the fix is
    R's tree (the trivially-correct merge — the recurring
    fixture lesson: no branch to commit, use the anchor's oid)."""
    repo = Path(subprocess.run(
        ["mktemp", "-d"], capture_output=True, text=True,
        check=True).stdout.strip())
    git(repo, "init", "-q", "-b", "main")
    (repo / "m.py").write_text("def f():\n    return 1\n")
    (repo / "probe.py").write_text("import m\nprint(m.f())\n")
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
                         BehaviorVersion.TARGET: t},
            "fumble": t, "fix": r}


def _probe():
    return ProbeSpec(probe_id="pr-f",
                     command=(sys.executable, "probe.py"),
                     cwd_rel="", focus="f", input_value=None,
                     input_class="none",
                     origin_kind="type_constraint", provenance="",
                     region="", detail="")


def _witness(o17_repo):
    """Discover the O17 witness on the fumbled candidate."""
    report = differential_run(
        o17_repo["git"], [_probe()],
        versions={**o17_repo["versions"],
                  BehaviorVersion.CANDIDATE: o17_repo["fumble"]})
    (cx,) = report.candidates
    return cx


def test_to_cluster(o17_repo):
    """The cluster construction rides the P32-P40 machinery's
    own key convention (D{index}:{path or '?'}:{symbol[:40]} —
    matched against the same expression attempt_cluster_
    repairs uses), with the entities as symbols, the violated
    obligations riding by default, and plain triples becoming
    ClusterFiles."""
    cx = _witness(o17_repo)
    cluster = cx.to_cluster(
        index=3,
        files=(("m.py", ("the changed function's file",),
                "def f(): ..."),))
    diag = cx.to_diagnostic()
    expected = f"D3:{diag.path or '?'}:{(diag.symbol or '')[:40]}"
    assert cluster.diagnostic == expected == "D3:?:f"
    # the machinery's own matcher finds it in the diagnostics
    diags = [diag]
    matched = next(
        (d for i, d in enumerate(diags)
         if f"D{i}:{d.path or '?'}:{(d.symbol or '')[:40]}"
         == cluster.diagnostic.replace("D3:", "D0:")), None)
    assert matched is diag
    assert cluster.symbols == ("f",)
    assert cluster.obligations == cx.violated_obligations
    assert isinstance(cluster.files[0], ClusterFile)
    assert cluster.files[0].path == "m.py"
    assert cluster.files[0].why == ("the changed function's file",)
    # the overrides and the residuals ride
    cluster2 = cx.to_cluster(
        index=0, files=(ClusterFile("x.py", ("w",), "s"),),
        obligations=("custom-1",), residuals=("res-a",),
        context_chars=42, capped=True)
    assert cluster2.obligations == ("custom-1",)
    assert cluster2.residuals == ("res-a",)
    assert (cluster2.context_chars, cluster2.capped) == (42, True)
    # the index typing: bool is an int subclass (the recurring
    # lesson) and negatives are not positions
    for bad in (True, -1, "3", 3.0):
        with pytest.raises(ValueError,
                           match="non-negative integer"):
            cx.diagnostic_key(bad)
    # a garbled entry names ITSELF (not a bare ClusterFile
    # TypeError from deep inside the conversion)
    with pytest.raises(ValueError, match="triples"):
        cx.to_cluster(index=0, files=(("m.py",),))


def test_the_cegis_story(o17_repo):
    """The registration's order, live: the witness discovered on
    the fumble reruns against the fix (passes — the expectation
    is preserved) and against the fumble (fails — the candidate
    still violates what the witness pinned)."""
    cx = _witness(o17_repo)
    fixed = rerun_witness(o17_repo["git"], cx,
                          versions=o17_repo["versions"],
                          candidate_oid=o17_repo["fix"])
    assert fixed.passed is True
    assert fixed.classification == "replay_only"
    assert fixed.note == ""
    fumbled = rerun_witness(o17_repo["git"], cx,
                            versions=o17_repo["versions"],
                            candidate_oid=o17_repo["fumble"])
    assert fumbled.passed is False
    assert "still violates" in fumbled.note

    passed_all, checks = cegis_gate(
        o17_repo["git"], [cx], versions=o17_repo["versions"],
        candidate_oid=o17_repo["fix"])
    assert passed_all and len(checks) == 1


def test_the_gate_short_circuits(o17_repo):
    """The CEGIS order: the FIRST failing witness stops the
    gate — the witnesses after it never run (proven by the
    check count: the second witness would have produced a check
    had it run)."""
    cx = _witness(o17_repo)
    # a second, distinct witness with a reproducer that would
    # RUN (and produce a check) if reached
    second = dataclasses.replace(cx, counterexample_id="cx-next")
    passed_all, checks = cegis_gate(
        o17_repo["git"], [cx, second],
        versions=o17_repo["versions"],
        candidate_oid=o17_repo["fumble"])
    assert passed_all is False
    assert len(checks) == 1        # the second never ran
    assert checks[0].witness_id == cx.counterexample_id

    # and both pass on the fix — two checks, in order
    passed_all, checks = cegis_gate(
        o17_repo["git"], [cx, second],
        versions=o17_repo["versions"],
        candidate_oid=o17_repo["fix"])
    assert passed_all and len(checks) == 2
    assert [c.witness_id for c in checks] == [
        cx.counterexample_id, "cx-next"]


def test_gates_and_store(o17_repo):
    """A witness without a runnable reproducer is a story, not a
    check; duplicate ids raise (one id, one witness); missing
    anchors raise; the check roundtrips with closed
    vocabularies."""
    cx = _witness(o17_repo)
    story = dataclasses.replace(cx, minimal_input={"note": "no "
                                                      "command"})
    with pytest.raises(ValueError, match="reproducer"):
        rerun_witness(o17_repo["git"], story,
                      versions=o17_repo["versions"],
                      candidate_oid=o17_repo["fix"])
    with pytest.raises(ValueError, match="duplicate witness"):
        cegis_gate(o17_repo["git"], [cx, cx],
                   versions=o17_repo["versions"],
                   candidate_oid=o17_repo["fix"])
    stripped = {k: v for k, v in o17_repo["versions"].items()
                if k is not BehaviorVersion.REPLAY}
    with pytest.raises(ValueError, match="anchor"):
        rerun_witness(o17_repo["git"], cx, versions=stripped,
                      candidate_oid=o17_repo["fix"])
    with pytest.raises(ValueError, match="Counterexample"):
        cegis_gate(o17_repo["git"], [object()],
                   versions=o17_repo["versions"],
                   candidate_oid=o17_repo["fix"])

    check = WitnessCheck(witness_id="cx-1", passed=True,
                         classification="replay_only")
    rt = WitnessCheck.from_dict(json.loads(json.dumps(
        check.to_dict())))
    assert rt == check
    with pytest.raises(ValueError, match="passed must be a"):
        WitnessCheck.from_dict({"witness_id": "x", "passed": 1,
                                "classification":
                                    "replay_only"})
    with pytest.raises(ValueError, match="BehaviorClass"):
        WitnessCheck.from_dict(
            {"witness_id": "x", "passed": True,
             "classification": "mostly_replay"})


def test_partial_passes_are_remembered():
    """The review's headline find: witness-level passes survive
    a candidate's OVERALL failure. The registration's story —
    C1 fixes x1 but fails x2, C2 reintroduces x1 — is
    unreachable if only full passes are remembered (C2's break
    of x1 would read as merely unfixed). The half-fix candidate
    (keeps the replay's f, breaks the agreed h) passes x1 and
    fails x2; the next candidate breaking x1 is a REINTRODUCTION
    by name."""
    from capybase.cegis import CounterexampleSet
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
    s_tree = _oid(repo, "rev-parse", "HEAD")
    git(repo, "checkout", "-q", "-b", "feat")
    (repo / "m.py").write_text(
        "def f():\n    return 2\n\ndef h():\n    return 5\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "R")
    r_tree = _oid(repo, "rev-parse", "HEAD")
    git(repo, "checkout", "-q", "main")
    (repo / "m.py").write_text(
        "def f():\n    return 1\n\ndef h():\n    return 5\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "T")
    t_tree = _oid(repo, "rev-parse", "HEAD")
    git(repo, "checkout", "-q", "-b", "halffix", "main")
    (repo / "m.py").write_text(
        "def f():\n    return 2\n\ndef h():\n    return 0\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "half-fix: f kept, h broken")
    halffix = _oid(repo, "rev-parse", "HEAD")
    g = GitBackend(repo)
    versions = {BehaviorVersion.SOURCE: s_tree,
                BehaviorVersion.REPLAY: r_tree,
                BehaviorVersion.TARGET: t_tree}

    def spec(pid, script, focus):
        return ProbeSpec(probe_id=pid,
                         command=(sys.executable, script),
                         cwd_rel="", focus=focus,
                         input_value=None, input_class="none",
                         origin_kind="type_constraint",
                         provenance="", region="", detail="")

    # x1: the replay-only f, discovered on T's tree (f stays 1)
    (x1,) = differential_run(
        g, [spec("pr-f", "pf.py", "f")],
        versions={**versions,
                  BehaviorVersion.CANDIDATE: t_tree}) \
        .candidates
    # x2: the agreed h, discovered on S's tree (h=0, pre-fork)
    (x2,) = differential_run(
        g, [spec("pr-h", "ph.py", "h")],
        versions={**versions,
                  BehaviorVersion.CANDIDATE: s_tree}) \
        .candidates

    s = CounterexampleSet()
    s.add(x1)
    s.add(x2)

    # C1, the half-fix: x1 PASSES (f=2 kept), x2 FAILS (h=0) —
    # a partial pass inside a failed run
    v_c1 = s.validate(g, versions=versions, candidate="C1",
                      candidate_oid=halffix)
    assert v_c1.passed_all is False
    assert [c.passed for c in v_c1.checks] == [True, False]

    # C2, S's tree: breaks x1 — passed by C1, so a
    # REINTRODUCTION by name, not merely unfixed
    v_c2 = s.validate(g, versions=versions, candidate="C2",
                      candidate_oid=s_tree)
    assert v_c2.reintroduced == (x1.counterexample_id,)
    assert v_c2.unfixed == ()


def test_the_set_is_proper_cegis(o17_repo):
    """The registration's story, live: C0 fails x1 (discovery
    retains it); C1 fixes x1 (the full pass is REMEMBERED); C2
    reintroduces x1 => immediately rejected, BY NAME. The add
    is idempotent (rediscovery is a no-op — the content-derived
    id), and the remembered pass survives the store roundtrip."""
    from capybase.cegis import CounterexampleSet
    cx = _witness(o17_repo)
    s = CounterexampleSet()
    assert s.add(cx) is True
    assert s.add(cx) is False          # rediscovery: no-op
    assert len(s) == 1 and s.ids() == \
        (cx.counterexample_id,)

    v0 = s.validate(o17_repo["git"],
                    versions=o17_repo["versions"],
                    candidate="C0",
                    candidate_oid=o17_repo["fumble"])
    assert v0.passed_all is False
    assert v0.unfixed == (cx.counterexample_id,)
    assert v0.reintroduced == ()       # never passed: not a
    #                             reintroduction, merely unfixed

    v1 = s.validate(o17_repo["git"],
                    versions=o17_repo["versions"],
                    candidate="C1",
                    candidate_oid=o17_repo["fix"])
    assert v1.passed_all is True

    v2 = s.validate(o17_repo["git"],
                    versions=o17_repo["versions"],
                    candidate="C2",
                    candidate_oid=o17_repo["fumble"])
    assert v2.passed_all is False
    assert v2.reintroduced == (cx.counterexample_id,)
    assert v2.unfixed == ()

    # the store roundtrip keeps the witness AND the remembered
    # pass — the reintroduction class survives it
    rt = CounterexampleSet.from_dict(json.loads(json.dumps(
        s.to_dict())))
    v2r = rt.validate(o17_repo["git"],
                      versions=o17_repo["versions"],
                      candidate="C2",
                      candidate_oid=o17_repo["fumble"])
    assert v2r.reintroduced == v2.reintroduced

    # an empty set validates trivially: all ZERO witnesses pass
    empty = CounterexampleSet.from_dict({})
    ve = empty.validate(o17_repo["git"],
                        versions=o17_repo["versions"],
                        candidate="X",
                        candidate_oid=o17_repo["fumble"])
    assert ve.passed_all is True and ve.checks == ()


def test_the_set_short_circuits_and_remembers(o17_repo):
    """Two witnesses: the first failure stops the gate (the
    second never runs — the check count proves it), and a full
    pass remembers BOTH witnesses for the reintroduction
    naming."""
    from capybase.cegis import CounterexampleSet
    cx = _witness(o17_repo)
    second = dataclasses.replace(cx,
                                 counterexample_id="cx-next")
    s = CounterexampleSet()
    s.add(cx)
    s.add(second)
    assert s.ids() == (cx.counterexample_id, "cx-next")

    failed = s.validate(o17_repo["git"],
                        versions=o17_repo["versions"],
                        candidate="bad",
                        candidate_oid=o17_repo["fumble"])
    assert failed.passed_all is False
    assert len(failed.checks) == 1     # the second never ran
    assert failed.unfixed == (cx.counterexample_id,)

    passed = s.validate(o17_repo["git"],
                        versions=o17_repo["versions"],
                        candidate="good",
                        candidate_oid=o17_repo["fix"])
    assert passed.passed_all is True and len(passed.checks) == 2

    reintroduced = s.validate(
        o17_repo["git"], versions=o17_repo["versions"],
        candidate="regressed",
        candidate_oid=o17_repo["fumble"])
    assert reintroduced.reintroduced == (cx.counterexample_id,)

    # garbled store entries: a pass for an unknown witness, a
    # non-string label, a non-CX witness entry
    d = s.to_dict()
    d["last_passed_by"]["cx-nonexistent"] = "C9"
    with pytest.raises(ValueError, match="unknown witness"):
        CounterexampleSet.from_dict(d)
    d = s.to_dict()
    d["last_passed_by"][cx.counterexample_id] = 7
    with pytest.raises(ValueError, match="string -> string"):
        CounterexampleSet.from_dict(d)
    d = s.to_dict()
    d["witnesses"] = [{"probe_id": "not a counterexample"}]
    with pytest.raises(ValueError):
        CounterexampleSet.from_dict(d)

    with pytest.raises(ValueError, match="Counterexamples"):
        CounterexampleSet().add(object())
    with pytest.raises(ValueError, match="candidate label"):
        s.validate(o17_repo["git"],
                   versions=o17_repo["versions"],
                   candidate="", candidate_oid=o17_repo["fix"])


def test_remembering_under_advancing_anchors():
    """The review's audit, pinned: a live rebase's TARGET
    advances between validations, and the remembering must be
    sound under both shapes. (1) The relation HOLDING under an
    advanced target (alt branched from main: f untouched) is a
    real pass — remembered. (2) A TRUE flip (all three of
    S/R/T differ -> interaction) is not a pass: it neither
    erases prior passes nor credits the unstable runner's
    label. The class-flip guard is the gate; the state only
    ever grows by consistent-class passes."""
    from capybase.cegis import CounterexampleSet
    repo = Path(subprocess.run(
        ["mktemp", "-d"], capture_output=True, text=True,
        check=True).stdout.strip())
    git(repo, "init", "-q", "-b", "main")
    (repo / "m.py").write_text("def f():\n    return 1\n")
    (repo / "probe.py").write_text("import m\nprint(m.f())\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "S")
    s_tree = _oid(repo, "rev-parse", "HEAD")
    git(repo, "checkout", "-q", "-b", "feat")
    (repo / "m.py").write_text("def f():\n    return 2\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "R")
    r_tree = _oid(repo, "rev-parse", "HEAD")
    git(repo, "checkout", "-q", "main")
    (repo / "g.py").write_text("G = 1\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "T")
    t_tree = _oid(repo, "rev-parse", "HEAD")
    git(repo, "checkout", "-q", "-b", "alt", "main")
    (repo / "g2.py").write_text("GG = 2\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "T-advanced (f untouched)")
    alt_tree = _oid(repo, "rev-parse", "HEAD")
    git(repo, "checkout", "-q", "-b", "drift", "main")
    (repo / "m.py").write_text("def f():\n    return 9\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "T-drifted (f=9)")
    drift_tree = _oid(repo, "rev-parse", "HEAD")
    g = GitBackend(repo)
    spec = ProbeSpec(probe_id="pr-f",
                     command=(sys.executable, "probe.py"),
                     cwd_rel="", focus="f", input_value=None,
                     input_class="none",
                     origin_kind="type_constraint",
                     provenance="", region="", detail="")
    v_orig = {BehaviorVersion.SOURCE: s_tree,
              BehaviorVersion.REPLAY: r_tree,
              BehaviorVersion.TARGET: t_tree}
    (x1,) = differential_run(
        g, [spec],
        versions={**v_orig,
                  BehaviorVersion.CANDIDATE: t_tree}) \
        .candidates
    s = CounterexampleSet()
    s.add(x1)
    s.validate(g, versions=v_orig, candidate="good",
               candidate_oid=r_tree)
    assert s.to_dict()["last_passed_by"] == \
        {x1.counterexample_id: "good"}

    # (1) the advanced target, relation holding: a real pass —
    # the label updates (the same witness, the newer anchors)
    v_alt = {BehaviorVersion.SOURCE: alt_tree,
             BehaviorVersion.REPLAY: r_tree,
             BehaviorVersion.TARGET: alt_tree}
    held = s.validate(g, versions=v_alt, candidate="newer",
                      candidate_oid=r_tree)
    assert held.passed_all is True
    assert held.checks[0].classification == "replay_only"
    assert s.to_dict()["last_passed_by"] == \
        {x1.counterexample_id: "newer"}

    # (2) the drifted target (all three differ -> interaction):
    # not a pass — good's remembered label SURVIVES and the
    # unstable runner is not credited
    v_drift = {BehaviorVersion.SOURCE: s_tree,
               BehaviorVersion.REPLAY: r_tree,
               BehaviorVersion.TARGET: drift_tree}
    flipped = s.validate(g, versions=v_drift,
                         candidate="drift-runner",
                         candidate_oid=r_tree)
    assert flipped.passed_all is False
    assert flipped.checks[0].classification == "interaction"
    assert flipped.checks[0].passed is False
    assert s.to_dict()["last_passed_by"] == \
        {x1.counterexample_id: "newer"}


def test_the_reproducer_is_the_run(o17_repo):
    """The review's headline find: rerun_witness anchors the
    reproducer to the witness's PROBE IDENTITY (the input
    fingerprint SA6 validated) — a tampered or badly-shrunk
    minimal_input would otherwise silently rerun a DIFFERENT
    probe and judge the wrong witness (the class-flip guard
    only caught that by accident). A non-string cwd_rel is
    garbled, not silently re-aimed at the repo root; the honest
    witness reruns both ways."""
    cx = _witness(o17_repo)
    tampered = dataclasses.replace(
        cx, minimal_input={"command": [sys.executable,
                                       "other-script"],
                           "cwd_rel": ""})
    # RR20-64 EVOLVED: the tamper shape (a foreign command, no
    # stamp) now names itself honestly — 'neither its recorded
    # command nor a stamped shrunk input'
    with pytest.raises(ValueError,
                       match="neither its recorded command"):
        rerun_witness(o17_repo["git"], tampered,
                      versions=o17_repo["versions"],
                      candidate_oid=o17_repo["fix"])
    bad_cwd = dataclasses.replace(
        cx, minimal_input={"command":
                               list(cx.minimal_input["command"]),
                           "cwd_rel": 7})
    with pytest.raises(ValueError, match="cwd_rel"):
        rerun_witness(o17_repo["git"], bad_cwd,
                      versions=o17_repo["versions"],
                      candidate_oid=o17_repo["fix"])
    # the honest witness still reruns both directions
    fixed = rerun_witness(o17_repo["git"], cx,
                          versions=o17_repo["versions"],
                          candidate_oid=o17_repo["fix"])
    fumbled = rerun_witness(o17_repo["git"], cx,
                            versions=o17_repo["versions"],
                            candidate_oid=o17_repo["fumble"])
    assert fixed.passed and not fumbled.passed


def test_rr20_64_stamped_shrunk_witness_reruns(o17_repo):
    """RR20-64 (fails pre-fix: the guard compared EVERY reproducer
    to the PROBE's fingerprint — the original command's hash — so a
    legitimately SHRUNK reproducer (SA7 delta debugging) raised
    'tampered with or badly shrunk' and the CEGIS round died the
    moment minimization SUCCEEDED): the shrunk input carries its OWN
    stamp (minimize stamps it at shrink time) and the gate verifies
    THAT; the tamper shapes still refuse."""
    import dataclasses
    import sys as _sys

    cx = _witness(o17_repo)
    shrunk = dataclasses.replace(
        cx, minimal_input={
            "command": list(cx.minimal_input["command"])[:1],
            "cwd_rel": cx.minimal_input.get("cwd_rel", ""),
            # the stamp minimize would have written
            "input_fingerprint": _fingerprint_of(
                list(cx.minimal_input["command"])[:1],
                cx.minimal_input.get("cwd_rel", "")),
        })
    # the stamped shrunk witness passes the identity gate (its rerun
    # outcome is whatever the probe does — the gate must NOT raise)
    try:
        rerun_witness(o17_repo["git"], shrunk,
                      versions=o17_repo["versions"],
                      candidate_oid=o17_repo["fix"])
    except ValueError as e:
        raise AssertionError(f"stamped shrunk witness refused: {e}")
    # a WRONG stamp still refuses
    bad = dataclasses.replace(
        shrunk, minimal_input={
            **shrunk.minimal_input, "input_fingerprint": "0" * 16})
    import pytest as _pytest
    with _pytest.raises(ValueError, match="minimal_input fingerprint"):
        rerun_witness(o17_repo["git"], bad,
                      versions=o17_repo["versions"],
                      candidate_oid=o17_repo["fix"])


def _fingerprint_of(command, cwd_rel):
    from capybase.semantic_assurance import _input_fingerprint
    return _input_fingerprint(list(command), cwd_rel)


def test_rr22_19_deserialized_classifications_keep_identity():
    """RR22-19 DISPOSITIONED OBSERVATION-FALSE (freeze pin, green both
    sides, live-probed): the claim was that a reloaded Counterexample
    carries a classification that fails `is not` against the fresh
    one — 'the class flipped from PRESERVED to PRESERVED'. It cannot:
    BehaviorClass is a plain Enum, and Python enums deserialize to the
    CANONICAL SINGLETON member by design — by-value construction
    (exactly what Counterexample.from_dict does), pickle, and deepcopy
    all return the identical object (each probed True), so the in-
    process comparison in rerun_witness is exact on every reachable
    state. Identity would require a re-imported duplicate module — no
    live path. The blueprint's != is behaviorally identical churn."""
    import copy
    import pickle

    from capybase.counterexample import (
        BehaviorClass, Counterexample, ProbeRef,
    )
    member = BehaviorClass.BOTH_AGREE
    assert BehaviorClass(member.value) is member
    assert pickle.loads(pickle.dumps(member)) is member
    assert copy.deepcopy(member) is member
    # the real deserialization path: to_dict -> from_dict round-trip
    cx = Counterexample(
        counterexample_id="cx1",
        probe=ProbeRef(probe_id="p1", command=["echo"]),
        classification=member,
        violated_obligations=("SA3-1",),
    )
    cx2 = Counterexample.from_dict(cx.to_dict())
    assert cx2.classification is cx.classification
    # the comparison rerun_witness makes is False (no flip)
    assert not (cx2.classification is not cx.classification)


def test_rr27_03_identity_doors_and_canonical_class_compare():
    """RR27-03 (Leg A + the timeout door adopted — fails pre-fix;
    Leg B's forget-on-failure REJECTED as pinned design): (A) a
    counterexample without a probe ref crashed the rerun at
    cx.probe.command (and would crash again at probe_id) — the probe
    ref is the witness's IDENTITY (the tamper-check architecture
    binds the reproducer to it); it refuses EARLY with a named error.
    The classification compare used `is not` and the flip-note read
    .value — a STRING classification (hand-built/deserialized shape)
    read as a false flip whose note then crashed on the missing
    .value; both sides canonicalize to their string value now (enum
    value equality IS identity — BehaviorClass values are unique —
    so the enum path is unchanged). (timeout) a bool/non-numeric/
    non-finite/non-positive timeout refuses at the door (NaN crashed
    communicate downstream; 0 killed every valid run at once).

    LEG B (forget _last_passed_by on failure) REJECTED: the sticky
    memory is the PINNED design — _last_passed_by is SERIALIZED
    (to_dict/from_dict), four pins encode remembering, and the
    roundtrip pin demands that re-evaluating the SAME breaking
    candidate against the restored store still reads reintroduced
    (validate is deterministic per candidate); a forget-on-failure
    made the second evaluation read unfixed (my own first cut broke
    test_the_set_is_proper_cegis's roundtrip assert — caught by the
    suite before commit). The docstring's own words define the
    sticky reading: 'a remembered pass, broken again'."""
    from types import SimpleNamespace as NS
    import pytest
    import capybase.cegis as C
    from capybase.counterexample import Counterexample, ProbeRef
    from capybase.semantic_assurance import (
        BehaviorClass, BehaviorVersion,
    )

    # Leg A: the None probe refuses EARLY with a named error
    # (pre-fix: AttributeError 'NoneType' object has no 'command')
    cx_none = Counterexample(
        counterexample_id="cx_null", probe=None,
        classification=BehaviorClass.REPLAY_ONLY,
        minimal_input={"command": ["echo", "t"]})
    with pytest.raises(ValueError, match="no probe ref"):
        C.rerun_witness(None, cx_none, versions={}, candidate_oid="a")

    # the timeout door (pre-fix: NaN/0 reached the subprocess layer)
    ref = ProbeRef(probe_id="p", command=["echo"], cwd_rel="",
                   input_fingerprint="", environment_fingerprint="")
    for bad in (0, -5, float("nan"), float("inf"), True):
        with pytest.raises(ValueError, match="finite positive"):
            C.rerun_witness(
                None,
                NS(counterexample_id="x", probe=ref,
                   minimal_input={"command": ["echo"]},
                   classification=BehaviorClass.REPLAY_ONLY),
                versions={}, candidate_oid="a", timeout=bad)

    # the canonical class compare through the real rerun path
    vers = {v: "oid" for v in BehaviorVersion
            if v != BehaviorVersion.CANDIDATE}
    obs = {v: object() for v in BehaviorVersion}
    cx_str = NS(counterexample_id="cx", probe=ref,
                minimal_input={"command": ["echo"]},
                classification="replay_only")
    _orig_run, _orig_cls = (C.run_behavior_probe,
                            C.classify_behavior)
    try:
        C.run_behavior_probe = lambda *a, **k: obs
        # same value: NOT a flip (pre-fix: `enum is not str` read a
        # false flip and the note crashed on the string's .value)
        C.classify_behavior = lambda *a: NS(
            classification=BehaviorClass.REPLAY_ONLY,
            candidate_preserved=True)
        wc = C.rerun_witness(None, cx_str, versions=vers,
                             candidate_oid="c")
        assert wc.passed is True and wc.note == ""
        # a genuine flip names BOTH sides in words
        C.classify_behavior = lambda *a: NS(
            classification=BehaviorClass.TARGET_ONLY,
            candidate_preserved=False)
        wc2 = C.rerun_witness(None, cx_str, versions=vers,
                              candidate_oid="c")
        assert wc2.passed is False
        assert "from replay_only to target_only" in wc2.note
        # the enum path is unchanged (control)
        cx_enum = NS(counterexample_id="cx2", probe=ref,
                     minimal_input={"command": ["echo"]},
                     classification=BehaviorClass.REPLAY_ONLY)
        C.classify_behavior = lambda *a: NS(
            classification=BehaviorClass.REPLAY_ONLY,
            candidate_preserved=True)
        assert C.rerun_witness(
            None, cx_enum, versions=vers,
            candidate_oid="c").passed is True
    finally:
        C.run_behavior_probe, C.classify_behavior = (
            _orig_run, _orig_cls)
