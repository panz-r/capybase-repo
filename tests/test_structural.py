"""Tests for the tree-sitter structural adapter and AST preservation validator.

These exercise the structural seam end-to-end: parsing, enclosing-node
resolution, fingerprint stability, extractor enrichment, context surfacing,
and the AstPreservationValidator catching a structural corruption that the
line-level ExactSpliceScope check misses.

Skips gracefully when tree-sitter is not installed (the structural extra is
optional). The CI/dev venv installs it; a minimal install should still pass.
"""

from __future__ import annotations

import pytest

structural = pytest.importorskip("capybase.adapters.structural")
needs_ts = pytest.mark.skipif(
    not structural.is_available("python"),
    reason="abstract parser unavailable for python",
)

from capybase.adapters import structural as S
from capybase.adapters.parsers import splice_resolution
from capybase.conflict_model import (
    CandidateResolution,
    ConflictSide,
    ConflictUnit,
)
from capybase.verification import ValidationConfig, VerificationEngine


# ---------------------------------------------------------------------------
# Adapter: parse / enclosing_node / fingerprint
# ---------------------------------------------------------------------------


PY_SOURCE = """def greet():
    return 'hi'

def farewell():
    return 'bye'

class Config:
    value = 1
"""


@needs_ts
def test_enclosing_node_resolves_function():
    node = S.enclosing_node(PY_SOURCE, (1, 1), "python")
    assert node is not None
    assert node.node_type == "function"
    assert node.signature == "def greet():"
    assert "return 'hi'" in node.text


@needs_ts
def test_enclosing_node_resolves_class():
    node = S.enclosing_node(PY_SOURCE, (7, 7), "python")
    assert node is not None
    assert node.node_type == "class"
    assert node.signature == "class Config:"


@needs_ts
def test_enclosing_node_anchors_on_span_start():
    # A span that extends past a definition's body still resolves to that
    # definition, because we anchor on the span START line (robust to the
    # marker-block being wider than the base content it replaces).
    node = S.enclosing_node(PY_SOURCE, (1, 5), "python")
    assert node is not None
    assert node.node_type == "function"


@needs_ts
def test_fingerprint_stable_under_whitespace_and_comments():
    a = S.ast_fingerprint("def f():\n    return 1\n", "python")
    b = S.ast_fingerprint("def f():\n    # comment\n    return 1\n\n\n", "python")
    assert a is not None and b is not None
    assert a == b


@needs_ts
def test_fingerprint_differs_for_different_structure():
    a = S.ast_fingerprint("def f():\n    return 1\n", "python")
    b = S.ast_fingerprint("def f():\n    return 1\n    print(1)\n", "python")
    assert a != b


@needs_ts
def test_fingerprint_region_partitions_nodes():
    outside, inside = S.fingerprint_region(PY_SOURCE, "python", (0, 1))
    assert outside is not None and inside is not None
    # The outside region must mention farewell and Config (unchanged units).
    # The abstract fingerprint uses coarse kinds: function/class.
    assert outside.count("function") >= 1
    assert "class:Config" in outside


@needs_ts
def test_fingerprint_region_detects_outside_deletion():
    full = "def greet():\n    return 1\n\ndef farewell():\n    return 2\n"
    drop = "def greet():\n    return 1\n"  # farewell removed
    out_full, _ = S.fingerprint_region(full, "python", (1, 1))
    out_drop, _ = S.fingerprint_region(drop, "python", (1, 1))
    assert out_full != out_drop


@needs_ts
def test_rust_enclosing_node_impl():
    rs = """impl Counter {
    fn next(&self) -> u32 {
        self.count + 1
    }
}
"""
    assert S.is_available("rust")
    node = S.enclosing_node(rs, (2, 2), "rust")
    assert node is not None
    # The impl is a container-only scope; a span inside fn next resolves to the
    # method (kind "method"), not the impl. Mirrors tree-sitter, where impl_item
    # is a container whose body is enumerated, not an entity itself.
    assert node.node_type == "method"
    assert node.signature is not None and "fn next" in node.signature


def test_is_available_false_for_unsupported_language():
    assert S.is_available("cobol") is False


def test_enclosing_node_returns_none_for_unknown_language():
    assert S.enclosing_node("x = 1", (0, 0), "cobol") is None


def test_referenced_symbols_extracts_identifiers():
    names = S.referenced_symbols("    return greet(x) + Farewell.VALUE", "python")
    assert "greet" in names
    assert "Farewell" in names
    assert "VALUE" in names
    assert "return" not in names  # keywords excluded


def test_referenced_symbols_recovers_dynamic_dispatch_string_args():
    """Bug #7 (BUG D): string-blanking (to keep docstrings/prose out of the
    reference set) also hid identifiers passed as literal strings to dynamic-
    dispatch patterns: ``getattr(obj, "name")``, ``obj.__dict__["field"]``,
    ``d["key"]``. A cross-commit dependency referenced only this way was missed.
    The recovery pass scans the ORIGINAL text for these three dispatch shapes
    and adds the string-literal identifier to the reference set."""
    # getattr(obj, "method_name") — the "method_name" is a real reference.
    names = S.referenced_symbols('    fn = getattr(obj, "method_name")', "python")
    assert "method_name" in names, (
        f"getattr dynamic-dispatch reference lost: {names}"
    )
    # obj.__dict__["field"] — the "field" is a real reference.
    names2 = S.referenced_symbols('    v = obj.__dict__["field"]', "python")
    assert "field" in names2, f"__dict__ subscript reference lost: {names2}"
    # d["key"] — the "key" is a real reference (dict dispatch).
    names3 = S.referenced_symbols('    v = handlers["on_click"]', "python")
    assert "on_click" in names3, f"subscript dispatch reference lost: {names3}"


@pytest.mark.parametrize("lang,leaked_keyword", [
    ("go", "func"), ("go", "package"), ("go", "chan"), ("go", "defer"),
    ("rust", "fn"), ("rust", "crate"), ("rust", "unsafe"), ("rust", "let"),
    ("javascript", "typeof"), ("javascript", "await"), ("javascript", "undefined"),
    ("java", "synchronized"), ("java", "throws"), ("java", "instanceof"),
    ("csharp", "namespace"), ("kotlin", "fun"), ("swift", "guard"),
])
def test_referenced_symbols_filters_per_language_keywords(lang, leaked_keyword):
    """Each language's reserved keywords are filtered out of the symbol list —
    not just Python's. Previously ``referenced_symbols`` used Python's
    ``keyword.iskeyword`` for ALL languages, so Go ``func``/Rust ``crate``/JS
    ``typeof``/Java ``synchronized`` leaked into the cross-commit ``uses`` set
    and the dependency-drop check (where they could form spurious edges or
    trigger false 'dropped symbol' reports)."""
    syms = S.referenced_symbols(f"{leaked_keyword} real_symbol()", lang)
    assert leaked_keyword not in syms
    assert "real_symbol" in syms  # the actual reference survives


def test_referenced_symbols_unknown_language_degrades_gracefully():
    """An unrecognized language yields no keyword filtering (empty set), not
    Python's list — so symbols are extracted without false keyword matches.
    Better to over-extract (miss is safe) than to apply the wrong language's
    keyword list (the prior Python-only bug)."""
    syms = S.referenced_symbols("SELECT col FROM tbl", "sql")
    assert "col" in syms and "tbl" in syms


def test_referenced_symbols_no_two_letter_prefix_or_underscore_run_leak():
    """String blanking runs from the quote, not the prefix, so a raw/byte/f
    string prefix rides into the tokenizer as a bare 2-char token; and the
    raw-string blanker writes underscores, which the tokenizer read as one
    long identifier. The prefix pairs are reserved in every case spelling
    (the set held twelve of the sixteen — rB/Br/rF/Fr leaked), and a token
    made only of underscores is not a name."""
    assert S.referenced_symbols('x = rB"foo bar"', "python") == []
    assert S.referenced_symbols('x = Br"foo bar"', "python") == []
    assert S.referenced_symbols('x = rF"foo bar"', "python") == []
    assert S.referenced_symbols('x = Fr"foo bar"', "python") == []
    # every case spelling of the four pairs, and the raw body's underscore
    # run, stay out of the reference set
    for base in ("rb", "br", "rf", "fr"):
        for spelling in (base, base.upper(), base.upper()[0] + base[1],
                         base[0] + base[1].upper()):
            names = S.referenced_symbols(f'x = {spelling}"foo bar"', "python")
            assert spelling not in names, (spelling, names)
            assert not any(n.strip("_") == "" for n in names), (spelling, names)
    # an underscore-prefixed IDENTIFIER is still a name (only a token made
    # ONLY of underscores is refused)
    names = S.referenced_symbols("_private_helper(_x)", "python")
    assert "_private_helper" in names and "_x" in names, names


def test_referenced_symbols_keeps_types_and_values_for_real_code():
    """Realistic multi-language snippets: keywords filtered, real call targets
    and identifiers kept. Guards against an over-broad keyword set suppressing
    genuine symbol references."""
    # Go: helper() is a real dependency; func/package/int filtered.
    go = S.referenced_symbols(
        "package main\n\nfunc main() int {\n    return helper()\n}", "go")
    assert "helper" in go and "main" in go
    assert "func" not in go and "package" not in go and "int" not in go
    # Rust: compute() kept; fn/let/u32 filtered.
    rust = S.referenced_symbols(
        "fn run() -> u32 {\n    let x = compute();\n    x\n}", "rust")
    assert "compute" in rust and "run" in rust
    assert "fn" not in rust and "let" not in rust and "u32" not in rust


# ---------------------------------------------------------------------------
# AstPreservationValidator
# ---------------------------------------------------------------------------


def _unit(base, current, replayed, worktree, span, with_fingerprint=True):
    u = ConflictUnit(
        session_id="s",
        step_index=1,
        path="app.py",
        language="python",
        conflict_type="UU",
        unit_id="u",
        unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=base),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=current),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=replayed),
        original_worktree_text=worktree,
        marker_span=span,
    )
    # Mirror the PRODUCTION extractor: compute the base-outside fingerprint on
    # the marker-blanked WORKTREE (not the clean BASE blob). The worktree has
    # the conflict markers; blanking them to comments gives the structural
    # skeleton the spliced result must match. Using clean BASE diverges from
    # production (BASE has no markers) and masked the stale-marker_span bug.
    if with_fingerprint and S.is_available("python"):
        from capybase.verification import _blank_markers
        blanked_worktree = _blank_markers(worktree)
        outside, _ = S.fingerprint_region(blanked_worktree, "python", span)
        if outside is not None:
            u.structural_metadata["ast_fingerprint_base_outside"] = outside
    return u


def _candidate(resolved):
    return CandidateResolution(
        candidate_id="c",
        unit_id="u",
        model_name="m",
        prompt_version="resolve_text_block.v4",
        resolved_text=resolved,
    )


def _engine():
    return VerificationEngine.default(ValidationConfig())


@needs_ts
def test_ast_validator_passes_preserving_resolution():
    base = "def greet():\n    return 'hi'\n\ndef farewell():\n    return 'bye'\n"
    worktree = (
        "def greet():\n"
        "<<<<<<< H\n    return 'hi'\n"
        "=======\n    return 'howdy'\n"
        ">>>>>>> b\n"
        "\n"
        "def farewell():\n    return 'bye'\n"
    )
    unit = _unit(base, "    return 'hi'", "    return 'howdy'", worktree, (1, 5))
    cand = _candidate("    return ('hi', 'howdy')")
    res = _engine().verify(unit, cand)
    assert res.passed, [f.message for f in res.hard_failures]
    assert res.features.get("ast_preserved") is True
    assert res.features.get("ast_checked") is True


@needs_ts
def test_ast_validator_catches_injected_definition():
    # A model that injects a new top-level def inside what was greet's body.
    # This changes the structural fingerprint of nodes outside the span
    # (the file now has an extra function_definition), which the line-level
    # splice-scope check cannot detect.
    base = "def greet():\n    return 'hi'\n\ndef farewell():\n    return 'bye'\n"
    worktree = (
        "def greet():\n"
        "<<<<<<< H\n    return 'hi'\n"
        "=======\n    return 'howdy'\n"
        ">>>>>>> b\n"
        "\n"
        "def farewell():\n    return 'bye'\n"
    )
    unit = _unit(base, "    return 'hi'", "    return 'howdy'", worktree, (1, 5))
    cand = _candidate("    return ('hi', 'howdy')\ndef injected():\n    pass")
    res = _engine().verify(unit, cand)
    assert not res.passed
    assert any(f.validator == "ast_preservation" for f in res.hard_failures)
    assert res.features.get("ast_preserved") is False


@needs_ts
def test_ast_validator_inert_without_base_fingerprint():
    worktree = "def f():\n<<<<<<< H\n    return 1\n=======\n    return 2\n>>>>>>> b\n"
    unit = _unit(
        "def f():\n    pass",
        "    return 1",
        "    return 2",
        worktree,
        (1, 5),
        with_fingerprint=False,
    )
    cand = _candidate("    return 3")
    res = _engine().verify(unit, cand)
    assert res.features.get("ast_checked") is False
    # s27-71 (B6): an inert check records NO preservation credit — the
    # old ast_preserved=True inflated the quality-proxy score for every
    # unchecked candidate.
    assert "ast_preserved" not in res.features


# ---------------------------------------------------------------------------
# Extractor enrichment (integration)
# ---------------------------------------------------------------------------


class _FakeGit:
    """Yields a clean BASE and a marker-laden worktree for one unit."""

    def __init__(self, base, worktree):
        self._base = base
        self._worktree = worktree

    def read_stage_blob(self, path, stage):
        return self._base.encode("utf-8")

    def read_worktree_file(self, path):
        return self._worktree.encode("utf-8")


@needs_ts
def test_extractor_populates_structural_metadata():
    from capybase.config import StructuralConfig
    from capybase.conflict_extractor import ConflictExtractor

    base = "def greet():\n    return 'hi'\n"
    worktree = (
        "def greet():\n<<<<<<< H\n    return 'hi'\n"
        "=======\n    return 'howdy'\n>>>>>>> b\n"
    )
    ex = ConflictExtractor(
        _FakeGit(base, worktree), structural_config=StructuralConfig(), structural_context=True
    )
    units = ex.extract_file_units("app.py", 1, "s")
    assert len(units) == 1
    u = units[0]
    assert u.unit_kind == "ast_region"
    assert u.structural_metadata.get("enclosing_node_type") == "function"
    assert u.structural_metadata.get("enclosing_node_signature") == "def greet():"
    assert "ast_fingerprint_base_outside" in u.structural_metadata
    assert u.enclosing_symbol == "def greet():"


@needs_ts
def test_extractor_inert_when_structural_disabled():
    from capybase.conflict_extractor import ConflictExtractor

    base = "def greet():\n    return 'hi'\n"
    worktree = (
        "def greet():\n<<<<<<< H\n    return 'hi'\n"
        "=======\n    return 'howdy'\n>>>>>>> b\n"
    )
    ex = ConflictExtractor(_FakeGit(base, worktree))  # no structural_config
    units = ex.extract_file_units("app.py", 1, "s")
    u = units[0]
    assert u.unit_kind == "text_marker_block"
    assert "enclosing_node_type" not in u.structural_metadata


# ---------------------------------------------------------------------------
# Context builder surfacing
# ---------------------------------------------------------------------------


@needs_ts
def test_context_builder_surfaces_enclosing_node():
    from capybase.config import StructuralConfig
    from capybase.conflict_extractor import ConflictExtractor
    from capybase.context_builder import ResolveContextBuilder

    base = "def greet():\n    return 'hi'\n\ndef farewell():\n    return 'bye'\n"
    worktree = (
        "def greet():\n<<<<<<< H\n    return 'hi'\n"
        "=======\n    return 'howdy'\n>>>>>>> b\n"
        "\ndef farewell():\n    return 'bye'\n"
    )
    # Use the extractor to build a properly enriched unit (the context builder
    # reads enclosing_node_type from structural_metadata, which only the
    # extractor populates — not the bare _unit helper).
    ex = ConflictExtractor(
        _FakeGit(base, worktree), structural_config=StructuralConfig(), structural_context=True
    )
    unit = ex.extract_file_units("app.py", 1, "s")[0]
    ctx = ResolveContextBuilder(context_lines=5).build(unit)
    assert ctx.structural_view.get("enclosing_node_type") == "function"
    assert ctx.structural_view.get("enclosing_node_signature") == "def greet():"


# ---------------------------------------------------------------------------
# Fourth-pass: Consumer-side container-scope leak in enumerate_entities.
# ---------------------------------------------------------------------------


@needs_ts
def test_enumerate_entities_skips_container_scope_at_module_level():
    """The whole-module path (``container_span=None``) of enumerate_entities
    used to emit top-level ``impl``/``mod``/``namespace`` container-scope units
    as entities — whereas ``_all_flat_entities`` and ``duplicate_definitions``
    both skip them. Same container block, three different answers. After the
    fix, the whole-module path also skips container-scope units (an impl is a
    distinct scope, not an entity). The whole-module path returns top-level
    units only (children are surfaced via container_span queries), so we assert
    the impl is absent and the top-level struct is present."""
    from capybase.adapters import abstract_parser
    src = (
        "impl Config {\n"
        "    fn new() -> Self { Self {} }\n"
        "    fn load(&self) -> i32 { 0 }\n"
        "}\n"
        "\n"
        "pub struct Config {\n"
        "    name: String,\n"
        "}\n"
    )
    ents = S.enumerate_entities(src, "rust", container_span=None)
    assert ents is not None
    names = [e.name for e in ents]
    kinds = [e.kind for e in ents]
    # The impl block (container-scope) must NOT appear as an entity — neither
    # under a name nor as an anonymous None entity.
    assert "impl Config" not in names and None not in names, (
        f"container-scope impl must not be emitted as an entity; got names={names} kinds={kinds}"
    )
    # The top-level struct Config IS an entity.
    assert "Config" in names, f"struct Config must be an entity; got {names}"


# --- D-1 (round 8): match_entities must agree with canonical rename core ---


def test_r8_match_entities_rust_rename_with_comment():
    r"""match_entities (used by dropped_entities / preservation_coverage /
    unattributed_entities — the validator-facing rename path) must agree with
    the canonical detect_renames_2way: a Rust rename that also drops a ``//``
    comment must PAIR. Previously match_entities used the comment-PRESERVING
    entity_body_fingerprint, so the comment difference broke pairing — causing
    a false 'dropped entity' flag while the resolver/3-way-diff correctly
    recognized the rename."""
    from capybase.adapters.structural import Entity, match_entities
    b = Entity(kind="function", name="loadData",
               body="fn loadData() {\n    let x = 1; // note\n    x\n}", span=(0, 3))
    s = Entity(kind="function", name="fetchData",
               body="fn fetchData() {\n    let x = 1;\n    x\n}", span=(0, 3))
    matches = match_entities([b], [s], lang="rust")
    kinds = [m.kind for m in matches]
    assert "renamed" in kinds or "possibly_renamed" in kinds, (
        f"a Rust rename dropping a // comment must pair in match_entities; got {kinds}"
    )


# --- D.2 (round 10): match_entities must not pair two sources to one target ---


def test_r10_match_entities_no_double_pair_to_one_target():
    r"""match_entities iterates sources and pairs each independently — nothing
    prevented two sources from pairing to the SAME target. When two side
    entities (a, b) with identical bodies are both gone from the resolution,
    both pair to the single resolved entity c as renames, reporting 100%
    preservation when one was genuinely dropped. Add a consumed_target guard
    (mirroring detect_renames_2way's consumed_base_ids)."""
    from capybase.adapters.structural import preservation_coverage
    base = "def shared():\n    return 0\n"
    side = "def shared():\n    return 0\ndef a():\n    return 1\ndef b():\n    return 1\n"
    resolved = "def shared():\n    return 0\ndef c():\n    return 1\n"
    cov = preservation_coverage(base, side, resolved, "python")
    # c can be a rename of a OR b, not both. One of them is genuinely dropped.
    assert cov.preserved == 1, (
        f"two identical-body sources can't both rename to one target; "
        f"expected preserved=1, got {cov.preserved}"
    )
    assert len(cov.dropped) == 1, (
        f"expected exactly one dropped entity; got {[d.name for d in cov.dropped]}"
    )


# ---------------------------------------------------------------------------
# Round 44 — structural diff + context: convergence, deleted-by-both imports
# ---------------------------------------------------------------------------


def test_r44_identical_convergence_not_a_conflict():
    """r44 (HIGH): when both sides make the IDENTICAL change to the same body
    (true convergence), the diff flagged MODIFIED_BOTH — a structural conflict
    — misleading the model to "synthesize" an already-agreed change. Now
    recognizes convergence (left == right) as an agreed change, not a conflict."""
    from capybase.adapters.structural_diff import compute_structural_diff_3way
    base = "def foo():\n    return old_value\n"
    left = "def foo():\n    return new_value\n"   # both sides converge
    right = "def foo():\n    return new_value\n"
    diff = compute_structural_diff_3way(base, left, right, "python")
    assert len(diff.structural_conflicts) == 0, (
        f"identical convergence flagged as conflict: {len(diff.structural_conflicts)}"
    )


def test_r44_genuine_modified_both_still_conflict():
    """r44 REGRESSION: when both sides modify DIFFERENTLY, it's still a genuine
    conflict. The convergence fix must not mask real divergent edits."""
    from capybase.adapters.structural_diff import compute_structural_diff_3way
    base = "def foo():\n    return old\n"
    left = "def foo():\n    return left\n"   # divergent
    right = "def foo():\n    return right\n"
    diff = compute_structural_diff_3way(base, left, right, "python")
    assert len(diff.structural_conflicts) >= 1, (
        f"divergent modified-both must still conflict; got {len(diff.structural_conflicts)}"
    )


def test_r44_deleted_by_both_import_not_resurrected():
    """r44 (HIGH): an import deleted by BOTH sides was resurrected in the
    structural context's 'merged imports must include' directive — the model
    was told to re-add an import both branches deliberately removed (silent
    wrong output). Now a deleted-by-both import is excluded from survivors."""
    import capybase.adapters.abstract_parser  # resolve import cycle
    from capybase.adapters.structural_diff import compute_structural_diff_3way
    from capybase.adapters.structural_context import render_structural_context
    base = "import os\n\ndef foo(): return 1\n"
    left = "import re\n\ndef foo(): return 1\n"   # drops os, adds re
    right = "\ndef foo(): return 1\n"              # drops os
    diff = compute_structural_diff_3way(base, left, right, "python")
    ctx = render_structural_context(diff)
    # 'os' was deleted by both sides — must NOT appear in "must include".
    assert "must include: os" not in ctx and "must include: os," not in ctx, (
        f"deleted-by-both import 'os' resurrected: {ctx!r}"
    )


def test_rr19_29_convergence_label_is_take_either_side():
    """RR19-29 BOTH LEGS REJECTED against pinned design; this witness
    freezes leg 1's exact surface. Leg 1 wanted a new
    MODIFIED_BOTH_CONVERGED kind for identical convergence — but the
    r44 fix's documented intent is 'agreed change; take either side'
    (MODIFIED_LEFT, rendered as a current-side modification, zero
    conflicts — pinned just above), NO consumer reads the aggregate
    modified-left/right lists (every consumer dispatches on the
    alignment's change_kind), and the vocabulary is a CLOSED frozenset
    with an import-time label-coverage invariant — expanding it is a
    cross-module redesign with no buyer. Leg 2 (clean 1-sided rename
    pairing) is frozen by test_rename_one_sided_other_keeps_original
    ('Conservative-correct': the original still lives on the keeper's
    side, so the body-identical add is a genuine ADDITION, not a
    rename) and the RR-N-74 pin's 'only the CLEAN keeper is excluded'
    — the RR-F-38 doctrine: a copy that happens to share the body must
    not pair."""
    from capybase.adapters.structural_diff import (
        _CHANGE_KIND_MODIFIED_LEFT, compute_structural_diff_3way)
    base = "def foo():\n    return old_value\n"
    left = "def foo():\n    return new_value\n"
    right = "def foo():\n    return new_value\n"
    diff = compute_structural_diff_3way(base, left, right, "python")
    assert len(diff.structural_conflicts) == 0
    kinds = {a.change_kind for a in diff.aligned}
    assert kinds == {_CHANGE_KIND_MODIFIED_LEFT}, kinds


def test_rr24_21_the_enclosing_annotation_trusts_the_worktree_symbol():
    """RR24-21 (fails pre-fix, reproduced end to end): the enclosing
    annotation compared the WORKTREE anchor (marker_span) against
    BASE-file unit spans — with 6 padding lines above the conflict,
    a conflict inside authenticate annotated 'inside:
    FUNCTION process_request' (actively misleading orientation; the
    probe drives the real extractor's parse_marker_blocks and the
    real render path). THE BLUEPRINT REJECTED AS INEFFECTIVE for
    its own victim: searching the aligned units too just adds two
    MORE fragment coordinate systems — none is worktree
    coordinates, so the mismatch survives with more wrong matches
    available. FIX: the extractor's enclosing_symbol (computed IN
    the worktree, ground-truth coordinates) is the primary path —
    the kind resolves by NAME across the diff's units and the
    mismatched spans are never consulted; the coordinate search
    stays as the fallback for symbol-less callers. RESIDUAL: the
    extractor's heuristic is Python-only (def/class), so non-Python
    units without structural enrichment keep the fallback."""
    import capybase.adapters.abstract_parser  # noqa: F401 (cycle-safe)
    from capybase.adapters import structural_context as sc
    from capybase.adapters.structural_diff import \
        compute_structural_diff_3way
    from capybase.conflict_extractor import parse_marker_blocks
    from capybase.conflict_model import ConflictSide, ConflictUnit

    base = ("def top():\n    pass\n\n\ndef authenticate():\n"
            "    return 1\n\n\ndef process_request():\n"
            "    return 2\n")
    wt = ("def top():\n    pass\n" + "# pad\n" * 6 +
          "<<<<<<< HEAD\ndef authenticate():\n    return 9\n"
          "=======\ndef authenticate():\n    return 8\n>>>>>>> t\n"
          "def process_request():\n    return 2\n")
    block = parse_marker_blocks(wt)[0]
    unit = ConflictUnit(
        session_id="s", step_index=0, unit_id="u1", path="s.py",
        base=ConflictSide(label="BASE", text=base),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE",
                             text=block.current_text),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE",
                              text=block.replayed_text),
        original_worktree_text=wt, marker_span=block.span,
        enclosing_symbol="authenticate",
    )
    diff = compute_structural_diff_3way(
        unit.base.text, unit.current.text, unit.replayed.text,
        language="python")
    # the symbol path names the RIGHT unit with its kind
    out = sc.render_structural_context(
        diff, conflict_span=unit.marker_span,
        enclosing_symbol=unit.enclosing_symbol)
    assert "This conflict is inside: FUNCTION authenticate" in out
    # the legacy path still misfires on this shape (the disease,
    # frozen honestly) — and stays available for symbol-less callers
    out_legacy = sc.render_structural_context(
        diff, conflict_span=unit.marker_span)
    assert "process_request" in out_legacy
    # an unshifted file keeps the legacy fallback correct (control)
    wt0 = wt.replace("# pad\n" * 6, "")
    block0 = parse_marker_blocks(wt0)[0]
    out0 = sc.render_structural_context(
        diff, conflict_span=(block0.span[0], block0.span[1]))
    assert "authenticate" in out0
