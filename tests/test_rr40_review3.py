"""Round 40 THIRD review-pass pins (my probes over 398b452c, cut short
by Round 41). Each pin is RED against 398b452c and green after.
"""

from __future__ import annotations

from types import SimpleNamespace as NS


def test_rr40_15_adjacent_char_literal_fields_never_swallow():
    """398b452c's quote-parity penalty counted the `"` inside a char
    literal `'"'` — two adjacent edits carrying it read as split halves
    and the swallow parse (search eating replace) won, silently. Both
    31d66e08 and 02588c5e parsed this shape correctly."""
    from capybase.adapters.parsers import parse_resolution_json
    data, _ = parse_resolution_json(
        '{"search": "if (c == \'"\') {", '
        '"replace": "if (c == \'"\') { emit("}"); }"}')
    assert data == {"search": "if (c == '\"') {",
                    "replace": "if (c == '\"') { emit(\"}\"); }"}
    data, _ = parse_resolution_json(
        '{"search": "s = \'say "hi\'", "replace": "s = \'say "bye\'; f("}")"}')
    assert data == {"search": "s = 'say \"hi'",
                    "replace": "s = 'say \"bye'; f(\"}\")"}
    # control: the fake-key shape the penalty exists for stays fixed
    data, _ = parse_resolution_json(
        '{"code": "d = {"a": "x", "reason": "y"}", "e": 1}')
    assert data == {"code": 'd = {"a": "x", "reason": "y"}', "e": 1}


def test_rr40_16_prose_languages_count_raw_braces():
    """398b452c masked a markdown unit under Family-B rules: the lone
    apostrophe in `It's simple:` opened an unterminated literal and
    blanked every later line, so the body lost its closing brace (no
    lexer mode tolerates prose apostrophes — prose/data languages count
    raw braces now)."""
    from capybase.structural_resolver import _function_bodies
    flat = ["It's simple:", "function foo() {", "  return 1;", "}",
            "Then more text."]
    assert list(_function_bodies(flat, "markdown").values()) == [
        "function foo() {\nreturn 1;\n}"]
    # controls: code languages mask in their own rules; None masks as C
    assert list(_function_bodies(
        ["function f() {", "  const s = `}`;", "  g();", "}"],
        "javascript").values()) == ["function f() {\nconst s = `}`;\ng();\n}"]
    assert list(_function_bodies(
        ["void f(void) {", "    char c = '}';", "    a();", "}"]).values()
    ) == ["void f(void) {\nchar c = '}';\na();\n}"]


def test_gcc_fixit_rung_checks_the_compiler_before_splicing(monkeypatch):
    """398b452c moved the splice ahead of the no-compiler early return:
    with no compiler installed, an unspliceable buffer RAISED out of the
    rung (its orchestrator call is not wrapped) instead of declining."""
    import capybase.adapters.lsp as L
    from capybase.conflict_model import (
        CandidateResolution, ConflictSide, ConflictUnit)
    from capybase.deterministic_rungs import _try_gcc_fixit_repair
    monkeypatch.setattr(L, "_resolve", lambda name: None)
    u = ConflictUnit(
        session_id="s", step_index=0, unit_id="u", path="x.c", language="c",
        original_worktree_text="a\nb\n", marker_span=(5, 9),
        base=ConflictSide(label="BASE", text="x"),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text="y"),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text="z"))
    c = CandidateResolution(candidate_id="c", unit_id="u", model_name="m",
                            prompt_version="p", resolved_text="q\n")
    assert _try_gcc_fixit_repair(
        [NS(message="x.c:1:1: error: e")], "a\nb\n", [(u, c)], 0) is None
