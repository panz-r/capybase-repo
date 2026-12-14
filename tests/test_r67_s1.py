"""Pins for the r67 decision-client card: the design contract says
``ask`` NEVER raises — a question whose context carries a non-string
item passes every count-based guard and must come back as a locally
refused outcome, never a TypeError out of the body build."""

from __future__ import annotations

import time

from capybase.config import SystemOneConfig
from capybase.preflight import _check_not_self_rebase
from capybase.decisions import (
    ERR_MALFORMED_QUESTION,
    OUTCOME_ABSTAINED,
    CachedClient,
    DecisionQuestion,
    SystemOneClient,
    outcome_class,
)


def _client(**cfg) -> SystemOneClient:
    class Ok:
        def __call__(self, url, body, headers, timeout):
            return {"choice": "a"}

    base = {"base_url": "http://d:1/v1", "model": "decision",
            "retry_attempts": 1}
    base.update(cfg)
    return SystemOneClient(SystemOneConfig(**base), transport=Ok())


def _cached(**cfg) -> CachedClient:
    return CachedClient(_client(**cfg))


def _bad() -> DecisionQuestion:
    return DecisionQuestion(text="pick", options=["a", "b"], context=[1])


def test_ask_refuses_non_string_context_item_without_raising():
    """The cached chokepoint's ask returns a refused outcome (the key
    build and the inner client share the question's body build)."""
    cached = _cached()
    out = cached.ask(_bad())
    assert not out.ok
    assert out.error == ERR_MALFORMED_QUESTION
    assert outcome_class(out) == OUTCOME_ABSTAINED
    assert out.attempts == 0  # nothing reached the wire


def test_bare_client_ask_refuses_non_string_context_item():
    out = _client().ask(_bad())
    assert not out.ok
    assert out.error == ERR_MALFORMED_QUESTION
    assert outcome_class(out) == OUTCOME_ABSTAINED


def test_malformed_ask_does_not_wedge_the_open_breaker():
    """While the breaker is open the refused ask leaves no probe flight
    behind: the next good question is admitted at once (the half-open
    probe), not abstained behind ``budget:circuit_open`` for a
    cooldown."""
    cached = _cached(budget_breaker_cooldown_seconds=0.0)
    cached.budget.breaker_open = True
    cached.budget.breaker_opened_at = time.monotonic()
    assert not cached.ask(_bad()).ok
    good = DecisionQuestion(text="pick", options=["a", "b"])
    out = cached.ask(good)
    assert out.ok, out.error  # not budget:circuit_open


def test_packet_chars_never_raises_on_malformed_question():
    """Sizing takes the same wall: an unbuildable body reports a size
    no packet budget admits, so the packet loop refuses it locally."""
    assert _bad().packet_chars() > 10**9


def test_not_self_rebase_unresolvable_refs_is_unknown_not_pass():
    """A could-not-run check is UNKNOWN, never a pass: with target/HEAD
    unresolvable the not-self-rebase seat must journal ok=false. It
    stays non-blocking (the report's `passed` reads blocking checks
    alone), so the two flags together move no gate."""
    class _NoRefs:
        def resolve_ref(self, ref):
            return None

    check = _check_not_self_rebase(_NoRefs(), "main")
    assert check.ok is False
    assert check.blocking is False
