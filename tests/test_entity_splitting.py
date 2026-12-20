"""Tests for entity-boundary sub-conflict splitting (oversized-splitting v3).

Covers the core invariants of ``_split_unit_at_entities``:

* the sub-spans exactly partition the parent marker_span (no gaps, no overlaps),
* a splice round-trip over the sub-spans is clean (no marker scaffolding leaks),
* the gates (region size, language, disabled flag, no entities) are no-ops,
* lopsided add conflicts split on the structure-carrying side,
* symmetric conflicts require matching entity counts (decline otherwise),
* sub-units get distinct ids and traceability metadata,
* the Shared Resolution Context block renders + truncates correctly.

These tests build ``ConflictUnit`` objects directly (no git) so they exercise
the pure splitting logic quickly and deterministically.
"""
from __future__ import annotations

from capybase.adapters.parsers import splice_all_resolutions
from capybase.conflict_extractor import (
    ConflictExtractor,
    _hoist_points_out_of_conditionals,
    _split_unit_at_entities,
)
from capybase.conflict_model import ConflictSide, ConflictUnit
from capybase.config import FutureConfig
from capybase.resolution_engine import _sibling_resolutions_block


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_unit(
    worktree: str,
    marker_span: tuple[int, int],
    cur_text: str,
    rep_text: str,
    *,
    path: str = "t.c",
    language: str = "c",
    base_text: str = "",
    unit_id: str = "t.c:0:0",
) -> ConflictUnit:
    """Build a marker-block ConflictUnit for direct splitting tests."""
    return ConflictUnit(
        session_id="s",
        step_index=0,
        path=path,
        language=language,
        conflict_type="UU",
        unit_id=unit_id,
        unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=base_text),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=cur_text),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=rep_text),
        original_worktree_text=worktree,
        marker_span=marker_span,
        enclosing_symbol=None,
    )


def _two_func_block() -> tuple[str, tuple[int, int], str, str]:
    """A symmetric two-function C conflict: func_a and func_b in both sides.

    Returns (worktree, marker_span, current_text, replayed_text).
    """
    worktree = "\n".join([
        "#include <stdio.h>",      # 0
        "<<<<<<<",                 # 1
        "int func_a(int x) {",     # 2
        "    return x + 1;",       # 3
        "}",                       # 4
        "",                        # 5
        "int func_b(int y) {",     # 6
        "    return y * 2;",       # 7
        "}",                       # 8
        "=======",                 # 9
        "int func_a(int x) {",     # 10
        "    return x + 10;",      # 11
        "}",                       # 12
        "",                        # 13
        "int func_b(int y) {",     # 14
        "    return y * 20;",      # 15
        "}",                       # 16
        ">>>>>>>",                 # 17
        "static int tail = 0;",    # 18
    ])
    wt = worktree.split("\n")
    cur = "\n".join(wt[2:9])
    rep = "\n".join(wt[10:17])
    return worktree, (1, 17), cur, rep


# ---------------------------------------------------------------------------
# Partition + splice invariants
# ---------------------------------------------------------------------------

def test_partition_is_exact_contiguous_non_overlapping():
    """Sub-spans must tile the parent span with no gaps or overlaps."""
    worktree, span, cur, rep = _two_func_block()
    parent = _make_unit(worktree, span, cur, rep)
    subs = _split_unit_at_entities(parent, min_region_lines=8, min_sub_lines=3)

    assert len(subs) >= 2, "expected the two-function block to split"
    spans = sorted(s.marker_span for s in subs)
    # Covers the parent exactly.
    assert spans[0][0] == span[0]
    assert spans[-1][1] == span[1]
    # Contiguous + non-overlapping.
    for i in range(len(spans) - 1):
        assert spans[i][1] < spans[i + 1][0], "spans overlap"
        assert spans[i + 1][0] == spans[i][1] + 1, "gap between sub-spans"


def test_splice_round_trip_is_marker_free():
    """Splicing placeholders into every sub-span yields a clean, marker-free file."""
    worktree, span, cur, rep = _two_func_block()
    parent = _make_unit(worktree, span, cur, rep)
    subs = _split_unit_at_entities(parent, min_region_lines=8, min_sub_lines=3)
    assert len(subs) >= 2

    spans_and_texts = [(s.marker_span, f"RES{k}") for k, s in enumerate(subs)]
    out = splice_all_resolutions(worktree, spans_and_texts)
    # No conflict scaffolding leaked.
    for marker in ("<<<<<<<", "=======", ">>>>>>>"):
        assert marker not in out
    # Every placeholder landed.
    for k in range(len(subs)):
        assert f"RES{k}" in out


def test_symmetric_split_aligns_sides():
    """Sub-unit i's current + replayed carry the SAME entity (func_a / func_b)."""
    worktree, span, cur, rep = _two_func_block()
    parent = _make_unit(worktree, span, cur, rep)
    subs = _split_unit_at_entities(parent, min_region_lines=8, min_sub_lines=3)
    assert len(subs) == 2

    # First sub-unit: func_a in both sides.
    assert "func_a" in subs[0].current.text
    assert "func_a" in subs[0].replayed.text
    assert "func_b" not in subs[0].current.text
    # Second sub-unit: func_b in both sides.
    assert "func_b" in subs[1].current.text
    assert "func_b" in subs[1].replayed.text


# ---------------------------------------------------------------------------
# Gates (no-op conditions)
# ---------------------------------------------------------------------------

def test_below_min_region_lines_is_noop():
    """A small block returns [unit] unchanged."""
    worktree, span, cur, rep = _two_func_block()
    parent = _make_unit(worktree, span, cur, rep)
    # region is 17 lines; require 100 -> no split.
    subs = _split_unit_at_entities(parent, min_region_lines=100, min_sub_lines=3)
    assert subs == [parent]


def test_splittable_langs_gate_python_and_rust_in():
    """THE language gate (the LANGS-extension arc): python joined by
    measurement; rust joined when the registered revisit condition — a
    parser-quality fix, never a gate change alone — was MET: the
    true-top-level delimiter law (mid-construct fragments that close
    their enclosing constructs dip below zero; points qualify only at
    the recovered true top) plus the rust ``let`` FileIR law (a rust
    ``let`` is only ever a local — ``let``-headed field units dropped).
    Post-fix census: the indented-point disease collapsed (23 -> 6 of
    79), 21 regions would split, the diseased samples verify clean."""
    from capybase.conflict_extractor import ConflictExtractor
    assert ConflictExtractor._SPLITTABLE_LANGS == frozenset(
        {"c", "cpp", "c++", "python", "rust"})


def test_python_multi_def_block_splits():
    """The python capability (the machinery is language-agnostic; the
    gate was the only barrier — live-probed before extending): a
    three-def oversized python block splits one sub-unit per def, the
    spans tiling the parent."""
    def _fn(name, n=20):
        body = [f"    v_{name}_{i} = {i}  # pad" for i in range(n)]
        return f"def {name}(x):\n" + "\n".join(body) + "\n    return x\n"

    cur = _fn("alpha") + "\n" + _fn("beta") + "\n" + _fn("gamma")
    rep = _fn("alpha") + "\n" + _fn("beta") + "\n" + _fn("gamma")
    worktree = "\n".join(
        ["<<<<<<< HEAD"] + cur.split("\n") + ["======="]
        + rep.split("\n") + [">>>>>>> branch"])
    span = (0, len(worktree.split("\n")) - 1)
    parent = _make_unit(worktree, span, cur, rep,
                        path="t.py", language="python")
    subs = _split_unit_at_entities(parent)
    assert len(subs) == 3, f"expected one sub-unit per def, got {len(subs)}"
    joined = "\n".join(s.current.text for s in subs)
    for name in ("alpha", "beta", "gamma"):
        assert f"def {name}(x):" in joined
    spans = sorted(s.marker_span for s in subs)
    assert spans[0][0] == span[0] and spans[-1][1] == span[1]


def test_no_entity_boundary_is_noop():
    """A single large function body (no interior entity) is not split."""
    # One big function, no second entity -> no interior split point.
    body = "int big(void) {\n" + "    int x = 0;\n" * 30 + "}\n"
    worktree = "\n".join([
        "<<<<<<<",
        *body.splitlines(),
        "=======",
        *body.splitlines(),
        ">>>>>>>",
    ])
    wt = worktree.split("\n")
    span = (0, len(wt) - 1)
    cur = "\n".join(wt[1:wt.index([l for l in wt if l.startswith("=======")][0])])
    rep = cur
    parent = _make_unit(worktree, span, cur, rep)
    subs = _split_unit_at_entities(parent, min_region_lines=20, min_sub_lines=8)
    assert subs == [parent]


def test_split_is_adaptive_below_threshold():
    """Splitting is always-on but adaptive: a region below ``entity_split_min_lines``
    is returned unchanged (no master flag)."""
    worktree, span, cur, rep = _two_func_block()
    parent = _make_unit(worktree, span, cur, rep)

    ex = ConflictExtractor.__new__(ConflictExtractor)  # bypass git
    ex.structural_config = None
    # Default min_region_lines=40 — the _two_func_block region (~24 lines) is
    # below it, so splitting declines and the unit passes through unchanged.
    ex.future_config = FutureConfig()
    assert ex._split_units([parent]) == [parent]

    # And a None future_config falls back to the same defaults.
    ex.future_config = None
    assert ex._split_units([parent]) == [parent]


# ---------------------------------------------------------------------------
# Lopsided (one-sided add) handling
# ---------------------------------------------------------------------------

def test_lopsided_add_splits_on_structure_carrying_side():
    """One side empty/degenerate, the other adds N functions -> N sub-units."""
    # replayed adds 3 multi-line functions; current is a single stale comment.
    def _fn(name: str) -> str:
        return "\n".join([
            f"static int {name}(int x) {{",
            "    int r = x;",
            "    r = r + 1;",
            "    r = r * 2;",
            "    return r;",
            "}",
        ])
    rep = "\n".join([_fn("fa"), _fn("fb"), _fn("fc")])
    cur = "/* stale comment */"
    worktree = "\n".join(["<<<<<<<", cur, "=======", rep, ">>>>>>>"])
    wt = worktree.split("\n")
    span = (0, len(wt) - 1)
    parent = _make_unit(worktree, span, cur, rep)

    subs = _split_unit_at_entities(parent, min_region_lines=8, min_sub_lines=4)
    # Should split the replayed side into per-function sub-units.
    assert len(subs) >= 2, f"expected split, got {len(subs)}"
    # Partition still exact.
    spans = sorted(s.marker_span for s in subs)
    assert spans[0][0] == span[0] and spans[-1][1] == span[1]
    for i in range(len(spans) - 1):
        assert spans[i][1] < spans[i + 1][0]
    # Splice round-trip clean.
    out = splice_all_resolutions(
        worktree, [(s.marker_span, f"R{k}") for k, s in enumerate(subs)]
    )
    for marker in ("<<<<<<<", "=======", ">>>>>>>"):
        assert marker not in out


def test_mismatched_entity_counts_declines():
    """Symmetric sides with different entity counts return [unit] (no mis-split)."""
    # current adds 2 functions; replayed adds 3 -> counts differ -> decline.
    cur = "int fa(void){return 1;}\nint fb(void){return 2;}"
    rep = "int fa(void){return 1;}\nint fb(void){return 2;}\nint fc(void){return 3;}"
    worktree = "\n".join(["<<<<<<<", cur, "=======", rep, ">>>>>>>"])
    wt = worktree.split("\n")
    span = (0, len(wt) - 1)
    parent = _make_unit(worktree, span, cur, rep)
    subs = _split_unit_at_entities(parent, min_region_lines=8, min_sub_lines=3)
    assert subs == [parent]


# ---------------------------------------------------------------------------
# Base fragmentation (Problem 2 fix): empty base enables deterministic resolve
# ---------------------------------------------------------------------------

def test_lopsided_subunits_get_empty_base_for_deterministic_resolve():
    """A one-sided-add sub-unit must NOT inherit the whole-file base.

    Inheriting the parent's whole-merge-base base makes the structural resolver
    see a base-vs-side conflict and decline — forcing a model call the design
    intends to be free. With an empty (per-fragment) base the sub-unit is a pure
    add/add that the deterministic cascade resolves with zero model calls.
    """
    from capybase.structural_resolver import resolve_structurally

    def _fn(name: str) -> str:
        return "\n".join([
            f"static int {name}(int x) {{",
            "    int r = x;",
            "    r = r + 1;",
            "    r = r * 2;",
            "    return r;",
            "}",
        ])
    rep = "\n".join([_fn("fa"), _fn("fb"), _fn("fc")])
    cur = "/* stale comment */"
    # Parent carries a LARGE whole-file base (the normal extractor shape).
    big_base = "/* whole merge-base file */\n" + "int noise = 0;\n" * 200
    worktree = "\n".join(["<<<<<<<", cur, "=======", rep, ">>>>>>>"])
    wt = worktree.split("\n")
    span = (0, len(wt) - 1)
    parent = _make_unit(worktree, span, cur, rep, base_text=big_base)

    subs = _split_unit_at_entities(parent, min_region_lines=8, min_sub_lines=4)
    assert len(subs) >= 2
    # The additive sub-units (empty current) must have an empty base, so the
    # structural resolver treats them as one-sided additions.
    resolved = 0
    for su in subs:
        if not su.current.text.strip() and su.replayed.text.strip():
            assert su.base.text == "", (
                f"additive sub-unit {su.unit_id} must have empty base, got "
                f"{len(su.base.text)} chars"
            )
            assert resolve_structurally(su).resolved, (
                f"additive sub-unit {su.unit_id} should resolve deterministically"
            )
            resolved += 1
    assert resolved >= 2, "expected at least 2 deterministically-resolved sub-units"


def test_subunit_function_context_derived_from_side_text():
    """Problem 1: sub-unit enclosing-function context comes from the side text,
    not the proportional marker_span worktree walk."""
    from capybase.resolution_engine import _function_local_context

    def _fn(name: str) -> str:
        return "\n".join([
            f"static int {name}(int x) {{",
            "    return x + 1;",
            "}",
        ])
    rep = "\n".join([_fn("alpha"), _fn("beta")])
    cur = "/* stale */"
    worktree = "\n".join(["<<<<<<<", cur, "=======", rep, ">>>>>>>"])
    wt = worktree.split("\n")
    span = (0, len(wt) - 1)
    parent = _make_unit(worktree, span, cur, rep)
    subs = _split_unit_at_entities(parent, min_region_lines=8, min_sub_lines=3)
    assert len(subs) >= 2

    # Each sub-unit's function-local context must name the function it resolves,
    # derived from its replayed side — NOT walk the worktree (which would land
    # on marker scaffolding).
    names_in_ctx = []
    for su in subs:
        if su.replayed.text.strip():
            ctx = _function_local_context(su)
            names_in_ctx.append(ctx)
    # At least one sub-unit's context names 'alpha' or 'beta' from its side.
    joined = "\n".join(names_in_ctx)
    assert "alpha" in joined or "beta" in joined, (
        f"expected side-derived function names in context, got:\n{joined}"
    )
    # And the context must not be polluted by marker scaffolding.
    assert "<<<<<<<" not in joined and "=======" not in joined


def _c_unit(worktree: str) -> ConflictUnit:
    """The worktree's one marker block as a C marker unit."""
    wt = worktree.split("\n")
    start = next(i for i, ln in enumerate(wt) if ln.startswith("<<<<<<<"))
    end = next(i for i, ln in enumerate(wt) if ln.startswith(">>>>>>>"))
    return _make_unit(worktree, (start, end), "        return y;\n",
                      "        return -y;\n")


def test_the_function_walk_names_the_signature_not_a_control_line():
    """The main walk (a marker unit, no sub-units). Walking up from the
    conflict with open braces counted negative, the walk is inside the
    function body until it crosses the function's own ``{``. Depth 0
    holds on every body line, so a ``<= 0`` gate fired on the first line
    above the conflict: any body line with an unmatched ``(`` and no
    trailing ``;`` — ``if (y > 0)``, ``while (running)``, a ``for`` head,
    ``switch (x)`` — was rendered as the enclosing function, and the
    signature collected body lines. The gate is the function's own
    brace."""
    from capybase.resolution_engine import _function_local_context

    block = ["<<<<<<< HEAD", "        return y;", "=======",
             "        return -y;", ">>>>>>> feat"]
    # a braceless control line above the conflict
    ctx = _function_local_context(_c_unit("\n".join([
        "int compute(int x)", "{", "    int y = x * 2;", "    if (y > 0)",
        *block, "    return 0;", "}"])))
    first = ctx.splitlines()[0] if ctx else ""
    assert "int compute(int x)" in first, ctx        # pre-fix: if (y > 0)
    assert "if (y > 0)" not in first, ctx
    # the same below a while head
    ctx = _function_local_context(_c_unit("\n".join([
        "int compute(int x)", "{", "    while (running)",
        *block, "    return 0;", "}"])))
    assert "int compute(int x)" in (ctx.splitlines() or [""])[0], ctx
    # the conflict directly after the opening brace
    ctx = _function_local_context(_c_unit("\n".join([
        "int compute(int x)", "{", *block, "    return 0;", "}"])))
    assert "int compute(int x)" in (ctx.splitlines() or [""])[0], ctx
    # a K&R one-line header fires, on itself
    ctx = _function_local_context(_c_unit("\n".join([
        "int compute(int x) {", *block, "    return 0;", "}"])))
    assert "int compute(int x)" in (ctx.splitlines() or [""])[0], ctx
    # a top-level conflict above only ;-terminated lines names nothing
    assert _function_local_context(_c_unit("\n".join([
        "int a = 1;", *block, "int b = 2;"]))) == ""


# ---------------------------------------------------------------------------
# Sub-unit identity + traceability
# ---------------------------------------------------------------------------

def test_distinct_unit_ids_and_traceability_metadata():
    """Each sub-unit has a distinct id and records its parent + index."""
    worktree, span, cur, rep = _two_func_block()
    parent = _make_unit(worktree, span, cur, rep)
    subs = _split_unit_at_entities(parent, min_region_lines=8, min_sub_lines=3)
    assert len(subs) >= 2

    ids = [s.unit_id for s in subs]
    assert len(set(ids)) == len(ids), "sub-unit ids must be distinct"
    for k, s in enumerate(subs):
        assert s.unit_id == f"{parent.unit_id}#s{k}"
        assert s.structural_metadata["parent_unit_id"] == parent.unit_id
        assert s.structural_metadata["sub_unit_index"] == k
        assert s.structural_metadata["sub_unit_count"] == len(subs)


def test_whole_file_unit_is_never_split():
    """A whole-file unit (marker_span None) passes through _split_units."""
    wf = _make_unit("x", (0, 0), "a", "b")
    wf.marker_span = None
    wf.unit_kind = "whole_file"
    ex = ConflictExtractor.__new__(ConflictExtractor)
    ex.structural_config = None
    ex.future_config = FutureConfig()
    assert ex._split_units([wf]) == [wf]


# ---------------------------------------------------------------------------
# Shared Resolution Context (SRC) prompt block
# ---------------------------------------------------------------------------

def test_src_block_empty_without_siblings():
    u = _make_unit("x", (0, 0), "a", "b")
    assert _sibling_resolutions_block(u) == ""


def test_src_block_renders_siblings():
    u = _make_unit("x", (0, 0), "a", "b")
    u.structural_metadata["sibling_resolutions"] = [
        "int fa(void){return 1;}",
        "struct Bar{int x;};",
    ]
    block = _sibling_resolutions_block(u)
    assert "Already resolved" in block
    assert "int fa(void)" in block
    assert "struct Bar" in block


def test_src_block_truncates_long_siblings():
    u = _make_unit("x", (0, 0), "a", "b")
    u.structural_metadata["sibling_resolutions"] = ["x" * 5000]
    block = _sibling_resolutions_block(u, max_tokens=100)
    assert "truncated" in block
    # ~400 chars budget + framing; well under the 5000-char input.
    assert len(block) < 1000


def test_src_block_bounds_through_the_shared_estimator():
    """The sibling-resolution block is bounded by the shared token
    estimator, not a local chars-per-token constant: a body the
    estimator reads as over-budget is truncated even when a
    4-chars-per-token reading would pass it whole."""
    u = _make_unit("x", (0, 0), "a", "b")
    # 35 ASCII chars: the shared estimator reads 35//3 = 11 tokens,
    # over a 10-token budget, while 35 <= 10*4 leaves the local
    # chars-per-token constant passing it whole.
    u.structural_metadata["sibling_resolutions"] = ["a" * 35]
    assert "truncated" in _sibling_resolutions_block(u, max_tokens=10)
    # the estimator's own boundary does not move: 11 tokens fits a
    # 12-token budget untouched
    assert "truncated" not in _sibling_resolutions_block(u, max_tokens=12)


# ---------------------------------------------------------------------------
# Preprocessor (#if/#endif) safety — never cut inside a conditional block
# ---------------------------------------------------------------------------

def test_points_inside_a_conditional_lift_to_its_opening_line():
    """Direct unit test of the lift: a point inside a conditional moves to
    the line where that conditional opens, and a point outside stays. A cut
    at the opening line keeps the block whole — the next fragment starts
    there and carries the conditional to its #endif."""
    text = "\n".join([
        "int top(void){return 9;}",  # 0  depth 0
        "#if defined(X)",            # 1  depth 0 -> 1
        "int a(void){return 0;}",    # 2  depth 1 (INSIDE)
        "int b(void){return 1;}",    # 3  depth 1 (INSIDE)
        "#endif",                    # 4  depth 1 -> 0
        "int c(void){return 2;}",    # 5  depth 0 (OUTSIDE)
        "#ifdef Y",                  # 6  depth 0 -> 1
        "int d(void){return 3;}",    # 7  depth 1 (INSIDE)
        "#endif",                    # 8  depth 1 -> 0
    ])
    # 2 and 3 lift to 1 (one boundary); 7 lifts to 6; 5 stays.
    assert _hoist_points_out_of_conditionals(text, [2, 3, 5, 7]) == [1, 5, 6]
    # a seam on a closer or on an #else lands on the same opening line
    assert _hoist_points_out_of_conditionals(text, [4, 8]) == [1, 6]


def test_a_point_in_a_nested_conditional_lifts_to_the_outermost_opener():
    """A conditional inside a conditional: a cut at the INNER opener would
    divide the outer one from its #endif. The point lifts past the inner
    opener to the outermost conditional still open at that line."""
    text = "\n".join([
        "int top(void){return 9;}",    # 0
        "#if defined(A)",              # 1  the outer opener
        "#if defined(B)",              # 2  the inner opener
        "int inner(void){return 0;}",  # 3  depth 2
        "#endif",                      # 4  closes B
        "#else",                       # 5  still inside A
        "int alt(void){return 1;}",    # 6  depth 1
        "#endif",                      # 7  closes A
        "int after(void){return 2;}",  # 8  depth 0
    ])
    assert _hoist_points_out_of_conditionals(text, [3, 6]) == [1]
    # the inner opener's own line and the inner closer lift the same way
    assert _hoist_points_out_of_conditionals(text, [2, 4, 5]) == [1]
    assert _hoist_points_out_of_conditionals(text, [8]) == [8]


def test_a_lift_to_the_first_line_is_no_boundary():
    """A side that begins with the conditional opener: every point inside
    lifts to line 0, and the first entity is never a split point."""
    text = "\n".join([
        "#if defined(X)",            # 0
        "int a(void){return 0;}",    # 1
        "int b(void){return 1;}",    # 2
        "#endif",                    # 3
    ])
    assert _hoist_points_out_of_conditionals(text, [1, 2]) == [0]
    # one entity precedes the opener: the lifted point is a real boundary
    led = "int top(void){return 9;}\n" + text
    assert _hoist_points_out_of_conditionals(led, [2, 3]) == [1]


def test_an_unclosed_conditional_still_gathers_its_points_on_its_opener():
    """A side that ends inside a conditional (its #endif lies below the
    conflict block): the points inside lift to the opener like anywhere
    else — the cut keeps what the side holds of the block together."""
    text = "\n".join([
        "int top(void){return 9;}",  # 0
        "#if defined(X)",            # 1
        "int a(void){return 0;}",    # 2
        "int b(void){return 1;}",    # 3
    ])
    assert _hoist_points_out_of_conditionals(text, [2, 3]) == [1]


def test_split_declines_when_all_entities_inside_a_leading_conditional():
    """Every entity boundary is inside an #if/#endif that opens on the
    side's first line: each lifts to line 0, which is no boundary, so the
    split declines and returns the parent unchanged — resolving as one
    block."""
    def _fn(name: str) -> str:
        return "\n".join([
            "static int %s(int x) {" % name,
            "    int r = x;",
            "    r = r + 1;",
            "    return r;",
            "}",
        ])
    # Both functions are wrapped in a single #if/#endif that opens the side.
    cur = "\n".join(["#if defined(X)", _fn("fa"), _fn("fb"), "#endif"])
    rep = cur  # symmetric
    worktree = "\n".join(["<<<<<<<", cur, "=======", rep, ">>>>>>>"])
    wt = worktree.split("\n")
    span = (0, len(wt) - 1)
    parent = _make_unit(worktree, span, cur, rep)
    subs = _split_unit_at_entities(parent, min_region_lines=8, min_sub_lines=4)
    # the only entity boundaries lift to line 0 -> no boundary -> decline
    assert subs == [parent]


def test_an_entity_inside_a_conditional_splits_at_the_conditional():
    """A block with one entity outside #if/#endif and one inside. A cut at
    the wrapped entity would divide the conditional across two sub-units;
    its point lifts to the #if line, and the split lands there: the first
    sub-unit holds the top-level function alone, the second starts with
    the #if and carries the whole conditional to its #endif. Both sides
    cut at the same line. (The point used to be dropped outright, which
    left no boundary at all and resolved the whole block as one unit.)"""
    def _fn(name: str) -> str:
        return "\n".join([
            "static int %s(int x) {" % name,
            "    int r = x;",
            "    r = r + 1;",
            "    r = r * 2;",
            "    return r;",
            "}",
        ])
    # func_safe is at top level (depth 0); func_wrapped is inside #if/#endif.
    cur = "\n".join([_fn("safe"), "#if defined(X)", _fn("wrapped"), "#endif"])
    rep = cur  # symmetric (so entity counts match -> symmetric split path)
    worktree = "\n".join(["<<<<<<<", cur, "=======", rep, ">>>>>>>"])
    wt = worktree.split("\n")
    span = (0, len(wt) - 1)
    parent = _make_unit(worktree, span, cur, rep)
    subs = _split_unit_at_entities(parent, min_region_lines=8, min_sub_lines=4)
    assert len(subs) == 2, [s.current.text for s in subs]
    first, second = subs
    # the cut is the #if line: nothing before it moved
    assert first.current.text == _fn("safe")
    assert first.replayed.text == _fn("safe")
    # the second sub-unit starts at the #if and holds the whole conditional
    assert second.current.text == "\n".join(
        ["#if defined(X)", _fn("wrapped"), "#endif"])
    assert second.replayed.text == second.current.text
    # Splice round-trip is marker-free (the split didn't break the conditional).
    out = splice_all_resolutions(
        worktree, [(s.marker_span, f"R{k}") for k, s in enumerate(subs)]
    )
    for marker in ("<<<<<<<", "=======", ">>>>>>>"):
        assert marker not in out


def test_a_comment_before_the_conditional_travels_with_it():
    """A comment row between the top-level entity and the #if belongs to
    the conditional block: the lifted boundary moves back over it, so no
    fragment ends with a dangling comment."""
    def _fn(name: str) -> str:
        return "\n".join([
            "static int %s(int x) {" % name,
            "    int r = x;",
            "    r = r + 1;",
            "    r = r * 2;",
            "    return r;",
            "}",
        ])
    cur = "\n".join([
        _fn("safe"), "/* built on X only */", "#if defined(X)",
        _fn("wrapped"), "#endif"])
    rep = cur
    worktree = "\n".join(["<<<<<<<", cur, "=======", rep, ">>>>>>>"])
    wt = worktree.split("\n")
    parent = _make_unit(worktree, (0, len(wt) - 1), cur, rep)
    subs = _split_unit_at_entities(parent, min_region_lines=8, min_sub_lines=4)
    assert len(subs) == 2, [s.current.text for s in subs]
    assert subs[0].current.text == _fn("safe")
    assert subs[1].current.text.startswith("/* built on X only */\n#if defined(X)")
    assert subs[1].current.text.rstrip().endswith("#endif")


def test_entities_in_nested_conditionals_cut_at_the_outer_opener():
    """Both conditionals travel together: the boundary is the OUTER #if
    line, so no sub-unit ends between the outer opener and its #endif."""
    def _fn(name: str) -> str:
        return "\n".join([
            "static int %s(int x) {" % name,
            "    int r = x;",
            "    r = r + 1;",
            "    return r;",
            "}",
        ])
    cur = "\n".join([
        _fn("safe"), "#if defined(A)", "#if defined(B)", _fn("inner"),
        "#endif", "#endif"])
    rep = cur
    worktree = "\n".join(["<<<<<<<", cur, "=======", rep, ">>>>>>>"])
    wt = worktree.split("\n")
    parent = _make_unit(worktree, (0, len(wt) - 1), cur, rep)
    subs = _split_unit_at_entities(parent, min_region_lines=8, min_sub_lines=4)
    assert len(subs) == 2, [s.current.text for s in subs]
    assert subs[0].current.text == _fn("safe")
    assert subs[1].current.text == "\n".join([
        "#if defined(A)", "#if defined(B)", _fn("inner"), "#endif", "#endif"])


def test_no_split_boundary_inside_a_wrapped_row_section():
    """A >200-line C table side whose rows wrap one section in #if/#endif:
    no sub-unit boundary falls on the wrapped row or on the #endif line,
    and the sub-unit that holds the #if holds its #endif too. The seams
    (and the statement fallback) are unioned in after the entity points
    were lifted out of conditionals, so a seam at the #endif line or at a
    row inside the block would divide the conditional across two
    sub-units. They lift to the #if line instead — a boundary there is
    sound: the next sub-unit starts with the opener and carries the
    block. Sized so a packing boundary lands exactly at the wrapped row
    when the seams are unlifted."""
    lines = ["static const unsigned char eTable[] = {"]
    for k in range(1, 35):
        lines.append("/* eR%02d: */ %d," % (k, k))
    lines.append("#if defined(X)")        # 35
    lines.append("/* eR35: */ 135,")      # 36  the wrapped row
    lines.append("#endif")                # 37
    for k in range(38, 216):
        lines.append("/* eR%02d: */ %d," % (k, k))
    lines.append("};")                    # 216 — 217 lines total
    cur = "\n".join(lines)
    rep = cur
    worktree = "\n".join(["<<<<<<<", cur, "=======", rep, ">>>>>>>"])
    wt = worktree.split("\n")
    parent = _make_unit(worktree, (0, len(wt) - 1), cur, rep)
    subs = _split_unit_at_entities(parent, min_region_lines=8, min_sub_lines=4)
    assert len(subs) >= 2, "expected the oversized table to split"

    index = {ln: i for i, ln in enumerate(cur.split("\n"))}
    for s in subs:
        first = (s.current.text or "").split("\n")[0]
        assert index.get(first) not in (36, 37), (
            "a sub-unit boundary falls inside the #if/#endif row section "
            "or on its closer: %r" % first)
        # the mechanism: the conditional is never divided
        if "#if defined(X)" in s.current.text:
            assert "#endif" in s.current.text




def test_extractor_splits_above_threshold():
    """extract_file_units emits sub-units when the block is above the split
    threshold — no flag required; splitting is always-on and adaptive.

    Uses a FakeGit that returns stage blobs equal to the side texts, so the
    full extraction path (marker parse -> split -> enrichment) runs.
    """
    worktree, _span, cur, rep = _two_func_block()
    git = _FakeGit(worktree, base="", current=cur, replayed=rep)
    ex = ConflictExtractor(
        git,
        structural_config=None,
        future_config=FutureConfig(entity_split_min_lines=8,
                                   entity_split_min_sub_lines=3),
    )
    units = ex.extract_file_units("t.c", step_index=0, session_id="s")
    assert len(units) >= 2, "expected the two-function block to split end-to-end"
    # All sub-units share the same parent_unit_id.
    parents = {u.structural_metadata.get("parent_unit_id") for u in units}
    assert len(parents) == 1
    assert parents.pop() == "t.c:0:0"


# ---------------------------------------------------------------------------
# Minimal fake git backend for the extractor integration test
# ---------------------------------------------------------------------------

class _FakeGit:
    """Just enough of GitBackend for ConflictExtractor.extract_file_units."""

    def __init__(self, worktree: str, *, base: str, current: str, replayed: str):
        self._worktree = worktree
        self._blobs = {1: base.encode(), 2: current.encode(), 3: replayed.encode()}

    def read_worktree_file(self, path: str) -> bytes:
        return self._worktree.encode("utf-8")

    def read_stage_blob(self, path: str, stage: int) -> bytes:
        if stage not in self._blobs:
            raise KeyError(stage)
        return self._blobs[stage]


# ---------------------------------------------------------------------------
# Parent-aware deletion metadata tests
# ---------------------------------------------------------------------------


def test_parent_deletion_meta_detects_large_deletions():
    """When the parent conflict has one side deleting >5 base lines, the
    _compute_parent_deletion_meta function should set parent_has_deletions=True.
    This is the nlohmann-0020 pattern: replayed deleted 102 lines in a refactor."""
    from capybase.conflict_extractor import _compute_parent_deletion_meta
    from capybase.conflict_model import ConflictUnit, ConflictSide

    def _side(label, text):
        return ConflictSide(label=label, text=text)  # type: ignore[arg-type]

    # Parent: base has 10 lines, replayed deleted 8 of them (refactor)
    base = "\n".join(f"line{i}" for i in range(10))
    current = base  # current kept all lines
    replayed = "\n".join(f"line{i}" for i in range(2))  # replayed deleted 8

    unit = ConflictUnit(
        session_id="s", step_index=0, path="f.cpp", unit_id="u",
        language="cpp",
        base=_side("BASE", base),
        current=_side("CURRENT_UPSTREAM_SIDE", current),
        replayed=_side("REPLAYED_COMMIT_SIDE", replayed),
        original_worktree_text=base,
    )
    meta = _compute_parent_deletion_meta(unit)
    assert meta["parent_has_deletions"] is True
    assert meta["parent_replayed_deleted_count"] >= 8
    assert meta["parent_current_deleted_count"] == 0


def test_parent_deletion_meta_no_deletions():
    """When neither side deleted significant base lines, parent_has_deletions
    should be False — the union rules and source_portfolio can run normally."""
    from capybase.conflict_extractor import _compute_parent_deletion_meta
    from capybase.conflict_model import ConflictUnit, ConflictSide

    def _side(label, text):
        return ConflictSide(label=label, text=text)  # type: ignore[arg-type]

    base = "void a() {}\nvoid b() {}"
    cur = "void a() {}\nvoid b() {}\nvoid c() {}"
    rep = "void a() {}\nvoid b() {}\nvoid d() {}"

    unit = ConflictUnit(
        session_id="s", step_index=0, path="f.cpp", unit_id="u",
        language="cpp",
        base=_side("BASE", base),
        current=_side("CURRENT_UPSTREAM_SIDE", cur),
        replayed=_side("REPLAYED_COMMIT_SIDE", rep),
        original_worktree_text=base,
    )
    meta = _compute_parent_deletion_meta(unit)
    assert meta["parent_has_deletions"] is False


# RR44-32: test_split_stamps_parent_deletion_meta_on_sub_units DELETED —
# the fixture's mismatched function counts (12 vs 4) declined the split
# (probed: _split_unit_at_entities -> [unit]), so `if len(subs) > 1:` was
# False every run and ZERO asserts executed; a stray never-called nested
# `def last_touch_blob` was the copy-paste tell. The stamping law is
# pinned behaviorally by test_name_aligned_sub_units_skip_the_asymmetry_union_ban
# in tests/test_trial_r39_fixes.py.

def test_split_points_inside_open_construct_are_dropped():
    """A candidate entity start whose prefix has unbalanced ()/{}/[] is
    mid-expression/mid-block — splitting there strands half an expression in
    each sub-unit. The scanner must see through strings and comments."""
    from capybase.conflict_extractor import _side_entity_split_points

    # A multi-line call whose arguments span lines: an interior "entity start"
    # inside the argument list has an unbalanced-paren prefix.
    side = (
        "int a = foo(int x,\n"
        "            int y,\n"
        "            int z);\n"
        "int b = 2;\n"
        "int c = 3;\n"
    )
    # Whatever points the parser finds, none may sit at lines 1-2 (inside
    # foo's argument list). Line 0 is excluded by contract (leading fragment).
    pts = _side_entity_split_points(side, "c")
    assert all(p not in (1, 2) for p in pts), pts

    # Braces: an interior point inside an unclosed block is dropped.
    side2 = (
        "void f(void) {\n"
        "  int a = 1;\n"
        "  int b = 2;\n"
        "}\n"
        "void g(void) {\n"
        "  int c = 3;\n"
        "}\n"
    )
    pts2 = _side_entity_split_points(side2, "c")
    assert all(p not in (1, 2) for p in pts2), pts2
    # g's line (4) IS a safe boundary: prefix closed f's brace.
    assert 4 in pts2, pts2   # RR57-39: the or-[] disjunct let a
    #                            totally broken scanner pass

    # String literals must not count toward depth.
    side3 = 'char *s = "}{";\nint x = 1;\nint y = 2;\n'
    pts3 = _side_entity_split_points(side3, "c")
    assert 1 in pts3, pts3   # RR57-39: same disjunct cure


def test_split_declines_when_no_structure_side_is_continuation():
    """sqlite-0029 regression: the replayed side carries no entity boundaries
    because it starts mid-switch (a `case` label of a switch opened above the
    conflict). Broadcasting it into the first fragment spliced case labels
    ahead of the owning switch — the splice ended 4 braces short with the
    fault outside all unit spans. The split must decline (one unit)."""
    cur_funcs = (
        "  if( onFault==FT_Skip ){\n"
        "    onFault = FT_Stop;\n"
        "  }\n"
        "  mark1 = 0;\n"
        "  switch( onFault ){\n"
        "    case FT_Skip: {\n"
        "      mark1 = reserve_mark(state);\n"
        "      break;\n"
        "    }\n"
        "  }\n"
    )
    rep_cases = (
        "  case FT_Stop:\n"
        "    flag_stop(state);\n"
        "  case FT_Warn: {\n"
        "    char *note = build_note(handle, \"%s\");\n"
        "    break;\n"
        "  }\n"
        "  default: {\n"
        "    break;\n"
        "  }\n"
    )
    unit = _make_unit(
        cur_funcs + rep_cases, (0, 40), cur_funcs, rep_cases,
        base_text=cur_funcs,
    )
    subs = _split_unit_at_entities(unit, min_region_lines=8, min_sub_lines=2)
    assert len(subs) == 1, "continuation-shaped no-structure side must decline the split"


def test_split_still_fires_for_leading_blob_losided_add():
    """The continuation guard must NOT break the legitimate lopsided-add case:
    a stale comment / deletion marker ahead of real entities still broadcasts
    into the leading fragment and the split fires."""
    leading_blob = "/* deleted legacy helper */\n"
    cur_funcs = (
        "int one(void) {\n"
        "  return 1;\n"
        "}\n"
        "int two(void) {\n"
        "  return 2;\n"
        "}\n"
    )
    unit = _make_unit(
        leading_blob + cur_funcs, (0, 6), cur_funcs, leading_blob,
        base_text="",
    )
    subs = _split_unit_at_entities(unit, min_region_lines=6, min_sub_lines=2)
    assert len(subs) >= 2, "leading-blob lopsided add should still split"


def test_continuation_shape_detector_boundaries():
    """The detector: case/default labels and closing-delimiter leads are
    continuation; comments, plain statements, and identifiers like `case_Study`
    are not."""
    from capybase.conflict_extractor import _is_continuation_shaped

    assert _is_continuation_shaped("case X:\n  break;\n", "c")
    assert _is_continuation_shaped("default:\n  break;\n", "c")
    assert _is_continuation_shaped("}\nreturn;\n", "c")
    assert _is_continuation_shaped(");\nx = 1;\n", "c")
    assert not _is_continuation_shaped("/* stale */\n", "c")
    assert not _is_continuation_shaped("int x = 1;\n", "c")
    assert not _is_continuation_shaped("case_Study var;\n", "c")
    assert not _is_continuation_shaped("anything\n", "python")
    # Leading comments before a case label still count (first MEANINGFUL line).
    assert _is_continuation_shaped("// fallthrough\ncase Y:\n  break;\n", "c")


def test_rr_f07_empty_resolution_composes_zero_lines():
    """RR-F-07: an EMPTY resolution (a whole-block delete) must occupy
    ZERO lines — the old unconditional out.append("") inserted a
    spurious blank line where the block was, and in the with_ranges
    variant desynced `pos` from `out` (0-line accounting vs a 1-line
    append), shifting every subsequent unit's composed_span by +1."""
    from capybase.adapters.parsers import (
        splice_all_resolutions,
        splice_all_resolutions_with_ranges,
    )
    # lines: [L0,L1,L2]=block0 (deleted), F1,F2 filler, [L5,L6]=block1
    original = "L0\nL1\nL2\nF1\nF2\nL5\nL6\nF3\n"
    out = splice_all_resolutions(original, [((0, 2), ""), ((5, 6), "X")])
    assert out == "F1\nF2\nX\nF3\n"        # no blank where block0 was
    text, entries = splice_all_resolutions_with_ranges(
        original, [((0, 2), ""), ((5, 6), "X")])
    assert text == out
    # the empty resolution's composed span is the documented inverted
    # (pos, pos-1) — contains nothing
    assert entries[0] == ((0, 2), (0, -1))
    # the later unit's composed span points at X's ACTUAL line (the old
    # desync said 0 while the spurious blank put X at line 1)
    x_line = text.split("\n").index("X")
    assert entries[1][1][0] == x_line and entries[1][1][1] == x_line


# ---------------------------------------------------------------------------
# RR-N-20 — the annotation shift can return 0, violating the splitter's
# own strictly->0 contract
# ---------------------------------------------------------------------------


def test_rr_n20_no_zero_in_split_points():
    """THE shape: a leading line-0 comment before the first entity — the
    entity's point shifted to 0 (violating the contract; under the old
    code the list carried a literal 0). All points must be strictly > 0
    with the interior boundary surviving."""
    from capybase.conflict_extractor import _side_entity_split_points
    text = (
        "// module doc\n"
        "def first():\n"
        "    return 1\n"
        "\n"
        "def second():\n"
        "    return 2\n"
    )
    pts = _side_entity_split_points(text, "python")
    assert pts, "the interior boundary must survive"
    assert all(p > 0 for p in pts), pts


def test_rr_n20_single_entity_after_comment_is_leading_fragment():
    """The fix's trap, pinned: a SINGLE entity preceded by a line-0
    comment → NO split points (the entity belongs to the leading
    fragment) — never the unshifted [1], which would split the comment
    from its item (the sea-orm-0011 dangling-comment class)."""
    from capybase.conflict_extractor import _side_entity_split_points
    text = (
        "// doc for the only item\n"
        "def only():\n"
        "    return 1\n"
    )
    assert _side_entity_split_points(text, "python") == []


def test_rr_n20_symmetric_commented_sides_count_match():
    """The count-mismatch class dies: base/current/replayed all shaped
    'leading comment + two entities' → equal point counts →
    _fragment_base's parallel path fires (real fragments, not the
    add/add empties the old asymmetric 0 declined into)."""
    from capybase.conflict_extractor import (
        _fragment_base, _side_entity_split_points,
    )

    def _shape(first_ret: int, second_ret: int) -> str:
        return (
            "// doc\n"
            f"def first():\n    return {first_ret}\n"
            "\n"
            f"def second():\n    return {second_ret}\n"
        )

    base = _shape(1, 2)
    cur = _shape(10, 2)
    rep = _shape(1, 20)
    b = _side_entity_split_points(base, "python")
    c = _side_entity_split_points(cur, "python")
    r = _side_entity_split_points(rep, "python")
    assert b and len(b) == len(c) == len(r)
    frags = _fragment_base(base, "python", len(c) + 1, c, r, True, True)
    assert len(frags) == len(c) + 1
    assert any(f.strip() for f in frags), "the parallel path must fire"


# ---------------------------------------------------------------------------
# FU-RR-F05 — the statement-level fallback point source (side-text
# coordinates, lopsided-only). The corpus census: 117 of 460 oversized
# regions are single-entity giants the entity pass cannot fragment (one
# side carrying a 100+-line function body); they previously declined and
# resolved as one huge block.
# ---------------------------------------------------------------------------

def _giant_function_side(prefix: str, n: int = 90) -> str:
    """A one-entity giant: a single function body of n statements (no
    interior entity boundaries — the entity pass finds none)."""
    body = [f"    int {prefix}_{i} = {i};" for i in range(n)]
    return "void giant(void) {\n" + "\n".join(body) + "\n}"


def test_fu_rr_f05_lopsided_giant_splits_at_statements():
    """THE census victim: one side carries a 90-statement single-entity
    giant, the other is a small non-continuation blob (clickhouse-0013's
    shape: 0-vs-241). The statement fallback mints the structured side's
    points; the lopsided machinery slices + broadcasts; the unit SPLITS
    (pre-fix: the else-branch decline, one huge block)."""
    cur = _giant_function_side("v")
    rep = "/* touched upstream */\n"
    worktree = "\n".join(
        ["<<<<<<< HEAD"] + cur.split("\n") + ["======="]
        + rep.split("\n") + [">>>>>>> branch"])
    span = (0, len(worktree.split("\n")) - 1)
    parent = _make_unit(worktree, span, cur, rep)
    subs = _split_unit_at_entities(parent)
    assert len(subs) >= 2, "the lopsided giant must split"
    # every sub-span inside the parent, tiling it
    spans = sorted(s.marker_span for s in subs)
    assert spans[0][0] == span[0] and spans[-1][1] == span[1]
    for i in range(len(spans) - 1):
        assert spans[i + 1][0] == spans[i][1] + 1
    # the structured side's content survives across the chunks
    joined = "\n".join(s.current.text for s in subs)
    assert "void giant(void) {" in joined
    assert "v_0 = 0;" in joined and "v_89 = 89;" in joined


def test_fu_rr_f05_both_sided_statement_giants_stay_whole():
    """CONTROL (the lopsided-only law): statement lists in two divergent
    bodies have NO alignment guarantee (entities align by name; statements
    have none) — a both-sided giant declines and resolves as one block."""
    cur = _giant_function_side("c")
    rep = _giant_function_side("r")
    worktree = "\n".join(
        ["<<<<<<< HEAD"] + cur.split("\n") + ["======="]
        + rep.split("\n") + [">>>>>>> branch"])
    span = (0, len(worktree.split("\n")) - 1)
    parent = _make_unit(worktree, span, cur, rep)
    subs = _split_unit_at_entities(parent)
    assert len(subs) == 1


def test_fu_rr_f05_continuation_shaped_other_side_declines():
    """CONTROL (the inherited guard): when the no-structure side is
    continuation-shaped (a case label — broadcasting it before the switch
    opens corrupts the splice), the lopsided path declines even with
    statement points available."""
    cur = _giant_function_side("v")
    rep = "    case 1:\n        handled = 1;\n        break;"
    worktree = "\n".join(
        ["<<<<<<< HEAD"] + cur.split("\n") + ["======="]
        + rep.split("\n") + [">>>>>>> branch"])
    span = (0, len(worktree.split("\n")) - 1)
    parent = _make_unit(worktree, span, cur, rep)
    subs = _split_unit_at_entities(parent)
    assert len(subs) == 1


def test_fu_rr_f05_small_giant_declines():
    """CONTROL (the bar): a single-entity side under the 80-non-blank
    statement bar carries no fallback points — the unit stays whole."""
    body = "\n".join(f"    int s_{i} = {i};" for i in range(20))
    cur = "void small(void) {\n" + body + "\n}"
    rep = "/* note */\n"
    worktree = "\n".join(
        ["<<<<<<< HEAD"] + cur.split("\n") + ["======="]
        + rep.split("\n") + [">>>>>>> branch"])
    span = (0, len(worktree.split("\n")) - 1)
    parent = _make_unit(worktree, span, cur, rep)
    subs = _split_unit_at_entities(parent)
    assert len(subs) == 1


def test_fu_rr_f05_review_mirror_giant_splits():
    """FU-RR-F05-REVIEW: the census's DOMINANT direction — current EMPTY,
    replayed the 90-statement giant (the 0-vs-241 shape). Pre-fix the
    D7 packer flushed chunks on the CUR buffer only, so a broadcast-empty
    current side collapsed into ONE giant chunk and the split declined at
    the <2-fragments gate. Either side's content now drives the flush."""
    cur = ""
    rep = _giant_function_side("r")
    worktree = "\n".join(
        ["<<<<<<< HEAD"] + cur.split("\n") + ["======="]
        + rep.split("\n") + [">>>>>>> branch"])
    span = (0, len(worktree.split("\n")) - 1)
    parent = _make_unit(worktree, span, cur, rep)
    subs = _split_unit_at_entities(parent)
    assert len(subs) >= 2, "the mirror giant must split"
    joined = "\n".join(s.replayed.text for s in subs)
    assert "void giant(void) {" in joined
    assert "r_0 = 0;" in joined and "r_89 = 89;" in joined
    # the broadcast side is empty across the chunks (the padded-empty
    # doctrine) and every chunk still carries replayed content —
    # RR57-39: BOTH halves asserted (the empty-current side was
    # never checked)
    for s in subs:
        assert (s.replayed.text or "").strip()
        assert not (s.current.text or "").strip()
    spans = sorted(s.marker_span for s in subs)
    assert spans[0][0] == span[0] and spans[-1][1] == span[1]


def test_rust_multi_fn_block_splits():
    """The rust capability (post parser-quality fix): a two-function
    oversized rust block splits through the real machinery, one sub-unit
    per fn, spans tiling."""
    def _rfn(name, n=20):
        body = [f"    let v_{name}_{i} = {i};" for i in range(n)]
        return f"pub fn {name}(x: i32) -> i32 {{\n" + "\n".join(body) + \
               "\n    x\n}\n"

    cur = _rfn("alpha") + "\n" + _rfn("beta")
    rep = _rfn("alpha") + "\n" + _rfn("beta")
    worktree = "\n".join(
        ["<<<<<<< HEAD"] + cur.split("\n") + ["======="]
        + rep.split("\n") + [">>>>>>> branch"])
    span = (0, len(worktree.split("\n")) - 1)
    parent = _make_unit(worktree, span, cur, rep,
                        path="t.rs", language="rust")
    subs = _split_unit_at_entities(parent)
    assert len(subs) == 2, f"expected one sub-unit per fn, got {len(subs)}"
    joined = "\n".join(s.current.text for s in subs)
    assert "pub fn alpha" in joined and "pub fn beta" in joined


def test_rust_parser_quality_true_top_level_law():
    """THE dip law: a side that begins inside a function body and CLOSES
    it dips below zero; the recovered true top is the only level where
    points qualify. The in-body ``let`` (side-relative depth 0) is
    REJECTED; the following real top-level fn is ACCEPTED."""
    mid_body = (
        "    let mut buf = MutableBuffer::with_capacity(10);\n"
        "    // make sure that where the mask is set, kept\n"
        "    let validity = array.validity();\n"
        "}\n"                      # the enclosing fn's closer (the dip)
        "pub fn next_top(a: i32) -> i32 {\n"
        "    let y = a;\n"
        "    y\n"
        "}\n"
        "pub fn another() {}\n"
    )
    from capybase.conflict_extractor import _side_entity_split_points
    pts = _side_entity_split_points(mid_body, "rust")
    lines = mid_body.split("\n")
    assert lines[pts[0]].startswith("pub fn next_top"), pts
    assert all("let " not in lines[p] for p in pts), pts


def test_rust_parser_quality_let_fields_dropped():
    """THE FileIR law (the no-dip shape — a fragment that never closes
    its enclosing construct, where the dip law has no evidence): a rust
    ``let`` is only ever a local variable, so ``let``-headed field units
    are dropped at the FileIR and the fragment yields NO points."""
    from capybase.adapters import abstract_parser
    no_dip = (
        "    let mut buf = MutableBuffer::with_capacity(10);\n"
        "    let validity = array.validity();\n"
        "    let x = 1;\n"
    )
    ir = abstract_parser.parse_file(no_dip, "rust")
    assert not any(u.kind == "field" for u in ir.units), (
        [(u.kind, u.name) for u in ir.units])
    from capybase.conflict_extractor import _side_entity_split_points
    assert _side_entity_split_points(no_dip, "rust") == []


def test_rust_parser_quality_ts_top_level_let_kept():
    """CONTROL (the cross-language law): the JS/TS top-level ``let``
    binding (why the keyword lives in _A_FIELD_KEYWORDS) keeps its field
    unit and its split point."""
    ts = "let count = 0;\nfunction a() {}\nfunction b() {}\n"
    from capybase.conflict_extractor import _side_entity_split_points
    pts = _side_entity_split_points(ts, "typescript")
    # the interior points are the two functions; count is the leading
    # fragment's own start (offset 0, never a point) — the assertion is
    # that the parse still yields the bindings' structure: a TS top-level
    # let does not collapse the fragment to zero points
    assert len(pts) >= 2, pts


def test_rust_parser_quality_static_closure_let_kept():
    """FU-RR-REVIEW (the let-law refinement): the drop tests the body's
    first NON-NOISE line, never any line — a legit static whose closure
    body contains ``let``-headed lines keeps its field unit (the
    any-line match wrongly dropped MAKER)."""
    from capybase.adapters import abstract_parser
    statics = (
        "static MAKER: fn() -> i32 = || {\n"
        "    let inner = 1;\n"
        "    inner\n"
        "};\n"
        "static PLAIN: i32 = 5;\n"
        "fn a() {}\n"
        "fn b() {}\n"
    )
    ir = abstract_parser.parse_file(statics, "rust")
    fields = {u.name for u in ir.units if u.kind == "field"}
    assert fields == {"MAKER", "PLAIN"}, fields


def test_rust_lifetime_scan_registered_residual_fixed():
    """THE registered residual (RUST-PARSER-QUALITY-REVIEW): the
    delimiter scanner's char-literal state swallowed rust LIFETIMES —
    an ``&'a self)`` swallow ate the ``)`` and the paren depth stuck at
    1, rejecting every later point (lifetime-heavy fragments declined).
    The blanker's law, ported verbatim: ``'`` + alpha/``_`` + no
    immediate closing quote + previous char not alnum/``_``, Family-A
    only. A lifetime-heavy side now yields its REAL top-level points."""
    from capybase.conflict_extractor import _side_entity_split_points
    life = (
        "impl<'a> Foo<'a> {\n"
        "    fn get(&'a self) -> &'a str {\n"
        "        self.s\n"
        "    }\n"
        "}\n"
        "fn top_one() {}\n"
        "fn top_two() {}\n"
    )
    pts = _side_entity_split_points(life, "rust")
    lines = life.split("\n")
    assert pts and lines[pts[0]].startswith("fn top_one"), pts
    assert any(lines[p].startswith("fn top_two") for p in pts), pts


def test_rust_lifetime_scan_char_literals_still_swallowed():
    """CONTROLS: a char literal of a LETTER ('a' — closing quote right
    after) and of a paren ('(') are literals, not lifetimes — the scan
    still enters the char state for them and the points survive past
    them. Python quotes are unaffected (the Family-A gate)."""
    from capybase.conflict_extractor import _side_entity_split_points
    cl = "let c = '(';\nlet d = 'a';\n}\nfn real() {}\n"
    pts = _side_entity_split_points(cl, "rust")
    assert pts and cl.split("\n")[pts[0]].startswith("fn real"), pts
    # python quotes unaffected (the Family-A gate keeps the law off)
    py = "def a():\n    x = 'a'\n\ndef b():\n    pass\n"
    pts_py = _side_entity_split_points(py, "python")
    assert pts_py and py.split("\n")[pts_py[0]].startswith("def b"), pts_py


def test_lifetime_review_line_start_quote_not_digit_separator():
    """LIFETIME-REVIEW: the digit-separator law's ``prev in hexdigits``
    is TRUE for the EMPTY string in Python — a line-START quote (this
    line-local port) misread a string OPEN as a separator and counted
    the braces inside the string (live-probed: the depth stuck at 1).
    prev must be non-empty; a real C++14 separator (mid-line 1'000'000)
    still passes."""
    from capybase.conflict_extractor import _delimiter_depth_profile
    bad = "x = 1\n'0a something {\n'\n"
    assert _delimiter_depth_profile(bad, "python") == [
        (0, 0, 0)] * 4, _delimiter_depth_profile(bad, "python")
    cpp = "int n = 1'000'000;\nint m = 0x1'f;\n"
    # (the trailing newline splits to a third empty line)
    assert _delimiter_depth_profile(cpp, "cpp") == [(0, 0, 0)] * 3


def test_a_block_inside_a_larger_file_fragments_its_own_base():
    """The parent's ``base`` is the whole file's, and for a marker unit
    its entity count is the file's where the sides' count the block's.
    The count gate then never matched for a block inside a larger file:
    the base fell to the empty fallback and every symmetric sub-unit
    shipped with base ``""`` — a fragment where one side had conceded to
    base read as two competing additions, and the three-way rules all
    declined. The block's own base rides the same unit
    (``marker_base_text``); read at the count gate, an honest match
    fragments the base in parallel and an honest mismatch stays add/add."""
    worktree, span, cur, rep = _two_func_block()
    own_base = "\n".join([
        "int func_a(int x) {",
        "    return x + 1;",
        "}",
        "",
        "int func_b(int y) {",
        "    return y * 2;",
        "}",
    ])
    file_base = ("\n".join(["#include <stdio.h>",
                            "int outside(void) { return 0; }", ""])
                 + own_base + "\nstatic int tail = 0;\n")
    parent = _make_unit(worktree, span, cur, rep, base_text=file_base)
    parent.marker_base_text = own_base
    subs = _split_unit_at_entities(parent, min_region_lines=8, min_sub_lines=3)
    assert len(subs) == 2
    assert "int func_a" in subs[0].base.text
    assert "int func_b" in subs[1].base.text
    assert "outside" not in "".join(s.base.text for s in subs)
    # an honest mismatch stays add/add: a base of another entity count
    parent2 = _make_unit(worktree, span, cur, rep, base_text=file_base)
    parent2.marker_base_text = own_base + "\nint extra(void) { return 3; }\n"
    subs2 = _split_unit_at_entities(
        parent2, min_region_lines=8, min_sub_lines=3)
    assert [s.base.text for s in subs2] == ["", ""]


def _two_function_own_base() -> str:
    return "\n".join([
        "int func_a(int x) {",
        "    return x + 1;",
        "}",
        "",
        "int func_b(int y) {",
        "    return y * 2;",
        "}",
    ])


def test_the_base_the_refinement_homed_to_the_block_is_read_the_same():
    """A merge-style marker records no diff3 section. The block's own base
    is the one the diff3 refinement homed to the block, and the seats read
    it where they would have read the section — including when it is
    honestly empty: both sides added the block's lines, and a file base of
    the same entity count must not stand in for them."""
    worktree, span, cur, rep = _two_func_block()
    own_base = _two_function_own_base()
    parent = _make_unit(worktree, span, cur, rep, base_text="#include <stdio.h>\n" + own_base + "\n")
    parent.structural_metadata = {
        "diff3_refined": {"base": own_base, "current": cur, "replayed": rep}}
    subs = _split_unit_at_entities(parent, min_region_lines=8, min_sub_lines=3)
    assert len(subs) == 2
    assert "int func_a" in subs[0].base.text
    assert "int func_b" in subs[1].base.text
    assert "stdio" not in "".join(s.base.text for s in subs)

    added = _make_unit(worktree, span, cur, rep, base_text="#include <stdio.h>\n" + own_base + "\n")
    added.structural_metadata = {"diff3_refined": {"base": ""}}
    subs2 = _split_unit_at_entities(added, min_region_lines=8, min_sub_lines=3)
    assert [s.base.text for s in subs2] == ["", ""]

    # a narrower hunk rides in the frame of the lines the refinement
    # stripped; the block's interior is the base put back in that frame
    head, tail = "/* head */", "/* tail */"
    framed = _make_unit(
        worktree, span, head + "\n" + cur + "\n" + tail,
        head + "\n" + rep + "\n" + tail,
        base_text="#include <stdio.h>\n" + own_base + "\n")
    framed.structural_metadata = {
        "diff3_refined": {"base": own_base},
        "refined_placement": {"prefix": [head], "suffix": [tail]},
    }
    subs3 = _split_unit_at_entities(framed, min_region_lines=8, min_sub_lines=3)
    assert len(subs3) == 2
    assert head in subs3[0].base.text
    assert tail in subs3[1].base.text
    assert "int func_a" in subs3[0].base.text
    assert "int func_b" in subs3[1].base.text


def test_the_deletion_census_reads_a_narrowed_hunk_in_its_frame():
    """The refinement narrowed the block to its two functions; the lines it
    stripped frame them on both sides. Current dropped the functions and
    kept the frame: against the functions' base put back in the frame the
    drop is six lines, and against the functions' base alone it is a
    rewrite, which the census does not count."""
    worktree, span, cur, rep = _two_func_block()
    own_base = _two_function_own_base()
    head, tail = "/* head */", "/* tail */"
    parent = _make_unit(
        worktree, span, head + "\n" + tail, head + "\n" + rep + "\n" + tail,
        base_text="#include <stdio.h>\n" + own_base + "\n")
    parent.structural_metadata = {
        "diff3_refined": {"base": own_base},
        "refined_placement": {"prefix": [head], "suffix": [tail]},
    }
    from capybase.conflict_extractor import _compute_parent_deletion_meta
    assert _compute_parent_deletion_meta(parent) == {
        "parent_has_deletions": True,
        "parent_current_deleted_count": 6,
        "parent_replayed_deleted_count": 0,
    }


# ---------------------------------------------------------------------------
# A merge-style block inside a larger file, as extraction builds it
# ---------------------------------------------------------------------------


def _block_inside_a_file(replayed_deletes: bool = False) -> tuple[str, str, str, str]:
    """A C file with eight one-line functions before and after a block of six
    eight-line functions, in a merge-style conflict around the block.

    Current rewrites the head of every function in the block and replayed its
    tail. The changes touch, so the block is one conflict, and nothing in it
    is deleted: every line is kept or replaced. With ``replayed_deletes`` the
    replayed side removes the block instead.

    Returns (worktree, base, current, replayed): the three stage texts and the
    worktree with ``<<<<<<<`` / ``=======`` / ``>>>>>>>`` markers.
    """
    def base_fn(k: int) -> list[str]:
        return [f"int f{k}(int x) {{", f"    int a{k} = x + {k};", "    int b = a * 2;",
                f"    int c = b - {k};", "    int d = c + 1;", "    int e = d * 3;",
                "    return e;", "}"]

    def current_fn(k: int) -> list[str]:
        return [f"int f{k}(int x, int scale) {{", f"    int a{k} = x * scale;",
                f"    int b = a * 2 + {k};"] + base_fn(k)[3:]

    def replayed_fn(k: int) -> list[str]:
        return base_fn(k)[:3] + [f"    int c = b + {k};", "    int d = c - 1;",
                                 "    int e = d / 3;", f"    return e + {k};",
                                 "} /* replayed */"]

    own = [line for k in range(6) for line in base_fn(k)]
    cur = [line for k in range(6) for line in current_fn(k)]
    rep: list[str] = [] if replayed_deletes else [
        line for k in range(6) for line in replayed_fn(k)]
    head = [f"int out{i}(void) {{ return {i}; }}" for i in range(8)]
    tail = [f"int tail{i}(void) {{ return {i}; }}" for i in range(8)]
    worktree = "\n".join(
        head + ["<<<<<<< HEAD"] + cur + ["======="] + rep
        + [">>>>>>> branch"] + tail) + "\n"
    return (worktree,
            "\n".join(head + own + tail) + "\n",
            "\n".join(head + cur + tail) + "\n",
            "\n".join(head + rep + tail) + "\n")


def _extract_block_inside_a_file(**kwargs) -> list[ConflictUnit]:
    from capybase.config import StructuralConfig

    worktree, base, current, replayed = _block_inside_a_file(**kwargs)
    extractor = ConflictExtractor(
        _FakeGit(worktree, base=base, current=current, replayed=replayed),
        structural_config=StructuralConfig(),
    )
    return extractor.extract_file_units("t.c", 1, "s")


def test_the_split_reads_the_own_base_of_a_merge_style_block():
    """Extraction splits a marker block before its diff3 refinement runs, and
    a merge-style marker records no section: at the split the block's own
    base existed nowhere on the unit, and the count gate read the file's.
    Six functions inside a file of twenty split into six sub-units, each
    shipped with an empty base. The split now has the block's own base, and
    each sub-unit carries its own function's."""
    subs = _extract_block_inside_a_file()
    assert len(subs) == 6
    for k, sub in enumerate(subs):
        assert f"int f{k}(int x) {{" in sub.base.text, sub.base.text
        assert "scale" not in sub.base.text
        assert "replayed" not in sub.base.text
        assert "int out" not in sub.base.text


def test_the_deletion_census_reads_the_own_base_of_a_merge_style_block():
    """The parent-deletion census counts the base lines each side dropped.
    Against the file's base every function outside the block is a line both
    sides dropped, and the flag that refuses the union rules stood for every
    split block inside a larger file. Against the block's own base this
    conflict dropped none."""
    subs = _extract_block_inside_a_file()
    assert len(subs) == 6
    for sub in subs:
        meta = sub.structural_metadata
        assert meta["parent_has_deletions"] is False
        assert meta["parent_current_deleted_count"] == 0
        assert meta["parent_replayed_deleted_count"] == 0


def test_the_deletion_census_still_sees_a_side_that_dropped_the_block():
    """The flag's own case: replayed removed the block current had edited.
    Every base line of the block is gone from the replayed side."""
    subs = _extract_block_inside_a_file(replayed_deletes=True)
    assert len(subs) >= 1
    for sub in subs:
        meta = sub.structural_metadata
        assert meta["parent_has_deletions"] is True
        assert meta["parent_replayed_deleted_count"] == 48
        assert meta["parent_current_deleted_count"] == 0


def test_the_split_leaves_no_refinement_stamp_behind():
    """The derivation the split reads is the refinement's, run over the marker
    units as the parser cut them. Its stamps are for the split alone: the
    refinement's own seat is after the split, and what it writes there is
    what a unit carries."""
    from capybase.config import FutureConfig, StructuralConfig

    worktree, base, current, replayed = _block_inside_a_file()
    git = _FakeGit(worktree, base=base, current=current, replayed=replayed)
    # a threshold no block reaches: the units come back as the parser cut them
    unsplit = ConflictExtractor(git, structural_config=None,
                                future_config=FutureConfig(entity_split_min_lines=1000))
    tops = unsplit.extract_file_units("t.c", 1, "s")
    assert len(tops) == 1 and "parent_unit_id" not in tops[0].structural_metadata

    splitter = ConflictExtractor(git, structural_config=StructuralConfig())
    subs = splitter._split_units(tops, base_text=base, current_text=current,
                                 replayed_text=replayed, language="c")
    assert len(subs) == 6
    assert all(sub is not tops[0] for sub in subs)
    for key in ("diff3_refined", "refined_placement", "diff3_projected"):
        assert key not in tops[0].structural_metadata


def test_the_oversized_side_threshold_is_one_number():
    """The seam gate compared the larger side against 200 and the merge
    floor against 200 again, two seats of one class threshold written
    apart: a change to one would have given oversized regions their
    table seams without the raised floor, or the reverse."""
    import inspect
    import re

    from capybase import conflict_extractor

    src = inspect.getsource(conflict_extractor._split_unit_at_entities)
    assert re.findall(r"\b(\d+)\b", " ".join(
        ln for ln in src.splitlines()
        if "_oversized_at" in ln or "_side_lines >" in ln
        or "_side_lines <" in ln)) == ["200"]
    assert src.count("_oversized_at") == 3     # the one read and its two seats
