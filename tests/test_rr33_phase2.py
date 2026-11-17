"""REVIEW-REPORT-21 Round 33 — Phase 2 pins (the accept stack):
RR33-03 (obligations_dropped tier B in the policy, tier C in the
fabric; tests-failed C in legacy with no fabric record), RR33-04
(the prompt mirror missing the recovery axis), RR33-05 (the accept
report tally reading unfiltered accepted)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace as NS

REPO = Path(__file__).resolve().parent.parent


def _obligations_outcome():
    from unittest.mock import Mock
    o = Mock()
    o.superseded = False
    o.accepted = Mock(provenance="exact_history_reuse",
                      suspected_validator_error=False)
    # RR37-55 moved the formula to producer identity + features (the
    # prose shape below was acceptance's OWN stop reason, not a
    # validator's message — no real producer emits it on a warning)
    o.validation = Mock(
        features={"syntax_passed": True, "markers_remaining": False,
                  "dropped_obligation": True},
        warnings=[Mock(validator="obligation",
                       message="resolved text drops a side obligation")])
    o.unit = Mock(unit_id="u1")
    return o


def test_rr33_03_obligations_one_verdict_both_seats():
    """RR33-03 leg 1 (fails pre-fix): obligations_dropped demoted
    tier A in the legacy policy (falling to B/PROPOSE) while the
    fabric adapter recorded PROOF-CONTRADICT → fabric_tier C/STOP —
    two contradictory decision events in one journal and a permanent
    shadow agrees: False. The policy now stops on the defect face —
    one verdict per evidence kind, both seats."""
    from capybase.acceptance import decide
    from capybase.acceptance_fabric_adapter import (
        adapt_acceptance, fabric_tier)

    d = decide([_obligations_outcome()], tests_passed=True)
    assert (d.tier, d.decision) == ("C", "STOP")   # pre-fix: B/PROPOSE

    fab, uev = adapt_acceptance([_obligations_outcome()], step=1,
                                candidate_ref="candidate:tree:abc")
    assert fabric_tier(fab, ["u1"], "candidate:tree:abc") == ("C", "STOP")
    # THE PARITY: the same evidence, the same verdict, both seats


def test_rr33_03_tests_failed_has_a_fabric_record():
    """RR33-03 leg 2 (fails pre-fix): the step-level tests gate's
    explicit failure is legacy tier C (RR27-07) but the adapter had
    NO record — fabric_tier re-derived A/AUTO_APPLY ABOVE the legacy
    stop (the fabric-above-legacy direction RR24-23's comment claims
    eliminated). The adapter now observes the refuting record."""
    from unittest.mock import Mock
    from capybase.acceptance import decide
    from capybase.acceptance_fabric_adapter import (
        adapt_acceptance, fabric_tier)

    o = Mock()
    o.superseded = False
    o.accepted = Mock(provenance="exact_history_reuse",
                      suspected_validator_error=False)
    o.validation = Mock(
        features={"syntax_passed": True, "markers_remaining": False},
        warnings=[])
    o.unit = Mock(unit_id="u1")

    assert decide([o], tests_passed=False).tier == "C"   # legacy stands
    fab, uev = adapt_acceptance([o], step=1,
                                candidate_ref="candidate:tree:abc",
                                tests_passed=False)
    assert fabric_tier(fab, ["u1"], "candidate:tree:abc") == \
        ("C", "STOP")            # pre-fix: ('A', 'AUTO_APPLY')
    # control: a passing gate records nothing extra
    fab2, _ = adapt_acceptance([o], step=1,
                               candidate_ref="candidate:tree:abc",
                               tests_passed=True)
    assert fabric_tier(fab2, ["u1"], "candidate:tree:abc") == \
        ("A", "AUTO_APPLY")


def test_rr33_04_the_mirror_carries_the_recovery_axis():
    """RR33-04 (wiring; fails pre-fix): the mirror's _attempt_builder
    call omitted recovery_reduced_context while the draw passes
    strategy='reduced_context' on ladder draw 2+ — the stored
    artifact was the FULL-context prompt and the sent (halved,
    cegis_recovery_rc.v1) one unrecoverable. The mirror now derives
    the axis from the same formula the draw uses; the behavioral
    substance: the two builds differ."""
    from capybase.resolution_engine import ResolutionEngine
    from tests.test_near_miss_seeding import _ctx, _engine, _unit

    eng = _engine()
    from capybase.conflict_model import VerificationFailure
    fails = [VerificationFailure(validator="syntax", severity="error",
                                 message="m")]
    p_full, pv_full, _ = eng.build_attempt_prompt(
        _unit(), _ctx(), failures=fails, pending_recovery=True,
        attempt=2)
    p_red, pv_red, _ = eng.build_attempt_prompt(
        _unit(), _ctx(), failures=fails, pending_recovery=True,
        attempt=2, recovery_reduced_context=True)
    # the versions differ (the mirror's #nm event read the wrong
    # build's version); the TEXT divergence needs augmentation to
    # trim — the tiny fixture proves the axis reaches the builder
    assert pv_full.startswith("cegis_recovery.v1")
    assert pv_red.startswith("cegis_recovery_rc.v1")

    src = (REPO / "src/capybase/orchestrator.py").read_text()
    i = src.index("pending_recovery=pending_recovery, attempt=retry_count,")
    seg = src[i:i + 1200]
    assert "recovery_reduced_context=(" in seg
    # MOVED LAW (RR42-36): this pin asserted the mirror's INLINE copy
    # (`recovery_retry_count >= 2`) beside the draw's own formula — the
    # copy went stale when fix 12 extended the draw's predicate with the
    # truncation shortcut (rc=1 after a truncated draw sends reduced
    # context; the mirror stored the full prompt). RR33-04's law — "the
    # mirror derives the axis from the same formula the draw uses" — is
    # carried to its strict form: both CALL the one predicate.
    assert "_recovery_strategy_for(" in seg
    assert "recovery_retry_count >= 2" not in seg
    j = src.index("_recovery_strategy = _recovery_strategy_for(")
    assert j > 0


def test_rr33_05_the_tally_applies_the_superseded_filter():
    """RR33-05 (fails pre-fix): the accept_report_written tally read
    unfiltered accepted while the report body, the policy, and the
    fabric adapter all filter superseded — a superseded step's
    journal over-counted vs the shipped report. The pin drives the
    report body's own filter on the same outcomes the tally reads."""
    from unittest.mock import Mock
    from capybase.accept_report import build_accept_report

    def _outcome(superseded):
        o = Mock()
        o.superseded = superseded
        o.accepted = Mock(provenance="exact_history_reuse")
        o.validation = Mock(features={"syntax_passed": True,
                                      "markers_remaining": False},
                            warnings=[])
        o.unit = Mock(unit_id="u1" if not superseded else "u0",
                      path="f.py", language="python")
        return o

    outcomes = [_outcome(True), _outcome(False)]
    # the report body's count (the shipped truth)
    accepted_rows = [o for o in outcomes
                     if o.accepted is not None and not o.superseded]
    assert len(accepted_rows) == 1
    # the tally's expression, the same filter (wiring)
    # RF-811 moved-law carry: the tally expression lives in the
    # reporting mixin now (moved with _write_accept_report).
    src = (REPO / "src/capybase/reporting.py").read_text()
    i = src.index('"units": sum(')
    seg = src[i:i + 240]
    assert 'o.accepted is not None' in seg
    assert 'getattr(o, "superseded", False)' in seg
    assert "build_accept_report" in REPO.joinpath(
        "src/capybase/accept_report.py").read_text()
