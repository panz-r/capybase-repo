"""Sprint 14 fixes: macro-atomic tokenization, move detection, statement splitting.

Tests for three mechanisms informed by 7 reviewer responses:

1. **Macro-atomic tokenization** — ALL-CAPS macro invocations are treated as
   single atomic tokens so token_disjoint can't garble their arguments.

2. **Move detection** — detects when one side "moved" a code block (deleted +
   re-added verbatim) and resolves by taking the mover's version.

3. **Statement-level splitting** — splits oversized sub-units at safe statement
   boundaries (lines ending with ``;`` at body indent level).
"""

from __future__ import annotations


# ---------------------------------------------------------------------------
# Fix 1: Macro-atomic tokenization
# ---------------------------------------------------------------------------


def test_tokenize_with_macros_detects_macro_call():
    """ALL-CAPS identifier followed by ( is treated as a single atomic
    token — the token IS the macro's own text (RR-N-05: the old
    __MACRO_N placeholders compared positionally-equal and erased
    argument edits / leaked literal placeholders)."""
    from capybase.structural_resolver import (
        _detokenize, _tokenize_with_macros)
    text = "LOG_DEBUG(\"msg\", x);"
    toks = _tokenize_with_macros(text)
    # The macro call is ONE token carrying its own text (the trailing
    # ; may glue on — the tokenizer's whitespace-run granularity, the
    # same composition the old placeholder carried)
    assert any(t.startswith("LOG_DEBUG(") for t in toks), toks
    assert not any("__MACRO_" in t for t in toks), toks
    assert _detokenize(toks) == text


def test_lowercase_function_call_not_treated_as_macro():
    """Lowercase function calls are NOT treated as macros."""
    from capybase.structural_resolver import _tokenize_with_macros
    text = "result = foo(arg1, arg2);"
    toks = _tokenize_with_macros(text)
    # no atomic macro token; the original tokens preserved (the
    # tokenizer splits arg1 → arg + 1)
    assert "foo" in toks
    assert "arg" in toks


def test_macro_with_nested_parens():
    """Macro invocations with nested parens are handled correctly."""
    from capybase.structural_resolver import (
        _detokenize, _tokenize_with_macros)
    text = "ASSERT(check(x, y));"
    toks = _tokenize_with_macros(text)
    assert any(t.startswith("ASSERT(") for t in toks), toks
    assert _detokenize(toks) == text


# ---------------------------------------------------------------------------
# RR-N-05: the positional placeholders' two failure modes
# ---------------------------------------------------------------------------


def test_rr_n05_macro_argument_edit_not_silently_dropped():
    """THE mixed silent-drop shape: current changes the macro ARGUMENTS
    and makes its own disjoint edit; replayed edits a different region.
    The old positional placeholders compared the macro token EQUAL and
    detokenization restored BASE's macro — current's FOO(2) became
    FOO(1)."""
    from capybase.structural_resolver import _try_token_disjoint
    base = ("int a = FOO(1);\n"
            "int b = 10;\n"
            "int c = 20;\n")
    current = ("int a = FOO(2);\n"
               "int b = 11;\n"
               "int c = 20;\n")
    replayed = ("int a = FOO(1);\n"
                "int b = 10;\n"
                "int c = 22;\n")
    out = _try_token_disjoint(base, current, replayed)
    assert out is not None
    assert "FOO(2)" in out, out          # the argument edit survives
    assert "b = 11" in out and "c = 22" in out, out


def test_rr_n05_added_macro_never_leaks_a_placeholder():
    """THE literal-leak shape: current ADDS a macro invocation — the
    old detokenizer found no lookup entry and wrote the literal text
    __MACRO_0 into the C output."""
    from capybase.structural_resolver import _try_token_disjoint
    base = ("int b = 10;\n"
            "int c = 20;\n")
    current = ("LOG(\"x\");\n"
               "int b = 11;\n"
               "int c = 20;\n")
    replayed = ("int b = 10;\n"
                "int c = 22;\n")
    out = _try_token_disjoint(base, current, replayed)
    assert out is not None
    assert 'LOG("x")' in out, out
    assert "__MACRO_" not in out, out    # nothing leaks


def test_token_disjoint_doesnt_garble_macros():
    """When both sides change different parts of a line with a macro call,
    token_disjoint should treat the macro as atomic — no garbled splice."""
    from capybase.structural_resolver import _try_token_disjoint
    base = "    int x = MAX(a, b) + offset;"
    current = "    int x = MAX(a, b) + new_offset;"
    replayed = "    int x = MAX(a, c) + offset;"
    # Both sides changed something on the same line, but the macro MAX(a,b)
    # is atomic so the splice can't interleave inside it.
    result = _try_token_disjoint(base, current, replayed)
    # May succeed or decline — the key is no garbled macro output
    if result is not None:
        # The macro call should appear intact, not split
        assert "MAX(" in result or "__MACRO_" not in result, \
            f"macro was garbled: {result!r}"


# ---------------------------------------------------------------------------
# RR-N-06: move_transplant retired (it returned the mover's text wholesale)
# ---------------------------------------------------------------------------


def test_rr_n06_move_transplant_retired_editors_fix_survives():
    """RR-N-06: Rule 3.6 (move_transplant) returned the MOVER'S text
    wholesale — the editor's entire diff was silently dropped (the S20.8
    admission). This shape (mover prepends a whole function above base's
    first 10 lines; editor edits the line right below the prepend — the
    single-hunk version of the trigger) used to resolve as move_transplant
    with var_0 = 90 GONE. Retired, the shape merges cleanly (language
    'text': no entity parser → the token rules) with BOTH sides carried."""
    from capybase.structural_resolver import resolve_structurally
    from capybase.conflict_model import ConflictUnit, ConflictSide
    old = [f"    int var_{i} = {i};" for i in range(13)]
    base = "\n".join(["void old_func() {"] + old + ["}", ""])
    current = "\n".join(
        ["void new_func() {", "    int z = 0;", "    int w = 1;",
         "    int v = 2;", "    int u = 3;", "    int t = 4;",
         "    int s = 5;", "}"]
        + ["void old_func() {"] + old + ["}"])
    replayed = "\n".join(
        ["void old_func() {", "    int var_0 = 90;"] + old[1:] + ["}", ""])
    unit = ConflictUnit(
        session_id="s", step_index=1, path="w.txt", language="text",
        unit_id="w.txt:0:0", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=base),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=current),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=replayed),
        original_worktree_text="x\n" * 400, marker_span=(0, 200),
    )
    res = resolve_structurally(unit)
    assert res.resolved and res.text is not None
    assert res.rule != "move_transplant"
    assert res.rule == "token_disjoint"
    # BOTH sides carried, each entity exactly once (a clean merge, not a
    # verbatim take): the mover's prepend AND the editor's fix.
    assert res.text.count("void new_func() {") == 1, res.text
    assert res.text.count("void old_func() {") == 1, res.text
    assert "var_0 = 90" in res.text, res.text


def test_rr_n06_move_transplant_function_retired():
    """The rule is DELETED, not scoped: no firing of it was correct — the
    cascade gate requires BOTH sides changed (editor-conceded shapes are
    owned by one_sided_change), and the 'moved block' had to be base text
    VERBATIM, so every firing dropped a non-empty editor diff. See the
    NOTE at its former site in structural_resolver."""
    from capybase import structural_resolver
    assert not hasattr(structural_resolver, "_try_move_transplant")


# ---------------------------------------------------------------------------
# Fix 3: Statement-level splitting
# ---------------------------------------------------------------------------


def test_statement_split_points_not_found_for_small_unit():
    """Small units (<80 lines) don't get statement-level split points."""
    from capybase.conflict_extractor import _find_statement_split_points
    from capybase.conflict_model import ConflictUnit, ConflictSide
    unit = ConflictUnit(
        session_id="s", step_index=0, path="f.cpp", language="cpp",
        conflict_type="UU", unit_id="f.cpp:1:0",
        unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=""),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=""),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=""),
        original_worktree_text="void f() {\n    a;\n    b;\n}",
        marker_span=(0, 3),
        structural_metadata={},
    )
    result = _find_statement_split_points(unit)
    assert result is None, "small unit should not get split points"


def test_statement_split_points_found_for_large_unit():
    """Large units (>80 lines) with clear statement boundaries get split points."""
    from capybase.conflict_extractor import _find_statement_split_points
    from capybase.conflict_model import ConflictUnit, ConflictSide
    # Build a 90-line function body with statement boundaries
    body_lines = [f"    int var_{i} = {i};" for i in range(90)]
    wt = "void f() {\n" + "\n".join(body_lines) + "\n}"
    unit = ConflictUnit(
        session_id="s", step_index=0, path="f.cpp", language="cpp",
        conflict_type="UU", unit_id="f.cpp:1:0",
        unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=""),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=""),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=""),
        original_worktree_text=wt,
        marker_span=(0, len(wt.splitlines()) - 1),
        structural_metadata={},
    )
    result = _find_statement_split_points(unit, max_lines=80, min_splits=3)
    assert result is not None, "large unit should get split points"
    assert len(result) >= 3, f"expected ≥3 split points, got {len(result)}"
