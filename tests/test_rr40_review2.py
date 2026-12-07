"""Round 40 SECOND review-pass pins (five reviewers over 02588c5e and the
round). Each pin is RED against 02588c5e unless its docstring says
otherwise, and green after this pass.
"""

from __future__ import annotations

from types import SimpleNamespace as NS


# ---------------------------------------------------------------------------
# RR40-15 — the split penalty and the closer order
# ---------------------------------------------------------------------------

def test_rr40_15_string_braces_never_lose_to_a_swallow_parse():
    """The first review's split-tail penalty was string-blind: correct
    code like `printf("}")` drew a false penalty, and the swallow parse
    (one field eating the next) out-scored the true two-field parse —
    silently, on the strict tier (111/600 of a paired battery)."""
    from capybase.adapters.parsers import parse_resolution_json
    data, _ = parse_resolution_json(
        '{"diff": "x = map[a[0]] + ")";", '
        '"replace": "if (s == "}") { g(); }"}', repair_mode="strict")
    assert data == {"diff": 'x = map[a[0]] + ")";',
                    "replace": 'if (s == "}") { g(); }'}
    data, _ = parse_resolution_json(
        '{"code": "t = "{";", "resolved_text": "f(g("}") , h("}"));", "e": 1}')
    assert data == {"code": 't = "{";',
                    "resolved_text": 'f(g("}") , h("}"));', "e": 1}
    # the fake-key shapes the penalty exists for stay fixed (control)
    data, _ = parse_resolution_json(
        '{"code": "d = {"a": "x", "reason": "y"}", "e": 1}')
    assert data == {"code": 'd = {"a": "x", "reason": "y"}', "e": 1}


def test_rr40_15_bare_quoted_arrays_parse_within_budget():
    """Every field of an array carried bare quotes whose first-found
    closer (`"` before the string's own `}`) was wrong: first-found order
    needed 2^fields leaves and the budget exhausted into a junk
    {search, replace} parse. Structural closers are tried first. (Never
    parsed by any earlier version — the pre-round regex, the round's
    recursion, the first review's DFS.)"""
    from capybase.adapters.parsers import parse_resolution_json
    items = ['{"search": "a%d", "replace": "printf("}", x)"}' % i
             for i in range(40)]
    data, _ = parse_resolution_json(
        '{"changes": [' + ", ".join(items) + '], "explanation": "bulk"}')
    assert len(data["changes"]) == 40
    assert data["changes"][39] == {"search": "a39",
                                   "replace": 'printf("}", x)'}


# ---------------------------------------------------------------------------
# RR40-16 — language-aware masking; no dropped bodies
# ---------------------------------------------------------------------------

def test_rr40_16_core_threads_the_unit_language(monkeypatch):
    """The production cascade called the convergent merge language-blind,
    so its body walk masked Python as C. The core now passes the unit's
    language."""
    import capybase.structural_resolver as S
    from tests.test_structural_resolver import _c_unit
    seen: list = []
    real = S._try_convergent_addition_merge

    def _spy(*a, **kw):
        seen.append(kw.get("language"))
        return real(*a, **kw)

    monkeypatch.setattr(S, "_try_convergent_addition_merge", _spy)
    base = "#include <stdio.h>\nint main(void) { return 0; }"
    cur = ("#include <stdio.h>\n#include <shared.h>\n#include <cur_a.h>\n"
           "#include <cur_b.h>\nint main(void) { return 0; }")
    rep = ("#include <stdio.h>\n#include <shared.h>\n#include <rep_a.h>\n"
           "#include <rep_b.h>\nint main(void) { return 0; }")
    S.resolve_structurally(_c_unit(base, cur, rep))
    assert seen == ["c"]


def test_rr40_16_python_comment_apostrophe_never_blanks_braces():
    """Under the "c" mask a Python `# don't merge` comment opened a char
    literal that blanked every later brace — the body ran to EOF on one
    side only and an identical function read as divergent (the merge
    the round accepted was declined). Red by the new `language` keyword
    against 02588c5e; the wiring pin above is the behavioral half."""
    from capybase.structural_resolver import _try_convergent_addition_merge
    cur = ("x = 0\n\n# don't merge\ndef make():\n    {\n        'k': 1,\n"
           "    }\n    return 2\n")
    rep = "x = 0\n\ndef make():\n    {\n        'k': 1,\n    }\n    return 2\n"
    assert _try_convergent_addition_merge(
        "x = 0\n", cur, rep, language="python") is not None


def test_rr40_16_nested_def_never_drops_the_top_level_body():
    """A nested `def build()` keyed like a top-level `def build()` — the
    first recorded won and the top-level body left the comparison, so
    divergent top-level twins merged into one function with both
    bodies (the RR40-16 harm)."""
    from capybase.structural_resolver import _try_convergent_addition_merge
    head = ("import os\n\ndef make():\n    def build():\n        return 1\n"
            "    return build\n\n")
    cur = head + "def build():\n    return 1\n"
    rep = head + "def build():\n    return 2\n"
    assert _try_convergent_addition_merge(
        "import os\n", cur, rep) is None
    assert _try_convergent_addition_merge(
        "import os\n", cur, cur) is not None, "control: equal twins merge"


# ---------------------------------------------------------------------------
# RR40-31 — attribute receivers with commas / brackets
# ---------------------------------------------------------------------------

def test_rr40_31_comma_and_bracket_attributes_on_receivers():
    """The raw split(",") cut `#[cfg(any(unix, windows))] self` inside
    its attribute and the method read as a free fn (the RR40-31 harm);
    a `]` inside an attribute string defeated the attribute prefix."""
    from capybase.cross_unit import _scan_fn_definitions
    assert _scan_fn_definitions(
        "impl A {\n    fn m(#[cfg(any(unix, windows))] self) {}\n}\n") == []
    assert _scan_fn_definitions(
        'impl A {\n    fn m(#[doc = "x[0], y"] &mut self, z: u8) {}\n}\n'
    ) == []
    # controls: free fns keep their arity
    assert _scan_fn_definitions(
        "fn free(x: HashMap<u8, u8>, y: i32) {}\n"
        "fn attr(#[allow(unused)] x: u8) {}") == [
        ("free", 2, 0), ("attr", 1, 1)]


# ---------------------------------------------------------------------------
# RR40-25 — the closer before an unterminated last line
# ---------------------------------------------------------------------------

def test_rr40_25_unterminated_last_line_keeps_crlf():
    """The first review read the ending from the detected line alone —
    an unterminated last line carries none, and the inserted closer
    went LF inside an all-CRLF file."""
    from capybase.diagnostic_text import _try_boundary_glue
    assert _try_boundary_glue(
        "def f():\r\n    '''Doc\r\n    body text\r\n    '''Second.'''") == (
        "def f():\r\n    '''Doc\r\n    body text\r\n'''\r\n"
        "    '''Second.'''")


# ---------------------------------------------------------------------------
# Same-disease seats the round missed
# ---------------------------------------------------------------------------

def test_consensus_semicolon_leg_keeps_crlf():
    """The side-consensus semicolon leg (the function RR40-36 scoped)
    rebuilt the cell as `c_stripped + ";"` — the \\r dropped, a bare-LF
    line shipped amid CRLF."""
    from capybase.conflict_model import (
        CandidateResolution, ConflictSide, ConflictUnit, VerificationFailure)
    from capybase.deterministic_rungs import _try_side_consensus_repair
    side = "int f(void) {\r\n    int a = 1;\r\n    return a;\r\n}\r\n"
    cand = "int f(void) {\r\n    int a = 1\r\n    return a;\r\n}\r\n"
    u = ConflictUnit(
        session_id="s", step_index=0, unit_id="u", path="f.c", language="c",
        original_worktree_text=cand,
        base=ConflictSide(label="BASE", text=side),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=side),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=side),
        marker_span=None)
    c = CandidateResolution(candidate_id="c", unit_id="u", model_name="m",
                            prompt_version="p", resolved_text=cand)
    out = _try_side_consensus_repair(
        [VerificationFailure(validator="compiler", severity="error",
                             message="f.c:3:5: error: expected ';'")],
        cand, [(u, c)], 0)
    assert out is not None and out[0][1].resolved_text == side


def test_eradication_regions_read_the_masked_grid():
    """The duplicate-eradication region scan stripped only `//` — a `"}"`
    literal or a `/* } */` comment truncated the region and the rung
    (whose gate RR40-33 widened) declined."""
    from capybase.deterministic_rungs import _dup_eradication_regions
    lines = ('int f(void) {\n    const char *s = "}";\n    return 1;\n}\n'
             'int f(void) {\n    /* } */\n    return 1;\n}\n').split("\n")
    assert _dup_eradication_regions(lines, "f") == [(0, 3), (4, 7)]


def test_eradication_regions_find_a_name_that_ends_in_an_operator():
    """The region scan's name pattern was a word-boundary one, and no
    symbol that ends in an operator satisfies a trailing boundary: the
    regions of operator+ came up empty, and the rung declined on an
    error class it exists to fix. The plan's symbol boundary finds them,
    and is not taken in by the longer operators sharing the prefix."""
    from capybase.deterministic_rungs import _dup_eradication_regions
    add = "V operator+(const V& a, const V& b) { return V{a.x + b.x}; }\n"
    lines = ("struct V { int x; };\n" + add + "int pad() { return 1; }\n"
             + add).split("\n")
    assert _dup_eradication_regions(lines, "operator+") == [(1, 1), (3, 3)]
    assert _dup_eradication_regions(lines, "operator+=") == []


def test_gcc_fixit_rung_asks_the_shared_cpp_question(monkeypatch):
    """The gcc fix-it rung still picked gcc/c11 for a C++ .h header from
    bare is_cpp — the RR40-10 seat the round's sweep missed."""
    import capybase.adapters.lsp as L
    from capybase.conflict_model import (
        CandidateResolution, ConflictSide, ConflictUnit)
    from capybase.deterministic_rungs import _try_gcc_fixit_repair
    asked: list = []
    monkeypatch.setattr(L, "_resolve", lambda name: asked.append(name))
    text = "template <class T> struct X { T v; };\n"
    u = ConflictUnit(
        session_id="s", step_index=0, unit_id="u", path="src/Click.h",
        language="c", original_worktree_text=text,
        base=ConflictSide(label="BASE", text=text),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=text),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=text),
        marker_span=None)
    c = CandidateResolution(candidate_id="c", unit_id="u", model_name="m",
                            prompt_version="p", resolved_text=text)
    _try_gcc_fixit_repair([NS(message="x.h:1:1: error: boom")], text,
                          [(u, c)], 0)
    assert asked == ["g++"]


# ---------------------------------------------------------------------------
# RR40-33 / RR40-03 — anchors and labels
# ---------------------------------------------------------------------------

def test_rr40_33_include_preface_never_anchors_the_cut():
    """The local cut took the FIRST path:line:col — an include-chain
    preface's — and deleted a legitimate line, leaving the duplicate."""
    from capybase.verification import _try_eradicate_duplicate_definitions
    t = ("int f(void) {\n    int tokens = 1;\n    int tokens = 2;\n"
         "    int tokens_used = 0;\n    return tokens;\n}\n")
    out = _try_eradicate_duplicate_definitions(
        t, "In file included from x.h:4:10:\n"
           "x.c:3:9: error: redefinition of \u2018tokens\u2019", "c")
    assert out == ("int f(void) {\n    int tokens = 1;\n"
                   "    int tokens_used = 0;\n    return tokens;\n}\n")


def test_rr40_03_labels_and_statements_are_not_declarations():
    """The first review's type-before-name fallback read a trailing ':'
    as part of a type (`default: handle(x);` -> 'handle') and missed
    co_await/with/elif statements."""
    from capybase.adapters.structural import declaration_name as dn
    assert dn("default: handle(x);") == "default"
    assert dn("retry: attempt(x);") == "retry"
    assert dn("co_await fetch(url);") == "co_await"
    assert dn("with open(path) as f:") == "with"
    # controls: scoped and templated types still yield the name
    assert dn("std::string name()") == "name"
    assert dn("std::map<int, int> build()") == "build"
    assert dn("char *make()") == "make"
