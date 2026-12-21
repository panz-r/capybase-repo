"""Tests for token-level disjoint resolution (Summer, layer 3).

The line-granular rules (disjoint_edits, zealous_merge) decline whenever two
sides touch the SAME line — even if they changed DIFFERENT TOKENS on it. Token
granularity recognizes these as disjoint and splices both edits in. This is the
safe, disjoint subset of Summer's token-rewrite idea — no move rules, just
disjoint-token splicing with the same safety contract as disjoint_edits, one
granularity finer.

Covers: same-line different-token merges, overlap declines, the lossless
tokenize round-trip, the line-budget guard, and multi-line cases.
"""

from __future__ import annotations

import ast


from capybase.conflict_model import ConflictSide, ConflictUnit
from capybase.structural_resolver import (
    TOKEN_DISJOINT_MAX_LINES,
    _detokenize,
    _tokenize,
    _try_token_disjoint,
    resolve_structurally,
)


def _unit(base, cur, rep, *, lang="python", path="app.py"):
    return ConflictUnit(
        session_id="s", step_index=1, path=path, language=lang,
        conflict_type="UU", unit_id="u", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=base),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=cur),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=rep),
        original_worktree_text="", marker_span=None,
    )


# ---------------------------------------------------------------------------
# Tokenize / detokenize — lossless round-trip
# ---------------------------------------------------------------------------


def test_tokenize_splits_into_four_categories():
    toks = _tokenize("x = 3")
    assert toks == ["x", " ", "=", " ", "3"]


def test_tokenize_preserves_indentation():
    toks = _tokenize("    return 1")
    assert toks[0] == "    "


def test_detokenize_is_lossless():
    for src in ["MAX_RETRIES = 3", "    result = f(a, b)", "x=1\ny=2", "", "  "]:
        assert _detokenize(_tokenize(src)) == src


def test_tokenize_handles_punctuation():
    src = "d['key'] = (1, 2)"
    assert _detokenize(_tokenize(src)) == src


# ---------------------------------------------------------------------------
# _try_token_disjoint — the core merge
# ---------------------------------------------------------------------------


def test_value_bump_plus_rename_merges():
    """Side A bumps the value; side B renames the constant — different tokens."""
    r = _try_token_disjoint("MAX_RETRIES = 3", "MAX_RETRIES = 5", "MAX_TIMEOUT = 3")
    assert r == "MAX_TIMEOUT = 5"


def test_rename_plus_flag_toggle_merges():
    r = _try_token_disjoint(
        "    result = process(data, config, verbose=True)",
        "    result = process(data, config, verbose=False)",
        "    output = process(data, config, verbose=True)",
    )
    assert r == "    output = process(data, config, verbose=False)"


def test_overlapping_token_edits_decline():
    """Both sides change the same value token → genuine conflict → None."""
    assert _try_token_disjoint("x = 3", "x = 5", "x = 7") is None


def test_overlapping_name_edits_decline():
    """Both sides rename the same identifier differently → conflict → None."""
    assert _try_token_disjoint("def foo(): pass", "def bar(): pass", "def baz(): pass") is None


def test_one_side_unchanged_declines():
    """If a side made no token change, an earlier rule handles it."""
    assert _try_token_disjoint("x = 3", "x = 5", "x = 3") is None


def test_both_sides_same_change_handled_by_earlier_rule():
    """Identical changes on both sides: token rule sees overlap (correctly
    declines), but the full resolver's ``identical_sides`` rule handles it
    before token_disjoint is ever reached."""
    # In isolation, token rule declines (the token spans coincide):
    assert _try_token_disjoint("x = 3", "x = 5", "x = 5") is None
    # But through the full resolver, identical_sides fires first:
    r = resolve_structurally(_unit("x = 3", "x = 5", "x = 5"))
    assert r.rule == "identical_sides"
    assert r.text == "x = 5"


def test_disjoint_edits_on_different_positions_of_one_line():
    """Two distinct argument changes at different positions on one call."""
    r = _try_token_disjoint(
        "f(a, b, c)",
        "f(a, B, c)",   # changed b -> B
        "f(a, b, C)",   # changed c -> C
    )
    assert r == "f(a, B, C)"


def test_insertions_at_different_positions_merge():
    """Side A inserts a token early; side B inserts one late — disjoint."""
    r = _try_token_disjoint("x = 1", "x = 1 + 2", "y = 1")
    # cur inserts '+ 2' after '1'; rep inserts 'y' before 'x' (well, changes x->y)
    # These are disjoint token changes → merges.
    assert r is not None


# ---------------------------------------------------------------------------
# Budget guard
# ---------------------------------------------------------------------------


def test_declines_when_conflict_too_large():
    """Conflicts exceeding TOKEN_DISJOINT_MAX_LINES stay with the line/entity rules."""
    # Build a conflict just over the line budget.
    big_base = "\n".join(f"v{i} = {i}" for i in range(TOKEN_DISJOINT_MAX_LINES + 1))
    big_cur = big_base.replace("v0 = 0", "v0 = 99")
    big_rep = big_base.replace("v1 = 1", "v1 = 99")
    assert _try_token_disjoint(big_base, big_cur, big_rep) is None


def test_fires_within_line_budget():
    """A conflict within the budget still resolves.

    The budget counts non-blank lines across ALL three sides, so with
    TOKEN_DISJOINT_MAX_LINES=12 each side can have up to 4 lines."""
    base = "a = 1\nb = 2"   # 2 lines × 3 sides = 6 total, well within budget
    cur = "a = 9\nb = 2"
    rep = "a = 1\nb = 9"
    r = _try_token_disjoint(base, cur, rep)
    assert r is not None
    assert "a = 9" in r and "b = 9" in r


# ---------------------------------------------------------------------------
# resolve_structurally integration — the rule fires in the chain
# ---------------------------------------------------------------------------


def test_resolve_structurally_uses_token_disjoint():
    """The full resolver chain reaches token_disjoint for same-line diff-token edits."""
    r = resolve_structurally(_unit("MAX_RETRIES = 3", "MAX_RETRIES = 5", "MAX_TIMEOUT = 3"))
    assert r.rule == "token_disjoint"
    assert r.text == "MAX_TIMEOUT = 5"


def test_resolve_structurally_token_rule_valid_python():
    """The merged text parses cleanly."""
    r = resolve_structurally(
        _unit("    return a + b", "    return a + b + 1", "    return a * b")
    )
    if r.rule == "token_disjoint":
        # Wrap in a function and parse.
        ast.parse("def f(a, b):\n" + r.text)


def test_line_rules_take_precedence_for_whole_line_disjoint():
    """When edits are on entirely different lines, disjoint_edits (not token) fires."""
    base = "a = 1\nb = 2"
    cur = "a = 9\nb = 2"
    rep = "a = 1\nb = 9"
    r = resolve_structurally(_unit(base, cur, rep))
    assert r.rule == "disjoint_edits"


def test_token_rule_fires_when_line_rules_decline():
    """The whole point: token rule catches what line rules can't."""
    base = "timeout = 30"
    cur = "timeout = 60"           # bump value
    rep = "TIMEOUT_SECONDS = 30"   # rename
    r = resolve_structurally(_unit(base, cur, rep))
    assert r.rule == "token_disjoint"
    assert r.text == "TIMEOUT_SECONDS = 60"


# ---------------------------------------------------------------------------
# TRIAL-R102-a: the signature-coupling guard
#
# token_disjoint's contract is token-GEOMETRIC: "the changed base-token
# spans don't intersect". That is not semantic composability. A
# declaration's return type is coupled to WHAT THE FUNCTION RETURNS; one
# side editing the return type while the other rewrites a return
# statement is disjoint by index and incoherent by meaning. The guard
# declines that shape (journaled, the census channel) so the composer
# sees it — never a certified chimera. It is deliberately NARROWER than
# "any signature edit": a parameter-list edit is independent of the
# return type (the counterexample is pinned below).
#
# The fixtures are SYNTHETIC. No text from the corpus repos may enter this
# repo; the shapes were observed live and re-created here by hand.
# ---------------------------------------------------------------------------

#: one side changed the return type; the other changed the parameters and
#: rewrote the return statement.
_COUPLED_BASE = (
    "string Reader::ReadName(Reader &self, Node &node) {\n"
    "\tauto &item = node.As<Item>();\n"
    "\treturn item.GetChild<Name>(0).value;\n")
_COUPLED_CUR = _COUPLED_BASE.replace("string Reader", "Identifier Reader", 1)
_COUPLED_REP = (
    "string Reader::ReadName(Reader &self, const string &name) {\n"
    "\treturn name;\n")


def test_r102a_a_coupled_signature_declines():
    """One side replaced the return type, the other the parameters and the
    return statement. Joined by index they are disjoint; joined by meaning
    the function returns a string where it declares an Identifier. The
    rule declines instead of certifying the chimera (parent-RED: the rule
    returned ``Identifier ...(…, const string &name) { return name; }``
    with declines=[])."""
    declines: list = []
    out = _try_token_disjoint(_COUPLED_BASE, _COUPLED_CUR, _COUPLED_REP,
                              declines=declines)
    assert out is None
    ev = [d for d in declines if d[0] == "token_disjoint_signature_coupled"]
    assert ev and ev[0][1]["rule"] == "token_disjoint"
    assert "return type" in ev[0][1]["reason"]
    assert "return statement" in ev[0][1]["reason"]


def test_r102a_the_cascade_no_longer_certifies_the_chimera():
    u = _unit(_COUPLED_BASE, _COUPLED_CUR, _COUPLED_REP, lang="cpp",
              path="t.cpp")
    r = resolve_structurally(u)
    assert r.rule != "token_disjoint"
    if r.resolved:
        # whatever else composed it must not be the coupled splice
        assert ("Identifier Reader::ReadName(Reader &self, "
                "const string &name)") not in r.text


def test_r102a_a_return_type_change_and_a_parameter_rename_still_merge():
    """THE SWEEP'S CATCH (a similarity-1.0 pass that resolved with no
    model): a return-type change on one side and a parameter RENAME on
    the other. The first cut counted any parameter-list edit as coupled
    and un-resolved that pass. A parameter rename is independent of the
    return type, so the guard stays inert and the rule composes both
    edits."""
    declines: list = []
    base = ("static int Archive::ReadEntry(Stream *fp, Entry *entry, "
            "uint16_t len)")
    cur = base.replace("static int", "static Status", 1)
    rep = base.replace("uint16_t len", "uint16_t extra_len")
    r = _try_token_disjoint(base, cur, rep, declines=declines)
    assert r == ("static Status Archive::ReadEntry(Stream *fp, Entry *entry, "
                 "uint16_t extra_len)")
    assert not any(d[0] == "token_disjoint_signature_coupled" for d in declines)


def test_r102a_two_different_parameters_still_merge():
    """Both sides edit the parameter list, neither the return type: the
    rule's designed case — untouched."""
    r = _try_token_disjoint("int f(int a, int b) {\n\treturn a + b;\n}",
                            "int f(int A, int b) {\n\treturn a + b;\n}",
                            "int f(int a, int B) {\n\treturn a + b;\n}")
    assert r == "int f(int A, int B) {\n\treturn a + b;\n}"


def test_r102a_return_type_plus_an_independent_body_edit_merges():
    """A LOCAL VARIABLE edit in the body does not couple to the return
    type — the guard must not fire on 'any body edit'."""
    declines: list = []
    r = _try_token_disjoint(
        "int f(int a) {\n\tint q = 1;\n\treturn a;\n}",
        "long f(int a) {\n\tint q = 1;\n\treturn a;\n}",
        "int f(int a) {\n\tint q = 2;\n\treturn a;\n}", declines=declines)
    assert r is not None and r.startswith("long f(int a) {")
    assert not any(d[0] == "token_disjoint_signature_coupled" for d in declines)


def test_r102a_return_type_plus_a_return_statement_edit_declines():
    """The return expression IS what the return type governs — including
    when the edit is a pure INSERTION inside the return (``a`` ->
    ``a + 1``), which the first cut wrongly let through."""
    declines: list = []
    assert _try_token_disjoint(
        "int f(int a) {\n\treturn a;\n}",
        "long f(int a) {\n\treturn a;\n}",
        "int f(int a) {\n\treturn a + 1;\n}", declines=declines) is None
    assert any(d[0] == "token_disjoint_signature_coupled" for d in declines)


def test_a_line_expansion_decline_is_written_to_the_census_channel():
    """One side turned a one-line declaration into four lines while the
    other edited a different token on it. The edits are disjoint by
    index, so the collision and coupling guards stand down; the
    line-expansion guard is the one that declines, and it alone wrote
    nothing to the channel (parent-RED: declines=[])."""
    declines: list = []
    out = _try_token_disjoint(
        "int a = 1;\n", "int a = (1\n+ 1\n+ 1\n+ 1);\n", "long a = 1;\n",
        declines=declines)
    assert out is None
    assert [d[0] for d in declines] == ["token_disjoint_line_expansion"]
    payload = declines[0][1]
    assert payload["rule"] == "token_disjoint"
    assert payload["rewriter"] == "current"
    assert (payload["base_lines"], payload["current_lines"],
            payload["replayed_lines"]) == (1, 4, 1)
    # the mirrored shape: the other side is the rewrite
    declines = []
    assert _try_token_disjoint(
        "int a = 1;\n", "long a = 1;\n", "int a = (1\n+ 1\n+ 1\n+ 1);\n",
        declines=declines) is None
    assert [d[0] for d in declines] == ["token_disjoint_line_expansion"]
    assert declines[0][1]["rewriter"] == "replayed"
    # a token edit on both sides, no rewrite: composed, nothing declined
    declines = []
    assert _try_token_disjoint("int a = 1;\n", "long a = 1;\n",
                               "int a = 2;\n", declines=declines) == \
        "long a = 2;\n"
    assert declines == []


def test_r102a_the_fragment_superset_insertion_shape_is_untouched():
    """A pinned ORACLE merge's shape, re-created: a WHOLE parameter line
    inserted on one side + the return type changed on the other, in a
    language whose return type follows the parameter list. The insertion
    is outside any return statement and there is no C-style declaration
    head, so the side opts out and token_disjoint still composes it."""
    declines: list = []
    r = _try_token_disjoint(
        ") -> Span {",
        "    with_modifiers: &Modifiers,\n) -> Span {",
        ") -> Checked<Span> {", declines=declines)
    assert r is not None and "with_modifiers" in r and "Checked<" in r
    assert not any(d[0] == "token_disjoint_signature_coupled" for d in declines)


def test_r102a_no_declaration_head_the_guard_is_inert():
    """Assignments and calls have no C-style declaration head."""
    assert _try_token_disjoint("MAX_RETRIES = 3", "MAX_RETRIES = 5",
                               "MAX_TIMEOUT = 3") == "MAX_TIMEOUT = 5"
    assert _try_token_disjoint("f(a, b, c)", "f(a, B, c)",
                               "f(a, b, C)") == "f(a, B, C)"


def test_r102a_declared_limitation_rust_trailing_return_type_merges():
    """Rust puts the return type AFTER the parameters; ``_RE_C_HEAD``
    sees no declaration head, so the guard is inert and the rule merges.
    Recorded on purpose: the guard is right on average, not complete —
    the composer and the repo's own gate keep the final word."""
    declines: list = []
    r = _try_token_disjoint("fn q(a: u32) -> u32 {\n    a\n}",
                            "fn q(a: u32) -> u64 {\n    a\n}",
                            "fn q(a: u64) -> u32 {\n    a\n}",
                            declines=declines)
    assert r is not None
    assert not any(d[0] == "token_disjoint_signature_coupled" for d in declines)


def test_r102a_token_offsets_are_the_exact_lossless_mapping():
    from capybase.structural_resolver import _token_offsets
    toks = ["int", " ", "f", "(", "int", " ", "a", ")"]
    offs = _token_offsets(toks)
    assert offs == [0, 3, 4, 5, 6, 9, 10, 11]
    assert all("".join(toks)[:o] == "".join(toks[i] for i in range(k))
               for k, o in enumerate(offs))
