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


def test_rr40_16_extent_errors_over_run_never_truncate():
    """MOVED LAW (fourth pass): 330e0f22 counted RAW braces for prose/
    data languages (catalog family None — which includes shell). Raw
    counting TRUNCATES a body at a quoted `}` on both sides and hides
    the divergence behind it: a silent wrong merge (a reviewer's shell
    probe). Every language masks now; an unterminated literal (a prose
    apostrophe) over-runs the extent instead — a false DECLINE, the
    safe direction."""
    from capybase.structural_resolver import _try_convergent_addition_merge
    cur = 'start\nfunction build {\n  echo "}"\n  echo a\n}\necho done\n'
    rep = 'start\nfunction build {\n  echo "}"\n  echo b\n}\necho done\n'
    assert _try_convergent_addition_merge(
        "start\n", cur, rep, language="shell") is None
    assert _try_convergent_addition_merge(
        "start\n", cur, cur, language="shell") is not None, "control"
    # a prose apostrophe before a divergent body still declines
    head = "It's simple:\n"
    md_c = head + "function foo() {\n  return 1;\n}\nThen more.\n"
    md_r = head + "function foo() {\n  return 2;\n}\nThen more.\n"
    assert _try_convergent_addition_merge(
        "", md_c, md_r, language="markdown") is None


def test_rr40_03_template_return_types_of_any_depth():
    """330e0f22's template class nested one level: a 3-deep comma-free
    return type fell back to the type name ('Foo')."""
    from capybase.adapters.structural import declaration_name as dn
    assert dn("Foo<Bar<Baz<Qux>>> f()") == "f"
    assert dn("std::map<int, std::map<int, std::set<int>>> deep()") == "deep"
    # a comparison is never a template (control)
    assert dn("a < b ? f(x) : g(y)") == "a"


def test_gcc_fixit_rung_sniffs_the_candidate_too(monkeypatch):
    """330e0f22 sniffed only the conflicted original — a C-classified
    .h whose sole C++ marker rides the accepted resolution compiled its
    fix-it probe as C (the unit gate's rule sniffs the candidate too)."""
    import capybase.adapters.lsp as L
    from capybase.conflict_model import (
        CandidateResolution, ConflictSide, ConflictUnit)
    from capybase.deterministic_rungs import _try_gcc_fixit_repair
    asked: list = []
    monkeypatch.setattr(L, "_resolve", lambda name: asked.append(name))
    plain = "int x;\n"
    u = ConflictUnit(
        session_id="s", step_index=0, unit_id="u", path="src/Click.h",
        language="c", original_worktree_text=plain,
        base=ConflictSide(label="BASE", text=plain),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=plain),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=plain),
        marker_span=None)
    c = CandidateResolution(
        candidate_id="c", unit_id="u", model_name="m", prompt_version="p",
        resolved_text="template <class T> struct X { T v; };\n")
    _try_gcc_fixit_repair([NS(message="x.h:1:1: error: boom")], plain,
                          [(u, c)], 0)
    assert asked == ["g++"]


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
