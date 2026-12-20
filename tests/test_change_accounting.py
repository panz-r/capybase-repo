"""Tests for the change-accounting module (``capybase.change_accounting``).

These cover the analysis's recommended test cases for the obligation-based
preservation check: channel classification, MISSING vs PRESENT detection,
comment deferral, directive handling, and the one-sided / equivalent /
genuine-drop scenarios that drive the convergence fix.
"""

from __future__ import annotations

import pytest

from capybase.change_accounting import (
    BranchObligation,
    classify_channel,
    derive_missing_obligations,
    derive_deferred_comments,
)


# ---------------------------------------------------------------------------
# Channel classification
# ---------------------------------------------------------------------------


class TestClassifyChannel:
    @pytest.mark.parametrize("line,expected", [
        ("/// doc comment", "comment"),
        ("//! inner doc", "comment"),
        ("// plain comment", "comment"),
        ("# python comment", "comment"),
        ("/* block open", "comment"),
        (" * block continuation", "comment"),
        ("#[derive(Debug)]", "directive"),
        ("#[cfg(test)]", "directive"),
        ("#![allow(dead_code)]", "directive"),
        ("@decorator(arg)", "directive"),
        ("fn foo() {", "executable"),
        ("    return 42;", "executable"),
        ("    }", "formatting"),
        ("    ", "formatting"),
        ("", "formatting"),
        ("};", "formatting"),
    ])
    def test_classification(self, line, expected):
        assert classify_channel(line) == expected

    def test_directive_beats_comment_for_hash_bracket(self):
        """``#[...]`` starts with ``#`` but is a directive, not a comment."""
        assert classify_channel("#[derive(Debug)]") == "directive"
        assert classify_channel("# plain comment") == "comment"


# ---------------------------------------------------------------------------
# derive_missing_obligations — the core scenarios
# ---------------------------------------------------------------------------


class TestDeriveMissingObligations:
    def test_one_sided_copy_passes(self):
        """Analysis test 1: one-sided conflict — copying the changed side has no
        missing obligations (the other side didn't change)."""
        # only current changed; replayed == base
        obls = derive_missing_obligations("base", "changed", "base", "changed")
        assert obls == []

    def test_equivalent_both_added_same_passes(self):
        """Analysis test 4: both branches independently made the same semantic
        change — exact-side copy passes as EQUIVALENT."""
        base = "fn a() { 1 }"
        cur = "fn a() { 1 }\nfn b() { 2 }"
        rep = "fn a() { 1 }\nfn b() { 2 }"  # same addition
        obls = derive_missing_obligations(base, cur, rep, cur)
        assert obls == []  # fn b already present → no obligation

    def test_genuine_dropped_delta_is_missing(self):
        """Analysis test 6: a true dropped executable delta produces a MISSING
        obligation with the specific line."""
        base = "fn a() { 1 }"
        cur = "fn a() { 1 }"
        rep = "fn a() { 1 }\nfn b() { 2 }"  # replayed added fn b
        obls = derive_missing_obligations(base, cur, rep, cur)
        assert len(obls) == 1
        assert "fn b() { 2 }" in obls[0].line
        assert classify_channel(obls[0].line) == "executable"
        assert obls[0].status == "MISSING"
        assert obls[0].operation == "added"

    def test_comment_only_change_is_deferred_not_obligation(self):
        """Analysis test 2/5: a comment-only change on the dropped side does NOT
        create an executable obligation (it's deferred to the comment pass)."""
        base = "fn a() { 1 }"
        cur = "fn a() { 1 }"
        rep = "/// docs\nfn a() { 1 }"  # replayed only added a doc comment
        obls = derive_missing_obligations(base, cur, rep, cur)
        assert obls == []  # comment-only → no executable obligation
        # but it IS a deferred comment
        deferred = derive_deferred_comments(base, cur, rep, cur)
        assert len(deferred) == 1
        assert "/// docs" in deferred[0].line

    def test_identical_triple_yields_no_obligations(self):
        """RR53-11 (renamed from test_formatting_only_change_is_ignored —
        the name and docstring asserted a doctrine the body never fed:
        an IDENTICAL triple, no delta at all). What this seat proves:
        an identical text triple yields no obligation."""
        base = "fn a() {\n    1\n}"
        cur = "fn a() {\n    1\n}"
        rep = "fn a() {\n    1\n}"
        obls = derive_missing_obligations(base, cur, rep, cur)
        assert obls == []

    def test_rr53_11_whitespace_delta_pins_the_actual_behavior(self):
        """RR53-11: the module docstring's formatting law ("pure
        whitespace → ignored") is FALSE in production on the differ
        path — a whitespace-only re-indent on one side with the
        candidate at base mints an EXECUTABLE/REMOVED obligation for
        the re-indented line (probed; the RR46-36 note confessed it,
        nothing pinned either direction until now). This pin holds the
        ACTUAL behavior — a future fix teaching the differ the
        formatting law must trip it and re-pin. The full fix (the
        differ itself) is the named follow-up, not this seat."""
        base = "fn a() {\n    1\n}\n"
        cur = "fn a() {\n        1\n}\n"      # whitespace-only re-indent
        rep = base
        obls = derive_missing_obligations(base, cur, rep, base)
        assert len(obls) == 1, obls
        assert classify_channel(obls[0].line) == "executable"
        assert obls[0].operation == "removed"
        assert obls[0].line.strip() == "1"

    def test_directive_change_is_obligation(self):
        """A ``#[derive(...)]`` / attribute change is executable-significant —
        it creates an obligation, not a deferred comment."""
        base = "struct S {\n    x: u32,\n}"
        cur = "struct S {\n    x: u32,\n}"
        rep = "#[derive(Debug)]\nstruct S {\n    x: u32,\n}"
        obls = derive_missing_obligations(base, cur, rep, cur)
        assert len(obls) == 1
        assert classify_channel(obls[0].line) == "directive"
        assert "#[derive(Debug)]" in obls[0].line

    def test_derive_attr_is_additive_not_exclusive(self):
        """Two divergent ``#[derive(...)]`` lines are ADDITIVE (the model should
        union the trait sets), not exclusive (a mutually-exclusive choice).
        ``#[derive(Debug, Clone)]`` vs ``#[derive(Debug, Serialize)]`` — the
        model should produce ``#[derive(Debug, Clone, Serialize)]``."""
        from capybase.change_accounting import _derive_trait_set
        # Helper sanity
        assert _derive_trait_set("#[derive(Debug, Clone)]") == frozenset({"Debug", "Clone"})
        assert _derive_trait_set("#![derive(Serialize)]") == frozenset({"Serialize"})
        assert _derive_trait_set("not a derive") == frozenset()
        # Divergent derives sharing a trait → additive
        base = "#[derive(Debug)]\nstruct S { x: u32 }"
        cur = "#[derive(Debug, Clone)]\nstruct S { x: u32 }"
        rep = "#[derive(Debug, Serialize)]\nstruct S { x: u32 }"
        obls = derive_missing_obligations(base, cur, rep, cur)
        assert len(obls) == 1
        assert obls[0].exclusive is False  # additive — model should union
        assert classify_channel(obls[0].line) == "directive"

    def test_present_reindented_addition_not_missing(self):
        """A re-indented addition in the candidate counts as PRESENT (whitespace-
        normalized comparison), not MISSING."""
        base = "fn a() { 1 }"
        cur = "    fn b() { 2 }\nfn a() { 1 }"  # current added fn b (indented)
        rep = "fn b() { 2 }\nfn a() { 1 }"      # replayed added same (no indent)
        obls = derive_missing_obligations(base, cur, rep, cur)
        assert obls == []  # fn b present (modulo whitespace) → no obligation

    def test_copied_replayed_side(self):
        """When the model copies REPLAYED, the obligations come from CURRENT."""
        base = "fn a() { 1 }"
        cur = "fn a() { 1 }\nfn b() { 2 }"  # current added fn b
        rep = "fn a() { 1 }"
        obls = derive_missing_obligations(base, cur, rep, rep)  # copied replayed
        assert len(obls) == 1
        assert "fn b() { 2 }" in obls[0].line
        assert obls[0].side == "current"

    def test_not_an_exact_copy_returns_empty(self):
        """When the candidate differs from both sides, change accounting doesn't
        apply (return [] — the preservation check handles it differently)."""
        base = "fn a() { 1 }"
        cur = "fn a() { 2 }"
        rep = "fn a() { 3 }"
        res = "fn a() { 4 }"  # synthesized, not equal to either side
        assert derive_missing_obligations(base, cur, rep, res) == []

    def test_dropped_deletion_is_obligation(self):
        """A line the dropped side REMOVED that is STILL present in the
        candidate = a dropped deletion (the candidate didn't apply the removal).
        This IS an obligation — the candidate should delete the line."""
        base = "fn a() { 1 }\nfn b() { 2 }"
        cur = "fn a() { 1 }\nfn b() { 2 }"  # current kept both
        rep = "fn a() { 1 }"  # replayed deleted fn b
        obls = derive_missing_obligations(base, cur, rep, cur)
        assert len(obls) == 1
        assert obls[0].status == "DROPPED_DELETION"
        assert obls[0].operation == "removed"
        assert "fn b() { 2 }" in obls[0].line


class TestExclusiveConflicts:
    """The distinction that fixes the convergence loop: EXCLUSIVE conflicts
    (mutually-exclusive alternatives — choose, don't integrate) vs ADDITIVE
    (genuinely new content — integrate). Telling a small model to 'integrate'
    an exclusive conflict asks for the impossible."""

    def test_field_type_alternative_is_exclusive(self):
        """Two different type signatures for the SAME field are exclusive —
        the model should CHOOSE one, not combine them."""
        base = "    _marker: PhantomData<S>,"
        cur = "    _marker: PhantomData<fn(B) -> S>,"
        rep = "    _marker: PhantomData<fn() -> S>,"
        obls = derive_missing_obligations(base, cur, rep, cur)
        assert len(obls) == 1
        assert obls[0].exclusive is True

    def test_additive_import_is_not_exclusive(self):
        """A new ``use crate::b;`` is an ADDITION (coexists with
        ``use crate::a;``), not an exclusive alternative."""
        base = "use crate::a;\nfn main() {}"
        cur = "use crate::a;\nfn main() {}"
        rep = "use crate::a;\nuse crate::b;\nfn main() {}"
        obls = derive_missing_obligations(base, cur, rep, cur)
        assert len(obls) == 1
        assert obls[0].exclusive is False

    def test_new_function_is_not_exclusive(self):
        """A new ``fn b()`` is an addition, not exclusive with ``fn a()``."""
        base = "fn a() { 1 }"
        cur = "fn a() { 1 }"
        rep = "fn a() { 1 }\nfn b() { 2 }"
        obls = derive_missing_obligations(base, cur, rep, cur)
        assert len(obls) == 1
        assert obls[0].exclusive is False

    def test_assignment_target_alternative_is_exclusive(self):
        """Two different values for the SAME assignment target are exclusive."""
        base = "    let x = 1;"
        cur = "    let x = 2;"
        rep = "    let x = 3;"
        obls = derive_missing_obligations(base, cur, rep, cur)
        # RR-N-49: `let` is consumed as a declaration keyword, so the
        # anchor is the declared name `x` (as this pin's original comment
        # expected before the keyword-capture bug forced the apology) —
        # same anchor, different value → exclusive.
        assert len(obls) == 1
        assert obls[0].exclusive is True

    def test_no_duplicate_obligations(self):
        """A line modified in multiple contexts (e.g. a field in the struct
        definition + its constructor) appears once, not duplicated."""
        base = "struct S { _marker: PhantomData<S> }\nimpl S { fn new() -> S { S { _marker: PhantomData } } }"
        cur = "struct S { _marker: PhantomData<fn(B) -> S> }\nimpl S { fn new() -> S { S { _marker: PhantomData } } }"
        rep = "struct S { _marker: PhantomData<fn() -> S> }\nimpl S { fn new() -> S { S { _marker: PhantomData } } }"
        obls = derive_missing_obligations(base, cur, rep, cur)
        # The _marker line appears once (deduped), not twice.
        marker_obls = [o for o in obls if "_marker" in o.line]
        # RR46-31: the EXACT count + content — `<= 1` admitted the
        # vacuous 0 (the silent obligation drop the module's own
        # docstrings call the critical harm)
        assert len(marker_obls) == 1, marker_obls
        assert "_marker" in marker_obls[0].line


# ---------------------------------------------------------------------------
# _render_failure integration (the delta-completion counterexample)
# ---------------------------------------------------------------------------


class TestRenderFailureIntegration:
    def test_missing_lines_render_as_delta_completion(self):
        """The repair prompt renders missing_lines with the conflict-type-aware
        action instruction, not a generic key-value dump."""
        from capybase.resolution_engine import _render_failure
        from capybase.conflict_model import VerificationFailure
        f = VerificationFailure(
            validator="preservation_heuristic",
            severity="warning",
            message="resolved text copies CURRENT verbatim, but REPLAYED "
                    "has unaccounted changes (additive)",
            detail={
                "copied_side": "current",
                "missing_lines": ["fn b() { 2 }", "use crate::x;"],
                "conflict_type": "additive",
                "action": "integrate them into the candidate",
                "deferred_comments": 1,
                "missing_count": 2,
            },
        )
        rendered = _render_failure(f)
        assert "identical to CURRENT" in rendered
        assert "conflict type: additive" in rendered
        assert "DELTA-COMPLETION TASK" in rendered
        assert "apply the above change(s)" in rendered
        assert "+ fn b() { 2 }" in rendered
        assert "+ use crate::x;" in rendered
        assert "deferred to the comment pass" in rendered

    def test_exclusive_conflict_renders_choose_instruction(self):
        """An exclusive conflict renders 'keep your selection OR switch' —
        NOT 'integrate' (which is impossible for mutually-exclusive
        alternatives)."""
        from capybase.resolution_engine import _render_failure
        from capybase.conflict_model import VerificationFailure
        f = VerificationFailure(
            validator="preservation_heuristic",
            severity="warning",
            message="resolved text copies CURRENT verbatim, but REPLAYED "
                    "has unaccounted changes (exclusive)",
            detail={
                "copied_side": "current",
                "missing_lines": ["_marker: PhantomData<fn() -> S>,"],
                "conflict_type": "exclusive",
                "action": "These are mutually-exclusive alternatives at the "
                          "same position — keep your selection OR switch to "
                          "the other side's value; both are valid.",
                "deferred_comments": 0,
                "missing_count": 1,
            },
        )
        rendered = _render_failure(f)
        assert "conflict type: exclusive" in rendered
        assert "keep your selection OR switch" in rendered
        assert "integrate" not in rendered  # NOT an integration task

    def test_non_preservation_failure_renders_normally(self):
        """A syntax failure (no missing_lines) renders via the standard
        key-value path, unchanged."""
        from capybase.resolution_engine import _render_failure
        from capybase.conflict_model import VerificationFailure
        f = VerificationFailure(
            validator="syntax", severity="error",
            message="unclosed delimiter",
            detail={"line": 5, "col": 12},
        )
        rendered = _render_failure(f)
        assert "[syntax] unclosed delimiter" in rendered
        assert "line: 5" in rendered
        assert "col: 12" in rendered


class TestGenuineMergeAccounting:
    """Phase 7: detect dropped changes in genuine two-sided merges."""

    def test_genuine_merge_drops_replayed_addition(self):
        """A genuine merge that drops one side's addition is detected."""
        base = "use std::io;\nfn main(){}"
        cur = "use std::io;\nuse std::sync::Arc;\nfn main(){}"
        rep = "use std::io;\nuse std::collections::HashMap;\nfn main(){}"
        # Model merges but drops HashMap
        resolved = "use std::io;\nuse std::sync::Arc;\nfn main(){}"
        missing = derive_missing_obligations(base, cur, rep, resolved)
        assert len(missing) == 1
        assert "HashMap" in missing[0].line
        assert missing[0].side == "replayed"

    def test_genuine_merge_drops_current_addition(self):
        """A genuine merge that drops current's addition is detected."""
        base = "fn a(){}"
        cur = "fn a(){}\nfn b(){}"
        rep = "fn a(){}\nfn c(){}"
        resolved = "fn a(){}\nfn c(){}"  # dropped b
        missing = derive_missing_obligations(base, cur, rep, resolved)
        assert len(missing) == 1
        assert "fn b" in missing[0].line
        assert missing[0].side == "current"

    def test_genuine_merge_preserves_both(self):
        """A merge that preserves both sides has zero missing."""
        base = "fn a(){}"
        cur = "fn a(){}\nfn b(){}"
        rep = "fn a(){}\nfn c(){}"
        resolved = "fn a(){}\nfn b(){}\nfn c(){}"
        missing = derive_missing_obligations(base, cur, rep, resolved)
        assert len(missing) == 0

    def test_genuine_merge_exclusive_choice_not_flagged(self):
        """Exclusive choices (same anchor, different value) are not flagged
        as dropped additions — the proof-class system handles them."""
        base = 'const VERSION: &str = "1.0";'
        cur = 'const VERSION: &str = "2.0";'
        rep = 'const VERSION: &str = "1.5";'
        # (RR53-14: a dead `missing = ...` for the one-sided copy stood
        # here — computed, never asserted (the one-sided case is pinned
        # elsewhere); deleted. The genuine-merge path is the seat's
        # subject:)
        resolved2 = 'const VERSION: &str = "2.1";'  # tweaked — genuine merge
        missing2 = derive_missing_obligations(base, cur, rep, resolved2)
        # Both sides' values differ from the candidate but same anchor → exclusive
        assert len(missing2) == 0

    def test_genuine_merge_list_union_not_flagged(self):
        """A list union (both side's items present) is not flagged."""
        base = 'ITEMS = ["a", "b"]'
        cur = 'ITEMS = ["a", "b", "c"]'
        rep = 'ITEMS = ["a", "b", "d"]'
        resolved = 'ITEMS = ["a", "b", "c", "d"]'  # union
        missing = derive_missing_obligations(base, cur, rep, resolved)
        assert len(missing) == 0

    def test_one_sided_copy_still_works(self):
        """Back-compat: one-sided copy detection is unchanged."""
        base = "fn a(){}"
        cur = "fn a(){}\nfn b(){}"
        rep = "fn a(){}\nfn c(){}"
        resolved = cur  # copied current
        missing = derive_missing_obligations(base, cur, rep, resolved)
        assert len(missing) == 1
        assert "fn c" in missing[0].line
        assert missing[0].side == "replayed"


# ---------------------------------------------------------------------------
# RR-N-49 — a keyword is never an anchor. The old _ANCHOR_RE consumed only
# fn/def/class/struct/enum/impl, so every let/const/static line anchored on
# its KEYWORD and every control-flow statement on ITS — one false exclusive
# family per keyword, silently dropping additive obligations the Tier-A
# cascade (block_insertion above all) should have restored.
# ---------------------------------------------------------------------------

def test_rr_n49_anchor_truth_table():
    from capybase.change_accounting import _anchor_of
    cases = [
        # variable declarations anchor on the declared NAME
        ("let foo = 42;", "foo"),
        ("let mut count = 0;", "count"),
        ("const BUFFER_CAP: usize = 1024;", "BUFFER_CAP"),
        ("static mut COUNTER: u32 = 0;", "COUNTER"),
        # C/C++ typed declarators skip the type token(s) to the name
        ("const int A = 1;", "A"),
        ("static uint32_t x = 0;", "x"),
        ("unsigned long y = 0;", "y"),
        # pointer-shaped declarators have no anchor (additive-safe)
        ("static int *p = 0;", ""),
        # control flow has NO anchor — every `if` is not one family
        ("if ok {", ""), ("while cond {", ""), ("return Ok(());", ""),
        ("match guard {", ""), ("for x in y:", ""), ("else {", ""),
        # preserved anchors
        ("fn encode() {}", "encode"),
        ("pub struct Config {", "Config"),
        ("_marker: PhantomData<S>,", "_marker"),
        ("def f():", "f"),
        # identifiers CONTAINING keywords are untouched
        ("letting = 5", "letting"),
        ("let_value = 1", "let_value"),
        # RR-N-49-REVIEW: destructuring patterns hold no identifier
        # after the keyword — the regex BACKTRACKS out of keyword
        # consumption and captured the keyword itself ("let"); a
        # keyword-as-identifier means backtracking happened → no anchor
        ("let (a, b) = t;", ""),
        ("let [a, b] = s;", ""),
        ("let mut (a, b) = t;", ""),
    ]
    for line, want in cases:
        got = _anchor_of(line)
        assert got == want, f"{line!r}: got {got!r}, want {want!r}"


def test_rr_n49_independent_let_additions_are_not_exclusive():
    """THE harm discriminator: the candidate kept its own `let b`, the
    replayed branch added `let c` — independent additive statements. The
    keyword anchors made them collide on "let": the genuine-merge path
    SILENTLY DROPPED the obligation (empty list pre-fix) and the
    obligations path flagged exclusive=True (filtered by every Tier-A
    codec). Both now carry it as a plain missing addition."""
    from capybase.change_accounting import (
        _derive_missing_for_genuine_merge)
    base = "fn f() {\n    let a = 1;\n}\n"
    cand = "fn f() {\n    let a = 1;\n    let b = 2;\n}\n"
    rep = "fn f() {\n    let a = 1;\n    let c = 3;\n}\n"
    gm = _derive_missing_for_genuine_merge(base, cand, rep, cand)
    assert any(o.line.strip() == "let c = 3;" and not o.exclusive
               for o in gm), [(o.line.strip(), o.exclusive) for o in gm]
    obls = derive_missing_obligations(base, cand, rep, cand)
    missing = [o for o in obls if o.status == "MISSING"]
    assert any(o.line.strip() == "let c = 3;" and not o.exclusive
               for o in missing), [(o.line.strip(), o.exclusive)
                                   for o in missing]


def test_rr14_01_shared_type_fields_are_not_rename_exclusive():
    """RR14-01 (CRITICAL, fails pre-fix): the rename-exclusivity suffix
    rule flagged a plain field addition as a rename of any sibling
    field SHARING ITS TYPE — ``timeout: u32,`` vs the candidate's
    ``retries: u32,`` both reduce to suffix ``: u32,`` (>= 4 chars),
    so the obligation went out exclusive=True and every Tier-A codec
    (named_field_union, block_insertion, import_union) declined it —
    the field silently dropped, compile error, LLM fallback. Rename
    exclusivity now requires a COMPOUND delimiter (``{`` or ``(``) in
    the suffix and never a type annotation (``:``-leading — even the
    tuple-typed ``: (u32, u32),`` carries its parens legitimately)."""
    from capybase.change_accounting import derive_missing_obligations
    base = "struct Config {\n    name: String,\n}\n"
    cur = "struct Config {\n    name: String,\n    retries: u32,\n}\n"
    rep = "struct Config {\n    name: String,\n    timeout: u32,\n}\n"
    obs = derive_missing_obligations(base, cur, rep, cur)
    vict = [o for o in obs if "timeout" in o.line]
    assert vict and vict[0].exclusive is False
    assert vict[0].status == "MISSING"
    # victim 2: the tuple-typed compound (the ':' guard's own case)
    cur_t = "struct C {\n    a: String,\n    opts: (u32, u32),\n}\n"
    rep_t = "struct C {\n    a: String,\n    pair: (u32, u32),\n}\n"
    obs_t = derive_missing_obligations(
        "struct C {\n    a: String,\n}\n", cur_t, rep_t, cur_t)
    vict_t = [o for o in obs_t if "pair" in o.line]
    assert vict_t and vict_t[0].exclusive is False
    # control: the canonical rename shape (constructor body) still fires
    cur_r = "fn build() {\n    Self { stream };\n}\n"
    rep_r = "fn build() {\n    Sse { stream };\n}\n"
    obs_r = derive_missing_obligations(
        "fn build() {\n    old();\n}\n", cur_r, rep_r, cur_r)
    ren = [o for o in obs_r if "Sse" in o.line]
    assert ren and ren[0].exclusive is True


def test_rr14_05_sibling_items_across_containers_not_exclusive():
    """RR14-05 (fails pre-fix): res_anchors kept ONE line per
    identifier — a sibling item sharing the name (impl Bar's `new`
    when the candidate already has impl Foo's `new`) hit the
    anchor-exclusivity rule: the GENUINE-merge path silently DROPPED
    the obligation entirely (the method went missing from the merge
    with no signal), and the one-sided path flagged exclusive=True
    (every Tier-A codec then declined it). The law is now
    CONTAINER-scoped: same-name items in DIFFERENT impl/trait/class
    blocks are siblings (an addition to integrate); same container or
    both top-level keeps the exclusive reading. The blueprint's
    blanket _is_item_definition exemption was REJECTED — it broke the
    pinned same-scope exclusives (const VERSION, the synthesized
    third-body fn)."""
    from capybase.change_accounting import derive_missing_obligations
    base = "struct Foo {}\nstruct Bar {}\n"
    cur = ("struct Foo {}\nstruct Bar {}\nimpl Foo {\n"
           "    pub fn new() -> Self { Foo {} }\n}\n")
    rep = ("struct Foo {}\nstruct Bar {}\nimpl Bar {\n"
           "    pub fn new() -> Self { Bar {} }\n}\n")
    # victim 1: genuine merge — the obligation exists (dropped pre-fix)
    obs = derive_missing_obligations(base, cur, rep, cur + "// note\n")
    vict = [o for o in obs if "Bar {}" in o.line]
    assert vict and vict[0].status == "MISSING"
    # victim 2: one-sided copy — the flag is cleared
    obs2 = derive_missing_obligations(base, cur, rep, cur)
    vict2 = [o for o in obs2 if "Bar {}" in o.line]
    assert vict2 and vict2[0].exclusive is False
    # control: same top-level fn, synthesized third body — still exclusive
    assert derive_missing_obligations(
        "fn a() { 1 }\n", "fn a() { 2 }\n", "fn a() { 3 }\n",
        "fn a() { 4 }\n") == []
    # control: same-name items in the SAME impl — still exclusive
    b3 = "impl X {\n    fn m() { 1 }\n}\n"
    c3 = "impl X {\n    fn m() { 2 }\n}\n"
    r3 = "impl X {\n    fn m() { 3 }\n}\n"
    obs3 = derive_missing_obligations(b3, c3, r3, c3)
    m = [o for o in obs3 if "fn m" in o.line]
    assert m and m[0].exclusive is True
    # control: same-name consts (pinned shape) — still exclusive
    obs4 = derive_missing_obligations(
        'const VERSION: &str = "1.0";', 'const VERSION: &str = "2.0";',
        'const VERSION: &str = "1.5";', 'const VERSION: &str = "2.1";')
    assert obs4 == []


def test_rr14_05_review_fn_containers_are_containers():
    """Deep-review extension of RR14-05: FN headers are containers —
    without them, two same-name LOCALS in different fns of ONE impl
    resolved to the same 'impl X' container and the later local was
    flagged exclusive (one-sided) / silently DROPPED (genuine) — fn
    c's `let v = 3` vanished from the obligations while fn b legally
    carries its own `let v`. All RR14-05 controls re-frozen."""
    from capybase.change_accounting import derive_missing_obligations
    base = "impl X {\n    fn a() {\n        let v = 1;\n    }\n}\n"
    current = ("impl X {\n    fn a() {\n        let v = 1;\n    }\n"
               "    fn b() {\n        let v = 2;\n    }\n}\n")
    replayed = ("impl X {\n    fn a() {\n        let v = 1;\n    }\n"
                "    fn c() {\n        let v = 3;\n    }\n}\n")
    obs = derive_missing_obligations(base, current, replayed, current)
    v3 = [o for o in obs if "v = 3" in o.line]
    assert v3 and v3[0].exclusive is False
    gen = derive_missing_obligations(base, current, replayed,
                                     current + "// n\n")
    assert any("v = 3" in o.line for o in gen)
    # controls: the same-fn/same-impl exclusive and the pinned shapes
    c3 = "impl X {\n    fn m() { 2 }\n}\n"
    r3 = "impl X {\n    fn m() { 3 }\n}\n"
    b3 = "impl X {\n    fn m() { 1 }\n}\n"
    m = [o for o in derive_missing_obligations(b3, c3, r3, c3)
         if "fn m" in o.line]
    assert m and m[0].exclusive is True
    assert derive_missing_obligations(
        "fn a() { 1 }\n", "fn a() { 2 }\n", "fn a() { 3 }\n",
        "fn a() { 4 }\n") == []
    assert derive_missing_obligations(
        'const VERSION: &str = "1.0";', 'const VERSION: &str = "2.0";',
        'const VERSION: &str = "1.5";',
        'const VERSION: &str = "2.1";') == []


def test_rr18_19_python_locals_in_different_fns_are_not_exclusive():
    """RR18-19 (fails pre-fix): _enclosing_container was brace-only
    and Python's brace-less defs were containerless — but
    _same_container_as_any treats None == None as the SAME
    container, so same-name locals in DIFFERENT functions (the
    report's retries=3 in fetch_data vs retries=10 in poll_worker)
    read as one scope and the dropped addition was silently
    dismissed as an exclusive choice — no obligation, silent data
    loss. The indentation walk finds the enclosing def/class/
    async-def header; braces count on comment/string-stripped
    lines (f-string braces no longer corrupt the depth)."""
    from capybase.change_accounting import (
        _enclosing_container, _same_container_as_any)
    side = ["def fetch_data():", "    retries = 3", "",
            "def poll_worker():", "    retries = 10"]
    res = ["def fetch_data():", "    pass", "",
           "def poll_worker():", "    retries = 10"]
    assert _enclosing_container(side, 1) == "def fetch_data():"
    assert _enclosing_container(res, 4) == "def poll_worker():"
    assert _same_container_as_any(           # different fns: NOT
        side, 1, res, [4]) is False   # exclusive
    same = ["def fetch_data():", "    retries = 3"]
    assert _same_container_as_any(           # same fn: exclusive
        same, 1, same, [1]) is True
    top = ["retries = 3"]
    assert _same_container_as_any(           # module level law
        top, 0, ["retries = 10"], [0]) is True
    # braces inside strings do not open containers (RR46-36: the debug
    # print replaced by the container-IDENTITY assert — `is not None`
    # could not tell the correct fn container from brace-depth corruption)
    rust = ['impl Foo {', '    fn a() {', '        let s = "}}}";',
            '        let v = 3;', '    }', '}']
    assert _enclosing_container(rust, 3) == "fn a() {", \
        _enclosing_container(rust, 3)   # the exact header line (probed)


class TestRR19_76GenuineMergeRefinements:
    """RR19-76 (fails pre-fix): the genuine-merge path's anchor-collision
    branch treated EVERY collision as an exclusive choice — the
    single-branch path's import-list and derive-attribute refinements
    were missing, so a dropped import ITEM or derive trait vanished with
    NO MISSING obligation (the fixup codecs never saw it). The fixtures
    are GENUINE BLENDS (resolved != either side — the router sends a
    side-copy to the single-branch path, which already had the
    refinements)."""

    def test_dropped_import_item_is_missing_not_exclusive(self):
        base = "use crate::util::Foo;\nfn main(){}\n"
        cur = "use crate::util::{Foo, Bar};\nfn main(){}\n"
        rep = "use crate::util::{Foo, Baz};\nfn main(){}\n"
        # a genuine blend: resolved differs from BOTH sides
        resolved = "use crate::util::{Foo, Bar};\nfn main(){ merged }\n"
        missing = derive_missing_obligations(base, cur, rep, resolved)
        baz = [o for o in missing if "Baz" in o.line]
        assert len(baz) == 1, [o.line for o in missing]
        assert baz[0].side == "replayed"

    def test_dropped_derive_trait_is_missing_not_exclusive(self):
        base = "struct S;\n"
        cur = "#[derive(Debug, Clone)]\nstruct S;\n"
        rep = "#[derive(Debug, Serialize)]\nstruct S;\n"
        resolved = "#[derive(Debug, Clone)]\nstruct S;\n// merged\n"
        missing = derive_missing_obligations(base, cur, rep, resolved)
        ser = [o for o in missing if "Serialize" in o.line]
        assert len(ser) == 1, [o.line for o in missing]

    def test_a_genuine_replacement_stays_exclusive(self):
        # DISJOINT import items at one anchor — neither a superset, a
        # genuine either/or replacement inside a genuine blend
        base = "use crate::util::Foo;\nfn main(){}\n"
        cur = "use crate::util::{Foo, Bar};\nfn main(){}\n"
        rep = "use crate::util::{Zed};\nfn main(){}\n"
        resolved = "use crate::util::{Quux};\nfn main(){ merged }\n"
        missing = derive_missing_obligations(base, cur, rep, resolved)
        assert missing == [], [o.line for o in missing]


class TestRR19_77ImportListForms:
    """RR19-77 (fails pre-fix): the import-list regex demanded plain
    'pub ' and a mandatory 'path::' prefix — visibility-qualified forms
    (pub(crate)/pub(super)/pub(in path)) and pathless root imports
    (use {a, b};) parsed as opaque lines, so the additive-import
    refinements (single-branch AND genuine-merge) never activated for
    them. CALIBRATION beyond the malformed blueprint diff: a pathless
    line REQUIRES the 'use' keyword — a bare optional prefix would
    admit struct-literal lines (Foo { a: 1 };) as import lists."""

    def test_visibility_and_pathless_forms_parse(self):
        from capybase.change_accounting import (
            _import_list_items, _is_import_list_line)
        for line in (
            "pub(crate) use crate::service::{AuthService, BillingService};",
            "pub(super) use a::{X};",
            "pub(in crate::foo) use b::{Y};",
            "use {crate::a, crate::b};",
        ):
            assert _is_import_list_line(line), line
        assert _import_list_items(
            "pub(crate) use crate::service::{A, B};") == \
            frozenset({"A", "B"})
        assert _import_list_items("use {crate::a, crate::b};") == \
            frozenset({"crate::a", "crate::b"})

    def test_struct_literals_stay_opaque(self):
        from capybase.change_accounting import _is_import_list_line
        for line in ("Foo { a: 1 };", "let s = Foo { a: 1 };",
                     "fn main() {}"):
            assert not _is_import_list_line(line), line

    def test_pub_form_participates_in_the_genuine_merge_refinement(self):
        base = "pub(crate) use crate::svc::A;\nfn m(){}\n"
        cur = "pub(crate) use crate::svc::{A, B};\nfn m(){}\n"
        rep = "pub(crate) use crate::svc::{A, C};\nfn m(){}\n"
        resolved = ("pub(crate) use crate::svc::{A, B};\n"
                    "fn m(){ merged }\n")
        missing = derive_missing_obligations(base, cur, rep, resolved)
        c = [o for o in missing if "C" in o.line]
        assert len(c) == 1, [o.line for o in missing]


def test_rr20_27_docstring_spans_are_comment_channel_whole():
    """RR20-27 (fails pre-fix: 13 BODY lines of a 15-line docstring
    classified executable — a candidate that reformatted the docstring
    was rejected on phantom code obligations, and the deferred-comment
    ledger never received the body lines either). The blueprint's
    regex (delimiter lines only) does not fix the reported shape; the
    fix is a SPAN mask over the changed lines: opener+body+closer ride
    the comment channel together."""
    base = "class Ema:\n    def calc(self):\n        return 1\n"
    doc = ['    """Calculate exponential moving average.', ""] + \
          [f"    invariant {i} of the module." for i in range(13)] + \
          ['    """']
    rep = base.replace("        return 1\n",
                       "        return 1\n" + "\n".join(doc) + "\n")
    # the candidate resolves but REFORMATS the docstring body
    cand = base.replace("        return 1\n",
                        "        return 1\n" + "\n".join(
                            l.replace("invariant", "Invariant")
                            for l in doc) + "\n")
    missing = [o for o in derive_missing_obligations(base, base, rep, cand)
               if o.status == "MISSING"]
    assert missing == []                    # pre-fix: body lines MISSING
    # and the comment ledger carries the docstring (body included) —
    # the ledger derives for the one-sided-copy routing (resolved ==
    # the kept side; the dropped side's docstring rides to the pass)
    deferred = derive_deferred_comments(base, rep, base, base)
    assert any("invariant 3" in o.line for o in deferred)
    # controls: real code lines still obligate, and a single-line
    # docstring rides the mask too
    rep2 = base + "def helper():\n    \"\"\"one-liner.\"\"\"\n    pass\n"
    missing2 = [o for o in derive_missing_obligations(base, base, rep2, base)
                if o.status == "MISSING"]
    assert not any('"""' in o.line for o in missing2)  # docstring is not code
    assert any(o.line == "def helper():" for o in missing2)  # code still does
    base3 = "x = 1\n"
    rep3 = base3 + "y = compute(z)\n"
    missing3 = [o for o in derive_missing_obligations(base3, base3, rep3, base3)
                if o.status == "MISSING"]
    assert [o.line for o in missing3] == ["y = compute(z)"]


def test_rr20_57_derive_obligations_are_never_exclusive():
    """RR20-57 DISPOSITIONED OBSERVATION-FALSE (freeze): the report
    claims the derive refinement's unscoped res scan let an unrelated
    struct's #[derive(Debug, Clone)] clear struct Packet's exclusive
    reading (shared Debug). Probed: derive lines anchor to '' at the
    anchor gate (_anchor_of on '#[derive(...)]' and even combined
    '#[derive(...)] pub struct X {' shapes returns ''), so
    `exclusive` is False BEFORE the refinement ever runs — BOTH
    derive-refinement blocks (genuine-merge and single-branch) sit
    behind `exclusive and ...` / the anchor-gated `exclusive = True`
    and are unreachable for derive lines. A dropped derive is an
    ADDITIVE obligation by construction (the anchor gate's own law),
    never a cross-struct-rescued exclusive. This freezes the
    reachability so a future anchor change that makes derives
    exclusive MUST bring the owner scoping with it."""
    from capybase.change_accounting import (
        _anchor_of, derive_missing_obligations)

    assert _anchor_of("#[derive(Debug, Serialize)]") == ""
    assert _anchor_of("#[derive(Debug)] pub struct Packet {") == ""
    # the observable contract: a dropped derive is additive (never
    # exclusive), across structs
    base = "struct Session { a: u32 }\nstruct Packet { b: u32 }\n"
    cur = base
    rep_side = "#[derive(Debug, Serialize)]\nstruct Packet { b: u32 }\n"
    cand = ("#[derive(Debug, Clone)]\nstruct Session { a: u32 }\n"
            "#[derive(Default)]\nstruct Packet { b: u32 }\n")
    missing = [o for o in derive_missing_obligations(
        base, cur, rep_side, cand) if o.status == "MISSING"]
    packet = [o for o in missing
              if o.line.strip() == "#[derive(Debug, Serialize)]"]
    assert packet and all(not o.exclusive for o in packet)


def test_rr21_39_bare_extern_fn_is_an_item_definition():
    """RR21-39 (fails pre-fix): _is_item_definition's extern leg
    demanded a following token — extern\\s+\\S+\\s+ — and \\S+ ate the
    'fn' keyword itself, so every BARE `extern fn` header (the
    implicit-"C"-ABI idiom) classified as a STATEMENT (probe
    pre-fix: pub extern fn ffi_init -> False while extern "C" fn ->
    True); in _audit_hunk_transformations the misclassification
    sends sibling FFI definitions through the structural-suffix
    path, where identical (handle: *mut c_void) -> i32 signatures
    read as mutual renames and the rename-exclusivity guard fires
    against clean function additions. extern's ABI string is
    optional now (same law as RR21-14's item-name regex)."""
    from capybase.change_accounting import _is_item_definition
    assert _is_item_definition("pub extern fn ffi_init() -> i32") is True
    assert _is_item_definition("extern fn ffi_cleanup()") is True
    assert _is_item_definition("pub unsafe extern fn cb()") is True
    # the ABI-string shapes (always worked)
    assert _is_item_definition('extern "C" fn ffi_ok()') is True
    assert _is_item_definition('pub extern "system" fn tick()') is True
    # statements, extern blocks, extern-crate stay non-items
    assert _is_item_definition("let x = 1;") is False
    assert _is_item_definition("extern {") is False
    assert _is_item_definition("extern crate serde;") is False


def test_item_definition_reads_the_one_keyword_family():
    """The item-head check reads the one definition-keyword family
    (branch_intent._DEF_KEYWORDS) beside its own Rust additions. A
    second spelling per module had drifted: the family knew interface,
    function and func while this check did not, so a TypeScript
    interface, a TS function or a Go func head was a STATEMENT here —
    and in _audit_hunk_transformations a changed statement whose
    compound suffix a sibling shares reads as a rename, and the
    rename-exclusivity guard fires against clean sibling definitions
    (the Rust shape of the same defect, EXTEND-85)."""
    from capybase.change_accounting import _is_item_definition
    assert _is_item_definition("interface Repo {") is True
    assert _is_item_definition("function parse(input) {") is True
    assert _is_item_definition("func (s *Server) Start() {") is True
    # the site's own additions stay
    assert _is_item_definition("impl Repo for File {") is True
    assert _is_item_definition("mod tests {") is True
    # Python keeps its own law here: a head names what it defines
    assert _is_item_definition("class") is False
    assert _is_item_definition("def") is False
    assert _is_item_definition("class Repo:") is True
    assert _is_item_definition("async def load():") is True


def test_rr22_03_scoped_visibility_never_collapses_onto_pub():
    """RR22-03 (fails pre-fix, all shapes live-confirmed): _ANCHOR_RE's
    modifier head was (?:pub\\s+)? — 'pub(' failed it, the optional
    keyword group skipped, and the identifier captured the word 'pub'
    ITSELF, so every pub(crate)/pub(super)/pub(in ..) item in a Rust
    file shared ONE exclusive family (fn vs struct mutually exclusive,
    obligations silently dropped). _IMPORT_RE carried the same head:
    pub(crate) use anchored 'pub' instead of its import path."""
    from capybase.change_accounting import _anchor_of
    cases = [
        ("pub(crate) fn handle() {", "handle"),
        ("pub(crate) struct Buffer {", "Buffer"),
        ("pub(super) enum Mode {", "Mode"),
        ("pub(in crate::net) const CAP: usize = 4;", "CAP"),
        ("pub(crate) static mut N: u32 = 0;", "N"),
        ("pub(crate) use crate::x;", "import:crate::x"),
        ("pub use crate::y;", "import:crate::y"),
        # the malformed-qualifier guard: a bare pub is never an anchor
        ("pub", ""),
    ]
    for line, want in cases:
        got = _anchor_of(line)
        assert got == want, f"{line!r}: got {got!r}, want {want!r}"
    # THE harm discriminator: two pub(crate) items of different kinds
    # are NOT the same family (pre-fix both anchored 'pub')
    assert _anchor_of("pub(crate) fn render() {}") != \
        _anchor_of("pub(crate) struct Buffer {")


def test_rr22_03_followup_traits_anchor_on_their_name():
    """RR22-03's registered observation, CLOSED (fails pre-fix):
    'trait' was absent from the keyword grammar — an unscoped
    'trait Seal {' matched no keyword, the identifier group
    captured the word 'trait' ITSELF, and every trait in a Rust
    file (scoped or not) collapsed onto ONE exclusive family
    (probe pre-fix: 'trait Seal {' and 'pub trait Store {' BOTH
    anchored 'trait') — a dropped-trait obligation silently
    swallowed by any surviving trait in the merge, the same
    false-exclusivity family disease RR22-03 killed for
    fn/struct/enum/const. Traits now anchor on their NAME; a bare
    'trait' token never anchors (the _DECL_KEYWORDS backstop)."""
    from capybase.change_accounting import _anchor_of
    cases = [
        ("trait Seal {", "Seal"),
        ("pub trait Store {", "Store"),
        ("pub(crate) trait Handler {", "Handler"),
        # the backstop: a bare/odd trait token is never an anchor
        ("trait", ""),
        ("trait;", ""),
    ]
    for line, want in cases:
        got = _anchor_of(line)
        assert got == want, f"{line!r}: got {got!r}, want {want!r}"
    # THE harm discriminator: two traits are DIFFERENT families
    # (pre-fix both anchored 'trait' — one exclusive family for
    # every trait in the file)
    assert _anchor_of("trait Seal {") != _anchor_of("trait Store {")
    # and a trait is not the family of an impl of it (pre-fix:
    # 'trait' vs 'Seal' — accidentally distinct; now Seal vs Seal,
    # which is CORRECT: an impl anchors on the trait it implements,
    # the existing impl law unchanged)
    assert _anchor_of("impl Seal for S {") == "Seal"
    # the RR22-03 matrix rides unchanged (controls)
    assert _anchor_of("pub(crate) fn render() {}") == "render"
    assert _anchor_of("pub(crate) struct Buffer {") == "Buffer"
    assert _anchor_of("pub") == ""


def test_rr27_04_rename_exclusivity_honors_containers_and_tokens_anchor():
    """RR27-04 (fails pre-fix on both legs): (A) the rename-type
    exclusivity loop scanned EVERY candidate line for a matching
    structural suffix — the anchor-based site above it applies the
    SIBLING law (_same_container_as_any, RR14-05), but the rename leg
    did not: an identical helper call in a SIBLING function (fn
    first's let a = execute(&conn) vs the branch's let b for fn
    second) matched the suffix with a different anchor, read as a
    rename CHOICE, and the dropped line was silently abandoned as
    exclusive (probe pre-fix: exclusive=True). The changed line must
    share the enclosing container with the matching candidate line —
    a same-container rename stays exclusive (the pinned law's shape).
    (B) _value_substring_preserved's docstring says items are
    filtered against base lines "AT THE SAME ANCHOR" — the code
    joined the WHOLE FILE base (a comment's 'developer' stripped a
    'dev' item; the union read unpreserved) and matched the candidate
    with a BARE substring ('auth' rode inside 'author' and certified
    an item the candidate never had). The base filter is anchor-
    scoped and the candidate match is QUOTE-ANCHORED whole-token."""
    from capybase.change_accounting import (
        _value_substring_preserved, derive_missing_obligations,
    )

    # Leg A: the sibling helper call is NOT a rename choice (pre-fix:
    # exclusive=True, the obligation silently excluded from feedback)
    base = "fn first() {\n    let a = execute(&conn);\n}\n" \
           "fn second() {}\n"
    rep = "fn first() {\n    let a = execute(&conn);\n}\n" \
          "fn second() {\n    let b = execute(&conn);\n}\n"
    obls = derive_missing_obligations(base, base, rep, base)
    by_line = {o.line.strip(): o.exclusive for o in obls}
    assert by_line.get("let b = execute(&conn);") is False

    # the same-container rename STAYS exclusive (the pinned shape:
    # different anchors, same suffix, one scope)
    base2 = "impl F {\n    fn m(&self) {\n" \
            "        let a = Self { stream };\n    }\n}\n"
    rep2 = "impl F {\n    fn m(&self) {\n" \
           "        let a = Sse { stream };\n    }\n}\n"
    obls2 = derive_missing_obligations(base2, base2, rep2, base2)
    same_scope = {o.line.strip(): o.exclusive for o in obls2}
    assert same_scope.get("let a = Sse { stream };") is True

    # Leg B: the whole-file base bleed and the bare substring
    base_lines = ["# developer notes", "CONFIG = []"]
    # pre-fix FN: 'dev' stripped by the comment's 'developer' -> False
    assert _value_substring_preserved(
        'CONFIG = ["dev"]', 'CONFIG = ["dev"]', base_lines) is True
    # pre-fix FP: 'auth' matched inside 'author' -> True
    assert _value_substring_preserved(
        'CONFIG = ["auth"]', 'CONFIG = ["author"]',
        ["CONFIG = []"]) is False
    # controls: a real union still verifies; a dropped item still not
    assert _value_substring_preserved(
        'X = ["dev"]', 'X = ["core", "dev"]', ['X = ["core"]']) is True
    assert _value_substring_preserved(
        'X = ["dev"]', 'X = ["core"]', ['X = ["core"]']) is False
    # single-quote style matches too
    assert _value_substring_preserved(
        "X = ['dev']", "X = ['core', 'dev']", ["X = ['core']"]) is True


def test_the_rename_leg_reads_the_container_of_the_walk_s_own_copy():
    """The rename leg looked the changed line's container up by the
    first occurrence of its text, not by the walk's own index. The same
    key under two TOML tables is two additions; for the second, the
    lookup read the first table, where a same-shape alternative stood.
    The rename law armed against an addition whose own table holds no
    alternative: the obligation read exclusive, and an exclusive
    obligation is the one the gate filters, so the dropped addition
    shipped (probe before the fix: exclusive=True)."""
    from capybase.change_accounting import derive_missing_obligations

    base = ("[deps.a]\n"
            "alpha = { size = 1 }\n"
            "gamma = { size = 1 }\n"
            "\n"
            "[deps.b]\n"
            "other = \"x\"\n")
    # the dropped side adds under [deps.b] a key [deps.a] already holds
    rep = base.replace("other = \"x\"\n",
                       "other = \"x\"\nalpha = { size = 1 }\n")
    obls = derive_missing_obligations(base, base, rep, base)
    assert [(o.line.strip(), o.status, o.side, o.exclusive)
            for o in obls] == [
        ("alpha = { size = 1 }", "MISSING", "replayed", False)]

    # a same-shape alternative under the walk's OWN table still arms the
    # rename law: the addition is a choice there
    cur = base.replace("other = \"x\"\n",
                       "other = \"x\"\ngamma = { size = 1 }\n")
    obls = derive_missing_obligations(base, cur, rep, cur)
    assert [(o.line.strip(), o.status, o.exclusive) for o in obls] == [
        ("alpha = { size = 1 }", "MISSING", True)]


def test_rr35_01_macro_rules_head_never_anchors_addition_not_exclusive():
    """RR35-01's table missing one row (fails pre-fix): a Rust macro's
    head is ``macro_rules! name {`` — the leading identifier is the
    keyword itself, and with no ``macro_rules`` row in the
    declaration-keyword table EVERY macro definition in a file
    anchored that one word. A side's ADDED macro then shared its
    anchor with any macro the candidate already held: both top-level,
    one container, so the dropped definition classified as an
    EXCLUSIVE choice against a DIFFERENT macro — the codecs filtered
    the exclusive obligation out and the preservation gate passed a
    copy that dropped it. The head anchors nothing, like a function's
    head; two macros are two families, never a choice."""
    from capybase.change_accounting import (
        _anchor_of,
        derive_missing_obligations,
    )

    # the anchor seat: a macro head anchors nothing (the keyword-
    # never-an-anchor law every other declaration spelling obeys)
    assert _anchor_of("macro_rules! counters {") == ""
    assert _anchor_of("macro_rules! helpers {") == ""

    # THE harm discriminator: base defines one macro, the replayed
    # side adds a second, the candidate copies current — the added
    # head is a MISSING obligation and NOT exclusive (pre-fix:
    # exclusive=True, which the codecs filter and the gate both read
    # as "the model chose").
    base = "macro_rules! helpers { () => {{}} }\n"
    current = base
    replayed = base + "macro_rules! counters { () => {{}} }\n"
    resolved = current
    obs = derive_missing_obligations(base, current, replayed, resolved)
    missing = [o for o in obs if o.status == "MISSING"]
    assert len(missing) == 1, [o.line for o in obs]
    assert "macro_rules! counters" in missing[0].line
    assert missing[0].exclusive is False


def _two_table_texts(added: str) -> tuple[str, str, str]:
    """A manifest whose current side adds one dependency under
    ``[dependencies]`` and whose replayed side adds the same text under
    both tables; the base has it under neither."""
    base = ('[dependencies]\nregex = "1"\n\n'
            '[dev-dependencies]\ntempfile = "3"\n')
    current = ('[dependencies]\nregex = "1"\n' + added + '\n\n'
               '[dev-dependencies]\ntempfile = "3"\n')
    replayed = ('[dependencies]\nregex = "1"\n' + added + '\n\n'
                '[dev-dependencies]\ntempfile = "3"\n' + added + '\n')
    return base, current, replayed


def _shape(obligations) -> list[tuple[str, str, bool]]:
    return [(o.line, o.status, o.exclusive) for o in obligations]


def test_the_same_text_added_under_two_tables_obliges_the_second_table():
    """The candidate is the current side: it keeps the dependency under
    ``[dependencies]`` and not under ``[dev-dependencies]``. The
    single-branch walk deduplicated by text alone, before it consulted
    the table: the first copy settled the text and the second-table
    addition was skipped with no obligation — where the genuine-merge
    walk on the same texts reports it. The copy shipped without the
    dev-dependency and the preservation gate passed on an empty list."""
    base, current, replayed = _two_table_texts('criterion = "0.3"')
    assert _shape(derive_missing_obligations(
        base, current, replayed, current)) == [
        ('criterion = "0.3"', "MISSING", False)]
    # the genuine-merge walk on the same texts, for contrast
    merged = current.replace('regex = "1"\n', 'regex = "1"\n# merged\n')
    assert _shape(derive_missing_obligations(
        base, current, replayed, merged)) == [
        ('criterion = "0.3"', "MISSING", False)]


def test_the_genuine_merge_walk_judges_each_tables_copy_on_its_own():
    """One side adds the same ``k = ["t"]`` under two tables and the
    candidate is a genuine merge. The genuine-merge walk deduplicated by
    text alone, before its own table-scoped presence test ran: one
    obligation named the first table's copy, and a candidate holding
    that one made the second table's addition PRESENT by association —
    no obligation, no codec and no certificate ever saw it. The
    single-branch walk judges each table's copy on its own; this walk
    reads the same key."""
    base = '[a]\nx = "1"\n\n[b]\ny = "1"\n'
    side = '[a]\nx = "1"\nk = ["t"]\n\n[b]\ny = "1"\nk = ["t"]\n'
    merged = base.replace('x = "1"\n', 'x = "1"\n# merged\n')
    assert _shape(derive_missing_obligations(base, base, side, merged)) == [
        ('k = ["t"]', "MISSING", False), ('k = ["t"]', "MISSING", False)]
    # a candidate that keeps the first table's copy still owes the second
    keeps_first = merged.replace('x = "1"\n# merged\n',
                                 'x = "1"\n# merged\nk = ["t"]\n')
    assert _shape(derive_missing_obligations(
        base, base, side, keeps_first)) == [('k = ["t"]', "MISSING", False)]


def test_an_addition_reads_the_container_the_walk_named():
    """The dropped side adds ``serde = "1"`` under ``[dev-dependencies]``
    and the candidate carries the same text under ``[dependencies]``.
    The container comparison found the changed line at its first
    occurrence in the side — under ``[dependencies]`` — so the addition
    read as the candidate line's twin container: an exclusive choice
    on the single-branch path, which the gate filters, and a swallowed
    obligation on the genuine-merge path. The walk had already named
    the line's own index; the comparison reads that now."""
    base = ('[dependencies]\nserde = "1"\n\n'
            '[dev-dependencies]\ntempfile = "3"\n')
    replayed = ('[dependencies]\nserde = "1"\n\n'
                '[dev-dependencies]\ntempfile = "3"\nserde = "1"\n')
    assert _shape(derive_missing_obligations(
        base, base, replayed, base)) == [('serde = "1"', "MISSING", False)]
    merged = base + "\n# merged\n"
    assert _shape(derive_missing_obligations(
        base, base, replayed, merged)) == [('serde = "1"', "MISSING", False)]
    # a different VALUE under the same table is still a choice: the
    # candidate keeps the old version where the side wrote the new one
    old = '[dependencies]\n\n[dev-dependencies]\nserde = "0.9"\n'
    new = '[dependencies]\n\n[dev-dependencies]\nserde = "1"\n'
    assert [s for s in _shape(
        derive_missing_obligations(old, old, new, old))
        if s[0] == 'serde = "1"'] == [('serde = "1"', "MISSING", True)]
