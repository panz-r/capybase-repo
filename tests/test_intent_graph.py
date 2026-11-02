"""M8 / RP1 (S29-313b, M8-A): the replay intent graph — the view
over obligations + evolution relations, the extended vocabulary,
and the O17/foo->bar candidate-transformation walk (attested, never
authoritative; unproven relations derive nothing).
"""

from __future__ import annotations

from capybase.evolution import EvolutionRelation
from capybase.intent_graph import (
    CandidateTransformation,
    build_intent_graph,
    derive_candidate_transforms,
)
from capybase.patch_map.partial import (
    ObligationState,
    PatchObligation,
)
from capybase.repair_graph import (
    EDGE_CONFLICTS_WITH,
    EDGE_DEPENDS_ON,
    EDGE_EVOLVED_TO,
    EDGE_IMPLEMENTS,
    EDGE_MAPS_TO,
    EDGE_SATISFIES,
    EDGE_MODIFIED_BY,
    EDGE_OBLIGATION_AFFECTS,
    CandidateEdit,
    build_repair_graph,
)

# P60's is_proven matches the miner's own signal vocabulary — the
# core (absent-from-candidate + defined-in-candidate) plus a
# corroborator (compiler suggested / renamed / migrated call site)
PROVEN_EVIDENCE = (
    "'compute' is absent from the candidate",
    "'compute_fast' is defined in the candidate",
    "attributed edit renames 'compute' -> 'compute_fast'",
    "migrated call site calc.py:7 uses 'compute_fast'")


def _proven_relation(old="compute", new="compute_fast"):
    return EvolutionRelation(
        old=old, new=new, kind="rename", owner="calc.py",
        evidence=PROVEN_EVIDENCE,
        applicability=(("caller.py", 3),))


def _unproven_relation(old="fetch", new="fetch2"):
    return EvolutionRelation(
        old=old, new=new, kind="rename", owner="x.py",
        evidence=("compiler suggested 'fetch2' for 'fetch'",),
        applicability=())


def _fixture():
    """The O17/compute->compute_fast shape: an edit renames the
    definition; the obligation replays a caller still using the
    old name; the relation is proven."""
    edit = CandidateEdit(
        id="E1", file="calc.py", span=(1, 1),
        before="def compute(a, b):", after="def compute_fast(a):",
        provenance="resolver", obligation_ids=("O17",))
    obligation = PatchObligation(
        obligation_id="O17", path="caller.py", operation="MODIFY",
        source_span=(3, 3), target_span=(3, 3),
        preimage=("    return compute(cfg, 11)",),
        postimage=("    return compute(cfg, 11)",),
        state=ObligationState.RESOLVED_RESIDUAL,
        replacement=("    return compute(cfg)",))
    return edit, obligation


def _graph(edit):
    from capybase.causal_validation import Diagnostic
    diag = Diagnostic(tool="pyright", message="compute() takes 1 "
                      "positional argument", symbol="compute",
                      path="caller.py", line=3)
    g = build_repair_graph(
        candidate_texts={"calc.py": "def compute_fast(a):\n"
                                     "    return a\n",
                         "caller.py": "    return compute(cfg, 11)\n"},
        target_texts={"calc.py": "def compute(a, b):\n"
                                  "    return a + b\n",
                      "caller.py": "    return compute(cfg, 11)\n"},
        edits=[edit], new_diagnostics=[diag])
    return g   # the obligation->edit edge rides the edit's own
    # obligation_ids (the graph's convention)


def test_the_o17_walk_derives_the_candidate():
    edit, obligation = _fixture()
    g = _graph(edit)
    intent = build_intent_graph(
        g, obligations=[obligation],
        relations=[_proven_relation()])
    candidates = derive_candidate_transforms(
        intent, obligations=[obligation])
    assert len(candidates) == 1
    c = candidates[0]
    assert c.obligation_id == "O17"
    assert c.old_symbol == "compute"
    assert c.new_symbol == "compute_fast"
    # attested by the RELATION'S OWN evidence ledger, in full
    assert c.evidence == PROVEN_EVIDENCE
    # NEVER authoritative — the law, structural
    assert c.authoritative is False
    assert CandidateTransformation.authoritative.fget(c) is False
    # the view carries the walk's edges with the P65 convention
    kinds = [e.kind for e in intent]
    assert EDGE_OBLIGATION_AFFECTS in kinds
    assert EDGE_MODIFIED_BY in kinds
    assert EDGE_EVOLVED_TO in kinds
    evolved = next(e for e in intent if e.kind == EDGE_EVOLVED_TO)
    assert evolved.src == "symbol:compute"
    assert evolved.dst == "symbol:compute_fast"
    assert evolved.tier == 1


def test_the_unproven_relation_derives_nothing():
    """P60's independent-evidence law at the walk: an unproven
    EVOLVED_TO edge rides the view (tier 0, honest evidence) but
    derives NO candidate."""
    edit, obligation = _fixture()
    g = _graph(edit)
    rel = _unproven_relation()
    intent = build_intent_graph(g, obligations=[obligation],
                                relations=[rel])
    evolved = next(e for e in intent if e.kind == EDGE_EVOLVED_TO)
    assert evolved.tier == 0
    assert derive_candidate_transforms(
        intent, obligations=[obligation]) == []


def test_no_old_form_no_candidate():
    """The obligation whose replayed content already uses the NEW
    form: nothing to adapt — the walk stays quiet."""
    edit, obligation = _fixture()
    obligation = PatchObligation(
        obligation_id="O18", path="caller.py", operation="MODIFY",
        source_span=(4, 4), target_span=(4, 4),
        preimage=("    return compute_fast(cfg)",),
        postimage=("    return compute_fast(cfg)",),
        state=ObligationState.RESOLVED_RESIDUAL,
        replacement=("    return compute_fast(cfg)",))
    edit = CandidateEdit(
        id="E2", file="calc.py", span=(1, 1),
        before="def compute(a, b):", after="def compute_fast(a):",
        provenance="resolver", obligation_ids=("O18",))
    g = _graph(edit)
    intent = build_intent_graph(
        g, obligations=[obligation],
        relations=[_proven_relation()])
    assert derive_candidate_transforms(
        intent, obligations=[obligation]) == []


def test_the_vocabulary_is_registered():
    """The six new kinds, distinct and present (the intent layer's
    vocabulary is a deliberate registration, the ENTITY_KINDS
    doctrine)."""
    from capybase import repair_graph as rg
    new = [EDGE_IMPLEMENTS, EDGE_DEPENDS_ON, EDGE_MAPS_TO,
           EDGE_EVOLVED_TO, EDGE_CONFLICTS_WITH, EDGE_SATISFIES]
    assert len(set(new)) == 6
    for k in new:
        assert getattr(rg, f"EDGE_{k.upper()}") == k
    legacy = [rg.EDGE_MODIFIED_BY, rg.EDGE_DEFINES,
              rg.EDGE_REFERENCES, rg.EDGE_INCLUDES,
              rg.EDGE_OCCURS_IN, rg.EDGE_MAPPED_FROM,
              rg.EDGE_OBLIGATION_AFFECTS]
    assert not set(new) & set(legacy)


def test_ambiguity_is_a_list_never_a_collapse():
    """The review's catch: two PROVEN relations from one old form
    (foo->bar and foo->baz) both derive candidates — the ambiguity
    belongs to RP4's solver (the candidate-list doctrine), never
    silently collapsed to last-wins."""
    from capybase.causal_validation import Diagnostic
    from capybase.repair_graph import build_repair_graph, CandidateEdit

    ev = ("'compute' is absent from the candidate",
          "'bar' is defined in the candidate",
          "attributed edit renames 'compute' -> 'bar'",
          "migrated call site x.py:7 uses 'bar'")
    edit = CandidateEdit(
        id="E9", file="calc.py", span=(1, 1),
        before="def compute(a):", after="def bar(a):",
        provenance="resolver", obligation_ids=("O99",))
    obligation = PatchObligation(
        obligation_id="O99", path="caller.py", operation="MODIFY",
        source_span=(3, 3), target_span=(3, 3),
        preimage=("    return compute(cfg)",),
        postimage=("    return compute(cfg)",),
        state=ObligationState.RESOLVED_RESIDUAL,
        replacement=("    return compute(cfg)",))
    diag = Diagnostic(tool="pyright", message="m",
                      symbol="compute", path="caller.py", line=3)
    g = build_repair_graph(
        candidate_texts={"calc.py": "def bar(a):\n    pass\n",
                         "caller.py": "    return compute(cfg)\n"},
        target_texts={"calc.py": "def compute(a):\n    pass\n",
                      "caller.py": "    return compute(cfg)\n"},
        edits=[edit], new_diagnostics=[diag])
    rels = [
        EvolutionRelation(
            old="compute", new="bar", kind="rename", owner="calc.py",
            evidence=ev, applicability=(("caller.py", 3),)),
        EvolutionRelation(
            old="compute", new="baz", kind="rename", owner="o.py",
            evidence=tuple(x.replace("bar", "baz") for x in ev),
            applicability=()),
    ]
    intent = build_intent_graph(g, obligations=[obligation],
                                relations=rels)
    cands = derive_candidate_transforms(intent,
                                        obligations=[obligation])
    assert sorted((c.old_symbol, c.new_symbol)
                  for c in cands) == [("compute", "bar"),
                                      ("compute", "baz")]
    assert all(c.authoritative is False for c in cands)
    # each attested by ITS relation's evidence
    by_new = {c.new_symbol: c.evidence for c in cands}
    assert "migrated call site x.py:7 uses 'baz'" \
        in by_new["baz"]
    assert "migrated call site x.py:7 uses 'bar'" in by_new["bar"]


def test_rr14_14_insertions_carry_their_stale_calls_in_postimage():
    """RR14-14 (fails pre-fix): the walk searched only `preimage` —
    EMPTY for insertions — so a replayed commit adding a call to an
    API the target evolved (`return compute(cfg, 10)` under a proven
    compute -> compute_fast edge) derived ZERO candidate transforms
    and materialized unadapted, breaking the CEGIS compile gauntlet.
    The docstring said postimage all along; the code disagreed. Both
    sides are inspected now (postimage/replacement first — the
    replayed content — then preimage)."""
    from capybase.intent_graph import (
        IntentEdge, derive_candidate_transforms,
        EDGE_EVOLVED_TO, EDGE_OBLIGATION_AFFECTS, EDGE_MODIFIED_BY)
    from capybase.patch_map.partial import PatchObligation, ObligationState
    edges = [
        IntentEdge(EDGE_OBLIGATION_AFFECTS, "obligation:ob1",
                   "change:c1", tier=1),
        IntentEdge(EDGE_MODIFIED_BY, "change:c1", "symbol:compute", tier=1),
        IntentEdge(EDGE_EVOLVED_TO, "symbol:compute", "symbol:compute_fast",
                   tier=1, evidence=("ledger:1",)),
    ]

    def mk(pre, post):
        return PatchObligation(
            obligation_id="ob1", path="src/x.rs", operation="ADD",
            source_span=(1, 1), target_span=(1, 1), preimage=pre,
            postimage=post, state=ObligationState.TRANSPORTED)

    # victim: the stale call lives in the (insertion's) postimage
    got = derive_candidate_transforms(
        edges, [mk((), ("    return compute(cfg, 10);",))])
    assert [(t.old_symbol, t.new_symbol) for t in got] == \
        [("compute", "compute_fast")]
    # controls: the preimage shape; the word boundary; no old form
    got2 = derive_candidate_transforms(edges, [mk(("    compute(cfg);",), ())])
    assert [(t.old_symbol, t.new_symbol) for t in got2] == \
        [("compute", "compute_fast")]
    assert derive_candidate_transforms(
        edges, [mk((), ("    compute_fast(cfg);",))]) == []
    assert derive_candidate_transforms(
        edges, [mk((), ("    other();",))]) == []


def test_rr17_01_the_ground_check_is_per_symbol():
    """RR17-01: the old gate asked whether the content used ANY
    evolved symbol GLOBALLY — an unrelated evolved name in a comment
    (probe: 'render_ui' while the obligation's symbol is
    compute_tax, absent from the content) authorized
    transformations for symbols the content never uses: ungrounded
    candidates flooding the solver's ambiguity lists with
    adaptations that can never apply. The ground check is PER
    SYMBOL now (subsuming the old gate)."""
    from capybase.intent_graph import (
        IntentEdge, derive_candidate_transforms,
        EDGE_EVOLVED_TO, EDGE_OBLIGATION_AFFECTS, EDGE_MODIFIED_BY)
    from capybase.patch_map.partial import PatchObligation, ObligationState

    edges = [
        IntentEdge(EDGE_OBLIGATION_AFFECTS, "obligation:ob1",
                   "change:c1", tier=1),
        IntentEdge(EDGE_MODIFIED_BY, "change:c1",
                   "symbol:compute_tax", tier=1),
        IntentEdge(EDGE_EVOLVED_TO, "symbol:compute_tax",
                   "symbol:calc_tax", tier=1, evidence=("l:1",)),
        # an UNRELATED symbol evolved elsewhere
        IntentEdge(EDGE_EVOLVED_TO, "symbol:render_ui",
                   "symbol:render_view", tier=1, evidence=("l:2",)),
    ]

    def mk(post):
        return PatchObligation(
            obligation_id="ob1", path="src/x.rs", operation="ADD",
            source_span=(1, 1), target_span=(1, 1), preimage=(),
            postimage=post, state=ObligationState.TRANSPORTED)

    # the victim: only the unrelated evolved name appears -> silence
    # (pre-fix: [compute_tax -> calc_tax])
    assert derive_candidate_transforms(
        edges, [mk(("    // see render_ui for styling",))]) == []
    # grounded: the obligation's own old form IS in the content
    got = derive_candidate_transforms(edges, [mk(("    compute_tax(x)",))])
    assert [(t.old_symbol, t.new_symbol) for t in got] == \
        [("compute_tax", "calc_tax")]
    # word-boundary discipline rides per symbol
    assert derive_candidate_transforms(
        edges, [mk(("    calc_tax_legacy(x)",))]) == []


def test_rr17_02_multi_edit_obligations_link_every_edit():
    """RR17-02: build_intent_graph indexed edit_nodes[0] for the
    OBLIGATION_AFFECTS edge — a multi-edit obligation (two hunks,
    both attributed) linked only its FIRST edit; the rest were
    orphaned from the walk (probe pre-fix: one affects edge for
    OB->E1, E2 unreachable from the obligation). Every attributed
    edit carries the edge now."""
    from capybase.causal_validation import Diagnostic
    from capybase.repair_graph import build_repair_graph, CandidateEdit
    from capybase.patch_map.partial import PatchObligation, ObligationState
    from capybase.intent_graph import build_intent_graph, \
        EDGE_OBLIGATION_AFFECTS

    def edit(eid, span, before, after):
        return CandidateEdit(
            id=eid, file="svc.py", span=span, before=before,
            after=after, provenance="resolver",
            obligation_ids=("OB",))

    g = build_repair_graph(
        candidate_texts={"svc.py": "def compute_fast(a):\n"
                          "    return a\n"
                          "def other():\n    x = compute_fast(1)\n"},
        target_texts={"svc.py": "def compute(a):\n    return a\n"
                      "def other():\n    x = compute(1)\n"},
        edits=[edit("E1", (2, 2), "def compute(a):",
                    "def compute_fast(a):"),
               edit("E2", (5, 5), "x = compute(1)",
                    "x = compute_fast(1)")],
        new_diagnostics=[Diagnostic(
            tool="pyright", message="compute gone",
            symbol="compute", path="svc.py", line=2)])
    ob = PatchObligation(
        obligation_id="OB", path="svc.py", operation="MODIFY",
        source_span=(2, 5), target_span=(2, 5),
        preimage=("x = compute(1)",), postimage=("x = compute(1)",),
        state=ObligationState.RESOLVED_RESIDUAL,
        replacement=("x = compute_fast(1)",))
    intent = build_intent_graph(g, obligations=[ob], relations=[])
    dsts = sorted(e.dst for e in intent
                  if e.kind == EDGE_OBLIGATION_AFFECTS)
    assert dsts == ["change:E1", "change:E2"]   # pre-fix: E1 only


def test_rr19_43_operator_symbols_ground_and_duplicates_collapse():
    """RR19-43 (fails pre-fix on both legs): \\b collapses on
    punctuation-edged symbols — 'operator[]' ends non-word, so the
    trailing \\b demanded a WORD character after ']' and could never
    match 'vec.operator[](idx)' (every C++ operator-overload adaptation
    silently discarded). Explicit identifier-edge lookarounds keep the
    S29-273 doctrine (no match inside a longer identifier) and work for
    operator overloads. And an obligation whose changes reference one
    symbol twice emitted the identical CandidateTransformation twice —
    deduped now by (obligation, old, new)."""
    from capybase.intent_graph import (
        IntentEdge, derive_candidate_transforms,
        EDGE_EVOLVED_TO, EDGE_OBLIGATION_AFFECTS, EDGE_MODIFIED_BY)
    from capybase.patch_map.partial import PatchObligation, ObligationState

    edges = [
        IntentEdge(EDGE_OBLIGATION_AFFECTS, "obligation:ob1",
                   "change:c1", tier=1),
        IntentEdge(EDGE_OBLIGATION_AFFECTS, "obligation:ob1",
                   "change:c2", tier=1),
        IntentEdge(EDGE_MODIFIED_BY, "change:c1",
                   "symbol:operator[]", tier=1),
        IntentEdge(EDGE_MODIFIED_BY, "change:c2",
                   "symbol:operator[]", tier=1),
        IntentEdge(EDGE_EVOLVED_TO, "symbol:operator[]",
                   "symbol:at", tier=1, evidence=("l:1",)),
    ]

    def mk(post):
        return PatchObligation(
            obligation_id="ob1", path="src/container.cpp", operation="ADD",
            source_span=(1, 1), target_span=(1, 1), preimage=(),
            postimage=post, state=ObligationState.TRANSPORTED)

    got = derive_candidate_transforms(
        edges, [mk(("    return vec.operator[](idx);",))])
    assert [(t.old_symbol, t.new_symbol) for t in got] == \
        [("operator[]", "at")], got  # exactly one — grounded AND deduped
    # the doctrine holds: no match with identifier chars at either edge
    assert derive_candidate_transforms(
        edges, [mk(("    my_operator[](z)\n    w.operator[]_fast(y)",))]) == []


def test_rr24_30_leg1_unmapped_target_span_does_not_crash_the_build():
    """RR24-30 leg 1 (fails pre-fix): unmapped/file-level obligations
    legally carry target_span=None (patch_map/types declares
    `target_span: Span | None`; the classifier's UNMAPPED leg emits
    exactly that) — the evidence f-string's bare o.target_span[0]
    raised TypeError and killed the WHOLE graph build."""
    from types import SimpleNamespace
    from enum import Enum
    from capybase.intent_graph import build_intent_graph
    from capybase.repair_graph import (RepairGraph, EDGE_OBLIGATION_AFFECTS,
                                       NODE_OBLIGATION, NODE_EDIT)

    class St(Enum):
        TRANSPORTED = "transported"

    g = RepairGraph()
    ob = g.add_node(NODE_OBLIGATION, "OB1")
    ed = g.add_node(NODE_EDIT, "ED1")
    g.add_edge(EDGE_OBLIGATION_AFFECTS, ob, ed)
    o = SimpleNamespace(obligation_id="OB1", operation="insert",
                        path="foo.rs", target_span=None, state=St.TRANSPORTED)
    edges = build_intent_graph(g, obligations=[o])
    ev = [e.evidence[0] for e in edges if e.evidence]
    assert ev == ["obligation OB1 accounts insert at foo.rs unmapped "
                  "as transported"], ev


def test_rr24_30_leg2_preimage_no_longer_pollutes_the_match():
    """RR24-30 leg 2 (fails pre-fix): preimage is the HISTORICAL
    (pre-repair) side — content the candidate replaces, never
    lands. Joining it under postimage let an already-adapted
    obligation (postimage=new_fn, preimage=old_fn) still match its
    old form in pre and emit a PHANTOM adaptation for code that no
    longer exists. post is the replayed channel; pre stands in only
    when the replayed side is silent (RR14-14's shapes hold)."""
    from capybase.intent_graph import (
        IntentEdge, derive_candidate_transforms,
        EDGE_EVOLVED_TO, EDGE_OBLIGATION_AFFECTS, EDGE_MODIFIED_BY)
    from capybase.patch_map.partial import PatchObligation, ObligationState

    edges = [
        IntentEdge(EDGE_OBLIGATION_AFFECTS, "obligation:ob2",
                   "change:c1", tier=1),
        IntentEdge(EDGE_MODIFIED_BY, "change:c1", "symbol:old_fn", tier=1),
        IntentEdge(EDGE_EVOLVED_TO, "symbol:old_fn", "symbol:new_fn",
                   tier=1, evidence=("ledger:1",)),
    ]

    def mk(oid, pre, post):
        return PatchObligation(
            obligation_id=oid, path="src/a.py", operation="REPLACE",
            source_span=(1, 1), target_span=(1, 2), preimage=pre,
            postimage=post, state=ObligationState.TRANSPORTED)

    # victim: post ALREADY adapted; pre carries the historical call
    got = derive_candidate_transforms(
        edges, [mk("ob2", ("old_fn(x);",), ("new_fn(x);",))])
    assert got == []
    # control: the replayed side itself uses the old form — emits
    got2 = derive_candidate_transforms(
        edges, [mk("ob2", ("other(x);",), ("old_fn(x);",))])
    assert [(t.old_symbol, t.new_symbol) for t in got2] == \
        [("old_fn", "new_fn")]
    # RR14-14's insertion shape: pre empty, post carries the call
    got3 = derive_candidate_transforms(
        edges, [mk("ob2", (), ("old_fn(x);",))])
    assert [(t.old_symbol, t.new_symbol) for t in got3] == \
        [("old_fn", "new_fn")]
    # fallback: the replayed side is SILENT — pre still stands in
    got4 = derive_candidate_transforms(
        edges, [mk("ob2", ("old_fn(x);",), ())])
    assert [(t.old_symbol, t.new_symbol) for t in got4] == \
        [("old_fn", "new_fn")]
