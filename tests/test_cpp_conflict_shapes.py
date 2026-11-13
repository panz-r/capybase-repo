"""Synthetic C++ conflict shape tests.

Systematic coverage of conflict shapes the deterministic resolver encounters,
generated from clean C++ code rather than extracted from the corpus. RR50-07:
every test pins the OBSERVED deterministic-rule behavior exactly (the rule
that fires, its output text, or the decline) — the old file claimed "each
test asserts the exact deterministic-rule behavior" while six of its tests
could not fail and eight more were fire-conditional; the dispositions below
are probed, not aspirational. These are cheap (no model calls), fast, and
catch regressions immediately — including shapes the corpus might not
exercise.

The shapes cover:
  1. Stable token edits (token_disjoint resolves)
  2. Rewrite vs local edit (composes via mechanical_reapply; the pure
     expansion shape resolves via entity_disjoint)
  3. Delete vs insert (declines to the LLM)
  4. Duplicate additions (identical_sides dedups; entity_disjoint unions)
  5. Same field name in different classes (disjoint_edits composes)
  6. Return-after-return defect shape (declines — no rule produces it)
  7. Valid switch returns (identical_sides)
  8. Silent line drop (disjoint_edits preserves every base line)
  9. Macro-heavy conflicts (declines — genuine both-modify)
  10. Template conflicts (insertion_union)
"""

from __future__ import annotations

from capybase.conflict_model import ConflictSide, ConflictUnit
from capybase.structural_resolver import resolve_structurally


def _unit(base: str, current: str, replayed: str) -> ConflictUnit:
    def _side(label, text):
        return ConflictSide(label=label, text=text)  # type: ignore[arg-type]

    return ConflictUnit(
        session_id="s", step_index=0, path="test.cpp", unit_id="u",
        language="cpp",
        base=_side("BASE", base),
        current=_side("CURRENT_UPSTREAM_SIDE", current),
        replayed=_side("REPLAYED_COMMIT_SIDE", replayed),
        original_worktree_text=base,
    )


# ---------------------------------------------------------------------------
# 1. Stable token edit — token_disjoint should resolve
# ---------------------------------------------------------------------------


def test_stable_token_edit_resolves():
    """Both sides edit different tokens on the same line. token_disjoint should
    splice both edits cleanly."""
    base = "int x = compute(a, b);"
    cur = "int x = compute(c, b);"      # cur changed a → c
    rep = "int x = compute(a, d);"      # rep changed b → d
    r = resolve_structurally(_unit(base, cur, rep))
    assert r.resolved
    assert r.rule == "token_disjoint"
    assert "compute(c, d)" in r.text


def test_stable_token_edit_two_lines():
    """Both sides edit different lines — disjoint_edits should resolve."""
    base = "int x = 1;\nint y = 2;"
    cur = "int x = 10;\nint y = 2;"
    rep = "int x = 1;\nint y = 20;"
    r = resolve_structurally(_unit(base, cur, rep))
    assert r.resolved
    assert "x = 10" in r.text
    assert "y = 20" in r.text


# ---------------------------------------------------------------------------
# 2. Rewrite vs local edit — should decline to LLM
# ---------------------------------------------------------------------------


def test_rewrite_vs_edit_resolves_via_mechanical_reapply_composition():
    """RR50-07 (retitled from test_rewrite_vs_edit_declines_token_disjoint —
    the name/body inversion whose regression made the assert PASS): the
    observed law on this shape is a mechanical_reapply COMPOSITION — the
    1-line base, cur's 4-line rewrite, rep's rename of the anchor token.
    The rule composes rep's local edit ONTO cur's rewrite (probed)."""
    base = "column, query_root"
    cur = (
        "column, static_pointer_cast<ITableExpressionNode>\n"
        "(\n"
        "query_root\n"
        ")"
    )
    rep = "column_v2, query_root"
    r = resolve_structurally(_unit(base, cur, rep))
    assert r.resolved, "the composition shape resolves"
    assert r.rule == "mechanical_reapply_merge", r.rule
    # token_disjoint never fires on the line-expansion shape (the old
    # name's claim — now the explicit negative)
    # rep's rename rides cur's rewrite, and the rewrite's structure is
    # preserved verbatim
    assert r.text.startswith("column_v2, static_pointer_cast<ITableExpressionNode>"), \
        r.text[:60]
    assert r.text.endswith("query_root\n)"), r.text[-30:]


def test_rewrite_vs_edit_mechanical_reapply_declines():
    """RR50-07: the result is EXAMINED now (the old body's guarded `pass`
    could not fail). The observed law on this shape — 1-line base, cur
    keeps the line and adds four more, rep renames the call — is an
    entity_disjoint resolution, NOT mechanical_reapply (whose
    line-expansion guard declines: the rule is pinned absent)."""
    base = "result = old_func(x);"
    cur = "result = old_func(x);\nint a = 1;\nint b = 2;\nint c = 3;\nreturn result;"
    rep = "result = new_func(x);"
    r = resolve_structurally(_unit(base, cur, rep))
    assert r.resolved, "the disjoint-additions shape resolves"
    assert r.rule == "entity_disjoint", r.rule
    # the named guard law: mechanical_reapply does NOT take this shape
    assert r.rule != "mechanical_reapply_merge"
    # both sides' content rides (cur's additions, rep's rename)
    assert "int a = 1;" in r.text and "new_func" in r.text
    # REGISTERED-OPEN (the ledger): entity_disjoint's union emits the
    # base statement AND rep's renamed variant as separate entities
    # (the first line duplicated). Pinned as the OBSERVED disposition —
    # an entity-identity fix trips this change-point and updates it:
    assert r.text.count("result = old_func(x);") == 2, r.text[:80]


# ---------------------------------------------------------------------------
# 3. Delete vs insert
# ---------------------------------------------------------------------------


def test_delete_side_shape_declines_to_the_llm():
    """RR50-07 (retitled from test_delete_side_resolves_when_one_side_empties
    — the old body never examined the result): the observed law is the
    DECLINE — one side emptied the block while the other KEPT it and
    added a line; no deterministic rule owns this shape (delete_side
    does not fire on a keep-plus-extend counterparty), so the honest
    outcome is the decline to the LLM."""
    base = "int old_code = 42;\nint more = 99;"
    cur = ""  # current deleted everything
    rep = "int old_code = 42;\nint more = 99;\nint new_line = 1;"
    r = resolve_structurally(_unit(base, cur, rep))
    assert not r.resolved, (
        f"the keep-and-extend counterparty must decline to the LLM, "
        f"got rule={r.rule!r} text={r.text!r}")


# ---------------------------------------------------------------------------
# 4. Duplicate additions — convergent_addition / insertion_union should dedup
# ---------------------------------------------------------------------------


def test_convergent_addition_deduplicates_identical_lines():
    """Both sides add the same line. The merge should keep one copy."""
    base = "void f() {}"
    cur = "void f() {}\nvoid g() {}"
    rep = "void f() {}\nvoid g() {}"
    r = resolve_structurally(_unit(base, cur, rep))
    # RR50-07: fires via identical_sides — the guard is an ASSERT now
    # (probed; the old `if r.resolved` was always-taken dead conditioning)
    assert r.resolved, "identical additions resolve"
    assert r.rule == "identical_sides", r.rule
    assert r.text.count("void g()") == 1, (
        f"shared addition should appear once, got {r.text.count('void g()')}"
    )


def test_insertion_union_merges_distinct_additions():
    """Both sides add DIFFERENT lines at the same anchor."""
    base = "class A {};"
    cur = "class A {};\nvoid foo();"
    rep = "class A {};\nvoid bar();"
    r = resolve_structurally(_unit(base, cur, rep))
    # RR50-07: fires via entity_disjoint (probed) — asserted, not guarded
    assert r.resolved, "distinct additions resolve"
    assert r.rule == "entity_disjoint", r.rule
    assert "void foo();" in r.text
    assert "void bar();" in r.text
    assert r.text.count("class A {};") == 1


# ---------------------------------------------------------------------------
# 5. Same field name in different classes — not a duplicate
# ---------------------------------------------------------------------------


def test_same_field_name_different_classes_composes():
    """RR50-07 (the old body was vacuous — a comment, no assert): the
    observed law is a disjoint_edits COMPOSITION — the same field name
    in different classes is not a duplicate conflict; each side's
    initializer edit rides."""
    base = "struct A { int x; };\nstruct B { int x; };"
    cur = "struct A { int x = 1; };\nstruct B { int x; };"
    rep = "struct A { int x; };\nstruct B { int x = 2; };"
    r = resolve_structurally(_unit(base, cur, rep))
    assert r.resolved, "the distinct-structs shape resolves"
    assert r.rule == "disjoint_edits", r.rule
    assert "int x = 1;" in r.text and "int x = 2;" in r.text
    assert r.text.count("int x;") == 0, r.text  # both fields initialized


# ---------------------------------------------------------------------------
# 6. Return-after-return defect — sbcr guard context
# ---------------------------------------------------------------------------


def test_return_after_return_shape_declines():
    """RR50-07 (retitled — the old body's guard NEVER armed; probed): the
    both-modified-return shape DECLINES — no deterministic rule owns a
    same-line both-modify value conflict, so none can ever produce the
    unreachable return-after-return pattern this family documents."""
    base = "return suffix;"
    cur = "return suffix + 1;"
    rep = "return suffix + 2;"
    r = resolve_structurally(_unit(base, cur, rep))
    assert not r.resolved, (
        f"the both-modified-return shape must decline, got "
        f"rule={r.rule!r} text={r.text!r}")


# ---------------------------------------------------------------------------
# 7. Valid switch returns — sbcr guard should accept
# ---------------------------------------------------------------------------


def test_switch_case_returns_are_valid():
    """Returns in switch cases separated by case/default labels are valid.
    Document this as the expected behavior."""
    # This is a documentation test — switch returns are handled by the
    # sbcr guard in the orchestrator. Here we verify the resolver doesn't
    # interfere with this pattern.
    code = """switch (x) {
    case 1: return 1;
    case 2: return 2;
    default: return 0;
}"""
    # If the resolver sees this as a conflict, it should not produce
    # garbled output
    r = resolve_structurally(_unit(code, code, code))
    assert r.resolved  # identical_sides


# ---------------------------------------------------------------------------
# 8. Silent line drop — token_disjoint guard
# ---------------------------------------------------------------------------


def test_token_disjoint_does_not_drop_base_lines():
    """token_disjoint should not silently drop base lines that neither side
    deleted. This is the clickhouse-0024 defect pattern."""
    base = "line1\nline2\nline3"
    cur = "line1\nline2_edited\nline3"
    rep = "line1\nline2\nline3_edited"
    r = resolve_structurally(_unit(base, cur, rep))
    # RR50-07: the old `rule == "token_disjoint"` guard NEVER armed
    # (probed: this shape fires via disjoint_edits) — the teeth now
    # ride unconditionally under the observed rule
    assert r.resolved, "the per-line-edit shape resolves"
    assert r.rule == "disjoint_edits", r.rule
    out = r.text or ""
    assert "line1" in out, "line1 was dropped"
    assert "line2" in out or "line2_edited" in out, "line2 was dropped"
    assert "line3" in out or "line3_edited" in out, "line3 was dropped"


# ---------------------------------------------------------------------------
# 9. Macro-heavy conflicts
# ---------------------------------------------------------------------------


def test_macro_define_conflict_declines():
    """RR50-07 (the old body's claimed invariant was never asserted): the
    observed law is the DECLINE — a same-token both-modify value conflict
    on a #define is genuinely contentious; the resolver declines to the
    LLM, and the not-both-defines invariant holds vacuously-by-decline."""
    base = "#define VERSION 10"
    cur = "#define VERSION 11"
    rep = "#define VERSION 12"
    r = resolve_structurally(_unit(base, cur, rep))
    assert not r.resolved, (
        f"the both-modified #define must decline, got rule={r.rule!r}")
    assert not r.text  # no output mints the both-defines garble


# ---------------------------------------------------------------------------
# 10. Template conflicts
# ---------------------------------------------------------------------------


def test_template_specialization_conflict():
    """Both sides add different template specializations. This should not
    produce duplicate definitions."""
    base = "template<typename T> struct Foo {};"
    cur = "template<typename T> struct Foo {};\ntemplate<> struct Foo<int> {};"
    rep = "template<typename T> struct Foo {};\ntemplate<> struct Foo<float> {};"
    r = resolve_structurally(_unit(base, cur, rep))
    # RR50-07: fires via insertion_union (probed) — asserted, not guarded
    assert r.resolved, "distinct specializations resolve"
    assert r.rule == "insertion_union", r.rule
    # Both specializations should be present
    assert "Foo<int>" in r.text or r.text.count("struct Foo") >= 2


# (RR50-07: the pytest_fail helper removed — its only caller was the
# rewritten return-after-return body whose guard never armed)


# ---------------------------------------------------------------------------
# Mutation-based guard tests: take known-good conflicts, deliberately break
# the candidate, verify guards reject the mutation. (Reviewer §13)
# ---------------------------------------------------------------------------


def test_mutation_silent_line_drop_rejected():
    """If a deterministic rule's output drops a base line that neither side
    deleted, the output explainability guard should reject it. We simulate
    this by crafting a conflict where the resolver would need to drop a line."""
    # 3 base lines; both sides keep all 3 but edit different ones.
    # If the resolver somehow drops line2, the explainability guard should catch it.
    base = "int a = 1;\nint b = 2;\nint c = 3;"
    cur = "int a = 10;\nint b = 2;\nint c = 3;"
    rep = "int a = 1;\nint b = 2;\nint c = 30;"
    r = resolve_structurally(_unit(base, cur, rep))
    # RR50-07: the token_disjoint guard NEVER armed (probed: the rule
    # is disjoint_edits) — the drop-guard teeth ride unconditionally
    assert r.resolved, "the per-line-edit shape resolves"
    assert r.rule == "disjoint_edits", r.rule
    assert "a = 1" in r.text or "a = 10" in r.text, "line 'a' was dropped"
    assert "b = 2" in r.text, "line 'b' was dropped"
    assert "c = 3" in r.text or "c = 30" in r.text, "line 'c' was dropped"


def test_mutation_duplicate_addition_detected():
    """If both sides add the same declaration, the merge should not produce
    two copies. convergent_addition or insertion_union should deduplicate."""
    base = "void existing();"
    cur = "void existing();\nvoid added();"
    rep = "void existing();\nvoid added();"
    r = resolve_structurally(_unit(base, cur, rep))
    # RR50-07: fires via identical_sides (probed) — asserted, not guarded
    assert r.resolved, "identical additions resolve"
    assert r.rule == "identical_sides", r.rule
    assert r.text.count("void added();") == 1, (
        "duplicate addition should be deduplicated to 1 copy"
    )


def test_mutation_wrong_identifier_substitution_blocked():
    """mechanical_reapply_merge should NOT substitute one identifier for another
    when the anchor is ambiguous (appears multiple times in the semantic text).
    This is the clickhouse-0024 defect pattern."""
    # Base has one line with `column`. Semantic side (cur) rewrites it into
    # multiple lines where `column` appears in TWO different contexts.
    # Mechanical side (rep) wants to rename `column` → `inner_ref`.
    # The substitution is ambiguous → mechanical_reapply should decline.
    base = "auto column = make_column(ctx);"
    cur = (
        "auto column = make_column_v2(ctx);\n"
        "auto column_ref = column->get_ref();\n"
        "process(column_ref);\n"
    )
    rep = "auto inner_ref = make_column(ctx);"
    r = resolve_structurally(_unit(base, cur, rep))
    # RR50-07: the old `rule == "mechanical_reapply_merge"` guard NEVER
    # armed (probed: the ambiguous-anchor shape resolves via
    # entity_disjoint — the substitution-context decline is witnessed
    # by the rule's absence); the line-legibility teeth ride
    # unconditionally under the observed rule
    assert r.resolved, "the disjoint-entities shape resolves"
    assert r.rule == "entity_disjoint", r.rule
    assert r.rule != "mechanical_reapply_merge", (
        "the ambiguous-anchor substitution must decline")
    out_lines = [l.strip() for l in r.text.split("\n") if l.strip()]
    for line in out_lines:
        # Each line should be recognizably from a side's own text
        assert "inner_ref" in line or "column" in line or "process" in line, (
            f"garbled line: {line!r}"
        )


def test_mutation_resurrected_code_shape_declines():
    """RR50-07 (the old body's guarded `pass` could not fail): the observed
    anti-resurrection law on this shape is the DECLINE — one side deleted
    the whole block, the other kept it and added a line; no deterministic
    rule unions the deleted with the kept (the resurrection garble), the
    shape goes to the LLM."""
    base = "void old_code() { return 42; }\nint main() { return 0; }"
    cur = ""  # current deleted everything
    rep = "void old_code() { return 42; }\nint main() { return 0; }\nint extra = 1;"
    r = resolve_structurally(_unit(base, cur, rep))
    assert not r.resolved, (
        f"the deletion-vs-keep-and-extend shape must decline (never a "
        f"deleted∪kept resurrection), got rule={r.rule!r}")
    assert not r.text
