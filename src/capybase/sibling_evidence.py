"""M14-1 (S30-92): SIBLING-DERIVED TRANSFORMATION EVIDENCE — the
first slice: the DATA MODEL and the SOURCE-SIDE mining (the
repeated transformation sites one commit performs).

THE FOUR-WAY LAW (the registration): the transformation learned
is S0->S1 TRANSLATED INTO T0->T1 — the topic's before/after at a
site, the evolved target's before, and the SUCCESSFUL REPLAY'S
OBSERVED realization — never merely T0->T1 (which would infer
target-local incidental changes). This slice mines the S0/S1 side
(the repeated sites in ONE source edit); the T0/T1 correlation
over a clean replay is the registered next slice.

PROVENANCE (closed): AUTHORITATIVE_CLEAN — the only tier schema
induction may learn from (never a model guess laundered into
deterministic truth); the other tiers (VERIFIED_DETERMINISTIC,
MODEL_ASSISTED, UNKNOWN) arrive with their producers.

THE SUPPORT LADDER vs THE EXAMPLES (the registration's
independence law): mechanically duplicated callsites ARE valid
EXAMPLES (the evidence rows), but they are NOT INDEPENDENT
supports — the admission ladder's >=3 INDEPENDENT positives rule
is the CONSUMER's discipline (deduplicated by the transformation
identity, not the row count). The miner reports both counts.
AMBIGUITY MEANS ABSTENTION: below the repeat threshold, nothing.
"""

from __future__ import annotations

import difflib
from dataclasses import dataclass, field

#: the provenance tiers (closed; only the first exists yet)
AUTHORITATIVE_CLEAN = "AUTHORITATIVE_CLEAN"

#: the support-ladder thresholds (the registration's ladder)
LADDER_GENERALIZED = 3      # >= 3 INDEPENDENT positives
LADDER_EXACT_SHAPE = 2      # 2 -> narrower exact-shape only
LADDER_REUSE_ONLY = 1       # 1 -> ordinary reuse, never synthesis


@dataclass(frozen=True)
class SiteExample:
    """One repeated transformation site — the S0/S1 side of a
    four-way SiblingExample (the T0/T1 side arrives with the
    replay correlation)."""

    s0: str                    # the site's before-lines (joined)
    s1: str                    # the site's after-lines (joined)
    repeats: int = 0           # occurrences of THIS exact pair
    first_index: int = -1      # the first site's line index in S0
    ordinal: int = -1          # WHICH occurrence this row is (the
    #                         # correlation's disambiguator — a
    #                         # repeated pair is MANY sites, and
    #                         # the ordinal indexes the target's
    #                         # matches; -1 = unset: a multi-match
    #                         # lookup then reads AMBIGUOUS)


@dataclass
class SiblingSiteReport:
    """The mining outcome over one source edit."""

    path: str = ""
    provenance: str = AUTHORITATIVE_CLEAN
    sites: list = field(default_factory=list)   # SiteExample list
    ambiguous: bool = False        # nothing concluded — abstain
    note: str = ""
    distinct_pairs: int = 0        # the row count
    independent: int = 0           # the DISTINCT transformation
    #                              # identities (the ladder's
    #                              # denominator)


def mine_repeated_sites(path: str, before_text: str,
                        after_text: str,
                        min_repeats: int = LADDER_GENERALIZED
                        ) -> SiblingSiteReport:
    """Mine the REPEATED transformation sites from one source
    edit: the diff's exact (removed-lines, added-lines) pairs
    grouped by identity; a group occurring >= min_repeats is a
    site example (AMBIGUITY MEANS ABSTENTION below the
    threshold). Pure: difflib over the texts, no git, no repo.
    The v1 site granularity is the LINE BLOCK (contiguous
    removed/added runs); richer granularities arrive with the
    families (M14-2)."""
    report = SiblingSiteReport(path=path)
    before_lines = before_text.splitlines(keepends=True)
    after_lines = after_text.splitlines(keepends=True)
    if before_lines == after_lines:
        report.ambiguous = True
        report.note = "no change — nothing to mine"
        return report
    # the diff ops; a "replace" op is a removed-run + added-run
    pairs: dict = {}
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(
            None, before_lines, after_lines,
            autojunk=False).get_opcodes():
        if op not in ("replace", "delete", "insert"):
            continue
        removed = "".join(before_lines[i1:i2])
        added = "".join(after_lines[j1:j2])
        if not removed and not added:
            continue
        key = (removed, added)
        if key not in pairs:
            pairs[key] = {"count": 0, "first_index": i1}
        pairs[key]["count"] += 1
    if not pairs:
        report.ambiguous = True
        report.note = "no mined hunks"
        return report
    sites = [SiteExample(s0=k[0], s1=k[1],
                         repeats=v["count"],
                         first_index=v["first_index"])
             for k, v in pairs.items()
             if v["count"] >= min_repeats]
    report.distinct_pairs = len(pairs)
    # the INDEPENDENT count: the distinct transformation
    # IDENTITIES among the admitted sites (an exact-pair group is
    # ONE identity regardless of its repeat count — mechanically
    # duplicated callsites are one support, not N)
    report.independent = len(sites)
    if not sites:
        report.ambiguous = True
        report.note = (f"no pair reaches {min_repeats} repeats "
                       f"({report.distinct_pairs} distinct pairs "
                       f"examined) — ABSTENTION, never a guess")
        return report
    report.sites = sorted(sites, key=lambda s: -s.repeats)
    report.note = (f"{len(sites)} repeated site(s); the ladder's "
                   f"independent supports: {report.independent}")
    return report


#: the ladder's outcomes (closed)
TIER_GENERALIZED = "generalized_schema"
TIER_EXACT_SHAPE = "exact_shape_only"
TIER_REUSE_ONLY = "reuse_only"
TIER_ABSTAIN = "abstain"


def support_tier(independent: int) -> str:
    """The admission ladder over INDEPENDENT supports (never the
    row count): >=3 generalized schema | 2 exact-shape only |
    1 ordinary reuse | 0 nothing (abstention)."""
    if independent >= LADDER_GENERALIZED:
        return TIER_GENERALIZED
    if independent == LADDER_EXACT_SHAPE:
        return TIER_EXACT_SHAPE
    if independent == LADDER_REUSE_ONLY:
        return TIER_REUSE_ONLY
    return TIER_ABSTAIN


@dataclass(frozen=True)
class FourWayExample:
    """The completed four-way SiblingExample (the registration's
    law): the transformation learned is S0->S1 TRANSLATED INTO
    T0->T1 — T1 is the clean replay's OBSERVED realization at the
    site (which may ADAPT S1 when the evolved target demands it —
    the adaptation IS the evidence)."""

    s0: str
    s1: str
    t0: str                    # the site's text in the evolved target
    t1: str                    # the OBSERVED realization (may != S1)
    correspondence: tuple = ()  # the evidence labels
    provenance: str = AUTHORITATIVE_CLEAN


#: the correlation outcomes (closed)
CORRELATED = "correlated"
SITE_ABSENT = "site_absent"          # S0 not found in T0
SITE_AMBIGUOUS = "site_ambiguous"    # multiple S0 matches — abstain
NOT_REALIZED = "not_realized"        # the replay left the site unchanged


@dataclass
class CorrelationReport:
    """The T0/T1 correlation over one clean replay."""

    examples: list = field(default_factory=list)  # FourWayExample
    outcomes: dict = field(default_factory=dict)  # outcome -> count


def _line_positions(haystack: list, needle: list) -> list:
    n = len(needle)
    return [i for i in range(len(haystack) - n + 1)
            if haystack[i:i + n] == needle]


def correlate_site(site, t0_whole: str, t1_whole: str
                   ) -> "tuple[str, FourWayExample | None]":
    """Correlate ONE mined site against a clean replay: locate
    S0's lines in the evolved target (a UNIQUE contiguous match —
    multiple matches are AMBIGUITY, absent is absent), then read
    the replay's OBSERVED realization at that site from the
    T0->T1 diff's overlapping hunk. Returns (outcome, example);
    every non-correlated outcome is named, never a guess."""
    t0_lines = t0_whole.splitlines(keepends=True)
    t1_lines = t1_whole.splitlines(keepends=True)
    s0_lines = site.s0.splitlines(keepends=True)
    positions = _line_positions(t0_lines, s0_lines)
    if not positions:
        return SITE_ABSENT, None
    if site.ordinal >= 0:
        # the row's ORDINAL disambiguates the repeated pair (the
        # miner's premise is recurrence — a unique-text-match
        # locator alone would read every repeated site ambiguous)
        if site.ordinal >= len(positions):
            return SITE_ABSENT, None
        i = positions[site.ordinal]
    elif len(positions) > 1:
        return SITE_AMBIGUOUS, None     # unset ordinal, many matches
    else:
        i = positions[0]
    end = i + len(s0_lines)
    # the replay's hunks overlapping the site — MERGED (the
    # S30-93b review: a site spanning a matched line between two
    # changes has TWO overlapping ops; reading only the first
    # dropped the second realization — a partial T1)
    import difflib
    overlaps = [
        (i1, i2, j1, j2) for op, i1, i2, j1, j2 in
        difflib.SequenceMatcher(
            None, t0_lines, t1_lines, autojunk=False
        ).get_opcodes()
        if op != "equal" and i2 > i and i1 < end]
    if not overlaps:
        return NOT_REALIZED, None
    t0_lo = min(o[0] for o in overlaps)
    t0_hi = max(o[1] for o in overlaps)
    t1_lo = min(o[2] for o in overlaps)
    t1_hi = max(o[3] for o in overlaps)
    t0_site = "".join(t0_lines[t0_lo:t0_hi])
    t1_site = "".join(t1_lines[t1_lo:t1_hi])
    return CORRELATED, FourWayExample(
        s0=site.s0, s1=site.s1, t0=t0_site, t1=t1_site,
        correspondence=(
            f"S0==T0-block@{i} (unique contiguous match)",
            f"S1<->T1 via the replay hunks "
            f"(t0:{t0_lo}-{t0_hi}->t1:{t1_lo}-{t1_hi}, "
            f"{len(overlaps)} hunk(s) merged)"))


def correlate_sites(report, t0_whole: str, t1_whole: str
                    ) -> CorrelationReport:
    """Correlate every mined site of a report against ONE clean
    replay — the '14 callsites: 11 clean, 2 adapt, 1 conflicts'
    census shape (the absent/ambiguous/not-realized outcomes
    counted, never silently dropped)."""
    import dataclasses
    out = CorrelationReport()
    for site in report.sites:
        for ordinal in range(site.repeats):
            outcome, example = correlate_site(
                dataclasses.replace(site, ordinal=ordinal),
                t0_whole, t1_whole)
            out.outcomes[outcome] = (
                out.outcomes.get(outcome, 0) + 1)
            if example is not None:
                out.examples.append(example)
    return out
