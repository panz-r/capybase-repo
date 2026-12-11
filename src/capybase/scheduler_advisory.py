"""M14-4 (S30-102): THE SCHEDULER'S ADVISORY SEAT — the
CONSUMPTION half of the metadata registration (S30-89's forecast;
S30-101's sibling tier): the registered metadata becomes the
scheduler's own DISCIPLINES, as a PURE advisory — never a
correctness authority.

THE LAWS (each inherited from its producer and restated here as
the consumer's side of the contract):
- NEVER A CORRECTNESS AUTHORITY: the advisory gates nothing,
  ranks nothing, waives nothing — the comparator's tie set and
  the acceptance funnel stay the only correctness authorities.
  The advisory's disciplines are BUDGET and PREPARATION only:
  reserve OPTIONAL future budget, prefetch (warm caches),
  front-load analysis.
- THE EARNED-LOW LAW COMPOSES: only an EARNED LOW forecast reads
  as no-reserve; MEDIUM and HIGH (demonstrable future
  involvement) reserve optional budget — and so does UNKNOWN,
  because lack of evidence is never silently LOW (over-reserving
  the OPTIONAL budget is the conservative direction; the CURRENT
  resolution's budget is never reduced by this seat).
- STRUCTURALLY EMPTY BEATS THE FUTURE DISCIPLINES: remaining == 0
  needs no FUTURE preparation (nothing remains that could
  conflict — no reserve, no prefetch, whatever the forecast
  label); the FRONT-LOAD is PRESENT-TENSE (it concerns the
  current repair's sibling material) and is set independently
  of remaining — though no seat acts on it yet: it is journaled
  only; a missing forecast reads UNKNOWN (the honest
  default, never a guess).
- THE FRONT-LOAD READS THE TIER: the sibling tier's
  exact-shape/generalized rungs mark DENSE repair material (the
  S30-100b corrected fuel picture) — front-loading the analysis
  is justified exactly there; the abstain/reuse rungs do not.
- PURE: no budget is spent, no repository touched, no state
  mutated — the advisory is derived, journaled, and consumed at
  the seats that actually act: the reserve and the prefetch flag
  have their consuming seats; the FRONT-LOAD does not yet (it is
  journaled only — its acting seat has not landed).
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from capybase.forecast import HIGH, LOW, MEDIUM, UNKNOWN
from capybase.sibling_evidence import (
    TIER_EXACT_SHAPE,
    TIER_GENERALIZED,
)

#: the budget-reservation vocabulary (closed)
RESERVE_NONE = "none"
RESERVE_OPTIONAL = "optional_reserve"

#: the front-load vocabulary (closed)
FRONT_LOAD_NONE = "none"
FRONT_LOAD_SIBLINGS = "front_load_sibling_analysis"


@dataclass(frozen=True)
class SchedulerAdvisory:
    """One recovery position's preparation disciplines."""

    budget_reservation: str = RESERVE_NONE
    prefetch_remaining: bool = False
    front_load: str = FRONT_LOAD_NONE
    forecast_label: str = UNKNOWN
    sibling_tier: str = ""
    remaining: int = 0
    note: str = ""


def scheduler_advisory(forecast_label: str, sibling_tier: str,
                       remaining: int) -> SchedulerAdvisory:
    """The decision table (closed, documented — every cell pinned):
    the optional-budget reservation over the forecast label and
    the remaining count; the prefetch flag with it; the
    front-load over the sibling tier. Labels outside the closed
    vocabularies read as their conservative defaults (UNKNOWN
    reserve; no front-load) — loudly documented, never a crash
    and never a silent LOW."""
    # RR26-04: the label NORMALIZES before the closed-vocabulary
    # check — a lowercase 'medium' or a padded ' LOW ' fell to
    # UNKNOWN and triggered the conservative optional reserve and
    # prefetch instead of the intended path
    norm_label = str(forecast_label or "").strip().upper()
    label = norm_label if norm_label in (
        LOW, MEDIUM, HIGH, UNKNOWN) else UNKNOWN
    # RR18-62's sibling guard, RR18-63: `remaining` arrives from
    # loosely-typed recovery payloads (metadata.get('remaining') on
    # an uncalculated count) — None/untypeable crashed the <=
    # comparison straight through the 'never a crash' contract.
    # Normalize to 0 (the structural empty; the caller who cares
    # computes the real count).
    if not isinstance(remaining, (int, float)) \
            or isinstance(remaining, bool) or remaining is None \
            or not math.isfinite(remaining):
        # RR26-04: NaN joins the guard — every IEEE-754 comparison
        # against it reads False, so 'nan <= 0' skipped the
        # structural empty and the advisory reserved optional
        # budget + prefetch for an UNDEFINED workload
        remaining = 0
    remaining = int(remaining)   # RR26-04: floats coerce (3.5 -> 3)
    tier = sibling_tier or ""
    reserve = RESERVE_NONE
    prefetch = False
    note = ""
    if remaining <= 0:
        # the STRUCTURAL empty beats the FUTURE disciplines:
        # nothing remains that could conflict — no reserve, no
        # prefetch, whatever the label (the FRONT-LOAD below is
        # present-tense and independent of remaining)
        note = "nothing remains — the structural empty"
    elif label != LOW:
        # the earned-LOW law composing: LOW alone earns no
        # reserve; MEDIUM/HIGH demonstrably involve the future;
        # UNKNOWN is the conservative reserve (never silently LOW)
        reserve = RESERVE_OPTIONAL
        prefetch = True
        note = (f"forecast {label} with {remaining} remaining — "
                "optional reserve, caches warmable")
    front = FRONT_LOAD_NONE
    if tier in (TIER_EXACT_SHAPE, TIER_GENERALIZED):
        # the dense repair material (the corrected fuel picture):
        # front-loading the sibling analysis is justified exactly
        # at the evidence-backed rungs
        front = FRONT_LOAD_SIBLINGS
    return SchedulerAdvisory(
        budget_reservation=reserve, prefetch_remaining=prefetch,
        front_load=front, forecast_label=label, sibling_tier=tier,
        remaining=max(0, remaining), note=note)
