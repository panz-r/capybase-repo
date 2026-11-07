"""M15-6/7: counterexample -> HYPOTHESIS-GRAPH revision, and the
GENUINELY REVISED strategy. All offline.

The two M15-7 acceptance fixtures:
- PARTIAL REPAIR: the hypothesis survives (a supported correspondence
  is frozen), the evidence gap is isolated as a missing fact, and the
  revised strategy investigates ONLY the gap.
- WRONG HYPOTHESIS: the failure names the migrated-to symbol — the
  correspondence is REFUTED, the subject re-enters successor search
  with negative feedback, and the revised strategy drops its ops and
  refuses the dead correspondence.
Both must be MATERIALLY revised — different kind/ops/unresolveds —
never a reworded prompt.
"""

from __future__ import annotations

from capybase.hypothesis import (
    DETERMINISTIC,
    STATUS_REFUTED,
    STATUS_UNRESOLVED,
    VERDICT_CONTRADICTED,
    VERDICT_INSUFFICIENT_EVIDENCE,
    VERDICT_SUPPORTED,
    ClaimVerdict,
    EvolutionHypothesis,
    HypothesisGraph,
    claim_from_strings,
)
from capybase.repair_strategy import (
    STRATEGY_COORDINATED_LOCAL_REPAIR,
    STRATEGY_UNKNOWN,
    synthesize,
    revise_strategy,
)
from capybase.revision import (
    SOURCE_COUNTEREXAMPLE,
    Counterexample,
    claims_for_strategy,
    revise,
)


def _cv(predicate, verdict=VERDICT_SUPPORTED, obj="Baz::bar",
        path="src/new.cpp", evidence=None, subj="Foo::bar",
        subj_path="src/old.cpp"):
    return ClaimVerdict(
        claim=claim_from_strings(subj_path, subj, predicate, path, obj),
        verdict=verdict, evidence=evidence or {})


def _graph(*cvs) -> HypothesisGraph:
    return HypothesisGraph([EvolutionHypothesis(list(cvs))])


def _strategy_for(graph):
    return synthesize(graph.hypotheses[0])


# --- the attribution law ------------------------------------------------------

def test_signal_naming_refutes_the_correspondence():
    """WRONG-HYPOTHESIS shape: build errors naming the migrated-to
    symbol REFUTE the MOVED_TO claim; the subject re-enters successor
    search carrying the negative feedback."""
    g = _graph(_cv("MOVED_TO"))
    strategy = _strategy_for(g)
    cx = Counterexample(
        strategy_kind=strategy.kind,
        failure_signals=["error: 'Baz::bar' was not declared in this scope"],
        implicated_identities=claims_for_strategy(strategy, g))
    rev = revise(g, cx)
    assert rev.refuted_any
    cv = g.hypotheses[0].claims[0]
    assert cv.verdict == VERDICT_CONTRADICTED
    assert cv.source == SOURCE_COUNTEREXAMPLE
    assert cv.evidence["counterexample_signals"]
    assert g.hypotheses[0].status == STATUS_REFUTED
    # successor re-entry with explicit negative feedback
    assert len(rev.successor_reentry) == 1
    reentry = rev.successor_reentry[0]
    assert reentry["subject"] == "Foo::bar"
    assert reentry["refuted_object"] == "Baz::bar"
    assert "Baz::bar" in reentry["negative_feedback"][0]


def test_unattributed_failure_weakens_never_refutes():
    """One failed attempt is WEAK evidence: with no signal naming any
    claim object, SUPPORTED weakens to INSUFFICIENT — nothing refuted,
    and a missing fact is isolated."""
    g = _graph(_cv("MOVED_TO"))
    strategy = _strategy_for(g)
    cx = Counterexample(
        strategy_kind=strategy.kind,
        failure_signals=["error: expected ';' before '}' token"],
        implicated_identities=claims_for_strategy(strategy, g))
    rev = revise(g, cx)
    assert not rev.refuted_any
    cv = g.hypotheses[0].claims[0]
    assert cv.verdict == VERDICT_INSUFFICIENT_EVIDENCE
    assert g.hypotheses[0].status == STATUS_UNRESOLVED
    assert rev.missing_facts and "execution or on the MOVED_TO" in (
        rev.missing_facts[0])


def test_unimplicated_claims_are_frozen():
    g = _graph(
        _cv("MOVED_TO"),
        _cv("ARGUMENT_ADDED", evidence={
            "old_site": ["src/caller.cpp", 4]}),
    )
    # only the MOVED_TO claim implicated; the arity claim must freeze
    ident_moved = g.hypotheses[0].claims[0].identity
    cx = Counterexample(
        strategy_kind="x", failure_signals=[],
        implicated_identities=[ident_moved])
    rev = revise(g, cx)
    arity = g.hypotheses[0].claims[1]
    assert arity.verdict == VERDICT_SUPPORTED  # untouched
    assert arity.identity in rev.frozen          # and recorded as frozen
    assert ident_moved not in rev.frozen         # the implicated one is not


def test_word_boundary_matching_not_substring():
    from capybase.revision import _signal_names
    assert _signal_names("error: use of undeclared 'bar'", "Foo::bar")
    assert not _signal_names("error: 'barbecue' unknown", "Foo::bar")
    assert _signal_names("no member named 'Transform' in 'OptimizerPass'",
                         "OptimizerPass::Transform")


# --- the PARTIAL-REPAIR acceptance fixture --------------------------------------

def test_partial_repair_freezes_survivor_and_isolates_the_gap():
    """Hypothesis [MOVED_TO SUPPORTED, ARGUMENT_ADDED INSUFFICIENT];
    the failure attributes to NEITHER object. The supported
    correspondence SURVIVES frozen, the gap is isolated as the missing
    fact, and the revised strategy investigates ONLY the gap."""
    g = _graph(
        _cv("MOVED_TO"),
        _cv("ARGUMENT_ADDED", verdict=VERDICT_INSUFFICIENT_EVIDENCE,
            evidence={"old_site": ["src/caller.cpp", 4]}),
    )
    strategy = _strategy_for(g)
    cx = Counterexample(
        strategy_kind=strategy.kind,
        failure_signals=["error: too few arguments to function 'go'"],
        attempt_no=2,
        implicated_identities=claims_for_strategy(strategy, g))
    rev = revise(g, cx)
    moved = g.hypotheses[0].claims[0]
    # SURVIVES = alive, not refuted: the unattributed failure WEAKENS
    # the correspondence (the attribution law — one failed attempt is
    # weak evidence), and the hypothesis lives on UNRESOLVED, not dead
    assert moved.verdict == VERDICT_INSUFFICIENT_EVIDENCE
    assert g.hypotheses[0].status == STATUS_UNRESOLVED
    assert not rev.refuted_any
    assert rev.missing_facts  # the gap isolated, named
    revised = revise_strategy(strategy, rev)
    # nothing refuted -> the correspondence's operation SURVIVES (the
    # next attempt does not re-litigate it); the revision's delta is
    # the isolated gap as an explicit unresolved
    assert revised.kind == strategy.kind
    assert len(revised.operations) == len(strategy.operations)
    assert any(u.get("predicate") == "MISSING_FACT"
               for u in revised.unresolveds)


# --- the WRONG-HYPOTHESIS acceptance fixture --------------------------------------

def test_wrong_hypothesis_abandons_and_reinvestigates():
    """The failure names the migrated-to symbol: the correspondence is
    REFUTED, ops dropped, the revised strategy is UNKNOWN-with-refusal
    (re-investigate first) carrying the DO-NOT-REPEAT fact and the
    successor re-entry — materially revised, not reworded."""
    g = _graph(
        _cv("MOVED_TO"),
        _cv("ARGUMENT_ADDED", evidence={
            "old_site": ["src/caller.cpp", 4]}),
    )
    strategy = _strategy_for(g)
    assert strategy.kind == STRATEGY_COORDINATED_LOCAL_REPAIR
    cx = Counterexample(
        strategy_kind=strategy.kind,
        failure_signals=["error: 'Baz::bar' is not a member of 'Optimizer'"],
        implicated_identities=claims_for_strategy(strategy, g))
    rev = revise(g, cx)
    revised = revise_strategy(strategy, rev)
    # materially different: kind, ops, unresolveds ALL changed
    assert revised.kind == STRATEGY_UNKNOWN
    assert revised.operations == []
    assert "Do NOT reintroduce" in revised.proposed_adaptation
    assert "Baz::bar" in revised.proposed_adaptation
    reentry = [u for u in revised.unresolveds
               if u.get("predicate") == "REINVESTIGATE"]
    assert reentry and reentry[0]["subject"] == "Foo::bar"
    assert reentry[0]["object"] == "(not Baz::bar)"


def test_revision_is_not_a_reworded_prompt():
    """The material-revision bar: a refuting counterexample changes
    kind AND operations AND unresolveds — comparing before/after."""
    g = _graph(_cv("MOVED_TO"))
    strategy = _strategy_for(g)
    cx = Counterexample(
        strategy_kind=strategy.kind,
        failure_signals=["error: no 'Baz::bar' member declared anywhere"],
        implicated_identities=claims_for_strategy(strategy, g))
    revised = revise_strategy(strategy, revise(g, cx))
    assert revised.kind != strategy.kind
    assert revised.operations != strategy.operations
    assert len(revised.unresolveds) > len(strategy.unresolveds)
    assert revised.proposed_adaptation != strategy.proposed_adaptation


# --- review fixes (S30-209) ------------------------------------------------------

def test_naming_refutes_an_insufficient_claim_too():
    """The law does not require prior support: an UNRESOLVED claim
    contradicted by name is just as dead (before=INSUFFICIENT recorded)."""
    g = _graph(_cv("MOVED_TO", verdict=VERDICT_INSUFFICIENT_EVIDENCE))
    strategy = _strategy_for(g)  # UNKNOWN (nothing supported)
    from capybase.revision import claims_for_strategy
    cx = Counterexample(
        strategy_kind=strategy.kind,
        failure_signals=["error: 'Baz::bar' undeclared"],
        implicated_identities=claims_for_strategy(strategy, g))
    rev = revise(g, cx)
    assert rev.refuted_any
    assert rev.changes[0]["before"] == VERDICT_INSUFFICIENT_EVIDENCE
    assert rev.changes[0]["after"] == VERDICT_CONTRADICTED
    assert rev.successor_reentry[0]["refuted_object"] == "Baz::bar"


def test_revised_strategy_evidence_is_not_stale():
    """With the live graph passed, the revised brief's evidence carries
    POST-revision verdicts — the refuted correspondence is GONE from
    supporting evidence, and a weakened one moved to unresolveds."""
    g = _graph(
        _cv("MOVED_TO", obj="Baz::bar"),
        _cv("WRAPPED_BY", obj="Wrap::bar", path="src/wrap.cpp"),
    )
    strategy = _strategy_for(g)
    assert strategy.kind == STRATEGY_COORDINATED_LOCAL_REPAIR
    cx = Counterexample(
        strategy_kind=strategy.kind,
        failure_signals=["error: 'Wrap::bar' is private within this context"],
        implicated_identities=claims_for_strategy(strategy, g))
    rev = revise(g, cx)
    revised = revise_strategy(strategy, rev, graph=g)
    # the refuted Wrap::bar is GONE from everywhere except the explicit
    # REINVESTIGATE unresolved; the implicated-but-unattributed Baz::bar
    # WEAKENED (the attribution law) and the re-snapshot reflects it in
    # unresolveds — never a stale SUPPORTED verdict anywhere
    all_ev = revised.supporting_evidence + revised.unresolveds
    assert not any(e.get("object") == "Wrap::bar" and
                   e.get("verdict") != "REFUTED_BY_COUNTEREXAMPLE"
                   for e in all_ev)
    weak = [e for e in revised.unresolveds if e.get("object") == "Baz::bar"]
    assert weak and weak[0]["verdict"] == VERDICT_INSUFFICIENT_EVIDENCE
    assert all(e["verdict"] == VERDICT_SUPPORTED
               for e in revised.supporting_evidence)  # no stale verdicts


def test_single_family_survivor_keeps_its_kind():
    """Mixed strategies that lose one family keep the SURVIVING family's
    kind — one remaining adapt_callsite op is not a 'coordinated' repair."""
    g = _graph(
        _cv("MOVED_TO", obj="Baz::bar"),
        _cv("WRAPPED_BY", obj="Wrap::bar", path="src/wrap.cpp"),
    )
    strategy = _strategy_for(g)
    cx = Counterexample(
        strategy_kind=strategy.kind,
        failure_signals=["error: 'Wrap::bar' undeclared here"],
        implicated_identities=claims_for_strategy(strategy, g))
    rev = revise(g, cx)
    revised = revise_strategy(strategy, rev, graph=g)
    assert revised.kind == "ADAPT_CALLSITE"   # the surviving family
    assert all(o.op == "adapt_callsite" for o in revised.operations)


def test_a_qualified_occurrence_never_refutes_a_different_symbol():
    """'Wrap::bar' in a signal is about Wrap::bar, never about Baz::bar
    (shared bare segments must not cross-contaminate refutations)."""
    from capybase.revision import _signal_names
    assert not _signal_names("error: 'Wrap::bar' is private", "Baz::bar")
    assert _signal_names("error: 'Wrap::bar' is private", "Wrap::bar")
    assert _signal_names("error: use of undeclared 'bar'", "Baz::bar")


# ---------------------------------------------------------------------------
# RR-N-17 — the partially-refuted strategy's adaptation must be RECOMPUTED
# ---------------------------------------------------------------------------


def test_rr_n17_partial_survival_recomputes_the_adaptation():
    """THE stale-prose shape: a coordinated strategy (2+ operations), one
    correspondence refuted → PARTIAL survival. The kind was always
    recomputed; the adaptation rode verbatim — the next repair round's
    prompt still described the refuted operations. The revised
    adaptation must name the survivors and the do-not-reintroduce set."""
    g = _graph(
        _cv("MOVED_TO", obj="Baz::bar"),
        _cv("WRAPPED_BY", obj="Wrap::bar", path="src/wrap.cpp"),
    )
    strategy = _strategy_for(g)
    assert len(strategy.operations) >= 2
    cx = Counterexample(
        strategy_kind=strategy.kind,
        failure_signals=["error: 'Wrap::bar' is private within this context"],
        implicated_identities=claims_for_strategy(strategy, g))
    revised = revise_strategy(strategy, revise(g, cx))
    assert len(revised.operations) < len(strategy.operations)  # partial
    # NOT the stale verbatim narrative
    assert revised.proposed_adaptation != strategy.proposed_adaptation
    assert "REVISED after counterexample" in revised.proposed_adaptation
    assert "DROPPED" in revised.proposed_adaptation
    assert "Do NOT reintroduce" in revised.proposed_adaptation
    # MOVED-LAW (RR38-02): the do-not-reintroduce set names the DROPPED
    # OPERATIONS, never bare refuted object symbols — the object can be
    # the SURVIVING direction's own source symbol (the combined-
    # migration shape), and "Do NOT reintroduce: S" beside an op whose
    # rationale is "S evolved to E" is a false REFUTED the model obeys.
    # This fixture's Wrap::bar was harmless (no survivor references it);
    # the operations vocabulary is honest in both shapes.
    assert "add_compatibility_adapter at src/wrap.cpp" \
        in revised.proposed_adaptation


def test_rr_n17_unchanged_op_set_keeps_the_original_adaptation():
    """The contract's other side: nothing dropped → the original
    adaptation stands verbatim (a revision that refutes nothing the
    strategy was built on must not rewrite its narrative)."""
    g = _graph(_cv("MOVED_TO", obj="Baz::bar"))
    strategy = _strategy_for(g)
    assert strategy.operations
    cx = Counterexample(
        strategy_kind=strategy.kind,
        failure_signals=["error: something unrelated"],
        implicated_identities=[])
    revised = revise_strategy(strategy, revise(g, cx))
    assert revised.proposed_adaptation == strategy.proposed_adaptation


def test_rr_n17_revision_sites_carry_the_symbol():
    """Leg 2 wiring: the seat CACHE state carries the seed symbol, and
    the retry hook's revise_strategy call scopes by it (RR-F-09's law —
    the sibling sites pass it; these two dropped it)."""
    import inspect
    import capybase.investigation as inv
    seat_src = inspect.getsource(inv.investigation_seat)
    assert "brief=brief, symbol=symbol" in seat_src
    revise_src = inspect.getsource(inv.investigation_seat_revise)
    assert "symbol=state.symbol" in revise_src
