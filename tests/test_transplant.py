"""M9 / SA5 (S29-313f, M9-E): branch-test transplantation — the
per-line plan with assertion lines as protected obligations; the
P72 polarity inverted (destination must be a test path; within the
file, infrastructure editable, assertions immutable).
"""

from __future__ import annotations

import pytest

from capybase.transplant import (
    ProtectedRegion,
    TestTransplantPlan,
    TransplantEdit,
    protected_regions,
    render_transplant,
    verify_transplant,
)

SOURCE = '''import json

from oldapi import parse


def test_parse_basic():
    payload = load("case.json")
    result = parse(payload)
    assert result == 10
    assert isinstance(result, int)
'''

MULTI = '''def test_parse_long():
    assert parse_long(
        "input.txt",
    ) == {
        "mode": "strict",
    }
'''

RUST = '''#[test]
fn parses_basic() {
    let result = parse(payload);
    assert_eq!(result, 10);
    debug_assert!(result > 5);
}
'''

CXX = '''#include <gtest/gtest.h>

TEST(ParseTest, Basic) {
    auto result = parse(payload);
    EXPECT_EQ(result, 10);
    ASSERT_TRUE(result > 0);
}
'''


def _plan(dest, src, edits, **kw):
    return TestTransplantPlan(destination=dest, source_path=src,
                              edits=tuple(edits), **kw)


def test_canonical_infrastructure_carry():
    """The registration's own example: foo(x) -> foo(x,
    default_options) in setup is adaptation — the assertions ride
    VERBATIM."""
    plan = _plan("tests/test_parse_basic.py",
                 "tests/test_parse_basic.py", [
        TransplantEdit(line=3, new_text="from newapi import parse",
                       reason="the renamed API"),
        TransplantEdit(line=7, new_text='    payload = load("case.json", strict=False)'),
        TransplantEdit(line=8, new_text="    result = parse(payload, default_options=True)",
                       reason="the target signature"),
    ], origin="replay_changed")
    assert verify_transplant(plan, SOURCE) == []
    out = render_transplant(plan, SOURCE)
    # the line-identity contract: replacement-only, same count
    assert out.count("\n") == SOURCE.count("\n")
    assert "from newapi import parse" in out
    assert "parse(payload, default_options=True)" in out
    # the immutable obligations, byte for byte
    assert "    assert result == 10\n" in out
    assert "    assert isinstance(result, int)\n" in out


def test_assertion_change_declines():
    """The other half of the registration's example: assert result
    == 10 -> 11 is the behavior the test exists to pin, laundered.
    The decline names the protected span and quotes the line."""
    plan = _plan("tests/test_parse_basic.py",
                 "tests/test_parse_basic.py", [
        TransplantEdit(line=9, new_text="    assert result == 11"),
    ])
    reasons = verify_transplant(plan, SOURCE)
    assert len(reasons) == 1
    assert "protected assertion region" in reasons[0]
    assert "assert result == 10" in reasons[0]
    # a declined plan never renders
    with pytest.raises(ValueError, match="declines"):
        render_transplant(plan, SOURCE)


def test_continuation_lines_decline():
    """A multi-line assertion is ONE logical line — editing its
    continuation (the input literal, the expected dict) is editing
    the assertion."""
    regions = protected_regions(MULTI, language="python")
    assert [(r.start, r.end) for r in regions] == [(2, 6)]
    plan = _plan("tests/test_parse_long.py",
                 "tests/test_parse_long.py", [
        TransplantEdit(line=3, new_text='        "other.txt",'),
    ])
    reasons = verify_transplant(plan, MULTI)
    assert len(reasons) == 1
    assert "protected assertion region (lines 2-6)" in reasons[0]


def test_string_state_not_fooled():
    """The scanner's string state, both directions: an ``assert``
    TEXT inside a docstring is not a live assertion (editable
    infrastructure), and a triple-quoted ARGUMENT opened on an
    assert line protects through the string."""
    doctext = '''def helper():
    """Setup notes.

    The old behavior: assert result == 9 (documented, not live).
    """
    return {"k": 1}
'''
    assert protected_regions(doctext, language="python") == []
    plan = _plan("tests/test_helper.py", "tests/test_helper.py", [
        TransplantEdit(line=4,
                       new_text="    The old behavior is documented elsewhere."),
    ])
    assert verify_transplant(plan, doctext) == []

    assert_doc = '''def test_docs():
    assert parse("""input
more
""") == 42
'''
    regions = protected_regions(assert_doc, language="python")
    assert [(r.start, r.end) for r in regions] == [(2, 4)]
    plan = _plan("tests/test_docs.py", "tests/test_docs.py", [
        TransplantEdit(line=3, new_text="changed"),
    ])
    assert any("protected assertion region" in r
               for r in verify_transplant(plan, assert_doc))


def test_polarity_inversion():
    """P72 class 5 inverted at the path level: repairs may never
    touch test files, transplants may ONLY touch test files — and
    the forbidden/generated guard still applies."""
    plan = _plan("src/lib.py", "tests/test_parse_basic.py", [
        TransplantEdit(line=3, new_text="from newapi import parse"),
    ])
    reasons = verify_transplant(plan, SOURCE)
    assert any("not a test path" in r and "polarity" in r
               for r in reasons)

    plan = _plan("build/test_parse_basic.py",
                 "tests/test_parse_basic.py", [
        TransplantEdit(line=3, new_text="from newapi import parse"),
    ])
    assert any("forbidden/generated" in r
               for r in verify_transplant(plan, SOURCE))


def test_introduction_declines():
    """The allowlist is INFRASTRUCTURE: an editable line may not
    BECOME an assertion — inline smuggles included (the statement
    splitter sees through ';' and ':')."""
    for smuggle in ("    assert x == 5",
                    "    x = 1; assert x == 1",
                    "    if cfg: assert y == 2",
                    "    with pytest.raises(ValueError):",
                    "    @pytest.mark.parametrize(\"x\", [1])"):
        plan = _plan("tests/test_parse_basic.py",
                     "tests/test_parse_basic.py", [
            TransplantEdit(line=7, new_text=smuggle),
        ])
        assert any("introduces assertion syntax" in r
                   for r in verify_transplant(plan, SOURCE)), smuggle
    # benign adaptation of the same line stays fine
    plan = _plan("tests/test_parse_basic.py",
                 "tests/test_parse_basic.py", [
        TransplantEdit(line=7, new_text="    payload = load(payload, 2)"),
    ])
    assert verify_transplant(plan, SOURCE) == []


def test_suppression_introduction_declines():
    """A suppression the plan INTRODUCES declines — a vacuously
    passing transplant is diagnostic manipulation exactly when a
    vacuously passing repair is (P72's tokens, plus the
    transplant-shaped ones)."""
    cases = [
        ("tests/test_parse_basic.py", 1, "import json  # noqa", "noqa"),
        ("tests/test_parse_basic.py", 7, '    pytest.skip("flaky")',
         "pytest.skip"),
        ("tests/test_parse.rs", 1, "#[ignore]",
         "#[ignore]"),
    ]
    for dest, line, new_text, tok in cases:
        src = RUST if dest.endswith(".rs") else SOURCE
        plan = _plan(dest, dest, [TransplantEdit(line=line,
                                                 new_text=new_text)])
        assert any(f"adds suppression" in r and tok in r
                   for r in verify_transplant(plan, src)), (dest, tok)


def test_early_exit_introduction_declines():
    """An INTRODUCED silent exit makes every assertion downstream
    pass vacuously; a return the source already had is the
    branch's own shape, not the adapter's."""
    early = '''def maybe_skip():
    if not SUPPORTED:
        return None
    return 1


def test_thing():
    result = compute(2)
    assert result == 4
'''
    for new_text in ("    return", "    raise SystemExit(1)",
                     "    exit(1)"):
        plan = _plan("tests/test_early.py", "tests/test_early.py", [
            TransplantEdit(line=8, new_text=new_text),
        ])
        assert any("early exit" in r
                   for r in verify_transplant(plan, early)), new_text
    # editing a line the source already returns through: no reason
    plan = _plan("tests/test_early.py", "tests/test_early.py", [
        TransplantEdit(line=4, new_text="    return 2"),
    ])
    assert verify_transplant(plan, early) == []


def test_guard_forms_protected():
    """The review's headline find: ``with self.assertRaises(...)``—
    the unittest exception-expectation guard — and ``self.fail(...)``
    ARE assertions; a prefix-stripped statement is checked against
    EVERY shape (not just pytest.raises), spacing-tolerant, and the
    custom-helper lookalikes stay editable infrastructure."""
    guards = '''class T(unittest.TestCase):
    def test_no_path(self):
        with self.assertRaises(ValueError):
            parse("bad")
        self.fail("should have raised")

    def assertion_helper(self):
        return 1

    def failure_mode(self):
        return 2
'''
    regions = protected_regions(guards, language="python")
    assert [(r.start, r.end) for r in regions] == [(3, 3), (5, 5)]
    # broadening the exception tuple is laundering the expectation
    plan = _plan("tests/test_guards.py", "tests/test_guards.py", [
        TransplantEdit(line=3,
                       new_text="    with self.assertRaises((ValueError, TypeError)):"),
    ])
    assert any("protected assertion region" in r
               for r in verify_transplant(plan, guards))
    # the with-guard forms decline as INTRODUCTIONS too
    body = "def t():\n    x = 1\n"
    for new_text in ("    with self.assertRaises(ValueError):",
                     "    pytest.fail('no path')",
                     "    with  pytest.raises(ValueError):"):
        plan = _plan("tests/test_i.py", "tests/test_i.py", [
            TransplantEdit(line=2, new_text=new_text),
        ])
        assert any("introduces assertion syntax" in r
                   for r in verify_transplant(plan, body)), new_text

    # a full-line comment INSIDE brackets stays part of the
    # assertion's span (the depth>0 complement of the anti-merge
    # rule — splitting there would unprotect the continuation)
    spans = '''assert parse(
    # the input
    "x",
) == 1
'''
    assert [(r.start, r.end)
            for r in protected_regions(spans, language="python")] == [(1, 4)]

    # rust's #[should_panic] is the raises-guard analogue
    rust = '#[test]\n#[should_panic = "empty"]\nfn t() {\n    parse("");\n}\n'
    assert [(r.start, r.end)
            for r in protected_regions(rust, language="rust")] == [(2, 2)]
    plan = _plan("tests/t.rs", "tests/t.rs", [
        TransplantEdit(line=2, new_text='#[should_panic = "other"]'),
    ])
    assert any("protected assertion region" in r
               for r in verify_transplant(plan, rust))


def test_scanner_merge_holes_closed():
    """The three live-caught merge holes: a blank line, a full-line
    comment (even one with an unbalanced bracket), and a multi-line
    block comment must NOT swallow the assertion that follows into
    a non-assert logical line."""
    blank = "TEST(A, B) {\n\n    EXPECT_EQ(x, 1);\n}\n"
    assert [(r.start, r.end)
            for r in protected_regions(blank, language="c")] == [(3, 3)]
    comment = "// see foo(bar\nEXPECT_EQ(x, 1);\n"
    assert [(r.start, r.end)
            for r in protected_regions(comment, language="c")] == [(2, 2)]
    blockc = "/* header comment\n   spans lines */\nEXPECT_EQ(x, 1);\n"
    assert [(r.start, r.end)
            for r in protected_regions(blockc, language="c")] == [(3, 3)]
    # the braced-body finding: a whole rust/c function is NOT one
    # logical line — each assertion stands on its own
    assert [(r.start, r.end)
            for r in protected_regions(RUST, language="rust")] \
        == [(4, 4), (5, 5)]
    assert [(r.start, r.end)
            for r in protected_regions(CXX, language="c")] == [(5, 5), (6, 6)]
    # the python comment shapes: a full-line comment (even with a
    # trailing backslash) ends its span, and a backslash inside a
    # trailing comment is inert — the assertion after each is its
    # own protected region either way
    for before in ("# note with a backslash \\\n",
                   "x = 1  # comment with backslash \\\n"):
        text = before + "assert x == 1\n"
        assert [(r.start, r.end)
                for r in protected_regions(text, language="python")] \
            == [(2, 2)], before
    # and the v1 boundary, pinned honestly: a match-arm assert
    # (mid-line after '=>') is NOT line-start shaped — unprotected
    match = "match x {\n    1 => assert_eq!(a, 1),\n    _ => assert!(b),\n}\n"
    assert protected_regions(match, language="rust") == []


def test_rust_and_c_decls():
    """The language table end to end: editing a protected rust
    macro or gtest macro declines; editing the infrastructure
    around it (the fn name, the TEST registration) does not."""
    plan = _plan("tests/parse_basic.rs", "tests/parse_basic.rs", [
        TransplantEdit(line=4, new_text="    assert_eq!(result, 11);"),
    ])
    reasons = verify_transplant(plan, RUST)
    assert any("protected assertion region" in r
               and "assert_eq!(result, 10);" in r for r in reasons)

    plan = _plan("tests/parse_basic.rs", "tests/parse_basic.rs", [
        TransplantEdit(line=2, new_text="fn parses_basic_new() {"),
    ])
    assert verify_transplant(plan, RUST) == []

    plan = _plan("tests/parse_test.cpp", "tests/parse_test.cpp", [
        TransplantEdit(line=5, new_text="    EXPECT_EQ(result, 11);"),
    ])
    assert any("protected assertion region" in r
               for r in verify_transplant(plan, CXX))

    plan = _plan("tests/parse_test.cpp", "tests/parse_test.cpp", [
        TransplantEdit(line=3, new_text="TEST(ParseTestV2, Basic) {"),
    ])
    assert verify_transplant(plan, CXX) == []


def test_structural_set():
    """The structural declines, each naming its edit: out of
    range, duplicate line, no-op, CRLF source, a lone surrogate
    (JSON can carry it; the write cannot), an unsupported suffix
    (fail-closed — unparsable means unprotectable), and a
    cross-language destination."""
    p = _plan("tests/t.py", "tests/t.py", [
        TransplantEdit(line=99, new_text="x = 1"),
    ])
    assert any("out of range" in r for r in verify_transplant(p, SOURCE))

    p = _plan("tests/t.py", "tests/t.py", [
        TransplantEdit(line=2, new_text="import a\nimport b"),
    ])
    assert any("ONE line" in r for r in verify_transplant(p, SOURCE))

    p = _plan("tests/t.py", "tests/t.py", [
        TransplantEdit(line=3, new_text="from newapi import parse"),
        TransplantEdit(line=3, new_text="from other import parse"),
    ])
    assert any("duplicate" in r for r in verify_transplant(p, SOURCE))

    p = _plan("tests/t.py", "tests/t.py", [
        TransplantEdit(line=3, new_text="from oldapi import parse"),
    ])
    assert any("no-op" in r for r in verify_transplant(p, SOURCE))

    assert any("CR" in r for r in verify_transplant(
        _plan("tests/t.py", "tests/t.py", []),
        SOURCE.replace("\n", "\r\n")))

    p = _plan("tests/t.py", "tests/t.py", [
        TransplantEdit(line=1, new_text="x = '\ud800'"),
    ])
    assert any("UTF-8" in r for r in verify_transplant(p, SOURCE))

    p = _plan("docs/notes.txt", "docs/notes.txt", [])
    assert verify_transplant(p, "notes\n") == [
        "source docs/notes.txt: unsupported suffix for transplantation "
        "(v1: .py / .rs / .c-family — a language the guard cannot "
        "parse is a language it cannot protect)"]

    p = _plan("tests/t.rs", "tests/t.py", [])
    assert any("cross-language" in r
               for r in verify_transplant(p, SOURCE))


def test_unsupported_language_fails_closed():
    """protected_regions itself raises on an unsupported language —
    a silent [] would silently unprotect everything."""
    with pytest.raises(ValueError, match="unsupported language"):
        protected_regions("assert x\n", language="go")


def test_plan_roundtrip():
    """The plan is DATA (the P73 store pattern): to_dict/from_dict
    carry every field; rendering is deterministic."""
    plan = _plan("tests/test_parse_basic.py",
                 "tests/test_parse_basic.py", [
        TransplantEdit(line=3, new_text="from newapi import parse",
                       reason="the renamed API"),
    ], origin="replay_changed", note="the O17 shape")
    d = plan.to_dict()
    assert TestTransplantPlan.from_dict(d) == plan
    out1 = render_transplant(plan, SOURCE)
    assert render_transplant(plan, SOURCE) == out1
    # a garbled store entry is REJECTED, not silently re-aimed
    # (int() alone truncates 2.7 and coerces JSON true to line 1)
    for bad in (2.7, True, "3", None):
        d = {"destination": "tests/t.py", "source_path": "tests/t.py",
             "edits": [{"line": bad, "new_text": "x = 1"}]}
        with pytest.raises(ValueError, match="must be an integer"):
            TestTransplantPlan.from_dict(d)
    # a pure move (zero edits) is a legal plan: carry verbatim
    move = _plan("tests/moved/test_parse_basic.py",
                 "tests/test_parse_basic.py", [])
    assert verify_transplant(move, SOURCE) == []
    assert render_transplant(move, SOURCE) == SOURCE


def test_rr14_10_debug_assert_family_protected():
    """RR14-10 (fails pre-fix): the rust assertion list omitted
    debug_assert_eq! and debug_assert_ne! — _word_start's prefix
    check cannot stretch debug_assert! over them (the next char is
    `_`, not `!`), so those assertion lines were UNPROTECTED and an
    adaptation plan could alter or delete them past verify_plan —
    against the module's own docstring, which names debug_assert*."""
    from capybase.transplant import _is_assertion_statement as A
    assert A("debug_assert_eq!(result.status, 200);", "rust")
    assert A("debug_assert_ne!(token.len(), 0);", "rust")
    # controls: the already-protected family; a non-assertion stays out
    for s in ("assert!(x);", "assert_eq!(a, b);", "assert_ne!(a, b);",
              "debug_assert!(cond);", "#[should_panic]"):
        assert A(s, "rust"), s
    assert not A("let x = 1;", "rust")


def test_rr14_24_namespace_paths_are_not_early_exits():
    """RR14-24 (fails pre-fix): _statements split on EVERY colon — a
    Rust/C++ :: path tail became a bare fragment (Mode::quit ->
    'quit'), and the early-exit prefix test rejected the whole
    transplant plan as vacuous-pass risk for a mere namespace
    segment. The split is ::-aware now (lookbehind/lookahead)."""
    from capybase.transplant import _statements, _introduces_early_exit
    assert _statements("let m = Mode::quit;") == ["let m = Mode::quit"]
    assert not _introduces_early_exit("let m = Mode::quit;")
    assert not _introduces_early_exit("auto s = Service::Exit;")
    assert not _introduces_early_exit(
        "let c = Client::new(O { t: Duration::from_secs(5) });")
    # controls: REAL early exits still flag (statement-initial)
    assert _introduces_early_exit("x = 1; quit()")
    assert _introduces_early_exit("do_thing(); return")


def test_rr14_25_brace_macro_bodies_are_protected():
    """RR14-25 (fails pre-fix): the rust terminator model ends a
    logical line at `{` (the law that keeps function bodies from
    swallowing what follows) — but a brace MACRO's body BELONGS to
    the assertion: assert_eq! { ... }; protected only its first
    line, leaving the comparison and closer fully unprotected (probe
    pre-fix: one region, start=end=2). An assertion span whose net
    brace depth is positive extends through the closing line."""
    from capybase.transplant import protected_regions
    test = ("fn t() {\n"
            "    assert_eq! {\n"
            "        result.status,\n"
            "        Status::Ok\n"
            "    };\n"
            "    let x = 1;\n"
            "}\n")
    regs = protected_regions(test, language="rust")
    assert len(regs) == 1
    assert (regs[0].start, regs[0].end) == (2, 5)
    assert "result.status" in regs[0].text and "Status::Ok" in regs[0].text
    # controls: paren-multiline and single-line asserts unchanged;
    # the non-assert statements stay unprotected
    test2 = "fn t() {\n    assert_eq!(a,\n        b);\n    let y = 2;\n}\n"
    regs2 = protected_regions(test2, language="rust")
    assert [(r.start, r.end) for r in regs2] == [(2, 3)]
    test3 = "def t():\n    assert x == 1\n"
    assert [(r.start, r.end) for r in
            protected_regions(test3, language="python")] == [(2, 2)]


def test_rr15_33_lifetimes_and_labels_do_not_swallow_terminators():
    """RR15-33: a Rust lifetime ('static, 'a) or loop label ('scan:) is
    an identifier prefix, not a string opener. Scanned as an unclosed
    quote, the line's ';'/'}' was consumed and the FOLLOWING assertion
    merged into a non-assertion span — silently dropped from
    protection (probe pre-fix: regions == [] for both victims)."""
    from capybase.transplant import protected_regions

    # victim 1: a single 'static — the ';' of the let is swallowed
    static_src = ("fn f() {\n"
                  "    let s: &'static str = g();\n"
                  "    assert!(!s.is_empty());\n"
                  "}\n")
    regs = protected_regions(static_src, language="rust")
    assert [(r.start, r.end) for r in regs] == [(3, 3)]
    assert "assert!" in regs[0].text

    # victim 2: a loop label — the '{' of the loop is swallowed
    label_src = ("fn f() {\n"
                 "    'scan: loop {\n"
                 "        assert!(true);\n"
                 "        break 'scan;\n"
                 "    }\n"
                 "}\n")
    regs = protected_regions(label_src, language="rust")
    assert [(r.start, r.end) for r in regs] == [(3, 3)]

    # victim 3: an impl with ONE lifetime param merges its fn header
    impl_src = ("impl Runner<'a> {\n"
                "    fn t(&self) {\n"
                "        assert_eq!(self.x, 1);\n"
                "    }\n"
                "}\n")
    regs = protected_regions(impl_src, language="rust")
    assert [(r.start, r.end) for r in regs] == [(3, 3)]


def test_rr15_33_char_literals_still_quote_scanned():
    """Controls: a CHAR literal ('x', '\\n', '_') carries its closing
    quote one char ahead — it MUST keep riding the quote scanner, and
    assertions containing char literals stay protected."""
    from capybase.transplant import protected_regions

    src = ("fn f() {\n"
           "    let c = 'x';\n"
           "    assert_eq!(c, 'x');\n"
           "}\n")
    regs = protected_regions(src, language="rust")
    assert [(r.start, r.end) for r in regs] == [(3, 3)]
    assert regs[0].text.strip() == "assert_eq!(c, 'x');"

    # escaped char literal: '\\n' — backslash is not an identifier
    # start, so it falls through to the quote scanner
    src2 = "fn f() {\n    let n = '\\n';\n    assert!(n != ' ');\n}\n"
    regs2 = protected_regions(src2, language="rust")
    assert [(r.start, r.end) for r in regs2] == [(3, 3)]


def test_rr15_33_two_lifetimes_and_python_unchanged():
    """The report's own attempt-2 shape (TWO lifetimes on one line)
    never reproduced — the second lifetime's quote closes the first's
    string, so the brace survived pre-fix too; frozen as a control so
    the guard never regresses it. Python quotes are untouched by the
    rust-gated branch."""
    from capybase.transplant import protected_regions

    two_lt = ("impl<'a> TestRunner<'a> {\n"
              "    assert!(runner.is_ready());\n"
              "}\n")
    assert [(r.start, r.end) for r in
            protected_regions(two_lt, language="rust")] == [(2, 2)]

    fn_lt = ("fn parse<'a>(s: &'a str) {\n"
             "    assert!(!s.is_empty());\n"
             "}\n")
    assert [(r.start, r.end) for r in
            protected_regions(fn_lt, language="rust")] == [(2, 2)]

    py = "def t():\n    s = 'unterminated\n    assert x == 1\n"
    # python: the quote rule is unchanged (span merge is the OLD law
    # for python unterminated strings — only rust got the guard).
    # RR43-48 (RF-887): the honest pin — each line rescans, the assert
    # at line 3 stays its OWN region (the terminator is NOT swallowed)
    assert [(r.start, r.end) for r in
            protected_regions(py, language="python")] == [(3, 3)]


def test_rr16_34_string_braces_do_not_swallow_the_function():
    """RR16-34: _brace_macro_end extended any assertion span with
    positive net brace depth — a PAREN assert carrying an unmatched
    '{' inside a string (assert!(msg.contains("payload: {"));) had
    depth 1, and the walk "closed" it at the enclosing FUNCTION's
    brace: the entire test body became one immutable assertion region
    and every infrastructure edit below declined (probe pre-fix: one
    region spanning lines 2-6, swallowing TestClient::new() and
    connect()). Extension is now EARNED — only a genuine
    brace-macro invocation (assert/debug_assert (+_eq/_ne) '! {') on
    the span's first line extends — and the walk counts MASKED text,
    so braces inside a real macro body's strings cannot mislead it."""
    from capybase.transplant import protected_regions
    # the victim: paren assert + string brace — protection is the
    # assertion line ALONE (pre-fix: 2-6)
    victim = ("fn test_x() {\n"
              '    assert!(msg.contains("payload: {"));\n'
              "    let mut client = TestClient::new();\n"
              "    client.connect();\n"
              "    assert_eq!(client.ready(), true);\n"
              "}\n")
    assert [(r.start, r.end) for r in
            protected_regions(victim, language="rust")] == [(2, 2), (5, 5)]
    # the C leg: ASSERT_ with a string brace never extends either
    c_victim = ('void t(void) {\n'
                '    ASSERT_STREQ(msg, "payload: {");\n'
                '    client_t *c = client_new();\n'
                '}\n')
    assert [(r.start, r.end) for r in
            protected_regions(c_victim, language="c")] == [(2, 2)]
    # the real brace macro still extends through its body, string
    # braces inside the body notwithstanding (masked counting)
    brace = ("fn test_y() {\n"
             "    assert! {\n"
             '        msg.contains("{")\n'
             "    };\n"
             "    let z = 1;\n"
             "}\n")
    regs = protected_regions(brace, language="rust")
    assert [(r.start, r.end) for r in regs] == [(2, 4)]
    assert 'msg.contains("{")' in regs[0].text


def test_rr16_57_gtest_family_protected_through_the_cpp_routing():
    """RR16-57 DISPOSITIONED NOT-REPRODUCIBLE (stale quote): the
    report quotes 'if language in (c, cpp): _word_start(...,
    EXPECT_)' — which cannot match EXPECT_TRUE (the word-boundary
    enforcer rejects the alphanumeric suffix). The LIVE code has no
    such shape: the C-family branch (language == 'c' — the one
    C/C++ slot; _language_for routes .cpp/.cc/.cxx/.h/.hpp to it,
    and protected_regions raises on 'cpp' fail-closed) recognizes
    the gtest family by prefix + UPPER/underscore rest, which
    EXPECT_TRUE/ASSERT_EQ satisfy by construction. The existing
    rust_and_c_decls pin freezes EXPECT_EQ/ASSERT_TRUE end-to-end;
    this freeze adds the report's exact pair through the real
    .cpp routing."""
    from capybase.transplant import (
        _is_assertion_statement, _language_for, protected_regions,
    )

    lang = _language_for("tests/test_engine.cpp")
    assert lang == "c"
    assert _is_assertion_statement(
        "EXPECT_TRUE(result.is_ok());", lang)
    assert _is_assertion_statement("ASSERT_EQ(engine.init(), 0);", lang)
    regions = protected_regions(
        "TEST(EngineTest, Init) {\n"
        "    ASSERT_EQ(engine.init(), 0);\n"
        "    EXPECT_TRUE(engine.is_active());\n"
        "}\n", language=lang)
    assert [(r.start, r.end) for r in regions] == [(2, 2), (3, 3)]


def test_rr16_33_disposition_freeze_lifetimes_do_not_swallow():
    """RR16-33 DISPOSITIONED ALREADY-FIXED (= RR15-33, b308dfb):
    the lifetime law lives in _scan_line (an 'a / 'static / label
    is an identifier prefix, not a char-literal opener). The
    report's own verification passes live: a lifetime-carrying rust
    test's assertion is a protected region."""
    regions = protected_regions(
        "fn test_buffer_slice<'a>(buf: &'a [u8]) {\n"
        "    assert_eq!(buf.len(), 4);\n"
        "}\n", language="rust")
    assert any(r.start == 2 and "assert_eq!" in r.text
               for r in regions)


def test_rr18_28_multiline_assertions_not_bisected_by_inner_comments():
    """RR18-28 (fails pre-fix): the C/Rust logical-span break had no
    bracket-depth guard, so a blank line, // comment, or block
    comment INSIDE a multi-line assertion terminated the logical
    span — the argument payload and expected values fell into a
    fresh span that starts with an argument line (not an assertion
    header) and lost protection entirely."""
    comment = """TEST(Api, Health) {
  EXPECT_EQ(
      // verify response status code
      response.status_code(),
      200
  );
}"""
    blank = """TEST(Api, Health) {
  assert_eq!(
      client.get("/health").await.status,

      StatusCode::OK
  );
}"""
    blockc = """TEST(Api, Health) {
  assert_eq!(
      /* keep
      in sync */ actual(),
      expected()
  );
}"""
    for text, lang in ((comment, "c"), (blank, "rust"),
                       (blockc, "rust")):
        regions = protected_regions(text, language=lang)
        assert [(r.start, r.end) for r in regions] == [(2, 6)], \
            (lang, [(r.start, r.end) for r in regions])
        # the expected value rides INSIDE the protected text
        assert "200" in regions[0].text or "OK" in regions[0].text \
            or "expected()" in regions[0].text


def test_rr18_28_depth0_comment_boundaries_still_terminate():
    """The anti-merge law is depth-conditional, not gone: a
    full-line comment, a block-comment close, and a preprocessor
    directive at depth 0 still each end their logical line (a
    comment before an assertion must never merge with it)."""
    for text, want in (("// note\nEXPECT_EQ(x, 1);", (2, 2)),
                       ("/* block\n */\nEXPECT_EQ(x, 1);", (3, 3)),
                       ("#include <x.h>\nEXPECT_EQ(x, 1);", (2, 2))):
        regions = protected_regions(text, language="c")
        assert [(r.start, r.end) for r in regions] == [want], text


def test_rr18_29_colons_in_literals_are_not_statement_separators():
    """RR18-29 (fails pre-fix): _statements split raw text on ; and
    single colons, so a colon inside a string literal isolated the
    literal's tail as a fragment — 'logger.info("Execution
    complete: return status ok")' produced the fragment
    'return status ok")' and _introduces_early_exit rejected the
    whole transplant plan on a logging string."""
    from capybase.transplant import _introduces_early_exit, _statements
    # false rejections — all decline now
    assert not _introduces_early_exit(
        'logger.info("Execution complete: return status ok")',
        "python")
    assert not _introduces_early_exit(
        'msg = "Status: exit requested"', "python")
    assert not _introduces_early_exit(
        'headers = {"X-Notice": "return false if cache miss", '
        '"Authorization": token}', "python")
    assert not _introduces_early_exit(
        'url = "http://host:8080/return"', "python")
    # a // comment's colon must not split either (c/rust masking)
    assert not _introduces_early_exit(
        'x = 1; // note: return later', "c")
    assert _statements('url = "http://host:8080/return"',
                       "python") == ["url ="]
    # the real smuggles still bite (masked text keeps code shape)
    assert _introduces_early_exit("x = 1; return None", "python")
    assert _introduces_early_exit("if cfg: exit(1)", "python")
    assert _introduces_early_exit("if bad: quit()", "python")
    # and an inline assertion smuggle is still visible to the
    # assertion-syntax guard (the other _statements consumer)
    assert "assert" in _statements('x = 1; assert "y"', "python")


def test_rr20_44_rust_raw_strings_do_not_counterfeit_terminators():
    """RR20-44 (fails pre-fix: the raw string's first inner quote
    closed the 'string', and the remainder ('": "ok", "count": 1}"#);)
    scanned as live code — braces corrupted depth and ';' fired the
    terminator early, misplacing assertion boundaries): r#"..."# with
    any hash count is STRING to the scanner; a plain r"..." and an
    unterminated raw line stay string to end-of-line."""
    from capybase.transplant import _scan_line

    # a raw-string assertion terminates exactly at its own ';'
    line = 'assert_eq!(output, r#"{"status": "ok", "count": 1}"#);'
    depth, in_triple, in_block, saw_term, saw_comment, _rh = \
        _scan_line(line, 0, None, False, "rust")
    assert saw_term is True      # the assertion's own terminator

    # a hash-counted closer: r##"..."## with a bare '"#' inside
    line2 = 'let s = r##"a "# b"##; let t = 1;'
    d2, t2, b2, saw2, _sc2, _rh2 = _scan_line(
        line2, 0, None, False, "rust")
    assert saw2 is True          # terminated at the SECOND ';' only

    # plain raw string (no hashes) with an escaped-looking backslash
    line3 = r'let p = r"C:\path\q"; let u = 2;'
    d3, t3, b3, saw3, _sc3, _rh3 = _scan_line(
        line3, 0, None, False, "rust")
    assert saw3 is True


def test_rr22_02_mock_assert_family_is_protected():
    """RR22-02 (fails pre-fix): the unittest.mock verification family
    is snake_case — the leading underscore after ``self.assert``
    matched neither the uppercase rule (camelCase unittest) nor the
    call paren, so ``self.assert_called_once()`` was deletable
    infrastructure: a transplant that swapped it for ``pass`` passed
    verification and laundered the regression into a vacuous pass."""
    src = (
        "def test_process(self):\n"
        "    service = Mock()\n"
        "    process(service)\n"
        "    self.assert_called_once()\n"
        "    self.assert_not_called()\n"
        "    self.assert_has_calls([call(1)])\n"
        "    self.assertion_helper()\n"
        "    return 0\n"
    )
    regions = protected_regions(src, language="python")
    spans = [(r.start, r.end) for r in regions]
    assert (4, 4) in spans  # assert_called_once
    assert (5, 5) in spans  # assert_not_called
    assert (6, 6) in spans  # assert_has_calls
    # the whole family through the shape predicate, both receivers
    from capybase.transplant import _python_assert_shape
    for stmt in (
            "self.assert_called()", "self.assert_called_once()",
            "self.assert_called_with(1)",
            "self.assert_called_once_with(1)",
            "self.assert_any_call(1)", "self.assert_has_calls([])",
            "self.assert_not_called()", "cls.assert_called_once()"):
        assert _python_assert_shape(stmt), stmt
    # controls (green both sides): the helper stays editable
    assert not _python_assert_shape("self.assertion_helper()")
    assert not _python_assert_shape("self.assert_x()")
    # the deletion of a mock assertion declines
    plan = _plan("tests/test_x.py", "tests/test_x.py", [
        TransplantEdit(line=4, new_text="    pass"),
    ])
    reasons = verify_transplant(plan, src)
    assert len(reasons) == 1
    assert "protected assertion region" in reasons[0]


def test_rr24_27_multiline_raw_strings_carry_across_lines():
    """RR24-27 (fails pre-fix): _scan_line discarded the raw-string
    state at end of line — a multi-line r#"..."# payload's interior
    ('{', ';', quotes — JSON/SQL/GraphQL test fixtures, the common
    Rust test shape) scanned as LIVE code: the interior ';' fired a
    terminator, the logical spans split mid-string (probe pre-fix:
    [(1,2),(3,3),(4,4)] for a 3-line raw-string statement), and the
    assertion after it lost its protected span. The hash count now
    carries across lines (in_raw_hashes, the 6th scanner state) —
    the interior is string until the quote+hash closer on a LATER
    line. The python model and the single-line raw law (RR20-44)
    ride unchanged."""
    from capybase.transplant import _logical_spans, _scan_line

    rust = ['let payload = r#"', '    "status": 0;', '}"#;',
            'assert_eq!(parse(payload), Ok(()));']
    assert _logical_spans(rust, "rust") == [(1, 3), (4, 4)]
    # pre-fix: [(1, 2), (3, 3), (4, 4)] — the interior ';' split it
    # multi-hash closers carry too (a bare '"#' inside stays interior)
    rust2 = ['let s = r##"a;{', 'b"#;', 'c"##;', 'assert!(true);']
    assert _logical_spans(rust2, "rust") == [(1, 3), (4, 4)]
    # the closer's hash count must MATCH: 1-hash closer inside a
    # 2-hash raw string does not close it
    r = _scan_line('b"#;', 0, None, False, "rust", 2)
    assert r[5] == 2 and r[3] is False   # still inside, no terminator
    # single-line raw law (RR20-44) unchanged
    assert _logical_spans(
        ['let t = r#"x;"#;', 'assert!(true);'], "rust") == \
        [(1, 1), (2, 2)]
    # the scanner's 6th element rides None outside raw strings
    assert _scan_line('let x = 1;', 0, None, False, "rust")[5] is None
