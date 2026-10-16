"""M14-1 (S30-92): SIBLING-DERIVED TRANSFORMATION EVIDENCE — the
first slice: the S0/S1 site mining (one source edit's REPEATED
transformation sites, exact-pair grouped), the provenance tier,
and the support ladder over INDEPENDENT supports (never the row
count — mechanically duplicated callsites are one support)."""

from __future__ import annotations

from capybase.sibling_evidence import (
    AUTHORITATIVE_CLEAN,
    TIER_ABSTAIN,
    TIER_EXACT_SHAPE,
    TIER_GENERALIZED,
    TIER_REUSE_ONLY,
    mine_repeated_sites,
    support_tier,
)


# THE V1 GRANULARITY (honest scope): the IDENTICAL recurring
# pair — the same before-line(s) -> the same after-line(s) at
# multiple sites (an import, a boilerplate guard, an identical
# call). The VARYING-ARGUMENT transformation (old_call(x) ->
# old_call(y) -> old_call(z)) is STRUCTURAL family abstraction —
# M14-2's registered scope, never silently guessed here.
BEFORE = """\
def a():
    guard()
    return 1

def b():
    guard()
    return 2

def c():
    guard()
    return 3

def d():
    unrelated()
    return 4
"""

AFTER = """\
def a():
    guard(strict=True)
    return 1

def b():
    guard(strict=True)
    return 2

def c():
    guard(strict=True)
    return 3

def d():
    unrelated()
    return 4
"""


def test_the_repeated_site_is_mined():
    """The 3-recurrence IDENTICAL replacement is mined: the exact
    (guard() -> guard(strict=True)) pair, repeat count 3,
    provenance AUTHORITATIVE_CLEAN; the unrelated hunk does not
    conflate."""
    rep = mine_repeated_sites("m.py", BEFORE, AFTER)
    assert rep.ambiguous is False
    assert rep.provenance == AUTHORITATIVE_CLEAN
    assert len(rep.sites) == 1
    s = rep.sites[0]
    assert s.s0 == "    guard()\n"
    assert s.s1 == "    guard(strict=True)\n"
    assert s.repeats == 3
    assert rep.independent == 1      # ONE identity, 3 rows
    # the ladder: 1 independent support -> reuse only, NEVER
    # synthesis (the duplicated callsites do not multiply)
    assert support_tier(rep.independent) == TIER_REUSE_ONLY


def test_three_distinct_transforms_reach_the_generalized_rung():
    """Three DISTINCT identical-recurring transformations = 3
    independent supports -> the generalized rung (each of
    import_x/import_y/import_z recurs 3x identically)."""
    # unchanged anchors BETWEEN the sites so difflib emits three
    # separate hunks (adjacent changes merge into one)
    before = "".join(
        f"def f{i}():\n    lock_a()\n    mid1()\n    lock_b()\n"
        f"    mid2()\n    lock_c()\n"
        for i in range(3))
    after = "".join(
        f"def f{i}():\n    lock_a(t)\n    mid1()\n    lock_b(t)\n"
        f"    mid2()\n    lock_c(t)\n"
        for i in range(3))
    rep = mine_repeated_sites("m.py", before, after)
    assert len(rep.sites) == 3
    assert rep.independent == 3
    assert support_tier(rep.independent) == TIER_GENERALIZED


def test_below_the_threshold_abstains():
    """AMBIGUITY MEANS ABSTENTION: a pair recurring twice (or
    distinct singles) yields NO site and the named note — never a
    guessed schema."""
    before = "p(1)\nq(1)\np(2)\n"
    after = "P(1)\nQ(1)\nP(2)\n"
    rep = mine_repeated_sites("m.py", before, after)
    assert rep.ambiguous is True
    assert rep.sites == []
    assert "ABSTENTION" in rep.note
    # and the no-change shape
    rep2 = mine_repeated_sites("m.py", before, before)
    assert rep2.ambiguous is True


def test_the_ladder_rungs():
    assert support_tier(0) == TIER_ABSTAIN
    assert support_tier(1) == TIER_REUSE_ONLY
    assert support_tier(2) == TIER_EXACT_SHAPE
    assert support_tier(3) == TIER_GENERALIZED
    assert support_tier(7) == TIER_GENERALIZED


# --- M14-1 slice 2: the T0/T1 correlation ---

from capybase.sibling_evidence import (
    CORRELATED,
    NOT_REALIZED,
    SITE_ABSENT,
    SITE_AMBIGUOUS,
    correlate_site,
    correlate_sites,
)


def _site(s0, s1, repeats=1, ordinal=0):
    from capybase.sibling_evidence import SiteExample
    return SiteExample(s0=s0, s1=s1, repeats=repeats,
                       ordinal=ordinal)


T0 = """\
import old

def a():
    guard()
    return 1

def b():
    guard()
    return 2

def c():
    guard()
    return 3
"""

T1_CLEAN = T0.replace("    guard()\n", "    guard(strict=True)\n")


def test_the_clean_correlation_completes_the_four_way():
    """The four-way completes: S0 located UNIQUELY at every site
    (the report's repeats each correlated), T1 = the OBSERVED
    realization, the correspondence labels carrying the evidence
    (the unique contiguous match; the replay hunk)."""
    site = _site("    guard()\n", "    guard(strict=True)\n",
                 repeats=3)
    outcome, ex = correlate_site(site, T0, T1_CLEAN)
    assert outcome == CORRELATED
    assert ex is not None
    assert ex.t0 == "    guard()\n"
    assert ex.t1 == "    guard(strict=True)\n"
    assert ex.provenance == AUTHORITATIVE_CLEAN
    assert any("unique contiguous match" in c
               for c in ex.correspondence)
    assert any("replay hunk" in c for c in ex.correspondence)
    # the census over the whole report
    rep = correlate_sites(
        type("R", (), {"sites": [site]})(), T0, T1_CLEAN)
    assert rep.outcomes == {CORRELATED: 3}
    assert len(rep.examples) == 3


def test_the_adapted_realization_is_the_evidence():
    """THE FOUR-WAY'S VALUE: the evolved target may ADAPT the
    realization — T1 != S1 at the site (the '2 adapt' of the
    census) — and the OBSERVED adaptation is recorded verbatim,
    never normalized to S1."""
    t1_adapted = T0.replace(
        "    guard()\n",
        "    guard(strict=True, mode=EVOLVED)\n", 1)
    site = _site("    guard()\n", "    guard(strict=True)\n")
    outcome, ex = correlate_site(site, T0, t1_adapted)
    assert outcome == CORRELATED
    assert ex.t1 == "    guard(strict=True, mode=EVOLVED)\n"
    assert ex.t1 != ex.s1            # the adaptation preserved


def test_absent_ambiguous_and_unrealized_are_named():
    """Every non-correlated outcome is NAMED: S0 absent from the
    evolved target; S0 matching twice (AMBIGUITY MEANS
    ABSTENTION); the replay leaving the site unchanged (no
    realization)."""
    site = _site("    special()\n", "    special(x)\n")
    # absent
    outcome, ex = correlate_site(site, T0, T1_CLEAN)
    assert (outcome, ex) == (SITE_ABSENT, None)
    # ambiguous: a BARE site (ordinal unset) against a
    # multi-match target — AMBIGUITY MEANS ABSTENTION
    t0_twice = T0.replace("    guard()\n", "    special()\n")
    t1_twice = t0_twice.replace("    special()\n",
                                "    special(x)\n", 1)
    bare = _site("    special()\n", "    special(x)\n",
                 ordinal=-1)
    outcome2, ex2 = correlate_site(bare, t0_twice, t1_twice)
    assert (outcome2, ex2) == (SITE_AMBIGUOUS, None)
    # not realized: the replay did not touch the site
    t1_untouched = T0.replace("    return 1\n",
                              "    return 100\n", 1)
    site_guard = _site("    guard()\n", "    guard(strict=True)\n")
    outcome3, ex3 = correlate_site(site_guard, T0, t1_untouched)
    assert (outcome3, ex3) == (NOT_REALIZED, None)
    # the census counts every outcome — nothing silently dropped
    rep = correlate_sites(
        type("R", (), {"sites": [site, site_guard]})(),
        T0, t1_untouched)
    assert rep.outcomes == {SITE_ABSENT: 1, NOT_REALIZED: 1}


def test_a_site_spanning_two_hunks_extracts_the_full_realization():
    """THE S30-93b REVIEW FIX: a site [a, b, c] whose replay
    changes a AND c (b matched between) spans TWO ops — reading
    only the first dropped c's realization (a partial T1). The
    ops are MERGED: the full observed site, both realizations,
    and the correspondence names the merge."""
    from capybase.sibling_evidence import SiteExample
    site = SiteExample(s0="    a()\n    b()\n    c()\n",
                       s1="    A()\n    b()\n    C()\n", ordinal=0)
    t0 = "    x()\n    a()\n    b()\n    c()\n    y()\n"
    t1 = "    x()\n    A2()\n    b()\n    C2()\n    y()\n"
    outcome, ex = correlate_site(site, t0, t1)
    assert outcome == CORRELATED
    assert ex.t0 == "    a()\n    b()\n    c()\n"
    assert ex.t1 == "    A2()\n    b()\n    C2()\n"   # BOTH
    assert any("2 hunk(s) merged" in c
               for c in ex.correspondence)
