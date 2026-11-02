"""P32 (S29-235): the diagnostic -> impact graph — the repair arc's
attribution layer. The duckdb-0100 shape as the golden synthetic: a
rename edit in one file, the break in another, the graph naming why.
"""

from __future__ import annotations

from capybase.causal_validation import Diagnostic
from capybase.repair_graph import (
    CandidateEdit,
    EDGE_DEFINES,
    EDGE_DIAGNOSTIC_MENTIONS,
    EDGE_INCLUDES,
    EDGE_MAPPED_FROM,
    EDGE_MODIFIED_BY,
    EDGE_OBLIGATION_AFFECTS,
    EDGE_OCCURS_IN,
    EDGE_REFERENCES,
    build_repair_graph,
    edits_from_diffs,
    language_for,
)

# ---------------------------------------------------------------------------
# The duckdb-0100 shape (python rendering): the candidate renames a
# method in manager.py; the stale caller in caller.py breaks.
# ---------------------------------------------------------------------------

T_MANAGER = (
    "class DatabaseManager:\n"
    "    def HasDefaultDatabase(self):\n"
    "        return 'default'\n"
    "    def ListDatabases(self):\n"
    "        return []\n"
)
C_MANAGER = (
    "class DatabaseManager:\n"
    "    def GetDefaultDatabase(self):\n"
    "        return 'default'\n"
    "    def ListDatabases(self):\n"
    "        return []\n"
)
T_CALLER = C_CALLER = (
    "from manager import DatabaseManager\n"
    "\n"
    "def describe(m):\n"
    "    return m.HasDefaultDatabase()\n"
)

MANAGER_EDIT = CandidateEdit(
    id="manager.py:2-2", file="manager.py", span=(2, 2),
    before="    def HasDefaultDatabase(self):",
    after="    def GetDefaultDatabase(self):",
    provenance="resolver", obligation_ids=("PC-1",),
)


def _duckdb_graph(**kw):
    texts = {"manager.py": C_MANAGER, "caller.py": C_CALLER}
    targets = {"manager.py": T_MANAGER, "caller.py": T_CALLER}
    diag = Diagnostic(
        tool="gcc", message="'DatabaseManager' has no member "
        "'HasDefaultDatabase'; did you mean 'GetDefaultDatabase'?",
        symbol="HasDefaultDatabase", path="caller.py", line=4)
    defaults = dict(candidate_texts=texts, target_texts=targets,
                    edits=[MANAGER_EDIT], new_diagnostics=[diag])
    defaults.update(kw)
    return build_repair_graph(**defaults), diag


def test_duckdb_shape_attributes_the_rename_edit():
    """The chain: the diagnostic mentions HasDefaultDatabase and the
    SUGGESTED GetDefaultDatabase; manager.py defines both the class and
    the new method; the edit MODIFIES that definition; caller.py (the
    diagnostic's file) IMPORTS manager.py. The rename edit must rank
    FIRST with every hop named."""
    g, diag = _duckdb_graph()
    dkey = f"D0:caller.py:{diag.symbol}"
    assert g.symbols_mentioned_by(dkey) >= {"HasDefaultDatabase",
                                            "GetDefaultDatabase",
                                            "DatabaseManager"}
    attrs = g.attribute(dkey)
    assert attrs, "no attribution at all"
    top = attrs[0]
    assert top.edit == "manager.py:2-2"
    joined = " | ".join(top.reasons)
    assert "MODIFIES" in joined          # the direct edit->symbol hop
    assert "DEFINES" in joined           # the file->symbol hop
    assert "INCLUDES" in joined          # caller.py imports manager.py
    # the obligation link rides the edit (P32's anchor for the arc)
    assert g.obligations_for("manager.py:2-2") == ["PC-1"]


def test_decoy_file_loses_to_definition_evidence():
    """A decoy file carrying the same symbol TEXT (a reference, not a
    definition, no include link) must not outrank — or tie — the real
    definition/edit when both were edited."""
    decoy = "from manager import DatabaseManager\nDECOY = DatabaseManager\n"
    decoy_edit = CandidateEdit(
        id="decoy.py:2-2", file="decoy.py", span=(2, 2),
        before="DECOY = 1", after="DECOY = DatabaseManager",
        provenance="resolver")
    g, diag = _duckdb_graph(
        candidate_texts={"manager.py": C_MANAGER, "caller.py": C_CALLER,
                         "decoy.py": decoy},
        target_texts={"manager.py": T_MANAGER, "caller.py": T_CALLER,
                      "decoy.py": "DECOY = 1\n"},
        edits=[MANAGER_EDIT, decoy_edit])
    attrs = g.attribute(f"D0:caller.py:{diag.symbol}")
    assert attrs[0].edit == "manager.py:2-2"
    assert attrs[0].score > sum(a.score for a in attrs[1:])
    assert all("decoy" not in a.edit for a in attrs[:1])


def test_include_edge_connects_header_to_tu():
    """The C shape: util.h defines helper(); main.c includes it; the
    edit lands in util.h; the diagnostic fires in main.c."""
    util_h = "int helper(int v);\n"
    util_h_edited = "long helper(long v);\n"
    main_c = '#include "util.h"\nint run(void) { return helper(1); }\n'
    edit = CandidateEdit(id="util.h:1-1", file="util.h", span=(1, 1),
                         before=util_h.strip(), after=util_h_edited.strip(),
                         provenance="patch_map_transport")
    diag = Diagnostic(tool="gcc",
                      message="implicit declaration of function 'helper'",
                      symbol="helper", path="main.c", line=2)
    g = build_repair_graph(
        candidate_texts={"util.h": util_h_edited, "main.c": main_c},
        target_texts={"util.h": util_h, "main.c": main_c},
        edits=[edit], new_diagnostics=[diag])
    # the include edge exists and is queryable
    inc = g.edges_of(EDGE_INCLUDES)
    assert any(e.src.key == "main.c" and e.dst.key == "util.h" for e in inc)
    assert "util.h" in g.files_defining("helper")
    assert "main.c" in g.files_including("util.h")
    attrs = g.attribute("D0:main.c:helper")
    assert attrs and attrs[0].edit == "util.h:1-1"
    assert "INCLUDES" in " | ".join(attrs[0].reasons)


def test_transitive_include_chain_attributes_depth2():
    """The C/C++ reality: main.c includes mid.h includes util.h. A util.h
    edit must attribute for a main.c diagnostic through the TRANSITIVE
    chain (the review's catch: the first walk went down the include
    graph and never reached the TU)."""
    util_t, util_c = "int helper(int v);\n", "long helper(long v);\n"
    mid_h = '#include "util.h"\n'
    main_c = '#include "mid.h"\nint run(void) { return helper(1); }\n'
    edit = CandidateEdit(id="util.h:1-1", file="util.h", span=(1, 1),
                         before=util_t.strip(), after=util_c.strip(),
                         provenance="patch_map_transport")
    diag = Diagnostic(tool="gcc",
                      message="implicit declaration of function 'helper'",
                      symbol="helper", path="main.c", line=2)
    g = build_repair_graph(
        candidate_texts={"util.h": util_c, "mid.h": mid_h, "main.c": main_c},
        target_texts={"util.h": util_t, "mid.h": mid_h, "main.c": main_c},
        edits=[edit], new_diagnostics=[diag])
    assert g.files_including("util.h") == {"mid.h", "main.c"}
    attrs = g.attribute("D0:main.c:helper")
    assert attrs and attrs[0].edit == "util.h:1-1"
    assert "INCLUDES" in " | ".join(attrs[0].reasons)


def test_modified_by_requires_span_overlap():
    """An edit far from any definition adds no modified_by edge; the
    overlapping one does."""
    g, _ = _duckdb_graph(
        edits=[CandidateEdit(id="manager.py:99-99", file="manager.py",
                             span=(99, 99), before="x", after="y",
                             provenance="resolver")])
    assert g.symbols_modified_by("manager.py:99-99") == set()
    g2, _ = _duckdb_graph()
    mods = g2.symbols_modified_by("manager.py:2-2")
    assert {"GetDefaultDatabase", "HasDefaultDatabase",
            "DatabaseManager"} <= mods


def test_residual_and_obligation_nodes_land():
    from types import SimpleNamespace as NS

    g, _ = _duckdb_graph(obligations=[NS(id="PC-1", path="manager.py")],
                         residuals=[NS(change_id="t:0", path="manager.py")])
    assert any(e.kind == EDGE_MAPPED_FROM for e in g.edges)
    # obligation PC-1 affects the edit AND names its file
    aff = [e for e in g.edges if e.kind == EDGE_OBLIGATION_AFFECTS]
    assert any(e.src.key == "PC-1" and e.dst.key == "manager.py:2-2"
               for e in aff)
    assert any(e.src.key == "PC-1" and e.dst.key == "manager.py" for e in aff)


def test_edge_vocabulary_and_provenance_present():
    g, _ = _duckdb_graph()
    kinds = {e.kind for e in g.edges}
    assert {EDGE_DEFINES, EDGE_REFERENCES, EDGE_INCLUDES,
            EDGE_DIAGNOSTIC_MENTIONS, EDGE_OCCURS_IN,
            EDGE_MODIFIED_BY} <= kinds
    assert all(e.provenance for e in g.edges), \
        "every edge must explain itself"


def test_edits_from_diffs_derives_hunks():
    edits = edits_from_diffs(
        {"manager.py": T_MANAGER, "caller.py": T_CALLER},
        {"manager.py": C_MANAGER, "caller.py": C_CALLER})
    assert [e.file for e in edits] == ["manager.py"]  # caller unchanged
    e = edits[0]
    assert e.span == (2, 2)
    assert "HasDefaultDatabase" in e.before
    assert "GetDefaultDatabase" in e.after
    # derived edits still attribute: same graph, same top answer
    g, diag = _duckdb_graph(edits=edits)
    attrs = g.attribute(f"D0:caller.py:{diag.symbol}")
    assert attrs[0].edit == e.id


def test_language_for_paths():
    assert language_for("a/b.py") == "python"
    assert language_for("x/Util.cpp") == "cpp"
    assert language_for("h.h") == "c"
    assert language_for("odd.zx") == "text"


def test_rr16_59_lazy_tier2_jit_expands_on_the_read_path():
    """RR16-59: build_repair_graph(max_tier=TIER_SYMBOLS) stashes the
    include inputs pending — but files_including (the include tier's
    READ path: attribution and cluster extraction both route through
    it) never expanded them, so in lazy mode _included_by was
    permanently empty and include-based causal attribution failed on
    100% of lazy builds (probe pre-fix: files_including('core.h')
    == set() with engine.h/main.cpp both including it). The query
    JIT-expands now; and the walk is a true BFS (deque popleft) —
    the old LIFO pop walked one deep chain first and the 64-node
    bound could bite before depth-1 sibling includers were visited."""
    from capybase.repair_graph import (
        TIER_INCLUDES, TIER_SYMBOLS, build_repair_graph,
    )

    texts = {
        "core.h": "int core(void);\n",
        "engine.h": '#include "core.h"\nint engine(void);\n',
        "main.cpp": '#include "engine.h"\nint main() { return core(); }\n',
    }
    g = build_repair_graph(candidate_texts=texts, target_texts={},
                           edits=[], new_diagnostics=[],
                           max_tier=TIER_SYMBOLS)
    assert g._tier2_pending is not None      # genuinely lazy
    # the victim: the read path JIT-expands and answers (pre-fix: [])
    assert sorted(g.files_including("core.h")) == \
        ["engine.h", "main.cpp"]
    assert g.expanded_tier == TIER_INCLUDES
    # BFS depth: max_depth=1 keeps the direct includer only
    assert sorted(g.files_including("core.h", max_depth=1)) == \
        ["engine.h"]
    # idempotent on repeat
    assert sorted(g.files_including("core.h")) == \
        ["engine.h", "main.cpp"]

    # THE TIER CONTRACT (the final gate's catch): the IN-MODULE lazy
    # readers (attribution's include_link, the constrained
    # extraction's DEFINES-distance leg) opt OUT — a constrained
    # Tier-1 run never pays the include walk (the never-pays pin);
    # the spine's unconstrained escalation (ensure + re-extract) is
    # what materializes the links.
    g2 = build_repair_graph(candidate_texts=texts, target_texts={},
                            edits=[], new_diagnostics=[],
                            max_tier=TIER_SYMBOLS)
    assert g2._tier2_pending is not None
    assert g2.files_including("core.h", expand=False) == set()
    assert g2._tier2_pending is not None      # still lazy, still free


def test_rr20_80_include_resolution_is_seed_independent():
    """RR20-80 (a determinism freeze — the pre-fix flake is
    PROCESS-seeded, not fixture-seeded): the basename fallback
    iterated the raw file SET, so with same-stem files in different
    dirs the linked file depended on PYTHONHASHSEED — probed live
    across subprocesses pre-fix: seed 0 resolved 'metrics' to
    src/api/metrics.py, seed 1 to src/telemetry/metrics.py, the
    include-tier graph topology diverging across identical runs.
    The lexicographically-first match is now the deterministic
    winner at every seed."""
    from capybase.repair_graph import _resolve_include
    files = {
        "src/telemetry/metrics.py", "src/api/metrics.py", "main.py",
        "src/utils.py", "tests/utils.py", "lib/core/runner.rs",
        "include/util.h",
    }
    # the deterministic winner: the lexicographically-first same-stem
    # match (api < telemetry), stable however the set is built
    assert _resolve_include("metrics", files) == "src/api/metrics.py"
    rebuilt = set(reversed(sorted(files)))
    assert _resolve_include("metrics", rebuilt) == "src/api/metrics.py"
    singleton_probe = {f for f in files if f.endswith("metrics.py")}
    assert _resolve_include("metrics", singleton_probe) == \
        "src/api/metrics.py"
    # the header preference leg and the decline leg are unchanged
    assert _resolve_include("util", {"a/util.h", "b/util.h"}) == "a/util.h"
    assert _resolve_include("nowhere", files) is None


def test_rr24_80_deletion_spans_and_compile_unit_linkage():
    """RR24-80 (fails pre-fix on both legs): (1) a pure deletion's
    candidate span was (j1+1, j1+1) — the UNTOUCHED following
    line's 1-based number — and the overlap test drew a false
    modified_by edge onto whatever entity happened to live there
    (deleting dead() marked untouched bar()); (2) Tier-2
    compiles_in edges were decorative — the walks route through
    _included_by/_includes, which the builder never updated, so a
    supplied compile_units map changed no query. The deletion span
    is the house empty-slot (j1+1, j1); the compile-unit edges now
    feed the walk indexes."""
    from capybase.repair_graph import build_repair_graph, edits_from_diffs

    # leg 1: the survivor-anchor span stands (RR19-41's doctrine);
    # the false attribution dies at the OVERLAP TEST (a pure
    # deletion attributes only when it landed strictly INSIDE the
    # entity: es < lo <= ee — the entity AT the survivor line is
    # untouched when the deletion sat entirely before it)
    edits = edits_from_diffs(
        {"a.c": "int dead(void);\nint bar(void) { return 0; }\n"},
        {"a.c": "int bar(void) { return 0; }\n"})
    assert [(e.file, e.span) for e in edits] == [("a.c", (1, 1))]
    rg = build_repair_graph(
        candidate_texts={"a.h": "int foo(void);\n",
                         "a.c": "int bar(void) { return 0; }\n"},
        edits=edits, compile_units={"a.h": "a.c"})
    mod = [(str(e.src.key), str(e.dst.key)) for e in rg.edges
           if getattr(e, "kind", "") == "modified_by"]
    assert mod == []                       # bar untouched by dead's death

    # a deletion INSIDE an entity still attributes to it
    edits2 = edits_from_diffs(
        {"a.c": "int f(void) {\n    int x = 1;\n    int y = 2;\n"
                "    return x;\n}\n"},
        {"a.c": "int f(void) {\n    int x = 1;\n    return x;\n}\n"})
    rg2 = build_repair_graph(
        candidate_texts={
            "a.c": "int f(void) {\n    int x = 1;\n    return x;\n}\n"},
        edits=edits2)
    mod2 = [(str(e.src.key), str(e.dst.key)) for e in rg2.edges
            if getattr(e, "kind", "") == "modified_by"]
    assert mod2 == [("a.c:3-3", "f")]

    # leg 2: the compile-unit map feeds the include walks
    assert rg.files_including("a.h", expand=False) == {"a.c"}
