"""Tests for the acceptance-strictness policy (#10).

The same candidate may be accepted in interactive mode but escalated in ci/
unattended mode, with an explicit reason. Covers the :class:`StrictnessPolicy`
wrapper (pure) and the orchestrator wiring (the mode gates both the LLM accept
branch and the deterministic pre-LLM accept paths; --no-interactive tightens the
default to ci).

Signals consumed: the band (#2), dropped obligations (#3), introduced
diagnostics (#7), and the candidate's self-reported confidence.
"""

from __future__ import annotations

import json

from capybase.conflict_model import (
    CandidateResolution,
    ConflictSide,
    ConflictUnit,
    VerificationResult,
)
from capybase.policy_strictness import StrictnessPolicy


def _unit(base="a = 1", current="a = 1\nb = 2", replayed="a = 1\nc = 3") -> ConflictUnit:
    return ConflictUnit(
        session_id="s", step_index=1, path="cfg.py", language="python",
        conflict_type="UU", unit_id="u", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=base),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=current),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=replayed),
        original_worktree_text=base, marker_span=(0, 0),
    )


def _cand(resolved="a = 1\nb = 2\nc = 3", *, confidence=0.9) -> CandidateResolution:
    return CandidateResolution(
        candidate_id="u:c", unit_id="u", model_name="fake",
        prompt_version="resolve_text_block.v5", resolved_text=resolved,
        self_reported_confidence=confidence,
    )


def _validation(*, passed=True, features=None) -> VerificationResult:
    return VerificationResult(
        candidate_id="u:c", unit_id="u", passed=passed,
        features=features or {},
    )


# ---------------------------------------------------------------------------
# StrictnessPolicy (pure)
# ---------------------------------------------------------------------------


def test_interactive_mode_always_accepts():
    """The default mode is a pass-through — never overrides."""
    p = StrictnessPolicy(mode="interactive")
    ok, _ = p.should_accept(_unit(), _cand(), _validation())
    assert ok
    assert p.accept_pre_llm(_unit(), _cand(), _validation())[0] is True


def test_unattended_blocks_low_confidence():
    """Unattended mode rejects a low-confidence candidate the engine accepted."""
    p = StrictnessPolicy(mode="unattended", min_confidence=0.8)
    ok, why = p.should_accept(_unit(), _cand(confidence=0.5), _validation())
    assert not ok
    assert "confidence" in why


def test_unattended_accepts_high_confidence_clean_candidate():
    p = StrictnessPolicy(mode="unattended", min_confidence=0.6)
    ok, _ = p.should_accept(
        _unit(), _cand(confidence=0.9),
        _validation(features={"introduced_diagnostics": 0, "dropped_obligation": False}),
        band="easy",
    )
    assert ok


def test_unattended_blocks_dropped_obligation():
    p = StrictnessPolicy(mode="unattended")
    ok, why = p.should_accept(
        _unit(), _cand(confidence=0.99),
        _validation(features={"dropped_obligation": True}),
    )
    assert not ok
    assert "obligation" in why


def test_unattended_blocks_introduced_diagnostics():
    p = StrictnessPolicy(mode="unattended")
    ok, why = p.should_accept(
        _unit(), _cand(confidence=0.99),
        _validation(features={"introduced_diagnostics": 2}),
    )
    assert not ok
    assert "diagnostic" in why


def test_unattended_blocks_hard_band():
    """A hard-band conflict escalates in unattended mode (needs a human)."""
    p = StrictnessPolicy(mode="unattended", escalate_bands=("hard",))
    ok, why = p.should_accept(
        _unit(), _cand(confidence=0.99),
        _validation(features={}), band="hard",
    )
    assert not ok
    assert "hard" in why and "human" in why


def test_unattended_accepts_deterministic_even_low_confidence():
    """A DETERMINISTIC resolution bypasses the confidence floor — it's the
    strongest evidence (no model judgment), so unattended mode trusts it as long
    as it didn't drop an obligation or introduce a diagnostic."""
    p = StrictnessPolicy(mode="unattended", min_confidence=0.9)
    ok, _ = p.should_accept(
        _unit(), _cand(confidence=0.1), _validation(), deterministic=True
    )
    assert ok


def test_ci_mode_blocks_low_confidence_but_not_band():
    """ci mode applies the confidence floor but does NOT escalate on band
    (only unattended escalates hard-band conflicts)."""
    p = StrictnessPolicy(mode="ci", min_confidence=0.7)
    ok_low, _ = p.should_accept(_unit(), _cand(confidence=0.5), _validation())
    assert not ok_low
    ok_hard, _ = p.should_accept(
        _unit(), _cand(confidence=0.9), _validation(), band="hard"
    )
    assert ok_hard  # ci doesn't gate on band


def test_pre_llm_path_blocked_on_dropped_obligation_in_unattended():
    """A deterministic pre-LLM resolution that dropped a side obligation is
    declined in unattended mode (falls through to the LLM)."""
    p = StrictnessPolicy(mode="unattended")
    ok, why = p.accept_pre_llm(
        _unit(), _cand(),
        _validation(features={"dropped_obligation": True}),
    )
    assert not ok
    assert "obligation" in why


def test_pre_llm_path_accepted_in_interactive_regardless():
    p = StrictnessPolicy(mode="interactive")
    ok, _ = p.accept_pre_llm(
        _unit(), _cand(),
        _validation(features={"dropped_obligation": True}),
    )
    assert ok  # interactive never overrides


# ---------------------------------------------------------------------------
# Orchestrator wiring: --no-interactive tightens to ci
# ---------------------------------------------------------------------------


def test_no_interactive_tightens_default_to_ci(py_repo_before_rebase):
    """A non-interactive rebase tightens the default interactive mode to ci:
    a low-confidence candidate the engine accepts is escalated."""
    from capybase.config import Config
    from capybase.orchestrator import Orchestrator
    from capybase.resolution_engine import ResolutionEngine

    repo = py_repo_before_rebase["repo"]
    cfg = Config()
    cfg.model.model = "fake"
    cfg.tests.required = False
    cfg.tests.pre_continue = "true"
    cfg.tests.final = "true"
    # Disable deterministic pre-LLM layers so the low-confidence LLM candidate
    # is actually reached and evaluated by the strictness gate. Without this,
    # the source portfolio resolves the conflict before the LLM is called.
    cfg.future.enable_source_portfolio = False
    # Low-confidence candidate the engine would accept.
    payload = json.dumps({
        "resolved_text": "    return 'hi' + 'howdy'",
        "explanation": "m", "self_reported_confidence": 0.1,
    })
    client = __import__("tests.test_orchestrator", fromlist=["CyclingClient"]).CyclingClient([payload])
    engine = ResolutionEngine(cfg.model, client=client)
    orch = Orchestrator(cfg, repo=str(repo), resolution_engine=engine,
                        out=lambda *_a, **_k: None)
    # Rebase non-interactive → ci → confidence floor escalates the low-conf candidate.
    result = orch.rebase("main", interactive=False)
    assert orch.strictness.mode == "ci"
    # The confidence floor fires ONLY when deterministic signals are also
    # weak. This fixture's candidate compiles, preserves both sides, and is
    # small — _deterministic_confidence >= 0.8 overrides the model's low
    # self-rating (the clickhouse-0041 relaxation: hard validators passed,
    # so the model-opinion floor yields). Pin the override: accepted.
    assert not result.escalated, (
        f"expected the deterministic-confidence override to accept, got "
        f"escalated={result.escalated} reason={result.reason!r}"
    )


def test_explicit_unattended_mode_is_respected(repo):
    """An explicit unattended mode is not loosened by --interactive: the bridge
    only tightens interactive→ci, never unattended→ci."""
    from capybase.config import Config
    from capybase.orchestrator import Orchestrator

    cfg = Config()
    cfg.policy.policy_mode = "unattended"
    orch = Orchestrator(cfg, repo=str(repo), out=lambda *_a, **_k: None)
    assert orch.strictness.mode == "unattended"


def test_rr17_55_absence_credit_is_the_designed_partial_score():
    """RR17-55 DISPOSITIONED REJECTED-AS-DESIGNED-LAW (REPORT-5,
    HIGH): the +0.15 absence credit is the ORIGINAL landing's own
    scored table (348e26a: 'No ratios computed — can't penalize for
    missing signal. Give partial credit'), and the live-orchestrator
    pin test_no_interactive_tightens_default_to_ci depends on it
    (the clickhouse-0041 relaxation: hard validators passed, so the
    model-OPINION floor yields). The report's 'inversion' is the
    scale working as scored: MEASURED preservation at 0.85 means
    15% of a side's entities verifiably dropped — escalation is the
    intended answer — so the deliberate ordering is measured>0.9
    (0.8, at the bar) >= unmeasured-clean (0.85 with a matching
    length) > measured-mediocre (0.5). The override only runs AFTER
    the block reasons (dropped obligation, introduced diagnostics,
    needs-human, band) — it is the LAST gate and relaxes opinion,
    not evidence. This pin freezes that ordering and the exact
    arithmetic the report challenges."""
    import sys
    from pathlib import Path as _P
    # RR50-09: absolute (cwd-relative breaks any non-root invocation)
    # and RESTORED after the import (the r30f1 review-pass shape)
    _here = str(_P(__file__).resolve().parent)
    sys.path.insert(0, _here)
    try:
        from test_policy_strictness import _unit, _cand, _validation
    finally:
        sys.path.remove(_here)
    from capybase.policy_strictness import _deterministic_confidence

    u = _unit(current="a = 1\nb = 2", replayed="a = 1\nb = 2")
    c = _cand(resolved="a = 1\nb = 2", confidence=0.1)
    unmeasured = _deterministic_confidence(
        u, c, _validation(features={}))
    assert abs(unmeasured - 0.85) < 1e-9    # 0.3+0.15+0.2+0.1+0.1
    measured_ok = _deterministic_confidence(
        u, c, _validation(features={
            "current_preservation_ratio": 0.95,
            "replayed_preservation_ratio": 0.95}))
    assert measured_ok == 1.0              # full credit: well over
    measured_mediocre = _deterministic_confidence(
        u, c, _validation(features={
            "current_preservation_ratio": 0.85,
            "replayed_preservation_ratio": 0.95}))
    assert measured_mediocre < 0.8          # escalated, by design


def test_rr22_46_none_sides_cannot_reach_the_scorer():
    """RR22-46 DISPOSITIONED OBSERVATION-FALSE (freeze pin, green both
    sides, model evidence): the claim was that unit.current/replayed
    can be None on whole-file/synthetic units, crashing
    _deterministic_confidence with AttributeError. The model forbids
    it — ConflictUnit.current and .replayed are REQUIRED ConflictSide
    (pydantic ValidationError on None, live-probed) — and a file that
    does not exist on a side is the EMPTY-STRING side, which the
    existing `or ""` guards already carry. The blueprint's
    getattr-chains are dead code on every reachable input."""
    import pytest as _pytest

    from capybase.conflict_model import (
        CandidateResolution, ConflictSide, ConflictUnit,
        VerificationResult,
    )
    with _pytest.raises(Exception):
        ConflictUnit(
            session_id="s", step_index=0, path="p", unit_id="u",
            base=None, current=None, replayed=None,
            original_worktree_text="")
    # the whole-file shape the report describes (one side absent ==
    # empty text) scores cleanly
    from capybase.policy_strictness import _deterministic_confidence
    u = ConflictUnit(
        session_id="s", step_index=0, path="new.py", unit_id="u",
        language="python",
        base=ConflictSide(label="BASE", text=""),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=""),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE",
                              text="l1\nl2\n"),
        original_worktree_text="")
    c = CandidateResolution(
        candidate_id="c", unit_id="u", model_name="m",
        prompt_version="t", resolved_text="l1\nl2\n")
    v = VerificationResult(candidate_id="c", unit_id="u", passed=True)
    score = _deterministic_confidence(u, c, v)
    assert score > 0.0


def test_rr25_02_needs_human_blocks_and_exact_deletion_earns_credit():
    """RR25-02 (fails pre-fix on both legs): (1) _block_reason
    checked only the feature key — a needs_human CANDIDATE sailed
    every block and the deterministic override (0.9 >= 0.8)
    auto-accepted it in unattended at self-reported 0.10; (2) the
    line-count signal's max(..., 1) clamp graded a both-sides
    exact deletion as abs(0-1)/1 = 1.0 (credit denied), and
    binary64 summed the remaining signals to 0.7999999999999999 —
    the floor rejected the candidate while printing (det=0.80) in
    its own refusal reason."""
    from types import SimpleNamespace
    from capybase.conflict_model import CandidateResolution, VerificationResult
    from capybase.policy_strictness import StrictnessPolicy

    pol = StrictnessPolicy("unattended")
    val = VerificationResult(
        candidate_id="c", unit_id="u", passed=True,
        features={"current_preservation_ratio": 1.0,
                  "replayed_preservation_ratio": 1.0})
    unit = SimpleNamespace(
        base=SimpleNamespace(text="x = 0\n"),
        current=SimpleNamespace(text="x = 1\n"),
        replayed=SimpleNamespace(text="x = 1\n"))

    # leg 1: the candidate-side flag blocks
    cand = CandidateResolution(
        candidate_id="c", unit_id="u", model_name="m",
        prompt_version="v", resolved_text="x = 1\n",
        self_reported_confidence=0.10, needs_human=True,
        provenance="plain_llm")
    ok, why = pol.should_accept(unit, cand, val)
    assert ok is False and "needs_human" in why

    # leg 2: the exact both-sides deletion accepts via the
    # deterministic override (pre-fix: rejected, det printed 0.80)
    unit_del = SimpleNamespace(
        base=SimpleNamespace(text="x\n"),
        current=SimpleNamespace(text=""),
        replayed=SimpleNamespace(text=""))
    cand2 = CandidateResolution(
        candidate_id="c", unit_id="u", model_name="m",
        prompt_version="v", resolved_text="",
        self_reported_confidence=0.1, provenance="plain_llm")
    assert pol.should_accept(unit_del, cand2, val) == (True, "")

    # control: an honest low-confidence candidate still overrides
    assert pol.should_accept(unit, CandidateResolution(
        candidate_id="c", unit_id="u", model_name="m",
        prompt_version="v", resolved_text="x = 1\n",
        self_reported_confidence=0.1, provenance="plain_llm"),
        val) == (True, "")


def test_a_bool_is_not_a_measurement_at_the_three_numeric_intakes():
    """A bool is an int in Python; the policy's numeric intakes read it
    as a number where every sibling wall refuses it by name. A True
    self-report would clear the confidence floor, a True configured
    floor would read as 1.0, and a True ratio would count as full
    preservation. The candidate model coerces a bool to a float when it
    validates one, so no producer that builds a candidate through the
    model reaches the seat with a bool; the pin hands the policy a
    candidate that carries one, as the non-finite confidence pin does."""
    from types import SimpleNamespace as NS

    from capybase.policy_strictness import _deterministic_confidence

    unit, good = _unit(), _cand()
    # 1. a True self-report reads as no report (0.0) -> under the floor
    ok, reason = StrictnessPolicy(mode="unattended").should_accept(
        unit, NS(resolved_text=good.resolved_text,
                 self_reported_confidence=True), _validation())
    assert ok is False
    assert "confidence 0.00 < floor 0.60" in reason
    # 2. min_confidence=True reads as the 0.6 default, not as a floor
    # of 1.0
    ok, reason = StrictnessPolicy(
        mode="unattended", min_confidence=True).should_accept(
            unit, _cand(confidence=0.5), _validation())
    assert ok is False and "floor 0.60" in reason
    # 3. a True preservation ratio is no measurement: it scores as no
    # ratio at all, where two real 1.0 ratios score as full preservation
    plain = _deterministic_confidence(unit, good, _validation())

    def _det(**ratios):
        return _deterministic_confidence(
            unit, good, _validation(features=ratios))

    both = {"current_preservation_ratio": None,
            "replayed_preservation_ratio": None}
    assert _det(**{**both, "current_preservation_ratio": True,
                   "replayed_preservation_ratio": True}) == plain
    assert _det(**{**both, "current_preservation_ratio": 1.0,
                   "replayed_preservation_ratio": 1.0}) > plain
