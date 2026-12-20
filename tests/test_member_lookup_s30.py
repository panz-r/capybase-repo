"""S30-107: M12-7's MULTI-FILE RUNG, SLICE 1 — THE REPO-WIDE
MEMBER LOOKUP: the evidence layer for the cross-TU repair (the
S30-106b census's 13-case territory). The word-boundary grep at
the replay position, the closed definition-shape heuristics, the
conflict file excluded (the premise), the scan bounded and the
cap counted — and the NO-MATCH outcome is the invented-class
detector (the honest boundary, never a guess)."""

from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

from capybase.member_lookup import (
    ROLE_DEFINITION,
    ROLE_USE,
    locate_member,
)


def _git(repo, *a):
    return subprocess.run(["git", "-C", str(repo), *a],
                          check=True, capture_output=True,
                          text=True)


def _repo(tmp_path):
    repo = Path(tempfile.mkdtemp(prefix="s30-107-",
                                 dir=str(tmp_path))) / "r"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    return repo


def _commit(repo):
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "c")
    return _git(repo, "rev-parse", "HEAD").stdout.strip()


def test_the_roles_and_the_exclusion(tmp_path):
    """The classification: the type declaration and the python
    def read DEFINITION; a call reads USE; the conflict file's
    own hits are EXCLUDED from the sites (counted — the premise
    is the sides' failure to carry the member THERE)."""
    repo = _repo(tmp_path)
    (repo / "widget.h").write_text(
        "class GetParseResult {\npublic:\n    int run();\n};\n")
    (repo / "main.cpp").write_text(
        "#include \"widget.h\"\n"
        "auto x = GetParseResult();\n")
    (repo / "conflict.cpp").write_text(
        "uses GetParseResult here\n")
    (repo / "util.py").write_text("def helper():\n    pass\n")
    sha = _commit(repo)
    loc = locate_member(repo, sha, "GetParseResult",
                        conflict_path="conflict.cpp")
    assert loc.anywhere is True
    by_path = {s.path: s for s in loc.sites}
    assert by_path["widget.h"].role == ROLE_DEFINITION
    assert "class GetParseResult" in by_path["widget.h"].line
    assert by_path["main.cpp"].role == ROLE_USE
    assert "conflict.cpp" not in by_path
    assert loc.conflict_file_hits == 1
    assert [s.path for s in loc.definitions] == ["widget.h"]
    # the python def
    loc3 = locate_member(repo, sha, "helper")
    assert [s.role for s in loc3.sites] == [ROLE_DEFINITION]


def test_the_invented_class_reads_the_honest_empty(tmp_path):
    """A symbol word-matching NOWHERE at the position — the
    S30-106b human-invented class (libuv's dynamically-resolved
    pointers): anywhere False, the note names it, never a
    guess."""
    repo = _repo(tmp_path)
    (repo / "a.py").write_text("x = 1\n")
    sha = _commit(repo)
    loc = locate_member(repo, sha, "pCFBundleGetMainBundle")
    assert loc.anywhere is False
    assert loc.sites == []
    assert "invented" in loc.note
    # a non-identifier is refused outright
    loc2 = locate_member(repo, sha, "x;y")
    assert loc2.sites == []
    assert "refused" in loc2.note


def test_the_word_boundary_and_the_cap(tmp_path):
    """THE S30-106b LAW: word-boundary matching (NORMAL must not
    hit NORMALIZE); the per-file scan is BOUNDED with the
    overflow COUNTED (never a silent drop)."""
    repo = _repo(tmp_path)
    (repo / "a.txt").write_text("NORMALIZE x\n")
    sha = _commit(repo)
    loc = locate_member(repo, sha, "NORMAL")
    assert loc.anywhere is False            # substring never hits
    # the cap: 3 files, bound 2 -> 2 scanned, 1 capped
    for i in range(3):
        (repo / f"f{i}.txt").write_text("has NORMAL\n")
    sha2 = _commit(repo)
    loc2 = locate_member(repo, sha2, "NORMAL", max_files=2)
    assert loc2.files_scanned == 2
    assert loc2.files_capped == 1
    assert len(loc2.sites) == 2


def test_the_conflict_only_shape_is_not_anywhere(tmp_path):
    """The symbol matching ONLY in the conflict file: the
    conflict-file hits are excluded from the SITES, but the
    member does exist at the position — the shape where the
    member must come from the conflict resolution itself (the
    exclusion's reason is the premise, not absence)."""
    repo = _repo(tmp_path)
    (repo / "c.txt").write_text("the THING itself\n")
    (repo / "o.txt").write_text("unrelated\n")
    sha = _commit(repo)
    loc = locate_member(repo, sha, "THING", conflict_path="c.txt")
    assert loc.sites == []
    assert loc.conflict_file_hits == 1
    assert loc.anywhere is True         # present, conflict-only


def test_the_tightened_qualified_shape_and_the_v2_declarator(
        tmp_path):
    """THE S30-108 v2 SHAPES, from the miss-class evidence: the
    `::` shape TIGHTENED to line-start (the S30-107b over-
    inclusion baseline intentionally broken: `return W::f()` is
    a USE now); the DECLARATOR — a return-type word (identifier,
    pointer/ref, or the template close `>` of a templated return
    type, duckdb's `GetParseResult` accessor in the census —
    `weak_handle<SampleBlock> PeekSample()` is the synthetic
    stand-in here) before SYM(, with the statement-keyword guard
    (`return SYM(` is a call) and the member-access guard
    (`x.SYM(` is a use); the ENUM-VARIANT line-start shape
    (polars' `UInt64(u64),`); the ALIASES (using/type)."""
    repo = _repo(tmp_path)
    (repo / "widget.h").write_text(
        "struct W { int f(); };\n")
    (repo / "user.cpp").write_text(
        "int g() { return W::f(); }\n")     # a qualified CALL
    (repo / "gen.hpp").write_text(
        "  weak_handle<SampleBlock> PeekSample() const {\n"
        "    return newest;\n  }\n")
    (repo / "api.h").write_text(
        "SQLITE_API sqlite3_int64 sqlite3MallocSize(void*);\n")
    (repo / "dt.rs").write_text("    UInt64(u64),\n")
    (repo / "alias.hpp").write_text("using W = int;\n")
    (repo / "call.cpp").write_text(
        "auto head = source.PeekSample();\n")   # member use
    sha = _commit(repo)
    by_sym = {}
    for sym in ("W", "PeekSample", "sqlite3MallocSize",
                "UInt64"):
        loc = locate_member(repo, sha, sym)
        by_sym[sym] = {s.path: s.role for s in loc.sites}
    assert by_sym["W"]["widget.h"] == ROLE_DEFINITION
    assert by_sym["W"]["user.cpp"] == ROLE_USE      # tightened
    assert by_sym["W"]["alias.hpp"] == ROLE_DEFINITION  # using
    assert by_sym["PeekSample"]["gen.hpp"] == ROLE_DEFINITION
    assert by_sym["PeekSample"]["call.cpp"] == ROLE_USE
    assert by_sym["sqlite3MallocSize"]["api.h"] == ROLE_DEFINITION
    assert by_sym["UInt64"]["dt.rs"] == ROLE_DEFINITION
    # the return-guard: a call after `return` is never a
    # declarator
    (repo / "ret.cpp").write_text(
        "long f() { return sqlite3MallocSize(p); }\n")
    # the member-FIELD shape: a type word + SYM + ';' (duckdb's
    # use_heap_based_parser class), with the return and
    # assignment guards
    (repo / "field.hpp").write_text(
        "class O {\n    bool use_flag;\n};\n")
    (repo / "ret2.cpp").write_text("return use_flag;\n")
    (repo / "init.cpp").write_text("int x = use_flag;\n")
    sha2 = _commit(repo)
    loc2 = locate_member(repo, sha2, "sqlite3MallocSize")
    by2 = {s.path: s.role for s in loc2.sites}
    assert by2["ret.cpp"] == ROLE_USE
    assert by2["api.h"] == ROLE_DEFINITION
    loc3 = locate_member(repo, sha2, "use_flag")
    by3 = {s.path: s.role for s in loc3.sites}
    assert by3["field.hpp"] == ROLE_DEFINITION
    assert by3["ret2.cpp"] == ROLE_USE       # the return guard
    assert by3["init.cpp"] == ROLE_USE       # the assignment guard
    # THE S30-108b FINDS: the comparison guard (`a > SYM(` is a
    # comparison, `Result> SYM(` a template — no space before
    # the close) and the OUT-OF-LINE function (the return-typed
    # `int Db::connect() {` defines; `Db::connect();`,
    # `Db::iterator it;`, `return Db::connect();` are
    # `;`-terminated uses — the v2 line-start-only shape missed
    # the first and admitted the second)
    (repo / "cmp.cpp").write_text(
        "if (a > sqlite3MallocSize(x)) { g(); }\n")
    (repo / "db.hpp").write_text("    int Db::connect() {\n")
    (repo / "dbcall.cpp").write_text("    Db::connect();\n")
    sha3 = _commit(repo)
    loc4 = locate_member(repo, sha3, "sqlite3MallocSize")
    assert {s.path: s.role for s in loc4.sites}["cmp.cpp"] == ROLE_USE
    loc5 = locate_member(repo, sha3, "Db")
    by5 = {s.path: s.role for s in loc5.sites}
    assert by5["db.hpp"] == ROLE_DEFINITION
    assert by5["dbcall.cpp"] == ROLE_USE


# --- M12-7 slice 3 (S30-109): the cross-file plan builder ---

from capybase.member_lookup import (
    ACTION_ALREADY,
    ACTION_INCLUDE,
    ACTION_MODULE_REF,
    ACTION_NON_HEADER,
    CrossFilePlan,
    cross_file_plan,
)


def test_the_cross_file_plan_actions(tmp_path):
    """The closed v1 action vocabulary over the DEFINITION sites:
    a header site missing from the sides' INCLUDE-UNION takes the
    INCLUDE action (the classic cross-TU repair); a header
    already in ANY side's union is ALREADY_INCLUDED (the member's
    absence is a different cause — the receiver-adaptation hint);
    a non-header site (the definition lives in an implementation
    file) abstains; USE sites are never planned."""
    repo = _repo(tmp_path := __import__("pathlib").Path(
        __import__("tempfile").mkdtemp(prefix="s30-109-", dir=str(tmp_path))))
    (repo / "widget.h").write_text(
        "class GetParseResult {\npublic:\n    int run();\n};\n")
    (repo / "util.py").write_text("def helper():\n    pass\n")
    (repo / "impl.c").write_text(
        "int use_flag;\n")                 # a non-header def
    #                                      # site (the bare
    #                                      # field shape; the
    #                                      # initialized form
    #                                      # is an assignment)
    (repo / "use.cpp").write_text(
        "auto q = GetParseResult();\n")   # a use (never planned)
    sha = _commit(repo)
    from capybase.member_lookup import locate_member
    loc = locate_member(repo, sha, "GetParseResult")
    # the sides carry NO include of widget.h -> INCLUDE
    plan = cross_file_plan(loc, "int main() { return 0; }\n",
                           "int other() { return 1; }\n")
    by = {r.path: r for r in plan.rows}
    assert set(by) == {"widget.h"}
    assert by["widget.h"].action == ACTION_INCLUDE
    assert by["widget.h"].header == "widget.h"
    # a side carrying the include -> ALREADY_INCLUDED
    plan2 = cross_file_plan(
        loc, '#include "widget.h"\nint main() {}\n')
    assert plan2.rows[0].action == ACTION_ALREADY
    # the include-union: the BASE's include counts too
    plan3 = cross_file_plan(
        loc, "int main() {}\n", '#include "widget.h"\nint b() {}\n')
    assert plan3.rows[0].action == ACTION_ALREADY
    # the non-header abstention + the use never planned
    loc_flag = locate_member(repo, sha, "use_flag")
    plan4 = cross_file_plan(loc_flag, "int x() {}\n")
    assert plan4.rows[0].action == ACTION_NON_HEADER
    # THE S30-109b REVIEW: the python/rust MODULE-REF territory —
    # a different arm (import/use), never an #include action
    plan6 = cross_file_plan(locate_member(repo, sha, "helper"),
                            "int x() {}\n")
    assert plan6.rows[0].action == ACTION_MODULE_REF
    loc_use = locate_member(repo, sha, "q")
    plan5 = cross_file_plan(loc_use, "int x() {}\n")
    assert plan5.rows == [] and "no definition sites" in plan5.note
    # the counts honest
    assert plan.counts() == {"include": 1}
    import shutil; shutil.rmtree(tmp_path, ignore_errors=True)


# --- M12-7 slice 4 (S30-110): the acting include edit ---

def test_the_cross_file_rung_fires_and_declines(tmp_path):
    """THE FINAL SEAT: the error-driven multi-file rung — a
    not-declared diagnostic names the symbol; the lookup (over
    the WORKTREE — the built prefix is checked out) locates the
    definition; the plan's INCLUDE rows are applied as include
    inserts. Declines NAMED: no diagnostic, no repo, no located
    definition (the invented class), nothing to insert (the
    header already present)."""
    from capybase.verification import _try_cross_file_includes
    repo = _repo(tmp_path)
    (repo / "widget.h").write_text(
        "class GetParseResult {\npublic:\n    int run();\n};\n")
    (repo / "main.cpp").write_text(
        "#include \"other.h\"\n"
        "auto q = GetParseResult();\n")
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "c")
    whole = '#include "other.h"\n' \
            'auto q = GetParseResult();\n'
    err = "error: 'GetParseResult' was not declared in this scope"
    out = _try_cross_file_includes(whole, err, repo, "main.cpp")
    assert out is not None
    assert '#include "widget.h"' in out
    assert out.index('#include "widget.h"') > \
        out.index('#include "other.h"')
    # the clang shape fires too
    err2 = "error: use of undeclared identifier 'GetParseResult'"
    assert _try_cross_file_includes(
        whole, err2, repo, "main.cpp") == out
    # DECLINES: no diagnostic
    assert _try_cross_file_includes(
        whole, "unrelated", repo, "main.cpp") is None
    # no repo
    assert _try_cross_file_includes(
        whole, err, None, "main.cpp") is None
    # the invented class (nowhere in the repo)
    err3 = "error: 'pCFBundleGetMain' was not declared in this scope"
    assert _try_cross_file_includes(
        whole, err3, repo, "main.cpp") is None
    # nothing to insert (the header already included)
    whole2 = '#include "widget.h"\n' \
             'auto q = GetParseResult();\n'
    assert _try_cross_file_includes(
        whole2, err, repo, "main.cpp") is None


def test_the_include_rung_reads_the_curly_quote_era(tmp_path):
    """gcc and clang under a UTF-8 locale quote the symbol with U+2018/
    U+2019: ‘foo’ was not declared in this scope. The rung's inline
    shapes hard-coded the ASCII quote, so no shape matched, the symbol
    stayed empty and the rung declined on one quote era — the same file
    handles the era three times elsewhere ("both spellings match, or
    none"). The symbol comes from the shared missing-symbol table, which
    matches both eras; the clang undeclared-identifier phrase stays this
    rung's own alternative beside the table (the table carries gcc's
    "'foo' undeclared" only), spelled for both eras."""
    from capybase.verification import _try_cross_file_includes
    repo = _repo(tmp_path)
    (repo / "widget.h").write_text(
        "class GetParseResult {\npublic:\n    int run();\n};\n")
    (repo / "main.cpp").write_text(
        "#include \"other.h\"\n"
        "auto q = GetParseResult();\n")
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "c")
    whole = '#include "other.h"\n' \
            'auto q = GetParseResult();\n'
    curly = ("main.cpp:2:11: error: \u2018GetParseResult\u2019 was not "
             "declared in this scope")
    out = _try_cross_file_includes(whole, curly, repo, "main.cpp")
    assert out is not None
    assert '#include "widget.h"' in out
    # the clang phrase fires in the curly era too
    curly_clang = ("main.cpp:2:11: error: use of undeclared identifier "
                   "\u2018GetParseResult\u2019")
    assert _try_cross_file_includes(
        whole, curly_clang, repo, "main.cpp") == out


def test_the_worktree_lookup_mode(tmp_path):
    """locate_member(sha='') greps the WORKTREE (the ladder's live
    mode — the built prefix is checked out); the rev form pins
    the historical position (the census mode). Both pinned on one
    repo."""
    repo = _repo(tmp_path)
    (repo / "a.h").write_text("struct Q { int x; };\n")
    sha = _commit(repo)
    # the worktree still carries it after the commit
    from capybase.member_lookup import (
        ROLE_DEFINITION,
        locate_member,
    )
    loc = locate_member(repo, "", "Q")
    assert loc.anywhere and \
        loc.sites[0].role == ROLE_DEFINITION
    loc2 = locate_member(repo, sha, "Q")
    assert loc2.anywhere
    # the worktree diverges: remove the file from the worktree
    (repo / "a.h").unlink()
    loc3 = locate_member(repo, "", "Q")
    assert loc3.anywhere is False      # the worktree truth
    assert locate_member(repo, sha, "Q").anywhere  # the rev truth


# --- the rust module-path resolver (S30-113) ---

def _rust_repo(tmp_path):
    repo = tmp_path / "ws"
    crate = repo / "polars-core"
    (crate / "src" / "datatypes").mkdir(parents=True)
    (crate / "Cargo.toml").write_text(
        '[package]\nname = "polars-core"\nversion = "0.1.0"\n')
    (crate / "src" / "lib.rs").write_text(
        "pub mod datatypes;\npub mod frame;\n")
    (crate / "src" / "datatypes" / "mod.rs").write_text(
        "pub mod dtype;\n")
    (crate / "src" / "datatypes" / "dtype.rs").write_text(
        "pub enum UInt64 { X }\n")
    (crate / "src" / "frame.rs").write_text("pub struct F;\n")
    other = repo / "polars-lazy"
    (other / "src").mkdir(parents=True)
    (other / "Cargo.toml").write_text(
        '[package]\nname = "polars-lazy"\n')
    (other / "src" / "lib.rs").write_text("pub fn f() {}\n")
    (crate / "src" / "orphan").mkdir()
    (crate / "src" / "orphan" / "lost.rs").write_text(
        "pub enum Q {}\n")
    return repo


def test_the_rust_use_resolver(tmp_path):
    """S30-113: the module-path resolver — DERIVED BY CONVENTION
    and VERIFIED (every module component's mod declaration checked
    in its parent — the never-invent law; the S30-111 finding
    killed reuse-verbatim, this synthesizes from STRUCTURE and
    refuses when the layout does not check out). Same crate ->
    crate::; a different crate -> the NORMALIZED name (dashes ->
    underscores, rust's extern-crate rule); the unverified chain
    and the non-identifier symbol refuse."""
    from capybase.member_lookup import resolve_use_line
    repo = _rust_repo(tmp_path := __import__("pathlib").Path(
        __import__("tempfile").mkdtemp(prefix="s30-113-", dir=str(tmp_path))))
    # the same-crate nested module
    assert resolve_use_line(
        repo, "polars-core/src/datatypes/dtype.rs",
        "polars-core/src/frame.rs", "UInt64") == \
        "use crate::datatypes::dtype::UInt64;"
    # the cross-crate shape: the dash normalized
    assert resolve_use_line(
        repo, "polars-core/src/datatypes/dtype.rs",
        "polars-lazy/src/lib.rs", "UInt64") == \
        "use polars_core::datatypes::dtype::UInt64;"
    # the declared root module
    assert resolve_use_line(
        repo, "polars-core/src/frame.rs",
        "polars-core/src/lib.rs", "F") == \
        "use crate::frame::F;"
    # THE VERIFICATION REFUSAL: orphan/lost.rs has no mod
    # declaration chain — refused, never invented
    assert resolve_use_line(
        repo, "polars-core/src/orphan/lost.rs",
        "polars-core/src/lib.rs", "Q") is None
    # the non-identifier symbol refused
    assert resolve_use_line(
        repo, "polars-core/src/frame.rs",
        "polars-core/src/lib.rs", "x;y") is None
    # THE mod.rs DEF FORM: a definition at src/m/mod.rs is the
    # module m itself (the S30-113b review's missing shape)
    (repo / "polars-core/src/m").mkdir(exist_ok=True)
    (repo / "polars-core/src/m/mod.rs").write_text(
        "pub struct Inner;\n")
    (repo / "polars-core/src/lib.rs").write_text(
        "pub mod datatypes;\npub mod frame;\npub mod m;\n")
    assert resolve_use_line(
        repo, "polars-core/src/m/mod.rs",
        "polars-core/src/lib.rs", "Inner") == \
        "use crate::m::Inner;"
    # the NON-SRC layouts refused (outside the convention)
    (repo / "polars-core/build.rs").write_text("fn main() {}\n")
    (repo / "polars-core/tests").mkdir(exist_ok=True)
    (repo / "polars-core/tests/t.rs").write_text("use c::*;\n")
    assert resolve_use_line(
        repo, "polars-core/build.rs",
        "polars-core/src/lib.rs", "main") is None
    assert resolve_use_line(
        repo, "polars-core/tests/t.rs",
        "polars-core/src/lib.rs", "t") is None
    import shutil; shutil.rmtree(tmp_path, ignore_errors=True)


# --- S30-114: the acting use edit + the rust rung ---

def test_the_use_placement_law():
    """apply_use_line: after the LAST existing use; when none,
    after the leading META region (inner docs //!, attributes
    #![...], comments — never before them); deduplicated."""
    from capybase.member_lookup import apply_use_line
    w = "//! doc\n#![allow(x)]\n\npub struct A;\nuse b::c;\n"
    out = apply_use_line(w, "use d::e;")
    assert out == ("//! doc\n#![allow(x)]\n\npub struct A;\n"
                   "use b::c;\nuse d::e;\n")
    w2 = "//! doc\n#![allow(x)]\n\npub struct A;\n"
    assert apply_use_line(w2, "use d::e;") == \
        "//! doc\n#![allow(x)]\n\nuse d::e;\npub struct A;\n"
    assert apply_use_line("pub struct A;\n", "use d::e;") == \
        "use d::e;\npub struct A;\n"
    assert apply_use_line(w, "use b::c;") is None  # dedup
    # THE S30-114b REVIEW'S FIX: an OUTER attribute belongs to
    # the first item — the use goes BEFORE the whole item, never
    # between #[derive(Debug)] and its struct (the orphaned
    # attribute was broken output)
    assert apply_use_line(
        "#[derive(Debug)]\nstruct A;\n", "use b::e;") == \
        "use b::e;\n#[derive(Debug)]\nstruct A;\n"


def test_the_rust_use_rung_fires_and_declines(tmp_path):
    """THE RESOLVER'S CONSUMER: a rustc not-found diagnostic
    names the symbol; the lookup finds the .rs definition; the
    resolver derives-and-verifies the use line; the insertion
    applies. Declines NAMED: a non-rust path, no diagnostic, no
    repo, the invented class, the resolver's layout refusal."""
    from capybase.verification import _try_cross_file_use
    repo = _rust_repo(tmp_path)
    # the lookup greps git — the fixture must be a committed repo
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "c")
    # a caller file in the same crate missing the import
    (repo / "polars-core/src/caller.rs").write_text(
        "pub fn go() -> Option<UInt64> { None }\n")
    (repo / "polars-core/src/lib.rs").write_text(
        "pub mod datatypes;\npub mod frame;\npub mod caller;\n")
    err = ("error[E0412]: cannot find type 'UInt64' in this "
           "scope")
    out = _try_cross_file_use(
        "pub fn go() -> Option<UInt64> { None }\n",
        err, repo, "polars-core/src/caller.rs")
    assert out is not None
    assert "use crate::datatypes::dtype::UInt64;" in out
    # the DECLINES
    body = "pub fn go() -> Option<UInt64> { None }\n"
    assert _try_cross_file_use(body, err, repo,
                               "main.cpp") is None   # non-rust
    assert _try_cross_file_use(body, "unrelated", repo,
                               "polars-core/src/caller.rs") is None
    assert _try_cross_file_use(body, err, None,
                               "polars-core/src/caller.rs") is None
    invented = "error: cannot find type 'NoSuchThing' in this scope"
    assert _try_cross_file_use(body, invented, repo,
                               "polars-core/src/caller.rs") is None
    # the resolver's layout refusal: the orphan chain
    (repo / "polars-core/src/orphan").mkdir(exist_ok=True)
    (repo / "polars-core/src/orphan/lost.rs").write_text(
        "pub enum Q {}\n")
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "c2")
    err_q = "error: cannot find type 'Q' in this scope"
    assert _try_cross_file_use(body, err_q, repo,
                               "polars-core/src/caller.rs") is None


def test_the_variant_aware_path(tmp_path):
    """S30-116: THE VARIANT-AWARE RESOLVER PATH — a variant-shaped
        definition needs its ENUM in the use line (`use ...::Enum::Sym;`;
        the bare form dies E0432 — the S30-115b probe). The container by
        a bounded backward scan: all variant kinds, the NEAREST enum (two
        enums in one file), the non-variant exclusions, the bound, the
        unreadable file, and the rung's enum-qualified emission."""
    # (RR53-07: the narrative above was the first statement AFTER the
    # try: — a bare evaluated-and-discarded expression, __doc__ None;
    # it is the function docstring now)
    import shutil
    try:  # RR46-16: the RR44-23 shape — no /tmp leak on failure
        from capybase.member_lookup import variant_enum_name
        from capybase.verification import _try_cross_file_use
        repo = _rust_repo(scratch := __import__("pathlib").Path(
            __import__("tempfile").mkdtemp(prefix="s30-116-", dir=str(tmp_path))))
        # the lookup greps git — the fixture must be a committed repo
        _git(repo, "init", "-q", "-b", "main")
        crate = repo / "polars-core"
        (crate / "src/datatypes/dtype.rs").write_text(
            "pub enum DataType {\n"
            "    UInt64(u64),\n"
            "    Plain,\n"
            "    Ref { x: u8 },\n"
            "    Multi(\n"
            "        u64,\n"
            "    ),\n"
            "}\n\n"
            "pub enum Other {\n"
            "    V1,\n"
            "}\n")
        _git(repo, "add", "-A")
        _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
             "commit", "-qm", "c9")
        p = "polars-core/src/datatypes/dtype.rs"
        assert variant_enum_name(repo, p, "UInt64") == "DataType"
        assert variant_enum_name(repo, p, "Plain") == "DataType"
        assert variant_enum_name(repo, p, "Ref") == "DataType"
        assert variant_enum_name(repo, p, "Multi") == "DataType"
        # the NEAREST backward enum — V1 belongs to Other, not DataType
        assert variant_enum_name(repo, p, "V1") == "Other"
        # the NON-VARIANT exclusions: the enum itself, an absent symbol
        assert variant_enum_name(repo, p, "DataType") is None
        assert variant_enum_name(repo, p, "Missing") is None
        # the BOUND: a variant 210 filler lines below its enum refuses;
        # 150 lines still finds it
        (crate / "src/far.rs").write_text(
            "pub enum Top {\n" + "    // filler\n" * 210 + "    V,\n}\n")
        (crate / "src/near.rs").write_text(
            "pub enum Top {\n" + "    // filler\n" * 150 + "    V,\n}\n")
        _git(repo, "add", "-A")
        _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
             "commit", "-qm", "c10")
        assert variant_enum_name(
            repo, "polars-core/src/far.rs", "V") is None
        assert variant_enum_name(
            repo, "polars-core/src/near.rs", "V") == "Top"
        # the unreadable file
        assert variant_enum_name(
            repo, "polars-core/src/nope.rs", "V") is None
        # THE RUNG'S EMISSION — enum-qualified (the straight-quote era
        # message keeps the era-compat coverage; the backticked live
        # rendering is pinned by the real-cargo E2E)
        body = "pub fn go() { let _x = UInt64(1); }\n"
        err = ("error[E0425]: cannot find function 'UInt64' in this "
               "scope")
        out = _try_cross_file_use(body, err, repo,
                                  "polars-core/src/frame.rs")
        assert out is not None
        assert "use crate::datatypes::dtype::DataType::UInt64;" in out
        # and the NON-variant symbol still emits the plain form
        err_enum = "error[E0412]: cannot find type 'F' in this scope"
        out2 = _try_cross_file_use(
            "pub fn g() -> F { todo!() }\n", err_enum, repo,
            "polars-core/src/lib.rs")
        assert out2 is not None
        assert "use crate::frame::F;" in out2
        # S30-116b: THE CLASSIFIER GAP — unit and struct variants are
        # DEFINITIONS too (the probe: locate_member previously admitted
        # only the tuple form, so these never reached the variant seat)
        from capybase.member_lookup import locate_member
        for sym in ("Plain", "Ref"):
            loc = locate_member(
                repo, "", sym,
                conflict_path="polars-core/src/lib.rs", max_files=20)
            defs = [x for x in loc.sites if x.role == "definition"]
            assert defs and defs[0].path.endswith("dtype.rs"), (
                f"{sym} must classify as a definition")
        err_unit = "error: cannot find value 'Plain' in this scope"
        out3 = _try_cross_file_use(
            "pub fn go() { let _ = Plain; }\n", err_unit, repo,
            "polars-core/src/frame.rs")
        assert out3 is not None
        assert "use crate::datatypes::dtype::DataType::Plain;" in out3
        err_struct = "error: cannot find type 'Ref' in this scope"
        out4 = _try_cross_file_use(
            "pub fn go() -> Ref { todo!() }\n", err_struct, repo,
            "polars-core/src/frame.rs")
        assert out4 is not None
        assert "use crate::datatypes::dtype::DataType::Ref;" in out4
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def test_the_include_union_exact_match_boundary(tmp_path):
    """S30-123: THE EXACT-MATCH BOUNDARY'S SAFE CORE — the union
        and the acting dedup compare over NORMALIZED inner paths in
        EITHER bracket form ('.' segments and repeated slashes
        collapse): an '#include <h>' suppresses the '"h"' insert, an
        'a/./b.h' variant equals 'a/b.h'. THE SUFFIX TEMPTATION
        REFUSED, pinned: a shorter path sharing a suffix ('util.h'
        vs 'src/util.h') is NOT equal — the INCLUDE-default (a
        redundant but compiling insert) stays the safe direction."""
    # (RR53-07: the narrative above was the first statement AFTER the
    # try: — a bare evaluated-and-discarded expression, __doc__ None)
    import shutil
    try:  # RR46-16: the RR44-23 shape — no /tmp leak on failure
        from capybase.member_lookup import (
            ACTION_ALREADY,
            ACTION_INCLUDE,
            apply_include_rows,
            cross_file_plan,
            locate_member,
        )
        repo = _repo(scratch := __import__("pathlib").Path(
            __import__("tempfile").mkdtemp(prefix="s30-123-", dir=str(tmp_path))))
        (repo / "widget.h").write_text(
            "class GetParseResult {\npublic:\n    int run();\n};\n")
        sha = _commit(repo)
        loc = locate_member(repo, sha, "GetParseResult")
        # the ANGLE form in a side -> ALREADY (bracket-blind compare)
        plan = cross_file_plan(
            loc, "#include <widget.h>\nint main() {}\n")
        assert plan.rows[0].action == ACTION_ALREADY
        # a '.'-segment variant in a side -> ALREADY (normalized)
        plan2 = cross_file_plan(
            loc, '#include "./widget.h"\nint main() {}\n')
        assert plan2.rows[0].action == ACTION_ALREADY
        # THE SUFFIX TEMPTATION REFUSED: a bare basename (a DIFFERENT
        # path — possibly a different header) is NOT equal -> INCLUDE
        plan3 = cross_file_plan(
            loc, '#include "widget.h.old"\nint main() {}\n',
            '#include "get/widget.h"\nint other() {}\n')
        assert plan3.rows[0].action == ACTION_INCLUDE
        # the acting dedup: the angle form present -> no '"h"' insert
        assert apply_include_rows(
            "#include <widget.h>\nint main() {}\n", ["widget.h"]) is None
        # the '.'-segment variant present -> no insert
        assert apply_include_rows(
            '#include "./widget.h"\nint main() {}\n',
            ["widget.h"]) is None
        # the plain case still inserts (the unchanged behavior)
        out = apply_include_rows(
            '#include "other.h"\nint main() {}\n', ["widget.h"])
        assert out is not None and '#include "widget.h"' in out
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def test_the_normalization_edges_are_decisions():
    """S30-123b: THE TWO EDGES, pinned as decisions — the leading
    slash strips (an absolute include and its relative text
    compare equal: the accepted side effect; a shadowing pair
    would be pathological and the failure direction is a skipped
    redundant insert); the '..' segment does NOT resolve
    ('x/../y.h' is NOT 'y.h' — resolving it would recreate the
    suffix-style false-equal across different roots; the
    conservative compare keeps the INCLUDE-default)."""
    from capybase.member_lookup import _norm_include_path as n
    assert n("/usr/x.h") == n("usr/x.h")
    assert n("x/../y.h") != n("y.h")
    assert n("a//b.h") == n("a/b.h")


def test_the_include_form_derivation(tmp_path):
    """S30-124: THE FORM-DERIVATION (the corpus-measured note,
    built) — the repo's own include lines are the convention's
    evidence: the SHORTEST observed text referencing the header
    wins (the corpus distribution: repo-relative is the
    convention for only 7% of include lines); the verbatim site
    path when no evidence; a wrong suffix match is impossible to
    confuse with suppression — the derived text only ever feeds
    an insert the reparse verifies."""
    from capybase.member_lookup import observed_include_form
    repo = tmp_path / "ws"
    (repo / "src" / "util").mkdir(parents=True)
    (repo / "src" / "util" / "widget.h").write_text(
        "class W {};\n")
    # the repo's convention: an include-root form and a LONGER
    # form both observed -> the SHORTEST wins
    (repo / "a.cc").write_text(
        '#include "util/widget.h"\nint x;\n')
    (repo / "b.cc").write_text(
        '#include "src/util/widget.h"\nint y;\n')
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "c")
    assert observed_include_form(
        repo, "src/util/widget.h") == "util/widget.h"
    # no evidence -> the verbatim site path (the reparse resolves)
    (repo / "lonely.h").write_text("int l;\n")
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "c2")
    assert observed_include_form(repo, "lonely.h") == "lonely.h"
    # a DIFFERENT header sharing the basename is not evidence
    (repo / "other").mkdir()
    (repo / "other" / "widget.h").write_text("int w;\n")
    (repo / "c.cc").write_text('#include "other/widget.h"\n')
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "c3")
    # 'other/widget.h' does not reference src/util/widget.h (the
    # endswith rule fails) -> the earlier evidence still wins
    assert observed_include_form(
        repo, "src/util/widget.h") == "util/widget.h"


def test_the_derivation_resolution_guard(tmp_path):
    """S30-124b: THE RESOLUTION GUARD — a derived form is
    admitted only when it resolves to THE SAME header under the
    verifier's include model (-I repo_root, then the file's dir).
    The unguarded failure was a DEADLOCK, not a mis-text: a
    shadowing include line referencing a DIFFERENT same-suffix
    file would fail the reparse, the error would stand, and the
    rung would re-derive the same wrong form on every re-fire —
    effective suppression, with the always-resolving verbatim
    form never getting its chance."""
    from capybase.member_lookup import (
        include_form_resolves, observed_include_form)
    # a repo where 'util/widget.h' observed in the worktree
    # references a DIFFERENT file than src/util/widget.h
    repo = tmp_path / "ws"
    (repo / "src" / "util").mkdir(parents=True)
    (repo / "src" / "util" / "widget.h").write_text("class W {};\n")
    (repo / "third_party" / "util").mkdir(parents=True)
    (repo / "third_party" / "util" / "widget.h").write_text(
        "class OTHER {};\n")
    # the includer sits under third_party/ — ITS 'util/widget.h'
    # resolves to the OTHER file
    (repo / "third_party" / "a.cc").write_text(
        '#include "util/widget.h"\n')
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "c")
    # the derivation still OBSERVES the form (evidence exists)...
    assert observed_include_form(
        repo, "src/util/widget.h") == "util/widget.h"
    # ...but the GUARD rejects it for an includer where that form
    # resolves to the other file
    assert not include_form_resolves(
        repo, "third_party/a.cc", "util/widget.h",
        "src/util/widget.h")
    # and admits it for an includer where it resolves correctly
    # (repo_root first in the -I order: util/widget.h does not
    # exist at the root, then the file's own dir — src/ resolves
    # it to the right header)
    assert include_form_resolves(
        repo, "src/main.cc", "util/widget.h", "src/util/widget.h")
    # the exact-form identity always resolves
    assert include_form_resolves(
        repo, "anywhere.cc", "src/util/widget.h",
        "src/util/widget.h")


def test_the_cross_file_rung_guards_the_derived_form(tmp_path):
    """S30-124b at the RUNG level — the derived include TEXT is
    admitted only when it resolves to the same header under the
    verifier's include model: a shadowing observed form (an
    includer whose 'util/widget.h' is a DIFFERENT file) falls
    back to the verbatim site path; an includer where the form
    resolves correctly gets the convention form."""
    from capybase.verification import _try_cross_file_includes
    repo = _repo(tmp_path)
    (repo / "src" / "util").mkdir(parents=True, exist_ok=True)
    (repo / "src" / "util" / "widget.h").write_text(
        "class GetParseResult {\npublic:\n    int run();\n};\n")
    (repo / "third_party" / "util").mkdir(parents=True,
                                          exist_ok=True)
    (repo / "third_party" / "util" / "widget.h").write_text(
        "class OTHER {};\n")
    # the observed form references the OTHER file
    (repo / "third_party" / "inc.cc").write_text(
        '#include "util/widget.h"\n')
    (repo / "third_party" / "app.cc").write_text(
        '#include "other.h"\nauto q = GetParseResult();\n')
    (repo / "src" / "app2.cc").write_text(
        '#include "other.h"\nauto q = GetParseResult();\n')
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "c")
    whole = '#include "other.h"\nauto q = GetParseResult();\n'
    err = "error: 'GetParseResult' was not declared in this scope"
    # the shadowed includer: VERBATIM (the guard rejected the form)
    out = _try_cross_file_includes(
        whole, err, repo, "third_party/app.cc")
    assert out is not None
    assert '#include "src/util/widget.h"' in out
    assert '"util/widget.h"' not in out
    # the resolving includer: the CONVENTION form (derived)
    out2 = _try_cross_file_includes(
        whole, err, repo, "src/app2.cc")
    assert out2 is not None
    assert '#include "util/widget.h"' in out2
    assert '"src/util/widget.h"' not in out2


def test_rr16_54_disposition_freeze_the_suffix_temptation_stays_refused(tmp_path):
    """RR16-54 DISPOSITIONED REJECTED (frozen law): the S30-123
    exact-match boundary deliberately refuses the suffix temptation
    — a bare basename sharing a suffix with the repository-relative
    header path is NOT the same header (a different root's
    same-name header silently breaks the build when wrongly read as
    'already included'); the INCLUDE-default (a redundant but
    compiling insert, guarded by include guards) is the safe
    direction. The full boundary pin lives above
    (test_the_include_union_exact_match_boundary); this freeze
    states it under RR16-54's ID for the round's sweep."""
    from capybase.member_lookup import (
        ACTION_INCLUDE, cross_file_plan, locate_member,
    )
    import subprocess
    from pathlib import Path
    import tempfile
    repo = Path(tempfile.mkdtemp(prefix="rr16-54-", dir=str(tmp_path)))
    def git(*a):
        subprocess.run(["git", "-C", str(repo), *a], check=True,
                       capture_output=True, text=True)
    git("init", "-q", "-b", "main")
    git("config", "user.email", "t@t")
    git("config", "user.name", "t")
    (repo / "widget.h").write_text(
        "class GetParseResult {\npublic:\n    int run();\n};\n")
    (repo / "get").mkdir()
    (repo / "get" / "widget.h").write_text("// different header\n")
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-qm", "c"],
                   check=True)
    sha = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"],
                         capture_output=True, text=True).stdout.strip()
    loc = locate_member(repo, sha, "GetParseResult")
    # a same-suffix DIFFERENT path is not the header -> INCLUDE
    plan = cross_file_plan(
        loc, '#include "get/widget.h"\nint main() {}\n')
    assert plan.rows[0].action == ACTION_INCLUDE
    import shutil
    shutil.rmtree(repo)


def test_rr17_40_grouped_uses_and_masked_braces_place_the_use():
    """RR17-40 (fails pre-fix, both legs): (1) a GROUPED use
    (use std::{ ... };) opens on a line with no ';' and closes on
    '};' with no 'use ' prefix — the single-line detector never saw
    it, so a grouped-only file inserted the new use ABOVE the
    imports and a single-then-grouped file spliced MID-IMPORTS
    before the group; (2) raw brace counting let a string literal's
    unbalanced '{' skew depth permanently, suppressing every later
    use detection. Detection now runs on the masked text (strings,
    comments — so a commented-out use no longer counts either) and
    the block spans opener-to-depth-0-';'. pub use rides too."""
    from capybase.member_lookup import apply_use_line

    # leg 1a: grouped-only — after the block, never above it
    grouped = "use std::{\n    sync::Arc,\n};\n\nfn main() {}\n"
    out = apply_use_line(grouped, "use crate::foo::Bar;")
    assert out.index("};") < out.index("use crate::foo::Bar;")

    # leg 1b: single then grouped — the import block's END
    mixed = "use a::b;\nuse std::{\n    c::d,\n};\nfn f() {}\n"
    out2 = apply_use_line(mixed, "use x::y;")
    assert out2.index("};") < out2.index("use x::y;")

    # nested single-line group
    one = "use std::{collections::HashMap};\nfn f() {}\n"
    out3 = apply_use_line(one, "use x::y;")
    assert out3.splitlines()[1] == "use x::y;"

    # leg 2: an unbalanced brace in a string no longer suppresses
    skewed = 'let s = "{";\nuse std::io;\n'
    out4 = apply_use_line(skewed, "use crate::x::Y;")
    assert out4.splitlines() == ['let s = "{";', "use std::io;",
                                 "use crate::x::Y;"]

    # a commented-out use is not an import item
    commented = "// use old::thing;\nfn f() { let x = 1; }\n"
    out5 = apply_use_line(commented, "use new::thing;")
    assert out5.splitlines()[1] == "use new::thing;"

    # pub use rides the same law
    pub = "pub use a::b;\nfn f() {}\n"
    out6 = apply_use_line(pub, "use c::d;")
    assert out6.splitlines() == ["pub use a::b;", "use c::d;",
                                 "fn f() {}"]


def test_rr21_53_git_is_bounded_and_timeout_tolerant(tmp_path):
    """RR21-53 (CALIBRATED against the live code): the report quotes
    a timeout=15 form whose TimeoutExpired CRASHED locate_member —
    the LIVE _git ran with NO timeout at all (an indefinitely
    hanging git grep on a disk-thrashing monorepo froze the whole
    unattended rebase — worse than the crash). _git is bounded AND
    tolerant now: a timeout/OSError returns the synthetic failed
    CompletedProcess (rc 124, the conventional timeout code) that
    every caller's rc!=0 path already handles — the honest empty,
    per locate_member's own contract ('never a crash, never a
    guess')."""
    import subprocess as sp
    from capybase.member_lookup import _git, locate_member
    # a command that exceeds the bound: synthetic rc 124, no raise
    # RR43-33 (RF-887): the fake ASSERTS the timeout before raising —
    # the old fake raised whether or not a timeout was passed, so the
    # exact hang RR21-53 describes satisfied all three asserts; the
    # dead `if False else None` line is gone
    import capybase.member_lookup as ML
    def _slow_run(cmd, **kw):
        assert kw.get("timeout") is not None, (
            "the _git seat must pass a timeout (RR21-53)")
        raise sp.TimeoutExpired(cmd, 15)
    orig = ML.subprocess.run
    ML.subprocess.run = _slow_run
    try:
        r = _git(tmp_path, "grep", "-l", "x")
    finally:
        ML.subprocess.run = orig
    assert r.returncode == 124
    assert r.stdout == b""
    assert b"failed" in r.stderr
    # and locate_member rides the rc!=0 note path, never raising
    repo = tmp_path / "r"
    repo.mkdir()
    import subprocess as _sp
    _sp.run(["git", "-C", str(repo), "init", "-q", "-b", "main"],
            capture_output=True)
    ML.subprocess.run = _slow_run
    try:
        loc = locate_member(repo, "", "SomeSym")
    finally:
        ML.subprocess.run = orig
    assert not loc.sites and loc.conflict_file_hits == 0
    assert "grep failed" in loc.note


def test_rr21_59_binary_crate_and_deep_modern_layout():
    """RR21-59 (both victims fail pre-fix, live-probed): the root
    candidate list was [src/lib.rs] ONLY — every pure-binary crate
    (no lib.rs to read) refused its own `use crate::...;` — and the
    parent's .rs-file variant was gated `len(prefix) == 1`, rejecting
    the Rust 2018 layout below depth 1 (src/engine/parser.rs declaring
    mod lexer;) against _chain_verified's own docstring ('the parent's
    .rs file', no depth limit). The orphan refusal law is untouched."""
    import shutil
    import tempfile
    from pathlib import Path
    from capybase.member_lookup import resolve_use_line
    base = Path(tempfile.mkdtemp(prefix="rr21-59-"))
    try:
        # victim 1: the pure-binary crate (main.rs is the crate root)
        binroot = base / "bin-crate"
        (binroot / "src").mkdir(parents=True)
        (binroot / "Cargo.toml").write_text(
            '[package]\nname = "cli-tool"\n')
        (binroot / "src" / "main.rs").write_text(
            "mod config;\nfn main() {}\n")
        (binroot / "src" / "config.rs").write_text(
            "pub struct Args;\n")
        assert resolve_use_line(
            str(base), "bin-crate/src/config.rs",
            "bin-crate/src/main.rs", "Args") == \
            "use crate::config::Args;"
        # victim 2: the modern layout at depth 2 (no mod.rs anywhere)
        deep = base / "deep-crate"
        (deep / "src" / "engine" / "parser").mkdir(parents=True)
        (deep / "Cargo.toml").write_text('[package]\nname = "deep"\n')
        (deep / "src" / "lib.rs").write_text("pub mod engine;\n")
        (deep / "src" / "engine.rs").write_text("pub mod parser;\n")
        (deep / "src" / "engine" / "parser.rs").write_text(
            "pub mod lexer;\n")
        (deep / "src" / "engine" / "parser" / "lexer.rs").write_text(
            "pub struct Token;\n")
        assert resolve_use_line(
            str(base), "deep-crate/src/engine/parser/lexer.rs",
            "deep-crate/src/lib.rs", "Token") == \
            "use crate::engine::parser::lexer::Token;"
        # controls (green both sides): the never-invent law still
        # refuses — an undeclared module chain invents nothing
        (deep / "src" / "orphan").mkdir()
        (deep / "src" / "orphan" / "lost.rs").write_text(
            "pub struct Lost;\n")
        assert resolve_use_line(
            str(base), "deep-crate/src/orphan/lost.rs",
            "deep-crate/src/lib.rs", "Lost") is None
        # a crate with NEITHER root file cannot verify anything
        empty = base / "empty-crate"
        (empty / "src").mkdir(parents=True)
        (empty / "Cargo.toml").write_text('[package]\nname = "e"\n')
        (empty / "src" / "config.rs").write_text("pub struct X;\n")
        assert resolve_use_line(
            str(base), "empty-crate/src/config.rs",
            "empty-crate/src/config.rs", "X") is None
    finally:
        shutil.rmtree(base, ignore_errors=True)


def test_rr24_43_same_named_sibling_files_are_not_the_conflict_file(tmp_path):
    """RR24-43 (fails pre-fix): the conflict-file exclusion matched
    by SUFFIX (f.endswith("/" + conflict_path)) — a conflict in
    src/main.rs discarded every sibling crate's same-named file
    (crates/core/src/main.rs, vendor/lib/src/main.rs), `others`
    went empty, and the symbol's definition elsewhere in the repo
    was unfindable. EXACT match after normalization (the module's
    own S30-123 doctrine: a shared suffix can be a DIFFERENT
    file)."""
    repo = _repo(tmp_path)
    (repo / "src").mkdir()
    (repo / "src" / "main.rs").write_text("fn Token() {\n}\n")
    core = repo / "vendor" / "lib" / "src"
    core.mkdir(parents=True)
    (core / "main.rs").write_text(
        "pub struct Token {\n    pub v: u32,\n}\n")
    sha = _commit(repo)
    loc = locate_member(repo, sha, "Token",
                        conflict_path="src/main.rs")
    # the conflict file's OWN hit is excluded (counted as premise)
    assert loc.conflict_file_hits == 1
    # the sibling crate's same-named file SURVIVES and carries the
    # definition
    paths = [d.path for d in loc.definitions]
    assert "vendor/lib/src/main.rs" in paths
    assert "src/main.rs" not in paths


def test_rr24_44_injected_imports_speak_the_files_line_convention():
    """RR24-44 (fails pre-fix): apply_include_rows and
    apply_use_line built their inserted lines without the CR a
    CRLF file carries on every pre-existing line — one injected
    row shipped mixed endings (safecrlf/verification gates).
    Both insertion paths (after the import block, and after the
    meta region when no uses exist) take the file's convention."""
    from capybase.member_lookup import apply_include_rows, apply_use_line

    # CRLF victims: every line CRLF after the insert
    c = apply_include_rows(
        "#include <stdio.h>\r\nint main() { return 0; }\r\n",
        ["foo.h"])
    assert c == ("#include <stdio.h>\r\n#include \"foo.h\"\r\n"
                 "int main() { return 0; }\r\n")
    r = apply_use_line("use std::fmt;\r\nfn main() {}\r\n",
                       "use crate::bar;")
    assert r == "use std::fmt;\r\nuse crate::bar;\r\nfn main() {}\r\n"
    meta = apply_use_line("// header\r\nfn main() {}\r\n",
                          "use crate::bar;")
    assert meta == "// header\r\nuse crate::bar;\r\nfn main() {}\r\n"

    # LF controls: byte-identical to today's renders
    assert apply_include_rows(
        "#include <stdio.h>\nint main() {}\n", ["foo.h"]) == \
        "#include <stdio.h>\n#include \"foo.h\"\nint main() {}\n"
    assert apply_use_line(
        "use std::fmt;\nfn main() {}\n", "use crate::bar;") == \
        "use std::fmt;\nuse crate::bar;\nfn main() {}\n"


def test_a_form_feed_in_a_comment_does_not_hide_the_include_below_it():
    """cross_file_plan scanned each side's include lines with a loop of its
    own over splitlines(). A form feed inside a comment above the include
    ended a raw line that the masked copy did not have; the two lists slid
    apart under the zip, the include was lost, and a header the side
    already carried was planned as one to insert. The scan is
    _included_paths now, on the newline alone."""
    from capybase.member_lookup import (
        ACTION_ALREADY,
        ACTION_INCLUDE,
        ROLE_DEFINITION,
        MemberLocation,
        MemberSite,
        _included_paths,
        cross_file_plan,
    )
    loc = MemberLocation(symbol="Widget", sites=[
        MemberSite(path="widget.h", role=ROLE_DEFINITION,
                   line="class Widget {")])
    side = "/* page\x0cbreak */\n#include \"widget.h\"\nint main() {}\n"
    assert _included_paths(side) == {"widget.h"}
    plan = cross_file_plan(loc, side)
    assert plan.rows[0].action == ACTION_ALREADY
    # a header the side does not carry is still one to include
    assert cross_file_plan(loc, "int main() {}\n").rows[0].action == ACTION_INCLUDE


def test_a_header_is_a_header_whatever_its_case():
    """The header-suffix law has one home, ``is_header_path``, and it folds
    case: ``inc/Foo.HPP`` is a header to the catalog. The cross-file plan
    spelled the law again by hand, case-sensitively, and answered
    NON_HEADER for the same path — the rung declined the include it exists
    to propose. The plan reads the predicate now, plus its own ``.inc``
    delta."""
    from types import SimpleNamespace as NS

    from capybase.member_lookup import (
        ACTION_INCLUDE,
        ACTION_NON_HEADER,
        cross_file_plan,
    )

    sides = ("int main() { return 0; }\n",)
    for path in ("inc/Foo.HPP", "inc/Foo.H", "inc/Gen.Hh", "inc/Gen.Hxx",
                 "inc/legacy.inc"):
        site = NS(path=path, role="decl", line=3)
        plan = cross_file_plan(NS(definitions=[site]), *sides)
        assert plan.rows[0].action == ACTION_INCLUDE, (path, plan.rows[0].action)
    for path in ("src/impl.C", "src/gen.CC"):
        site = NS(path=path, role="decl", line=3)
        plan = cross_file_plan(NS(definitions=[site]), *sides)
        assert plan.rows[0].action == ACTION_NON_HEADER, path
