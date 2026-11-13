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
    # the rule pin itself is the negative for token_disjoint (the old
    # name's claim — a separate != assert would be subsumed by it)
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
    # RR51-03 landed (re-pinned AGAIN — the second anticipated move):
    # RR51-01/02 first took this from the REGISTERED-OPEN count==2
    # framing duplicate to count==1 (old name kept beside the new) —
    # but that was still the RR51-03 both-variants change-point, the
    # callee-keyed pseudo-entities unpaired (probed: old_func once AND
    # new_func once). One-liner single-identifier-substitution pairing
    # now composes the rename: the renamed statement rides as rep's
    # change UNDER THE NEW NAME — old_func GONE (renamed away, not
    # kept beside), cur's four additions intact.
    assert r.text.count("result = old_func(x);") == 0, r.text[:80]
    assert r.text.count("result = new_func(x);") == 1, r.text[:80]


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


def test_entity_disjoint_merges_distinct_additions():
    """Both sides add DIFFERENT lines at the same anchor. RR51-09: the
    old name claimed insertion_union while the body (correctly, per
    RR50-07's probing) pins entity_disjoint — retitled to the rule the
    asserts name; prose residue, not an inversion."""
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
# 8. Silent line drop — the per-line rules' no-drop law
# (RR51-09: the banner claimed "token_disjoint guard" over a body whose
# observed rule is disjoint_edits — the same miniature of the inversion
# the review pass fixed in the test's own NAME)
# ---------------------------------------------------------------------------


def test_per_line_edits_do_not_drop_base_lines():
    """RR50 review pass (retitled from
    test_token_disjoint_does_not_drop_base_lines — the name claimed the
    token_disjoint law while the observed rule on this shape is
    disjoint_edits, the exact name/body inversion class RR50-07 named,
    regrown in the repair): whichever per-line rule takes the shape
    must not silently drop base lines neither side deleted — the
    clickhouse-0024 defect pattern."""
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
    two copies. RR51-09: the docstring offered "convergent_addition or
    insertion_union should deduplicate" — the observed rule on this shape
    is identical_sides (probed, asserted below); the prose now names it."""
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
    """mechanical_reapply_merge should NOT substitute one identifier for
    another when the anchor is ambiguous (appears multiple times in the
    semantic text). This is the clickhouse-0024 defect pattern."""
    # Base has one line with `column`. Semantic side (cur) rewrites it into
    # multiple lines where `column` appears in TWO different contexts.
    # Mechanical side (rep) wants to rename `column` → `inner_ref`.
    # The substitution is ambiguous → mechanical_reapply must decline.
    base = "auto column = make_column(ctx);"
    cur = (
        "auto column = make_column_v2(ctx);\n"
        "auto column_ref = column->get_ref();\n"
        "process(column_ref);\n"
    )
    rep = "auto inner_ref = make_column(ctx);"
    r = resolve_structurally(_unit(base, cur, rep))
    # THE THIRD ANTICIPATED RE-PIN (RR52-05): the lineage —
    # pre-RR50-07 the `rule == "mechanical_reapply_merge"` guard never
    # armed; RR50-07 pinned the observed entity_disjoint disposition
    # (with the both-variants + dropped-lines change-points, the
    # REGISTERED-OPEN notes of RR51-09); RR52-05's token-level pairing
    # now pairs make_column→make_column_v2 as a RENAME (the
    # version-suffix family), so entity_disjoint declines the
    # both-modified statement and the shape fell THROUGH to
    # mechanical_reapply — which FIRED with a HALF-APPLIED rename
    # (probed: `auto inner_ref = make_column_v2(ctx);` beside a still-
    # `column->get_ref()` use — a broken reference in an ACCEPTED
    # merge, the exact disease this test has always named). The
    # ambiguous-anchor guard (anchor sequence occurring more than once
    # in the semantic side: skip + journal, the mixed_ops precedent)
    # lands with it: the rule declines the whole shape now — the
    # test's OWN LAW finally holds, and the honest disposition for a
    # genuine both-modified conflict is the deterministic DECLINE (the
    # LLM sees both sides).
    assert r.resolved is False, (
        f"the ambiguous-anchor shape must decline, got {r.rule!r}")
    assert r.rule is None, r.rule
    from capybase.structural_resolver import _try_mechanical_reapply_merge
    declines = []
    helper = _try_mechanical_reapply_merge(
        base, rep, cur, declines=declines, lang="cpp")
    assert helper is None, (
        f"the ambiguous-anchor substitution must decline the rule: "
        f"{helper!r}")
    assert any(e == "mechanical_reapply_ambiguous_anchor_skipped"
               for e, _p in declines), declines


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


# ---------------------------------------------------------------------------
# RR51-01 / RR51-02 / RR51-10 — the entity-merge repair pins (probed
# shapes from REVIEW-REPORT-39; the walk + framing fixes verified here
# through the production entry)
# ---------------------------------------------------------------------------

_LOAD = (
    "int load_data(int handle) {\n"
    "    int total = 0;\n"
    "    total += handle * 2;\n"
    "    return total;\n"
    "}")
_FETCH = _LOAD.replace("load_data", "fetch_data")
_ADDED = "int added_b(void) {\n    return 2;\n}"


def test_rr51_01_a_one_sided_rep_rename_rides():
    """RR51-01: the renamed-away path's or-preference preferred cur's
    OLD-NAME keeper under a one-sided REP rename, and the additions
    loop then skipped rep's renamed entity as "already emitted" — the
    rename silently dropped in a compiling candidate (probed: no
    fetch_data anywhere). The fix consults rep's canonical entry first
    when only rep renamed; the rename now rides and the old name is
    GONE (renamed away, not kept beside the new)."""
    r = resolve_structurally(_unit(_LOAD, _LOAD + "\n" + _ADDED, _FETCH))
    assert r.resolved and r.rule == "entity_disjoint", r.rule
    assert "fetch_data" in r.text, r.text
    assert "load_data" not in r.text, r.text
    # cur's addition rides exactly once (the framing fix below)
    assert r.text.count("int added_b") == 1, r.text


def test_rr51_01_mirror_cur_rename_survives():
    """The directional control (probed at HEAD pre-fix): a cur-side
    rename routes through one_sided_change (rep's touched set is
    empty) and the rename always survived — the drop was rep-only."""
    r = resolve_structurally(_unit(_LOAD, _FETCH + "\n" + _ADDED, _LOAD))
    assert r.resolved and r.rule == "one_sided_change", r.rule
    assert "fetch_data" in r.text and "added_b" in r.text


def test_rr51_02_no_first_line_duplication_on_plain_additions():
    """RR51-02: on the metadata-free statement-block path the RR-N-22
    framing check degenerated (enc_text IS cur's text, so the header
    line trivially sits in the union of all sides' lines) and the
    rebuild prepended a copy of the first statement — probed
    count('x = f();') == 2 with NO rename anywhere. The shared-preamble
    guard kills the framing emission when the first line is itself an
    enumerated entity body: count == 1 now."""
    r = resolve_structurally(_unit(
        "x = f();", "x = f();\ny = g();", "x = f();\nz = h();"))
    assert r.resolved and r.rule == "entity_disjoint", r.rule
    assert r.text.count("x = f();") == 1, r.text
    assert "y = g();" in r.text and "z = h();" in r.text


def test_rr51_10_the_second_caller_no_duplication_under_refactoring_aware():
    """RR51-10: _try_refactoring_aware_merge shares the degenerate
    preamble — a rename-vs-modify partition on statement blocks
    (multi-line statements clear the ≥8-char rename gate) routed into
    refactoring_aware_merge with the complete first statement
    DUPLICATED (probed count==2 both directions, flipped by a
    whitespace-only churn). The shared-preamble guard covers both
    rebuild callers: this exact churn shape now composes both sides'
    edits with count == 1."""
    base = "a = f();\nb = g(\n    argument_value);"
    cur = "a = f();\nb = h(\n    argument_value); "    # cur renames g->h
    rep = "a = f();\nb = g( \n    argument_value_v2);"  # modify + churn
    r = resolve_structurally(_unit(base, cur, rep))
    assert r.resolved and r.rule == "refactoring_aware_merge", r.rule
    assert r.text.count("a = f();") == 1, r.text
    # both sides' edits composed: the rename AND the argument change
    assert "b = h(" in r.text and "argument_value_v2" in r.text, r.text


def test_rr51_10_control_no_churn_routes_disjoint_edits():
    """The routing control (probed): without the whitespace churn the
    same shape resolves via disjoint_edits correctly — the churn alone
    flipped routing into the (formerly duplicated) refactoring_aware
    path; both routes must now produce the same unduplicated merge."""
    base = "a = f();\nb = g(\n    argument_value);"
    r = resolve_structurally(_unit(
        base,
        "a = f();\nb = h(\n    argument_value);",
        "a = f();\nb = g(\n    argument_value_v2);"))
    assert r.resolved and r.rule == "disjoint_edits", r.rule
    assert r.text.count("a = f();") == 1, r.text
    assert "b = h(" in r.text and "argument_value_v2" in r.text


# ---------------------------------------------------------------------------
# RR51-03 — callee-keyed pseudo-entities: one-liner statement renames
# pair (single-identifier substitution) instead of keeping BOTH variants
# ---------------------------------------------------------------------------

def test_rr51_03_statement_callee_rename_composes():
    """RR51-03: the statement slicer's keywordless-signature fallback
    keys bodyless "functions" on the CALLEE (probed: ``int limit =
    old_compute(x);`` parses as function 'old_compute'), and for
    opener-less one-liners entity_body_content is EMPTY (the whole
    statement folds into the header) — so no rename leg could pair the
    renamed statement: the union kept BOTH variants (probed at HEAD:
    old_compute once AND new_compute once). Leg 1b pairs the
    single-identifier substitution: the rename COMPOSES — new name
    once, old name GONE, cur's addition rides."""
    r = resolve_structurally(_unit(
        "int limit = old_compute(x);",
        "int limit = old_compute(x);\nint extra = 1;",
        "int limit = new_compute(x);"))
    assert r.resolved, r.rule
    assert r.text.count("int limit = new_compute(x);") == 1, r.text
    assert "old_compute" not in r.text, r.text
    assert "int extra = 1;" in r.text, r.text


def test_rr51_03_mirror_cur_rename_composes():
    """The directional mirror (probed): cur renaming the callee routed
    one_sided_change pre-fix (the pairing didn't exist; rep untouched)
    and also kept both variants. The pairing pulls the shape into
    entity_disjoint with the same composed law — the routing may move,
    the OUTPUT law may not: new once, old gone, rep's addition rides."""
    r = resolve_structurally(_unit(
        "int limit = old_compute(x);",
        "int limit = new_compute(x);",
        "int limit = old_compute(x);\nint extra = 1;"))
    assert r.resolved, r.rule
    assert r.text.count("int limit = new_compute(x);") == 1, r.text
    assert "old_compute" not in r.text, r.text
    assert "int extra = 1;" in r.text, r.text


def test_rr51_03_unrelated_statements_do_not_pair():
    """The discriminator's negative (probed at HEAD and pinned): two
    statements differing by MORE than one identifier (``x = f();`` vs
    ``y = g();`` — the middles are the multi-token ``x = f`` /
    ``y = g``) never pair; both sides' additions stay additions. This
    is the RR51-02 shape's guard leg: the plain-additions merge rides
    every statement once, no rename pulled out of thin air."""
    r = resolve_structurally(_unit(
        "x = f();", "x = f();\ny = g();", "x = f();\nz = h();"))
    assert r.resolved, r.rule
    assert r.text.count("x = f();") == 1, r.text
    assert r.text.count("y = g();") == 1 and r.text.count("z = h();") == 1, r.text


# ---------------------------------------------------------------------------
# RR52-05 — the version-suffix rename family pairs at token level
# ---------------------------------------------------------------------------

def test_rr52_05_version_suffix_rename_composes():
    """RR52-05: leg 1b's char-level peel required the differing middle
    to be identifier-INITIAL — the version-suffix family
    (compute_v1→compute_v2, sha1→sha256, prefix/suffix extensions)
    all declined and the RR51-03 both-variants merge persisted for the
    most common real-world rename shape (probed at HEAD: v1 count 1
    AND v2 count 1 in an accepted entity_disjoint). Token-level run
    alignment pairs them: the rename composes — v2 once, v1 GONE,
    cur's addition rides."""
    base = "int limit = compute_v1(x);\nint other = 0;"
    cur = base + "\nint extra = 1;"
    rep = "int limit = compute_v2(x);\nint other = 0;"
    r = resolve_structurally(_unit(base, cur, rep))
    assert r.resolved, r.rule
    assert r.text.count("compute_v2(x);") == 1, r.text
    assert "compute_v1" not in r.text, r.text
    assert "int extra = 1;" in r.text and "int other = 0;" in r.text, r.text
