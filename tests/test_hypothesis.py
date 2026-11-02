

def test_rr24_71_same_symbol_in_different_files_is_a_competition():
    """RR24-71 (fails pre-fix): object identity was the bare
    SYMBOL — 'helper' in io.cpp and 'helper' in net.cpp read as
    ONE object, two incompatible migration targets rode a single
    hypothesis (the prompt asked the model to synthesize the
    function in two subsystems; linker collisions), and design
    §17's structural contradiction never fired. Object identity is
    (file, symbol)."""
    from capybase.decisions import ComponentClaim, SourceAnchor
    from capybase.hypothesis import ClaimVerdict, HypothesisGraph, _contradicts

    def cv(obj_path, sym="helper"):
        return ClaimVerdict(ComponentClaim(
            SourceAnchor("old.cpp", "foo", 1), "MOVED_TO",
            SourceAnchor(obj_path, sym, 1)), "SUPPORTED")

    a, b = cv("io.cpp"), cv("net.cpp")
    assert _contradicts(a, b) is True          # different FILES
    g = HypothesisGraph()
    g.split_competing([a, b])
    assert len(g.hypotheses) == 2              # competing, split

    # controls: same file + same symbol is ONE object (no split);
    # same file + different symbol still splits (the old law)
    g2 = HypothesisGraph()
    g2.split_competing([cv("io.cpp"), cv("io.cpp")])
    assert len(g2.hypotheses) == 1
    g3 = HypothesisGraph()
    g3.split_competing([cv("io.cpp"), cv("io.cpp", "other")])
    assert len(g3.hypotheses) == 2
