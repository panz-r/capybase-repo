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


def test_empty_side_deleted_arm_records_union_decline():
    """The deleted-kind arm's unresolvable branch — the deletion-
    respecting union declines — must record the decline the way its two
    sibling declines in the same method do; a bare return reads the
    mechanism census as an empty_side never engaged."""
    from types import SimpleNamespace

    from capybase.conflict_model import ConflictSide, ConflictUnit
    from capybase.empty_side import EmptySideMixin
    from capybase.orchestrator import Orchestrator

    class _Journal:
        def emit(self, event, payload, **kw):
            pass

    class _Fake:
        step = 1

        def __init__(self):
            self.journal = _Journal()
            self.attempts = []

        def _record_resolution_attempt(self, outcome, mechanism="",
                                       decision="", reason="", **kw):
            self.attempts.append(
                {"mechanism": mechanism, "decision": decision,
                 "reason": reason})

        def _empty_side_stage_sides(self, path):
            sides = {"current": "", "replayed": "keeper_line()\n"}
            base = "keeper_line()\n"
            blocks = [SimpleNamespace(
                base_text=base, current_text="",
                replayed_text="keeper_line()\n")]
            return sides, "keeper_line()\ncontext_line()\n", blocks

        def _dr_union(self, unit, region_base, other_block,
                      region_survivor=""):
            return False

    _Fake._record_decline = Orchestrator.__dict__["_record_decline"]
    _Fake._try_empty_side_fragment = (
        EmptySideMixin.__dict__["_try_empty_side_fragment"])

    unit = ConflictUnit(
        session_id="s", step_index=1, path="x.c", language="c",
        conflict_type="UU", unit_id="u", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text="context_line()\n"),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=""),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE",
                              text="keeper_line()\n"),
        original_worktree_text="context_line()\n", marker_span=(0, 1),
        structural_metadata={},
    )
    orch = _Fake()
    out = orch._try_empty_side_fragment(unit)
    assert out is None
    assert orch.attempts == [{
        "mechanism": "empty_side", "decision": "skip",
        "reason": "deletion_respecting_union declined"}]
