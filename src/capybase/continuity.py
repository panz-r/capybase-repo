"""M13-7 (S30-58): THE DOWNSTREAM-CONTINUITY PREFERENCE — renamed
from "obligation" because that word carries correctness semantics;
this is a RANKING PREFERENCE feeding the comparator's
downstream_preserved rung, never a gate.

THE LAW: do not GRATUITOUSLY destroy the structural continuity
needed to replay a demonstrably dependent later change — FUTURE
REPLAYABILITY IS THE EVIDENCE, exact historical names are not
sacred. Both directions hold: a candidate renaming foo->bar loses
NOTHING when the dependent change still replays cleanly (names are
not the criterion), and a candidate keeping every historical name
gains NOTHING when the dependent change CONFLICTS under it
(replayability outranks name survival). Name/region survival
without replay evidence is the WEAK FALLBACK, recorded as such.

The assessment covers the map's SENSITIVE regions only — regions
with no demonstrable later dependency are not this preference's
business — but regions whose SENSITIVITY itself is UNKNOWN (an
extraction-UNKNOWN later commit could have touched them) land in
`unknown` with their reason: the gap is visible, never a silent
omission. Per region: a replay CONFLICT on one of its touchers
reads BROKEN (conservative attribution: the conflict evidence does
not localize to paths, so the touched region takes the blame);
ALL touchers covered by clean/satisfied dry runs reads PRESERVED
(replay proven — names irrelevant); static survival reads PRESERVED
with the weak note; anything else reads UNKNOWN (a rename with no
mapping evidence is NOT broken — it might map fine; we just cannot
say). The rung value (comparator feed) is the preserved count, or
None when nothing at all is decidable (the rung abstains; the
comparator's fail-closed unknown rule then applies).
"""

from __future__ import annotations

from dataclasses import dataclass, field

from capybase.lookahead import (
    ALREADY_SATISFIED,
    CLEAN,
    CONFLICT,
)
from capybase.series_plan import SENSITIVE
from capybase.series_plan import UNKNOWN as _SENSITIVITY_UNKNOWN


@dataclass
class ContinuityAssessment:
    """One candidate's downstream-continuity, region by region."""

    preserved: list[str] = field(default_factory=list)
    broken: list[str] = field(default_factory=list)
    unknown: list[str] = field(default_factory=list)
    notes: dict = field(default_factory=dict)  # region -> why

    def rung_value(self):
        """The comparator feed: NET continuity (preserved minus
        broken), or None when nothing is decidable (all unknown) —
        the rung abstains.

        RR19-06: the preserved count alone made a candidate
        preserving 5-and-breaking-10 score IDENTICALLY to one
        preserving 5-and-breaking-0 — the comparator blind to
        downstream destruction until an arbitrary tie-break
        decided. The net penalizes each broken region; a
        known-broken-only candidate (0 preserved, N broken) reads
        a negative known value — still a KNOWN (it outranks the
        abstaining unknown by the comparator's own rule), never a
        fabricated zero."""
        if not self.preserved and not self.broken:
            return None
        return len(self.preserved) - len(self.broken)


def downstream_continuity(dmap=None, lookahead=None,
                          survived: "dict | None" = None
                          ) -> ContinuityAssessment:
    """Assess downstream continuity for ONE candidate: `dmap` is the
    DownstreamMap at the position (static evidence), `lookahead` the
    dry-run evidence taken UNDER THIS CANDIDATE's tree, `survived`
    optional static region-survival evidence (region key -> bool,
    e.g. from lineage proofs). Replayability evidence always
    outranks survival evidence; a conflict always outranks both."""
    a = ContinuityAssessment()
    if dmap is None:
        return a
    # RR25-31: materialized ONCE — two passes over a generator
    # lookahead exhausted it at clean_shas and conflict_shas read
    # EMPTY, so every conflicting toucher fell through to the weak
    # survival fallback and read PRESERVED (the exact inversion of
    # 'a conflict always outranks both')
    materialized = list(lookahead or [])
    clean_shas = {
        e.commit for e in materialized
        if e.commit   # an unattributed "" sha matches nothing
        and e.classification in (CLEAN, ALREADY_SATISFIED)}
    conflict_shas = {
        e.commit for e in materialized
        if e.commit and e.classification == CONFLICT}
    # RR25-31: duplicate region entries inflated preserved/broken
    # and with them the rung value — regions dedupe, first-wins
    for region in dict.fromkeys(dmap.regions):
        sensitivity = dmap.sensitivity(region)
        if sensitivity == _SENSITIVITY_UNKNOWN:
            # an extraction-UNKNOWN later commit could have touched
            # this region — continuity is undecidable, and the gap
            # must be VISIBLE (never a silent omission from the
            # assessment)
            a.unknown.append(region)
            a.notes[region] = (
                "region sensitivity UNKNOWN (extraction gap) — "
                "continuity undecidable")
            continue
        if sensitivity != SENSITIVE:
            continue   # no demonstrable dependency — not this
                       # preference's business
        touchers = {t.later_sha
                    for t in dmap.touches.get(region, [])
                    if t.later_sha}   # "" touches nothing
        if touchers & conflict_shas:
            a.broken.append(region)
            a.notes[region] = (
                "replay conflict on a toucher (conservative "
                "attribution)")
            continue
        if touchers and touchers <= clean_shas:
            a.preserved.append(region)
            a.notes[region] = (
                "replay proven clean — names irrelevant")
            continue
        if survived is not None and survived.get(region) is True:
            a.preserved.append(region)
            a.notes[region] = "static survival (weak fallback)"
            continue
        a.unknown.append(region)
        a.notes[region] = (
            "no decidable continuity evidence (a rename without "
            "mapping evidence is not broken — it might map fine)")
    return a
