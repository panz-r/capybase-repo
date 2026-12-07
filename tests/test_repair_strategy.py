"""M15-5: RepairStrategy synthesis — the bridge between the hypothesis
graph and the brief. All offline.

THE LAW pinned structurally: strategies are HYPOTHESES, not approved
edits — there is no apply/stage/approve anywhere; sites are proposals
the existing machinery's gates keep authority over.
"""

from __future__ import annotations

import pytest

from capybase.hypothesis import (
    VERDICT_INSUFFICIENT_EVIDENCE,
    VERDICT_SUPPORTED,
    ClaimVerdict,
    EvolutionHypothesis,
    claim_from_strings,
)
from capybase.repair_strategy import (
    STRATEGY_ADAPT_CALLSITE,
    STRATEGY_ADD_COMPATIBILITY_ADAPTER,
    STRATEGY_COORDINATED_LOCAL_REPAIR,
    STRATEGY_PRESERVE_BRANCH_BEHAVIOR,
    STRATEGY_PROPAGATE_SIGNATURE,
    STRATEGY_UNKNOWN,
    STRATEGY_UPDATE_DECLARATION_DEFINITION,
    PlannedEdit,
    RepairStrategy,
    render_brief,
    synthesize,
    synthesize_from_graph,
)


def _cv(predicate: str, verdict: str = VERDICT_SUPPORTED,
        obj_symbol: str = "Baz::bar", obj_path: str = "src/new.cpp",
        evidence: dict | None = None, statement: str = "") -> ClaimVerdict:
    return ClaimVerdict(
        claim=claim_from_strings("src/old.cpp", "Foo::bar", predicate,
                                 obj_path, obj_symbol, statement=statement),
        verdict=verdict, evidence=evidence or {})


# --- the mapping table -------------------------------------------------------

def test_moved_to_alone_is_adapt_callsite():
    s = synthesize(EvolutionHypothesis([_cv("MOVED_TO")]))
    assert s.kind == STRATEGY_ADAPT_CALLSITE
    assert len(s.operations) == 1
    assert s.operations[0].op == "adapt_callsite"
    assert s.operations[0].repo_path == "src/new.cpp"
    assert s.editable_scope[0]["proposed"] == "adapt_callsite"


def test_moved_to_header_is_update_declaration_definition():
    s = synthesize(EvolutionHypothesis(
        [_cv("MOVED_TO", obj_path="src/new.h")]))
    assert s.kind == STRATEGY_UPDATE_DECLARATION_DEFINITION


def test_move_plus_argument_is_coordinated_with_dependencies():
    """The combined-migration shape: move + signature change = ONE
    coordinated strategy whose call-site adaptations DEPEND on the
    signature propagation."""
    s = synthesize(EvolutionHypothesis([
        _cv("MOVED_TO"),
        _cv("ARGUMENT_ADDED", evidence={
            "old_site": ["src/caller.cpp", 7],
            "definition_arity": 2, "old_call_arities": [1]}),
    ]))
    assert s.kind == STRATEGY_COORDINATED_LOCAL_REPAIR
    ops = {o.op: o for o in s.operations}
    assert set(ops) == {"adapt_callsite", "update_declaration_definition"}
    # the call-site adaptation explicitly depends on the signature update
    assert ops["adapt_callsite"].depends_on != []
    dep_idx = ops["adapt_callsite"].depends_on[0]
    assert s.operations[dep_idx].op == "update_declaration_definition"


def test_argument_change_alone_is_propagate_signature():
    s = synthesize(EvolutionHypothesis([
        _cv("ARGUMENT_ADDED", evidence={"old_site": ["src/c.cpp", 3]})]))
    assert s.kind == STRATEGY_PROPAGATE_SIGNATURE


def test_deleted_is_preserve_branch_behavior():
    s = synthesize(EvolutionHypothesis([_cv("DELETED")]))
    assert s.kind == STRATEGY_PRESERVE_BRANCH_BEHAVIOR
    assert s.operations[0].op == "preserve_branch_behavior"


def test_wrapped_by_is_add_adapter():
    s = synthesize(EvolutionHypothesis([_cv("WRAPPED_BY")]))
    assert s.kind == STRATEGY_ADD_COMPATIBILITY_ADAPTER


def test_signature_only_predicates_in_scope():
    s = synthesize(EvolutionHypothesis([_cv("ARGUMENT_REMOVED")]))
    assert s.kind == STRATEGY_PROPAGATE_SIGNATURE


# --- the honest UNKNOWN + unresolveds -----------------------------------------

def test_no_supported_claims_yields_unknown_not_invention():
    h = EvolutionHypothesis([
        _cv("MOVED_TO", VERDICT_INSUFFICIENT_EVIDENCE),
        _cv("ARGUMENT_ADDED", VERDICT_INSUFFICIENT_EVIDENCE),
    ])
    s = synthesize(h)
    assert s.kind == STRATEGY_UNKNOWN
    assert s.operations == [] and s.editable_scope == []
    assert len(s.unresolveds) == 2
    assert "do not assume" in s.proposed_adaptation.lower() or \
        "do not assume any specific evolution" in s.proposed_adaptation


def test_unresolveds_ride_alongside_supported_claims():
    s = synthesize(EvolutionHypothesis([
        _cv("MOVED_TO"),
        _cv("ARGUMENT_ADDED", VERDICT_INSUFFICIENT_EVIDENCE),
    ]))
    assert s.kind == STRATEGY_ADAPT_CALLSITE
    assert len(s.unresolveds) == 1
    assert s.unresolveds[0]["predicate"] == "ARGUMENT_ADDED"


# --- hypotheses-not-edits (structural) ------------------------------------------

def test_there_is_no_apply_anywhere():
    import inspect
    import capybase.repair_strategy as m
    src = inspect.getsource(m)
    for banned in ("def apply", "def stage", "def approve", "def commit",
                   "def write", "def mutate"):
        assert banned not in src, banned
    # PlannedEdit is a proposal record, not an edit command
    e = PlannedEdit(op="adapt_callsite", repo_path="a.cpp", line=1,
                    rationale="x")
    assert not hasattr(e, "apply")


def test_kind_vocabulary_is_enforced():
    with pytest.raises(ValueError, match="bounded vocabulary"):
        RepairStrategy(kind="REWRITE_EVERYTHING", objective="x",
                       proposed_adaptation="y")


# --- the brief ---------------------------------------------------------------

def test_brief_renders_objective_operations_evidence_unknowns():
    s = synthesize(EvolutionHypothesis([
        _cv("MOVED_TO", evidence={"repo_path": "src/new.cpp", "line": 5,
                                  "line_text": "void Baz::bar() {}"}),
        _cv("ARGUMENT_ADDED", VERDICT_INSUFFICIENT_EVIDENCE),
    ]))
    brief = render_brief(s)
    assert brief.startswith("OBJECTIVE: Adapt uses of Foo::bar")
    assert "adapt_callsite" in brief and "src/new.cpp" in brief
    assert "EVIDENCE" in brief and "via deterministic" in brief
    assert "UNRESOLVED (do NOT assume" in brief
    assert "ARGUMENT_ADDED: Foo::bar" in brief
    assert "stay within the task's editable region" in brief


def test_brief_for_unknown_is_honest():
    s = synthesize(EvolutionHypothesis(
        [_cv("MOVED_TO", VERDICT_INSUFFICIENT_EVIDENCE)]))
    brief = render_brief(s)
    assert "No supported evolution correspondence" in brief
    assert "UNRESOLVED" in brief


# --- graph-level synthesis ------------------------------------------------------

def test_synthesize_from_graph_uses_deterministic_best():
    from capybase.hypothesis import HypothesisGraph
    g = HypothesisGraph()
    g.split_competing([
        _cv("MOVED_TO", obj_symbol="Baz::bar", obj_path="src/baz.cpp"),
        _cv("MOVED_TO", obj_symbol="Wrap::bar", obj_path="src/wrap.cpp"),
    ])
    s = synthesize_from_graph(g)
    assert s is not None and s.kind == STRATEGY_ADAPT_CALLSITE
    assert s.operations[0].repo_path in ("src/baz.cpp", "src/wrap.cpp")
    assert synthesize_from_graph(HypothesisGraph()) is None


# --- the end-to-end chain: investigation -> graph -> strategy -> brief ----------

def test_full_chain_on_the_combined_fixture(tmp_path):
    """The M15-1..5 stack composes: a decision-guided investigation on
    the move+added-argument repo yields ONE multi-claim hypothesis,
    whose synthesized strategy is COORDINATED with dependency-ordered
    operations, and whose brief carries both transformations."""
    from capybase.config import SystemOneConfig
    from capybase.decisions import SystemOneClient
    from capybase.investigation import InvestigationLoop
    from capybase.search_expansion import SearchExpander
    from tests.test_observation_discriminating import COMBINED_REPO

    for rel, text in COMBINED_REPO.items():
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    moved_text = "void OptimizerPass::Transform(Token &t, int depth) {"

    class PickMoved:
        def __call__(self, url, body, headers, timeout):
            import json
            q = json.loads(body.decode("utf-8"))
            _q1 = q.get("questions", {}).get("q", {})
            if "evolved form" in _q1.get("instructions", ""):
                for o in _q1.get("criteria", {}):
                    if "src/new/passes.cpp" in o:
                        return {"choice": o}
                return {"choice": "NONE_OF_THE_ABOVE"}
            return {"choice": "moved_to_object"}

    client = SystemOneClient(
        SystemOneConfig(base_url="http://d:1/v1", model="decision",
                        retry_attempts=1), transport=PickMoved())
    res = InvestigationLoop(client, SearchExpander(tmp_path)).investigate(
        "Transform", [], subject_path="src/old/factory.cpp")
    strategy = synthesize_from_graph(res.graph)
    assert strategy is not None
    assert strategy.kind == STRATEGY_COORDINATED_LOCAL_REPAIR
    ops = {o.op: o for o in strategy.operations}
    assert set(ops) == {"adapt_callsite", "update_declaration_definition"}
    assert ops["adapt_callsite"].depends_on
    brief = render_brief(strategy)
    assert "ARGUMENT_ADDED" in brief            # the second transformation
    assert "src/new/passes.cpp" in brief        # evidence-anchored sites
    assert "definition takes 2 argument(s)" in brief  # verbatim statement


# --- review fixes (S30-205) ------------------------------------------------------

def test_header_target_op_matches_its_kind():
    s = synthesize(EvolutionHypothesis(
        [_cv("MOVED_TO", obj_path="src/new.h")]))
    assert s.kind == STRATEGY_UPDATE_DECLARATION_DEFINITION
    assert s.operations[0].op == "update_declaration_definition"
    assert "declaration/definition" in s.operations[0].rationale


def test_label_rides_from_the_source_hypothesis():
    h = EvolutionHypothesis([_cv("MOVED_TO")], label="correspondence:Foo::bar")
    assert synthesize(h).label == "correspondence:Foo::bar"
    assert synthesize(EvolutionHypothesis([_cv("MOVED_TO")])).label == ""


# --- RR-F-09: symbol-scoped synthesis and revision ------------------------


def test_rr_f09_synthesize_scopes_to_the_symbol():
    """RR-F-09: the shared graph's global best() would hand a unit
    whatever other unit's story outranks its own symbol's — scoped
    synthesis renders THIS symbol's objective, and an unknown symbol
    synthesizes NOTHING (no cross-symbol invention)."""
    from capybase.hypothesis import EvolutionHypothesis, HypothesisGraph

    def _mk(subject, obj):
        return EvolutionHypothesis([
            ClaimVerdict(
                claim=claim_from_strings(
                    "src/old.cpp", subject, "MOVED_TO", "src/new.cpp",
                    obj),
                verdict=VERDICT_SUPPORTED)])

    g = HypothesisGraph([_mk("Foo", "Foo2"), _mk("Bar", "Bar2")])
    s = synthesize_from_graph(g, symbol="Bar")
    assert s is not None and "Bar2" in s.objective and "Foo" not in s.objective
    assert synthesize_from_graph(g, symbol="Baz") is None
    # the unscoped call keeps its global behavior
    assert synthesize_from_graph(g) is not None


def test_rr_f09_revise_snapshots_only_the_symbols_claims():
    """RR-F-09: revise_strategy with a live graph dumped EVERY unit's
    claims into the revised brief's supporting evidence; symbol scoping
    snapshots only the unit's own symbol's claims."""
    from capybase.hypothesis import EvolutionHypothesis, HypothesisGraph

    def _mk(subject, obj):
        return EvolutionHypothesis([
            ClaimVerdict(
                claim=claim_from_strings(
                    "src/old.cpp", subject, "MOVED_TO", "src/new.cpp",
                    obj),
                verdict=VERDICT_SUPPORTED)])

    g = HypothesisGraph([_mk("Foo", "Foo2"), _mk("Bar", "Bar2")])
    strat = synthesize_from_graph(g, symbol="Bar")
    assert strat is not None
    from capybase.revision import RevisionResult
    from capybase.repair_strategy import revise_strategy
    rev = revise_strategy(
        strat, RevisionResult(revised=g), graph=g, symbol="Bar")
    objs = {e.get("object") for e in rev.supporting_evidence}
    assert objs == {"Bar2"}, f"only Bar's claims, got {objs}"


def test_rr19_32_old_site_sequence_indexing_is_the_produced_shape():
    """RR19-32 REJECTED (observation-false — the shapes have no producer):
    the report's string coordinate ('src/x.rs:18' -> repo_path='s') and
    dict coordinate (KeyError: 0) describe evidence shapes that NOTHING
    produces — the ONLY producer of 'old_site' evidence (investigation's
    arity check) builds the 2-element LIST [anchor.repo_path,
    anchor.line], and a journal round-trip preserves the list; the
    existing pins (above) hand-build the same shape. The blueprint's
    three-shape normalizer is the RR19-01 getattr-wall disease with a
    worse failure mode: a dict missing both keys would silently file the
    adaptation against repo_path='' instead of failing loudly at the
    seam that shipped the malformed evidence. This witness pins the
    produced shape flowing through byte-exactly."""
    s = synthesize(EvolutionHypothesis([
        _cv("ARGUMENT_ADDED", evidence={
            "old_site": ["src/net/socket.rs", 18],
            "definition_arity": 2, "old_call_arities": [1]}),
    ]))
    adapt = [o for o in s.operations if o.op == "adapt_callsite"]
    assert len(adapt) == 1
    assert adapt[0].repo_path == "src/net/socket.rs"
    assert adapt[0].line == 18


def test_rr24_20_surviving_dependencies_remap():
    """RR24-20 (fails pre-fix): revise_strategy sliced the survivors
    with ORIGINAL indices — dropping a predecessor left a survivor's
    depends_on pointing at ITS OWN new index (probe pre-fix: the
    c.rs op carried depends_on=[1] where 1 was itself) or out of
    bounds: circular deadlocks and phantom '(after #N)' renders for
    planners. The survivors' depends_on are remapped through the
    old->new index map; the iterative dependency-closure drop (an op
    whose dependency was dropped drops too) rides unchanged."""
    from capybase.repair_strategy import (PlannedEdit,
                                          RepairStrategy,
                                          revise_strategy)

    class Rev:
        successor_reentry = [{"subject": "s1",
                              "refuted_object": "OldSym",
                              "negative_feedback": "nf"}]
        missing_facts = []

    ops = [
        PlannedEdit(op="update_declaration_definition",
                    repo_path="a.rs", rationale="OldSym"),
        PlannedEdit(op="adapt_callsite", repo_path="b.rs",
                    rationale="GoodSym", depends_on=[]),
        PlannedEdit(op="adapt_callsite", repo_path="c.rs",
                    rationale="GoodSym", depends_on=[1]),
    ]
    strat = RepairStrategy(
        objective="obj", kind="COORDINATED_LOCAL_REPAIR",
        proposed_adaptation="prop", operations=ops,
        supporting_evidence=[], unresolveds=[], editable_scope=[])
    r = revise_strategy(strat, Rev())
    assert len(r.operations) == 2
    assert r.operations[0].repo_path == "b.rs"
    assert r.operations[1].repo_path == "c.rs"
    assert r.operations[1].depends_on == [0]   # pre-fix: [1] (self)
    # the closure law unchanged: an op depending on a DROPPED op
    # still drops (iteratively)
    ops2 = [
        PlannedEdit(op="a", repo_path="p1", rationale="Keep"),
        PlannedEdit(op="b", repo_path="p2", rationale="OldSym",
                    depends_on=[0]),
        PlannedEdit(op="c", repo_path="p3", rationale="Keep",
                    depends_on=[1]),
    ]
    r2 = revise_strategy(RepairStrategy(
        objective="o", kind="COORDINATED_LOCAL_REPAIR",
        proposed_adaptation="p", operations=ops2,
        supporting_evidence=[], unresolveds=[], editable_scope=[]),
        Rev())
    assert [(o.repo_path, o.depends_on) for o in r2.operations] == \
        [("p1", [])]


def test_synthesize_carries_its_whole_contract():
    """The function's contract — the fixed table over the supported
    claims, the honest UNKNOWN — stood below its first statement: a bare
    string the interpreter dropped. Only the one-line note on the label
    was the docstring. Both read as one now."""
    doc = synthesize.__doc__
    assert "defaults to the source hypothesis's own label" in doc
    assert "Deterministically map a hypothesis's claims to a strategy" in doc
    assert "never a fabricated strategy" in doc
