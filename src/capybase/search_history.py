"""M13-18 (S30-69): BOUNDS, LOOPS, DISPROOF, AND THE SESSION-WIDE
SEARCH HISTORY — the termination and memory laws of the
speculative search.

THE VISITED-STATE KEY: (origin, alternative fingerprint, original
failure position, counterexample fingerprint) — NEVER the same
branch twice: an exact key repeat is a duplicate, skipped by the
search (cycle termination). Not a permanent ban: a NEW
counterexample fingerprint or failure position makes a new key —
a later failure may legitimately reconsider the same origin.

THE DISPROOF RULE (the CEGIS lesson): SeriesCOUNTERevidence is
recorded only when the later failure is SUBSTANTIALLY UNCHANGED
across ALL FIVE components — failure family, root diagnostic
signature, implicated entity/unit, causal cluster, relevant
residual/obligation. An alternative that ADVANCES or MOVES the
failure (missing-API -> wrong-signature) is PROGRESS: not
counterevidence, and it may STRENGTHEN the attribution.

THE SESSION-WIDE MEMORY: the SeriesSearchHistory persists ACROSS
SUCCESSFUL ADOPTIONS — after C1 A->B is adopted and C4 passes, a
later C5 failure considering C1 again SEES the prior attempt
(visible to duplicate/loop detection, preventing oscillation)
without being banned from new paths.

THE BUDGET: the speculative-branch budget sits UNDER the shared
budget — reserved validation/promotion resources are structurally
unreachable (the speculative total is shared minus reserved; a
reservation consuming everything yields a zero budget whose first
spend exhausts). RESOURCE EXHAUSTION -> the ORIGINAL ESCALATION,
NEVER partial adoption: the search terminates with the original
outcome and the audit of what was attempted.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from capybase.lookahead import Budget, BudgetExhausted
from capybase.speculative import BRANCH_PASSED

#: the search outcomes (closed)
ORIGINAL_ESCALATION = "original_escalation"

#: the five disproof components (the signature's fields)
SIGNATURE_FIELDS = (
    "family", "root_diagnostic", "implicated", "causal_cluster",
    "residual_obligation",
)


@dataclass(frozen=True)
class FailureSignature:
    """The five-component failure signature — substantially
    unchanged means EQUAL ON ALL FIVE; any single move is
    progress."""

    family: str
    root_diagnostic: str
    implicated: tuple
    causal_cluster: str
    residual_obligation: str


def substantially_unchanged(before: FailureSignature,
                            after: FailureSignature) -> bool:
    """The disproof rule: counterevidence requires the failure
    UNCHANGED across every component — an alternative that moves
    ANY component (missing-API -> wrong-signature) is progress.
    The implicated field is normalized to a tuple: a list-vs-tuple
    slip must never manufacture 'progress' out of a type
    difference."""
    def _components(sig: FailureSignature):
        return (sig.family, sig.root_diagnostic,
                tuple(sig.implicated), sig.causal_cluster,
                sig.residual_obligation)
    return _components(before) == _components(after)


def branch_key(origin: str, alternative_fingerprint: str,
               failure_position: int,
               counterexample_fingerprint: str) -> tuple:
    """THE VISITED-STATE KEY — never the same branch twice.

    RR24-08: every component is normalized to a hash-stable
    primitive — the alternatives seam carries whatever a choice
    point or attribution record produced, and a structured
    fingerprint (a dict of tree metadata) crashed seen() with
    'unhashable type' straight out of the search loop. str() of a
    dict is deterministic (insertion-ordered repr), so equal-value
    structures still collide as the SAME visited state; an object
    with no value-__str__ keeps an address-bearing key — hashable
    (never a crash), with cross-walk recognition for such shapes
    registered as a residual (the production callers pass sha
    strings and string fingerprints)."""
    orig = origin if isinstance(origin, str) else str(origin)
    alt = (alternative_fingerprint
           if isinstance(alternative_fingerprint, str)
           else str(alternative_fingerprint))
    ce = (counterexample_fingerprint
          if isinstance(counterexample_fingerprint, str)
          else str(counterexample_fingerprint))
    pos = failure_position
    if isinstance(pos, bool) or not isinstance(pos, int):
        pos = int(pos)
    return (orig, alt, pos, ce)


@dataclass
class AttemptRecord:
    """One speculative attempt, visible session-wide."""

    key: tuple
    origin: str
    outcome: str
    observed_signature: "FailureSignature | None" = None
    counterevidence: bool = False


class SeriesSearchHistory:
    """Session-wide across adoptions: duplicates refuse, prior
    attempts stay visible, new evidence opens new keys."""

    def __init__(self):
        self._by_key: dict = {}
        self._by_origin: dict = {}

    def seen(self, key: tuple) -> bool:
        return key in self._by_key

    def attempts_for(self, origin: str) -> tuple:
        """The memory: every prior attempt at this origin —
        visible after adoptions, for duplicate/loop detection."""
        return tuple(self._by_origin.get(origin, ()))

    def record(self, key: tuple, origin: str, outcome: str,
               observed_signature=None) -> AttemptRecord:
        """Record one attempt. NEVER THE SAME BRANCH TWICE, here
        too: recording a seen key refuses loudly — a silent
        overwrite would append a phantom attempt to the origin's
        memory and corrupt duplicate/loop detection."""
        if key in self._by_key:
            raise ValueError(
                f"attempt {key} already recorded — never the same "
                "branch twice (the memory must not inflate)")
        rec = AttemptRecord(key=key, origin=origin,
                            outcome=outcome,
                            observed_signature=observed_signature)
        self._by_key[key] = rec
        # RR39-47: the same coercion branch_key applies — the loop
        # records the COERCED form (history.record(key, key[0], ...))
        # while a public-seat caller could pass the raw tuple; two
        # representations of one origin split _by_origin and
        # attempts_for returned only the caller's subset.
        self._by_origin.setdefault(
            origin if isinstance(origin, str) else str(origin),
            []).append(rec)
        return rec

    def observe_failure(self, origin: str,
                        alternative_fingerprint: str,
                        failure_position: int,
                        counterexample_fingerprint: str,
                        original_signature: FailureSignature,
                        observed_signature: FailureSignature,
                        outcome: str) -> "AttemptRecord | None":
        """THE DISPROOF RULE'S SEAT: record the attempt; when the
        later failure is SUBSTANTIALLY UNCHANGED from the
        original, the record carries counterevidence — a MOVED
        failure is progress (no counterevidence; the attribution
        may strengthen)."""
        key = branch_key(origin, alternative_fingerprint,
                         failure_position,
                         counterexample_fingerprint)
        if self.seen(key):
            return None          # never the same branch twice
        rec = self.record(key, origin, outcome, observed_signature)
        rec.counterevidence = substantially_unchanged(
            original_signature, observed_signature)
        return rec


def speculative_budget(shared_total: int, reserved: int) -> Budget:
    """The branch budget UNDER the shared budget: reserved
    validation/promotion resources are structurally unreachable
    (the speculative total is shared minus reserved; a full
    reservation yields a zero budget that exhausts on the first
    spend — the original escalation, never partial adoption)."""
    if reserved < 0 or shared_total < 0:
        raise ValueError("budgets are non-negative")
    return Budget(max(0, shared_total - reserved))


@dataclass
class SearchOutcome:
    outcome: str                     # ORIGINAL_ESCALATION | the
    #                                # passing branch's outcome
    attempts: list = field(default_factory=list)
    stopped_by: str = ""             # "exhausted" | "duplicates"
    #                                # | "candidates_exhausted"


def run_speculative_search(candidates, history: SeriesSearchHistory,
                           budget: Budget,
                           run_branch) -> SearchOutcome:
    """The bounded loop: each candidate is (key, runner); exact
    duplicates skip (cycle termination); the budget spends per
    branch; exhaustion terminates with the ORIGINAL ESCALATION —
    never partial adoption. A passing branch ends the search."""
    attempts: list = []
    total = skipped_dupes = 0
    for key, runner in candidates:
        total += 1
        if history.seen(key):
            skipped_dupes += 1
            continue            # never the same branch twice
        try:
            budget.spend()
        except BudgetExhausted:
            return SearchOutcome(
                outcome=ORIGINAL_ESCALATION, attempts=attempts,
                stopped_by="exhausted")
        # RR34-29: the bounded loop bounds everything except its own
        # runner — a raising branch propagated out (no SearchOutcome
        # at all, the spent budget unaccounted, every prior attempt's
        # audit discarded). The module law: terminate with the
        # ORIGINAL ESCALATION and the audit of what was attempted.
        try:
            outcome = runner()
        except Exception as exc:  # noqa: BLE001 — never lose the audit
            attempts.append((key, type(exc).__name__))
            return SearchOutcome(
                outcome=ORIGINAL_ESCALATION, attempts=attempts,
                stopped_by="runner_error")
        attempts.append((key, outcome))
        # RR20-40: a runner may have recorded ITS OWN attempt (the
        # public observe_failure seat exists for exactly that) — the
        # loop's record was unconditional and crashed the whole
        # search with the never-twice ValueError on return.
        if not history.seen(key):
            history.record(key, key[0], outcome)
        if outcome == BRANCH_PASSED:
            return SearchOutcome(
                outcome=outcome, attempts=attempts)
    if total > 0 and skipped_dupes == total:
        # RR18-51: candidates EXISTED but every one was already
        # explored — the pure-cycle entry (the search arrived with
        # its whole space disproven). Reported as "duplicates", not
        # candidate starvation: the vocabulary's whole purpose.
        return SearchOutcome(
            outcome=ORIGINAL_ESCALATION, attempts=attempts,
            stopped_by="duplicates")
    return SearchOutcome(
        outcome=ORIGINAL_ESCALATION, attempts=attempts,
        stopped_by="candidates_exhausted")
