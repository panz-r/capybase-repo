"""M9 / SA7 (S29-313f, M9-H): counterexample minimization —
delta debugging over the structured input; the shrink invariant
(same class, same expectation, same divergence); the honesty
rules (bad baseline, flaky oracle, budget, the fresh belt).
"""

from __future__ import annotations

import json
import sys

import pytest

import capybase.semantic_assurance as sa
from capybase.counterexample import (
    counterexample_from,
    probe_ref_from,
)
from capybase.minimize import (
    MinimizationReport,
    minimize_counterexample,
    minimize_input,
    same_violation,
)
from capybase.semantic_assurance import (
    BehaviorClass,
    BehaviorClassification,
)

INPUT = {
    "args": ["run", "--verbose", "--timeout", "30", "--color",
             "always", "--log-file", "/var/tmp/x.log", "--trace"],
    "env": {"LOG_LEVEL": "debug", "EXTRA_FLAG": "x",
            "REGION": "us-east-1"},
    "retries": 3,
    "note": "captured from the fumbled run",
}


def _wants_timeout(v) -> bool:
    return "--timeout" in v.get("args", [])


def test_canonical_shrink():
    """The registration's own example: 4KB of noise -> the
    minimal witness. Keys drop, the list ddmins to the one
    load-bearing item, the result is monotone, deterministic,
    and belt-verified."""
    out, rep = minimize_input(INPUT, _wants_timeout)
    assert out == {"args": ["--timeout"]}
    assert rep.final_recheck_passed and rep.baseline_reproduced
    assert not rep.budget_exhausted
    assert rep.minimized_size < rep.original_size
    # determinism, call-count included
    out2, rep2 = minimize_input(INPUT, _wants_timeout)
    assert out2 == out and rep2.predicate_calls == rep.predicate_calls
    # the original is never mutated
    assert INPUT["retries"] == 3 and len(INPUT["args"]) == 9


def test_scalar_ladder():
    """A value the predicate DEPENDS ON survives as its simplest
    tolerated form: retries >= 1 keeps the key and walks 3 -> 1;
    a dict string the predicate ignores walks to ''."""
    def wants_retries(v):
        return v.get("retries", 0) >= 1 and "--timeout" in \
            v.get("args", [])

    out, _ = minimize_input(INPUT, wants_retries)
    assert out == {"args": ["--timeout"], "retries": 1}

    def wants_name(v):
        return isinstance(v.get("name", None), str)

    out2, _ = minimize_input({"name": "a" * 400}, wants_name)
    assert out2 == {"name": ""}

    # bool-first ladder order: a True the predicate requires
    # stays True; one it ignores walks to False
    out3, _ = minimize_input({"flag": True, "keep": 1},
                             lambda v: v.get("keep") == 1)
    assert out3 == {"keep": 1}
    # and a False stays a BOOL even when 0 would satisfy the
    # predicate (False == 0 in python) — type preservation, not
    # just value minimization
    out4, _ = minimize_input({"flag": False},
                             lambda v: v.get("flag") == 0)
    assert out4 == {"flag": False}
    assert isinstance(out4["flag"], bool)


def test_entry_guards():
    """A clear boundary at the door beats a deep '<' not
    supported TypeError from sorted() mid-shrink: the structured
    input is a dict with string keys (SA6's contract)."""
    with pytest.raises(ValueError, match="must be a dict"):
        minimize_input([1, 2], lambda v: True)
    with pytest.raises(ValueError, match="strings"):
        minimize_input({1: "a", "b": 2}, lambda v: True)


def test_nested_recursion():
    """The shrink reaches into dicts-in-lists-in-dicts and
    collapses everything the witness does not need."""
    nested = {
        "payload": {"list": [1, 2, 3, {"deep": "value",
                                       "junk": "x", "more": "y"}],
                    "keep": 5, "drop": 9},
        "header": {"id": "abc"},
    }
    out, rep = minimize_input(
        nested, lambda v: "value" in json.dumps(v))
    assert out == {"payload": {"list": [{"deep": "value"}]}}
    assert rep.final_recheck_passed


def _cls(cls, expected="", candidate="", preserved=False,
         witness=None):
    return BehaviorClassification(
        probe_id="p", classification=cls, expected=expected,
        candidate_preserved=preserved,
        witness=witness if witness is not None else
        {"normalized": {"candidate": candidate}})


def test_same_violation():
    """The shrink invariant as a predicate: the SAME class, the
    SAME derived expectation, the SAME candidate divergence — a
    minimized input that flips to a different violation has
    minimized a different bug."""
    baseline = _cls(BehaviorClass.REPLAY_ONLY, "None", "ValueError")
    matches = same_violation(baseline)
    assert matches(_cls(BehaviorClass.REPLAY_ONLY, "None",
                        "ValueError"))
    assert not matches(_cls(BehaviorClass.TARGET_ONLY, "None",
                            "ValueError"))
    assert not matches(_cls(BehaviorClass.REPLAY_ONLY, "0",
                            "ValueError"))
    assert not matches(_cls(BehaviorClass.REPLAY_ONLY, "None",
                            "a third behavior"))
    # preserved (or undecided) classifications never match —
    # there is no violation to reproduce
    assert not matches(_cls(BehaviorClass.REPLAY_ONLY, "None",
                            "None", preserved=True))


def test_bad_baseline():
    """You cannot minimize what does not reproduce: the input
    returns itself, flagged, after exactly one oracle call."""
    out, rep = minimize_input(INPUT, lambda v: False)
    assert out == INPUT
    assert rep.baseline_reproduced is False
    assert rep.final_recheck_passed is False
    assert rep.predicate_calls == 1


def test_flaky_oracle_returns_original():
    """An oracle that accepts candidates and then flips is the
    dangerous shape: the FRESH belt (budget- and cache-bypassing
    — the build's live find was that a cached belt could never
    fail) catches it and the ORIGINAL input comes back, never a
    wrong witness."""
    calls = {"n": 0}

    def flaky(v):
        calls["n"] += 1
        return calls["n"] <= 3     # the baseline + two accepts

    out, rep = minimize_input(INPUT, flaky, max_calls=64)
    assert out == INPUT
    assert rep.final_recheck_passed is False
    assert rep.baseline_reproduced is True


def test_budget():
    """The budget stops shrinking but not the belt: the belt is
    a REAL call and may exceed max_calls by exactly one."""
    out, rep = minimize_input(INPUT, _wants_timeout, max_calls=2)
    assert rep.budget_exhausted is True
    assert rep.final_recheck_passed is True
    assert rep.predicate_calls == 3
    # whatever came back was verified or is the untouched input
    assert _wants_timeout(out) or out == INPUT


def _o17_cx():
    """The O17 counterexample with a noisy reproducer to shrink."""
    from capybase.semantic_assurance import (
        BehaviorObservation,
        BehaviorVector,
        BehaviorVersion,
        ResultKind,
        behavioral_obligation_from,
        classify_behavior,
    )
    cmd = ["python", "-c", "x"]
    in_f = sa._input_fingerprint(cmd, "")

    def obs(version, normalized):
        return BehaviorObservation(
            probe_id="p-o17", version=version, input_fingerprint=in_f,
            result_kind=ResultKind.OUTPUT,
            normalized_observation=normalized,
            raw_observation=BehaviorVector(exit_code=0,
                                           stdout=normalized),
            environment_fingerprint="envf123")

    s = obs(BehaviorVersion.SOURCE, "ValueError")
    r = obs(BehaviorVersion.REPLAY, "None")
    t = obs(BehaviorVersion.TARGET, "ValueError")
    c = obs(BehaviorVersion.CANDIDATE, "ValueError")
    probe = probe_ref_from(cmd, (s, r, t, c))
    cls = classify_behavior(s, r, t, c)
    return counterexample_from(
        cls, behavioral_obligation_from(cls), probe=probe,
        minimal_input={"command": [sys.executable,
                                   "probe.py"],
                       "cwd_rel": "",
                       "args": ["run", "--timeout", "30"],
                       "env": {"A": "1"}})


def test_minimize_counterexample():
    """The registration's consumer seam: a counterexample
    shrinks BEFORE it reaches a model or the evidence store. The
    id is UNCHANGED (it hashes the violation, not the
    reproducer — the re-minimized witness is the SAME violation
    SA12's set must recognize); a flaky oracle returns the
    original object; the original is never mutated."""
    cx = _o17_cx()
    cx2, rep = minimize_counterexample(
        cx, lambda v: "--timeout" in v.get("args", []))
    # the noise shrinks; the reproducer floor holds
    # RR20-64: the shrunk reproducer carries its OWN fingerprint
    # stamp (the CEGIS rerun gate's binding for minimized inputs)
    from capybase.semantic_assurance import _input_fingerprint
    assert cx2.minimal_input == {
        "command": [sys.executable, "probe.py"],
        "cwd_rel": "", "args": ["--timeout"],
        "input_fingerprint": _input_fingerprint(
            [sys.executable, "probe.py"], "")}
    assert cx2.counterexample_id == cx.counterexample_id
    assert cx2.violated_obligations == cx.violated_obligations
    assert cx.minimal_input["env"] == {"A": "1"}   # untouched
    assert rep.final_recheck_passed

    calls = {"n": 0}

    def flaky(v):
        calls["n"] += 1
        return calls["n"] <= 2

    cx3, rep3 = minimize_counterexample(cx, flaky)
    assert cx3 is cx and rep3.final_recheck_passed is False

    with pytest.raises(ValueError, match="Counterexample"):
        minimize_counterexample({"args": []}, lambda v: True)


def test_the_reproducer_floor():
    """The M9-chain probe's find: a contract-compliant-but-
    sloppy predicate (always true) let the greedy key-drop eat
    the REPRODUCER itself — minimal_input came back without
    its command, and SA11's gate correctly refused the witness
    as a story. The shrink now holds the reproducer (command/
    cwd_rel) out of the shrinkable space and merges it into
    every candidate the predicate sees: the noise shrinks, the
    reproducer survives, the id is stable, and the CEGIS gate
    accepts the minimized witness."""
    from capybase.cegis import rerun_witness  # noqa: F401  (the gate imports clean)
    cx = _o17_cx()
    sloppy = minimize_counterexample(cx, lambda v: True)
    cx2, rep = sloppy
    assert cx2.minimal_input.get("command") == \
        cx.minimal_input["command"]
    assert cx2.minimal_input.get("cwd_rel") == \
        cx.minimal_input["cwd_rel"]
    # the noise around the reproducer is gone (RR20-64: beside the
    # reproducer's own fingerprint STAMP — the CEGIS gate's binding
    # for minimized inputs)
    from capybase.semantic_assurance import _input_fingerprint
    assert set(cx2.minimal_input) == \
        {"command", "cwd_rel", "input_fingerprint"}
    assert cx2.minimal_input["input_fingerprint"] == \
        _input_fingerprint(cx2.minimal_input["command"],
                           cx2.minimal_input["cwd_rel"])
    assert cx2.counterexample_id == cx.counterexample_id
    assert rep.final_recheck_passed is True


def test_report_roundtrip():
    """The report is DATA (the journal carries it beside the
    minimized counterexample)."""
    _, rep = minimize_input(INPUT, _wants_timeout)
    d = rep.to_dict()
    assert set(d) == {"original_size", "minimized_size",
                      "predicate_calls", "cache_hits",
                      "budget_exhausted", "baseline_reproduced",
                      "final_recheck_passed"}
    rebuilt = MinimizationReport(**d)
    assert rebuilt == rep


def test_rr15_29_null_witness_entries_are_empty_views():
    """RR15-29 (fails pre-fix with AttributeError): a witness record
    mapping "normalized" to EXPLICIT None (a probe without normalized
    output) crashed the chained .get — dict.get's default only fires
    on ABSENT keys, not null values. Null entries are empty views."""
    from types import SimpleNamespace as NS
    from capybase.minimize import same_violation
    base = NS(witness={"normalized": None}, classification="X",
              candidate_preserved=False, expected="e")
    m = same_violation(base)
    other = NS(witness={"normalized": None}, classification="X",
               candidate_preserved=False, expected="e")
    assert m(other) is True
    # the counterexample builder carries the same law (source freeze)
    import inspect
    from capybase.counterexample import counterexample_from
    src = inspect.getsource(counterexample_from)
    assert 'witness.get("result_kinds") or {}' in src
    assert 'witness.get("normalized") or {}' in src


def test_rr19_09_self_comparisons_are_cache_hits_not_budget_burn():
    """RR19-09 DISPOSITIONED OBSERVATION-FALSE ON BOTH LEGS (probe
    evidence, no source change). LEG 1: _simplifications yields
    the current value for already-minimal scalars (0 -> (0, 1)
    tests 0) — but the rebuild for an UNCHANGED value equals the
    CURRENT input, which the oracle has ALWAYS just cached (the
    baseline caches the original; every accepted reduction caches
    the new current): the report's exact defaults-heavy shape
    records cache_hits=3 and ZERO predicate calls burned on the
    self-tests — the budget-burn claim missed the cache. LEG 2:
    complements-only IS classic Zeller ddmin (the module's own
    docstring says 'Classic delta debugging'); chunk-self testing
    is the ISOLATION variant — a speed heuristic, not a defect."""
    from capybase.minimize import _Oracle, _simplifications, \
        minimize_input

    calls = {"n": 0}

    def pred(w):
        calls["n"] += 1
        return (isinstance(w, dict)
                and w.get("timeout") == 0
                and w.get("flag") is False
                and w.get("tag") == ""
                and w.get("real") == 7)

    out, rep = minimize_input(
        {"timeout": 0, "flag": False, "tag": "", "real": 7},
        pred, max_calls=96)
    # the three self-comparisons (0, False, "") are cache hits —
    # the budget never paid for them
    assert rep.cache_hits == 3
    assert rep.predicate_calls == calls["n"]
    assert not rep.budget_exhausted
    assert out == {"timeout": 0, "flag": False, "tag": "",
                   "real": 7}
    # the oracle-level law, byte-explicit
    o = _Oracle(lambda w: True, 5)
    o.verify({"a": 0})
    o.verify({"a": 0})
    assert (o.calls, o.cache_hits) == (1, 1)
    assert _simplifications(0) == (0, 1)   # the documented ladder


def test_rr24_50_the_empty_list_is_the_first_candidate():
    """RR24-50 (fails pre-fix): _ddmin's len >= 2 loop floor plus
    the < 2 early return meant a list reducible to NOTHING stuck
    at one survivor (the failure independent of the contents) —
    rebuild([]) was never tested, and _minimize_value then shrank
    the survivor's scalar, polluting the witness with a spurious
    [""] (probe pre-fix: {'flags': ['']})."""
    from capybase.minimize import minimize_input

    # victim: the failure only needs the key present
    res, rep = minimize_input(
        {"flags": ["--verbose", "--flag"]},
        lambda x: "flags" in x)
    assert res == {"flags": []}
    assert rep.final_recheck_passed

    # control: contents essential — the empty probe is tried and
    # declined, the chunk walk still removes the droppable item
    calls = []

    def oracle(x):
        calls.append(dict(x))
        return "--verbose" in x.get("flags", [])

    res2, rep2 = minimize_input(
        {"flags": ["--verbose", "--flag"]}, oracle)
    assert res2 == {"flags": ["--verbose"]}
    assert {"flags": []} in calls          # honestly tried, declined
