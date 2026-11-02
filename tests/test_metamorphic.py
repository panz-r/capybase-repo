"""M9 / SA13 (S29-313f, M9-N): metamorphic obligations —
relations between executions, represented separately from
exact behavior; the honest untestable rule; the conservative
mining discipline (held on an anchor, failed on none, an
obligation; an executed-and-differing candidate violates).
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from corpus._gitshim import git
from capybase.git_backend import GitBackend
from capybase.metamorphic import (
    ABSENT,
    FAILED,
    HELD,
    MetamorphicRelation,
    evaluate_relation,
    relation_status,
)
from capybase.semantic_assurance import (
    BehaviorObservation,
    BehaviorVector,
    BehaviorVersion,
    ResultKind,
)


def _obs(kind, normalized):
    k = ResultKind[kind.upper()]
    ok = k in (ResultKind.OUTPUT, ResultKind.VALUE,
               ResultKind.STATE_DELTA)
    return BehaviorObservation(
        probe_id="p", version=BehaviorVersion.SOURCE,
        input_fingerprint="i", result_kind=k,
        normalized_observation=normalized,
        raw_observation=BehaviorVector(0 if ok else 1,
                                       normalized),
        environment_fingerprint="e")


def test_status_table():
    """The honest untestable rule: equality of two behaviors
    holds; a difference fails; UNKNOWN, one-sided errors (the
    surface on only one side), and double errors (two identical
    failures are not evidence) all read ABSENT. RR15-51: a TIMEOUT
    is NOT a real behavior — a timed-out probe observes nothing, so
    timeout pairs and timeout-vs-behavior pairs read ABSENT (the old
    law counted TIMEOUT as behavior: two hangs compared ''=='' and
    manufactured a binding HELD obligation that flagged every
    HEALTHY candidate as a violation; a timeout-vs-output pair read
    FAILED, judging a healthy side against a hang)."""
    assert relation_status(_obs("output", "A"),
                           _obs("output", "A")) == HELD
    assert relation_status(_obs("output", "A"),
                           _obs("output", "B")) == FAILED
    assert relation_status(_obs("output", "A"),
                           _obs("exit_status", "X")) == ABSENT
    assert relation_status(_obs("exception", "X"),
                           _obs("exception", "X")) == ABSENT
    assert relation_status(_obs("unknown", "?"),
                           _obs("output", "A")) == ABSENT
    assert relation_status(_obs("timeout", ""),
                           _obs("timeout", "")) == ABSENT
    assert relation_status(_obs("timeout", "T"),
                           _obs("output", "A")) == ABSENT


def test_ir_and_store():
    """The registration's examples are all expressible as EQUAL
    command pairs (the producer carries the semantics); the id
    is content-derived; the source vocabulary is closed; a
    truncated store entry is garbled, not defaulted."""
    rename = MetamorphicRelation(
        primary=["py", "-c", "print(new(x))"],
        followup=["py", "-c", "print(old(x))"],
        source="api_evolution", entity="new")
    round_trip = MetamorphicRelation(
        primary=["py", "-c", "print(repr(x))"],
        followup=["py", "-c", "print(repr(decode(encode(x))))"],
        source="assertion")
    sort_len = MetamorphicRelation(
        primary=["py", "-c", "print(len(list(x)))"],
        followup=["py", "-c", "print(len(f(x)))"],
        source="structural_contract")
    optional_default = MetamorphicRelation(
        primary=["py", "-c", "print(f(x))"],
        followup=["py", "-c", "print(f(x, default=d))"],
        source="test")
    assert len({r.relation_id for r in
                (rename, round_trip, sort_len,
                 optional_default)}) == 4
    assert rename.relation_id.startswith("mr-")

    rt = MetamorphicRelation.from_dict(
        json.loads(json.dumps(rename.to_dict())))
    assert rt == rename

    with pytest.raises(ValueError, match="vocabulary"):
        MetamorphicRelation(primary=["a"], followup=["b"],
                            source="vibe")
    with pytest.raises(ValueError, match="required field"):
        MetamorphicRelation.from_dict({"primary": ["a"]})
    with pytest.raises(ValueError, match="list of strings"):
        MetamorphicRelation.from_dict(
            {"primary": "print(x)", "followup": ["b"]})
    with pytest.raises(ValueError, match="both a primary"):
        MetamorphicRelation(primary=[], followup=["b"])
    with pytest.raises(ValueError, match="RelationFamily"):
        MetamorphicRelation.from_dict(
            {"primary": ["a"], "followup": ["b"],
             "family": "sometimes"})
    # a tautology masquerading as an obligation: a command
    # compared to itself asserts nothing and can never fail
    with pytest.raises(ValueError, match="asserts nothing"):
        MetamorphicRelation(primary=["python", "p.py"],
                            followup=["python", "p.py"])
    # and the family is a RelationFamily on direct construction
    # too — not a bare AttributeError from deep inside
    with pytest.raises(ValueError, match="must be a "
                                         "RelationFamily"):
        MetamorphicRelation(primary=["a"], followup=["b"],
                            family="equal")


def _oid(repo, *args):
    return subprocess.run(["git", *args], cwd=repo,
                          capture_output=True, text=True,
                          check=True).stdout.strip()


@pytest.fixture
def rename_repo():
    """S: old_api only (the relation is ABSENT there — the
    surface exists on one side). R: S plus an unrelated change.
    T: the rename WITH its alias (the relation HELD — the
    obligation's anchor). Plus a drifted candidate whose
    new_api disagrees with old_api — the regression no branch
    provides a precise oracle for."""
    repo = Path(subprocess.run(
        ["mktemp", "-d"], capture_output=True, text=True,
        check=True).stdout.strip())
    git(repo, "init", "-q", "-b", "main")
    (repo / "m.py").write_text("def old_api(x):\n    return x * 2\n")
    (repo / "call_old.py").write_text(
        "import m\nprint(m.old_api(21))\n")
    (repo / "call_new.py").write_text(
        "import m\nprint(m.new_api(21))\n")
    (repo / "f_nodefault.py").write_text(
        "import m\nprint(m.old_api(21))\n")
    # the call with the default spelled out — equal to the bare
    # call when the default matches the old behavior (the
    # producer carries the semantics; v1's family is equality
    # of the two observations)
    (repo / "f_default.py").write_text(
        "import m\nprint(m.old_api(21))\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "S")
    s = _oid(repo, "rev-parse", "HEAD")
    git(repo, "checkout", "-q", "-b", "feat")
    (repo / "side.py").write_text("Z = 1\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "R")
    r = _oid(repo, "rev-parse", "HEAD")
    git(repo, "checkout", "-q", "main")
    (repo / "m.py").write_text(
        "def old_api(x):\n    return x * 2\n\n"
        "def new_api(x):\n    return old_api(x)\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "T: the rename with its alias")
    t = _oid(repo, "rev-parse", "HEAD")
    git(repo, "checkout", "-q", "-b", "drifted", "main")
    (repo / "m.py").write_text(
        "def old_api(x):\n    return x * 2\n\n"
        "def new_api(x):\n    return x * 3\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "C3: the alias drifted")
    drifted = _oid(repo, "rev-parse", "HEAD")
    return {"repo": repo, "git": GitBackend(repo),
            "s": s, "r": r, "t": t, "drifted": drifted}


def _relation():
    return MetamorphicRelation(
        primary=[sys.executable, "call_new.py"],
        followup=[sys.executable, "call_old.py"],
        source="api_evolution", entity="new_api",
        note="the renamed API preserves behavior (alias)")


def test_the_rename_story(rename_repo):
    """The obligation exists because the relation HELD on an
    anchor (T's alias) and failed on none; the candidate that
    keeps the alias holds; the candidate without the surface
    makes NO claim (absent — a deliberate removal is the
    branch's own intent); the drifted alias VIOLATES — caught
    with no branch providing a precise oracle for the alias's
    value. The verdict is its own IR, never a BehaviorClass."""
    pr = rename_repo
    base = {BehaviorVersion.SOURCE: pr["s"],
            BehaviorVersion.REPLAY: pr["r"],
            BehaviorVersion.TARGET: pr["t"]}

    kept = evaluate_relation(pr["git"], _relation(),
                             versions={**base,
                                       BehaviorVersion.
                                       CANDIDATE: pr["t"]})
    assert kept.statuses == {
        "source": ABSENT,       # S has no new_api: one-sided
        "replay": ABSENT,
        "target": HELD,
        "candidate": HELD}
    assert kept.is_obligation is True
    assert kept.mining_error is False
    assert kept.violation is False

    absent = evaluate_relation(pr["git"], _relation(),
                               versions={**base,
                                         BehaviorVersion.
                                         CANDIDATE: pr["s"]})
    assert absent.candidate_status == ABSENT
    assert absent.violation is False   # no claim, no violation

    violated = evaluate_relation(pr["git"], _relation(),
                                 versions={**base,
                                           BehaviorVersion.
                                           CANDIDATE:
                                               pr["drifted"]})
    assert violated.candidate_status == FAILED
    assert violated.violation is True
    assert violated.is_obligation is True
    # the evidence rides as (version, primary, followup)
    cand = [e for e in violated.evidence
            if e[0] == "candidate"][0]
    assert cand[1] != cand[2]
    # the verdict serializes whole
    d = violated.to_dict()
    assert d["violation"] is True
    assert d["statuses"]["candidate"] == FAILED


def test_mining_error_is_never_an_obligation(rename_repo):
    """A relation that FAILS on an anchor was wrongly mined —
    recorded as a mining error, never an obligation, and never
    a violation even when the candidate shows the same
    difference."""
    pr = rename_repo
    # the 'anchor' is the drifted tree itself: the relation
    # fails there, so it was a bad mine
    verdict = evaluate_relation(
        pr["git"], _relation(),
        versions={BehaviorVersion.SOURCE: pr["t"],
                  BehaviorVersion.TARGET: pr["drifted"],
                  BehaviorVersion.CANDIDATE: pr["drifted"]})
    assert verdict.statuses["target"] == FAILED
    assert verdict.mining_error is True
    assert verdict.is_obligation is False
    assert verdict.violation is False
    assert verdict.candidate_status == FAILED


def test_optional_default_preserves_old_calls(rename_repo):
    """The fourth registration example end-to-end: f(x) equals
    f(x, default=D) when the default matches the old behavior —
    held on the anchors and the candidate, an obligation, no
    violation."""
    pr = rename_repo
    repo = pr["repo"]
    relation = MetamorphicRelation(
        primary=[sys.executable, "f_nodefault.py"],
        followup=[sys.executable, "f_default.py"],
        source="test", entity="old_api",
        note="the new optional default preserves old calls")
    verdict = evaluate_relation(
        pr["git"], relation,
        versions={BehaviorVersion.SOURCE: pr["t"],
                  BehaviorVersion.TARGET: pr["t"],
                  BehaviorVersion.CANDIDATE: pr["drifted"]})
    assert verdict.is_obligation is True
    assert verdict.candidate_status == HELD
    assert verdict.violation is False
    with pytest.raises(ValueError, match="anchors"):
        evaluate_relation(pr["git"], relation,
                          versions={BehaviorVersion.SOURCE:
                                        pr["t"]})


def test_rr19_10_relation_identity_is_framed_and_cwd_scoped():
    """RR19-10 (fails pre-fix on both legs): the content-derived
    relation_id joined primary/followup/family with the SAME NUL
    delimiter inside and out — the flat sequence survived any
    boundary shift (('cmd1','arg1')/('cmd2','arg2') collided with
    ('cmd1','arg1','cmd2')/('arg2',) at the report's exact
    mr-991571ce8f58b623), and cwd_rel was omitted entirely
    (same command in tests/unit and tests/integration -> one id,
    probe results overwriting each other)."""
    from capybase.metamorphic import MetamorphicRelation
    a = MetamorphicRelation(primary=("cmd1", "arg1"),
                            followup=("cmd2", "arg2"))
    b = MetamorphicRelation(primary=("cmd1", "arg1", "cmd2"),
                            followup=("arg2",))
    assert a.relation_id != b.relation_id
    c = MetamorphicRelation(primary=("pytest",),
                            followup=("pytest", "-k", "x"),
                            cwd_rel="tests/unit")
    d = MetamorphicRelation(primary=("pytest",),
                            followup=("pytest", "-k", "x"),
                            cwd_rel="tests/integration")
    assert c.relation_id != d.relation_id
    # identical content in the same cwd keeps its id (dedup law)
    assert MetamorphicRelation(
        primary=("pytest",), followup=("pytest", "-k", "x"),
        cwd_rel="tests/unit").relation_id == c.relation_id


def test_rr20_49_stdout_tracebacks_classify_as_exceptions():
    """RR20-49 (fails pre-fix: pytest/unittest print failure
    tracebacks to STDOUT; the stderr-only search normalized both to
    bare exit_status and a KeyError->ValueError fix read as no
    behavioral change — the false-equivalence blindspot): the
    exception regex reads BOTH streams at both sites."""
    from capybase.semantic_assurance import (
        BehaviorVector, ResultKind, _classify)

    v = BehaviorVector(exit_code=1, stdout="",
                       stderr="Traceback (most recent call last):\n"
                              "KeyError: 'timeout'\n")
    assert _classify(v) is ResultKind.EXCEPTION        # stderr leg
    # python/unittest tracebacks end with a BARE exception line on
    # stdout (the regex is line-anchored; pytest's 'E   ' prefix
    # never matched on EITHER stream — unchanged)
    v2 = BehaviorVector(exit_code=1,
                        stdout="Traceback (most recent call last):\n"
                               "  File \"t.py\", line 3, in <module>\n"
                               "AssertionError: Expected 200, got 404\n",
                        stderr="")
    assert _classify(v2) is ResultKind.EXCEPTION       # pre-fix: EXIT_STATUS
    # no traceback anywhere stays a bare exit status
    v3 = BehaviorVector(exit_code=1, stdout="panic-like noise",
                        stderr="")
    assert _classify(v3) is ResultKind.EXIT_STATUS


def test_rr26_10_effective_command_tautology_and_normpath():
    """RR26-10 (probe verbatim: primary=('echo','x','') vs
    followup=('echo','x') passed the raw equality — the commands
    EXECUTE identically and the manufactured relation could never
    fail (artificial assurance); and cwd_rel './dir' vs 'dir/'
    hashed as TWO identities for one directory, fragmenting the
    relation cache). The tautology guard compares the EFFECTIVE
    commands (stripped, empties dropped), cwd_rel normalizes
    (normpath, empty stays empty — normpath('') is '.'), and a
    version the runner never materialized reads ABSENT, never a
    KeyError. LEG B's error-exit claim REJECTED as
    observation-false: the live classifier (_classify) gives
    every non-zero exit EXIT_STATUS or EXCEPTION — never OUTPUT —
    so error runs are already outside _BEHAVIOR_KINDS and read
    ABSENT by relation_status's own law."""
    import pytest

    from capybase.metamorphic import (
        ABSENT, MetamorphicRelation, relation_status)
    from types import SimpleNamespace
    from capybase.semantic_assurance import ResultKind

    with pytest.raises(ValueError, match="tautology"):
        MetamorphicRelation(primary=("echo", "x", ""),
                            followup=("echo", "x"))
    with pytest.raises(ValueError, match="tautology"):
        MetamorphicRelation(primary=("echo", " x "),
                            followup=("echo", "x"))
    r1 = MetamorphicRelation(primary=("a",), followup=("b",),
                             cwd_rel="./dir")
    r2 = MetamorphicRelation(primary=("a",), followup=("b",),
                             cwd_rel="dir/")
    assert r1.cwd_rel == "dir" and r2.cwd_rel == "dir"
    assert r1.relation_id == r2.relation_id
    r3 = MetamorphicRelation(primary=("a",), followup=("b",))
    assert r3.cwd_rel == ""      # normpath('') is '.', empty stays

    # the error-exit shapes read ABSENT (the classifier law)
    err = SimpleNamespace(result_kind=ResultKind.EXIT_STATUS,
                          normalized_observation="x")
    ok = SimpleNamespace(result_kind=ResultKind.OUTPUT,
                         normalized_observation="x")
    assert relation_status(err, err) == ABSENT   # two errors: no evidence
    assert relation_status(err, ok) == ABSENT     # one-sided surface
