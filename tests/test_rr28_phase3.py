"""REVIEW-REPORT-16 / Round 28 Phase 3 — the masked-walker family
(RF-685/RF-686): six scanners that counted braces (or rewrote text)
on RAW lines now ride the canonical length-preserving mask."""


def test_rr28_06_lint_transforms_never_touch_strings_or_comments():
    """RR28-06 (fails pre-fix): and/or/not are C++ alternative tokens
    AND English words — the raw word-boundary sub rewrote the refactor
    side's string literals ("true or false" -> "true || false",
    compilation-insensitive, the behavior change ships silently) and
    comments the same way. Code occurrences still rewrite; a
    backslash-bearing replacement is a LITERAL (the RR22-04 hazard,
    latent only because the fixed table carries no backslashes)."""
    from capybase.structural_resolver import _apply_lint_transforms

    out = _apply_lint_transforms(
        'const char* s = "true or false";\n'
        'int y = a or b;\n'
        '// keep and or not\n',
        [("or", "||")])
    assert out == ('const char* s = "true or false";\n'
                   'int y = a || b;\n'
                   '// keep and or not\n'), repr(out)
    # word boundary preserved (Anderson), literal replacement
    out2 = _apply_lint_transforms(
        "int Anderson = 1; NULL x;", [("and", "&&"), ("NULL", "back\\1slash")])
    assert "&&" not in out2.split("\n")[0]
    assert "back\\1slash" in out2  # not re.error, not a group ref


def test_rr28_07_extern_item_cannot_escape_to_file_level():
    """RR28-07 (fails pre-fix): a `}`-bearing comment above an item
    inside `extern "C" {` netted _is_file_level's RAW walk to <= 0 —
    the item escaped its container to a file-level EOF destination
    (a fn freed from an extern block changes linkage). The walk now
    counts on the masked lines the sibling scan already computed."""
    from capybase.keyed_item_union import (
        _find_destination_container, _is_file_level)

    other = ('extern "C" {\n'
             '    // note: brace } kept\n'
             '    pub fn helper();\n'
             '}\n')
    lines = other.splitlines()
    assert _is_file_level(lines, 2) is False
    # through the destination scan: the extern header is not a
    # container header — the placement must DECLINE, never EOF
    assert _find_destination_container(
        "fn main() {}\n", "    pub fn helper();", other) is None
    # control: a real impl container still receives the item
    impl = "impl Foo {\n    // note: brace } kept\n    fn a();\n}\n"
    dest = _find_destination_container(
        "impl Foo {\n    fn z();\n}\n", "    fn a();", impl)
    assert dest is not None and dest[1] == "    "


def test_rr28_08_grouped_use_with_comment_yields_the_statement():
    """RR28-08 (fails pre-fix): rustfmt keeps comments INSIDE grouped
    imports — a `{`-bearing comment held the accumulation's depth at 1
    past the real `};` and the buffer never yielded (the guardrail
    silently saw nothing); a `;`-bearing comment truncated it. Depth,
    terminator, and the opener test all ride the mask now; the yielded
    text stays raw."""
    from capybase.future_obligations import _rs_use_statements

    txt = ("use crate::config::{\n"
           "    // legacy alias kept for { compat\n"
           "    Config,\n"
           "    Settings,\n"
           "};\n")
    out = list(_rs_use_statements(txt))
    assert len(out) == 1
    assert "Config" in out[0] and "Settings" in out[0]
    # a commented-out use never starts a statement
    assert list(_rs_use_statements("// use x::y;\n")) == []
    # control: the plain grouped form is unchanged
    plain = list(_rs_use_statements("use a::{B, C};\n"))
    assert plain == ["use a::{B, C};"]


def test_rr28_09_comment_bearing_group_still_dedups():
    """RR28-09 (fails pre-fix on both legs): the dedup scanner's depth
    was raw line counts — a `{`-bearing comment on the group's span
    line held depth > 0 and the span swallowed the following
    statements; even with the span fixed, the trailing comment
    unbalanced the canonical key's brace count and the group read
    non-dedupable. Both legs fixed: real duplicates below a
    comment-bearing group dedup, the comment survives."""
    from capybase.verification import _dedup_rust_use_statements

    text = ("use std::collections::{HashMap, BTreeMap}; // old { names\n"
            "use std::io::Read;\n"
            "use std::collections::{BTreeMap, HashMap};\n")
    out = _dedup_rust_use_statements(text)
    assert out == ("use std::collections::{HashMap, BTreeMap}; "
                   "// old { names\nuse std::io::Read;\n"), repr(out)
    # controls: the plain classes are unchanged
    assert _dedup_rust_use_statements("use a::B;\nuse a::B;\n") == "use a::B;\n"
    assert _dedup_rust_use_statements("use a::B;\nuse c::D;\n") is None


def test_rr28_17_comment_in_import_group_does_not_walk_to_eof():
    """RR28-17 (fails pre-fix): a comment inside a multiline import
    group kept `opens > 0` on RAW counts and walked the insertion to
    EOF; an unbalanced brace in a comment/string above held depth >= 1
    and killed every top-level anchor (fallback: top of file). The
    counts ride the mask — the member_lookup twin's RR17-40 law, the
    ONE law RR-N-53's own comment claims."""
    from capybase.families import import_insert_at

    lines = ["import os",
             "import collections.abc (",
             "    # (legacy alias",
             "    Iterator,",
             ")",
             "x = 1"]
    assert import_insert_at(lines) == 5  # after the group's closer
    # a brace-bearing comment above must not kill the anchor
    lines2 = ["# init {",
              "import os",
              "x = 1"]
    assert import_insert_at(lines2) == 2
    # control: the plain shapes are unchanged
    assert import_insert_at(["import a", "x = 1"]) == 1
    assert import_insert_at(["#!/usr/bin/env python", "# coding: utf-8",
                             "x = 1"]) == 2
    assert import_insert_at(["x = 1"]) == 0


def test_rr28_22_enclosing_container_on_canonical_mask():
    """RR28-22 (fails pre-fix on both poles): the partial _STRIP_RE
    covered double-quoted strings and SINGLE-line /* */ only — a
    multi-line block comment carrying `}` above the anchor skipped the
    true fn header and bound the outer impl; a '}' char literal
    collapsed depth to 0 and read top-level (None == None — the
    exclusive-choice drop). The canonical mask closes the class."""
    from capybase.change_accounting import _enclosing_container

    rust = ["impl Foo {",
            "    fn a() {",
            "        /* migration note",
            "           keeps } for reference */",
            "        let x = 1;",
            "    }",
            "    fn b() {",
            "        let y = 1;",
            "    }",
            "}"]
    assert _enclosing_container(rust, 4) == "fn a() {"
    assert _enclosing_container(rust, 7) == "fn b() {"

    lit = ["fn a() {",
           "    let s = '}';",
           "    let x = 1;",
           "}",
           "fn b() {",
           "    let y = 2;",
           "}"]
    assert _enclosing_container(lit, 2) == "fn a() {"
    assert _enclosing_container(lit, 5) == "fn b() {"

    # the RR18-19 double-quoted pin shape still holds (control)
    py = ["class Foo:", "    def a(self):", '        s = "}}}"',
          "        x = 1", "    def b(self):", "        y = 2"]
    assert _enclosing_container(py, 3) == "def a(self):"
    assert _enclosing_container(py, 5) == "def b(self):"
