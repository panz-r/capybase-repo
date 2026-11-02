"""M10-16 (S29-355's registration): THE CONSERVATIVE
STOP-POLICY ABSTRACTION — escalation's stopping conditions
in ONE auditable function. v0 stops ONLY for STRUCTURAL
reasons; there is NO learned-probability stopping, and the
law is enforced BY CONSTRUCTION: the decision function's
signature carries only structural facts — a
learned-probability stop cannot even be EXPRESSED through
this path, so no caller can launder one in.

THE FIVE STRUCTURAL REASONS (the closed vocabulary; the
precedence is deterministic — the most severe first):
- budget_exhausted: the hard budget is spent (EF+'s consult)
  — escalate, NEVER accept;
- identical_state_cycle: the loop has returned to a state it
  already occupied (the routing state key seen before, or
  its loop-level avatars: an identical candidate, a repeated
  hard-failure signature, a cosmetic-variation convergence)
  — cycling cannot make progress;
- no_eligible_mechanisms: nothing is invocable (the model
  window guard's class — the tier declined and the model is
  structurally unusable);
- mechanisms_exhausted: every eligible mechanism has already
  run for this state without an acceptance;
- cegis_cap: the retry budget (the unit-count-aware cap, the
  header cap) is reached.

EVEN ONE eligible mechanism remaining -> NO early stop (the
registration's law: an untried mechanism is never skipped).
A NEW state resets relevant exhaustion — the exhaustion fact
is per-state input, so a fresh state arrives with a fresh
attempted-set by construction.
"""

from __future__ import annotations

from dataclasses import dataclass

BUDGET = "budget_exhausted"
CYCLE = "identical_state_cycle"
NO_ELIGIBLE = "no_eligible_mechanisms"
EXHAUSTED = "mechanisms_exhausted"
CEGIS_CAP = "cegis_cap"

#: the CLOSED vocabulary — a reason outside it is a bug, and
#: StopDecision consumers may assert membership
STRUCTURAL_REASONS = frozenset({
    BUDGET, CYCLE, NO_ELIGIBLE, EXHAUSTED, CEGIS_CAP})


@dataclass(frozen=True)
class StopDecision:
    """One stop consideration. ``reason`` is empty iff
    ``stop`` is False (a non-stop has no reason to name)."""

    stop: bool
    reason: str = ""
    detail: str = ""

    def __post_init__(self):
        if not isinstance(self.stop, bool):
            raise ValueError(
                f"stop must be a bool, got "
                f"{type(self.stop).__name__}")
        if self.stop and self.reason not in STRUCTURAL_REASONS:
            raise ValueError(
                f"a stop reason must be structural, got "
                f"{self.reason!r} (the closed vocabulary: "
                f"{sorted(STRUCTURAL_REASONS)})")
        # RR26-11: the invariant's OTHER half — 'reason is empty
        # iff stop is False' was documented but unenforced, and a
        # non-stop carrying 'budget_exhausted' corrupted telemetry
        # into false budget alarms
        if not self.stop and self.reason != "":
            raise ValueError(
                f"a non-stop decision has no reason to name, got "
                f"{self.reason!r}")


def consider_stop(*, eligible, attempted,
                  budget_exhausted: bool,
                  state_seen_before: bool,
                  cegis_cap_reached: bool) -> StopDecision:
    """THE ONE AUDITABLE PATH. ``eligible`` is the invocable
    mechanism set at this seam; ``attempted`` is the set
    already run FOR THIS STATE (a new state arrives with a
    fresh set — exhaustion never carries across states).
    Pure and total: no I/O, no clocks, no learned inputs
    (the signature cannot express them).

    RR18-41 census note: EXHAUSTED is closed-vocabulary policy,
    exercised by the policy's own pins, but JOURNAL-ABSENT from
    the orchestrator BY ARCHITECTURE — every M10-16 site is a
    structural checkpoint carrying its own forcing fact
    (budget/wall → BUDGET, repeated signature/cosmetic cycling →
    CYCLE, retry + header caps → CEGIS_CAP, oversized/declined
    tier → NO_ELIGIBLE); no seam observes set-exhaustion as a
    fact, and "the llm ran repeatedly without acceptance" is
    expressed as the retry cap. The round-18 report's wiring
    blueprint (read unit._attempted_mechanisms) was a verified
    no-op — nothing writes that attribute."""
    if budget_exhausted:
        return StopDecision(
            True, BUDGET,
            "the hard budget is spent — escalate, never accept")
    if state_seen_before:
        return StopDecision(
            True, CYCLE,
            "the loop returned to a state it already occupied "
            "— cycling cannot make progress")
    # RR26-11: materialized ONCE — every generator is truthy, so
    # an EMPTY generator bypassed this gate, then set(gen) read
    # set(), and the empty subset read EXHAUSTED (a false 'all
    # mechanisms attempted' for a seam with NOTHING invocable)
    eligible_set = set(eligible) if eligible is not None else set()
    if not eligible_set:
        return StopDecision(
            True, NO_ELIGIBLE,
            "nothing is invocable at this seam")
    # RR22-31: an unpopulated attempt history (initial state, an
    # audit journal entry not yet carrying it) is the EMPTY set —
    # set(None) crashed the whole stop evaluation with TypeError.
    attempted_set = set(attempted) if attempted is not None else set()
    if eligible_set <= attempted_set:
        return StopDecision(
            True, EXHAUSTED,
            "every eligible mechanism already ran for this "
            "state without an acceptance")
    if cegis_cap_reached:
        return StopDecision(
            True, CEGIS_CAP,
            "the retry budget is reached")
    return StopDecision(False)
