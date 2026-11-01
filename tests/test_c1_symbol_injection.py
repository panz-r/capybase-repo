"""C1 (sprint-22): deterministic missing-symbol repair — pure helpers.

The compiler names the missing symbol; the merge sides carry its
declaration outside the conflict unit. These tests pin the parse table
(both language families), the declaration finder's conservative
inclusion rules, and the language-correct injection placement + dedup.
"""

from capybase.verification import (
    find_symbol_declaration_lines,
    inject_symbol_declaration,
    parse_missing_symbols,
    symbol_injection_point,
)

# ---------------------------------------------------------------------------
# parse_missing_symbols — the unified cross-language signature table.
# ---------------------------------------------------------------------------

def test_parse_c_shapes():
    msg = (
        "src/t.c:10:5: error: 'cliSwitchProto' undeclared (first use in this function)\n"
        "src/t.c:20:1: error: unknown type name 'BtCursor'\n"
        "src/t.c:30:9: warning: implicit declaration of function 'foo' [-Wimplicit]"
    )
    assert parse_missing_symbols(msg, "c") == [
        "cliSwitchProto", "BtCursor", "foo"]


def test_parse_gxx_shapes():
    msg = "t.cc:5:7: error: 'item' does not name a type; 'widget' was not declared"
    assert parse_missing_symbols(msg, "cpp") == ["item", "widget"]


def test_parse_rust_shapes():
    msg = (
        "error[E0425]: cannot find value `anchor` in this scope\n"
        "error[E0433]: could not compile: prefix `item` is unknown\n"
        "error[E0432]: unresolved import `crate::entity::prelude`"
    )
    assert parse_missing_symbols(msg, "rust") == ["anchor", "item", "prelude"]


def test_parse_language_gating():
    # rust patterns must not fire for C diagnostics and vice versa
    assert parse_missing_symbols("'x' undeclared", "rust") == []
    assert parse_missing_symbols("cannot find value `x`", "c") == []


def test_parse_dedup_and_limit():
    msg = "'a' undeclared ... 'a' undeclared ... 'b' was not declared"
    assert parse_missing_symbols(msg, "c") == ["a", "b"]


# ---------------------------------------------------------------------------
# find_symbol_declaration_lines — only complete, injectable lines.
# ---------------------------------------------------------------------------

def test_find_rust_use_and_mod():
    sides = (
        "use std::fmt;\n"
        "use crate::entity::prelude::*;\n"
        "mod tests;\n"
        "fn main() { let x = 1; }\n"
    )
    assert "use crate::entity::prelude::*;" in find_symbol_declaration_lines(
        "prelude", "rust", sides)
    assert "mod tests;" in find_symbol_declaration_lines("tests", "rust", sides)


def test_find_rust_excludes_definitions_and_comments():
    sides = (
        "// use crate::x::Symbol;\n"
        "fn Symbol() -> u32 { 3 }\n"
        "let Symbol = 5;\n"
    )
    assert find_symbol_declaration_lines("Symbol", "rust", sides) == []


def test_find_c_prototype_typedef_forward():
    sides = (
        "#include <stdio.h>\n"
        "int parseSwitch(int argc, char **argv);\n"
        "typedef struct RowHandle RowHandle;\n"
        "struct store;\n"
        "int main(void) { return 0; }\n"
    )
    decls = find_symbol_declaration_lines("parseSwitch", "c", sides)
    assert decls == ["int parseSwitch(int argc, char **argv);"]
    assert find_symbol_declaration_lines("RowHandle", "c", sides) == [
        "typedef struct RowHandle RowHandle;"]
    assert find_symbol_declaration_lines("store", "c", sides) == [
        "struct store;"]


def test_find_c_excludes_bodies_and_assignments():
    sides = (
        "int broken(int x) { return x; }\n"
        "int assigned = symbol_fn;\n"
    )
    assert find_symbol_declaration_lines("broken", "c", sides) == []
    assert find_symbol_declaration_lines("symbol_fn", "c", sides) == []


# ---------------------------------------------------------------------------
# inject_symbol_declaration — placement and dedup.
# ---------------------------------------------------------------------------

def test_inject_rust_after_use_block():
    buf = "use std::fmt;\n\nfn main() { let _ = item::x; }\n"
    out = inject_symbol_declaration(buf, "use crate::item;", "rust")
    assert out is not None
    assert out.splitlines()[1] == "use crate::item;"
    assert out.splitlines()[0] == "use std::fmt;"


def test_inject_c_after_includes():
    buf = "#include <stdio.h>\n#include \"local.h\"\n\nint main(void) { return f(); }\n"
    out = inject_symbol_declaration(buf, "int f(void);", "c")
    assert out is not None
    lines = out.splitlines()
    assert lines.index("int f(void);") == 2  # right after the last #include


def test_inject_dedups_existing():
    buf = "use std::fmt;\nuse crate::item;\n\nfn main() {}\n"
    assert inject_symbol_declaration(
        buf, "use crate::item;", "rust") is None


def test_inject_preserves_trailing_newline():
    buf = "#include <stdio.h>\nint f(void);\n"
    out = inject_symbol_declaration(buf, "int g(void);", "c")
    assert out is not None and out.endswith("\n")


def test_injection_point_rust_leading_attrs():
    buf = "#![allow(dead_code)]\n\nuse std::fmt;\n\npub fn main() {}\n"
    assert symbol_injection_point(buf, "rust") == 3  # after `use std::fmt;`


def test_injection_point_fallback_top():
    assert symbol_injection_point("int f(void) { return 0; }\n", "c") == 0


# ---------------------------------------------------------------------------
# The composite behavior (what the orchestrator hook does).
# ---------------------------------------------------------------------------

def test_composite_c_missing_prototype():
    """The redis-0002 shape: merge drops a prototype; the side has it."""
    base = "#include <stdio.h>\nint f(void);\n\nint main(void) { return f(); }\n"
    merged = "#include <stdio.h>\n\nint main(void) { return f(); }\n"
    errors = "t.c:3:22: error: 'f' undeclared (first use in this function)"
    (sym,) = parse_missing_symbols(errors, "c")
    assert sym == "f"
    decls = find_symbol_declaration_lines(sym, "c", base)
    out = inject_symbol_declaration(merged, decls[0], "c")
    assert out is not None
    assert "int f(void);" in out
    assert out.index("int f(void);") < out.index("int main")


def test_composite_rust_missing_use():
    """The axum-0019 shape: merge drops a use; the side has it."""
    side = (
        "use std::fmt;\n"
        "use crate::extra::item;\n"
        "\n"
        "pub fn go() -> u32 { item::next() }\n"
    )
    merged = "use std::fmt;\n\npub fn go() -> u32 { item::next() }\n"
    errors = "error: prefix `item` is unknown"
    (sym,) = parse_missing_symbols(errors, "rust")
    assert sym == "item"
    decls = find_symbol_declaration_lines(sym, "rust", side)
    assert decls == ["use crate::extra::item;"]
    out = inject_symbol_declaration(merged, decls[0], "rust")
    assert out is not None
    assert "use crate::extra::item;" in out.splitlines()


def test_missing_symbols_rust_not_found_rides_the_shared_source():
    """S30-118b: THE DRIFT GUARD — every not-found shape the ONE
    shared source (RUST_NOT_FOUND_SYM) matches, this table also
    matches with the SAME symbol (the table legitimately adds the
    macro alternative — C1 can act on macros via use lines). The
    compound constructor form and both quote eras included: the
    old entry was backtick-only and missed the compound entirely
    (C1 silent on every constructor miss)."""
    from capybase.verification import (
        RUST_NOT_FOUND_SYM, parse_missing_symbols)
    corpus = [
        "cannot find type `Cfg` in this scope",
        "cannot find value `V` in this scope",
        "cannot find function, tuple struct or tuple variant "
        "`UInt64` in this scope",
        "error[E0412]: cannot find type 'Old' in this scope",
        "cannot find value \u2018curly\u2019 in this scope",
    ]
    for msg in corpus:
        m = RUST_NOT_FOUND_SYM.search(msg)
        assert m, msg
        assert parse_missing_symbols(msg, "rust") == [m.group(1)], msg
    # this consumer's own vocabulary: the macro alternative
    assert parse_missing_symbols(
        "cannot find macro `cfg_not_io` in this scope", "rust") == [
        "cfg_not_io"]
    # the language gate unchanged (a rust shape never parses as C)
    assert parse_missing_symbols(
        "cannot find value `x` in this scope", "c") == []


def test_rr21_57_semicolon_law_is_the_rust_c_contract():
    """RR21-57 DISPOSITIONED UNREACHABLE (freeze pin, green both
    sides): the semicolon guard is the consistency law between
    inject_symbol_declaration and every live caller's DISCOVERY —
    find_symbol_declaration_lines (rust use/mod, C prototypes,
    typedefs, forward decls — all ';'-terminated, its docstring's
    'v1 scope') and the orchestrator's inline scans require ';' before
    a line is ever offered. Python import repair never flows through
    this helper: cluster_repair M3 carries its own python branch (the
    COMPLETE import line doctrine) splicing via import_insert_at
    directly. The report's victim call — inject_symbol_declaration(
    ..., 'from dataclasses import dataclass', 'python') — exists in no
    caller. The blueprint was REJECTED: gating on an explicit
    semicolon-language allowlist makes language=None (a live fallback
    at the orchestrator call sites) accept ANY non-empty line, trading
    a dead guard for a weakened one."""
    # the rust/C contract holds (controls, green both sides)
    buf = "#include <stdio.h>\n\nint main(void) { return f(); }\n"
    out = inject_symbol_declaration(buf, "int f(void);", "c")
    assert out is not None and "int f(void);" in out
    # a semicolon-less line is not this helper's currency — for ANY
    # language, including the report's python shape (frozen behavior)
    assert inject_symbol_declaration(
        buf, "from dataclasses import dataclass", "python") is None
    assert inject_symbol_declaration(buf, "import json", "python") is None
    assert inject_symbol_declaration(buf, 'require "json"', "ruby") is None
    # python import repair's real path: cluster_repair M3's own branch
    # (smoke — the complete-import-line doctrine, not this helper)
    from capybase.families import import_insert_at
    lines = "import os\n\nx = json.dumps({})\n".splitlines()
    assert import_insert_at(lines) == 1
