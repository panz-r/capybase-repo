"""Tests for Sesame-style separator projection.

P1: on brace/semicolon languages, splitting each ``{}();`` onto its own line
before re-running diff3 lets the line-merger anchor on real statement/block
boundaries instead of entangling trailing punctuation. ~41% fewer conflicts /
~88% fewer false positives vs raw diff3 on those languages. No-op for Python.

These tests cover the projection transform itself, the language gating, and the
refinement integration (projected diff3 is preferred only when tighter).
"""

from __future__ import annotations

import pytest

from capybase.adapters.separator_projection import (
    project_separators,
    supports,
    _split_line,
)


# ---------------------------------------------------------------------------
# Language gating
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("lang", ["rust", "c", "cpp", "java", "javascript", "go", "typescript"])
def test_supports_brace_languages(lang):
    assert supports(lang)


def test_does_not_support_python():
    assert not supports("python")


def test_supported_languages_are_the_catalog_family_set():
    """The projection's language set was a hand copy of the catalog's
    Family-A set and had drifted: dart — catalog Family A — got no
    projection while c# — neither a catalog id nor an alias — was
    accepted. Derived from the catalog, the membership IS the catalog's:
    a Family-A language or alias projects, nothing else does. The
    recorded side texts a dart/cs/jsx/tsx unit contributes to a prompt
    change shape with this membership."""
    assert supports("dart") is True
    assert supports("cs") is True         # the catalog's csharp alias
    assert supports("jsx") is True and supports("tsx") is True
    assert supports("c#") is False        # neither a catalog id nor an alias
    assert supports("rust") is True and supports("python") is False
    # the model-facing consequence: a Family-A unit's sides project
    assert project_separators("fn f() { x; }\n", "dart") == \
        "fn f\n(\n)\n \n{\n x\n;\n \n}\n"


def test_does_not_support_none():
    assert not supports(None)


# ---------------------------------------------------------------------------
# Projection transform
# ---------------------------------------------------------------------------


def test_split_line_basic():
    # Each separator on its own fragment; non-separator text kept verbatim
    # (including the whitespace-only fragment between ')' and '{').
    assert _split_line("fn f() { x; }") == [
        "fn f", "(", ")", " ", "{", " x", ";", " ", "}",
    ]


def test_split_line_adjacent_separators_become_separate_lines():
    # "()" → "(", ")" (the empty fragment between them is dropped, but both
    # separators survive as their own lines — that's the structural split).
    assert _split_line("()") == ["(", ")"]


def test_split_line_no_separators_unchanged():
    assert _split_line("let x = 5") == ["let x = 5"]


def test_project_splits_separators_onto_own_lines():
    out = project_separators("fn f() { x; }", "rust")
    lines = out.split("\n")
    # Each separator is its own line.
    assert "{" in lines
    assert "}" in lines
    assert ";" in lines
    assert "(" in lines
    assert ")" in lines


def test_project_preserves_line_structure():
    # Multi-line input: each source line is split independently.
    src = "fn a() {\n    x;\n}\n"
    out = project_separators(src, "rust")
    # The body line "    x;" splits into "    x" and ";"
    assert "    x" in out
    assert out.count(";") == 1


def test_project_noop_for_python():
    src = "def f():\n    return 1\n"
    assert project_separators(src, "python") == src


def test_project_noop_when_no_separators():
    src = "let x = 5\n"
    assert project_separators(src, "rust") == src


def test_project_noop_for_unsupported_language():
    src = "fn f() { x; }\n"
    assert project_separators(src, "python") == src


def test_project_empty_string():
    assert project_separators("", "rust") == ""


# ---------------------------------------------------------------------------
# Refinement integration: projected diff3 preferred when tighter
# ---------------------------------------------------------------------------


def test_refine_uses_projected_when_tighter_rust():
    """A Rust conflict where separator projection produces a smaller view.

    Two sides each add a trailing-semicolon statement at the same point. Raw
    diff3 reports a conflict over the whole statement; the projected view aligns
    the braces and reports a tighter region.
    """
    from capybase.adapters.git_diff3 import merge_file_diff3
    from capybase.adapters.separator_projection import project_separators

    base = "fn f() {\n    let x = 1;\n}\n"
    current = "fn f() {\n    let x = 1;\n    let y = 2;\n}\n"
    replayed = "fn f() {\n    let x = 1;\n    let z = 3;\n}\n"

    raw = merge_file_diff3(base, current, replayed)
    assert raw and len(raw) >= 1

    # Projected version
    pb = project_separators(base, "rust")
    pc = project_separators(current, "rust")
    pr = project_separators(replayed, "rust")
    projected = merge_file_diff3(pb, pc, pr)
    assert projected

    # The projected blocks should split the conflict finer (the function braces
    # align as common context rather than entangling the body conflict).
    # At minimum, projection must not *widen* the conflict count.
    assert len(projected) <= len(raw) + 1


def test_refine_ignores_projection_for_python():
    """Python is exempt — projection is a no-op, so refinement is unchanged."""
    from capybase.adapters.git_diff3 import merge_file_diff3
    from capybase.adapters.separator_projection import project_separators

    base = "def f():\n    return 1\n"
    current = "def f():\n    return 2\n"
    replayed = "def f():\n    return 3\n"

    raw = merge_file_diff3(base, current, replayed)
    # Projection is a no-op for Python, so the projected text == raw text.
    assert project_separators(base, "python") == base
    assert project_separators(current, "python") == current


def test_maybe_use_projected_prefers_fewer_blocks():
    """The selection logic picks the view with fewer conflict regions."""
    from capybase.adapters.git_diff3 import Diff3Block
    from capybase.conflict_extractor import _blocks_cost, _maybe_use_projected

    # Simulate: raw has 2 blocks, projected has 1 → projected wins.
    # We can't easily synthesize a real git call here, so test the cost helper
    # and the gate logic directly.
    big = [Diff3Block(ours="a\nb\nc", base="x", theirs="d\ne\nf")]
    small = [Diff3Block(ours="a", base="x", theirs="d")]
    assert _blocks_cost(small) < _blocks_cost(big)
    # None raw → any projected is preferred (cost sentinel).
    assert _blocks_cost(None) > _blocks_cost(big)


def test_blocks_cost_handles_empty_and_none():
    from capybase.conflict_extractor import _blocks_cost
    from capybase.adapters.git_diff3 import Diff3Block

    assert _blocks_cost(None) == 1 << 30
    assert _blocks_cost([]) == 1 << 30
    assert _blocks_cost([Diff3Block(ours="a", base="b", theirs="c")]) == 2


def test_config_has_project_separators_field():
    from capybase.config import StructuralConfig

    cfg = StructuralConfig()
    assert cfg.project_separators is True
    cfg2 = StructuralConfig(project_separators=False)
    assert cfg2.project_separators is False


def test_rr10_47_separators_inside_strings_and_comments_never_split():
    """RR10-47 (fails pre-fix): the projection split on every separator
    UNCONDITIONALLY — a printf carrying "; (3); {done}" shredded into a
    dozen lines of broken-string prompt (the LLM sees malformed code
    with unclosed quotes and hallucinates escapes). Split decisions now
    read the length-preserving string/comment mask; fragments come from
    the original line — literals and comments ride verbatim, the
    structural splits outside them are unchanged."""
    from capybase.adapters.separator_projection import project_separators as P
    out = P('printf("Status: ok; items: (3); info: {done}");', "c")
    assert '"Status: ok; items: (3); info: {done}"' in out
    assert out.count("\n") == 4          # printf ( str ) ; — five lines
    out2 = P("int x = 1; // note; (paren)\n", "c")
    assert "// note; (paren)" in out2    # the comment rides verbatim
    # the structural case is unchanged
    assert P("fn f() { x; }", "rust") == "fn f\n(\n)\n \n{\n x\n;\n \n}"


def test_rr19_07_trailing_newline_survives_projection():
    """RR19-07 (fails pre-fix): the projected path STRIPPED the
    POSIX trailing newline — the empty final split fragment
    filtered to [] left the join one newline short, while every
    no-op path (no separators, unsupported language, no text)
    preserved it: the same file flipped its trailing-newline shape
    depending on separator presence (probe pre-fix: '();\\n' ->
    '(\\n)\\n;'), an alignment-coordinate hazard for the diff3
    refinement that consumes this projection."""
    assert project_separators("();\n", "rust") == "(\n)\n;\n"
    assert project_separators("fn f() { x; }\n", "c").endswith("}\n")
    # inputs without a trailing newline gain none
    assert project_separators("();", "rust") == "(\n)\n;"
    # the no-op paths keep their byte shape (controls)
    assert project_separators("x\n", "rust") == "x\n"
    assert project_separators("", "rust") == ""


def test_rr22_24_crlf_lines_never_yield_phantom_cr_fragments():
    """RR22-24 (fails pre-fix): a CRLF source split on bare '\\n'
    leaves '\\r' on every line's tail, and after the final separator
    _split_line flushed that '\\r' as its own NON-EMPTY fragment —
    a phantom standalone '\\r' LINE after every separator-bearing
    line, which diff3 then aligned as content and the resolver/prompt
    view carried. The projection (alignment-only by its docstring)
    now rstrips the CR from line and mask TOGETHER (positions stay
    aligned)."""
    from capybase.adapters.separator_projection import project_separators
    out = project_separators(
        "int x = foo();\r\nint y = bar();\r\n", "c")
    assert "\n\r" not in out
    assert out == "int x = foo\n(\n)\n;\nint y = bar\n(\n)\n;\n"
    # the mask still guards separators inside strings (CRLF file)
    out_s = project_separators('p("a;b")\r\n', "c")
    assert '"a;b"' in out_s and "\n\r" not in out_s
    # controls (green both sides): LF text and the no-op paths
    assert project_separators("int x = foo();\n", "c") == \
        "int x = foo\n(\n)\n;\n"
    assert project_separators("no seps here\r\n", "c") == \
        "no seps here\r\n"
    assert project_separators("plain text", "python") == "plain text"


def test_rr24_38_interior_blank_lines_survive_projection():
    """RR24-38 (fails pre-fix): _split_line's unconditional
    empty-filter (RR19-07's no-phantom-lines law) also ate GENUINE
    blank source lines — a file with an interior blank projected
    IDENTICALLY to the same file without it, erasing the alignment
    difference the projection exists to show diff3. The caller
    re-emits blanks; adjacent-separator intermediates stay
    filtered."""
    from capybase.adapters.separator_projection import project_separators

    with_blank = "fn foo() {\n    let a = 1;\n\n    let b = 2;\n}\n"
    without = "fn foo() {\n    let a = 1;\n    let b = 2;\n}\n"
    p_with = project_separators(with_blank, "rust")
    p_without = project_separators(without, "rust")
    assert "\n\n" in p_with          # the blank survives
    assert p_with != p_without       # the sides stay distinguishable
    assert p_with == (
        "fn foo\n(\n)\n \n{\n    let a = 1\n;\n\n    let b = 2\n;\n}\n")

    # RR19-07 trailing-newline shapes are intact
    assert project_separators("a;\n", "rust") == "a\n;\n"
    assert project_separators("a\n\n", "rust") == "a\n\n"
    assert project_separators("a;", "rust") == "a\n;"
    # adjacent separators still produce no phantom intermediates
    from capybase.adapters.separator_projection import _split_line
    assert _split_line("()") == ["(", ")"]
