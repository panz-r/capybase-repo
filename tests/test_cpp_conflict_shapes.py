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
# 2. Rewrite vs local edit (composes via mechanical_reapply; the
#    ambiguous-anchor shape declines — RR52-08: the banner claimed
#    "should decline to LLM" over a composition body)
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
    keeps the line and adds four more, rep renames the call — resolved
    via entity_disjoint UNTIL RR58-16 removed the phantom method
    entity the assignment minted (`result = old_func(x);` classified
    as a bodyless signature); the same bytes now compose via
    mechanical_reapply's rename path. The output law is unchanged."""
    base = "result = old_func(x);"
    cur = "result = old_func(x);\nint a = 1;\nint b = 2;\nint c = 3;\nreturn result;"
    rep = "result = new_func(x);"
    r = resolve_structurally(_unit(base, cur, rep))
    assert r.resolved, "the disjoint-additions shape resolves"
    assert r.rule == "mechanical_reapply_merge", r.rule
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
# 4. Duplicate additions (identical_sides dedups; entity_disjoint
#    unions distinct — RR52-08: the banner named two rules that never
#    take these shapes)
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
    # (RR52-08: test_rr51_03_unrelated_statements_do_not_pair stood
    # here — the IDENTICAL end-to-end shape with weaker asserts, no
    # rule pin; folded into this test. The pairing-level discriminator
    # negative lives in test_abstract_parser's rr51_03 boundary pin.)
    """RR51-02: on the metadata-free statement-block path the RR-N-22
    framing check degenerated (enc_text IS cur's text, so the header
    line trivially sits in the union of all sides' lines) and the
    rebuild prepended a copy of the first statement — probed
    count('x = f();') == 2 with NO rename anywhere.
    LAW-MOVED (RR57-24): the entity path now DECLINES statement-block
    sides outright (the pseudo-entity feed is dead one level deeper
    than the framing guard this seat pinned) — the shape resolves
    through insertion_union, whose output is the same correct union
    with count == 1. The duplication disease stays dead."""
    r = resolve_structurally(_unit(
        "x = f();", "x = f();\ny = g();", "x = f();\nz = h();"))
    assert r.resolved and r.rule == "insertion_union", r.rule
    assert r.text == "x = f();\ny = g();\nz = h();", r.text
    assert r.text.count("x = f();") == 1, r.text


def test_rr51_10_the_second_caller_no_duplication_under_refactoring_aware():
    """RR51-10: _try_refactoring_aware_merge shares the degenerate
    preamble — a rename-vs-modify partition on statement blocks
    (multi-line statements clear the ≥8-char rename gate) routed into
    refactoring_aware_merge with the complete first statement
    DUPLICATED (probed count==2 both directions, flipped by a
    whitespace-only churn).
    LAW-MOVED (RR57-24): statement-block sides now DECLINE out of the
    entity rules — this churn shape composes through token_disjoint
    with BOTH sides' edits and count == 1. The duplication disease
    stays dead."""
    base = "a = f();\nb = g(\n    argument_value);"
    cur = "a = f();\nb = h(\n    argument_value); "    # cur renames g->h
    rep = "a = f();\nb = g( \n    argument_value_v2);"  # modify + churn
    r = resolve_structurally(_unit(base, cur, rep))
    assert r.resolved and r.rule == "token_disjoint", r.rule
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


# ---------------------------------------------------------------------------
# RR55-20/23 — the comment-led statement block: the trailer scan and the
# guard-forced body_indent (the carried _container_trailer residual,
# discharged as a defect)
# ---------------------------------------------------------------------------

def test_rr55_20_comment_led_block_composes_clean():
    """RR55-20 Mode A (coordinator-reproduced): the framing guard's
    discriminator keyed ONLY on header==entity-body-first-line, and
    tree-sitter EXCLUDES leading comments from entity bodies — so a
    COMMENT-led statement block kept emit_trailer=True, and the
    trailer scan's skip-last-line matched an INTERIOR close (the last
    line is the last ENTITY's own close, not a container close),
    re-emitting the trailing entity verbatim in an accepted
    entity_disjoint merge (count('void cur_fn() {') == 2 pre-fix).
    The widened discriminator (comment/blank-led per the per-class
    prefix map) forces the flags off, carries the comment as
    lead_lines, and emits flat — count == 1, the comment preserved
    once, both sides' edits composed."""
    from capybase.structural_resolver import _try_entity_disjoint
    base = ("// note\nvoid fn_a() {\n    a();\n}\n"
            "void cur_fn() {\n    b();\n}")
    cur = ("// note\nvoid fn_a() {\n    a2();\n}\n"
           "void cur_fn() {\n    b();\n}")
    rep = ("// note\nvoid fn_a() {\n    a();\n}\n"
           "void cur_fn() {\n    b3();\n}")
    out = _try_entity_disjoint(_unit(base, cur, rep))
    assert out is not None, "the disjoint composition must fire"
    assert out.count("void cur_fn() {") == 1, out
    assert out.count("// note") == 1, out  # the comment rides ONCE
    assert "a2();" in out and "b3();" in out, out
    # Mode B's rule-level boundary: the ONE-entity comment-led block
    # declines (the inner-anchor re-enumeration path — identical at the
    # parent, never the stray-brace composer); the fallback's refusal
    # itself is pinned at the scan seat in test_rr55_20_trailer_scan_refusals.
    base1 = "// note\nvoid cur_fn() {\n    b();\n}"
    cur1 = "// note\nvoid cur_fn() {\n    b2();\n}"
    rep1 = "// note\nvoid cur_fn() {\n    b3();\n}"
    out1 = _try_entity_disjoint(_unit(base1, cur1, rep1))
    assert out1 is None or out1.count("}") == 1, out1


def test_rr55_20_trailer_scan_refusals():
    """RR55-20's belt-and-suspenders, pinned at the scan seat: the
    primary scan refuses the swallow when a merged entity's own FIRST
    line sits inside the trailer window (Mode A's signature — a
    genuine trailer is trailing comments/attribute + close, never an
    entity head), and the fallback refuses the stray close when the
    "container" is a statement block (entities at the close's own
    column-0 indentation, the final line already re-emitted as the
    last body's close). The genuine-trailer controls keep working:
    the primary scan's trailing comment AND the fallback's
    comment-recovery on a real (indented-entity) container."""
    from capybase.structural_resolver import _container_trailer
    # Mode A's window: the scan would match fn_a's interior close and
    # swallow cur_fn whole — refused
    assert _container_trailer(
        ["hdr {", "    void fn_a() {", "        a();", "    }",
         "    void cur_fn() {", "        b();", "    }"],
        ["void fn_a() {\n    a();\n}",
         "void cur_fn() {\n    b();\n}"], "cpp") == []
    # Mode B's fallback: column-0 statement block, the last line IS
    # the body's own close — refused (no stray brace)
    assert _container_trailer(
        ["// note", "void cur_fn() {", "    b();", "}"],
        ["void cur_fn() {\n    b();\n}"], "cpp") == []
    # genuine primary-scan trailer (real container, trailing comment)
    assert _container_trailer(
        ["class C {", "    void a() {", "        x();", "    }",
         "    // trailing note", "}"],
        ["void a() {\n    x();\n}"], "cpp") == ["    // trailing note", "}"]
    # genuine fallback comment-recovery (renamed last entity -> scan-miss)
    assert _container_trailer(
        ["class C {", "    void a() {", "        x();", "    }",
         "    // trailing note", "}"],
        ["void b() {\n    y();\n}"], "cpp") == ["    // trailing note", "}"]


def test_a_trailing_documentation_block_is_one_comment_for_the_scan():
    """The fallback scan that recovers a trailer decided what a comment
    line is by the language adapter's prefixes, where the rest of the
    resolver reads its own map. The adapter's map has no star-space
    continuation line, so a documentation block above the close brace
    stopped the scan at its first such line and the trailer kept only
    the block's last line: every line above it was left out of the
    container. Comment bytes only, and no gate reads them, so the loss
    was silent."""
    from capybase.structural_resolver import _container_trailer
    assert _container_trailer(
        ["class C {", "    void base();", "    /**", "     * note",
         "     */", "}"],
        ["void added();"], "cpp") == [
        "    /**", "     * note", "     */", "}"]
    # the same block in Rust, whose adapter map is the one without the
    # continuation line
    assert _container_trailer(
        ["pub trait T {", "    fn base();", "    /**", "     * note",
         "     */", "}"],
        ["fn added();"], "rust") == [
        "    /**", "     * note", "     */", "}"]
    # a star with no space is code in the brace family: the scan still stops
    assert _container_trailer(
        ["class C {", "    void base();", "    *p = 5;", "    // note", "}"],
        ["void added();"], "cpp") == ["    // note", "}"]


def test_the_trailer_locator_finds_the_close_past_trailing_blank_lines():
    """The preamble that decides whether to emit a container's trailer
    reads the close as the text's last NON-BLANK line; the locator that
    finds the trailer read the literal last line. After the one-line law
    a container text ending in blank lines normalizes to lines ending
    ``["}", ""]``: the preamble set emit_trailer, the locator answered
    nothing, and the rebuilt container went out with its header and its
    bodies and no close brace — an unbalanced container where a
    deterministic resolution exists, and the trailing comment run lost."""
    from capybase.structural_resolver import _container_trailer
    closed = ["class Store {", "    int a;", "}"]
    assert _container_trailer(closed, ["int a;"], "cpp") == ["}"]
    assert _container_trailer(closed + [""], ["int a;"], "cpp") == ["}"]
    assert _container_trailer(closed + ["", ""], ["int a;"], "cpp") == ["}"]
    noted = ["class Store {", "    int a;", "", "    // kept", "}"]
    assert _container_trailer(noted + [""], ["int a;"], "cpp") == (
        ["", "    // kept", "}"])
    # a text whose last non-blank line is no close is still no container
    assert _container_trailer(["class Store {", "    int a;", ""], ["int a;"],
                              "cpp") == []


def test_rr55_23_guard_forced_emission_is_flat():
    """RR55-23: on the GUARDED framing path (the RR51-02/10 flags
    forced False) body_indent still read enc line 1 — on a multi-line
    statement block that is the statement's own continuation indent,
    so every merged entity's first line gained stray spaces (the
    parent shipped '    a = f(' beside '    b = h(' — 4 spaces,
    compiles, corrupts splice alignment; the single-line RR51-02 pin
    fixture hid it).
    LAW-MOVED (RR57-24): statement-block sides now DECLINE out of the
    entity rules entirely — the flat-emission machinery this seat
    pinned is unreachable for statements BY DESIGN (the pseudo-entity
    feed is dead); the rule returns None and the shape composes
    through the later rules. The no-stray-indent law itself stays
    pinned for declaration-shaped fixtures by the entity_resolution
    family."""
    from capybase.structural_resolver import _try_refactoring_aware_merge
    base = "a = f(\n    arg0);\nb = g(\n    argument_value);"
    cur = "a = f(\n    arg0);\nb = h(\n    argument_value); "
    rep = "a = f(\n    arg0);\nb = g( \n    argument_value_v2);"
    out = _try_refactoring_aware_merge(_unit(base, cur, rep))
    assert out is None, out  # RR57-24: statements are not entity-domain
