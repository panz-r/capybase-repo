"""Tests for the cross-commit dependency guardian (Phase 3).

Closes the per-commit blind spot: commit A renames ``foo``→``bar``, commit B
still calls ``foo``. No per-commit validator sees both, so the final rebased
branch breaks silently. These tests exercise the pure functions with synthetic
commit contents (no repo required).
"""

from __future__ import annotations

import pytest

from capybase.adapters import structural
from capybase.cross_commit import (
    audit_cross_commit_dependencies,
    build_commit_symbols,
    build_dependency_graph,
)

pytestmark = pytest.mark.skipif(
    not structural.is_available("python"),
    reason="abstract parser unavailable for python",
)


def _files(**named: str) -> dict[str, str]:
    """Build a {path: text} dict; names map to '<name>.py' paths by default."""
    return {f"{k}.py": v for k, v in named.items()}


def test_build_commit_symbols_captures_defines_and_uses():
    """A commit defining ``foo`` and calling ``bar`` (defined elsewhere) records
    foo in defines and bar in uses (a name used-but-not-defined is a dependency)."""
    files = _files(app="def foo():\n    return bar()\n")
    syms = build_commit_symbols(files)
    assert ("function", "foo") in syms.defines
    assert "bar" in syms.uses
    # foo is locally defined → NOT a use (no self-dependency).
    assert "foo" not in syms.uses


def test_build_commit_symbols_captures_nested_method_definitions():
    """Bug #6 (BUG C): methods/fields NESTED inside a class were invisible to the
    cross-commit guardian — ``enumerate_entities`` returned top-level only, so a
    method defined in commit A and referenced in commit B was never tracked. The
    guardian's whole point is catching cross-commit method drops, so methods must
    enter ``defines``."""
    files = _files(app=(
        "class Foo:\n"
        "    def method(self):\n"
        "        return 1\n"
    ))
    syms = build_commit_symbols(files)
    # The class IS captured (top-level).
    assert ("class", "Foo") in syms.defines
    # The nested method MUST also be captured (the bug: it wasn't).
    # RR46-52: the old `any(k == "method" ...)` leg tested the same
    # thing twice (both filter to the kind AND the name); the intent —
    # the NAME-only fallback — is asserted directly
    assert ("method", "method") in syms.defines or any(
        n == "method" for _k, n in syms.defines
    ), f"nested method invisible to cross-commit guardian: {syms.defines}"


def test_build_dependency_graph_creates_edge_for_cross_commit_use():
    """Commit A defines ``helper``; commit B (later) calls ``helper`` → an edge
    A→B exists (B depends on A's definition)."""
    a = build_commit_symbols(_files(a="def helper():\n    return 1\n"))
    b = build_commit_symbols(_files(b="def main():\n    return helper()\n"))
    order = ["A", "B"]
    edges = build_dependency_graph({"A": a, "B": b}, order)
    helper_edges = [e for e in edges if e.symbol == "helper"]
    assert len(helper_edges) == 1
    assert helper_edges[0].definer == "A"
    assert helper_edges[0].user == "B"


def test_no_edge_when_earlier_commit_uses_later_definition():
    """Edges go earlier→later only. An earlier commit using a name a LATER commit
    defines is not a forward dependency (and is typically a builtin/external)."""
    a = build_commit_symbols(_files(a="def main():\n    return helper()\n"))
    b = build_commit_symbols(_files(b="def helper():\n    return 1\n"))
    edges = build_dependency_graph({"A": a, "B": b}, ["A", "B"])
    # 'helper' is used by A but defined by B (later) → no A→B edge for helper.
    assert not any(e.symbol == "helper" and e.definer == "B" for e in edges)


def test_audit_flags_missing_definition_after_rename():
    """The headline case: commit A defines ``foo``; commit B calls ``foo``. The
    final tree renamed ``foo``→``bar`` (so ``foo`` is gone by name) → the edge's
    ``foo`` is missing from the final tree → a break is reported."""
    a = build_commit_symbols(_files(a="def foo():\n    return 1\n"))
    b = build_commit_symbols(_files(b="def main():\n    return foo()\n"))
    edges = build_dependency_graph({"A": a, "B": b}, ["A", "B"])
    # Final tree: foo was renamed to bar; foo() is gone by name.
    final = {
        "main.py": structural.enumerate_entities(
            "def main():\n    return foo()\n", "python"),
        "a.py": structural.enumerate_entities(
            "def bar():\n    return 1\n", "python"),  # renamed away from foo
    }
    breaks = audit_cross_commit_dependencies(edges, final)
    foo_breaks = [b for b in breaks if b.symbol == "foo"]
    assert len(foo_breaks) == 1
    assert foo_breaks[0].break_type == "missing_definition"
    assert foo_breaks[0].definer == "A"
    assert foo_breaks[0].user == "B"


def test_audit_clean_when_symbol_survives_by_name():
    """When the dependency symbol survives in the final tree by name, no break."""
    a = build_commit_symbols(_files(a="def foo():\n    return 1\n"))
    b = build_commit_symbols(_files(b="def main():\n    return foo()\n"))
    edges = build_dependency_graph({"A": a, "B": b}, ["A", "B"])
    # Final tree keeps foo by name → resolved.
    final = {
        "a.py": structural.enumerate_entities(
            "def foo():\n    return 1\n", "python"),
    }
    breaks = audit_cross_commit_dependencies(edges, final)
    assert breaks == []


def test_audit_flags_kind_change_at_same_name():
    """A kind-changing refactor at the same name (e.g. function foo converted to
    class foo) is a behavior change for any call site — ``foo()`` now constructs
    an instance instead of calling a function. The guardian built final_names
    from name only, so the same-name-different-kind collision looked "still
    defined" and the edge was silently treated as resolved. The edge's
    body_fingerprint carries the original kind; the audit must verify the kind
    still matches on the primary name-match path."""
    a = build_commit_symbols(_files(a="def foo():\n    return 1\n"))
    b = build_commit_symbols(_files(b="def main():\n    return foo()\n"))
    edges = build_dependency_graph({"A": a, "B": b}, ["A", "B"])
    # Final tree: foo was converted from function to class (same name, kind change).
    final = {
        "x.py": structural.enumerate_entities(
            "class foo:\n    pass\n", "python"),
    }
    breaks = audit_cross_commit_dependencies(edges, final)
    foo_breaks = [b for b in breaks if b.symbol == "foo"]
    assert len(foo_breaks) == 1, (
        f"kind change (function→class) at same name silently resolved; "
        f"breaks={[(b.symbol, b.break_type) for b in breaks]}"
    )
    assert foo_breaks[0].break_type == "missing_definition"


def test_audit_clean_when_no_cross_commit_dependency():
    """A window where no commit uses a symbol another defines → no edges, no
    breaks, even if the final tree differs."""
    a = build_commit_symbols(_files(a="def foo():\n    return 1\n"))
    b = build_commit_symbols(_files(b="def bar():\n    return 2\n"))
    edges = build_dependency_graph({"A": a, "B": b}, ["A", "B"])
    assert edges == []
    assert audit_cross_commit_dependencies(edges, {}) == []


def test_audit_dedups_repeated_symbol_across_users():
    """The same symbol used by multiple later commits produces one break per
    (symbol, definer, user) — not duplicated per edge lookup."""
    a = build_commit_symbols(_files(a="def foo():\n    return 1\n"))
    b1 = build_commit_symbols(_files(b1="def main():\n    return foo()\n"))
    b2 = build_commit_symbols(_files(b2="def other():\n    return foo()\n"))
    edges = build_dependency_graph({"A": a, "B1": b1, "B2": b2}, ["A", "B1", "B2"])
    final = {"a.py": structural.enumerate_entities("def bar():\n    return 1\n", "python")}
    breaks = audit_cross_commit_dependencies(edges, final)
    foo_breaks = [b for b in breaks if b.symbol == "foo"]
    assert len(foo_breaks) == 2  # one per distinct user (B1, B2)
    users = {b.user for b in foo_breaks}
    assert users == {"B1", "B2"}


def test_render_human_readable():
    """The break renders a human-readable line naming the commits + symbol."""
    from capybase.cross_commit import DependencyBreak

    b = DependencyBreak(
        symbol="foo", definer="abcdef12", user="12345678",
        break_type="missing_definition",
    )
    r = b.render()
    assert "foo" in r and "12345678"[:8] in r and "abcdef12"[:8] in r


def test_unsupported_language_files_are_skipped():
    """A commit whose touched files are all unrecognized extensions produces an
    empty symbol set (graceful degradation, no crash). Note: .js/.go/etc. ARE
    supported by the abstract parser now, so use a genuinely
    unrecognized extension to exercise the degradation path."""
    syms = build_commit_symbols({"readme.md": "function foo() { return bar(); }"})
    assert syms.defines == frozenset()


# ---------------------------------------------------------------------------
# Intent evolution trace (Phase 2)
# ---------------------------------------------------------------------------

from capybase.cross_commit import (  # noqa: E402
    audit_evolution,
    build_evolution_chains,
)


def _evol_files(app_py: str) -> dict:
    return {"app.py": app_py}


def test_evolution_chain_built_for_multi_commit_entity():
    """An entity defined in ≥2 commits gets an evolution chain; the last step's
    body fingerprint is the expected final body."""
    # commit A: foo returns 1; commit B: foo returns 2 (body evolved).
    a = _evol_files("def foo():\n    return 1\n")
    b = _evol_files("def foo():\n    return 2\n")
    chains = build_evolution_chains({"A": a, "B": b}, ["A", "B"], "python")
    foo_chains = [c for c in chains if c.name == "foo"]
    assert len(foo_chains) == 1
    chain = foo_chains[0]
    assert len(chain.steps) == 2
    assert chain.steps[0].commit_oid == "A"
    assert chain.steps[1].commit_oid == "B"
    # Expected final body = last step's (commit B's) fingerprint.
    assert chain.expected_body_fingerprint == chain.steps[-1].body_fingerprint


def test_evolution_chain_excludes_single_commit_entities():
    """An entity defined in only one commit has no evolution chain (nothing to
    lose). Only multi-commit entities span a chain."""
    a = _evol_files("def foo():\n    return 1\n")
    b = _evol_files("def foo():\n    return 1\n\ndef bar():\n    return 2\n")
    chains = build_evolution_chains({"A": a, "B": b}, ["A", "B"], "python")
    names = {c.name for c in chains}
    # foo spans both → chain; bar only in B → no chain.
    assert "foo" in names
    assert "bar" not in names


def test_audit_flags_gap_when_merge_reverts_evolution():
    """The headline case: foo evolved across A→B (return 1 → return 2), but the
    final merge kept A's version (return 1). The audit flags the gap — the merge
    lost the last evolution step no per-commit validator sees."""
    a = _evol_files("def foo():\n    return 1\n")
    b = _evol_files("def foo():\n    return 2\n")
    chains = build_evolution_chains({"A": a, "B": b}, ["A", "B"], "python")
    # Final tree has foo = return 1 (A's version) → diverges from B's.
    final = {"app.py": structural.enumerate_entities(
        "def foo():\n    return 1\n", "python")}
    gaps = audit_evolution(chains, final)
    foo_gaps = [g for g in gaps if g.name == "foo"]
    assert len(foo_gaps) == 1
    assert foo_gaps[0].commit_count == 2
    assert foo_gaps[0].expected_from_commit == "B"


def test_audit_clean_when_merge_matches_latest_evolution():
    """When the final merge matches the entity's LAST evolution step, no gap."""
    a = _evol_files("def foo():\n    return 1\n")
    b = _evol_files("def foo():\n    return 2\n")
    chains = build_evolution_chains({"A": a, "B": b}, ["A", "B"], "python")
    # Final tree has foo = return 2 (B's version) → matches → no gap.
    final = {"app.py": structural.enumerate_entities(
        "def foo():\n    return 2\n", "python")}
    gaps = audit_evolution(chains, final)
    assert gaps == []


def test_audit_no_gap_when_entity_gone_from_final():
    """An entity absent from the final tree isn't an evolution GAP (the dependency
    guardian covers missing symbols); the evolution audit skips it."""
    a = _evol_files("def foo():\n    return 1\n")
    b = _evol_files("def foo():\n    return 2\n")
    chains = build_evolution_chains({"A": a, "B": b}, ["A", "B"], "python")
    # Final tree has no foo at all.
    final = {"app.py": structural.enumerate_entities("def other():\n    pass\n", "python")}
    gaps = audit_evolution(chains, final)
    assert gaps == []


def test_audit_render_human_readable():
    """The gap renders a human-readable line naming the entity + commit count."""
    from capybase.cross_commit import EvolutionGap

    g = EvolutionGap(
        name="foo", kind="function", commit_count=3,
        expected_from_commit="abcdef12", actual_body_fingerprint="x",
        expected_body_fingerprint="y",
    )
    r = g.render()
    assert "foo" in r and "3 commit" in r and "abcdef12"[:8] in r


def test_evolution_degrades_when_parser_unavailable(monkeypatch):
    """When the structural parser is unavailable, build_evolution_chains returns
    []. No crash. The guardian gates on is_available before enumerating."""
    # Force is_available False (the capability probe the guardian checks first).
    monkeypatch.setattr(structural, "is_available", lambda lang: False)
    a = _evol_files("def foo():\n    return 1\n")
    b = _evol_files("def foo():\n    return 2\n")
    chains = build_evolution_chains({"A": a, "B": b}, ["A", "B"], "python")
    assert chains == []


# ---------------------------------------------------------------------------
# Multi-language coverage: the guardian now derives its language map
# from the abstract parser, so it detects cross-commit breaks in every language
# the parser supports — not just python/rust. Previously ``_LANG_BY_EXT`` mapped
# only .py/.rs, silently no-op'ing the guardian for Go/JS/Java/etc.
# ---------------------------------------------------------------------------


def test_language_for_path_covers_all_parser_languages():
    """The guardian's path→language map tracks the parser's coverage, not a
    stale python/rust-only list. Go/Java/JS/C extensions all resolve."""
    from capybase.cross_commit import _language_for_path
    assert _language_for_path("main.go") == "go"
    assert _language_for_path("App.java") == "java"
    assert _language_for_path("app.js") == "javascript"
    assert _language_for_path("app.ts") == "typescript"
    assert _language_for_path("main.c") == "c"
    assert _language_for_path("util.cpp") == "cpp"
    assert _language_for_path("Program.cs") == "csharp"
    # Unsupported extension → None (guardian degrades gracefully).
    assert _language_for_path("readme.md") is None


def test_guardian_detects_cross_commit_break_in_javascript():
    """Regression guard for the language-map fix: commit A defines
    ``helper`` (js), commit B (later) depends on it, and the final rebased tree
    drops ``helper`` → the guardian flags a missing_definition break. Before the
    fix, both .js files were silently skipped (lang=None → empty symbols)."""
    a = build_commit_symbols({"a.js": "function helper() {\n    return 1;\n}\n"})
    b = build_commit_symbols(
        {"b.js": "function main() {\n    return helper();\n}\n"}
    )
    edges = build_dependency_graph({"A": a, "B": b}, ["A", "B"])
    helper_edges = [e for e in edges if e.symbol == "helper"]
    assert len(helper_edges) == 1
    # Final tree that LOST helper → a real cross-commit break.
    final = {
        "b.js": structural.enumerate_entities(
            "function main() {\n    return helper();\n}\n", "javascript"
        )
    }
    breaks = audit_cross_commit_dependencies(edges, final)
    assert any(b.symbol == "helper" for b in breaks)


def test_guardian_detects_cross_commit_break_in_go():
    """Same regression guard for Go: a Go cross-commit dependency break is now
    detected (previously ``.go`` → lang=None → no symbols → no edges → no break)."""
    a = build_commit_symbols(
        {"main.go": "package main\n\nfunc helper() int {\n    return 1\n}\n"}
    )
    b = build_commit_symbols(
        {"app.go": "package main\n\nfunc main() int {\n    return helper()\n}\n"}
    )
    edges = build_dependency_graph({"A": a, "B": b}, ["A", "B"])
    assert any(e.symbol == "helper" for e in edges)
    # Final tree that lost helper → break.
    final = {
        "app.go": structural.enumerate_entities(
            "package main\n\nfunc main() int {\n    return helper()\n}\n", "go"
        )
    }
    breaks = audit_cross_commit_dependencies(edges, final)
    assert any(b.symbol == "helper" for b in breaks)


# ---------------------------------------------------------------------------
# Round 42 — consistent rename must not false-block
# ---------------------------------------------------------------------------


def test_r42_consistent_rename_no_false_break():
    """r42 (HIGH): when the definer's symbol is CONSISTENTLY renamed across the
    whole final tree — the definition renamed AND the user's call site updated
    to the new name — the guardian must NOT report a break. The dead
    ``final_by_body`` index was built for exactly this (recognize the symbol
    survives under a renamed name) but never read; the audit did a pure name
    match and false-blocked a legitimate, complete rename."""
    # Commit A defines foo; commit B (later) uses foo in its added lines.
    a = build_commit_symbols(_files(a="def foo():\n    return 1\n"))
    b = build_commit_symbols(_files(b=""), added_text={"b.py": "y = foo()\n"})
    edges = build_dependency_graph({"A": a, "B": b}, ["A", "B"])
    assert any(e.symbol == "foo" for e in edges), "edge not built"
    # Final tree: foo renamed to bar EVERYWHERE — def AND the user's call site.
    final = {
        "a.py": structural.enumerate_entities("def bar():\n    return 1\n", "python"),
        "b.py": structural.enumerate_entities("y = bar()\n", "python"),
    }
    final_text = {
        "a.py": "def bar():\n    return 1\n",
        "b.py": "y = bar()\n",
    }
    breaks = audit_cross_commit_dependencies(edges, final, final_text)
    foo_breaks = [b for b in breaks if b.symbol == "foo"]
    assert foo_breaks == [], (
        f"consistent rename (foo->bar, call updated) false-blocked: {foo_breaks}"
    )


def test_r42_inconsistent_rename_still_breaks():
    """r42 REGRESSION: when the definer's symbol is renamed in the def but the
    user's call site was NOT updated (still references the old name), that's a
    GENUINE stale-reference break — the rename is incomplete. The consistent-
    rename fix must not over-fire and mask this real break."""
    a = build_commit_symbols(_files(a="def foo():\n    return 1\n"))
    b = build_commit_symbols(_files(b="def main():\n    return foo()\n"))
    edges = build_dependency_graph({"A": a, "B": b}, ["A", "B"])
    # Final tree: def renamed foo->bar, but B's call still says foo() (stale).
    final = {
        "a.py": structural.enumerate_entities("def bar():\n    return 1\n", "python"),
        "main.py": structural.enumerate_entities(
            "def main():\n    return foo()\n", "python"),  # stale reference
    }
    final_text = {
        "a.py": "def bar():\n    return 1\n",
        "main.py": "def main():\n    return foo()\n",
    }
    breaks = audit_cross_commit_dependencies(edges, final, final_text)
    foo_breaks = [b for b in breaks if b.symbol == "foo"]
    assert len(foo_breaks) >= 1, (
        f"inconsistent rename (def renamed, call stale) must still break; "
        f"got {breaks}"
    )



# ---------------------------------------------------------------------------
# RR-F-42: entity identity is (path, kind, name) — the bare-name keys
# collided across files (client.py:validate with server.py:validate),
# minting fictitious cross-file "evolutions" and shadowed final-tree
# lookups that flagged phantom intent_evolution_gaps.
# ---------------------------------------------------------------------------


def test_rr_f42_cross_file_same_name_never_chains():
    """A: client.py defines validate(1); B: server.py defines
    validate(2) — DIFFERENT files, different functions. The bare-name
    grouping minted a fictitious 2-step evolution; path-qualified
    identity yields no chain at all."""
    a = {"client.py": "def validate():\n    return 1\n"}
    b = {"server.py": "def validate():\n    return 2\n"}
    chains = build_evolution_chains({"A": a, "B": b}, ["A", "B"], "python")
    assert chains == []


def test_rr_f42_intra_commit_two_files_no_spurious_gap():
    """ONE commit touching BOTH files (each with its own validate), a
    LATER commit evolving SERVER's — the final tree merges correctly
    (client=1 first, server=11). Pre-fix: the intra-commit bare-name
    overwrite + the first-wins final lookup compared the chain's
    server-side expectation against CLIENT's fingerprint — the correct
    merge flagged a GAP. (The discriminator needs the later commit to
    evolve the OTHER file: evolving the file the shadow keeps
    coincides pre- and post-fix.)"""
    c1 = {"client.py": "def validate():\n    return 1\n",
          "server.py": "def validate():\n    return 10\n"}
    c2 = {"server.py": "def validate():\n    return 11\n"}
    chains = build_evolution_chains(
        {"C1": c1, "C2": c2}, ["C1", "C2"], "python")
    final = {
        "client.py": structural.enumerate_entities(
            "def validate():\n    return 1\n", "python"),
        "server.py": structural.enumerate_entities(
            "def validate():\n    return 11\n", "python"),
    }
    assert audit_evolution(chains, final) == []


def test_rr_f42_shadowed_final_entity_no_spurious_gap():
    """Leg 3: client.py's validate evolves 1->2 and merges CORRECTLY;
    the final tree also carries server.py:validate(9), enumerated
    FIRST. Pre-fix the bare-name setdefault shadowed client's entry
    with server's and flagged a fictitious regression."""
    a = {"client.py": "def validate():\n    return 1\n"}
    b = {"client.py": "def validate():\n    return 2\n"}
    chains = build_evolution_chains({"A": a, "B": b}, ["A", "B"], "python")
    final = {
        "server.py": structural.enumerate_entities(
            "def validate():\n    return 9\n", "python"),
        "client.py": structural.enumerate_entities(
            "def validate():\n    return 2\n", "python"),
    }
    assert audit_evolution(chains, final) == []


def test_rr_f42_true_gap_fires_through_a_collision():
    """The qualification did not BLIND the audit: client.py's validate
    evolves 1->2, the merge reverts to 1, server.py also has a
    validate — exactly ONE gap, for client.py, from commit B."""
    a = {"client.py": "def validate():\n    return 1\n"}
    b = {"client.py": "def validate():\n    return 2\n"}
    chains = build_evolution_chains({"A": a, "B": b}, ["A", "B"], "python")
    final = {
        "server.py": structural.enumerate_entities(
            "def validate():\n    return 9\n", "python"),
        "client.py": structural.enumerate_entities(
            "def validate():\n    return 1\n", "python"),
    }
    gaps = audit_evolution(chains, final)
    assert len(gaps) == 1
    assert gaps[0].name == "validate"
    assert gaps[0].path == "client.py"
    assert gaps[0].expected_from_commit == "B"
    assert "client.py" in gaps[0].render()


def test_rr_f42_mid_window_rename_breaks_the_chain_conservatively():
    """No rename information reaches this seam: a.py:foo(1) renamed to
    b2.py:foo(2) mid-window is a NEW path identity — no chain, no
    spurious gap even against a stale final (foo still at a.py = 1).
    A coverage loss only, never a false positive."""
    a = {"a.py": "def foo():\n    return 1\n"}
    b = {"b2.py": "def foo():\n    return 2\n"}
    chains = build_evolution_chains({"A": a, "B": b}, ["A", "B"], "python")
    assert chains == []
    final = {"a.py": structural.enumerate_entities(
        "def foo():\n    return 1\n", "python")}
    assert audit_evolution(chains, final) == []


# ---------------------------------------------------------------------------
# RR-N-12: the evolution audit's enumeration is RECURSIVE on both sides —
# nested method evolutions are visible to it (the unrecursive pair made
# them invisible: no chain, no gap, a reverted method body undetected).
# ---------------------------------------------------------------------------


def test_rr_n12_nested_method_evolution_detected():
    """THE nested shape: a class method's body evolves A→B (return 1 →
    return 2), the final tree reverts to A's body — the audit flags the
    gap (under the unrecursive pair: no chain for the method at all)."""
    a = {"app.py": "class S:\n    def run(self):\n        return 1\n"}
    b = {"app.py": "class S:\n    def run(self):\n        return 2\n"}
    chains = build_evolution_chains({"A": a, "B": b}, ["A", "B"], "python")
    run_chains = [c for c in chains if c.name == "run"]
    assert run_chains, "the nested method never entered a chain"
    assert len(run_chains[0].steps) == 2
    final = {"app.py": structural.enumerate_entities(
        "class S:\n    def run(self):\n        return 1\n", "python",
        recursive=True)}
    gaps = audit_evolution(chains, final)
    run_gaps = [g for g in gaps if g.name == "run"]
    assert run_gaps, "the reverted method body went undetected"
    assert run_gaps[0].expected_from_commit == "B"


def test_rr_n12_nested_method_clean_when_matching_latest():
    """The detection is not a blanket flag: the final tree carrying B's
    body for the nested method → no gap."""
    a = {"app.py": "class S:\n    def run(self):\n        return 1\n"}
    b = {"app.py": "class S:\n    def run(self):\n        return 2\n"}
    chains = build_evolution_chains({"A": a, "B": b}, ["A", "B"], "python")
    final = {"app.py": structural.enumerate_entities(
        "class S:\n    def run(self):\n        return 2\n", "python",
        recursive=True)}
    gaps = audit_evolution(chains, final)
    assert not [g for g in gaps if g.name == "run"]


def test_rr_n12_nested_chain_entity_gone_skips_cleanly():
    """The not-found contract: the class deleted from the final tree →
    no gap for its method (the dependency guardian owns deletion)."""
    a = {"app.py": "class S:\n    def run(self):\n        return 1\n"}
    b = {"app.py": "class S:\n    def run(self):\n        return 2\n"}
    chains = build_evolution_chains({"A": a, "B": b}, ["A", "B"], "python")
    final = {"app.py": structural.enumerate_entities(
        "def other():\n    pass\n", "python", recursive=True)}
    assert audit_evolution(chains, final) == []


def test_rr_n12_both_sides_enumerate_recursively():
    """The wiring: the chain builder AND the orchestrator's final-tree
    build both pass recursive=True (the symmetric-fix law — one side
    alone is useless or invisible)."""
    import inspect
    from capybase.orchestrator import Orchestrator
    from capybase.cross_commit import build_evolution_chains as _bec
    assert "recursive=True" in inspect.getsource(_bec)
    assert "recursive=True" in inspect.getsource(
        Orchestrator._run_evolution_audit_on_completion)


def test_rr15_52_prose_reference_is_not_a_stale_reference():
    """RR15-52: the rename audit scanned the whole tree PER EDGE with
    no language gate — a README/markdown mention of the old name read
    as a live reference (referenced_symbols tokenizes prose words with
    an empty keyword set), so a rename that was complete in ALL CODE
    reported a spurious stale_reference break (probe pre-fix:
    [('foo', 'stale_reference')] with foo living only in README.md).
    The referenced-name index is precomputed once over structurally
    supported code files only (also O(F+E), not O(E*F))."""
    a = build_commit_symbols({"a.py": "def foo():\n    return 1\n"})
    b = build_commit_symbols({"b.py": "def main():\n    return foo()\n"})
    edges = build_dependency_graph({"A": a, "B": b}, ["A", "B"])
    final = {
        "b.py": structural.enumerate_entities(
            "def main():\n    return bar()\n", "python"),
        "a.py": structural.enumerate_entities(
            "def bar():\n    return 1\n", "python"),
    }
    tree = {
        "b.py": "def main():\n    return bar()\n",
        "a.py": "def bar():\n    return 1\n",
        "README.md": "# Guide\nCall foo() to boot the engine.\n",
        "LICENSE": "foo appears in the license text too\n",
    }
    assert audit_cross_commit_dependencies(edges, final, final_tree_text=tree) == []


def test_rr15_52_genuine_code_stale_reference_still_reported():
    """Control: the user's call site still using the OLD name in code
    is a genuine stale_reference — the gate must not swallow it."""
    a = build_commit_symbols({"a.py": "def foo():\n    return 1\n"})
    b = build_commit_symbols({"b.py": "def main():\n    return foo()\n"})
    edges = build_dependency_graph({"A": a, "B": b}, ["A", "B"])
    final = {
        "b.py": structural.enumerate_entities(
            "def main():\n    return foo()\n", "python"),
        "a.py": structural.enumerate_entities(
            "def bar():\n    return 1\n", "python"),
    }
    tree = {
        "b.py": "def main():\n    return foo()\n",
        "a.py": "def bar():\n    return 1\n",
    }
    breaks = audit_cross_commit_dependencies(edges, final, final_tree_text=tree)
    assert [(x.symbol, x.break_type) for x in breaks] == \
        [("foo", "stale_reference")]


def test_rr15_52_clean_rename_stays_clean():
    """Control: a fully consistent rename (old name gone from all code)
    resolves with no breaks."""
    a = build_commit_symbols({"a.py": "def foo():\n    return 1\n"})
    b = build_commit_symbols({"b.py": "def main():\n    return foo()\n"})
    edges = build_dependency_graph({"A": a, "B": b}, ["A", "B"])
    final = {
        "b.py": structural.enumerate_entities(
            "def main():\n    return bar()\n", "python"),
        "a.py": structural.enumerate_entities(
            "def bar():\n    return 1\n", "python"),
    }
    tree = {
        "b.py": "def main():\n    return bar()\n",
        "a.py": "def bar():\n    return 1\n",
    }
    assert audit_cross_commit_dependencies(edges, final, final_tree_text=tree) == []


def test_rr17_10_unrelated_same_name_module_never_masks_deletion():
    """RR17-10 (CRITICAL): the final-tree name index was
    PATH-UNSCOPED — dashboard.py's render() deleted by a commit was
    certified 'still defined' because an UNRELATED template.py
    defined its own render (probe pre-fix: same-name-kind anywhere
    -> resolved; the breaking commit merged silently under the
    stop-policy guardian). The resolution is PATH-QUALIFIED: with
    definer paths known (build_commit_symbols now carries
    defines_by_path; edges carry definer_paths), the name check is
    satisfied only by a definition surviving in the definer's OWN
    files — a genuine MOVE keeps the body and resolves through the
    rename check. Pathless edges (hand-built, older shapes) keep
    the historical unscoped check."""
    from types import SimpleNamespace as NS
    from capybase.cross_commit import (
        audit_cross_commit_dependencies, build_commit_symbols,
        build_dependency_graph,
    )

    c0 = build_commit_symbols(files={
        "src/ui/dashboard.py": "def render():\n    return 'dash'\n"})
    c1 = build_commit_symbols(
        files={"src/ui/dashboard.py":
               "def render():\n    return 'dash'\n\nx = 1\n"},
        added_text={"src/ui/dashboard.py": "y = render()\n"})
    edges = build_dependency_graph({"c0": c0, "c1": c1}, ["c0", "c1"])
    assert edges and edges[0].definer_paths == \
        frozenset({"src/ui/dashboard.py"})

    # the victim: home deleted, an unrelated module same-names it
    final = {
        "src/ui/dashboard.py":
            [NS(name="other", kind="function", body="")],
        "src/backend/template.py":
            [NS(name="render", kind="function", body="unrelated")],
    }
    breaks = audit_cross_commit_dependencies(edges, final)
    assert [(b.break_type, b.symbol) for b in breaks] == \
        [("missing_definition", "render")]

    # the control: the definition SURVIVES in its home -> resolved
    final2 = {
        "src/ui/dashboard.py":
            [NS(name="render", kind="function", body="dash")],
    }
    assert audit_cross_commit_dependencies(edges, final2) == []

    # pathless edges (older hand-built shape): unscoped check stands
    from capybase.cross_commit import DependencyEdge
    legacy = [DependencyEdge(symbol="render", definer="c0", user="c1")]
    assert audit_cross_commit_dependencies(legacy, final) == []


def test_rr19_44_same_name_relocation_is_not_a_stale_reference():
    """RR19-44 (fails pre-fix): a function MOVED to another file with
    its name and body unchanged hit the rename branch — home module
    dead (the path-qualified branch skips the by-name check), body
    survives, and the name is still referenced (the callers call the
    LIVING function in its new home) — so every clean relocation
    reported a spurious stale_reference break. The stale semantics
    belong to RENAMES alone: the body surviving under the SAME name
    means the name still resolves; the reference is valid."""
    a = build_commit_symbols({"a.py": "def foo():\n    return 1\n"})
    b = build_commit_symbols({"b.py": "def main():\n    return foo()\n"})
    edges = build_dependency_graph({"A": a, "B": b}, ["A", "B"])
    assert edges and edges[0].definer_paths  # the path-qualified branch
    # foo relocated to util.py, name and body unchanged; callers live
    final = {
        "b.py": structural.enumerate_entities(
            "def main():\n    return foo()\n", "python"),
        "util.py": structural.enumerate_entities(
            "def foo():\n    return 1\n", "python"),
    }
    tree = {
        "b.py": "def main():\n    return foo()\n",
        "util.py": "def foo():\n    return 1\n",
    }
    assert audit_cross_commit_dependencies(edges, final, final_tree_text=tree) == []


def test_rr24_56_final_tree_must_see_nested_methods():
    """RR24-56 (fails pre-fix at the orchestrator's enumeration
    depth): the dependency graph is built RECURSIVELY (methods
    nested in classes enter defines — build_commit_symbols'
    docstring names bug C), but the orchestrator's final-tree
    audit enumerated at DEFAULT depth — only top-level entities —
    so every cross-commit METHOD edge read as a
    missing_definition break and cross_commit_policy='stop'
    aborted rebases on valid code. The depths must agree."""
    from capybase.adapters import structural
    from capybase.cross_commit import (
        audit_cross_commit_dependencies, build_commit_symbols,
        build_dependency_graph)

    code_a = "class Service:\n    def process(self):\n        return 1\n"
    code_b = "def run():\n    return process()\n"
    edges = build_dependency_graph(
        {"c1": build_commit_symbols({"service.py": code_a}),
         "c2": build_commit_symbols({"caller.py": code_b})},
        ["c1", "c2"])
    assert [(e.symbol, e.definer, e.user) for e in edges] == \
        [("process", "c1", "c2")]

    texts = {"service.py": code_a, "caller.py": code_b}
    # the pre-fix depth: top-level only — the method break fires
    shallow = {p: structural.enumerate_entities(t, "python")
               for p, t in texts.items()}
    breaks = audit_cross_commit_dependencies(edges, shallow, texts)
    assert [b.break_type for b in breaks] == ["missing_definition"]

    # the fixed depth (the orchestrator's recursive=True): clean
    deep = {p: structural.enumerate_entities(t, "python",
                                             recursive=True)
            for p, t in texts.items()}
    assert audit_cross_commit_dependencies(edges, deep, texts) == []


def test_rr24_56_orchestrator_final_tree_enumerates_recursively(
        repo, tmp_path):
    """RR24-56 (fails pre-fix): the orchestrator's final-tree
    enumeration used DEFAULT depth while edge construction
    recursed — a clean rebase where commit A defines a class
    method and commit B calls it journaled a FALSE
    cross_commit_dependency_break (missing_definition on the
    method), and cross_commit_policy='stop' would have aborted.
    End-to-end through orch.run(): no break event post-fix."""
    from capybase.config import Config
    from capybase.orchestrator import Orchestrator
    from tests.multistep_builder import CommitEdit, build_multistep_rebase

    service_cls = ("class Service:\n    def process(self):\n"
                   "        return 1\n")
    build_multistep_rebase(
        repo,
        base_files={"other.py": "v = 0\n"},
        feat_commits=[
            # the definer commit: the class lands clean (main never
            # touches service.py)
            CommitEdit("feat: service class",
                       {"service.py": service_cls}),
            CommitEdit("feat: caller", {"caller.py":
                "def run():\n    return process()\n"}),
            # the conflict that makes the session conflict-driven
            # (the guardian runs on completion) — in a file the
            # dependency edges never touch
            CommitEdit("feat: bump", {"other.py": "v = 2\n"}),
        ],
        main_commits=[CommitEdit("main: edit", {"other.py": "v = 1\n"})],
        stop_early=True,
    )
    from tests.test_rust_cross_file import PathAwareClient
    from capybase.resolution_engine import ResolutionEngine
    cfg = Config()
    cfg.model.model = "fake"
    cfg.tests.required = False
    cfg.tests.pre_continue = "true"
    cfg.tests.final = "true"
    engine = ResolutionEngine(
        cfg.model,
        client=PathAwareClient({"other.py": "v = 1\n"}))
    orch = Orchestrator(cfg, repo=str(repo), resolution_engine=engine,
                        out=lambda *_a, **_k: None)
    orch.run()
    # the class genuinely survived the rebase
    assert (repo / "service.py").read_text() == service_cls
    # the method is IN the final tree — a missing_definition break
    # could only come from the enumeration depth lying
    breaks = [e for e in orch.journal.read_events()
              if e.event_type == "cross_commit_dependency_break"]
    assert breaks == [], [b.payload for b in breaks]
