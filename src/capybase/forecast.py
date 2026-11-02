"""M13-6 (S30-57): FUTURE-CONFLICT FORECASTING — LOW / MEDIUM /
HIGH / UNKNOWN metadata for the scheduler (reserve OPTIONAL future
budget, front-load analysis, warm caches), governed by three laws:

LACK OF EVIDENCE IS NEVER SILENTLY LOW. LOW is EARNED only by
positive evidence: a dry-run lookahead whose every simulated commit
classified CLEAN or ALREADY_SATISFIED (bounded by M13-5's horizon
of two commits), or STRUCTURALLY by an empty remaining series
(nothing remains that could conflict). The static layer alone can
never earn LOW: NO_KNOWN_DOWNSTREAM is absence of evidence BY THE
MAP'S OWN LAW (it never claims safety), so a quiet map reads
UNKNOWN, and any extraction gap (a later UNKNOWN commit, an UNKNOWN
accumulation, an AMBIGUOUS or exhausted lookahead) reads UNKNOWN
with the reason recorded. A clean lookahead does NOT override a map
that still shows unknown extraction BEHIND the horizon — deeper
commits can hide a conflicting touch. Nor does it override a
DEMONSTRABLE touch from beyond the horizon: a touch is positive
evidence of future involvement the dry run never covered, so that
reads MEDIUM, not LOW (within-horizon touchers ARE covered — proven
clean by the dry run). And the vocabulary is CHECKED, never fallen
through: a lookahead classification outside the known closed set
(a future M13-5 addition) reads UNKNOWN loudly, never LOW by
accident of fall-through.

FORECASTING METADATA, NEVER A CORRECTIONNESS CLASSIFICATION: every
forecast carries kind="forecast_metadata" — it must never gate
acceptance, rank candidates, or waive/reduce any required current
or final validation (the comparator's tie set and the acceptance
funnel are the only correctness authorities).

NEVER STARVES THE CURRENT RESOLUTION: the forecast function is
PURE — it spends no budget and touches no repository; reserving
optional future budget is the scheduler's discipline at adoption,
structurally separate from the current resolution's own budget.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from capybase.lookahead import (
    ALREADY_SATISFIED,
    AMBIGUOUS,
    BUDGET_EXHAUSTED,
    CLEAN,
    CONFLICT,
)
from capybase.series_plan import SENSITIVE as _SENSITIVE
from capybase.series_plan import UNKNOWN as _EXTRACTION_UNKNOWN

#: the forecast vocabulary (closed)
LOW = "LOW"          # earned: dry-run clean, or structurally nothing remains
MEDIUM = "MEDIUM"    # static: later commits demonstrably touch obligations
HIGH = "HIGH"        # dry-run: a conflict is proven for the next commit
UNKNOWN = "UNKNOWN"  # never silently LOW — the evidence cannot say


@dataclass
class FutureConflictForecast:
    """One replay position's future-conflict forecast — metadata
    only (kind is fixed; a forecast must never be consumed as a
    correctness verdict)."""

    label: str                              # LOW | MEDIUM | HIGH | UNKNOWN
    basis: str            # STRUCTURAL | LOOKAHEAD | STATIC | NONE
    kind: str = "forecast_metadata"
    sensitive_regions: int = 0
    unknown_reasons: list[str] = field(default_factory=list)
    horizon: str = ""    # for LOOKAHEAD LOW: the evidence's bound


def forecast_future_conflicts(dmap=None, lookahead=None,
                              remaining: "int | None" = None
                              ) -> FutureConflictForecast:
    """Forecast future conflicts at the current replay position.

    dmap: the DownstreamMap at the position (static evidence);
    lookahead: the LookaheadEvidence list from simulate_two (dry-run
    evidence, at most two commits); remaining: the count of commits
    after the position (0 makes LOW structural — nothing remains
    that could conflict).
    """
    # STRUCTURAL: the only LOW the static world can earn — but a map
    # still showing extraction gaps contradicts "nothing remaining",
    # and LOW on contradiction is optimistic (fail closed)
    if remaining == 0:
        if dmap is not None and (
                dmap.unknown_later
                or dmap.accumulation == _EXTRACTION_UNKNOWN):
            return FutureConflictForecast(
                label=UNKNOWN, basis="STATIC",
                unknown_reasons=[
                    "contradictory inputs: nothing remaining, but the "
                    "map still shows extraction gaps"])
        return FutureConflictForecast(
            label=LOW, basis="STRUCTURAL",
            unknown_reasons=[])

    if lookahead:
        labels = [e.classification for e in lookahead]
        if any(c == CONFLICT for c in labels):
            return FutureConflictForecast(label=HIGH, basis="LOOKAHEAD")
        ambiguous = [c for c in labels
                     if c in (AMBIGUOUS, BUDGET_EXHAUSTED)]
        if ambiguous:
            return FutureConflictForecast(
                label=UNKNOWN, basis="LOOKAHEAD",
                unknown_reasons=[
                    f"lookahead classification {c}" for c in ambiguous])
        # FAIL CLOSED on the closed vocabulary: anything outside the
        # known set must NEVER fall through to LOW — a future
        # classification added to M13-5 reads UNKNOWN here, loudly
        clean_like = (CLEAN, ALREADY_SATISFIED)
        unrecognized = [c for c in labels if c not in clean_like]
        if unrecognized:
            return FutureConflictForecast(
                label=UNKNOWN, basis="LOOKAHEAD",
                unknown_reasons=[
                    f"unrecognized lookahead classification {c!r}"
                    for c in unrecognized])
        # every simulated commit CLEAN or ALREADY_SATISFIED: LOW is
        # earned — but a map still showing unknown extraction BEHIND
        # the horizon downgrades (deeper commits can hide a touch)
        if dmap is not None and (
                dmap.unknown_later
                or dmap.accumulation == _EXTRACTION_UNKNOWN):
            return FutureConflictForecast(
                label=UNKNOWN, basis="LOOKAHEAD",
                horizon=f"{len(labels)} commit(s), M13-5 bound",
                unknown_reasons=[
                    "extraction gaps behind the lookahead horizon"])
        # ...and a demonstrable touch from BEYOND the horizon is not
        # LOW either: the dry run never covered that toucher, and a
        # touch is positive evidence of future involvement (MEDIUM —
        # plausible, unproven). Within-horizon touchers ARE covered:
        # proven clean by the dry run.
        if dmap is not None:
            horizon = {e.commit for e in lookahead if e.commit}
            beyond = [
                r for r in dmap.regions
                if dmap.sensitivity(r) == _SENSITIVE
                and any(t.later_sha not in horizon
                        for t in dmap.touches.get(r, []))]
            if beyond:
                return FutureConflictForecast(
                    label=MEDIUM, basis="LOOKAHEAD",
                    sensitive_regions=len(beyond),
                    horizon=f"{len(labels)} commit(s), M13-5 bound",
                    unknown_reasons=[
                        # RR17-33: the test is existential (ANY touch
                        # beyond the horizon) — a region touched both
                        # within AND beyond still counts (the beyond
                        # touch is unproven), so the message must not
                        # say "only", which would read as the dry run
                        # never having exercised the region.
                        "sensitive regions touched at or beyond the "
                        "lookahead horizon"])
        return FutureConflictForecast(
            label=LOW, basis="LOOKAHEAD",
            horizon=f"{len(labels)} commit(s), M13-5 bound")

    if dmap is None:
        return FutureConflictForecast(
            label=UNKNOWN, basis="NONE",
            unknown_reasons=["no evidence at all"])

    # STATIC ONLY: this layer cannot earn LOW (NO_KNOWN_DOWNSTREAM
    # never claims safety) — sensitive regions are MEDIUM (conflict
    # plausible, unproven either way), everything else UNKNOWN
    if dmap.unknown_later or dmap.accumulation == _EXTRACTION_UNKNOWN:
        return FutureConflictForecast(
            label=UNKNOWN, basis="STATIC",
            unknown_reasons=[
                *(f"extraction-UNKNOWN later commit {s}"
                  for s in dmap.unknown_later),
                *([] if dmap.accumulation != _EXTRACTION_UNKNOWN
                  else ["UNKNOWN accumulation (obligation set is a "
                        "lower bound)"])])
    sensitive = [r for r in dmap.regions
                 if dmap.sensitivity(r) == _SENSITIVE]
    if sensitive:
        return FutureConflictForecast(
            label=MEDIUM, basis="STATIC",
            sensitive_regions=len(sensitive))
    return FutureConflictForecast(
        label=UNKNOWN, basis="STATIC",
        unknown_reasons=[
            "static quietness is not low risk — the map's "
            "NO_KNOWN_DOWNSTREAM never claims safety"])
