"""M15-3(a): the compositional EvolutionHypothesis — graph pins.

An EvolutionHypothesis is a COMPOSITION of independently-verdicted
claims combined deterministically; contradictions split the graph into
COMPETING hypotheses; precedence is a deterministic ladder with no
confidence numbers anywhere. All offline (no network, no repo).
"""

from __future__ import annotations

import pytest

from capybase.decisions import (
    VERDICT_CONTRADICTED,
    VERDICT_INSUFFICIENT_EVIDENCE,
    VERDICT_SUPPORTED,
)
from capybase.hypothesis import (
    DECISION_UNAVAILABLE,
    DETERMINISTIC,
    STATUS_CONFIRMED,
    STATUS_PARTIAL,
    STATUS_REFUTED,
    STATUS_UNRESOLVED,
    ClaimVerdict,
    EvolutionHypothesis,
    HypothesisGraph,
    claim_from_strings,
)


def _cv(subject_symbol: str, predicate: str, obj_symbol: str, verdict: str,
        source: str = DETERMINISTIC, evidence: dict | None = None,
        path: str = "src/a.cpp") -> ClaimVerdict:
    return ClaimVerdict(
        claim=claim_from_strings(path, subject_symbol, predicate,
                                 "src/b.cpp", obj_symbol),
        verdict=verdict, source=source, evidence=evidence or {},
    )


# --- composition + derived status ----------------------------------------

def test_composition_of_independent_verdicts():
    h = EvolutionHypothesis([
        _cv("Foo::bar", "MOVED_TO", "Baz::bar", VERDICT_SUPPORTED),
        _cv("Foo::bar", "RECEIVER_CHANGED", "Qux", VERDICT_SUPPORTED),
        _cv("Foo::bar", "ARGUMENT_ADDED", "size_t", VERDICT_SUPPORTED),
    ])
    assert h.status == STATUS_CONFIRMED and h.n_supported == 3
    assert h.unresolved == []


def test_partial_hypothesis_lists_explicit_unresolveds():
    h = EvolutionHypothesis([
        _cv("Foo::bar", "MOVED_TO", "Baz::bar", VERDICT_SUPPORTED),
        _cv("Foo::bar", "ARGUMENT_ADDED", "size_t",
            VERDICT_INSUFFICIENT_EVIDENCE, source=DECISION_UNAVAILABLE),
    ])
    assert h.status == STATUS_PARTIAL
    assert [c.claim.predicate for c in h.unresolved] == ["ARGUMENT_ADDED"]
    assert h.unresolved[0].source == DECISION_UNAVAILABLE


def test_one_refuted_claim_refutes_the_composition_not_the_others():
    cvs = [
        _cv("Foo::bar", "MOVED_TO", "Baz::bar", VERDICT_SUPPORTED),
        _cv("Foo::bar", "RENAMED_TO", "NotThis", VERDICT_CONTRADICTED,
            evidence={"old_symbol_still_present": "src/a.cpp:41"}),
    ]
    h = EvolutionHypothesis(cvs)
    assert h.status == STATUS_REFUTED and h.n_refuted == 1
    # the sibling's verdict survives independently (retention law)
    assert h.claims[0].verdict == VERDICT_SUPPORTED
    assert h.claims[1].evidence["old_symbol_still_present"] == "src/a.cpp:41"


def test_empty_and_all_unresolved():
    assert EvolutionHypothesis([]).status == STATUS_UNRESOLVED
    assert EvolutionHypothesis(
        [_cv("s", "DELETED", "s", VERDICT_INSUFFICIENT_EVIDENCE)]
    ).status == STATUS_UNRESOLVED


def test_verdict_outside_vocabulary_is_refused():
    with pytest.raises(ValueError, match="vocabulary"):
        _cv("s", "MOVED_TO", "o", "PROBABLY")


def test_dedup_by_identity_first_verdict_wins():
    a = _cv("Foo::bar", "MOVED_TO", "Baz::bar", VERDICT_SUPPORTED)
    b = _cv("Foo::bar", "MOVED_TO", "Baz::bar", VERDICT_INSUFFICIENT_EVIDENCE)
    h = EvolutionHypothesis([a, b])
    assert len(h.claims) == 1 and h.claims[0].verdict == VERDICT_SUPPORTED


# --- competing-hypotheses split -------------------------------------------

def test_renamed_to_two_objects_splits_competing():
    claims = [
        _cv("Foo::bar", "MOVED_TO", "Baz::bar", VERDICT_SUPPORTED),
        _cv("Foo::bar", "MOVED_TO", "Wrapper::bar", VERDICT_SUPPORTED),
        _cv("Other::m", "DELETED", "Other::m", VERDICT_SUPPORTED),
    ]
    g = HypothesisGraph()
    g.split_competing(claims)
    labels = sorted(h.label for h in g.hypotheses)
    # RR24-71: competing labels carry the file-qualified object
    # (path:symbol) — same-symbol-different-file competitions
    # label distinctly instead of colliding.
    assert labels == ["base", "competing:Foo::bar:src/b.cpp:Baz::bar",
                      "competing:Foo::bar:src/b.cpp:Wrapper::bar"]
    by_label = {h.label: h for h in g.hypotheses}
    # base carries ONLY the non-competing claim
    assert [c.claim.subject.symbol for c in by_label["base"].claims] == [
        "Other::m"]
    # each competing hypothesis is internally consistent (CONFIRMED)
    assert by_label["competing:Foo::bar:src/b.cpp:Baz::bar"].status == STATUS_CONFIRMED
    assert by_label["competing:Foo::bar:src/b.cpp:Wrapper::bar"].status == (
        STATUS_CONFIRMED)


def test_deleted_vs_moved_splits_deletion_from_migration():
    claims = [
        _cv("Foo::bar", "DELETED", "Foo::bar", VERDICT_SUPPORTED),
        _cv("Foo::bar", "MOVED_TO", "Baz::bar", VERDICT_SUPPORTED),
        _cv("Foo::bar", "ARGUMENT_ADDED", "size_t", VERDICT_SUPPORTED),
    ]
    g = HypothesisGraph()
    g.split_competing(claims)
    labels = sorted(h.label for h in g.hypotheses)
    assert labels == ["base", "competing:Foo::bar:DELETED",
                      "competing:Foo::bar:migration"]
    by_label = {h.label: h for h in g.hypotheses}
    # the ARGUMENT_ADDED claim is compatible with either side -> base
    assert [c.claim.predicate for c in by_label["base"].claims] == [
        "ARGUMENT_ADDED"]


def test_refuted_claims_are_not_hypothesis_content():
    claims = [
        _cv("Foo::bar", "MOVED_TO", "Baz::bar", VERDICT_SUPPORTED),
        _cv("Foo::bar", "RENAMED_TO", "Wrong", VERDICT_CONTRADICTED),
    ]
    g = HypothesisGraph()
    g.split_competing(claims)
    base = next(h for h in g.hypotheses if h.label == "base")
    # the dead claim must not poison the base composition's status
    assert base.status == STATUS_CONFIRMED
    assert all(c.verdict != VERDICT_CONTRADICTED for h in g.hypotheses
               for c in h.claims)


def test_same_object_same_key_does_not_split():
    claims = [
        _cv("Foo::bar", "MOVED_TO", "Baz::bar", VERDICT_SUPPORTED),
        _cv("Foo::bar", "MOVED_TO", "Baz::bar", VERDICT_SUPPORTED),
    ]
    g = HypothesisGraph()
    g.split_competing(claims)
    assert len(g.hypotheses) == 1  # deduped inside the single hypothesis


# --- deterministic precedence ----------------------------------------------

def test_best_follows_the_deterministic_ladder():
    confirmed = EvolutionHypothesis(
        [_cv("a", "MOVED_TO", "x", VERDICT_SUPPORTED)], label="c")
    partial = EvolutionHypothesis([
        _cv("b", "MOVED_TO", "x", VERDICT_SUPPORTED),
        _cv("b", "ARGUMENT_ADDED", "t", VERDICT_INSUFFICIENT_EVIDENCE),
    ], label="p")
    unresolved = EvolutionHypothesis(
        [_cv("c", "DELETED", "c", VERDICT_INSUFFICIENT_EVIDENCE)],
        label="u")
    refuted = EvolutionHypothesis(
        [_cv("d", "MOVED_TO", "x", VERDICT_CONTRADICTED)], label="r")
    for order in ([refuted, unresolved, partial, confirmed],
                  [unresolved, refuted, confirmed, partial],
                  [partial, confirmed, refuted, unresolved]):
        g = HypothesisGraph(order)
        assert g.best().label == "c"   # CONFIRMED always wins
    g2 = HypothesisGraph([refuted, unresolved, partial])
    assert g2.best().label == "p"      # PARTIAL > UNRESOLVED > REFUTED
    g3 = HypothesisGraph([refuted, unresolved])
    assert g3.best().label == "u"
    assert HypothesisGraph().best() is None


def test_ties_break_deterministically_never_by_confidence():
    bigger = EvolutionHypothesis([
        _cv("a", "MOVED_TO", "x", VERDICT_SUPPORTED),
        _cv("a", "RECEIVER_CHANGED", "r", VERDICT_SUPPORTED),
    ], label="two-supported")
    smaller = EvolutionHypothesis(
        [_cv("a", "MOVED_TO", "x", VERDICT_SUPPORTED)], label="one-supported")
    assert HypothesisGraph([smaller, bigger]).best().label == "two-supported"
    # same support count -> fewer unresolved wins
    clean = EvolutionHypothesis(
        [_cv("a", "MOVED_TO", "x", VERDICT_SUPPORTED)], label="clean")
    with_unres = EvolutionHypothesis([
        _cv("a", "MOVED_TO", "x", VERDICT_SUPPORTED),
        _cv("a", "ARGUMENT_ADDED", "t", VERDICT_INSUFFICIENT_EVIDENCE),
    ], label="with-unresolved")
    assert HypothesisGraph([with_unres, clean]).best().label == "clean"


def test_describe_renders_the_composition():
    h = EvolutionHypothesis([
        _cv("Foo::bar", "MOVED_TO", "Baz::bar", VERDICT_SUPPORTED),
        _cv("Foo::bar", "ARGUMENT_ADDED", "size_t",
            VERDICT_INSUFFICIENT_EVIDENCE),
    ])
    d = h.describe()
    assert d.startswith("[PARTIAL]")
    assert "MOVED_TO(Foo::bar -> Baz::bar)=SUPPORTED" in d
    assert "ARGUMENT_ADDED(Foo::bar -> size_t)=INSUFFICIENT_EVIDENCE" in d


def test_claim_from_strings_validates_predicate():
    with pytest.raises(ValueError, match="vocabulary"):
        claim_from_strings("a.cpp", "s", "TELEPORTED_TO", "b.cpp", "o")


def test_declaration_definition_twins_compose_not_collapse():
    """Same evolved symbol declared in a header and defined in a source
    file: TWO claims (corroborating twins), never a silent dedup drop."""
    from capybase.hypothesis import claim_from_strings as _cfs
    from capybase.decisions import ComponentClaim, SourceAnchor
    twins = [
        ClaimVerdict(claim=ComponentClaim(
            subject=SourceAnchor(repo_path="src/a.cpp", symbol="Foo::bar"),
            predicate="MOVED_TO",
            obj=SourceAnchor(repo_path="src/new.h", symbol="Baz::bar")),
            verdict=VERDICT_SUPPORTED),
        ClaimVerdict(claim=ComponentClaim(
            subject=SourceAnchor(repo_path="src/a.cpp", symbol="Foo::bar"),
            predicate="MOVED_TO",
            obj=SourceAnchor(repo_path="src/new.cpp", symbol="Baz::bar")),
            verdict=VERDICT_SUPPORTED),
    ]
    h = EvolutionHypothesis(twins)
    assert len(h.claims) == 2 and h.status == STATUS_CONFIRMED


# --- RR-F-09: symbol-scoped precedence -----------------------------------


def test_rr_f09_best_for_scopes_to_the_symbol():
    """RR-F-09: the investigator's graph is SHARED across units; the
    global best() hands a unit whatever OTHER unit's story outranks its
    own symbol's. best_for(symbol) picks among that symbol's hypotheses
    only — None when the symbol has none (no cross-symbol invention)."""
    foo_h = EvolutionHypothesis(
        [_cv("Foo", "MOVED_TO", "Foo2", VERDICT_SUPPORTED),
         _cv("Foo", "ARGUMENT_ADDED", "size_t", VERDICT_SUPPORTED)],
        label="correspondence:Foo")
    bar_h = EvolutionHypothesis(
        [_cv("Bar", "MOVED_TO", "Bar2", VERDICT_SUPPORTED)],
        label="correspondence:Bar")
    g = HypothesisGraph([foo_h, bar_h])
    assert g.best() is foo_h            # the global pick is unchanged
    assert g.best_for("Bar") is bar_h   # Bar's own story, not Foo's
    assert g.best_for("Foo") is foo_h
    assert g.best_for("Baz") is None    # no cross-symbol invention
    assert g.best_for("Foo2") is foo_h  # the OBJECT symbol counts too
    assert g.best_for(None) is foo_h    # None = the global pick


def test_rr19_48_competing_branches_carry_their_own_resolution():
    """RR19-48 REJECTED — the branch is the ALTERNATIVE, not the whole
    theory: the docstring's composition semantics ('Everything
    non-competing joins the SHARED base hypothesis') and its consumer
    (synthesize derives operations PER CLAIM — no rule reads a sibling
    claim's facts as context) make the isolated branch correct: a
    competing hypothesis is the theory OF THE CONTRADICTION's one
    resolution, and synthesize_from_graph scopes per-symbol (RR-F-09).
    The blueprint's base+cvs duplication would inflate every branch
    into a full-repo theory — every base claim's operations inside
    every branch's strategy — and duplicate each base claim N+1 times
    through the graph (statuses, dedup, ranking all downstream). The
    report's signature-context scenario names a consumer that does not
    exist. This witness freezes the isolation side explicitly (the
    base side is already pinned above)."""
    claims = [
        _cv("Foo::bar", "MOVED_TO", "Baz::bar", VERDICT_SUPPORTED),
        _cv("Foo::bar", "MOVED_TO", "Wrap::bar", VERDICT_SUPPORTED),
        _cv("Other::m", "DELETED", "Other::m", VERDICT_SUPPORTED),
    ]
    g = HypothesisGraph()
    g.split_competing(claims)
    by_label = {h.label: h for h in g.hypotheses}
    baz = by_label["competing:Foo::bar:src/b.cpp:Baz::bar"]
    wrap = by_label["competing:Foo::bar:src/b.cpp:Wrap::bar"]
    # each branch carries EXACTLY its own resolution — no base cargo
    assert [c.claim.obj.symbol for c in baz.claims] == ["Baz::bar"]
    assert [c.claim.obj.symbol for c in wrap.claims] == ["Wrap::bar"]
    assert "Other::m" not in [
        c.claim.subject.symbol for c in baz.claims + wrap.claims]
