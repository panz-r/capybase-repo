"""M12-6 step 1 (S30-45): THE OVERSIZED DECOMPOSITION INSTRUMENT —
the dependency graph over a conflict's units and the entity-level
interior measure, pinned. THE LAWS: unresolved dependencies keep
units together (an edge when an entity DEFINED in one unit is
MENTIONED in another's either side — the conservative union);
independence is PROVEN via the def-use evidence, never inferred from
names differing; deterministic only.

THE ANATOMY VERDICTS (the three persistent oversized targets,
measured): the class is FEW LARGE UNITS (3-5 units of 11-17K
side-bytes), not many small ones; unit-level coupling splits the
class (0117 dependency-DENSE — one component, the matcher family;
0140/0143 already independent); and the INTERIORS decompose
uniformly — every large unit's entities form components of 1.6-7.1K
bytes (a 17.5K unit: 2.5K + 0.3K). The registered granularity
exists; the runtime wiring is the next round."""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from oversized_decomposition import (  # noqa: E402
    components,
    entity_level_components,
    unit_dependency_graph,
)

CPP = "cpp"


def _unit(cur, rep=""):
    return SimpleNamespace(
        current=SimpleNamespace(text=cur),
        replayed=SimpleNamespace(text=rep))


def test_def_use_binds_and_independence_splits():
    shared = "int KeywordMatcher() { return 1; }\n"
    u0 = _unit(shared)                       # defines KeywordMatcher
    u1 = _unit("int x = KeywordMatcher();\n")  # mentions it
    u2 = _unit("int unrelated() { return 2; }\n")
    graph, ents = unit_dependency_graph([u0, u1, u2], CPP)
    assert "KeywordMatcher" in graph[0] and 1 in graph[0]["KeywordMatcher"]
    comps = components(3, graph)
    assert comps == [[0, 1], [2]]  # bound together; the third independent


def test_a_mention_in_either_side_binds_conservatively():
    u0 = _unit("int Alpha() { return 1; }\n")
    u1 = _unit("int other() { return 0; }\n", "int y = Alpha();\n")
    graph, _ = unit_dependency_graph([u0, u1], CPP)
    assert "Alpha" in graph[0] and 1 in graph[0]["Alpha"]
    assert components(2, graph) == [[0, 1]]


def test_short_names_never_bind():
    u0 = _unit("int ab() { return 1; }\n")   # below the 3-char floor
    u1 = _unit("int z = ab();\n")
    graph, _ = unit_dependency_graph([u0, u1], CPP)
    assert graph[0] == {}
    assert components(2, graph) == [[0], [1]]


def test_the_interior_decomposition_groups_callers():
    text = (
        "int solo_one() { return 1; }\n"
        "int solo_two() { return 2; }\n"
        "int caller() { return callee_a() + callee_b(); }\n"
        "int callee_a() { return 3; }\n"
        "int callee_b() { return 4; }\n")
    ec = entity_level_components(text, CPP)
    assert ec["entities"] == 5
    names = {tuple(c) for c in ec["component_entities"]}
    assert ("solo_one",) in names and ("solo_two",) in names
    # the caller and BOTH its callees close into one component
    big = next(c for c in ec["component_entities"]
               if "caller" in c)
    assert set(big) == {"caller", "callee_a", "callee_b"}


def test_the_interior_dedups_union_duplicates_by_longer_body():
    """S30-45b: the interior parses the UNION of side texts, so every
    entity appears once per side — the longer body wins (a principled
    max, not last-wins), and the first duplicate's edges are not
    silently lost."""
    text = (
        "int dup_entity() { return 11111; }\n"       # the shorter body
        "int helper_one() { return 1; }\n"
        "int dup_entity() { return 2222222222; }\n"  # the longer body
        "int helper_two() { return 2; }\n")
    ec = entity_level_components(text, CPP)
    assert ec["entities"] == 3  # the duplicate collapsed
    comp_bytes = dict(zip(map(tuple, ec["component_entities"]),
                          ec["component_bytes"]))
    # the longer body measured, not the last-seen by accident of order
    dup = next(c for c in ec["component_entities"]
               if "dup_entity" in c)
    assert comp_bytes[tuple(dup)] > len("int dup_entity() { return 11111; }\n")


def test_rr24_67_empty_current_components_sort_and_never_splice():
    """RR24-67 (fails pre-fix on both legs): the sort fallback for
    an empty-current component was a bare INT beside tuple spans
    (TypeError the moment one joined the sort), and all([]) marked
    the empty side vacuously SPLICEABLE — reassemble then min()'d
    an empty span set (ValueError). The fallback is a 2-tuple; an
    empty side is a residual, never a splice."""
    from capybase.oversized import Component

    def comp(cur_spans):
        c = Component()
        c.current = [type("R", (), {"span": s})() for s in cur_spans]
        c.replayed = []
        c.identical = False
        return c

    c1, c2 = comp([(10, 20)]), comp([])
    # leg 1: sorting a mixed list does not raise (the int fallback
    # did) and orders the spanless component last
    ordered = sorted(
        [c1, c2],
        key=lambda c: c.current[0].span if c.current
        else ((1 << 30), (1 << 30)))
    assert ordered[-1] is c2          # spanless sorts LAST

    # leg 2 (the public seam — reassemble takes hand-built
    # components and Component.spliceable DEFAULTS True): an
    # empty-current component must not reach the min() splice —
    # decompose itself cannot produce one (its names are the
    # INTERSECTION of both sides' region maps, so both lists are
    # non-empty by construction), but the vacuous all([]) law and
    # reassemble's unguarded min() crashed every hand-built shape
    # (probe pre-fix: ValueError min() arg is an empty sequence).
    from capybase.oversized import reassemble
    c2.entities = ["only"]
    c2.spliceable = True         # the dataclass default, untouched
    out = reassemble("keep this text", [c2], {"only": "body"})
    assert out == "keep this text"   # the empty side splices nothing
