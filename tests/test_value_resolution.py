"""Spec for value-resolution conflict detection.

A value resolution is a conflict where both sides preserve the SAME statement
shape (a return, an assignment to the same target) and only a value/expression
diverges — picking either side is the correct merge, not a dropped intent. These
tests pin classify_value_resolution for Python (ast) and Family-A (regex).
Pure — no I/O, no model.
"""

from __future__ import annotations

from capybase.value_resolution import classify_value_resolution


# ---------------------------------------------------------------------------
# Python: return value resolution
# ---------------------------------------------------------------------------


def test_python_return_value_conflict_indented():
    """The py_simple case: indented return statements with different values."""
    r = classify_value_resolution(
        "return 'hello'", "    return 'hi'", "    return 'howdy'", "python"
    )
    assert r is not None
    assert r.kind == "return"
    assert r.target == ""


def test_python_return_value_conflict_all_indented():
    r = classify_value_resolution(
        "    return 1", "    return 2", "    return 3", "python"
    )
    assert r is not None and r.kind == "return"


def test_python_return_bare():
    r = classify_value_resolution("return a", "return b", "return c", "python")
    assert r is not None and r.kind == "return"


# ---------------------------------------------------------------------------
# Python: assignment value resolution
# ---------------------------------------------------------------------------


def test_python_assignment_same_target_divergent_rhs():
    """Both sides assign to `a` with different RHS → assignment value resolution."""
    r = classify_value_resolution("a = 1", "a = 5", "a = f(x) - 2", "python")
    assert r is not None
    assert r.kind == "assignment"
    assert r.target == "a"


def test_python_assignment_indented():
    r = classify_value_resolution("    a = 1", "    a = 5", "    a = 9", "python")
    assert r is not None and r.kind == "assignment" and r.target == "a"


def test_python_augassign_same_target_and_op():
    """a += 1 / a += 2 / a += 3 → augassign value resolution."""
    r = classify_value_resolution("a += 1", "a += 2", "a += 3", "python")
    assert r is not None
    assert r.kind == "augassign"
    assert r.target == "a"


def test_python_augassign_different_op_not_value_resolution():
    """a += 1 vs a -= 2 differ in operator → not a clean value resolution."""
    r = classify_value_resolution("a += 1", "a += 2", "a -= 3", "python")
    assert r is None


# ---------------------------------------------------------------------------
# Python: NOT a value resolution (genuine distinct additions / mismatches)
# ---------------------------------------------------------------------------


def test_python_different_assignment_targets():
    """x = 5 vs y = 6 → different targets, not a value resolution."""
    assert classify_value_resolution("x = 1", "x = 5", "y = 6", "python") is None


def test_python_distinct_additions_function_vs_import():
    """A function def on one side and an import on the other → distinct additions."""
    assert classify_value_resolution(
        "pass", "def foo():\n    return 1", "import os", "python"
    ) is None


def test_python_malformed_fragment_returns_none():
    """Malformed input never raises; returns None."""
    assert classify_value_resolution("garbage{{{", "more}}}", "junk", "python") is None


def test_python_empty_sides_returns_none():
    assert classify_value_resolution("", "", "", "python") is None


def test_python_different_statement_types():
    """A return on one side and an assignment on the other → not a value resolution."""
    assert classify_value_resolution("return 1", "return 2", "x = 3", "python") is None


def test_python_conditional_with_different_guard_not_value_resolution():
    """When the deepest last statement is reached by descending through a
    conditional (``if``), the GUARD must match across all three sides. ``if flag:
    y = 1`` vs ``if not flag: y = 3`` have the same assignment target ``y`` but
    DIFFERENT conditions — a one-sided merge would drop one branch's condition
    logic entirely (silent wrong merge). The descent into the ``if`` body must
    verify the condition is identical before treating the inner assignment as a
    pure value resolution."""
    r = classify_value_resolution(
        "if flag:\n    y = 1",
        "if flag:\n    y = 2",
        "if not flag:\n    y = 3",  # different guard
        "python",
    )
    assert r is None, (
        f"conditionally-guarded assignment with differing guards wrongly "
        f"classified as value resolution: {r}"
    )


def test_python_conditional_with_same_guard_is_value_resolution():
    """Regression guard: when the guard IS identical across all three sides, the
    inner assignment IS a value resolution (the guard is preserved by taking
    either side)."""
    r = classify_value_resolution(
        "if flag:\n    y = 1",
        "if flag:\n    y = 2",
        "if flag:\n    y = 3",  # same guard
        "python",
    )
    assert r is not None and r.kind == "assignment" and r.target == "y"


def test_python_return_in_different_branches_not_value_resolution():
    """``if x: return 1`` vs ``if z: return 3`` — same statement type (return)
    but different guards. A one-sided merge drops one branch's condition; this
    is NOT a value resolution."""
    r = classify_value_resolution(
        "if x:\n    return 1",
        "if x:\n    return 2",
        "if z:\n    return 3",  # different guard
        "python",
    )
    assert r is None, (
        f"return in differently-guarded branches wrongly classified: {r}"
    )


# ---------------------------------------------------------------------------
# Family A (Rust / brace-delimited): regex-based
# ---------------------------------------------------------------------------


def test_rust_return_value_conflict():
    r = classify_value_resolution("return 1", "return 2", "return 3", "rust")
    assert r is not None and r.kind == "return"


def test_rust_let_assignment_same_target():
    r = classify_value_resolution("let x = 1;", "let x = 5;", "let x = 6;", "rust")
    assert r is not None
    assert r.kind == "assignment"
    assert r.target == "x"


def test_rust_bare_assignment_same_target():
    """A bare `x = ...` assignment (no let) with the same target."""
    r = classify_value_resolution("x = 1;", "x = 5;", "x = 6;", "rust")
    assert r is not None and r.kind == "assignment" and r.target == "x"


def test_rust_different_targets_not_value_resolution():
    assert classify_value_resolution(
        "let x = 5;", "let x = 6;", "let y = 7;", "rust"
    ) is None


def test_rust_mutability_difference_not_value_resolution():
    """``let mut x = 1`` vs ``let x = 2`` — the ``mut`` keyword is semantically
    significant in Rust (affects the borrow checker; a non-mut binding can't be
    re-assigned). The Family-A regex swallowed ``mut`` as an optional modifier
    and classified by target ``x`` only, so a one-sided merge could pick the
    non-mut side and silently change (or break) the binding's mutability. The
    full binding signature (``let mut x`` vs ``let x``) must match across all
    three sides for a pure value resolution."""
    r = classify_value_resolution(
        "let mut x = 1;",
        "let x = 2;",      # cur dropped mut
        "let mut x = 3;",
        "rust",
    )
    assert r is None, (
        f"mutability difference (let mut vs let) wrongly classified: {r}"
    )


def test_rust_same_mutability_is_value_resolution():
    """Regression guard: when all three sides use the SAME mutability, the
    assignment IS a value resolution."""
    r1 = classify_value_resolution(
        "let mut x = 1;", "let mut x = 2;", "let mut x = 3;", "rust"
    )
    assert r1 is not None and r1.kind == "assignment" and r1.target == "x"
    r2 = classify_value_resolution(
        "let x = 1;", "let x = 2;", "let x = 3;", "rust"
    )
    assert r2 is not None and r2.kind == "assignment" and r2.target == "x"


def test_javascript_return_value_conflict():
    r = classify_value_resolution(
        "return 'hi'", "return 'howdy'", "return 'hello'", "javascript"
    )
    assert r is not None and r.kind == "return"


def test_family_a_malformed_returns_none():
    assert classify_value_resolution("{{{", "}}}", "junk", "rust") is None


def test_family_a_multi_statement_side_not_value_resolution():
    """Phase 5.2: a side with MULTIPLE statements (``x = 1; y = 2``) must NOT
    classify as a value resolution. The regex matched the FIRST assignment and
    ignored the rest, so a one-sided merge would drop the second statement
    entirely. Only SINGLE-statement sides qualify."""
    # cur has two statements; rep has one. The classifier must not fire on the
    # first assignment of cur (it would license dropping y = 2).
    r = classify_value_resolution(
        "x = 1",
        "x = 2; y = 3",   # two statements
        "x = 4",
        "rust",
    )
    assert r is None, f"multi-statement side wrongly classified: {r}"


def test_family_a_bare_return_vs_valued_return_not_value_resolution():
    """Phase 5.2: a bare ``return`` (early-exit, no value) vs ``return 5`` (a
    valued return) is a CONTROL-FLOW change, not a value resolution. Picking
    one side changes whether the function returns a value at all. All three
    sides must be bare OR all three must return a value."""
    # base and cur are bare returns; rep returns a value.
    r = classify_value_resolution(
        "return",
        "return",
        "return 5",   # valued return — different control-flow shape
        "rust",
    )
    assert r is None, f"bare-vs-valued return wrongly classified: {r}"


def test_family_a_all_bare_returns_is_value_resolution():
    """Regression guard: three bare returns (all early-exits) IS a value
    resolution (picking either is fine — they're control-flow-identical)."""
    r = classify_value_resolution("return", "return", "return", "rust")
    assert r is not None and r.kind == "return"


# ---------------------------------------------------------------------------
# Dispatch + unknown language
# ---------------------------------------------------------------------------


def test_unknown_language_returns_none():
    assert classify_value_resolution("return 1", "return 2", "return 3", "cobol") is None
    assert classify_value_resolution("return 1", "return 2", "return 3", None) is None


def test_as_feature_format():
    """The compact feature string for the conflict-features spine."""
    from capybase.value_resolution import ValueResolution

    assert ValueResolution("return").as_feature() == "return"
    assert ValueResolution("assignment", "a").as_feature() == "assignment:a"
    assert ValueResolution("augassign", "count").as_feature() == "augassign:count"


def test_typed_declarations_classify_s29_377():
    """S29-377 (probed live: C value conflicts ESCALATED —
    `int t = 10;` never classified, so the both-sides token
    pressure flagged every one-value splice as a dropped
    side). The family-A assignment regex now takes an optional
    TYPED-DECLARATION prefix; the prefix-signature comparison
    stays the conservative guard (a type change across sides
    is NOT a value resolution)."""
    from capybase.value_resolution import (
        classify_value_resolution as c)
    vr = c("int t = 10;", "int t = 30;", "int t = 20;", "c")
    assert vr is not None and vr.kind == "assignment" \
        and vr.target == "t"
    vr = c("unsigned long f = 1;", "unsigned long f = 3;",
           "unsigned long f = 2;", "cpp")
    assert vr is not None and vr.target == "f"
    # a TYPE change is not a value resolution
    assert c("int t = 10;", "long t = 30;", "int t = 20;",
             "c") is None
    # S29-377b (the review's live probe: every POINTER/REFERENCE
    # form declined — the same escalate-on-value-splice defect
    # one declarator shape over). Ptr-ness is semantic: a mixed
    # signature (int* vs int) declines.
    assert c("int* p = a;", "int* p = c;", "int* p = r;",
             "c").target == "p"
    assert c("Foo& r = a;", "Foo& r = c;", "Foo& r = r;",
             "cpp").target == "r"
    assert c("unsigned char* buf = 0;", "unsigned char* buf = 2;",
             "unsigned char* buf = 1;", "cpp").target == "buf"
    assert c("int** pp = a;", "int** pp = c;", "int** pp = r;",
             "c").target == "pp"
    assert c("int* p = a;", "int p = c;", "int* p = r;",
             "c") is None
    # RECORDED RESIDUAL RESOLVED by RR21-48 (the deferred target-
    # group touch): the K&R glued-to-target form now classifies —
    # target '*s', and the raw-prefix signature ('char *s' vs
    # 'long *s') keeps the type-change decline sound.
    assert c("char *s = a;", "char *s = c;", "char *s = r;",
             "c").target == "*s"
    assert c("char *s = a;", "long *s = c;", "char *s = r;",
             "c") is None
    # the pre-existing shapes unchanged
    assert c("t = 10", "t = 30", "t = 20", "rust").target == "t"
    assert c("let mut x = 1;", "let mut x = 3;",
             "let mut x = 2;", "rust").target == "x"


def test_rr_n52_post_target_annotation_participates():
    """RR-N-52: the signature comparison sliced at end("target"), so
    post-target type annotations (Rust/TS — ``let x: i32 = 1`` vs
    ``let x: f64 = 2.0`` both sliced to ``let x``) never participated
    — a TYPE change across sides was licensed as a value resolution,
    letting a one-sided merge silently discard it. The annotation
    group now rides the signature pair; the old comment's claim that
    annotations were caught was true only for PREFIX types (C)."""
    from capybase.value_resolution import (
        classify_value_resolution as c)
    # THE discriminator: u32 -> Duration is a type refactor, not a
    # value divergence (pre-fix: licensed)
    assert c("let timeout: u32 = 10;", "let timeout: u32 = 20;",
             "let timeout: Duration = Duration::from_secs(10);",
             "rust") is None
    # annotation-vs-bare is a type change too (pre-fix: licensed)
    assert c("let x: u32 = 1;", "let x: u32 = 3;",
             "let x = 2;", "rust") is None
    # same annotation on all sides: the value-only shape LICENSED
    vr = c("let x: u32 = 1;", "let x: u32 = 3;",
           "let x: u32 = 2;", "rust")
    assert vr is not None and vr.target == "x"
    # the prefix-type law unchanged (S29-377)
    assert c("int t = 10;", "int t = 30;", "int t = 20;",
             "c").target == "t"
    assert c("int t = 10;", "long t = 30;", "int t = 20;",
             "c") is None


# ---------------------------------------------------------------------------
# RR-N-68: the Python single-statement constraint (Family-A's Phase 5.2 twin)
# ---------------------------------------------------------------------------


def test_rr_n68_python_multi_statement_sides_not_value_resolution():
    """RR-N-68: the ast classifier compared only each side's LAST
    statement — a side carrying extra preceding statements classified
    on its tail alone, and the verifiers' value-resolution carve-outs
    (PreservationHeuristic / BothSidesRepresented) then passed a
    one-sided copy unconditionally: every extra statement of the other
    side (side-effect calls, definitions) dropped SILENTLY. The
    report's exact victim shape."""
    r = classify_value_resolution(
        "def get_id(user):\n    return user.old_id\n",
        "    log('looking up')\n"
        "    user_id = db.fetch_id(user)\n"
        "    audit.record(user_id)\n"
        "    return user_id\n",
        "    log('looking up')\n"
        "    user_uuid = db.fetch_uuid(user)\n"
        "    cache.put(user_uuid)\n"
        "    return user_uuid\n",
        "python",
    )
    assert r is None, (
        f"multi-statement sides wrongly classified on their tails: {r}")


def test_rr_n68_python_two_statement_return_tail_declined():
    """The bare two-statement shape (a preceding assignment + the return
    tail): a one-sided merge drops the other side's divergent preceding
    assignment — not a pure value resolution."""
    r = classify_value_resolution(
        "x = 1\nreturn 1", "x = 2\nreturn 2", "x = 3\nreturn 3", "python")
    assert r is None, f"two-statement sides wrongly classified: {r}"


def test_rr_n68_python_two_statement_assign_tail_declined():
    """The assignment-tail variant: first statements diverge freely (y=0 /
    z=2 / w=3) while the tails share the target — pre-fix licensed the
    one-sided merge that drops the foreign first statement."""
    r = classify_value_resolution(
        "y = 0\nx = 1", "z = 2\nx = 2", "w = 3\nx = 3", "python")
    assert r is None, f"two-statement assign-tail wrongly classified: {r}"


def test_rr_n68_python_base_may_carry_the_signature():
    """CONTROL (green both sides): base exempt from the single-statement
    constraint — it may carry the enclosing signature (the
    _deepest_last_stmt contract) while the sides are single-statement
    hunk interiors. Both sides having already dropped base content is
    shared intent, not something a one-sided pick changes."""
    r = classify_value_resolution(
        "def f():\n    return 1", "    return 2", "    return 3", "python")
    assert r is not None and r.kind == "return"


def test_rr_n68_python_one_compound_statement_still_qualifies():
    """CONTROL (green both sides): ONE top-level compound statement is one
    statement — a conditional with matching guards still classifies (the
    interior statements of the copied side ride along verbatim)."""
    r = classify_value_resolution(
        "if flag:\n    y = 1", "if flag:\n    y = 2", "if flag:\n    y = 3",
        "python")
    assert r is not None and r.kind == "assignment" and r.target == "y"


# ---------------------------------------------------------------------------
# RR-N-69: == / === are comparisons, never assignments
# ---------------------------------------------------------------------------


def test_rr_n69_equality_comparison_not_assignment():
    """RR-N-69: the assignment regex's trailing ``=`` matched the first
    ``=`` of ``==``/``===`` — ``status == 200;`` matched with target
    ``status``, so divergent comparison values across sides classified as
    assignment value resolutions, licensing a one-sided merge of an
    equality-test change through the verifiers' carve-outs (bypassing
    both-sides preservation on assertion/comparison modifications)."""
    assert classify_value_resolution(
        "status == 200;", "status == 200;", "status == 404;", "c") is None
    assert classify_value_resolution(
        "flag === true;", "flag === true;", "flag === false;",
        "javascript") is None
    assert classify_value_resolution(
        "ok == 1;", "ok == 1;", "ok == 2;", "rust") is None


def test_rr_n69_field_target_equality_declined_too():
    """The obj.field shape of the same defect: a member-access comparison
    must not match either."""
    assert classify_value_resolution(
        "obj.field == 1;", "obj.field == 1;", "obj.field == 2;",
        "cpp") is None


def test_rr_n69_genuine_assignment_still_classifies():
    """CONTROLS (green both sides): a real ``=`` still classifies — including
    an assignment whose RHS CONTAINS ``==`` (the lookahead only rejects the
    matched ``=`` being followed by another ``=``, never RHS content)."""
    r = classify_value_resolution(
        "status = 200;", "status = 200;", "status = 404;", "c")
    assert r is not None and r.kind == "assignment" and r.target == "status"
    r2 = classify_value_resolution(
        "let ok = a == b;", "let ok = a == b;", "let ok = c == d;", "rust")
    assert r2 is not None and r2.target == "ok"


def test_rr11_51_interior_chains_must_be_single_statement():
    """RR11-51 (fails pre-fix): _classify_python checked single-statement
    only at the MODULE level, then _deepest_last_stmt descended through
    MULTI-statement interior bodies comparing only the deepest return —
    a side's preceding statements (validate_auth vs audit_log) and
    else/except arms were invisible, and the one-sided ValueResolution
    license (bypassing both preservation validators) silently dropped
    them. The sides descend only through single-statement chains with
    no else/handlers/finalbody now (base keeps the enclosing-signature
    descent), and Return enforces bare-vs-valued parity."""
    from capybase.value_resolution import classify_value_resolution as C
    # VICTIM: differing preceding statements — declines
    assert C("def process(x):\n    return x + 0\n",
             "def process(x):\n    validate_auth(x)\n    return x + 1\n",
             "def process(x):\n    audit_log(x)\n    return x + 2\n",
             "python") is None
    # else-arm content — declines
    assert C("if a:\n    return 1\n",
             "if a:\n    return 1\nelse:\n    return 2\n",
             "if a:\n    return 3\n", "python") is None
    # bare-vs-valued return parity — declines
    assert C("def f(x):\n    return\n",
             "def f(x):\n    return 1\n",
             "def f(x):\n    return 2\n", "python") is None
    # CONTROL: the genuine single-statement shape still licenses
    assert C("def f(x):\n    return x + 0\n",
             "def f(x):\n    return x + 1\n",
             "def f(x):\n    return x + 2\n",
             "python") is not None


def test_rr13_14_chained_assignments_need_full_target_match():
    """RR13-14 (fails pre-fix): the assignment classifier compared
    only targets[0] — replayed's chained a = b = 3 vs current's a = 2
    classified as a value bump for 'a', licensing a one-sided pick
    that silently discarded the assignment to b. ALL targets must
    match (same count, same names); a genuine same-chain bump still
    licenses."""
    from capybase.value_resolution import classify_value_resolution as C
    assert C("a = 1\n", "a = 2\n", "a = b = 3\n", "python") is None
    assert C("a = 1\n", "a = 2\n", "a = 3\n", "python") is not None
    assert C("a = b = 1\n", "a = b = 2\n", "a = b = 3\n",
             "python") is not None


def test_rr19_33_family_a_same_operator_augassign_resolves():
    """RR19-33, leg 3 adopted (legs 1+2 REJECTED — documented conservative
    design: the Phase 5.2 comment names the string-semicolon/multiline
    false-decline class verbatim and its safety net ('the union/disjoint
    rules catch those cases anyway'); a smarter separator scan would trade
    safe abstention for licensing risk on a regex heuristic). The Python
    family already licenses augassign value resolution (pinned: 'a += 1 /
    a += 2 / a += 3 -> augassign'), with operator mismatch declining —
    Family A now mirrors it: the compound operator rides the signature."""
    r = classify_value_resolution(
        "count += 1", "count += 2", "count += 3", "rust")
    assert r is not None and r.kind == "assignment" and r.target == "count"
    r = classify_value_resolution(
        "self.total += 1", "self.total += 2", "self.total += 5", "rust")
    assert r is not None and r.target == "self.total"
    # operator mismatch declines (the Python family's pinned rule)
    assert classify_value_resolution(
        "count += 1", "count += 2", "count -= 3", "c") is None
    # the controls hold: plain assignment, == rejection, multi-statement
    assert classify_value_resolution(
        "x = 1", "x = 2", "x = 3", "rust").kind == "assignment"
    assert classify_value_resolution(
        "status == 1", "status == 2", "status == 3", "rust") is None
    assert classify_value_resolution(
        "x = 1; y = 2", "x = 1", "x = 1", "rust") is None


def test_rr19_33_string_semicolon_and_multiline_stay_conservative():
    """RR19-33 legs 1+2 REJECTED — freezing the documented decline: the
    Phase 5.2 tightening's own comment accepts these false-declines
    ('conservative — a ; inside a string/bracket would false-decline, but
    the union/disjoint rules catch those cases anyway'); a string-aware
    separator scan inside a regex heuristic would license one-sided
    adoption on any parser bug. The declines route to other resolution
    paths — abstention, never a dropped conflict."""
    assert classify_value_resolution(
        'let d = ";";', 'let d = ",";', 'let d = ":";', "rust") is None
    # RR39-69 moved-law carry: the multiline leg is superseded — a
    # line-wrapped SINGLE statement is one statement (the statement
    # count is the semicolon count); the old newline test routed
    # trivial wrapped value updates into the LLM loop. The
    # string-semicolon decline above stands (the load-bearing leg).
    assert classify_value_resolution(
        "x = foo()\n    .bar()\n    .baz();", "x = 1;", "x = 2;",
        "rust") is not None


def test_rr21_48_pointer_targets_classify():
    """RR21-48 (fails pre-fix): the assignment target group knew
    only dot access — C/C++ pointer targets (node->value, *ptr)
    never matched (probe pre-fix: all declined), and every clean
    one-value pointer-field conflict escalated to the LLM. The
    target group takes the arrow chain and a leading dereference;
    the raw-prefix SIGNATURE (everything up to the target's end)
    keeps type changes declining ('char *s' vs 'long *s' differ)
    and mixed pointer chains declining (a->val vs b->val)."""
    from capybase.value_resolution import classify_value_resolution as c
    assert c("ctx->flags = 0x01;", "ctx->flags = 0x02;",
             "ctx->flags = 0x04;", "c").target == "ctx->flags"
    assert c("node->left->value = 1;", "node->left->value = 2;",
             "node->left->value = 3;", "cpp").target == \
        "node->left->value"
    assert c("*dest = 1;", "*dest = 2;", "*dest = 3;",
             "c").target == "*dest"
    # the declines that keep the extension sound
    assert c("a->val = 1;", "b->val = 2;", "a->val = 3;",
             "c") is None                     # different receivers
    assert c("char *s = a;", "long *s = c;", "char *s = r;",
             "c") is None                     # type change
    # the pre-existing shapes unchanged
    assert c("t = 10", "t = 30", "t = 20", "rust").target == "t"
    assert c("obj.field = 1;", "obj.field = 2;", "obj.field = 3;",
             "c").target == "obj.field"


def test_rr24_10_typed_assignments_classify():
    """RR24-10 (fails pre-fix): ast.AnnAssign is a DIRECT stmt
    subclass, not an Assign subtype — every typed-constant bump
    (TIMEOUT: int = 30, PEP 526) fell through _classify_python's
    three branches to None (probe pre-fix: None on the report's
    exact shape), rejecting trivial value bumps as resolutions and
    driving retry loops. The AnnAssign branch requires the target
    AND the annotation to agree across sides (an annotation change
    is a TYPE change, not a value change) and every side to carry a
    VALUE (a bare x: int has no value to resolve)."""
    from capybase.value_resolution import classify_value_resolution
    # the victim: the typed bump classifies as an assignment
    vr = classify_value_resolution("TIMEOUT: int = 10",
                                   "TIMEOUT: int = 30",
                                   "TIMEOUT: int = 60",
                                   language="python")
    assert vr is not None and vr.kind == "assignment"   # pre: None
    assert vr.target == "TIMEOUT"
    # complex generic annotations ride too
    vr2 = classify_value_resolution(
        "cache: dict[str, Any] = {}",
        "cache: dict[str, Any] = {'a': 1}",
        "cache: dict[str, Any] = {'b': 2}", language="python")
    assert vr2 is not None and vr2.target == "cache"
    # a diverging annotation is a TYPE change — decline
    assert classify_value_resolution(
        "x: int = 1", "x: int = 2", "x: float = 3.0",
        language="python") is None
    # a diverging target declines (the plain-assign law)
    assert classify_value_resolution(
        "x: int = 1", "x: int = 2", "y: int = 3",
        language="python") is None
    # a bare annotation has no value to resolve
    assert classify_value_resolution(
        "x: int", "x: int", "x: int", language="python") is None
    # controls: the plain shapes unchanged
    assert classify_value_resolution(
        "T = 1", "T = 2", "T = 3",
        language="python").target == "T"
    assert classify_value_resolution(
        "t += 1", "t += 2", "t += 3",
        language="python").kind == "augassign"
