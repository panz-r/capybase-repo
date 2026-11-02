"""M13-19 (S30-70): INTEGRATE WITH LOOKAHEAD — the proactive
(M13-1..8) and recovery (M13-9..18) layers in ONE series session.

THE PROACTIVE SEAT (proactive_choice): at a choice point, dry-run
the next commit under EVERY candidate (EQUAL budgets — the cost
law), map each classification onto the comparator's first rung
(clean/satisfied -> True; conflict -> False; ambiguous/exhausted
-> None, the fail-closed unknown), and rank. Lookahead evidence
that would avoid backtracking entirely is spent HERE, cheaply.

THE PATH-SCOPED OUTCOME LAW: outcomes are stored as SeriesOutcome
{candidate, path_fingerprint, failure_fingerprint, result} — the
query API is the SAME TRIPLE, and no candidate-only query exists:
"candidate = series-dead-end" as a PERMANENT PROPERTY is
unrepresentable (another intermediate set may later pass F while
retaining A — the symmetric reading holds too: a passing outcome
never permanently blesses a candidate).

A SUCCESSFUL BACKTRACK BECOMES SERIES EVIDENCE: the
COUNTEREXAMPLE_PASSED records surface as series_evidence() for
routing/policy learning — path-scoped, like everything here.
Contradictory records (the same triple, different results) refuse
loudly.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

from capybase.comparator import ResolutionCandidate, rank_candidates
from capybase.lookahead import (
    ALREADY_SATISFIED,
    Budget,
    CLEAN,
    CONFLICT,
)

#: the outcome results (closed)
DEAD_END = "dead_end"
COUNTEREXAMPLE_PASSED = "counterexample_passed"
_RESULTS = (DEAD_END, COUNTEREXAMPLE_PASSED)


def path_fingerprint(realizations) -> str:
    """The intermediate-set path's deterministic fingerprint
    (candidate identities in replay order). An EMPTY path is
    missing data, not a path — it refuses rather than hashing
    nothing into a valid-looking fingerprint."""
    if not realizations:
        raise ValueError(
            "an empty intermediate set is not a path — refusing "
            "to fingerprint missing data")
    # RR24-72: JSON framing, not pipe-joining — realization ids
    # may carry '|' (serialized params, compound ids) and the raw
    # join collided distinct paths ('a|b','c' vs 'a','b|c'), so
    # divergent outcomes for DIFFERENT paths raised the
    # contradictory-outcome refusal (and collided the cache).
    import json
    return hashlib.sha256(
        json.dumps([str(r) for r in realizations]).encode("utf-8")
    ).hexdigest()[:16]


@dataclass(frozen=True)
class SeriesOutcome:
    """One outcome, PATH-SCOPED — never a permanent property."""

    candidate: str
    path_fingerprint: str
    failure_fingerprint: str
    result: str              # DEAD_END | COUNTEREXAMPLE_PASSED


class SeriesOutcomeStore:
    """The path-scoped outcome memory. There is deliberately NO
    candidate-only query: permanence is unrepresentable."""

    def __init__(self):
        self._by_key: dict = {}

    def record(self, outcome: SeriesOutcome) -> SeriesOutcome:
        if outcome.result not in _RESULTS:
            raise ValueError(
                f"unrecognized outcome result {outcome.result!r} "
                f"(closed set: {_RESULTS}) — a typo would store "
                f"quietly and never surface as evidence")
        key = (outcome.candidate, outcome.path_fingerprint,
               outcome.failure_fingerprint)
        existing = self._by_key.get(key)
        if existing is not None:
            if existing.result != outcome.result:
                raise ValueError(
                    f"contradictory outcomes for {key}: "
                    f"{existing.result!r} vs {outcome.result!r}")
            return existing
        self._by_key[key] = outcome
        return outcome

    def outcome_for(self, candidate: str, path_fingerprint: str,
                    failure_fingerprint: str) -> "SeriesOutcome | None":
        """The ONLY query shape: the full triple. A different path
        or failure reads None — the candidate carries no permanent
        property."""
        return self._by_key.get(
            (candidate, path_fingerprint, failure_fingerprint))

    def series_evidence(self) -> tuple:
        """The successful-backtrack records — routing/policy
        learning input, path-scoped."""
        return tuple(o for o in self._by_key.values()
                     if o.result == COUNTEREXAMPLE_PASSED)


def proactive_choice(candidates, tree_of, provider, next_sha: str,
                     budget_total: int = 64):
    """THE PROACTIVE SEAT: dry-run the next commit under EVERY
    candidate (equal budgets — the cost-asymmetry law), map the
    classifications onto the comparator's first rung, rank, and
    return (chosen identity, per-candidate evidence, ranking)."""
    for identity in candidates:      # completeness BEFORE spending
        if identity not in tree_of:  # (a mid-loop KeyError would
            raise ValueError(        # burn budgets first)
                f"no tree for candidate {identity!r}")
    evidence = {}
    rcs = []
    for identity in candidates:
        ev = provider.simulate_next(
            tree_of[identity], next_sha, Budget(budget_total))
        evidence[identity] = ev
        if ev.classification in (CLEAN, ALREADY_SATISFIED):
            clean = True
        elif ev.classification == CONFLICT:
            clean = False
        else:            # AMBIGUOUS | BUDGET_EXHAUSTED — unknown,
            clean = None  # never a guess
        rcs.append(ResolutionCandidate(
            identity=identity, current_verdict="VALID",
            next_replay_clean=clean))
    ranking = rank_candidates(rcs)
    chosen = ranking.tie_set[0].identity if ranking.tie_set else None
    return chosen, evidence, ranking
