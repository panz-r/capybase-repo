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


def test_escaper_adversarial_fold_adjacent_fragments_and_charlits():
    """The third review's adversarial D1/D2/D3, folded after Round 41
    opened: (D1) two ADJACENT code fields whose values are hunk
    fragments of one call — `log("recv", "tcp` / `log("recv", "udp` —
    hold ODD quote counts, and the round's plain-parity penalty scored
    the TRUE reading as split while the swallow parse (search eating
    replace, plus the array's later pairs) won, silently; (D2) the
    char-literal + fragment pair; (D3) the round's 128-leaf budget
    starved under the fake-key reading (an array whose first edit
    carries `{"a": "x", "reason": "y", "n": 1}` never reached its true
    reading — and a single value holding a CHAIN of such dicts failed
    from two on). The tail test now routes on parity: only an ODD
    value that over-closes a bracket read from its first quote is a
    split tail; ties on decoded keys break to FEWER tails; the search
    tracks the JSON structure between fields (no JSON reaches a fake
    second `reason` key of the SAME object — the branch is pruned,
    verbatim-close, instead of exhausting the budget)."""
    from capybase.adapters.parsers import parse_resolution_json
    data, _ = parse_resolution_json(
        '{"search": "log("recv", "tcp", "replace": "log("recv", "udp"}')
    assert data == {"search": 'log("recv", "tcp',
                    "replace": 'log("recv", "udp'}
    data, _ = parse_resolution_json(
        '{"search": "x = \'"\' + f("a", "b", '
        '"replace": "x = \'"\' + f("a", "c", "reason": "r"}')
    assert data == {"search": "x = '\"' + f(\"a\", \"b",
                    "replace": "x = '\"' + f(\"a\", \"c",
                    "reason": "r"}
    # D3: the first edit carries a fake-key dict with a numeric tail;
    # the true reading is one deviation away — not 2^fields
    data, _ = parse_resolution_json(
        '{"changes": [{"search": "f("a", "b", "replace": "g("c", "d"},'
        ' {"search": "h(1)", "replace": "k(2)"}], "e": 1}')
    assert data == {
        "changes": [{"search": 'f("a", "b', "replace": 'g("c", "d'},
                    {"search": "h(1)", "replace": "k(2)"}], "e": 1}
    # a value holding a CHAIN of fake-key dicts keeps its text verbatim
    body = " ".join('d%d = {"a": "x", "reason": "y%d", "n": 1};'
                    % (i, i) for i in range(5))
    data, _ = parse_resolution_json(
        '{"resolved_text": "' + body + '", "explanation": "e"}')
    assert data == {"resolved_text": body, "explanation": "e"}


def test_escaper_fakereading_never_mints_top_level_objects():
    """The fold's own generative battery found the fake reading ENDING
    an object early and reading the code's LATER dict literals as
    TOP-LEVEL objects — their fake keys summed as real ones (the score
    rewound beneath the true reading) — and, at nesting, a junk
    {search, replace} fragment that the verifier accepted although
    strict json cannot: the top-level `{"changes": [` never closed.
    The verifier now requires every opener span to sit inside a
    decoded container (nesting), refuses a LATER top-level object that
    code punctuation leads to (`1}; d1 = {`) or that shares its opener
    line with code (the true second answer opens its own line, prose
    before it), and _try_json decodes with raw control characters
    tolerated (strict=False) — json-repair kept the escaped code's
    `\"` as literal text and the candidate carried a salvage warning
    for nothing (RR19-52's warning pin moved with it)."""
    from capybase.adapters.parsers import parse_resolution_json
    # code dict literals never read as second/third top-level objects
    body = ('d0 = {"a": "x", "reason": "y0", "n": 1}; '
            'd1 = {"a": "x", "reason": "y1", "n": 1};')
    data, _ = parse_resolution_json(
        '{"resolved_text": "' + body + '", "explanation": "e"}')
    assert data == {"resolved_text": body, "explanation": "e"}
    # the true second answer (its own line, prose before) still wins
    data, _ = parse_resolution_json(
        '{"resolved_text": "first"}\nBetter:\n'
        '{"resolved_text": "d = {"a": "x", "reason": "y"}", "e": 1}')
    assert data == {"resolved_text": 'd = {"a": "x", "reason": "y"}',
                    "e": 1}
    # raw control characters in a verified document parse FIRST-CLASS
    data, warns = parse_resolution_json(
        '{"code": "xs = [\n    {"a": "x", "reason": "y"},'
        '\n    {"a": "z", "reason": "w"},\n]", "e": 1}')
    assert data == {"code": 'xs = [\n    {"a": "x", "reason": "y"},'
                            '\n    {"a": "z", "reason": "w"},\n]',
                    "e": 1}
    assert warns == []


def test_escaper_at_scale_array_budget_is_linear():
    """The D3 budget failure at array scale, and the fold's verifier
    cost: a 2000-entry all-bare array's DFS spent 260M generator calls
    inside the verifier's span-membership genexpr (52s at 5000 entries
    with the round's shape); the verifier now scans spans and openers
    in lockstep (one pass), the first structural closer is glued-true
    at every field of an all-bare array (the escaper exits before the
    DFS: ~0.1s at 1000 entries, 1.4s at 5000)."""
    import time
    from capybase.adapters.parsers import parse_resolution_json
    items = ['{"search": "a%d", "replace": "printf("}", x)"}' % i
             for i in range(2000)]
    raw = '{"changes": [' + ", ".join(items) + '], "explanation": "b"}'
    t0 = time.perf_counter()
    data, _ = parse_resolution_json(raw)
    dt = time.perf_counter() - t0
    assert len(data["changes"]) == 2000
    assert data["changes"][1999] == {"search": "a1999",
                                     "replace": 'printf("}", x)'}
    assert dt < 3.0, dt
