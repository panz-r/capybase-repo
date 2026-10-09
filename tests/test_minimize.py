"""M9 / SA7 (S29-313f, M9-H): counterexample minimization —
delta debugging over the structured input; the shrink invariant
(same class, same expectation, same divergence); the honesty
rules (bad baseline, flaky oracle, budget, the fresh belt).
"""

from __future__ import annotations

import json

from capybase.minimize import (
    MinimizationReport,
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
