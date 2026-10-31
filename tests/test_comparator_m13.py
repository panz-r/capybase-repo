"""M13-4 (S30-55): THE DETERMINISTIC COMPARATOR — the registration's
laws pinned: THE SAFETY PIN (future-friendly but outside the
admitted class is rejected BEFORE any ranking — lookahead can never
resurrect it), the caller-owned EQUIVALENCE CLASS (the admitted
verdict tokens; the comparator enforces the partition, never
re-derives the policy), the lexicographic ladder (never a weighted
score; residuals before adaptation before downstream preservation
before — LAST and weak — structural closeness), the fail-closed
UNKNOWN rule (a known value beats an unknown; unknown never invents
separation), and the ABSTENTION (no separating rung -> nothing
claimed, input order stands — the surface M13-5 reads for its own
no-difference abstention)."""

from __future__ import annotations

from capybase.comparator import (
    ABSTAINED,
    CURRENT_VALIDITY,
    ESTABLISHED,
    rank_candidates,
)
from capybase.comparator import ResolutionCandidate as RC


def test_the_safety_pin():
    """Future-friendly but CURRENTLY INVALID -> rejected BEFORE
    ranking; no future evidence buys back current validity."""
    future_friendly = RC(
        "ff", current_verdict="REJECTED", next_replay_clean=True,
        downstream_preserved=99, structural_closeness=0.99)
    humble = RC("humble", current_verdict="VALID")  # all rungs unknown
    r = rank_candidates([future_friendly, humble])
    assert [c.identity for c in r.tie_set] == ["humble"]
    assert len(r.rejected) == 1
    assert r.rejected[0].candidate is future_friendly
    assert r.rejected[0].reason == CURRENT_VALIDITY


def test_the_equivalence_class_is_caller_owned():
    """The policy decides which verdict tokens are equivalent:
    PASS and WORKING admitted together rank as one tie set, while
    a NEAR candidate — better on every rung — stays rejected. The
    comparator never orders BETWEEN verdicts (it cannot: they are
    equivalence tokens, not grades)."""
    passing = RC("passing", current_verdict="PASS",
                 downstream_preserved=1)
    working = RC("working", current_verdict="WORKING",
                 downstream_preserved=3)
    near = RC("near", current_verdict="NEAR_MATCH",
              downstream_preserved=5, strict_residuals=0)
    r = rank_candidates(
        [near, passing, working], admitted={"PASS", "WORKING"})
    assert {c.current_verdict for c in r.tie_set} == {"PASS", "WORKING"}
    assert [c.identity for c in r.tie_set] == ["working", "passing"]
    assert [x.candidate.identity for x in r.rejected] == ["near"]


def test_forgotten_admitted_fails_closed():
    """A caller using richer tokens who forgets `admitted` rejects
    everything — loudly, never silently ranking on the wrong class."""
    r = rank_candidates([RC("a", current_verdict="PASS")])
    assert r.tie_set == []
    assert r.rejected[0].reason == CURRENT_VALIDITY


def test_downstream_preservation_orders():
    """Fixture 1, static form: two valid candidates, only one
    preserves the downstream obligations -> ranked higher."""
    keeper = RC("keeper", current_verdict="VALID",
                downstream_preserved=3)
    breaker = RC("breaker", current_verdict="VALID",
                 downstream_preserved=1)
    r = rank_candidates([breaker, keeper])         # reversed input
    assert [c.identity for c in r.tie_set] == ["keeper", "breaker"]
    assert r.preference == ESTABLISHED
    assert "downstream_preserved" in r.separating


def test_no_difference_abstains():
    """Fixture 2, static form: no downstream difference (no rung
    separates) -> ABSTAINED, nothing claimed, the input order
    stands — the surface M13-5 reads before burning lookahead."""
    a = RC("a", current_verdict="VALID", downstream_preserved=2)
    b = RC("b", current_verdict="VALID", downstream_preserved=2)
    r = rank_candidates([b, a])
    assert r.preference == ABSTAINED
    assert r.separating == []
    assert [c.identity for c in r.tie_set] == ["b", "a"]  # stable


def test_the_ladder_order_residuals_before_downstream():
    """The registered order is fixed: fewer strict residuals beats
    downstream preservation — a weighted score could launder this."""
    residual_free = RC(
        "residual_free", current_verdict="VALID", strict_residuals=0,
        downstream_preserved=0)
    preserving = RC(
        "preserving", current_verdict="VALID", strict_residuals=2,
        downstream_preserved=5)
    r = rank_candidates([preserving, residual_free])
    assert [c.identity for c in r.tie_set] == [
        "residual_free", "preserving"]


def test_closeness_is_last_and_weak():
    """Structural closeness never overrides preservation; it only
    breaks ties after every stronger rung abstains or equalizes."""
    close_but_destructive = RC(
        "close_but_destructive", current_verdict="VALID",
        downstream_preserved=0, structural_closeness=0.9)
    distant_but_preserving = RC(
        "distant_but_preserving", current_verdict="VALID",
        downstream_preserved=2, structural_closeness=0.1)
    r = rank_candidates([close_but_destructive, distant_but_preserving])
    assert [c.identity for c in r.tie_set] == [
        "distant_but_preserving", "close_but_destructive"]
    # with preservation equalized, closeness decides (it is weak,
    # not powerless — the LAST discriminator)
    a = RC("a", current_verdict="VALID", downstream_preserved=1,
           structural_closeness=0.2)
    b = RC("b", current_verdict="VALID", downstream_preserved=1,
           structural_closeness=0.8)
    r2 = rank_candidates([a, b])
    assert [c.identity for c in r2.tie_set] == ["b", "a"]


def test_unknown_never_wins_and_never_invents():
    """Fail-closed per rung: a KNOWN value beats an UNKNOWN one (the
    demonstrable outranks the unprovable), but UNKNOWN never invents
    separation among itself — all-unknown candidates ABSTAIN."""
    known = RC("known", current_verdict="VALID",
               downstream_preserved=2)
    unknown = RC("unknown", current_verdict="VALID")
    r = rank_candidates([unknown, known])
    assert [c.identity for c in r.tie_set] == ["known", "unknown"]
    assert "downstream_preserved" in r.separating
    # all-unknown: nothing claimed, order stands
    x = RC("x", current_verdict="VALID")
    y = RC("y", current_verdict="VALID")
    r2 = rank_candidates([x, y])
    assert r2.preference == ABSTAINED and r2.separating == []


def test_the_lookahead_rung_abstains_until_m13_5():
    """next_replay_clean is None for every candidate before M13-5
    exists: the first rung contributes nothing, and the static
    rungs carry the ordering alone."""
    a = RC("a", current_verdict="VALID", next_replay_clean=None,
           downstream_preserved=1)
    b = RC("b", current_verdict="VALID", next_replay_clean=None,
           downstream_preserved=4)
    r = rank_candidates([a, b])
    assert "next_replay_clean" not in r.separating
    assert [c.identity for c in r.tie_set] == ["b", "a"]


def test_a_single_candidate_claims_nothing():
    """One admitted candidate: nothing to compare, so nothing is
    claimed (ABSTAINED) — it is admitted and ordered, that is all."""
    solo = RC("solo", current_verdict="VALID",
              downstream_preserved=1)
    r = rank_candidates([solo])
    assert [c.identity for c in r.tie_set] == ["solo"]
    assert r.preference == ABSTAINED and r.separating == []


def test_rr18_56_known_conflict_sinks_below_unknown():
    """RR18-56 (fails pre-fix): the boolean lookahead rung sorted
    known-False (a SIMULATED conflict on the next commit — a
    guarantee) ABOVE unknown (budget-exhausted, merely unproven):
    (0, 0) < (1, 0) put the guaranteed conflict first and
    proactive_choice adopted it, steering the rebase into the
    conflict it had already foreseen. Known-False now sinks below
    unknown on boolean rungs; True still leads; numeric rungs keep
    the known-beats-unknown law."""
    a = RC("A", current_verdict="VALID", next_replay_clean=None)
    b = RC("B", current_verdict="VALID", next_replay_clean=False)
    c = RC("C", current_verdict="VALID", next_replay_clean=True)
    r = rank_candidates([a, b, c])
    assert [x.identity for x in r.tie_set] == ["C", "A", "B"]
    assert "next_replay_clean" in r.separating
    # the numeric law untouched: known score beats unknown
    known = RC("known", current_verdict="VALID",
               downstream_preserved=0)
    unknown = RC("unknown", current_verdict="VALID")
    r2 = rank_candidates([unknown, known])
    assert [x.identity for x in r2.tie_set] == ["known", "unknown"]
