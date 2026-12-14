"""P65 (S29-253's M6-C): the TIERED LAZY graph expansion — Tier 0 the
attribution spine, Tier 1 symbol defs/refs, Tier 2 includes/imports +
compile_commands relations, Tier 3 the language-aware frontier (its
constant arrives with the first edge that carries it). Every edge
carries (kind, provenance, tier). A constrained
repair problem never pays the include walk."""

from __future__ import annotations

from capybase.causal_validation import Diagnostic
from capybase.repair_graph import (
    TIER_INCLUDES,
    TIER_SPINE,
    TIER_SYMBOLS,
    build_repair_graph,
    extract_repair_cluster,
)

C_LIB = "def connect(host):\n    return host\n"
C_LIB2 = "def connect(host, port):\n    return host\n"
C_CALLER = "from lib import connect\n\nout = connect('h')\n"


def _texts():
    return {"lib.py": C_LIB2, "caller.py": C_CALLER,
            "helper.py": "def unrelated():\n    pass\n"}


def _targets():
    return {"lib.py": C_LIB, "caller.py": C_CALLER,
            "helper.py": "def unrelated():\n    pass\n"}


def _diag():
    return Diagnostic(tool="py", symbol="connect", path="caller.py",
                      line=3, message="connect() missing 1 required "
                                      "positional argument: 'port'")


def _edit():
    from capybase.repair_graph import CandidateEdit
    return CandidateEdit(id="lib.py:1-1", file="lib.py", span=(1, 1),
                         before="def connect(host):",
                         after="def connect(host, port):",
                         provenance="resolver")


def test_eager_default_builds_every_tier():
    g = build_repair_graph(candidate_texts=_texts(),
                           target_texts=_targets(), edits=[_edit()],
                           new_diagnostics=[_diag()])
    assert g.expanded_tier == TIER_INCLUDES
    includes = g.edges_of("includes")
    assert includes and all(e.tier == TIER_INCLUDES
                            for e in includes)
    # caller.py includes lib.py (the python import resolution)
    assert "lib.py" in g._includes.get("caller.py", set())


def test_lazy_build_stashes_tier2_and_ensures_on_demand():
    g = build_repair_graph(candidate_texts=_texts(),
                           target_texts=_targets(), edits=[_edit()],
                           new_diagnostics=[_diag()], max_tier=1)
    assert g.expanded_tier == TIER_SYMBOLS
    assert g.edges_of("includes") == []      # not built yet
    # the spine and symbol tiers ARE built
    assert g.edges_of("modified_by")
    assert g.edges_of("defines")
    defines = g.edges_of("defines")
    assert all(e.tier == TIER_SYMBOLS for e in defines)
    assert all(e.tier == TIER_SPINE
               for e in g.edges_of("occurs_in"))
    # on demand: the same include edges the eager build would have
    eager = build_repair_graph(candidate_texts=_texts(),
                               target_texts=_targets(),
                               edits=[_edit()],
                               new_diagnostics=[_diag()])
    g.ensure_include_tier()
    assert g.expanded_tier == TIER_INCLUDES
    assert {(e.src.key, e.dst.key) for e in g.edges_of("includes")} == \
        {(e.src.key, e.dst.key) for e in eager.edges_of("includes")}
    # monotone: a second ensure is a no-op (no duplicate edges)
    n = len(g.edges)
    g.ensure_include_tier()
    assert len(g.edges) == n


def test_constrained_problem_never_pays_the_include_walk():
    """The constraint stop: a cluster with attributed edits (the
    problem is constrained) extracts fine at Tier 1 — the graph stays
    unexpanded."""
    g = build_repair_graph(candidate_texts=_texts(),
                           target_texts=_targets(), edits=[_edit()],
                           new_diagnostics=[_diag()], max_tier=1)
    cluster = extract_repair_cluster(g, "D0:caller.py:connect",
                                     candidate_texts=_texts())
    assert cluster is not None and cluster.edits   # constrained
    assert g.expanded_tier == TIER_SYMBOLS         # never expanded


def test_unconstrained_problem_expands_and_re_extracts():
    """The fallback: with NO attributed edits the spine leaves the
    problem unconstrained — Tier 2's include walk brings the change
    sites within distance and the re-extraction finds them."""
    # a caller whose include chain reaches lib.py; NO diagnostic
    # mention of the edited symbol beyond the include distance
    texts = {"lib.py": C_LIB2, "mid.py": "from lib import connect\n",
             "leaf.py": "from mid import connect\n\nrun()\n"}
    targets = {"lib.py": C_LIB, "mid.py": texts["mid.py"],
               "leaf.py": texts["leaf.py"]}
    diag = Diagnostic(tool="py", symbol="run", path="leaf.py", line=3,
                      message="run failed")
    g = build_repair_graph(candidate_texts=texts, target_texts=targets,
                           edits=[_edit()], new_diagnostics=[diag],
                           max_tier=1)
    cluster = extract_repair_cluster(g, "D0:leaf.py:run",
                                     candidate_texts=texts)
    unconstrained = cluster is None or not cluster.edits
    # RR49-18: the arm is TAKEN (probed: the tier-1 extraction finds
    # no edits on this shape) — pinned, so the fallback leg can never
    # silently disarm
    assert unconstrained, "the fixture must leave the problem unconstrained"
    if unconstrained and g.expanded_tier < TIER_INCLUDES:
        g.ensure_include_tier()
        cluster = extract_repair_cluster(g, "D0:leaf.py:run",
                                         candidate_texts=texts)
    # after the fallback the graph is expanded; a Tier-2-extracted
    # cluster sees the include chain leaf -> mid -> lib
    assert g.expanded_tier == TIER_INCLUDES
    if unconstrained:
        assert cluster is not None and cluster.edits, \
            "the include walk must recover the change site"


def test_compile_units_edges_carry_tier2_provenance():
    g = build_repair_graph(candidate_texts=_texts(),
                           target_texts=_targets(), edits=[_edit()],
                           new_diagnostics=[_diag()],
                           compile_units={"lib.py": "helper.py"})
    edges = [e for e in g.edges if e.kind == "compiles_in"]
    assert len(edges) == 1
    e = edges[0]
    assert e.src.key == "lib.py" and e.dst.key == "helper.py"
    assert e.tier == TIER_INCLUDES
    assert "compile_commands" in e.provenance


def test_lazy_stash_preserves_compile_units():
    """The S29-281 review's find: the lazy stash dropped the
    compile-units map — a lazy-built graph with compile_units and a
    later ensure_include_tier must produce the COMPILES_IN edges the
    eager build would have."""
    g = build_repair_graph(candidate_texts=_texts(),
                           target_texts=_targets(), edits=[_edit()],
                           new_diagnostics=[_diag()], max_tier=1,
                           compile_units={"lib.py": "helper.py"})
    assert g.edges_of("compiles_in") == []      # stashed, not dropped
    g.ensure_include_tier()
    edges = [e for e in g.edges if e.kind == "compiles_in"]
    assert len(edges) == 1
    assert edges[0].src.key == "lib.py"
    assert edges[0].dst.key == "helper.py"
    assert "compile_commands" in edges[0].provenance


def test_language_for_tracks_parser_coverage():
    """repair_graph's extension table was a hand copy already behind the
    parser's catalog: .tsx/.mjs/.hh read as "text", so those files got
    no entity, reference or include edge in the repair arc. The table is
    filled from the parser's extension map — the way the cross-commit
    guardian fills its own — so the arc tracks parser coverage by
    construction."""
    from capybase.repair_graph import language_for

    assert language_for("app.tsx") == "typescript"
    assert language_for("loader.mjs") == "javascript"
    assert language_for("util.hh") == "cpp"
    assert language_for("notes.txt") == "text"    # unknown ext → text


def test_tier_constants_order_the_ladder():
    assert TIER_SPINE < TIER_SYMBOLS < TIER_INCLUDES
