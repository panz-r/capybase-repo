"""M13-4 (S30-55): THE DETERMINISTIC COMPARATOR — ranks candidate
resolutions for the current replay position under two laws:

THE CURRENT-VALIDITY TIE SET comes FIRST: only candidates the
caller's CURRENT acceptance/evidence policy ADMITS — the verdict
equivalence class the policy declares — enter the ranking at all,
and no later evidence (lookahead included, when
M13-5 exists) can ever resurrect a candidate current validation
rejected — future-friendliness is not a currency that buys back
current validity (THE SAFETY PIN).

THE COMPARISON IS LEXICOGRAPHIC, never a weighted score (the
signals correlate; a weight would launder one signal into another):
next replay succeeds cleanly -> fewer strict residuals -> less
required adaptation -> downstream entity/preimage preservation ->
weak structural-closeness signals LAST (entity-name recognizability
is deliberately weak — per M13-7, a legitimate target-side rename
may be preferable while the next commit still maps perfectly).

BEFORE M13-5 EXISTS the comparator operates only on cheaper static
series evidence: the lookahead rung (next_replay_clean) is None for
every candidate and therefore ABSTAINS — no ordering is invented
from absent evidence. The same fail-closed rule holds per rung: a
KNOWN value beats an UNKNOWN one (the demonstrable outranks the
unprovable), but UNKNOWN never invents separation among itself. If
no rung strictly separates the tie set, the preference is ABSTAINED
and the input order stands (stable) — the result also publishes
which rungs separated, so M13-5 can honor its own no-difference
abstention without re-deriving the comparison.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

#: the preference vocabulary (closed)
ESTABLISHED = "ESTABLISHED"    # at least one rung strictly separated
ABSTAINED = "ABSTAINED"        # no rung separated — nothing claimed

#: the only rejection reason (v1): the current-policy verdict
CURRENT_VALIDITY = "CURRENT_VALIDITY"


@dataclass
class ResolutionCandidate:
    """One candidate resolution, carrying the rung values the caller
    could derive. current_verdict is the caller's current-policy
    verdict TOKEN (an equivalence class, not a grade — the caller
    decides which tokens are admissible together via rank_candidates'
    `admitted`); the fail-closed default is REJECTED. None rung values
    mean UNKNOWN — the rung abstains for that candidate; it never
    wins on missing evidence and never invents separation against
    another unknown."""

    identity: str
    current_verdict: str = "REJECTED"  # the caller's policy verdict
    next_replay_clean: "bool | None" = None   # M13-5 lookahead (None until)
    strict_residuals: "int | None" = None
    required_adaptation: "int | None" = None
    downstream_preserved: "int | None" = None
    structural_closeness: "float | None" = None


@dataclass
class Rejection:
    """A candidate refused entry to the tie set, with the reason."""

    candidate: ResolutionCandidate
    reason: str                      # CURRENT_VALIDITY (the closed v1 set)


@dataclass
class RankingResult:
    """The comparator's verdict."""

    tie_set: list[ResolutionCandidate]  # ordered best-first; stable
                                        # (input order) within full ties
    rejected: list[Rejection]           # never ranked, never resurrected
    preference: str                     # ESTABLISHED | ABSTAINED (also
                                        # ABSTAINED for a single-candidate
                                        # or empty tie set — with nothing
                                        # to compare, nothing is claimed)
    separating: list[str]               # the rung names that strictly
                                        # separated the tie set (the M13-5
                                        # no-difference handoff surface)


#: THE LADDER (the registration's order, fixed in code — a caller
#: cannot reorder it): (field, direction) with +1 more-is-better and
#: -1 fewer-is-better.
_LADDER = (
    ("next_replay_clean", +1),     # lookahead — abstains until M13-5
    ("strict_residuals", -1),
    ("required_adaptation", -1),
    ("downstream_preserved", +1),
    ("structural_closeness", +1),  # deliberately weak, deliberately last
)


def _runk_key(candidate: ResolutionCandidate, name: str,
              direction: int) -> tuple:
    v = getattr(candidate, name)
    if v is None:
        return (1, 0)              # UNKNOWN: after every known value
    # RR34-38: non-finite normalizes to the WORST end (RR25-32's
    # law at this cousin) — NaN keys compare unequal to everything
    # (the "deterministic and stable" order silently degrades to
    # input order) and two distinct NaN objects hash differently,
    # so the `separating` set counted garbage as separation ->
    # preference=ESTABLISHED on evidence the docstring calls
    # unprovable (fail-UNSAFE: garbage reordered candidates).
    if isinstance(v, float) and not math.isfinite(v):
        return (2, 0)              # NON-FINITE: worse than UNKNOWN
    # RR18-56: a BOOLEAN rung's False is DEMONSTRABLY BAD
    # (next_replay_clean=False is a simulated conflict on the next
    # commit — a guarantee, not a score); ranking it above UNKNOWN
    # steered proactive lookahead into the guaranteed conflict over
    # the merely-unproven candidate. Known-False sinks BELOW
    # unknown on boolean rungs; numeric rungs keep the known-beats-
    # unknown law untouched (their known values are scores, and a
    # low score still beats no information).
    if isinstance(v, bool) and not v:
        return (2, 0)              # KNOWN FALSE: worse than UNKNOWN
    # ascending sort, negated so more-is-better (+1) sorts best-first
    return (0, -direction * v)


def rank_candidates(
        candidates: list[ResolutionCandidate],
        admitted: "set[str] | None" = None) -> RankingResult:
    """Partition by current validity, then order the tie set
    lexicographically down the ladder. `admitted` is the set of
    verdict TOKENS the current policy treats as equivalent-and-valid
    (the caller owns the policy's equivalence; the comparator only
    enforces the partition); the default admits the single class
    {"VALID"} — a caller using richer tokens who forgets `admitted`
    fails closed (everything rejects), never silently. Deterministic
    and stable: candidates the ladder cannot separate keep their
    input order, and the result says so (ABSTAINED) rather than
    pretending."""
    admitted_set = admitted if admitted is not None else {"VALID"}
    tie = [c for c in candidates if c.current_verdict in admitted_set]
    rejected = [
        Rejection(candidate=c, reason=CURRENT_VALIDITY)
        for c in candidates if c.current_verdict not in admitted_set]
    separating: list[str] = []
    for name, direction in _LADDER:
        if tie and len({_runk_key(c, name, direction) for c in tie}) > 1:
            separating.append(name)
    ordered = sorted(
        tie, key=lambda c: tuple(
            _runk_key(c, name, direction)
            for name, direction in _LADDER))
    return RankingResult(
        tie_set=ordered, rejected=rejected,
        preference=ESTABLISHED if separating else ABSTAINED,
        separating=separating)
