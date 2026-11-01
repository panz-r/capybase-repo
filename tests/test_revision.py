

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
