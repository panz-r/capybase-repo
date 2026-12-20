"""S28-170 — repeat-flip census + the compile-evidence-missing guard.

The repeat-protocol forensics (duckdb-0053): all three sessions accept
the IDENTICAL deterministic candidates; the escalating session's
cold-tree build probe times out at the cap, degrades, and
acceptance_trust proposes FOR REVIEW on "compile evidence missing" —
scored ESCALATE while warm repeats PASS at 0.988. Two guards:

- _compile_evidence_missing: requires BOTH the engine's own confession
  (the tier-B proposal naming missing compile evidence) AND the missed
  deadline (a build_state degrade, a timed-out gate, or a timeout
  probe) — the verdict reads UNVERIFIED, excluded from capability
  denominators.
- The repeat-flip census: rank-ordered verdicts so a row whose best
  repeat beats the kept verdict lands in repeat-flip-queue.json (the
  corpus's cheapest re-score population).
"""

from __future__ import annotations

from types import SimpleNamespace

import importlib.util
import sys
from pathlib import Path


def _load_module():
    spec = importlib.util.spec_from_file_location(
        "live_eval_realworld_rfc",
        Path(__file__).resolve().parent.parent / "scripts" / "live_eval_realworld.py",
    )
    mod = importlib.util.module_from_spec(spec)
    sys.modules["live_eval_realworld_rfc"] = mod
    spec.loader.exec_module(mod)  # type: ignore[arg-type]
    return mod


_M = _load_module()


def _ev(t, **payload):
    return SimpleNamespace(event_type=t, payload=payload)


def _row(**kw):
    r = _M.CaseResult(id="x", language="cpp", dataset="d")
    r.escalated = True
    r.matches_oracle = 0.99
    for k, v in kw.items():
        setattr(r, k, v)
    return r


# ---------------------------------------------------------------------------
# S28-170(1): the compile-evidence-missing guard
# ---------------------------------------------------------------------------

_TRUST = _ev("acceptance_trust", decision="PROPOSE_FOR_REVIEW",
             reasons=["unknown oracle(s) — compile evidence missing for: f.cpp"])
_DEGRADE = _ev("build_state", state="SYNTAX_ONLY", reason="timed out")
_GATE_TIMEOUT = _ev("tests_finished", timed_out=True)
_PROBE_TIMEOUT = _ev("build_probe", outcome="timeout", duration_s=300.0)


def test_trust_plus_timeout_is_compile_evidence_missing():
    assert _M._compile_evidence_missing([_TRUST, _GATE_TIMEOUT])
    assert _M._compile_evidence_missing([_TRUST, _DEGRADE])
    assert _M._compile_evidence_missing([_TRUST, _PROBE_TIMEOUT])


def test_trust_alone_is_not_enough():
    # the confession needs the missed deadline that explains it
    assert not _M._compile_evidence_missing([_TRUST])


def test_timeout_alone_is_not_enough():
    # a timeout without the engine's proposal is just a slow case
    assert not _M._compile_evidence_missing([_GATE_TIMEOUT, _PROBE_TIMEOUT])


def test_other_review_reasons_do_not_qualify():
    other = _ev("acceptance_trust", decision="PROPOSE_FOR_REVIEW",
                reasons=["churn convention tie"])
    assert not _M._compile_evidence_missing([other, _DEGRADE])


def test_verdict_chain_reads_unverified():
    r = _row(compile_evidence_missing=True)
    assert _M._verdict_chain(r) == "UNVERIFIED"


def test_escalated_without_the_guard_stays_escalate():
    r = _row()
    assert _M._verdict_chain(r) == "ESCALATE"


# ---------------------------------------------------------------------------
# S28-244 (queue item 10): the UNVERIFIED relabel
# ---------------------------------------------------------------------------

def test_unverified_relabel_off_by_default():
    _M._UNVERIFIED_RELABEL = False
    r = _row(oracle_builds=None, matches_oracle=0.99)
    assert _M._verdict_chain(r) == "ESCALATE"


def test_unverified_relabel_on_undecidable_oracle():
    _M._UNVERIFIED_RELABEL = True
    try:
        # the S28-244 shape: escalated, oracle probe timeout-undecidable
        # (None post-S28-192(c)), sim above the S28-144 floor
        r = _row(oracle_builds=None, matches_oracle=0.994)
        assert _M._verdict_chain(r) == "UNVERIFIED"
        # below the floor the honest label stays ESCALATE
        r_low = _row(oracle_builds=None, matches_oracle=0.60)
        assert _M._verdict_chain(r_low) == "ESCALATE"
        # a SOUND oracle False at high sim is S28-144's GU door — the
        # existing branch; None never had a door, which is what the
        # relabel fixes
        r_false = _row(oracle_builds=False, matches_oracle=0.994)
        assert _M._verdict_chain(r_false) == "GATE_UNAVAILABLE"
    finally:
        _M._UNVERIFIED_RELABEL = False


# ---------------------------------------------------------------------------
# S28-253: build-what-you-ship's fresh-gate read
# ---------------------------------------------------------------------------

def test_fresh_gate_read_off_by_default():
    _M._SHIP_GATE_READ = False
    r = _row(compiles=True, marker_free=True, matches_oracle=0.995)
    assert _M._verdict_chain(r) == "ESCALATE"


def test_fresh_gate_read_flips_a_harness_proven_ship():
    """The fmt-0003 acceptance shape: the session escalated, but the
    HARNESS's own build of the shipped buffer passes, marker-free, at
    sim >= PASS — the row reads on the fresh gate."""
    _M._SHIP_GATE_READ = True
    try:
        r = _row(compiles=True, marker_free=True, matches_oracle=0.995,
                 compiles_scope="c_build", build_state="pass")
        assert _M._verdict_chain(r) == "PASS"
        assert "fresh-gate read" in (r.reason or "")
        # below the PASS bar the escalation stands (honest evidence)
        r_low = _row(compiles=True, marker_free=True, matches_oracle=0.80,
                     compiles_scope="c_build", build_state="pass")
        assert _M._verdict_chain(r_low) == "ESCALATE"
        # a failing gate is not a fresh pass — the escalation stands
        r_fail = _row(compiles=False, marker_free=True, matches_oracle=0.995,
                      compiles_scope="c_build", build_state="fail")
        assert _M._verdict_chain(r_fail) == "ESCALATE"
        # markers left in the shipped buffer — the escalation stands
        r_marked = _row(compiles=True, marker_free=False, matches_oracle=0.995,
                        compiles_scope="c_build", build_state="pass")
        assert _M._verdict_chain(r_marked) == "ESCALATE"
    finally:
        _M._SHIP_GATE_READ = False


def test_fresh_gate_read_needs_a_build_that_ran(monkeypatch):
    """The read's premise is a harness build that PASSED the shipped
    buffer. A scoring mark that stands in for no build is not that: the
    brace balance a Rust row carries, a C build that could not run, a
    conflict with no compile step. On such a row the escalation and its
    reason stand — a Rust row whose text failed the registered gate was
    reading chain PASS under the fresh-gate reason."""
    monkeypatch.setattr(_M, "_SHIP_GATE_READ", True)
    for scope in ("brace", "c_build_degraded", "not_applicable", None):
        r = _row(compiles=True, marker_free=True, matches_oracle=0.995,
                 compiles_scope=scope, build_state="fail",
                 reason="cargo_check_failed")
        assert _M._verdict_chain(r) == "ESCALATE", scope
        assert r.reason == "cargo_check_failed", scope
    # no build to fail is no build that passed
    r_none = _row(compiles=True, marker_free=True, matches_oracle=0.995,
                  compiles_scope="not_applicable", build_state="none")
    assert _M._verdict_chain(r_none) == "ESCALATE"
    # the registered gate passing the shipped text is the premise, under
    # whatever name the scoring mark goes
    r_built = _row(compiles=True, marker_free=True, matches_oracle=0.995,
                   compiles_scope="brace", build_state="pass")
    assert _M._verdict_chain(r_built) == "PASS"


# ---------------------------------------------------------------------------
# S28-170(2): the repeat-flip predicate and the rank order
# ---------------------------------------------------------------------------

def test_pass_repeat_beats_escalate_kept():
    r = _row(verdict="ESCALATE", matches_oracle=0.0,
             best_repeat_verdict="PASS", best_repeat_sim=0.988)
    assert _M._is_repeat_flip(r)


def test_same_rank_sim_flip():
    r = _row(verdict="PASS", matches_oracle=0.90,
             best_repeat_verdict="PASS", best_repeat_sim=0.995)
    assert _M._is_repeat_flip(r)


def test_kept_verdict_that_beats_its_repeats_is_not_a_flip():
    r = _row(verdict="PASS", matches_oracle=0.99,
             best_repeat_verdict="ESCALATE", best_repeat_sim=0.0)
    assert not _M._is_repeat_flip(r)


def test_single_run_rows_never_flip():
    r = _row(verdict="ESCALATE", best_repeat_verdict="", best_repeat_sim=None)
    assert not _M._is_repeat_flip(r)


def test_rank_order():
    assert (_M._verdict_rank("PASS") > _M._verdict_rank("WORKING")
            > _M._verdict_rank("NEAR_MATCH")
            > _M._verdict_rank("GATE_UNAVAILABLE")
            > _M._verdict_rank("ESCALATE")
            > _M._verdict_rank("ORACLE_DIVERGENT"))


# ---------------------------------------------------------------------------
# S28-239.2/240.1 (queue item 2): keep-the-best promotion
# ---------------------------------------------------------------------------

def test_promote_copies_outcome_and_journals_the_demoted():
    kept = _row(verdict="ESCALATE", matches_oracle=0.803,
                best_repeat_verdict="PASS", best_repeat_sim=0.951,
                reason="kept row's failure", session_id="kept-sess")
    best = _M.CaseResult(id="x", language="cpp", dataset="d")
    best.matches_oracle = 0.951
    best.reason = "the better repeat"
    best.session_id = "best-sess"
    kept_verdict = _M._promote_best_repeat(
        kept, "ESCALATE", [best], 0)
    assert kept_verdict == "PASS"
    assert kept.verdict == "PASS"
    assert kept.matches_oracle == 0.951
    assert kept.reason == "the better repeat"
    assert kept.session_id == "best-sess"
    demoted = kept.repeat_flips[0]
    assert demoted["verdict"] == "ESCALATE"
    assert demoted["matches_oracle"] == 0.803
    assert demoted["session_id"] == "kept-sess"
    # the promoted row no longer reads as a flip (the queue drains)
    assert not _M._is_repeat_flip(kept)


def test_promote_keeps_prior_flip_history():
    kept = _row(verdict="PASS", matches_oracle=0.90,
                best_repeat_verdict="PASS", best_repeat_sim=0.995,
                session_id="kept2")
    kept.repeat_flips = [{"verdict": "ESCALATE", "matches_oracle": 0.5,
                          "reason": "older", "session_id": "s0"}]
    best = _M.CaseResult(id="x", language="cpp", dataset="d")
    best.matches_oracle = 0.995
    best.reason = "r"
    best.session_id = "s1"
    _M._promote_best_repeat(kept, "PASS", [best], 0)
    assert [f["session_id"] for f in kept.repeat_flips] == ["s0", "kept2"]
    assert kept.session_id == "s1"
    assert _M._verdict_rank("SOMETHING_NEW") == 0  # unknown verdicts sort low


def test_equal_rank_equal_sim_is_not_a_flip():
    """The S28-264 trial catch: two identical GU repeats must not
    promote — the trial's 0039 spurious promotion (the predicate read
    r.verdict before the loop assigned it) is barred at the predicate
    level by this pin."""
    r = _row(verdict="GATE_UNAVAILABLE", matches_oracle=0.0,
             best_repeat_verdict="GATE_UNAVAILABLE", best_repeat_sim=0.0)
    assert not _M._is_repeat_flip(r)


# ---------------------------------------------------------------------------
# S28-265: the oracle-identity door + the promotion's evidence copy
# ---------------------------------------------------------------------------

def test_oracle_identity_door_reads_gu():
    """scikit-0005's trial16 row: sim 0.998 (the content IS the oracle),
    oracle probe undecidable — GU, not UNVERIFIED ('we couldn't judge'
    is dishonest when the answer is the oracle's own content). The
    identity rung rides the relabel's flag; the 0.80-0.99 band stays
    UNVERIFIED."""
    _M._UNVERIFIED_RELABEL = True
    try:
        r = _row(oracle_builds=None, matches_oracle=0.998,
                 marker_free=True)
        assert _M._verdict_chain(r) == "GATE_UNAVAILABLE"
        # the door stamps its reason (the auditor-consistency rule)
        assert "oracle-identity" in (r.reason or "")
        # the relabel band below the identity bar
        r_mid = _row(oracle_builds=None, matches_oracle=0.95,
                     marker_free=True)
        assert _M._verdict_chain(r_mid) == "UNVERIFIED"
    finally:
        _M._UNVERIFIED_RELABEL = False


def test_promote_copies_the_evidence_fields():
    kept = _row(verdict="UNVERIFIED", matches_oracle=0.916,
                best_repeat_verdict="PASS", best_repeat_sim=0.916,
                compiles=False, marker_free=True, oracle_builds=None,
                harness_builds=[{"site": "runner_c_build",
                                 "outcome": "fail"}],
                ship_gate_unproven=True)
    best = _M.CaseResult(id="x", language="cpp", dataset="d")
    best.matches_oracle = 0.916
    best.reason = "r"
    best.session_id = "s2"
    best.compiles = True
    best.marker_free = True
    best.oracle_builds = None
    best.harness_builds = [{"site": "runner_c_build",
                            "outcome": "pass"}]
    best.ship_gate_unproven = False
    _M._promote_best_repeat(kept, "UNVERIFIED", [best], 0)
    # the promoted row is SELF-CONSISTENT: the PASS verdict rides with
    # the passing build, not the demoted row's failing build
    assert kept.compiles is True
    assert kept.harness_builds == best.harness_builds
    assert kept.ship_gate_unproven is False


# ---------------------------------------------------------------------------
# R32-F1: the non-escalated oracle-identity door (S28-265's sibling)
# ---------------------------------------------------------------------------

def test_r32f1_non_escalated_identity_reads_gu():
    """sqlite-0058 (TRIAL-R32): the shipped buffer byte-identical to
    the oracle (zero unified diff), marker-free, NOT escalated — the
    harness build failed and the oracle probe read UNDECIDABLE. The
    tail called it ORACLE_DIVERGENT, a divergence that does not exist;
    the sibling door reads the environment's class (GU) with a stamped
    reason. Fails pre-fix at ORACLE_DIVERGENT."""
    _M._UNVERIFIED_RELABEL = True
    try:
        r = _row(escalated=False, compiles=False, marker_free=True,
                 matches_oracle=1.0, oracle_builds=None)
        assert _M._verdict_chain(r) == "GATE_UNAVAILABLE"
        assert "oracle-identity" in (r.reason or "")
        # the identity bar: 0.95 (the relabel band) is NOT identity
        r_mid = _row(escalated=False, compiles=False, marker_free=True,
                     matches_oracle=0.95, oracle_builds=None)
        assert _M._verdict_chain(r_mid) == "ORACLE_DIVERGENT"
        # markers left is not this door's class
        r_markers = _row(escalated=False, compiles=False,
                         marker_free=False, matches_oracle=1.0,
                         oracle_builds=None)
        assert _M._verdict_chain(r_markers) == "ORACLE_DIVERGENT"
        # an oracle that FAILS the same gate keeps the existing
        # False-doors' jurisdiction (marker-free >= 0.95 under the
        # relabel reads UNVERIFIED there — this door must not touch it)
        r_false = _row(escalated=False, compiles=False, marker_free=True,
                       matches_oracle=0.96, oracle_builds=False)
        assert _M._verdict_chain(r_false) == "UNVERIFIED"
        # the escalated identity door is unchanged (its own pin above)
        r_esc = _row(escalated=True, marker_free=True,
                     matches_oracle=0.998, oracle_builds=None)
        assert _M._verdict_chain(r_esc) == "GATE_UNAVAILABLE"
    finally:
        _M._UNVERIFIED_RELABEL = False
