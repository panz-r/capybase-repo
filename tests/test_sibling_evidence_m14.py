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


# --- M14-2 slice 1: the argument-carrying call-site family ---

from capybase.sibling_evidence import mine_call_families


V_BEFORE = """\
def a():
    old_call(x)
    return 1

def b():
    old_call(y)
    return 2

def c():
    old_call(z)
    return 3

def d():
    unrelated()
    return 4
"""

V_AFTER = """\
def a():
    new_call(x, cfg)
    return 1

def b():
    new_call(y, cfg)
    return 2

def c():
    new_call(z, cfg)
    return 3

def d():
    unrelated()
    return 4
"""


def test_the_varying_argument_family_is_one_family():
    """THE V1-DEFERRED SHAPE, NOW MINED: old_call(x/y/z) ->
    new_call(x/y/z, cfg) is ONE family with three sites (not
    three unrelated pairs); the TEMPLATE carries the hole; the
    INDEPENDENT count is the distinct argument sets (the ladder's
    denominator)."""
    fams = mine_call_families("m.py", V_BEFORE, V_AFTER)
    assert len(fams) == 1
    f = fams[0]
    assert f.callee_before == "old_call"
    assert f.callee_after == "new_call"
    assert f.args_transform.startswith("append:cfg")
    assert f.template_s0 == "old_call(«args»)"
    assert f.template_s1 == "new_call(«args», cfg)"
    assert len(f.sites) == 3
    assert {s.arguments for s in f.sites} == {"x", "y", "z"}
    assert f.independent == 3
    # the support ladder over the independent arguments
    assert support_tier(f.independent) == TIER_GENERALIZED


def test_the_prepend_transform_and_the_bounded_vocabulary():
    """The prepend transform (cfg, args); a transform outside the
    v1 vocabulary (both args rewritten) ABSTAINS — never a
    guess."""
    before = "".join(f"def f{i}():\n    obj.m(a{i})\n"
                     for i in range(3))
    after = "".join(f"def f{i}():\n    obj.m(ctx, a{i})\n"
                    for i in range(3))
    fams = mine_call_families("m.py", before, after)
    assert len(fams) == 1
    assert fams[0].args_transform.startswith("prepend:ctx")
    assert fams[0].template_s1 == "obj.m(ctx, «args»)"
    # out-of-vocabulary: both sides' args rewritten differently
    before2 = "".join(f"def g{i}():\n    h(u{i})\n"
                      for i in range(3))
    after2 = "".join(f"def g{i}():\n    k(v{i}, w{i})\n"
                     for i in range(3))
    assert mine_call_families("m.py", before2, after2) == []


def test_control_flow_and_multi_line_shapes_are_not_families():
    """if/while lines are NOT calls (the parser's guard); a
    multi-line rewrite is out of the v1 single-line shape — both
    abstain rather than guess."""
    before = "".join(f"def f{i}():\n    if c{i}:\n        x{i}()\n"
                     for i in range(3))
    after = "".join(f"def f{i}():\n    if d{i}:\n        x{i}()\n"
                    for i in range(3))
    assert mine_call_families("m.py", before, after) == []
    # a two-line rewrite at each site — not single-for-single
    before2 = "".join(f"def g{i}():\n    a({i})\n    tail{i}()\n"
                      for i in range(3))
    after2 = "".join(f"def g{i}():\n    b({i}, q)\n"
                     for i in range(3))
    assert mine_call_families("m.py", before2, after2) == []


def test_the_rename_family_and_the_duplication_law():
    """THE UNPINNED COMPOSITION (the S30-95b review): callee
    evolution with IDENTICAL arguments — the rename family
    old(x/y/z) -> new(x/y/z); and the mechanical-duplication law
    holds for families too: the SAME hole at 3 sites is ONE
    independent support (the ladder's denominator, never the row
    count)."""
    before = "".join(f"def f{i}():\n    old(a{i})\n    tail{i}()\n"
                     for i in range(3))
    after = "".join(f"def f{i}():\n    new(a{i})\n    tail{i}()\n"
                    for i in range(3))
    fams = mine_call_families("m.py", before, after)
    assert len(fams) == 1
    f = fams[0]
    assert (f.callee_before, f.callee_after) == ("old", "new")
    assert f.args_transform == "identical"
    assert f.template_s0 == "old(«args»)"
    assert f.template_s1 == "new(«args»)"
    # the duplication law: 3 sites, ONE distinct argument set
    b2 = "".join(f"def g{i}():\n    old(x)\n    tail{i}()\n"
                 for i in range(3))
    a2 = "".join(f"def g{i}():\n    new(x, cfg)\n    tail{i}()\n"
                 for i in range(3))
    f2 = mine_call_families("m.py", b2, a2)[0]
    assert (len(f2.sites), f2.independent) == (3, 1)
    assert support_tier(f2.independent) == TIER_REUSE_ONLY


def test_the_constant_tail_may_be_several_arguments():
    """THE DOC-VS-CODE FINDING pinned (the S30-95b review): the
    appended tail is a CONSTANT argument list — one argument or
    several, the hole preserved verbatim (the code's shape, the
    honest one); the from-empty shape guard() -> guard(cfg)
    ABSTAINS — that is the identical-pair shape slice 1 owns."""
    before = "".join(f"def f{i}():\n    old(a{i})\n    tail{i}()\n"
                     for i in range(3))
    after = "".join(
        f"def f{i}():\n    new(a{i}, cfg, opt)\n    tail{i}()\n"
        for i in range(3))
    fams = mine_call_families("m.py", before, after)
    assert len(fams) == 1
    assert fams[0].args_transform == "append:cfg, opt"
    assert fams[0].template_s1 == "new(«args», cfg, opt)"
    # from-empty: slice 1's territory, never a family here
    b2 = "".join(f"def g{i}():\n    guard()\n    tail{i}()\n"
                 for i in range(3))
    a2 = "".join(f"def g{i}():\n    guard(cfg)\n    tail{i}()\n"
                 for i in range(3))
    assert mine_call_families("m.py", b2, a2) == []


def test_statement_keywords_and_multi_expression_lines_abstain():
    """THE TWO MISATTRIBUTION SHAPES refused (the S30-95b review):
    assert/del/raise/yield/await are CALL-SHAPED statements — a
    family keyed on them would misattribute (probe-confirmed:
    assert(x/y/z) -> assert(x/y/z, msg) formed a family); and a
    line carrying more than one expression — a second statement
    f(x); log(t), a chained call obj.set(x).validate(t) — parses
    with the structure inside the args, so the edit lands in the
    LAST call while the regex attributes the line to the FIRST:
    both ABSTAIN, never a misattributed family."""
    # a statement keyword: probe-confirmed to group without the
    # guard
    before = "".join(
        f"def f{i}():\n    assert(c{i}, m)\n    tail{i}()\n"
        for i in range(3))
    after = "".join(
        f"def f{i}():\n    assert(c{i}, m, w)\n    tail{i}()\n"
        for i in range(3))
    assert mine_call_families("m.py", before, after) == []
    # the SECOND statement edited — textually groupable (args
    # 'x); log(t{i)' -> 'x); log(t{i}, cfg)'), attribution would
    # land on the FIRST callee: refused
    b2 = "".join(
        f"def g{i}():\n    f(x); log(t{i})\n    tail{i}()\n"
        for i in range(3))
    a2 = "".join(
        f"def g{i}():\n    f(x); log(t{i}, cfg)\n    tail{i}()\n"
        for i in range(3))
    assert mine_call_families("m.py", b2, a2) == []
    # a chained call — same refusal
    b3 = "".join(
        f"def h{i}():\n    obj.set(x).validate(t{i})\n"
        f"    tail{i}()\n" for i in range(3))
    a3 = "".join(
        f"def h{i}():\n    obj.set(x).validate(t{i}, cfg)\n"
        f"    tail{i}()\n" for i in range(3))
    assert mine_call_families("m.py", b3, a3) == []
    # the boundary is precise, not over-broad: a CHAINED ARGUMENT
    # f(g(x).attr) is ONE expression (the `)` is matched inside
    # the args) — still a family
    b4 = "".join(
        f"def k{i}():\n    old(g(x{i}).attr)\n    tail{i}()\n"
        for i in range(3))
    a4 = "".join(
        f"def k{i}():\n    new(g(x{i}).attr, cfg)\n"
        f"    tail{i}()\n" for i in range(3))
    fams4 = mine_call_families("m.py", b4, a4)
    assert len(fams4) == 1
    assert fams4[0].independent == 3


# --- M14-2 slice 3 (S30-104): the multi-line call family ---

from capybase.sibling_evidence import (
    _call_blocks,
    mine_multiline_call_families,
)


def _ml_block(callee, arg, extra=""):
    e = f"        {extra},\n" if extra else ""
    return f"    {callee}(\n        {arg},\n{e}    )\n"


def _ml_file(args, callee, extra=""):
    return "".join(
        f"fn f{i}() {{\n" + _ml_block(callee, a, extra) + "}\n\n"
        for i, a in enumerate(args))


def test_the_multiline_sweep_is_one_family():
    """THE RUST-ISH SHAPE (the three-venue fact's fuel venue):
    multi-line calls with trailing commas, the sweep
    old_call(a/b/c) -> new_call(a/b/c, cfg) as ONE family with
    THREE independent holes — mined through the STRUCTURAL blocks
    (the whole block never appears as one diff op: difflib emits
    a head-line replace plus an arg-line insert with an EQUAL
    interior — the S30-104 in-round find; the depth-0 state
    machine finds the blocks, the ops only anchor)."""
    before = _ml_file("abc", "old_call")
    after = _ml_file("abc", "new_call", "cfg")
    fams = mine_multiline_call_families("m.rs", before, after)
    assert len(fams) == 1
    f = fams[0]
    assert (f.callee_before, f.callee_after) == ("old_call",
                                                "new_call")
    assert f.args_transform == "append:cfg"
    assert f.template_s0 == "old_call(«args»)"
    assert f.template_s1 == "new_call(«args», cfg)"
    assert len(f.sites) == 3
    assert sorted(s.arguments for s in f.sites) == ["a", "b", "c"]
    assert f.independent == 3
    # the structural block finder: the three multi-line blocks
    lines = before.splitlines(keepends=True)
    assert _call_blocks(lines) == [(1, 3), (7, 9), (13, 15)]


def test_the_multiline_abstentions():
    """The closed item vocabulary's refusals (the extended
    three-venue fact: 3167 of 4330 real same-callee multi-line
    pairs REWRITE the hole — out of vocabulary BY LAW, a
    rewritten hole has no constant transform to learn): the
    rewritten item, the reorder, growth at both ends, and the
    from-empty boundary all abstain."""
    # the rewritten hole (Some(10) -> None — the corpus's real
    # shape) refuses
    before = _ml_file(["Pagination {\n    size: Some(10)"] * 3,
                      "extract")
    after = _ml_file(["Pagination {\n    size: None"] * 3,
                     "extract")
    assert mine_multiline_call_families("m.rs", before, after) == []
    # the REORDER refuses (both varying items preserved but
    # swapped — no constant transform; NB: new_call(cfg, x)
    # alone is a legal PREPEND, so the reorder needs TWO
    # varying items)
    b = "".join(
        f"fn r{i}() {{\n    old_call(\n        a{i},\n"
        f"        b{i},\n    )\n}}\n\n" for i in range(3))
    a = "".join(
        f"fn r{i}() {{\n    new_call(\n        b{i},\n"
        f"        a{i},\n    )\n}}\n\n" for i in range(3))
    assert mine_multiline_call_families("m.rs", b, a) == []
    # from-empty abstains (v1's law at the multi-line shape)
    b2 = "".join(
        f"fn g{i}() {{\n    old_call(\n    )\n}}\n\n"
        for i in range(3))
    a2 = "".join(
        f"fn g{i}() {{\n    new_call(\n        cfg,\n    )\n}}\n\n"
        for i in range(3))
    assert mine_multiline_call_families("m.rs", b2, a2) == []
    # single-line call shapes are NOT multi-line families
    b3 = _ml_file("abc", "old_call")
    a3 = _ml_file("abc", "new_call", "cfg")
    assert mine_multiline_call_families("m.rs", b3, a3)  # control
    single_b = "".join(f"def h{i}():\n    old(x{i})\n"
                       for i in range(3))
    single_a = "".join(f"def h{i}():\n    new(x{i}, cfg)\n"
                       for i in range(3))
    assert mine_multiline_call_families(
        "m.py", single_b, single_a) == []   # v1's own shape


def test_nested_interiors_ride_the_depth():
    """A nested call inside the arguments (its commas at depth>0)
    never splits an item: old(x.map(f), y) -> new(x.map(f), y,
    cfg) is the TWO-item append family, the hole preserved
    verbatim."""
    before = "".join(
        f"fn k{i}() {{\n    old_call(\n        xs.map(f{i}),\n"
        f"        {i},\n    )\n}}\n\n" for i in range(3))
    after = "".join(
        f"fn k{i}() {{\n    new_call(\n        xs.map(f{i}),\n"
        f"        {i},\n        cfg,\n    )\n}}\n\n" for i in range(3))
    fams = mine_multiline_call_families("m.rs", before, after)
    assert len(fams) == 1
    f = fams[0]
    assert f.args_transform == "append:cfg"
    assert f.independent == 3
    assert "xs.map(f0)," in f.sites[0].arguments or \
        "xs.map" in f.sites[0].arguments


def test_the_pure_insert_shape_anchors():
    """THE S30-104b FIND, PINNED: an INSERT op has NO before lines
    (i1 == i2) — the pure-insert shape (a SAME-CALLEE multi-line
    append: only an argument line added, the head and closing
    lines EQUAL — a legal in-vocabulary family) anchored nothing
    and was silently missed (probe-confirmed: 0 families). The
    empty range now probes the NEIGHBORING line; and a TOP-LEVEL
    insertion between blocks still pairs nothing (the inserted
    line lies in no after-block — no false pairing)."""
    before = "".join(
        f"fn f{i}() {{\n    old_call(\n        {a},\n    )\n}}\n\n"
        for i, a in enumerate("abc"))
    after = "".join(
        f"fn f{i}() {{\n    old_call(\n        {a},\n        cfg,"
        f"\n    )\n}}\n\n" for i, a in enumerate("abc"))
    fams = mine_multiline_call_families("m.rs", before, after)
    assert len(fams) == 1
    f = fams[0]
    assert f.callee_before == f.callee_after == "old_call"
    assert f.args_transform == "append:cfg"
    assert len(f.sites) == 3
    assert f.independent == 3
    # the guard: a top-level line inserted BETWEEN blocks pairs
    # nothing (the inserted line lies in no after-block)
    after2 = "".join(
        f"// note {i}\nfn f{i}() {{\n    old_call(\n        {a},"
        f"\n    )\n}}\n\n" for i, a in enumerate("abc"))
    assert mine_multiline_call_families(
        "m.rs", before, after2) == []


def test_rr17_62_the_census_runs_one_diff_not_one_per_ordinal():
    """RR17-62 (fails pre-fix): correlate_sites re-ran the
    whole-file SequenceMatcher for EVERY site occurrence (sites x
    repeats identical quadratic diffs — the module's own docstring
    warns 'a giant file grinds for minutes'). The opcodes are
    loop-invariant over one clean replay pair: computed once,
    threaded to every correlate_site call; a direct correlate_site
    caller still computes its own."""
    import capybase.sibling_evidence as se
    from dataclasses import replace as _replace

    calls = {"n": 0}
    real_sm = se.difflib.SequenceMatcher

    class CountingMatcher:
        def __init__(self, *a, **k):
            calls["n"] += 1
            self._m = real_sm(*a, **k)

        def get_opcodes(self):
            return self._m.get_opcodes()

    se.difflib = type(se.difflib) if False else se.difflib
    import difflib as _dl
    real_module = se.difflib

    class _Proxy:
        SequenceMatcher = CountingMatcher
        # pass through anything else
        def __getattr__(self, name):
            return getattr(real_module, name)

    se.difflib = _Proxy()
    try:
        # 3 sites, repeats 2/3/1 -> 6 occurrences
        t0 = "def a():\n    return 1\n\ndef b():\n    return 2\n"
        t1 = t0.replace("return 1", "return 11").replace(
            "return 2", "return 22")
        sites = [
            se.SiteExample(s0="def a():\n    return 1\n", s1="",
                           repeats=2, ordinal=-1),
            se.SiteExample(s0="def b():\n    return 2\n", s1="",
                           repeats=3, ordinal=-1),
            se.SiteExample(s0="def a():\n    return 1\n", s1="",
                           repeats=1, ordinal=-1),
        ]
        class _R:
            def __init__(self, site_list):
                self.sites = site_list
        out = se.correlate_sites(_R(sites), t0, t1)
        assert calls["n"] == 1          # pre-fix: one per occurrence
        assert sum(out.outcomes.values()) == 6
    finally:
        se.difflib = real_module


def test_rr17_63_string_parens_never_move_call_depth():
    """RR17-63 (fails pre-fix): the call-block depth walk counted
    parens on RAW lines — a literal '(' inside a string (a log
    message, a regex) opened a phantom depth that never closed,
    swallowing EVERY later multi-line call block into one
    unfinished block (zero families mined, no journaled reason),
    and a literal ')' closed a block early. The depth now runs on
    the string-masked lines (raw text for matching/slicing);
    _one_expression and split_args carry the same law (a comma
    inside a literal never splits)."""
    from capybase.sibling_evidence import (_call_blocks,
                                           _one_expression,
                                           split_args)
    poisoned = (
        'warn("(retrying", n)\n'
        'old_api(\n'
        '    a,\n'
        '    b,\n'
        ')\n'
        'other(\n'
        '    x,\n'
        ')\n').splitlines(keepends=True)
    assert _call_blocks(poisoned) == [(1, 4), (5, 7)]  # pre: []
    # a literal ')' no longer closes early
    early = ('f(\n    x,\n    g(")"),\n)\n'
             'h(\n    y,\n)\n').splitlines(keepends=True)
    assert _call_blocks(early) == [(0, 3), (4, 6)]
    # the arg-level laws ride
    assert _one_expression('"(", x') is True
    assert split_args('x, "a,b", y') == ['x', ' "a,b"', ' y']


def test_rr19_31_padded_call_styles_join_the_plain_families():
    """RR19-31 (fails pre-fix): the append/prepend probes matched the
    literal 'a0 + \", \"' — inner-padded call styles ('foo( arg )' ->
    'foo( arg, extra )', C/JS houses) attach the comma to the arg, so
    every padded site returned None and a style-consistent file could
    never reach min_repeats (probe pre-fix: (' token ', ' token, ctx ')
    -> None). The comma now matches on the stripped args; the extracted
    tail is stripped so padded and plain sites of one file join the
    SAME family. The no-guess laws hold: an empty hole stays out of
    vocabulary, a rewritten hole still abstains, a whitespace-only
    reformat is the identical transform."""
    from capybase.sibling_evidence import _args_transform as t
    # the victim shapes, both directions
    assert t(" token ", " token, ctx ") == ("append", "ctx")
    assert t(" token ", " ctx, token ") == ("prepend", "ctx")
    # padded and plain sites produce the SAME family key
    assert t("token", "token, ctx") == t(" token ", " token, ctx ")
    # multi-token tails unchanged (the pinned 'cfg, opt' class)
    assert t("run", "run, cfg, opt") == ("append", "cfg, opt")
    assert t(" token ", " token, cfg, opt ") == ("append", "cfg, opt")
    # a whitespace-only reformat is identical, not a transform
    assert t(" token ", "token") == ("identical", "")
    # the no-guess laws: empty hole and rewritten hole abstain
    assert t("", "cfg") is None
    assert t("token, a", "tok, a") is None


def _report_with_sites(sites):
    from capybase.sibling_evidence import SiblingSiteReport
    return SiblingSiteReport(path="x", sites=tuple(sites))


def test_rr22_22_occurrence_count_drift_declines():
    """RR22-22 (fails pre-fix — the false credit): the ordinal
    indexed TEXTUAL occurrences, so when the target deleted an
    earlier occurrence every later ordinal silently shifted onto a
    DIFFERENT site's edit (ordinal 1 credited with ordinal 2's
    change — a manufactured FourWayExample), and the last ordinal
    fell off as site_absent. correlate_sites now threads the SOURCE
    text (the production caller has it: the benchmark's case.base);
    a target count diverging from the source count PROVES the
    mapping shifted, and the honest outcome is the named
    SITE_DRIFT decline — never the blueprint's proportional-ratio
    interpolation, which would manufacture the same false example
    smoothly. Direct correlate_site callers without the source text
    keep the historical behavior."""
    from capybase.sibling_evidence import (
        SITE_DRIFT, correlate_site, correlate_sites,
    )
    s0 = ("def a():\n    upd('latency')\n\n"
          "def b():\n    upd('latency')\n\n"
          "def c():\n    upd('latency')\n")
    # the target DELETED the first occurrence (function a rewrote)
    t0 = ("def a():\n    other()\n\n"
          "def b():\n    upd('latency')\n\n"
          "def c():\n    upd('latency')\n")
    # the replay edited the LAST occurrence
    t1 = t0.replace("def c():\n    upd('latency')",
                    "def c():\n    upd('latency_ms')")
    report = _report_with_sites([
        _site("    upd('latency')\n", "    upd('latency_ms')\n",
              repeats=2, ordinal=0),
    ])
    # with the source text threaded: count 3 vs target 2 -> drift
    corr = correlate_sites(report, t0, t1, s0_whole=s0)
    assert corr.outcomes == {SITE_DRIFT: 2}
    assert corr.examples == []
    # without the source text: the historical behavior (control)
    corr_hist = correlate_sites(report, t0, t1)
    assert SITE_DRIFT not in corr_hist.outcomes
    # and the direct call carries the same guard when given the count
    site = _site("    upd('latency')\n", "    upd('latency_ms')\n",
                 repeats=2, ordinal=1)
    assert correlate_site(site, t0, t1, _s0_count=3) == \
        (SITE_DRIFT, None)
    # equal counts proceed (control: no deletion)
    corr_ok = correlate_sites(report, t0.replace(
        "def a():\n    other()", "def a():\n    upd('latency')"),
        t1.replace("def a():\n    other()",
                   "def a():\n    upd('latency')"), s0_whole=s0)
    assert SITE_DRIFT not in corr_ok.outcomes
