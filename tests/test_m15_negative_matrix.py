"""M15-9: THE NEGATIVE-TEST MATRIX — every failure mode of the
decisions capability, each pinned to exactly one of THE FOUR failure
outcomes, plus the budget classes and the abstention calibration.
All offline (stub transports).

CONFIDENCE IS NEVER AUTHORITY lives here too: a 0.99-confidence
out-of-options answer is rejected exactly like a 0.5 one.
"""

from __future__ import annotations

import pytest

from capybase.config import SystemOneConfig
from capybase.decisions import (
    ERR_NOT_READY,
    ERR_PACKET_TOO_LARGE,
    OUTCOME_ABSTAINED,
    OUTCOME_OK,
    OUTCOME_REJECTED,
    OUTCOME_UNINFORMED,
    Budget,
    CachedClient,
    DecisionOutcome,
    DecisionQuestion,
    SystemOneClient,
    TransportError,
    calibration_report,
    outcome_class,
)


def _client(transport, **cfg) -> SystemOneClient:
    base = {"base_url": "http://d:1/v1", "model": "decision",
            "retry_attempts": 1}
    base.update(cfg)
    return SystemOneClient(SystemOneConfig(**base), transport=transport)


def _q(**kw) -> DecisionQuestion:
    args = {"text": "pick", "options": ["a", "b"]}
    args.update(kw)
    return DecisionQuestion(**args)


# --- the four outcome classes: the complete mapping ---------------------------

def test_every_error_maps_to_exactly_one_outcome_class():
    cases = [
        # UNINFORMED: transport/server faults — proceed deterministically
        (ERR_NOT_READY, OUTCOME_UNINFORMED),
        ("transport_error", OUTCOME_UNINFORMED),
        ("http_status:500", OUTCOME_UNINFORMED),
        # ABSTAINED: the question was not asked (budgets + local guards)
        ("budget:session_questions_exhausted", OUTCOME_ABSTAINED),
        ("budget:circuit_open", OUTCOME_ABSTAINED),
        ("budget:unit_questions_exhausted", OUTCOME_ABSTAINED),
        ("budget:ask_wall_exhausted", OUTCOME_ABSTAINED),
        ("packet_exceeds_local_budget", OUTCOME_ABSTAINED),
        ("too_many_options", OUTCOME_ABSTAINED),
        ("empty_options", OUTCOME_ABSTAINED),
        # REJECTED: the server answered INVALIDLY — never an instruction
        ("malformed_answer", OUTCOME_REJECTED),
        ("choice_out_of_options", OUTCOME_REJECTED),
    ]
    for err, expected in cases:
        out = DecisionOutcome(ok=False, error=err, question=_q())
        assert outcome_class(out) == expected, err
    assert outcome_class(DecisionOutcome(ok=True, question=_q())) == (
        OUTCOME_OK)
    # unknown error classes default UNINFORMED (fail-open, never silent)
    assert outcome_class(DecisionOutcome(
        ok=False, error="never_seen_before", question=_q())) == (
        OUTCOME_UNINFORMED)


def test_confidence_is_never_authority():
    """A 0.99-confidence answer naming an unoffered option is rejected
    EXACTLY like a low-confidence one — confidence is telemetry, the
    membership check is the authority."""
    class Confident:
        def __call__(self, url, body, headers, timeout):
            return {"choice": "made_up", "confidence": 0.99}
    out = _client(Confident()).ask(_q())
    assert not out.ok
    assert outcome_class(out) == OUTCOME_REJECTED
    assert out.answer is None  # the confidence rode NOTHING through


# --- the six budget classes ------------------------------------------------------

def test_session_question_budget_abstains_without_wire():
    class Counting:
        calls = 0

        def __call__(self, url, body, headers, timeout):
            Counting.calls += 1
            return {"choice": "a"}

    cached = CachedClient(
        _client(Counting(), budget_questions_per_session=3))
    for i in range(3):
        assert cached.ask(_q(text=f"q{i}"), unit_key="u").ok
    out4 = cached.ask(_q(text="q4"), unit_key="u")
    assert not out4.ok and out4.error == "budget:session_questions_exhausted"
    assert outcome_class(out4) == OUTCOME_ABSTAINED
    assert Counting.calls == 3          # the 4th never touched the wire


def test_unit_budget_scopes_per_unit_key():
    class Ok:
        def __call__(self, url, body, headers, timeout):
            return {"choice": "a"}

    cached = CachedClient(_client(Ok(), budget_questions_per_unit=2))
    assert cached.ask(_q(text="u1a"), unit_key="unit1").ok
    assert cached.ask(_q(text="u1b"), unit_key="unit1").ok
    capped = cached.ask(_q(text="u1c"), unit_key="unit1")
    assert capped.error == "budget:unit_questions_exhausted"
    # a DIFFERENT unit still has its own budget
    assert cached.ask(_q(text="u2a"), unit_key="unit2").ok


def test_the_circuit_breaker_opens_and_heals():
    class Flaky:
        def __init__(self):
            self.calls = 0

        def __call__(self, url, body, headers, timeout):
            self.calls += 1
            raise TransportError("connection: refused")

    transport = Flaky()
    cached = CachedClient(_client(transport, budget_breaker_failures=3))
    for i in range(3):
        out = cached.ask(_q(text=f"q{i}"), unit_key="u")
        assert outcome_class(out) == OUTCOME_UNINFORMED
    calls_at_open = transport.calls
    # the breaker is OPEN: further asks abstain locally, zero wire
    out4 = cached.ask(_q(text="never-sent"), unit_key="u")
    assert out4.error == "budget:circuit_open"
    assert outcome_class(out4) == OUTCOME_ABSTAINED
    assert transport.calls == calls_at_open
    assert cached.wire_calls == calls_at_open
    # the breaker HEALS on a success tick (never sticky)
    cached.budget.breaker_open = False
    cached.budget.consecutive_failures = 0
    class Healed(Flaky):
        def __call__(self, url, body, headers, timeout):
            return {"choice": "a"}
    cached.inner._transport = Healed()
    assert cached.ask(_q(text="heal"), unit_key="u").ok


def test_cache_hits_spend_no_budget():
    class Once:
        calls = 0

        def __call__(self, url, body, headers, timeout):
            Once.calls += 1
            return {"choice": "a"}

    cached = CachedClient(
        _client(Once(), budget_questions_per_session=1))
    q = _q(text="same")
    assert cached.ask(q).ok
    assert cached.budget.session_asks == 1
    assert cached.ask(q).ok               # replay: cached
    assert cached.budget.session_asks == 1  # spent NOTHING


def test_ask_wall_budget():
    class Slow:
        def __call__(self, url, body, headers, timeout):
            import time as _t
            _t.sleep(0.02)
            return {"choice": "a"}

    cached = CachedClient(_client(Slow(), budget_ask_wall_seconds=0.05))
    for i in range(3):
        cached.ask(_q(text=f"q{i}"), unit_key="u")
    out = cached.ask(_q(text="over"), unit_key="u")
    assert out.error == "budget:ask_wall_exhausted"


def test_not_ready_abstains_cleanly_before_budget():
    cached = CachedClient(SystemOneClient(SystemOneConfig()))
    out = cached.ask(_q())
    assert out.error == ERR_NOT_READY


# --- abstention calibration --------------------------------------------------------

def test_calibration_report_partitions_without_scoring_beliefs():
    report = calibration_report([
        {"expected": "a", "outcome_class": OUTCOME_OK, "choice": "a"},
        {"expected": "a", "outcome_class": OUTCOME_OK, "choice": "b"},
        {"expected": "a", "outcome_class": OUTCOME_ABSTAINED},
        {"expected": "a", "outcome_class": OUTCOME_UNINFORMED},
        {"expected": "a", "outcome_class": OUTCOME_REJECTED},
    ])
    assert report["questions"] == 5
    assert report["answered"] == 2 and report["correct"] == 1
    assert report["wrong"] == 1
    assert report["accuracy_when_answered"] == 0.5
    assert report["abstention_rate"] == 0.6
    assert "confidence" not in str(report)   # counts answers, not beliefs
    assert calibration_report([]) == {"questions": 0}


# --- review fixes (S30-215): the breaker heals (half-open) + transport-only ----

def test_breaker_heals_via_half_open_probe():
    """A breaker that refused every ask could NEVER heal (healing needs
    a success tick) — a transient outage would kill decisions for the
    whole session. After the cooldown ONE ask passes as the probe:
    success closes the breaker."""
    class Down:
        calls = 0

        def __call__(self, url, body, headers, timeout):
            Down.calls += 1
            raise TransportError("connection: refused")

    cached = CachedClient(_client(
        Down(), budget_breaker_failures=2,
        budget_breaker_cooldown_seconds=0.0))
    cached.ask(_q(text="a"), unit_key="u")
    cached.ask(_q(text="b"), unit_key="u")      # breaker opens
    assert cached.budget.breaker_open
    out = cached.ask(_q(text="probe"), unit_key="u")
    assert outcome_class(out) == OUTCOME_UNINFORMED   # the probe went out
    # swap in a healthy transport: the next probe CLOSES the breaker
    class Up:
        def __call__(self, url, body, headers, timeout):
            return {"choice": "a"}
    cached.inner._transport = Up()
    assert cached.ask(_q(text="heal"), unit_key="u").ok
    assert not cached.budget.breaker_open


def test_breaker_reopens_when_the_probe_fails():
    class Always:
        def __call__(self, url, body, headers, timeout):
            raise TransportError("connection: refused")

    cached = CachedClient(_client(
        Always(), budget_breaker_failures=2,
        budget_breaker_cooldown_seconds=0.0))
    cached.ask(_q(text="a"), unit_key="u")
    cached.ask(_q(text="b"), unit_key="u")
    assert cached.budget.breaker_open
    opened_at = cached.budget.breaker_opened_at
    cached.ask(_q(text="probe"), unit_key="u")  # probe fails
    assert cached.budget.breaker_open           # still open
    assert cached.budget.breaker_opened_at >= opened_at  # re-armed


def test_rejected_answers_never_trip_the_availability_breaker():
    """An endpoint that ANSWERS (wrongly) is up: rejections are answer-
    quality (calibration territory), not availability — the breaker
    must stay closed no matter how many consecutive rejections."""
    class Garbage:
        def __call__(self, url, body, headers, timeout):
            return {"choice": "not_offered", "confidence": 0.9}

    cached = CachedClient(_client(Garbage(), budget_breaker_failures=2))
    for i in range(5):
        out = cached.ask(_q(text=f"q{i}"), unit_key="u")
        assert outcome_class(out) == OUTCOME_REJECTED
    assert not cached.budget.breaker_open
    assert cached.budget.consecutive_failures == 0


def test_rr19_66_breaker_state_is_timestamp_paired_by_construction():
    """RR19-66 REJECTED (unreachable premise + concurrency-free probe
    claim): the report premised breaker_open True with breaker_opened_at
    None ('restored from state, tripped by an external fault detector,
    or reset without timestamping') — no such path exists: the pair is
    SET together and RESET together at decisions.py's only two mutation
    sites (the _tick trip and the heal), Budget is never serialized or
    restored, and no external code touches the fields (grep: every
    assignment lives in the same five lines). The 'or 0.0' fallback is
    dead code for a violated invariant. The probe-flood leg needs
    CONCURRENT asks during the half-open window — the decision client
    runs inside the sequential orchestration (one ask in flight; the
    probe's own _tick re-arms or heals before the next ask), and the
    probe-uniqueness pins (heals-via-probe, reopens-when-probe-fails)
    freeze exactly that sequential contract. This witness freezes the
    pairing invariant through the real trip/heal cycle."""
    from capybase.decisions import Budget
    b = Budget(breaker_failures=2, breaker_cooldown_seconds=30.0)
    assert not b.breaker_open and b.breaker_opened_at is None
    # the trip path sets the pair TOGETHER
    b._tick("u", transport_failed=True, wall=0.0)
    b._tick("u", transport_failed=True, wall=0.0)
    assert b.breaker_open and b.breaker_opened_at is not None
    # the refusal honors the cooldown while paired
    assert b.refusal("u") == "budget:circuit_open"
    # the heal path resets the pair TOGETHER
    b._tick("u", transport_failed=False, wall=0.0)
    assert not b.breaker_open and b.breaker_opened_at is None
