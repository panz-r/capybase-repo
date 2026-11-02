

def test_rr16_19_dotted_qualifiers_and_trailing_boundaries():
    """RR16-19: bare = split('::')[-1] never stripped DOT qualifiers —
    a Python/Go/TS signal naming the bare segment ('name 'User' is not
    defined') never matched the claim's app.models.User, so contradicted
    claims in dotted languages degraded to unattributed failures and
    re-proposed the identical broken replacement forever. And the
    boundary checks saw only a PRECEDING ':' — a bare 'bar' matched
    inside 'bar::Baz' (a longer, different symbol). Both qualifier
    families strip now; TRAILING continuations ('bar::Baz', 'bar.Baz')
    refuse; a LEADING qualifier (app.models.User for symbol User) is
    the same symbol qualified and still names it (the design's own
    'qualified names match by their bare segment')."""
    from capybase.revision import _signal_names as names

    # the report's victims
    assert names("NameError: name 'User' is not defined",
                 "app.models.User") is True
    assert names("error in bar::Baz here", "bar") is False
    # dotted trailing continuation
    assert names("error in bar.Baz here", "bar") is False
    # dotted leading qualifier = qualified occurrence of the same symbol
    assert names("in app.models.User fail", "User") is True
    assert names("pkg.Function missing", "Function") is True
    # controls: ::-qualified and plain shapes unchanged
    assert names("unresolved: foo::bar", "foo::bar") is True
    assert names("error about bar here", "bar") is True
    assert names("plain foo failure", "foo") is True
    assert names("foobar gone", "foo") is False


def test_rr16_19_claim_identities_dedupe():
    """RR16-19 leg 3: claims_for_strategy appended cv.identity once per
    matching ENTRY — a claim referenced by both supporting_evidence and
    unresolveds (or by repeated entries) appeared twice in
    successor_reentry, re-applying the same mutation. Order-preserving
    dedupe (the harness fixtures from test_revision_counterexample)."""
    import importlib
    import sys
    sys.path.insert(0, "tests")
    rc = importlib.import_module("test_revision_counterexample")
    from capybase.revision import claims_for_strategy

    cv = rc._cv("MOVED_TO")
    g = rc._graph(cv)
    strategy = rc._strategy_for(g)
    # the post-revision overlap shape: unresolveds carry the same
    # triple as supporting_evidence (the module's own docstring: 'after
    # a revision the weakened claims live in unresolveds')
    strategy.unresolveds = list(strategy.supporting_evidence)
    idents = claims_for_strategy(strategy, g)
    assert idents == [cv.identity]        # ONE entry, not one per ref


def test_rr21_30_leading_qualified_occurrences_name_the_bare_symbol():
    """RR21-30 DISPOSITIONED PINNED-DESIGN (no behavior change; the
    blueprint REJECTED): the report reads the bare-leg qualifier
    guard's comment as if it governed UNQUALIFIED symbols too — but
    the leading-qualified occurrence naming the bare symbol is the
    DELIBERATE doctrine, pinned by RR16-19 ('a LEADING qualifier
    (app.models.User for symbol User) is the same symbol qualified
    and still names it — the design's own qualified names match by
    their bare segment'; probed pre-blueprint: both families behave
    identically). The report's guard extension breaks RR16-19's
    pinned cases (app.models.User -> User, pkg.Function ->
    Function), and family symmetry means 'Wrap::bar -> bar' True is
    the same doctrine leg for the ':' family — frozen here, the leg
    RR16-19's pin left implicit. A refutation-happy resolver is a
    design trade the owner already made: miss a refutation and the
    search re-proposes; the boundary laws that remain (trailing
    continuations, cross-symbol bare legs) keep the false-match
    classes RR16-19 targeted."""
    from capybase.revision import _signal_names as names
    # the ':' family's leading-qualified occurrence names the bare
    # symbol (the dot family's pinned leg, made explicit here)
    assert names("error: Wrap::bar(int) not found", "bar") is True
    assert names("error: Wrap::bar failed", "Baz::bar") is False
    # the pinned dot-family legs (must keep passing)
    assert names("in app.models.User fail", "User") is True
    assert names("pkg.Function missing", "Function") is True
    # the boundary laws that DO hold for unqualified symbols
    assert names("error about bar here", "bar") is True
    assert names("foobar gone", "foo") is False
    assert names("error in bar::Baz here", "bar") is False


def test_rr24_46_shared_claims_revise_exactly_once():
    """RR24-46 (fails pre-fix): hypotheses SHARE claim verdict
    objects — the same identity revisited through a second
    hypothesis re-mutated the already-CONTRADICTED verdict (a
    false CONTRADICTED -> CONTRADICTED change record),
    double-queued the successor re-entry, and double-froze
    unimplicated claims."""
    from capybase.decisions import ComponentClaim, SourceAnchor
    from capybase.hypothesis import (ClaimVerdict, EvolutionHypothesis,
                                     HypothesisGraph)
    from capybase.revision import revise, Counterexample

    sub = SourceAnchor("a.py", "s1", 1)
    obj = SourceAnchor("b.py", "o1", 1)
    cv = ClaimVerdict(ComponentClaim(sub, "renamed_to", obj), "SUPPORTED")
    graph = HypothesisGraph([EvolutionHypothesis([cv]),
                             EvolutionHypothesis([cv])])
    cx = Counterexample(attempt_no=1, strategy_kind="rename",
                        failure_signals=["error: cannot find o1"],
                        implicated_identities=[cv.identity])
    res = revise(graph, cx)
    assert len(res.changes) == 1
    assert res.changes[0]["before"] == "SUPPORTED"  # no false transition
    assert len(res.successor_reentry) == 1

    # the frozen leg: a shared UNIMPLICATED claim freezes once
    cv2 = ClaimVerdict(
        ComponentClaim(SourceAnchor("c.py", "s2", 1), "aliases",
                       SourceAnchor("d.py", "o2", 1)), "SUPPORTED")
    graph2 = HypothesisGraph([EvolutionHypothesis([cv2]),
                              EvolutionHypothesis([cv2])])
    cx2 = Counterexample(attempt_no=1, strategy_kind="rename",
                         failure_signals=["x"],
                         implicated_identities=["other"])
    res2 = revise(graph2, cx2)
    assert res2.frozen == [("c.py", "s2", "aliases", "d.py", "o2")]

    # distinct implicated claims across hypotheses still each revise
    c1 = ClaimVerdict(ComponentClaim(SourceAnchor("a.py", "s1", 1),
                                     "renamed_to", obj), "SUPPORTED")
    c2 = ClaimVerdict(ComponentClaim(SourceAnchor("e.py", "s3", 1),
                                     "renamed_to", obj), "SUPPORTED")
    graph3 = HypothesisGraph([EvolutionHypothesis([c1]),
                              EvolutionHypothesis([c2])])
    cx3 = Counterexample(attempt_no=1, strategy_kind="rename",
                         failure_signals=["error: cannot find o1"],
                         implicated_identities=[c1.identity, c2.identity])
    res3 = revise(graph3, cx3)
    assert len(res3.changes) == 2
    assert len(res3.successor_reentry) == 2
