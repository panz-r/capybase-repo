"""M15-3(b): hypothesis-directed SEARCH EXPANSION — repo-origin pins.

Every candidate comes from SCANNING a worktree (repo-relative anchors
with real line numbers) — the origin law, enforced by construction.
The fixtures build a synthetic mini-repo in tmp_path; no network, no
LLM, no parser.
"""

from __future__ import annotations

import pytest

from capybase.decisions import SourceAnchor
from capybase.search_expansion import (
    EXPANSION_STRATEGIES,
    STRATEGY_MOVED_TO_OBJECT,
    STRATEGY_ORIGINAL_CALLERS,
    STRATEGY_RECEIVER_OWNERSHIP,
    STRATEGY_REMOVED,
    STRATEGY_SIGNATURE_COMPATIBLE,
    STRATEGY_WRAPPER,
    SearchExpander,
)

# A mini duckdb-shaped repo: `Transform` moved from TransformerFactory
# to OptimizerPass; callers still use the old shape; a near-name
# variant exists.
MOVED_REPO = {
    "src/old/factory.cpp": """
void TransformerFactory::Transform(Token &t) {
  old_body(t);
}
""",
    "src/new/passes.cpp": """
void OptimizerPass::Transform(Token &t) {
  evolve(t);
}
""",
    "src/caller/user.cpp": """
void run(TransformerFactory &f, Token &t) {
  f.Transform(t);
  helper.Transform(t);
}
""",
    "src/new/near_names.cpp": """
void Transfor(Token &t) { drift(t); }
void Unrelated(Token &t) { none(t); }
""",
}


@pytest.fixture()
def repo(tmp_path):
    for rel, text in MOVED_REPO.items():
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text.lstrip(), encoding="utf-8")
    return tmp_path


def _anchors(res):
    return [(h.anchor.repo_path, h.anchor.line) for h in res.hits]


# --- the origin law --------------------------------------------------------

def test_every_hit_is_a_repo_relative_anchor_with_a_real_line(repo):
    res = SearchExpander(repo).expand(STRATEGY_MOVED_TO_OBJECT, "Transform")
    assert res.hits
    for h in res.hits:
        assert isinstance(h.anchor, SourceAnchor)
        assert not h.anchor.repo_path.startswith("/")     # repo-relative
        assert h.anchor.line >= 1
        assert (repo / h.anchor.repo_path).is_file()      # points at REAL code
        assert h.line_text  # verbatim evidence rides along


def test_strategy_vocabulary_is_bounded(repo):
    assert len(EXPANSION_STRATEGIES) == 8   # +member_declaration (S30-245)
    with pytest.raises(ValueError, match="bounded vocabulary"):
        SearchExpander(repo).expand("invent_symbols", "Transform")


# --- the acceptance-critical fixture ---------------------------------------

def test_correct_entity_absent_from_initial_found_via_expansion(repo):
    """The M15-3 acceptance shape: a naive same-file candidate screen
    (old/factory.cpp only) misses the evolved entity; the
    moved_to_object expansion finds it in ANOTHER file."""
    expander = SearchExpander(repo)
    initial = expander.expand(STRATEGY_MOVED_TO_OBJECT, "Transform",
                              exclude_paths={"src/old/factory.cpp"})
    paths = {h.anchor.repo_path for h in initial.hits}
    assert "src/new/passes.cpp" in paths          # the moved definition
    assert "src/old/factory.cpp" not in paths     # the old site excluded
    moved = next(h for h in initial.hits
                 if h.anchor.repo_path == "src/new/passes.cpp")
    assert "OptimizerPass::Transform" in moved.line_text


def test_moved_to_object_finds_both_definitions_unfiltered(repo):
    res = SearchExpander(repo).expand(STRATEGY_MOVED_TO_OBJECT, "Transform")
    lines = [h.line_text for h in res.hits if h.kind == "definition"]
    assert any("OptimizerPass::Transform" in t for t in lines)
    assert any("TransformerFactory::Transform" in t for t in lines)


# --- the other strategies ----------------------------------------------------

def test_wrapper_finds_call_sites_inside_bodies(repo):
    res = SearchExpander(repo).expand(STRATEGY_WRAPPER, "Transform")
    assert all("Transform(" in h.line_text for h in res.hits)
    assert any(h.anchor.repo_path == "src/caller/user.cpp" for h in res.hits)


def test_original_callers_finds_call_sites_not_definitions(repo):
    res = SearchExpander(repo).expand(STRATEGY_ORIGINAL_CALLERS, "Transform")
    assert {h.anchor.repo_path for h in res.hits} == {"src/caller/user.cpp"}
    assert all(h.kind == "call_site" for h in res.hits)


def test_receiver_ownership_names_receivers_and_their_decls(repo):
    res = SearchExpander(repo).expand(STRATEGY_RECEIVER_OWNERSHIP, "Transform")
    assert set(res.evidence["receiver_names"]) == {"f", "helper"}
    kinds = {h.kind for h in res.hits}
    assert "receiver_decl" in kinds
    # the decl of `f` (TransformerFactory &f) is ownership evidence
    decls = [h.line_text for h in res.hits if h.kind == "receiver_decl"]
    assert any("TransformerFactory" in d for d in decls)


def test_signature_compatible_finds_near_name_not_unrelated(repo):
    res = SearchExpander(repo).expand(STRATEGY_SIGNATURE_COMPATIBLE,
                                      "Transform")
    names = {h.anchor.symbol for h in res.hits}
    assert "Transfor" in names        # distance 1
    assert "Unrelated" not in names   # distance >> 2


def test_removed_reports_absence_as_evidence_never_a_verdict(repo):
    res = SearchExpander(repo).expand(STRATEGY_REMOVED, "Transform")
    assert res.evidence["occurrences_anywhere"] > 0
    gone = SearchExpander(repo).expand(STRATEGY_REMOVED, "NoSuchSymbol")
    assert gone.evidence["occurrences_anywhere"] == 0
    assert "never proof by itself" in gone.evidence["note"]


def test_deterministic_ordering(repo):
    r1 = SearchExpander(repo).expand(STRATEGY_MOVED_TO_OBJECT, "Transform")
    r2 = SearchExpander(repo).expand(STRATEGY_MOVED_TO_OBJECT, "Transform")
    assert _anchors(r1) == _anchors(r2)


# --- review fixes (S30-202) --------------------------------------------------

def test_moved_to_object_finds_free_function_with_return_type(tmp_path):
    """Free C/C++ definitions carry a return type (`void Transform(...)`)
    — the original pattern only matched qualified/line-start forms."""
    (tmp_path / "free.cpp").write_text(
        "void Transform(Token &t) {\n  body(t);\n}\n", encoding="utf-8")
    res = SearchExpander(tmp_path).expand(STRATEGY_MOVED_TO_OBJECT, "Transform")
    assert any(h.anchor.repo_path == "free.cpp" for h in res.hits)


def test_arrow_receivers_are_visible(tmp_path):
    """`obj->method(` receivers were invisible to the dot-only pattern."""
    (tmp_path / "user.cpp").write_text(
        "void run(Pass *p) {\n  p->Transform(t);\n}\n", encoding="utf-8")
    expander = SearchExpander(tmp_path)
    own = expander.expand(STRATEGY_RECEIVER_OWNERSHIP, "Transform")
    assert own.evidence["receiver_names"] == ["p"]
    assert any("Pass *p" in h.line_text for h in own.hits)


def test_return_type_chunk_all_three_defect_classes(tmp_path):
    """S30-232 (the F1a completion): the chunk must hold ALL three
    properties at once — multi-word returns match (the cfbe82b fix
    single-worded the chunk and made `static void`/`unsigned int`
    definitions INVISIBLE, starving the screen of candidates),
    mid-token splits cannot happen (the pre-cfbe82b lazy form captured
    'nstructorSlot' for 'ConstructorSlot('), and assignments stay
    excluded ('=' was never a type character — F1a's motivating
    defect was a non-bug)."""
    files = {
        "a.cpp": "static void Transform(Token &t) {\n  old(t);\n}\n",
        "b.cpp": "unsigned int Transform(Token &t) {\n  old(t);\n}\n",
        "c.cpp": "const char *Transform(Token &t) {\n  old(t);\n}\n",
        "d.cpp": "virtual void Transform(Token &t) {\n  old(t);\n}\n",
        "e.java": "public void Transform(Token t) {\n  old(t);\n}\n",
        "f.cpp": "int x = Transform(t);\n",
        "g.cpp": "ConstructorSlot(int x) {\n",
    }
    for name, text in files.items():
        (tmp_path / name).write_text(text, encoding="utf-8")
    res = SearchExpander(tmp_path).expand(
        STRATEGY_MOVED_TO_OBJECT, "Transform")
    surfaced = {h.anchor.repo_path for h in res.hits}
    assert "f.cpp" not in surfaced                    # assignment
    assert surfaced == {"a.cpp", "b.cpp", "c.cpp",
                        "d.cpp", "e.java"}, surfaced  # multi-word
    # and the seed extractor: full names, never split, never from
    # assignments
    from capybase.investigation import (
        _looks_like_definition, symbol_from_lines)
    assert symbol_from_lines(["static void Transform(Token &t) {"]) == (
        "Transform")
    assert symbol_from_lines(["ConstructorSlot(int x) {"]) == (
        "ConstructorSlot")
    assert symbol_from_lines(["int x = Transform(t);"]) == ""
    assert _looks_like_definition(
        "static void Transform(Token &t) {", "Transform")
    assert not _looks_like_definition(
        "int x = Transform(t);", "Transform")


def test_rr14_36_definitions_are_not_wrappers_of_themselves(tmp_path):
    """RR14-36 (fails pre-fix): the wrapper strategy's
    definition-exclusion knew only the column-0 qualified form —
    `def target():`, `fn target() {`, and `void target(void) {` all
    became call_in_body hits, so cluster repair saw every python/
    rust/free-C function as a WRAPPER OF ITSELF. The keyword forms
    (lstripped) and the return-type form join the exclusion; a REAL
    wrapper call (return target()) and a semicolon call site stay
    hits (the statement keywords are lookahead-rejected so
    `return target(` is never read as a type-prefixed definition)."""
    from capybase.search_expansion import SearchExpander
    src = tmp_path / "src"
    src.mkdir()
    (src / "w.py").write_text(
        "def target():\n    return 1\n\ndef wrapper():\n"
        "    return target()\n")
    (src / "w.rs").write_text(
        "fn target() {\n    1\n}\n\nfn wrapper() {\n    target()\n}\n")
    (src / "w.c").write_text(
        "void target(void) {\n    return;\n}\n\nint caller(void) {\n"
        "    target();\n    return 0;\n}\n")
    hits = [(h.anchor.repo_path, h.anchor.line, h.line_text.strip())
            for h in SearchExpander(str(src))._expand_wrapper("target").hits]
    # the three definitions are NOT hits
    assert ("w.py", 1, "def target():") not in hits
    assert ("w.rs", 1, "fn target() {") not in hits
    assert ("w.c", 1, "void target(void) {") not in hits
    # the real call sites survive
    assert ("w.py", 5, "return target()") in hits
    assert ("w.c", 6, "target();") in hits


def test_rr15_14_polyglot_extensions_scanned(tmp_path):
    """RR15-14 (fails pre-fix): _TEXT_EXTS omitted the web and modern
    C++ extensions — .tsx/.jsx (React), .mts/.cts/.mjs/.cjs (Node
    ESM/CJS), .hxx/.inl/.tpp (template inline headers) — so the
    search expander yielded ZERO hits for moved/renamed symbols in
    those codebases (probe pre-fix: a .tsx carrying the symbol
    scanned 0 files)."""
    from capybase.search_expansion import SearchExpander
    for name in ("a.tsx", "b.jsx", "c.mts", "d.cts", "e.mjs",
                 "f.cjs", "g.hxx", "h.inl", "i.tpp"):
        (tmp_path / name).write_text("target()\n")
    hits = sorted(p.name for p, _l, _t in
                  SearchExpander(str(tmp_path))._scan(r"target"))
    assert hits == ["a.tsx", "b.jsx", "c.mts", "d.cts", "e.mjs",
                    "f.cjs", "g.hxx", "h.inl", "i.tpp"]
