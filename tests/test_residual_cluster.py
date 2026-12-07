"""M8 / RP5 (S29-313b, M8-E): multi-file residual clusters — P64's
coalescing generalized to the plan's residuals. The strong link is
the shared PROVEN old symbol; path co-location is NOT a family link
(S29-279's rule, pinned here at plan scale); the seven content
classes are the resolver unit's bounded evidence.
"""

from __future__ import annotations

import pytest

from capybase.evolution import (
    MEMBER_REPLACEMENT,
    EvolutionRelation,
)
from capybase.patch_map.partial import (
    ObligationState,
    PatchObligation,
)
from capybase.repair_graph import CandidateEdit, build_repair_graph
from capybase.replay_plan import build_replay_plan
from capybase.residual_cluster import build_residual_clusters


def _rel(old="send", new="send_v2", owner="Sender", proven=True):
    lines = [f"compiler suggested '{new}' for '{old}'"]
    if proven:
        lines += [f"'{old}' is absent from the candidate",
                  f"'{new}' is defined in the candidate"]
    return EvolutionRelation(
        old=old, new=new, kind=MEMBER_REPLACEMENT, owner=owner,
        evidence=tuple(lines), applicability=())


def _ob(oid, path, preimage, op="MODIFY", span=(4, 4)):
    return PatchObligation(
        obligation_id=oid, path=path, operation=op,
        source_span=span, target_span=span,
        preimage=tuple(preimage), postimage=tuple(preimage),
        state=ObligationState.RESOLVED_RESIDUAL,
        replacement=tuple(preimage))


def _caller(oid, path, n):
    # the member shape (the golden case): Sender.send is the stale
    # API, Sender().send(n) the stale call
    return _ob(oid, path,
               ("from manager import Sender", "",
                f"def c{n}():", f"    return Sender().send({n})"))


def _three_callers_plan(**kwargs):
    """The draft's shape: one API evolution, stale callers in three
    DIFFERENT files — the send(x) -> send_v2(x, opts) cluster."""
    obligations = [_caller("O1", "net_a.py", 1),
                   _caller("O2", "net_b.py", 2),
                   _caller("O3", "net_c.py", 3)]
    plan = build_replay_plan(obligations, source_commit="cafe",
                             target_tree="tree1", **kwargs)
    assert plan is not None
    return plan, obligations


def _graph():
    edit = CandidateEdit(
        id="E1", file="manager.py", span=(2, 3),
        before="    def send(self, x):",
        after="    def send_v2(self, x, opts):")
    texts = {
        "manager.py": ("class Sender:\n"
                       "    def send_v2(self, x, opts):\n"
                       "        return x\n"),
    }
    for path, n in (("net_a.py", 1), ("net_b.py", 2),
                    ("net_c.py", 3)):
        texts[path] = ("from manager import Sender\n"
                       "\n"
                       f"def c{n}():\n"
                       f"    return Sender().send({n})\n")
    return build_repair_graph(candidate_texts=texts,
                              target_texts=dict(texts),
                              edits=[edit])


def test_shared_symbol_across_files_coalesces_into_one_cluster():
    plan, obligations = _three_callers_plan()
    clusters = build_residual_clusters(plan, obligations,
                                       relations=[_rel()])
    assert len(clusters) == 1
    c = clusters[0]
    assert c.obligation_ids == ["O1", "O2", "O3"]
    assert c.files == ["net_a.py", "net_b.py", "net_c.py"]
    assert c.evolution == [("send", "send_v2", _rel().evidence)]
    assert c.callers == [("net_a.py", (4, 4)), ("net_b.py", (4, 4)),
                         ("net_c.py", (4, 4))]


def test_the_seven_content_classes():
    # a fourth, NON-resident obligation in net_a.py (transported) —
    # the related-replay-obligations context
    obligations = [_caller("O1", "net_a.py", 1),
                   _caller("O2", "net_b.py", 2),
                   _caller("O3", "net_c.py", 3),
                   _ob("O4", "net_a.py",
                       ("from manager import Sender", "",
                        "def c1():",
                        "    return Sender().send_v2(1, None)"))]
    plan = build_replay_plan(
        obligations, source_commit="cafe", target_tree="tree1",
        transport_ops={"O4": {"file": "net_a.py", "span": (4, 4),
                              "content": (
                                  "    return Sender().send_v2("
                                  "1, None)",)}})
    assert plan is not None
    clusters = build_residual_clusters(plan, obligations,
                                       relations=[_rel()],
                                       graph=_graph())
    assert len(clusters) == 1
    c = clusters[0]
    # 1. declarations — the new form's site in the symbol tier
    assert c.declarations == [("manager.py", "send_v2")]
    # 2. definitions — the new member's owning ENTITY (the golden
    #    case's 'DatabaseManager' slot; never a file path)
    assert c.definitions == [("Sender", "send_v2")]
    # 3. callers — the stale-call sites (the three residuals only;
    #    the transported O4 is NOT a caller)
    assert len(c.callers) == 3
    # 4. imports/includes — every importer of the new form's home
    assert c.imports == [("net_a.py", "send_v2"),
                         ("net_b.py", "send_v2"),
                         ("net_c.py", "send_v2")]
    # 5. mapped regions — the members' span correspondences
    assert c.mapped_regions == [
        ("net_a.py", (4, 4), (4, 4)),
        ("net_b.py", (4, 4), (4, 4)),
        ("net_c.py", (4, 4), (4, 4))]
    # 6. evolution relations
    assert c.evolution == [("send", "send_v2", _rel().evidence)]
    # 7. related replay obligations — the transported co-resident
    assert c.related_obligations == ["O4"]
    # the plan's own reasons ride, one per member
    assert set(c.reasons) == {"O1", "O2", "O3"}


def test_path_colocation_is_not_a_family_link():
    obligations = [
        _ob("P1", "same.py", ("import os", "os.rename('a', 'b')")),
        _ob("P2", "same.py", ("import os", "os.remove('x')")),
    ]
    plan = build_replay_plan(obligations, source_commit="c0",
                             target_tree="t0")
    assert plan is not None
    clusters = build_residual_clusters(plan, obligations,
                                       relations=[_rel()])
    # same file, no shared symbol: TWO clusters, never one
    assert len(clusters) == 2
    assert all(len(c.obligation_ids) == 1 for c in clusters)
    # the other residual is a fellow cluster's member, not this
    # cluster's context (related obligations are non-residents only)
    assert all(c.related_obligations == [] for c in clusters)


def test_isolated_residual_stands_as_a_singleton():
    plan, obligations = _three_callers_plan()
    obligations = obligations + [
        _ob("L1", "lonely.py", ("x = 1", "y = 2"))]
    plan = build_replay_plan(obligations, source_commit="cafe",
                             target_tree="tree1")
    assert plan is not None
    clusters = build_residual_clusters(plan, obligations,
                                       relations=[_rel()])
    # every residual obligation lands in exactly one cluster —
    # never dropped, never doubled
    flat = sorted(m for c in clusters for m in c.obligation_ids)
    assert flat == ["L1", "O1", "O2", "O3"]
    lonely = next(c for c in clusters
                  if c.obligation_ids == ["L1"])
    assert lonely.files == ["lonely.py"]
    assert lonely.callers == []          # not symbol-attributed
    assert lonely.mapped_regions == [("lonely.py", (4, 4), (4, 4))]
    assert lonely.evolution == []
    assert lonely.declarations == []
    assert "L1" in lonely.reasons


def test_unsupported_joins_by_symbol_with_its_reason():
    obligations = [
        _ob("U1", "net_u.py",
            ("from manager import Sender", "", "def u():",
             "    return Sender().send(4)"), op="RENAME"),
    ]
    plan = build_replay_plan(obligations, source_commit="cafe",
                             target_tree="tree1")
    assert plan is not None
    assert len(plan.residuals) == 1
    clusters = build_residual_clusters(plan, obligations,
                                       relations=[_rel()])
    assert len(clusters) == 1
    assert clusters[0].obligation_ids == ["U1"]
    assert clusters[0].reasons["U1"].startswith(
        "operation kind RENAME")


def test_resolved_symbol_neighbor_rides_as_context():
    obligations = _three_callers_plan()[1] + [
        _ob("R1", "elsewhere.py",
            ("from manager import Sender", "", "def r():",
             "    return Sender().send(0)"))]
    plan = build_replay_plan(obligations, source_commit="cafe",
                             target_tree="tree1",
                             resolved_oids=["R1"])
    plan = build_replay_plan(obligations, source_commit="cafe",
                             target_tree="tree1",
                             resolved_oids=["R1"])
    assert plan is not None
    clusters = build_residual_clusters(plan, obligations,
                                       relations=[_rel()])
    assert len(clusters) == 1
    # the resolved obligation is NOT a member but IS context — via
    # the shared symbol, not the file (its file is nowhere in the
    # cluster)
    assert "R1" not in clusters[0].obligation_ids
    assert clusters[0].related_obligations == ["R1"]


def test_unproven_relation_never_links():
    plan, obligations = _three_callers_plan()
    clusters = build_residual_clusters(
        plan, obligations, relations=[_rel(proven=False)])
    # the evidence bar: an unproven relation is a hypothesis, not a
    # strong link — three singletons, no evolution evidence
    assert len(clusters) == 3
    assert all(len(c.obligation_ids) == 1 for c in clusters)
    assert all(c.evolution == [] for c in clusters)
    assert all(c.callers == [] for c in clusters)


def test_word_boundary_symbol_reference():
    obligations = [
        _ob("W1", "near.py", ("", "", "def n():",
                              "    note = sender_note(1)")),
        _ob("W2", "hit.py", ("", "", "def h():", "    y = send(1)")),
        _ob("W3", "hit2.py", ("", "", "def j():", "    z = send(2)")),
    ]
    plan = build_replay_plan(obligations, source_commit="c0",
                             target_tree="t0")
    assert plan is not None
    clusters = build_residual_clusters(plan, obligations,
                                       relations=[_rel()])
    w1 = next(c for c in clusters if "W1" in c.obligation_ids)
    # 'sender_note' is not a stale 'send' call (the S29-273 word
    # boundary) — W1 stands alone, W2+W3 coalesce
    assert w1.obligation_ids == ["W1"]
    assert w1.callers == []
    pair = [c for c in clusters if "W1" not in c.obligation_ids]
    assert len(pair) == 1
    assert pair[0].obligation_ids == ["W2", "W3"]


def test_malformed_plan_raises_loudly():
    # a plan claiming RESIDUAL without its reason entry violates
    # RP2's contract — the cluster builder surfaces it instead of
    # propagating a silent empty reason
    plan, obligations = _three_callers_plan()
    plan.residuals = [r for r in plan.residuals
                      if r.obligation_id != "O1"]
    with pytest.raises(KeyError):
        build_residual_clusters(plan, obligations,
                                relations=[_rel()])


def test_transitive_closure_of_the_strong_link():
    # A~B via foo, B~C via bar — A and C share nothing DIRECTLY,
    # yet one cluster (P64's union semantics: transitive, and a
    # member twice-linked is still one member); D stays a singleton
    obligations = [
        _ob("A", "fa.py", ("", "", "def a():", "    return foo(1)")),
        _ob("B", "fb.py", ("", "", "def b():",
                           "    return foo(2) + bar(3)")),
        _ob("C", "fc.py", ("", "", "def c():", "    return bar(4)")),
        _ob("D", "fd.py", ("", "", "def d():", "    return baz(5)")),
    ]
    plan = build_replay_plan(obligations, source_commit="c0",
                             target_tree="t0")
    assert plan is not None
    clusters = build_residual_clusters(
        plan, obligations,
        relations=[_rel(old="foo", new="foo2", owner="Alpha"),
                   _rel(old="bar", new="bar2", owner="")])
    assert len(clusters) == 2
    big = next(c for c in clusters
               if len(c.obligation_ids) == 3)
    assert big.obligation_ids == ["A", "B", "C"]
    # both symbols' relations ride; the ownerless relation (a
    # module-level evolution) contributes no definitions pair
    assert big.evolution == [
        ("bar", "bar2", _rel(old="bar", new="bar2").evidence),
        ("foo", "foo2", _rel(old="foo", new="foo2").evidence)]
    assert big.definitions == [("Alpha", "foo2")]
    assert len(big.callers) == 3
    singleton = next(c for c in clusters
                     if c.obligation_ids == ["D"])
    assert singleton.evolution == []


def test_ambiguity_two_new_forms_one_old_symbol():
    # foo->bar AND foo->baz both proven: the cluster never collapses
    # the ambiguity (RP1's LIST doctrine) — both candidates ride the
    # evolution section and the resolver chooses
    obligations = [
        _ob("M1", "f1.py", ("", "", "def m():", "    return foo(1)")),
        _ob("M2", "f2.py", ("", "", "def n():", "    return foo(2)")),
    ]
    plan = build_replay_plan(obligations, source_commit="c0",
                             target_tree="t0")
    assert plan is not None
    clusters = build_residual_clusters(
        plan, obligations,
        relations=[_rel(old="foo", new="bar"),
                   _rel(old="foo", new="baz")])
    assert len(clusters) == 1
    assert clusters[0].evolution == [
        ("foo", "bar", _rel(old="foo", new="bar").evidence),
        ("foo", "baz", _rel(old="foo", new="baz").evidence)]


def test_rr16_08_operator_symbols_are_used_symbols():
    """RR16-08: \\b after a punctuation-terminated symbol (operator+,
    operator==, ~Foo) demands a word-char transition that never comes —
    'a.operator+(b)' failed _uses_symbol (probe pre-fix: False), so
    operator refactor residuals never coalesced. Lookarounds carry the
    S29-273 doctrine (send never matches sender) without the boundary
    demand."""
    from capybase.residual_cluster import _uses_symbol

    assert _uses_symbol(["Matrix res = a.operator+(b);"], "operator+")
    assert _uses_symbol(["bool operator==(const T&) const;"], "operator==")
    assert _uses_symbol(["v = x.operator[](0);"], "operator[]")
    assert _uses_symbol(["p->~Foo();"], "~Foo")
    # the sender doctrine survives the lookaround swap
    assert _uses_symbol(["foo();"], "foo")
    assert not _uses_symbol(["sender();"], "send")
    assert not _uses_symbol(["foobar();"], "foo")


def test_an_operator_tailed_symbol_is_not_the_start_of_a_longer_operator():
    """The plan's symbol boundary, at this seat too: operator+ is not
    found inside operator+= or operator++, and operator-> not inside
    operator->*. The plain lookaround found it there, and a residual
    whose preimage mentioned only the longer operator stood in the
    cluster of every relation proven for the shorter one."""
    from capybase.residual_cluster import _uses_symbol

    assert not _uses_symbol(["auto x = a.operator+=(b);"], "operator+")
    assert not _uses_symbol(["auto x = a.operator++();"], "operator+")
    assert not _uses_symbol(["auto p = a.operator->*(m);"], "operator->")
    assert _uses_symbol(["auto x = a.operator+(b);"], "operator+")
    assert _uses_symbol(["bool operator==(const V&) const;"], "operator==")
    # a word-tailed symbol keeps the plain boundary
    assert _uses_symbol(["foo = 1;"], "foo")
    assert not _uses_symbol(["foobar();"], "foo")


def test_a_residual_of_a_longer_operator_stands_out_of_the_shorter_ones_cluster():
    """A relation is proven for operator+. A residual whose preimage
    mentions operator+= only is not a stale use of it, and does not
    coalesce with one that is."""
    obligations = [
        _ob("L1", "long.py", ("", "", "def l():", "    x = a.operator+=(b)")),
        _ob("S1", "short.py", ("", "", "def s():", "    y = a.operator+(b)")),
    ]
    plan = build_replay_plan(obligations, source_commit="c0",
                             target_tree="t0")
    assert plan is not None
    clusters = build_residual_clusters(
        plan, obligations,
        relations=[_rel(old="operator+", new="add", owner="Vec")])
    by_id = {c.obligation_ids[0]: c for c in clusters
             if len(c.obligation_ids) == 1}
    assert sorted(c.obligation_ids for c in clusters) == [["L1"], ["S1"]]
    assert by_id["L1"].callers == [] and by_id["L1"].evolution == []
    assert by_id["S1"].callers == [("short.py", (4, 4))]


def test_rr21_31_declarations_are_a_sorted_deduplicated_union():
    """RR21-31 (fails pre-fix): declarations was the ONE section
    built by in-place extend() — ordered by SYMBOL iteration rather
    than (file, symbol) tuple order (probe pre-fix on a coalesced
    cluster: [('z_file.py', 'alpha_sym'), ('a_file.py',
    'zeta_sym')] — non-canonical), violating the builder's own
    contract ('Deterministic: every section is a sorted,
    deduplicated union') and the serializers hashing these
    sections. Same set-then-sorted law as every sibling now."""
    from capybase.repair_graph import CandidateEdit, build_repair_graph
    edits = [
        CandidateEdit(id="E1", file="z_file.py", span=(1, 1),
                      before="def old_a():", after="def alpha_sym():"),
        CandidateEdit(id="E2", file="a_file.py", span=(1, 1),
                      before="def old_z():", after="def zeta_sym():"),
    ]
    graph = build_repair_graph(
        candidate_texts={"z_file.py": "def alpha_sym():\n    pass\n",
                         "a_file.py": "def zeta_sym():\n    pass\n"},
        target_texts={}, edits=edits, new_diagnostics=[])
    obs = [_ob("O1", "net_a.py",
               ("use old_s1() and old_s2()", "", "t")),
           _ob("O2", "net_b.py",
               ("use old_s1() and old_s2()", "", "t"))]
    plan = build_replay_plan(obs, source_commit="c", target_tree="t")
    rels = [_rel(old="old_s1", new="alpha_sym", owner="A", proven=True),
            _rel(old="old_s2", new="zeta_sym", owner="B", proven=True)]
    clusters = build_residual_clusters(plan, obs, relations=rels,
                                       graph=graph)
    assert len(clusters) == 1
    c = clusters[0]
    # canonical tuple order — file-first, NOT symbol-iteration order
    assert c.declarations == [("a_file.py", "zeta_sym"),
                              ("z_file.py", "alpha_sym")]
    assert c.declarations == sorted(set(c.declarations))


def test_rr24_09_clusters_scope_to_the_supplied_obligations():
    """RR24-09, leg 1 (fails pre-fix): residual_ids came straight
    from plan.obligation_states while by_id came from the caller's
    obligations iterable — a state whose obligation was not supplied
    (a solver-filtered candidate list, a deserialized plan) hit
    by_id[oid].preimage with a KeyError out of the symbols_of
    comprehension, aborting the rung-5 coalescing (probe pre-fix:
    KeyError 'o_extra'). The cluster is now scoped to the caller's
    corpus. LEG 2 REJECTED on the module's own law: the docstring
    says 'a missing reason RAISES here rather than propagating a
    silent drop' (RP2's contract) — the blueprint's
    reason_of.get(m, 'residual obligation') default would launder
    exactly the silent drop that law exists to prevent; the raise
    is frozen as the contract."""
    from capybase.replay_plan import (ReplayObligationState,
                                      ReplayPlan, ReplayResidual)
    from capybase.residual_cluster import build_residual_clusters

    class O:
        def __init__(self, oid, path="a.py"):
            self.obligation_id = oid
            self.path = path
            self.preimage = "x"
            self.source_span = (1, 1)
            self.target_span = (1, 1)

    plan = ReplayPlan(source_commit="c1", target_tree="t1")
    plan.obligation_states["o_extra"] = \
        ReplayObligationState.UNSUPPORTED
    plan.obligation_states["o1"] = ReplayObligationState.RESIDUAL
    plan.residuals.append(ReplayResidual("o1", "reason one"))
    plan.residuals.append(ReplayResidual("o_extra", "reason two"))
    clusters = build_residual_clusters(       # pre-fix: KeyError
        plan, obligations=[O("o1")])
    assert [c.obligation_ids for c in clusters] == [["o1"]]
    assert clusters[0].reasons == {"o1": "reason one"}

    # leg 2, the contract freeze (green both sides, honestly
    # labeled): a supplied residual WITHOUT its reason still raises
    plan2 = ReplayPlan(source_commit="c1", target_tree="t1")
    plan2.obligation_states["o1"] = ReplayObligationState.RESIDUAL
    import pytest
    with pytest.raises(KeyError):
        build_residual_clusters(plan2, obligations=[O("o1")])
