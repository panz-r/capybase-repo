"""M10-16 (S29-355's registration): THE CONSERVATIVE
STOP-POLICY pins — the stopping conditions in ONE auditable
path, structural reasons only, and the no-learned-stopping
law enforced BY CONSTRUCTION (the signature cannot express a
learned-probability stop).
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

from capybase.stop_policy import (
    BUDGET, CEGIS_CAP, CYCLE, EXHAUSTED, NO_ELIGIBLE,
    STRUCTURAL_REASONS, StopDecision, consider_stop,
)

_TIER = ("empty_side_fragment", "docs_union", "list_union",
         "combination_search", "source_portfolio")


def _facts(**over):
    facts = dict(eligible=_TIER, attempted=set(),
                 budget_exhausted=False,
                 state_seen_before=False,
                 cegis_cap_reached=False)
    facts.update(over)
    return facts


def test_the_identical_state_cycle_terminates():
    """THE REGISTRATION'S RULE: a returned-to state stops —
    cycling cannot make progress — even with every mechanism
    still nominally eligible."""
    dec = consider_stop(**_facts(state_seen_before=True))
    assert dec.stop and dec.reason == CYCLE


def test_a_new_state_resets_relevant_exhaustion():
    """State A exhausts every eligible mechanism -> stop; the
    NEW state's call arrives with a fresh attempted-set (the
    once-per-state registry is per-state) -> NO stop — the
    exhaustion never carries across states."""
    exhausted = consider_stop(
        **_facts(attempted=set(_TIER)))
    assert exhausted.stop and exhausted.reason == EXHAUSTED
    fresh_state = consider_stop(
        **_facts(attempted=set()))
    assert fresh_state.stop is False
    assert fresh_state.reason == ""


def test_one_eligible_remaining_is_no_early_stop():
    """THE REGISTRATION'S LAW: an UNTRIED mechanism is never
    skipped — every tier mechanism attempted, the model still
    eligible -> no stop."""
    dec = consider_stop(**_facts(
        eligible=_TIER + ("llm",),
        attempted=set(_TIER)))
    assert dec.stop is False


def test_budget_exhaustion_beats_everything_and_never_accepts(
        tmp_path):
    """The LIVE leg (M10-7's fixture shape): model_calls=0 ->
    the model mechanism is ineligible BEFORE any call, the
    journal carries stop_decision{budget_exhausted} from the
    ONE path, and the unit ESCALATES (a stop is an
    escalation, never an acceptance). The precedence leg:
    budget beats a simultaneous cycle."""
    repo = tmp_path / "repo"
    repo.mkdir()
    from tests.conftest import git
    from tests.test_adaptive_routing import (
        _Client, _config, _drive, _events)
    git(repo, "init", "-q", "-b", "main")
    (repo / "f.py").write_text("t = 10\nprint(t)\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "S")
    git(repo, "checkout", "-q", "-b", "feat")
    (repo / "f.py").write_text("t = 20\nprint(t)\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "R")
    git(repo, "checkout", "-q", "main")
    (repo / "f.py").write_text("t = 30\nprint(t)\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "T")
    git(repo, "checkout", "-q", "feat")
    cfg = _config(tmp_path)
    cfg.budget.model_calls = 0
    r = _drive(repo, cfg)
    assert r.escalated is True
    stops = [e["payload"] for e in _events(r)
             if e["event_type"] == "stop_decision"]
    assert stops and all(
        s["stop"] is True and s["reason"] == BUDGET
        for s in stops)
    # never accepts: no candidate_accepted for the unit
    assert not any(e["event_type"] == "candidate_accepted"
                   for e in _events(r))
    # the precedence: budget beats a simultaneous cycle
    dec = consider_stop(**_facts(
        budget_exhausted=True, state_seen_before=True))
    assert dec.reason == BUDGET


def test_the_closed_vocabulary_and_the_precedence():
    """A stop reason outside the structural vocabulary RAISES
    (the closed-set law), and the precedence is deterministic:
    budget > cycle > no-eligible > exhausted > cap."""
    with pytest.raises(ValueError, match="structural"):
        StopDecision(True, "model_probs_say_stop")
    assert StopDecision(False, "").stop is False  # no-reason
    assert consider_stop(**_facts(
        state_seen_before=True,
        eligible=(), attempted=set(_TIER))).reason == CYCLE
    assert consider_stop(**_facts(
        eligible=(), attempted=set())).reason == NO_ELIGIBLE
    assert consider_stop(**_facts(
        attempted=set(_TIER))).reason == EXHAUSTED
    assert consider_stop(**_facts(
        cegis_cap_reached=True)).reason == CEGIS_CAP
    assert STRUCTURAL_REASONS == frozenset(
        {BUDGET, CYCLE, NO_ELIGIBLE, EXHAUSTED, CEGIS_CAP})


def test_the_signature_law_no_learned_stopping():
    """THE LAW, AUDITABLE: consider_stop's inputs are EXACTLY
    the five structural facts — keyword-only, no default
    probability/score/threshold parameter exists for a
    learned stop to hide in. A learned-probability stop
    cannot even be EXPRESSED through this path."""
    import inspect
    sig = inspect.signature(consider_stop)
    params = list(sig.parameters.values())
    assert [p.name for p in params] == [
        "eligible", "attempted", "budget_exhausted",
        "state_seen_before", "cegis_cap_reached"]
    assert all(p.kind is inspect.Parameter.KEYWORD_ONLY
               for p in params)
    # and the decision itself carries only the structural
    # vocabulary — no score field to launder
    fields = {f for f in StopDecision.__dataclass_fields__}
    assert fields == {"stop", "reason", "detail"}


def test_rr18_41_exhausted_semantics_and_the_architectural_census():
    """RR18-41 DISPOSITIONED OBSERVATION-TRUE / BLUEPRINT-NO-OP:
    the report correctly observed that every orchestrator site
    passes attempted=set(), making the EXHAUSTED branch journal-
    absent at runtime — but its fix read unit._attempted_mechanisms,
    an attribute NOTHING writes (verified by grep), so the wired
    call still passed set() and decided identically (probe:
    decision False). The orchestrator's M10-16 doctrine ('the
    decision layer is the auditable path, not a second gate' —
    each site carries a forcing fact for its own structural
    check) has no seam where set-exhaustion IS the fact; the
    policy's semantics stay pinned here."""
    assert consider_stop(
        eligible=("llm",), attempted=set(),
        budget_exhausted=False, state_seen_before=False,
        cegis_cap_reached=False).stop is False
    d = consider_stop(
        eligible=("llm",), attempted={"llm"},
        budget_exhausted=False, state_seen_before=False,
        cegis_cap_reached=False)
    assert d.stop and d.reason == EXHAUSTED
    d2 = consider_stop(
        eligible=("llm", "structural"), attempted={"llm"},
        budget_exhausted=False, state_seen_before=False,
        cegis_cap_reached=False)
    assert d2.stop is False  # structural still unattempted


def test_rr22_31_unpopulated_attempt_history_is_the_empty_set():
    """RR22-31 (fails pre-fix): attempted=None (an initial state, an
    audit journal entry not yet carrying the history) crashed
    consider_stop with TypeError at set(None) — the policy's own
    doctrine is 'pure and total'; None reads as the empty set."""
    from capybase.stop_policy import consider_stop
    d = consider_stop(eligible=("llm",), attempted=None,
                      budget_exhausted=False, state_seen_before=False,
                      cegis_cap_reached=False)
    assert d.stop is False
    # and None with everything eligible already tried elsewhere still
    # declines properly (control)
    d2 = consider_stop(eligible=(), attempted=None,
                       budget_exhausted=False, state_seen_before=False,
                       cegis_cap_reached=False)
    assert d2.stop is True


def test_rr26_11_materialized_eligible_and_reason_invariant():
    """RR26-11 (probe verbatim: an EMPTY generator passed the 'if
    not eligible' truthiness gate (every generator is truthy),
    then set(gen) read set(), the empty subset read EXHAUSTED —
    the caller was told every mechanism was attempted when NOT
    ONE was invocable; and StopDecision(False, reason=BUDGET)
    passed validation — the docstring's own invariant 'reason is
    empty iff stop is False' enforced on neither half's
    reciprocal). The eligible set materializes ONCE, and the
    invariant holds both directions."""
    import pytest

    from capybase.stop_policy import (
        BUDGET, EXHAUSTED, NO_ELIGIBLE, StopDecision, consider_stop)

    dec = consider_stop(
        eligible=(m for m in []), attempted=set(),
        budget_exhausted=False, state_seen_before=False,
        cegis_cap_reached=False)
    assert dec.stop and dec.reason == NO_ELIGIBLE   # not EXHAUSTED
    # a populated generator still works through the same door
    dec2 = consider_stop(
        eligible=iter(["m1", "m2"]), attempted=set(),
        budget_exhausted=False, state_seen_before=False,
        cegis_cap_reached=False)
    assert not dec2.stop
    dec3 = consider_stop(
        eligible=iter(["m1"]), attempted=["m1"],
        budget_exhausted=False, state_seen_before=False,
        cegis_cap_reached=False)
    assert dec3.stop and dec3.reason == EXHAUSTED

    with pytest.raises(ValueError, match="no reason to name"):
        StopDecision(False, reason=BUDGET)
    with pytest.raises(ValueError, match="must be a bool"):
        StopDecision(1, reason="")
    assert StopDecision(False).reason == ""
