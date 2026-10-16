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
    ROLE_CONFLICT_FILE,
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


def test_the_cross_file_plan_actions():
    """The closed v1 action vocabulary over the DEFINITION sites:
    a header site missing from the sides' INCLUDE-UNION takes the
    INCLUDE action (the classic cross-TU repair); a header
    already in ANY side's union is ALREADY_INCLUDED (the member's
    absence is a different cause — the receiver-adaptation hint);
    a non-header site (the definition lives in an implementation
    file) abstains; USE sites are never planned."""
    repo = _repo(tmp_path := __import__("pathlib").Path(
        __import__("tempfile").mkdtemp(prefix="s30-109-")))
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
