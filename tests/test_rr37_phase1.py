"""REVIEW-REPORT-25 (Round 37) Phase 1 pins."""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from pathlib import Path
from types import SimpleNamespace

from capybase.cleanup import (
    _owned_worktrees,
    _unfinished_capybase_session,
    clean_capybase_state,
)
from capybase.git_backend import GitBackend


def _g(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), "-c", "user.email=t@t", "-c", "user.name=t",
         *args], check=True, capture_output=True, text=True).stdout


def _git_repo(path: Path) -> Path:
    path.mkdir(parents=True)
    _g(path, "init", "-q", "-b", "main")
    (path / "f.txt").write_text("x\n")
    _g(path, "add", "-A")
    _g(path, "commit", "-q", "-m", "base")
    return path


class _PorcelainGit:
    """A GitBackend stand-in whose ``worktree list --porcelain`` is
    scripted (the verifier's probe form): the ownership predicate is
    driven on paths that never touch the disk."""

    def __init__(self, records: list[tuple[str, str]]) -> None:
        lines: list[str] = []
        for wt, branch in records:
            lines += [f"worktree {wt}",
                      f"branch {branch}" if branch else "detached", ""]
        self._out = "\n".join(lines)

    def _run_ok(self, args, what=None):  # noqa: ARG002
        return self._out


# ── RR37-01: capybase clean's worktree ownership ─────────────────────

def test_rr37_01_user_named_trees_outside_placement_are_not_owned(tmp_path):
    """The report's probe (red pre-fix: the first three were owned by
    the segment-boundary leg / the string-prefix tempdir test — the
    very /home/x/capybase-candidate-experiment s27-85/86 name as
    protected)."""
    repo = tmp_path / "repo"
    repo.mkdir()
    victims = ["/home/x/capybase-candidate-experiment",
               "/home/x/work/capybase-dryrun-notes",
               "/tmpfoo/capybase-candidate-mine",
               "/home/x/my-capybase-candidate-x"]
    git = _PorcelainGit(
        [(str(repo), "refs/heads/main")]
        + [(v, f"refs/heads/user/b{i}") for i, v in enumerate(victims)])
    assert _owned_worktrees(git, repo) == []


def test_rr37_01_clean_keeps_a_user_tree_named_like_capybase(
        tmp_path, monkeypatch):
    """End to end through the CLI's seat (red pre-fix: `git worktree
    remove --force --force` destroyed the tree, uncommitted work
    included). The tempdir is relocated so the user's tree lies outside
    every capybase root, as a home-directory checkout does."""
    faketmp = tmp_path / "faketmp"
    faketmp.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(faketmp))
    repo = _git_repo(tmp_path / "repo")
    user = tmp_path / "home" / "capybase-candidate-experiment"
    _g(repo, "worktree", "add", "-q", "-b", "feature/exp", str(user))
    (user / "wip.txt").write_text("uncommitted work\n")
    report = clean_capybase_state(repo)
    assert not report.refused
    assert report.worktrees == []
    assert (user / "wip.txt").read_text() == "uncommitted work\n"


def test_rr37_01_capybase_placed_trees_stay_owned(tmp_path, monkeypatch):
    """Controls (green both sides): a futureprobe tree under the run's
    state dir (owned by placement alone — the tempdir is relocated
    away from it) and a legacy tempdir leftover on a NON-capybase
    branch (owned by name + tempdir placement, not the branch leg)."""
    faketmp = tmp_path / "faketmp"
    faketmp.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(faketmp))
    repo = _git_repo(tmp_path / "repo")
    probe = (repo / ".rebase-agent" / "probe-wt" / "s1"
             / "capybase-futureprobe-abc")
    _g(repo, "worktree", "add", "-q", "--detach", str(probe))
    legacy = Path(tempfile.mkdtemp(prefix="capybase-candidate-"))
    legacy.rmdir()
    _g(repo, "worktree", "add", "-q", "-b", "feature/legacy", str(legacy))
    owned = _owned_worktrees(GitBackend(repo), repo)
    assert owned == sorted([str(probe.resolve()), str(legacy.resolve())])


def test_rr37_01_relative_gitdir_pointers(tmp_path):
    """Leg (b), both directions of a RELATIVE pointer
    (worktree.useRelativePaths). Red pre-fix: invoked from a linked
    tree whose .git names a relative gitdir, the hand-parsed main root
    was cwd-relative and the admin scan saw nothing; and a relative
    ADMIN gitdir resolved against the process cwd — a capybase
    leftover's path came back as a nonexistent root-level directory
    (the later `worktree remove` would fail on it)."""
    repo = _git_repo(tmp_path / "main")
    linked = tmp_path / "linked"
    _g(repo, "worktree", "add", "-q", "--relative-paths",
       "-b", "wt-branch", str(linked))
    assert (linked / ".git").read_text().startswith("gitdir: ../")
    left = Path(tempfile.mkdtemp(prefix="capybase-candidate-"))
    left.rmdir()
    try:
        _g(repo, "worktree", "add", "-q", "--relative-paths", "--detach",
           str(left))
        admin = repo / ".git" / "worktrees" / left.name
        assert not Path((admin / "gitdir").read_text().strip()).is_absolute()
        # Signal 1 scripted empty: only the admin scan can see the tree
        only_main = _PorcelainGit([(str(repo), "refs/heads/main")])
        expected = [str(left.resolve())]
        assert _owned_worktrees(only_main, linked) == expected
        assert _owned_worktrees(only_main, repo) == expected
    finally:
        _g(repo, "worktree", "remove", "--force", "--force", str(left))
        shutil.rmtree(left, ignore_errors=True)


def test_rr37_01_invoking_tree_keeps_its_immunity_in_the_admin_scan(
        tmp_path):
    """RR20-08's law ('cleanup never removes the tree it is running
    from') held in Signal 1 only. Red pre-fix: clean invoked from a
    capybase candidate tree owned that very tree through its admin
    entry and would force-remove its own working directory."""
    repo = _git_repo(tmp_path / "main")
    inv = Path(tempfile.mkdtemp(prefix="capybase-candidate-"))
    inv.rmdir()
    try:
        _g(repo, "worktree", "add", "-q", "-b", "capybase/candidate/x@1",
           str(inv))
        assert str(inv.resolve()) not in _owned_worktrees(
            GitBackend(repo), inv)
        # the same tree is still swept when clean runs from main
        assert str(inv.resolve()) in _owned_worktrees(GitBackend(repo), repo)
    finally:
        _g(repo, "worktree", "remove", "--force", "--force", str(inv))
        shutil.rmtree(inv, ignore_errors=True)


def test_rr37_01_non_object_journal_last_line_reads_unfinished(tmp_path):
    """Leg (c), red pre-fix: json.loads('null').get raised
    AttributeError out of clean (the CLI catches GitError only)."""
    for i, tail in enumerate(("null", "42", '["x"]')):
        repo = tmp_path / f"r{i}"
        d = repo / ".rebase-agent" / "sessions" / f"s{i}"
        d.mkdir(parents=True)
        (d / "journal.jsonl").write_text(
            json.dumps({"event_type": "session_started"}) + "\n" + tail + "\n")
        got = _unfinished_capybase_session(repo)
        assert got is not None and got[0] == f"s{i}"


# ── RR37-54: the Family-B scan's string decisions ────────────────────

def _units(src: str, lang: str = "python"):
    from capybase.adapters.abstract_parser import parse_family_b
    return [(u.name, u.span) for u in parse_family_b(src, lang).units]


_TWO_DEFS = "\n\n\ndef a():\n    return 1\n\n\ndef b():\n    return 2\n"


def test_rr37_54_a_quoted_triple_quote_opens_no_string():
    """Red pre-fix (zero units): the raw opener search found the three
    quotes INSIDE a legal single-quoted literal (and inside an inline
    comment) and opened a phantom string that swallowed the tail."""
    for head in ("MARK = '\"\"\"'",
                 "x = 1  # the delimiter is \"\"\" here"):
        assert _units(head + _TWO_DEFS) == [("a", (3, 4)), ("b", (7, 8))]


def test_rr37_54_docstring_interior_parens_are_not_code():
    """Red pre-fix (zero units): a docstring's OPENER line counted its
    interior '(' as an open signature, and its CLOSER line's whole-line
    delta did the same (the old comment called that 'safe') — every
    following def was absorbed as a bracket continuation."""
    opener = '"""Docs (a paren:\nmore.\n"""' + _TWO_DEFS
    assert _units(opener) == [("a", (5, 6)), ("b", (9, 10))]
    closer = '"""Docs\nend (see x."""' + _TWO_DEFS
    assert _units(closer) == [("a", (4, 5)), ("b", (8, 9))]


def test_rr37_54_backslash_continued_signature_starts_at_its_def_line():
    """Catch (the scan's own law: 'the \\ line's index is the unit's
    start'). Red pre-fix: b opened at the continuation row — its body
    lost its own def line — and a's span absorbed that line."""
    src = "def a():\n    return 1\n\n\ndef b(x) \\\n        -> int:\n    return x\n"
    assert _units(src) == [("a", (0, 1)), ("b", (4, 6))]


def test_rr37_54_repo_modules_parse_every_top_level_def_exactly():
    """The report's corpus measurement, self-maintaining: ast is the
    ground truth at test time. Red pre-fix — families.py lost 17 of
    17, change_accounting.py 18 of 19, verification.py 127 of 146."""
    import ast
    from capybase.adapters.abstract_parser import parse_family_b
    src_root = Path(__file__).resolve().parents[1] / "src" / "capybase"
    for name in ("families.py", "change_accounting.py", "verification.py"):
        text = (src_root / name).read_text(encoding="utf-8")
        got = {(u.name, u.span) for u in parse_family_b(text, "python").units}
        defs = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
        want = {(n.name, (min([d.lineno for d in n.decorator_list]
                              + [n.lineno]) - 1, n.end_lineno - 1))
                for n in ast.parse(text).body if isinstance(n, defs)}
        assert want <= got, (name, sorted(want - got)[:5])


def test_rr37_54_walk_closes_double_quoted_strings_only_on_a_quote():
    """Catch (the canonical walk's double-quote arm lacked the blanking
    scan's `ch == '"'` guard, so every "..." closed at its first char).
    Red pre-fix: phantom Family-A comments the default-on prompt mask
    blanked out of the model's view (to EOF for the C++ glob), a
    phantom '# b"' comment, a phantom spanning string."""
    from capybase.adapters.string_lexer import (
        enumerate_comment_spans, mask_deferable_comments,
        multiline_string_line_mask)
    assert enumerate_comment_spans(
        'let u = "http://x.io";\nlet v = 1;\n', "rust") == []
    cpp = 'const char *g = "src/*.c";\nint main() { return run(g); }\n'
    assert mask_deferable_comments(cpp, "cpp") == (cpp, [])
    py = 'x = "a # b"  # real\ny = 1\n'
    assert [t for _, _, t in enumerate_comment_spans(py, "python")] == [
        "# real"]
    assert multiline_string_line_mask(
        "x = \"ab'''cd\"\ny = 1\nz = 2\n", "python") == [False] * 4


def test_rr37_54_python_prefix_is_not_a_digit_separator():
    """Catch (both lexer seats): the C++14 digit-separator heuristic
    read b'abc' / f'de..' as hex-quote-hex — the literal's closer then
    opened a string and the file desynced. Red pre-fix; the C++
    separator controls are green on both sides."""
    from capybase.adapters.string_lexer import (
        blank_strings_and_comments, multiline_string_line_mask)
    src = "x = b'abc'\ny = '''doc\n(z'''\nw = 1\n"
    assert blank_strings_and_comments(src, "python") == (
        "x = b_____\ny = ______\n_____\nw = 1\n")
    assert multiline_string_line_mask(src, "python") == [
        False, False, True, False, False]
    assert blank_strings_and_comments(
        "int x = 1'000'000; // n\nchar c = 'a';\n", "cpp") == (
        "int x = 1'000'000;     \nchar c = ___;\n")
    assert multiline_string_line_mask(
        "int x = 1'000'000;\nint y = 2;\n", "cpp") == [False] * 3


# ── RR37-31: the deletion-respecting union's container model ─────────

def _dru(base: str, survivor: str, lang: str):
    from capybase.merge_intent import deletion_respecting_union
    return deletion_respecting_union(base, survivor, lang)


def test_rr37_31_initialized_table_declines_instead_of_truncating():
    """Red pre-fix: the keyword-prefix header admitted an initialized
    DATA table as a grouping container and kept only the added row —
    getopt_long's REQUIRED all-zero sentinel row was dropped."""
    rows = '    {"help", 0, 0, 1},\n    {"verbose", 0, 0, 2},\n'
    base = "struct option longopts[] = {\n" + rows + "    {0, 0, 0, 0}\n};\n"
    surv = ("struct option longopts[] = {\n" + rows
            + '    {"quiet", 0, 0, 3},\n    {0, 0, 0, 0}\n};\n')
    assert _dru(base, surv, "c") is False


def test_rr37_31_struct_returning_function_declines_like_any_function():
    """Catch (the same keyword-prefix disease, wider population): a C
    function RETURNING a struct read as a container and kept only its
    added statement — malloc, init and return dropped. Red pre-fix, in
    both brace styles."""
    body = "    struct buffer *b = malloc(sizeof *b);\n    b->cap = n;\n"
    for opener in (") {\n", ")\n{\n"):
        head = "struct buffer *buffer_new(size_t n" + opener
        base = head + body + "    return b;\n}\n"
        surv = head + body + "    b->len = 0;\n    return b;\n}\n"
        assert _dru(base, surv, "c") is False


def test_rr37_31_kept_class_keeps_its_access_specifiers():
    """Red pre-fix: `public:` was dropped with the deletion and the kept
    member silently became private. A specifier sharing its line with a
    deleted member cannot keep without it — that shape declines."""
    base = "class Svc {\npublic:\n    void run();\n};\n"
    surv = "class Svc {\npublic:\n    void run();\n    void stop();\n};\n"
    assert _dru(base, surv, "cpp") == "class Svc {\npublic:\n    void stop();\n};"
    base = "class Svc {\npublic: void run();\n};\n"
    surv = "class Svc {\npublic: void run();\n    void stop();\n};\n"
    assert _dru(base, surv, "cpp") is False


def test_rr37_31_container_declarations_still_compose():
    """Controls (green both sides): a namespace, and container headers
    whose attribute/template text carries parens or '=' outside any
    declarator."""
    assert _dru("namespace a {\nint f();\n}\n",
                "namespace a {\nint f();\nint g();\n}\n", "cpp") == (
        "namespace a {\nint g();\n}")
    for head in ("struct __attribute__((packed, aligned(4))) S {",
                 "template <typename T = int> class alignas(16) V {"):
        out = _dru(head + "\n    int a;\n};\n",
                   head + "\n    int a;\n    int b;\n};\n", "cpp")
        assert out == head + "\n    int b;\n};"


# ── RR37-13: undefined names — the C++ skeleton, and the sweep ───────

def test_rr37_13_cpp_skeleton_survives_forward_decls_globals_and_enums():
    """Red pre-fix: each shape raised NameError (_CPP_CONTROL_KEYWORDS,
    defined nowhere) inside the 'never raises' envelope and the WHOLE
    skeleton came back empty. Post-fix the C twin's semantics: forward
    declarations are not globals (RR14-30's leg, ported), struct-typed
    globals are, named enums are structs."""
    from capybase.adapters.cpp_skeleton import extract_skeleton

    def sk(src):
        s = extract_skeleton(src)
        return s.globals, s.functions, s.structs
    assert sk("class FwdA;\nint real_global;\n") == (["real_global"], [], [])
    assert sk("struct epoll_event ev;\nvoid f();\n") == (["ev"], ["f(void)"], [])
    assert sk("enum Color { RED, GREEN };\nvoid g();\n") == (
        [], ["g(void)"], ["Color"])
    assert sk("class Impl { public: void run(); };\nvoid helper();\n") == (
        [], ["Impl::run()", "helper(void)"], ["Impl"])


def _unresolved_free_names(src: str, filename: str) -> dict:
    """Implicit-global references (and unassigned module-level reads)
    that resolve to no module binding and no builtin — the NameError a
    blanket except converts into silent loss. Annotations under
    `from __future__ import annotations` are never compiled (out of
    reach); a star import makes the module unknowable (skipped)."""
    import builtins
    import symtable
    top = symtable.symtable(src, filename, "exec")
    defined: set[str] = set()

    def collect(t):
        for s in t.get_symbols():
            if t is top and (s.is_assigned() or s.is_imported()
                             or s.is_namespace()):
                defined.add(s.get_name())
            if t is not top and s.is_declared_global() and s.is_assigned():
                defined.add(s.get_name())
        for c in t.get_children():
            collect(c)
    collect(top)
    if "*" in defined:
        return {}
    allowed = defined | set(dir(builtins)) | {
        "__name__", "__file__", "__doc__", "__spec__", "__builtins__",
        "__path__", "__package__", "__loader__", "__annotations__",
        "__dict__", "__class__", "__qualname__", "__module__",
        "__debug__", "__conditional_annotations__", "__annotate__",
        "__classdict__"}
    bad: dict[str, str] = {}

    def check(t, where):
        for s in t.get_symbols():
            n = s.get_name()
            if not s.is_referenced() or n in allowed:
                continue
            if t is top and not (s.is_assigned() or s.is_imported()):
                bad.setdefault(n, where or "<module>")
            elif t is not top and s.is_global():
                bad.setdefault(n, where)
        for c in t.get_children():
            check(c, (where + "." if where else "") + c.get_name())
    check(top, "")
    return bad


def test_rr37_13_every_free_name_in_src_resolves():
    """The sweep RR37-13 called for. Red pre-fix with FOUR names: the
    skeleton's _CPP_CONTROL_KEYWORDS, counterfactual.shadow_rows'
    base_text, and orchestrator's shutil (_resolve_step's RR29-61 reap)
    and symbol (_whole_file_repair's storage-class rung) — each behind
    a blanket except or on a path no test executed."""
    root = Path(__file__).resolve().parents[1] / "src" / "capybase"
    found = {}
    for f in sorted(root.rglob("*.py")):
        bad = _unresolved_free_names(f.read_text(encoding="utf-8"), str(f))
        if bad:
            found[str(f.relative_to(root))] = bad
    assert found == {}


def test_rr37_13_sweep_shadow_rows_keeps_a_no_change_alternative():
    """Red pre-fix: one alternative proposing the base text (outcome
    NO_CHANGE) raised NameError (base_text) and the swallowed shadow
    lost EVERY alternative's row — the do-nothing class the M10 design
    guards was systematically missing from the evaluation data."""
    from types import SimpleNamespace
    from capybase import counterfactual as cf
    unit = SimpleNamespace(
        unit_id="u", path="AUTHORS",
        base=SimpleNamespace(text="alice\nbob\n"),
        current=SimpleNamespace(text="alice\nbob\ncarol\n"),
        replayed=SimpleNamespace(text="alice\nbob\ndave\n"),
        structural_metadata={})
    cf.PROPOSERS["_rr37_noop"] = (
        lambda path, b, c, r: SimpleNamespace(text=b, reason=None))
    try:
        rows = cf.shadow_rows(unit, via="plain_llm",
                              accepted_text="alice\nbob\ncarol\ndave\n",
                              alternatives=["docs_union", "_rr37_noop"])
    finally:
        del cf.PROPOSERS["_rr37_noop"]
    by = {r["mechanism"]: r["proposal_outcome"] for r in rows}
    assert set(by) == {"docs_union", "_rr37_noop"}
    assert by["_rr37_noop"] == cf.NO_CHANGE


def test_rr37_13_sweep_storage_class_relocation_ships(tmp_path, monkeypatch):
    """Red pre-fix: the orchestrator's relocation rung journaled
    symbol_inject_applied, then raised NameError (symbol) into its own
    except — repair_rung_error, nothing returned: the redis-0013-class
    repair dead again (s27-71's disease). It now ships under its own
    provenance (RR26-03's tag, which the mechanism twin carries)."""
    from tests.test_side_consistency_honesty_s30 import (
        _cand, _decline_earlier_rungs, _gate_orch)
    from capybase.conflict_model import ConflictSide, ConflictUnit
    _decline_earlier_rungs(monkeypatch)
    orch, _calls = _gate_orch(tmp_path, gate_passed=True)
    buf = ("int outer(void) {\n    static int helper(void);\n"
           "    return helper();\n}\nint helper(void) { return 1; }\n")
    unit = ConflictUnit(
        session_id="s", step_index=0, path="src/f.c", language="c",
        conflict_type="UU", unit_id="u0", unit_kind="whole_file",
        base=ConflictSide(label="BASE", text=buf),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=buf),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=buf),
        original_worktree_text=buf, marker_span=None)
    fails = [SimpleNamespace(message=(
        "src/f.c:2:5: error: invalid storage class for function 'helper'"))]
    out = orch._whole_file_repair(
        "src/f.c", [(unit, _cand(buf))], buf, fails, deterministic_only=True)
    assert [c.provenance for _u, c in out] == [
        "deterministic_storage_class_relocation"]
    assert out[0][1].resolved_text.index("int helper(void);") < (
        out[0][1].resolved_text.index("int outer(void)"))
    assert not [p for e, p in orch.journal.events if e == "repair_rung_error"
                and p.get("rung") == "storage_class_relocation"]
    assert orch._pending_inject_outcome["symbol"] == "helper"


def test_rr37_13_sweep_step_reap_removes_registered_scratch(tmp_path):
    """Red pre-fix: _resolve_step's RR29-61 reap called shutil with no
    binding in scope — the first step after a shadow pass's gate-failure
    escape raised NameError (the run-level finally imports its own)."""
    from capybase.orchestrator import Orchestrator
    scratch = tmp_path / "sa-capture-x"
    (scratch / "odb").mkdir(parents=True)
    orch = object.__new__(Orchestrator)
    orch.step = 1
    orch._sa_scratch_dirs = {scratch}
    orch._replay_planner_enabled = lambda: False
    orch._patch_map_transport_enabled = lambda: False
    orch._gather_step = lambda: SimpleNamespace(escalated=False,
                                                units_by_path={})
    orch._clear_history_caches = lambda: None
    orch.out = lambda *a, **k: None
    orch._resolve_step()
    assert not scratch.exists()
    assert orch._sa_scratch_dirs == set()


# ── RR37-07: the separator-projection rejoin ─────────────────────────

def _rejoin(echo: str, raw: str):
    from capybase.resolution_engine import _unproject_separators
    return _unproject_separators(echo, (raw, raw, raw), True)


_HEADERS = ("fn process() {\n    if ready() {\n        step();\n    }\n"
            "    for (int i = 0; i < n; i++) {\n        tick();\n    }\n}\n")


def test_rr37_07_projected_echo_of_common_headers_rejoins_exactly():
    """Red pre-fix: the whitespace-only pieces the projection emits (the
    space in `) {`, the indentation before `}`) failed the non-blank
    guard, so the rejoin no-op'd on the most common header shapes and
    on every indented closing brace."""
    from capybase.adapters.separator_projection import project_separators
    assert _rejoin(project_separators(_HEADERS, "rust"), _HEADERS) == _HEADERS


def test_rr37_07_window_is_bounded_by_the_raw_lines_not_eight():
    """The notes-register extension. Red pre-fix: an 11-piece line (no
    whitespace pieces at all) exceeded the fixed 8-line window."""
    from capybase.adapters.separator_projection import project_separators
    raw = "f(a)(b)(c);\nint y = 2;\n"
    echo = project_separators(raw, "c")
    assert echo.split("\n")[:11] == list("f(a)(b)(c);")
    assert _rejoin(echo, raw) == raw


def test_rr37_07_crlf_sides_rejoin_their_cr_free_echo():
    """Catch: the projection strips each line's CR (RR22-24), so the
    echo never equaled a CRLF raw line and the rejoin never fired on a
    CRLF file. Red pre-fix."""
    from capybase.adapters.separator_projection import project_separators
    crlf = _HEADERS.replace("\n", "\r\n")
    assert _rejoin(project_separators(crlf, "rust"), crlf) == _HEADERS


def test_rr37_07_runs_join_only_across_separator_boundaries():
    """Catch: the projection splits only beside a separator, so a run
    whose boundary touches none is two genuine model lines however they
    concatenate. Red pre-fix (`foo` / ` bar` were merged); controls
    green both sides: R29-F3's partial echo, a blank line is never a
    piece, legitimate multi-line formatting stays."""
    assert _rejoin("foo\n bar\n", "foo bar") is None
    raw = "int x = compute(a, NULL);\nint y = 2;\n"
    assert _rejoin("int x = compute(a, NULL\n)\n;\nint y = 2;\n", raw) == raw
    assert _rejoin("x\n\n;\n", "x;") is None
    assert _rejoin("int f(int a,\n        int b) {\n    return a;\n}\n",
                   raw) is None


# ── RR37-24/27/28/30: the journal-reader sweep ───────────────────────

def test_rr37_24_exotic_line_separators_survive_both_readers(tmp_path):
    """Red pre-fix: pydantic emits U+2028/U+2029/U+0085 verbatim inside
    payload strings, splitlines() tore the event's physical line into
    fragments that all failed to parse — the event invisible to every
    consumer, and the resume seed rewound _seq beneath the file's max
    (seqs [1,2,3,3]: RR18-01's disease through this reader)."""
    from capybase.journal import Journal, iter_journal_events
    from capybase.session import SessionPaths
    paths = SessionPaths("s1", tmp_path)
    j = Journal(paths)
    j.emit("evidence_observed", {"assertion": "before\u2028after\u0085t"})
    j.emit("session_completed", {})
    j.emit("evidence_observed", {"assertion": "last\u2029one"})
    assert "\u2028" in paths.journal.read_text(encoding="utf-8")
    expect = ["evidence_observed", "session_completed",
              "evidence_observed"]
    assert [e.event_type for e in j.read_events()] == expect
    assert [t for _, t, _ in iter_journal_events(paths.journal)] == expect
    j2 = Journal(paths)
    assert j2._seq == 3
    j2.emit("session_started", {})
    assert [json.loads(l)["seq"] for l in
            paths.journal.read_text(encoding="utf-8").split("\n")
            if l.strip()] == [1, 2, 3, 4]


def test_rr37_24_seq_dimension_and_unreadable_counter(tmp_path):
    """The canonical iterator's new projection dimensions (RR37-27's
    blueprint): the seq the dedup needs (None for unkeyable), the raw
    dict the envelope consumers need, and the tolerance doctrine made
    observable — the loss RR37-24 documents was not even countable."""
    from capybase.journal import iter_journal_events
    p = tmp_path / "journal.jsonl"
    good = {"session_id": "s", "seq": 1, "event_type": "decision_made",
            "payload": {"state_key": "k"}}
    p.write_text(
        json.dumps(good) + "\n"
        + "{torn\n"
        + "[1, 2]\n"
        + json.dumps({"session_id": "s", "seq": 2}) + "\n"   # no type
        + json.dumps({"session_id": "s", "event_type": "bare",
                       "payload": {}}) + "\n"                   # no seq
        + json.dumps(dict(good)) + "\n", encoding="utf-8")     # a copy
    rows, unreadable = iter_journal_events(
        p, with_seq=True, count_unreadable=True)
    assert unreadable == 3          # torn + non-dict + no-event_type
    assert [(sid, seq, et) for sid, seq, et, _p, raw in rows] == [
        ("s", 1, "decision_made"), ("s", None, "bare"),
        ("s", 1, "decision_made")]
    assert rows[0][4]["payload"] == {"state_key": "k"}
    # the bare-list call shape is unchanged for every existing consumer
    assert len(iter_journal_events(p)) == 3


def test_rr37_27_policy_replay_is_a_projection_of_the_canonical_reader(
        tmp_path):
    """Red pre-fix: the two surviving parallel parsers admitted
    different event sets over ONE journal (policy_replay took any dict
    with an int seq, the canonical reader drops wrong-shaped payloads)
    — RR30-34's subset-certification disagreement shape."""
    from capybase.journal import iter_journal_events
    from capybase.policy_replay import _scan_events
    p = tmp_path / "journal.jsonl"
    rows = [
        {"session_id": "s", "seq": 1, "event_type": "decision_made",
         "payload": {"state_key": "k"}},
        {"session_id": "s", "seq": 2, "event_type": "bad_payload",
         "payload": "not-a-dict"},
        {"session_id": "s", "seq": 3, "event_type": "keyable",
         "payload": {}},
        {"session_id": "s", "event_type": "seqless",
         "payload": {"k": 1}},
    ]
    p.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
    events, unreadable = _scan_events([tmp_path])
    policy_saw = {(e["session_id"], e["event_type"]) for e in events}
    canonical_keyable = {(sid, et) for sid, seq, et, _p, _raw
                         in iter_journal_events(p, with_seq=True)
                         if seq is not None}
    # identical on every KEYABLE event the canonical reader yields; the
    # seq-less one is named-and-skipped by the module's own S29-367b law
    assert policy_saw == canonical_keyable == {
        ("s", "decision_made"), ("s", "keyable")}
    assert unreadable == 2      # the seq-less event + the bad payload


def test_rr37_28_artifact_write_fsyncs_then_replaces_and_cleans(tmp_path,
                                                                monkeypatch):
    """Red pre-fix: no fsync anywhere (atomic_io's own law — the
    replace can graduate an unflushed page-cache state) and a failed
    replace litters the tmp for the next write."""
    import os
    from capybase.journal import Journal
    order: list[str] = []
    real_fsync, real_replace = os.fsync, os.replace
    monkeypatch.setattr(os, "fsync",
                        lambda fd: (order.append("fsync"), real_fsync(fd))[1])
    monkeypatch.setattr(os, "replace",
                        lambda a, b: (order.append("replace"),
                                      real_replace(a, b))[1])
    paths = __import__("capybase.session", fromlist=["SessionPaths"]) \
        .SessionPaths("s-fsync", tmp_path)
    j = Journal(paths)
    out = j.write_artifact(paths.final, "gate.txt", "buffer")
    assert order[:2] == ["fsync", "replace"]
    assert out.read_text(encoding="utf-8") == "buffer"
    assert not list(paths.final.glob(".*.tmp"))
    # a failed replace never litters and never lands a partial target
    def _boom(a, b):
        raise OSError("disk full")
    monkeypatch.setattr(os, "replace", _boom)
    try:
        j.write_artifact(paths.final, "gate2.txt", "x")
    except OSError:
        pass
    assert not (paths.final / "gate2.txt").exists()
    assert not list(paths.final.glob(".*.tmp"))


def test_rr37_30_a_swept_or_undecodable_journal_folds_as_absent(
        tmp_path, monkeypatch):
    """Red pre-fix: clean's worktree removal races exists()/read_text()
    (FileNotFoundError out of the rehearsal) and the STRICT read raised
    UnicodeDecodeError, which the OSError tolerance does not catch."""
    from pathlib import Path
    from capybase.dryrun import RehearsalReport, _summarize_journal
    report = RehearsalReport()
    gone = tmp_path / "journal.jsonl"
    gone.write_text("{}\n", encoding="utf-8")
    # RR38-95 MOVED SEAT: the fold projects from iter_journal_events
    # (Path-typed), so the race is simulated on a REAL path whose read
    # is taken away between the canonical reader's is_file() and its
    # read_text() — the duck-typed stub this leg used fit only the old
    # hand-rolled parser's exists()/read_text() calls.
    _real_read = Path.read_text

    def _vanish(self, *a, **kw):
        if self == gone:
            raise FileNotFoundError(str(gone))
        return _real_read(self, *a, **kw)
    monkeypatch.setattr(Path, "read_text", _vanish)
    _summarize_journal(gone, report)              # pre-fix: raises
    monkeypatch.undo()
    assert report.steps == []
    bad = tmp_path / "bad-journal.jsonl"
    bad.write_bytes(b'{"event_type": "step_started", "step_index": 0,'
                    b' "seq": 1, "session_id": "s", "payload": {}}\n'
                    b'\xff\xfe torn bytes\n')
    _summarize_journal(bad, report)
    assert len(report.steps) == 1                 # pre-fix: raises


# ── RR37-57: composition_guard's wholesale buffer IS a splice ───────

def _unit(span, cur, rep, original):
    return SimpleNamespace(
        marker_span=span,
        current=SimpleNamespace(text=cur),
        replayed=SimpleNamespace(text=rep),
        original_worktree_text=original)


_STRUCT = SimpleNamespace(model_name="structural")
_FF_ORIG = "a\x0cb\n<<<<<<< HEAD\ncur x\n=======\nrep y\n>>>>>>> r\nz\n"


def test_rr37_57_form_feed_before_the_block_splices_byte_exact():
    """Red pre-fix: the hand-rolled splitlines()/join spliced on a wider
    line axis than marker_span's split("\\n") coordinates — the `b` line
    was DELETED and the block's own `>>>>>>>` marker shipped as content
    (one door down, RR29-66's stage refusal then misnamed the cause)."""
    from capybase.adapters.parsers import splice_all_resolutions
    from capybase.composition_guard import _wholesale_side_buffer
    u = _unit((1, 5), "cur x\n", "rep y\n", _FF_ORIG)
    got = _wholesale_side_buffer([(u, _STRUCT)], "current")
    assert got == splice_all_resolutions(
        _FF_ORIG, [((1, 5), "cur x\n")]) == "a\x0cb\ncur x\nz\n"


def test_rr37_57_crlf_file_keeps_its_endings():
    """Red pre-fix: every \\r in the file was destroyed by the bare-LF
    join even when nothing desynced."""
    from capybase.composition_guard import _wholesale_side_buffer
    crlf = "pre\r\n<<<<<<< HEAD\ncur\r\n=======\nrep\r\n>>>>>>> r\npost\r\n"
    u = _unit((1, 5), "cur\r\n", "rep\r\n", crlf)
    assert _wholesale_side_buffer([(u, _STRUCT)], "current") == (
        "pre\r\ncur\r\npost\r\n")


def test_rr37_57_plain_splices_offsets_and_declines_are_honest():
    """Controls: the plain shape is byte-identical to before, multi-unit
    offsets are the splice family's own, a whole-file unit's side text
    IS the file, and an out-of-range span DECLINES (red pre-fix: the
    hand loop silently mis-spliced)."""
    from capybase.composition_guard import _wholesale_side_buffer
    plain = "a\n<<<<<<< HEAD\ncur\n=======\nrep\n>>>>>>> r\nz\n"
    u = _unit((1, 5), "cur\n", "rep\n", plain)
    assert _wholesale_side_buffer([(u, _STRUCT)], "current") == (
        "a\ncur\nz\n")
    two = ("a\n<<<\nc1\n===\nr1\n>>>\nb\n<<<\nc2\n===\nr2\n>>>\nc\n")
    m0 = _unit((1, 5), "X1\n", "r", two)
    m1 = _unit((7, 11), "Y2\n", "r", two)
    assert _wholesale_side_buffer([(m0, _STRUCT), (m1, _STRUCT)],
                                  "current") == "a\nX1\nb\nY2\nc\n"
    whole = _unit(None, "THE FILE\n", "r", "irrelevant")
    assert _wholesale_side_buffer([(whole, _STRUCT)],
                                  "current") == "THE FILE\n"
    bad = _unit((99, 120), "x", "y", plain)
    assert _wholesale_side_buffer([(bad, _STRUCT)], "current") is None


def test_rr37_57_dominance_denominator_is_the_physical_line_count():
    """Red pre-fix: splitlines() counted a \\x0c-bearing line as two —
    the consult's dominance denominator inflated and a rewrite the
    census means to flag could duck under the bar."""
    from capybase.composition_guard import intent_contradiction_due
    original = ("k\x0cv\n" * 10 + "tail\n"
                + "<<<<<<< HEAD\ncur\n=======\nrep\n>>>>>>> r\n")
    u = _unit((11, 15), "c", "r", original)
    due = intent_contradiction_due(
        [(u, _STRUCT)], "zz\n",
        {"vote": "current", "cur_churn": 3.0, "rep_churn": 1e9},
        model_id="m")
    assert due is not None and due["base_lines"] == 16


# ── RR37-02: the diff3 skeleton twin ─────────────────────────────────

_MARKER_EXAMPLE = (
    "intro\nExample:\n<<<<<<< ours\nmine\n=======\ntheirs\n"
    ">>>>>>> theirs\nend\n")


def test_rr37_02_clean_merge_with_a_literal_marker_block_is_clean():
    """Red pre-fix: the twin re-parsed git's CLEAN output, so a merge
    whose content documents a marker block parsed to a phantom add/add
    Diff3Block — the exact shape SBCR's refined search accepts."""
    from capybase.adapters.git_diff3 import (
        merge_file_diff3, merge_file_diff3_with_skeleton)
    base = _MARKER_EXAMPLE
    cur = base.replace("intro", "intro changed")
    rep = base.replace("end\n", "end changed\n")
    assert merge_file_diff3(base, cur, rep) == []      # the sibling
    blocks, merged, _labels = merge_file_diff3_with_skeleton(base, cur, rep)
    assert blocks == []                                # pre-fix: phantom
    assert "<<<<<<< ours\nmine\n=======\ntheirs\n>>>>>>> theirs" in merged


def test_rr37_02_sbcr_refined_returns_the_clean_skeleton():
    """Red pre-fix: combination search treated the phantom as a real
    conflict and shipped the merge with the example's marker lines
    DELETED; git's own verdict now carries — the clean skeleton at 1.0."""
    from capybase.conflict_model import ConflictSide, ConflictUnit
    from capybase.sbcr import _refined_block_search
    base = _MARKER_EXAMPLE
    cur = base.replace("intro", "intro changed")
    rep = base.replace("end\n", "end changed\n")
    unit = ConflictUnit(
        session_id="s", step_index=0, path="docs/merge.md", language="md",
        conflict_type="UU", unit_id="u0", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=base),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=cur),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=rep),
        original_worktree_text=base)
    out = _refined_block_search(
        unit, floor=0.3, max_iterations=4, stagnation_limit=2,
        max_time=2.0, seed=1)
    assert out is not None and out[1] == 1.0
    assert "<<<<<<< ours" in out[0]      # the example keeps its markers


def test_rr37_02_every_git_invocation_in_adapters_is_plumbing_env():
    """RF-732's gate: RR22-33's law at every seat, including
    is_available's `git --version` (red pre-fix: the skeleton twin and
    the availability probe were bare). The census reads both spellings:
    a bare subprocess.run, and the house runner a seat hands its
    environment to."""
    import re
    adapters = Path(__file__).resolve().parents[1] / "src" / "capybase" \
        / "adapters"
    pattern = re.compile(
        r"subprocess\.run\(\s*\[\s*['\"]git['\"]"
        r"|\brun_git(?:_bytes)?\(")
    checked = 0
    for f in sorted(adapters.glob("*.py")):
        src = f.read_text(encoding="utf-8")
        for m in pattern.finditer(src):
            checked += 1
            window = src[m.start():m.start() + 900]
            assert "plumbing_env()" in window, (f.name, window[:120])
    assert checked == 2   # the ONE shared merge-file runner + --version


# ── RR37-04/25/39: scratch cleanup + the module-local _git twins ─────

def test_rr37_04_alternates_write_failure_cleans_the_scratch(
        tmp_path, monkeypatch):
    """Red pre-fix: the alternates write sat one statement past the
    cleanup try — an ENOSPC/EACCES there left the scratch repository on
    disk per call (the constructor never returned, so _simulate's
    finally never saw it)."""
    import os
    (tmp_path / "src" / "objects").mkdir(parents=True)
    real_makedirs = os.makedirs

    def _boom(name, *a, **k):
        if str(name).endswith("objects" + os.sep + "info"):
            raise OSError(28, "No space left on device")
        return real_makedirs(name, *a, **k)
    monkeypatch.setattr(os, "makedirs", _boom)
    from capybase.lookahead import _Scratch
    before = set(Path(tempfile.gettempdir()).glob(
        "capybase-lookahead-*"))
    with __import__("pytest").raises(OSError):
        _Scratch(str(tmp_path / "src"))
    after = set(Path(tempfile.gettempdir()).glob(
        "capybase-lookahead-*"))
    assert after == before          # pre-fix: one leaked scratch tree


def _subject_repo(tmp_path):
    from tests.conftest import git
    repo = tmp_path / "r"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "f.txt").write_bytes(b"x \xff byte\n")
    git(repo, "add", "-A")
    msg = tmp_path / "msg"
    msg.write_bytes(b"subject with \xff byte\n")
    git(repo, "commit", "-q", "-F", str(msg))
    return repo


def test_rr37_25_series_plan_git_consumes_stdin_and_replaces(tmp_path,
                                                              monkeypatch):
    """Red pre-fix: `hash-object -t tree --stdin` runs unconditionally
    on every build and INHERITED the parent's stdin (a fed stdin hung
    the consideration forever — a block no wrapper can journal), and
    strict text=True raised UnicodeDecodeError on one non-UTF-8 byte
    in a commit subject."""
    import subprocess as _sp
    import capybase.series_plan as sp
    repo = _subject_repo(tmp_path)
    seen = {}
    real_popen = _sp.Popen

    def _rec(cmd, **kw):
        # RR58-21: the seat routes through the bounded runner (process
        # hygiene's Popen) — the stdin/env laws unchanged at that seam.
        seen["stdin"] = kw.get("stdin")
        seen["env"] = kw.get("env")
        return real_popen(cmd, **kw)
    monkeypatch.setattr(_sp, "Popen", _rec)
    r = sp._git(repo, "show", "HEAD:f.txt")
    assert seen["stdin"] == _sp.DEVNULL
    assert seen["env"] is not None        # plumbing_env, RR22-33
    assert "\ufffd" in r.stdout           # replaced, never raised


def test_rr37_39_counterfactual_git_consumes_stdin_and_replaces(
        tmp_path, monkeypatch):
    """Red pre-fix: the same module-local twin — stdin inherited (a
    rebase that reads it hangs) and strict text=True decode."""
    import subprocess as _sp
    import capybase.counterfactual_probe as cp
    repo = _subject_repo(tmp_path)
    seen = {}
    real_run = _sp.run

    def _rec(cmd, **kw):
        r = real_run(cmd, **kw)
        seen["stdin"] = kw.get("stdin")
        return r
    monkeypatch.setattr(cp.subprocess, "run", _rec)
    r = cp._git(repo, "show", "HEAD:f.txt")
    assert seen["stdin"] == _sp.DEVNULL
    assert "\ufffd" in r.stdout


# ── RR37-14: the C++ skeleton's ported laws ──────────────────────────

def test_rr37_14_initializer_calls_are_not_functions():
    """Red pre-fix: `auto cfg = load_config(42);` cataloged a PHANTOM
    load_config function and never named cfg (RR24-79's law, unported)."""
    from capybase.adapters.cpp_skeleton import extract_skeleton
    s = extract_skeleton("auto cfg = load_config(42);\nint plain;\n")
    assert s.functions == []
    assert s.globals == ["cfg", "plain"]


def test_rr37_14_typedef_bodies_keep_tag_and_alias():
    """Red pre-fix: `typedef struct Foo {...} Bar;` lost the typedef,
    recorded the ALIAS as a global; `typedef enum Fruit {...} Basket;`
    recorded the alias as a global with no tag at all."""
    from capybase.adapters.cpp_skeleton import extract_skeleton
    s = extract_skeleton("typedef struct Foo { int a; } Bar;\n")
    assert (s.typedefs, s.structs, s.globals) == (["Bar"], ["Foo"], [])
    e = extract_skeleton("typedef enum Fruit { A, P } Basket;\n")
    assert (e.typedefs, e.structs, e.globals) == (["Basket"], ["Fruit"], [])
    t = extract_skeleton("typedef int myint;\n")
    assert t.typedefs == ["myint"]


def test_rr37_14_destructors_render_their_own_identity():
    """Red pre-fix: ~W() collapsed into the constructor's name and the
    dedup kept one — the comment's promised W::~W() was unreachable."""
    from capybase.adapters.cpp_skeleton import extract_skeleton
    s = extract_skeleton("class W { public: W(); ~W(); };\n")
    assert s.functions == ["W::W()", "W::~W()"]


# ── RR37-55: the acceptance Tier-C gate's blind obligation family ────

def _obligation_outcome(vname, msg, feats):
    from types import SimpleNamespace as NS
    return NS(
        accepted=NS(provenance="deterministic_structural_resolution",
                    suspected_validator_error=False),
        validation=NS(
            features=feats,
            warnings=[NS(validator=vname, message=msg, detail={})]),
        superseded=False, unit=NS(unit_id="u0"))


_BASE_FEATS = {"syntax_passed": True, "markers_remaining": False}


def test_rr37_55_future_obligation_drop_stops():
    """Red pre-fix: the gate matched the PROSE substring "obligation" —
    the future family's real message ("resolution drops symbol(s) a
    later commit needs") carries no such token, and the deterministic
    structural path accepts directly: Tier A / AUTO_APPLY for a unit
    that deleted a symbol a later replayed commit needs."""
    from capybase.acceptance import STOP, decide
    o = _obligation_outcome(
        "future_obligation", "resolution drops symbol(s) a later commit needs",
        dict(_BASE_FEATS, future_obligation_dropped_count=2))
    d = decide([o], None)
    assert (d.tier, d.decision) == ("C", STOP)


def test_rr37_55_side_obligation_control_and_no_prose_false_positives():
    """The matched family still stops (control, green both sides), and
    prose alone never trips the gate again (the substring's other half:
    an unrelated warning mentioning 'obligation' stopped the step)."""
    from capybase.acceptance import STOP, decide, unit_evidence
    side = _obligation_outcome(
        "obligation", "resolved text drops a side obligation",
        dict(_BASE_FEATS, dropped_obligation=True))
    assert (decide([side], None).tier, decide([side], None).decision) == (
        "C", STOP)
    lint = _obligation_outcome(
        "lint", "an obligatory style note", dict(_BASE_FEATS))
    assert unit_evidence(lint).obligations_dropped is False


# ── RR37-56: the blanker's nested-block-comment law ──────────────────

def test_rr37_56_rust_nested_block_comments_stay_one_comment():
    """Red pre-fix: the blanker closed at the inner */ and emitted
    `trailing } */` as code — _braces_balanced false-failed legal
    rustdoc (a candidate killed or pushed into repair)."""
    from capybase.adapters.string_lexer import (
        blank_strings_and_comments, enumerate_comment_spans)
    from capybase.verification import _braces_balanced
    rs = ("impl Foo {\n/* header {\n/* nested */\ntrailing } */\n"
          "fn bar() { }\n}\n")
    assert [s for s in enumerate_comment_spans(rs, "rust")
            if "nested" in s[2]] == [
        (11, 49, rs[11:49])]          # ONE comment (the walk's own law)
    assert _braces_balanced(rs, "rust") is True
    assert "trailing } */" not in blank_strings_and_comments(rs, "rust")
    ctl = "impl Foo {\n/* header } */\nfn bar() { }\n}\n"
    assert _braces_balanced(ctl, "rust") is True   # control both sides
    # C/C++ keep the flat grammar: the first */ closes
    assert "*/ = 1;" in blank_strings_and_comments(
        "int x /* a /* b */ c */ = 1;\nint y;\n", "c")


# ── RR37-08/09/10/11/12: the Phase-2 small set ────────────────────────

def test_rr37_08_validator_sees_every_obligation_the_prompt_caps_eight():
    """Red pre-fix: the cap truncated the COLLECTION — required_symbols
    stopped at eight and a candidate deleting the ninth symbol passed
    obligations_satisfied clean (the deferred, misattributed failure)."""
    from capybase.future_obligations import (
        _MAX_OBLIGATIONS, extract_future_obligations,
        obligations_satisfied)
    from capybase.history import ReplayCommit
    syms = [f"sym_{i}" for i in range(10)]
    resolved = "\n".join(f"def {s}():\n    pass\n" for s in syms)
    commit = ReplayCommit(oid="c", parent_oid="p", subject="use them",
                          body_summary="", touched_files=["main.py"],
                          diffstat={}, patch_id="", index=1)
    patch = ("diff --git a/main.py b/main.py\n--- a/main.py\n"
             "+++ b/main.py\n@@ -1,1 +1,12 @@\n"
             ).encode() + b"".join(f"+{s}()\n".encode() for s in syms)
    obl = extract_future_obligations(
        resolved_text=resolved, future_commits=[commit],
        patches={"c": patch})
    assert len(obl.obligations) == 10          # pre-fix: 8
    assert obl.required_symbols == set(syms)   # pre-fix: sym_8/9 missing
    assert obl.render_block().count("  - ") == _MAX_OBLIGATIONS
    ok, dropped = obligations_satisfied(obl, "x = 1\n")   # deletes them all
    assert ok is False and "sym_9" in dropped  # pre-fix: passed clean


def test_rr37_09_ndjson_lines_are_chunks(monkeypatch):
    """Red pre-fix: the whitelist routes application/x-ndjson into the
    stream reader, whose data:-only gate skipped EVERY line — a healthy
    answer read as a silent EMPTY success (text='', finish_reason=None,
    no warning, no retry)."""
    import json as _json
    import tests.test_llm_adapter as ta
    ndjson = [
        _json.dumps({"choices": [{"delta": {"content": "HE"}}]}).encode() + b"\n",
        _json.dumps({"choices": [{"delta": {"content": "LLO"}}]}).encode() + b"\n",
        _json.dumps({"choices": [{"delta": {},
                                  "finish_reason": "stop"}]}).encode() + b"\n",
    ]
    resp = ta.FakeResp(ndjson, content_type="application/x-ndjson")
    ta._patch_urlopen(monkeypatch, resp)
    client = ta.OpenAICompatibleClient(ta._cfg())
    out = client.complete(
        [{"role": "user", "content": "hi"}],
        model="m", temperature=0.2, max_tokens=64, json_mode=True)
    assert out.text == "HELLO"
    assert out.finish_reason == "stop"


def test_rr37_09_corrupt_chunks_are_counted_never_silent(monkeypatch):
    """Red pre-fix: `HE` + a corrupt chunk + `O` assembled 'HEO' with no
    signal; a non-object payload ('ok') crashed the loop with
    AttributeError the outer except cannot catch."""
    import json as _json
    import tests.test_llm_adapter as ta
    lines = [
        b"data: " + _json.dumps(
            {"choices": [{"delta": {"content": "HE"}}]}).encode() + b"\n",
        b"data: {corrupt\n",
        b"data: \"ok\"\n",
        b"data: " + _json.dumps(
            {"choices": [{"delta": {"content": "O"}}]}).encode() + b"\n",
        b"data: [DONE]\n",
    ]
    ta._patch_urlopen(monkeypatch, ta.FakeResp(lines))
    client = ta.OpenAICompatibleClient(ta._cfg())
    out = client.complete(
        [{"role": "user", "content": "hi"}],
        model="m", temperature=0.2, max_tokens=64, json_mode=True)
    assert out.text == "HEO"
    assert out.raw["_accumulated"]["dropped_chunks"] == 2


def test_rr37_10_symbol_copyright_headers_are_legal():
    """Red pre-fix: \\b around the non-word alternatives was dead — `©`
    and `(c)` could only match infix, so the canonical headers fell to
    DEFERRED (blanked from prompts, eligible for rewrite)."""
    from capybase.adapters.comment_classifier import (
        CommentClass, classify_comment)
    assert classify_comment("# © 2024 ACME Corp", "python") == \
        CommentClass.LEGAL
    assert classify_comment("/* (c) 2024 ACME Corp */", "cpp") == \
        CommentClass.LEGAL
    assert classify_comment("# Copyright 2024 ACME Corp", "python") == \
        CommentClass.LEGAL


def test_rr37_11_description_leads_are_not_parameters():
    """Red pre-fix: both param regexes matched any indented `word:` line —
    `Note: may be negative.` parsed as a param 'Note', the verifier's
    extra-params check failed a CORRECT docstring rewrite."""
    from capybase.adapters.docstring_parser import parse_docstring_params
    numpy_doc = ("Do x.\n\nParameters\n----------\nx : int\n"
                 "    Note: may be negative.\n")
    assert parse_docstring_params(numpy_doc, "python").params == {"x"}
    google_doc = ("Do x.\n\nArgs:\n    x (int): the value.\n"
                  "    Note: may be negative.\n")
    assert parse_docstring_params(google_doc, "python").params == {"x"}


def test_rr37_12_differential_verdict_annotations_resolve():
    """Red pre-fix: the dataclass annotated BehaviorClassification
    without importing it — get_type_hints raised NameError."""
    import typing
    from capybase.differ import DifferentialVerdict
    hints = typing.get_type_hints(DifferentialVerdict)
    assert hints["classification"].__name__ == "BehaviorClassification"


# ── RR37-05/06: the LSP adapter's two deviations; the funnel's race ──

def test_rr37_05_severity_is_positional_and_clippy_never_raises(
        monkeypatch):
    """Red pre-fix: 'error-prone' in a WARNING promoted it to an error
    and truncated its text at the match; the clippy runner's except
    tuple lacked the siblings' UnicodeError (text=True strict-decode
    raised through the never-raises contract)."""
    from capybase.adapters import lsp
    d = lsp._parse_rust_analyzer_output(
        "/tmp/t.rs:3:5: warning: this function is error-prone "
        "and should be refactored", "/tmp/t.rs")
    assert [(x.severity, x.message) for x in d] == [(
        "warning", "this function is error-prone and should be "
        "refactored")]
    d = lsp._parse_rust_analyzer_output(
        "/tmp/t.rs:3:5: error: unresolved import", "/tmp/t.rs")
    assert [(x.severity, x.message) for x in d] == [
        ("error", "unresolved import")]

    def _boom(*a, **k):
        raise UnicodeDecodeError("utf-8", b"", 0, 1, "bad")
    # LAW-MOVED (RR57-78): the seats ride _run_bounded (Popen) —
    # the decode-boom seam moves with them.
    monkeypatch.setattr(lsp, "_run_bounded", _boom)
    out = lsp._run_clippy_at("cargo", "/tmp", deny_warnings=False,
                             timeout=5)
    assert out.checked is False and out.tool == "clippy"


def test_rr37_06_a_swept_journal_folds_as_absent(tmp_path):
    """Red pre-fix: is_file() then an unguarded read_text() — a journal
    swept by `capybase clean` in between crashed the Tier-A
    consideration; and splitlines() counted one U+2028-torn event as
    two errors."""
    from capybase.plan_funnel import PlanFunnelStats, aggregate_session
    stats = PlanFunnelStats()

    class _Journal:
        def is_file(self):
            return True

        def read_text(self, **kw):
            raise FileNotFoundError("swept between discovery and read")

    class _Dir:
        def __truediv__(self, name):
            return _Journal()
    aggregate_session(_Dir(), stats)          # pre-fix: raises
    assert stats.sessions_scanned == 0
    # the physical axis: one torn event counts once
    torn = tmp_path / "t" / "journal.jsonl"
    torn.parent.mkdir()
    torn.write_text(
        '{"seq": 1, "session_id": "s", "event_type": "step_started",'
        ' "payload": {"step": 1, "note": "a\u2028b"},'
        ' "timestamp": "2026-10-08T20:00:00+00:00"}\n{torn\n',
        encoding="utf-8")
    stats2 = PlanFunnelStats()
    aggregate_session(torn.parent, stats2)
    assert stats2.sessions_scanned == 1
    assert stats2.errors == 1                 # pre-fix: 2 (U+2028 split)


# ── RR37-15..23: the union/memory batch ──────────────────────────────

def test_rr37_15_lint_union_keeps_the_crlf_line_ending():
    """Red pre-fix: endswith("\\n") is True for a \\r\\n line too — the
    merged attribute re-terminated CRLF as the file's only bare-LF line
    (RR34-17's disease, one branch below its fix)."""
    from capybase.attribute_meta_union import _try_union_one_attribute
    lines = ["#[allow(dead_code)]\r\n", "struct S {\r\n", "}\r\n"]
    context = ("#[allow(dead_code, unused_variables)]\r\n"
               "struct S {\r\n}\r\n")
    out = _try_union_one_attribute(
        lines, "#[allow(unused_variables)]\r\n", context, [])
    assert out is not None
    assert out[0] == ("#[allow(dead_code, unused_variables)]\r\n")


def test_rr37_16_codec_never_decides_presence_across_tables():
    """Red pre-fix: already_present scoped to the KEY — a prod table's
    values satisfied a dev-dependencies addition and the engine
    certified 'all items already present (idempotent)' for an edit
    try_edit would have made."""
    from capybase.manifest_union import _manifest_codec
    text = ('[dependencies]\nserde = { version = "1", features = '
            '["derive", "std"] }\n[dev-dependencies]\nserde = { '
            'features = ["derive"] }\n')
    codec = _manifest_codec()
    ctx = ('[dev-dependencies]\nserde = { features = '
           '["derive", "std"] }\n')      # the addition's table
    assert codec.already_present(
        text, 'serde = { features = ["derive", "std"] }',
        context=ctx) is False


def test_rr37_17_short_embed_return_aligns_on_the_keys(tmp_path):
    """Red pre-fix: the positional zip paired each experience with a
    DIFFERENT experience's vector on a partial embed failure (the
    contract's returned keys were discarded)."""
    from tests.test_retriever_scores import _exp
    from capybase.memory.retriever import EmbeddingRetriever
    from capybase.memory.store import ExperienceStore
    from capybase.memory.vector_index import SqliteVecCache, content_key

    class _ShortOnMissing:
        def embed(self, texts):
            return []      # a short return: nothing resolves this run

    store = ExperienceStore(tmp_path / "exp.jsonl")
    ea, _eb, ec = (_exp("a=1", "a=2", "a=3", "a=23"),
                   _exp("b=1", "b=2", "b=3", "b=23"),
                   _exp("c=1", "c=2", "c=3", "c=23"))
    store.append(ea)
    store.append(_eb)
    store.append(ec)
    cache = SqliteVecCache(tmp_path / "vec")
    # the cache is seeded with the one key the retriever's cache path
    # reads: a derivation of its own would miss both
    ka = content_key(ea.example.base, ea.example.current,
                     ea.example.replayed, ea.example.resolved)
    kc = content_key(ec.example.base, ec.example.current,
                     ec.example.replayed, ec.example.resolved)
    cache.add([[1.0, 0.0], [0.5, 0.5]], [ka, kc])   # the middle is missing
    r = EmbeddingRetriever(store, _ShortOnMissing(), min_similarity=0.0,
                           cache=cache)
    r._build()
    # exactly the two whose keys resolved, each with its OWN vector
    assert [a.example.base for a in r._accepted] == ["a=1", "c=1"]
    assert r._vectors == [[1.0, 0.0], [0.5, 0.5]]


def test_rr37_18_summary_collisions_attribute_to_themselves(tmp_path):
    """Red pre-fix: two accepted experiences sharing the {path}:{unit_id}
    summary — the recurring conflict the store exists to serve — let one
    example's explanation be attributed to the other (last-wins) and a
    session-2 example pass the retry gate on session-1's count."""
    from tests.test_retriever_scores import _FakeEmbClient, _exp
    from capybase.memory.retriever import (
        EmbeddingRetriever, QualityFilteredRetriever)
    from capybase.memory.store import ExperienceStore
    store = ExperienceStore(tmp_path / "exp.jsonl")
    e1 = _exp("a=1", "a=2", "a=3", "a=23")
    e2 = _exp("z=9", "z=8", "z=7", "z=6")
    for e in (e1, e2):
        e.example.summary = "a.py:run"       # the collision
    store.append(e1)
    store.append(e2)
    r = EmbeddingRetriever(store, _FakeEmbClient([[1.0, 0.0], [0.0, 1.0]]),
                           min_similarity=0.0)
    explained = r.retrieve_explained("a=1 a=2 a=3", k=2)
    assert explained
    _expl, ex = explained[0]
    ex = getattr(ex, "example", ex)
    assert (ex.base, ex.current) == ("a=1", "a=2")  # e1, not e2
    # the retry gate: counts key on the full identity
    from capybase.memory.store import Experience
    q_exp = _exp("q=1", "q=2", "q=3", "q=4")
    q_exp.example.summary = "a.py:run"
    store.append(Experience(
        example=q_exp.example, outcome="accepted", path="a.py",
        region_kind="text", retry_count=5))
    qf = QualityFilteredRetriever(
        EmbeddingRetriever(
            store, _FakeEmbClient([[1.0, 0.0], [0.0, 1.0], [1.0, 1.0]]),
            min_similarity=0.0),
        store, max_retries=1)
    got = qf.retrieve("a=1 a=2 a=3", k=5)
    # RR52-11: the exclusion assert was vacuous on empty — and
    # _filtered legitimately returns [] (retriever.py's `if not
    # scored: return []` plus the per-entry retry-gate continues), so
    # the over-filtering regression this test names left got == []
    # and passed. The non-emptiness + survivor legs are the teeth.
    assert got, "the filter must not over-filter to empty"
    assert any(e.base == "a=1" for e in got), (
        "a low-retry entry must survive")
    assert all(not (e.base == "q=1") for e in got)


def test_rr37_19_current_entries_counts_entry_lines_only():
    """Red pre-fix: len(cur_adds) — a cur-added heading or separator
    swelled the metric the RR24-26 comment claims is entry-honest."""
    from capybase.docs_union import propose_docs_union
    base = "# Changelog\n\n## [1.0]\n- old thing\n"
    cur = (base + "\n## [1.1]\n- first entry\n- second entry\n")
    rep = base + "- replayed entry\n"
    out = propose_docs_union("CHANGELOG.md", base, cur, rep)
    assert out.text is not None
    assert out.current_entries == 2


def test_rr37_20_both_rename_cores_reject_stub_bodies():
    """Red pre-fix: the 3-way gate read 'any digest' — a 6-char body
    paired under it where the 2-way core (>= 8 chars) rejects, violating
    the mirror contract in its own words."""
    import capybase.adapters.abstract_parser  # noqa: F401 — first
    # (structural_diff's direct import is circular before it)
    from capybase.adapters.structural_diff import (
        compute_structural_diff_3way)
    base = "def tick():\n    return\n\ndef keeper():\n    return 1234567\n"
    left = "def tock():\n    return\n\ndef keeper():\n    return 1234567\n"
    right = "def keeper():\n    return 1234567\n"
    res = compute_structural_diff_3way(base, left, right, language="python")
    kinds = [getattr(u, "change_kind", "") for u in
             getattr(res, "units", getattr(res, "aligned", []))]
    assert not any("RENAME" in str(k).upper() for k in kinds)


def test_rr37_21_reserved_keywords_resolve_aliases():
    """Red pre-fix: the raw dict lookup returned ZERO keywords for the
    alias spellings file-derived inputs carry."""
    from capybase.adapters.structural import _reserved_keywords
    for alias, canon in (("py", "python"), ("rs", "rust"),
                         ("golang", "go"), ("cc", "cpp")):
        assert _reserved_keywords(alias) == _reserved_keywords(canon)
        assert _reserved_keywords(alias)          # non-empty


def test_rr37_22_a_corrupt_cache_file_reads_cold(tmp_path):
    """Red pre-fix: _table_exists lazily OPENS the connection OUTSIDE the
    envelope — a garbage db file raised DatabaseError out of the
    never-raises load()."""
    from capybase.memory.vector_index import SqliteVecCache
    db = tmp_path / "vec.vec.sqlite"
    db.write_bytes(b"this is not a database" * 40)
    cache = SqliteVecCache(tmp_path / "vec")
    assert cache.load() == ([], [])


def test_rr37_23_exotic_separators_do_not_inflate_the_span_guard(
        tmp_path):
    """Red pre-fix: splitlines() counted a \\x0c-bearing resolution as
    two lines per line — a legit reuse falsely near-missed and dropped
    to an LLM re-synthesis."""
    from tests.test_exact_reuse_guard import _unit
    from capybase.conflict_model import HistoricalExample
    from capybase.exact_reuse import find_exact_reuse
    from capybase.memory.shape import conflict_shape_hash
    from capybase.memory.store import Experience, ExperienceStore
    resolved = "\n".join(f"r{i} \x0c tail" for i in range(10)) + "\n"
    shape = conflict_shape_hash(
        base="x = 1", current="added line", replayed="other line")
    store = ExperienceStore(tmp_path / "exp.jsonl")
    store.append(Experience(
        example=HistoricalExample(
            summary="s", base="x = 1", current="added line",
            replayed="other line", resolved=resolved),
        outcome="accepted", path="f.py", region_kind="text",
        conflict_shape=shape, language="python",
        validator_features={"introduced_diagnostics": 0}))
    out = find_exact_reuse(
        unit=_unit("added line", "other line"), store=store,
        language="python", region_kind="text", path="f.py")
    assert out is not None, out and out.near_misses
    assert "whole-file-on-region" not in " ".join(out.near_misses)


# ── RR37-26/29/58/59/60: the EOL/boundary batch ──────────────────────

def test_rr37_26_signature_injection_keeps_the_files_endings():
    """Red pre-fix: splitlines() + bare-\\n join rebuilt a CRLF working
    tree whole-file LF under an accepted repair."""
    from capybase.signature_repair import inject_declaration
    buf = ("#include <stdio.h>\r\n"
           "int main(void) {\r\n    return use();\r\n}\r\n")
    out = inject_declaration(buf, "use", 3, "int use(void);")
    assert out is not None
    assert out.count("\r\n") == buf.count("\r\n") + 1   # the injected line
    assert out.count("\n") == out.count("\r\n")
    assert "    int use(void);\r\n    return use();" in out


def test_rr37_29_identical_with_guards_classify():
    """Red pre-fix: the With arm stored a TUPLE, ast.unparse refused it
    (AttributeError into the broad except) — every with-guarded value
    conflict declined the one-sided-merge classification."""
    from capybase.value_resolution import classify_value_resolution
    base = "with open(p) as f:\n    v = 1\n"
    cur = "with open(p) as f:\n    v = 2\n"
    rep = "with open(p) as f:\n    v = 3\n"
    got = classify_value_resolution(base, cur, rep, "python")
    assert got is not None


def test_rr37_58_a_closing_fence_may_carry_no_info_string():
    """Red pre-fix: a CONTENT line like `js` inside the block closed the
    fence — the merged document truncated to the head fragment with
    zero warnings (CommonMark §4.5: only spaces/tabs may follow a
    closer)."""
    from capybase.adapters.parsers import _iter_fenced_blocks
    doc = ("# Title\n\n```md\nmerged head\n```js\nconsole.log(1);\n"
           "```\n\ntail of the merged doc\n")
    joined = "\n".join(body for _lang, body, _code
                         in _iter_fenced_blocks(doc))
    assert "merged head" in joined
    assert "console.log(1);" in joined          # pre-fix: gone


def test_rr37_59_import_repairs_speak_the_files_convention():
    """Red pre-fix: both IMPORT_UPDATE arms hardcoded "\\n" — the replace
    arm also DESTROYED the replaced line's \\r."""
    from capybase.families import IMPORT_UPDATE, TransformationFamily, \
        apply_family
    crlf = ("#!/usr/bin/env python\r\nimport os\r\nx = 1\r\n")
    fam = TransformationFamily(
        kind=IMPORT_UPDATE, old="import os", new="import new_api",
        symbol="os", evidence=(), exemplars=(), source_files=())
    out, _lines, reason = apply_family(crlf, fam)
    assert reason == ""
    assert out == ("#!/usr/bin/env python\r\nimport new_api\r\n"
                   "x = 1\r\n")
    # the inject arm (no stale line present)
    crlf2 = "#!/usr/bin/env python\r\nx = 1\r\n"
    out2, _l2, reason2 = apply_family(crlf2, fam)
    assert reason2 == ""
    assert "import new_api\r\n" in out2
    assert out2.count("\n") == out2.count("\r\n")


def test_rr37_60_docstring_delimiter_comes_from_the_opener():
    """Red pre-fix: the closer quote was chosen from the docstring's
    CONTENT — a '''-docstring mentioning \"\"\" walked the anchor past
    its own closer and the injection landed INSIDE a string literal."""
    from capybase.families import import_insert_at
    lines = ["'''docs: use \"\"\" for triple quotes.'''",
             "",
             'x = 1']
    assert import_insert_at(lines) == 1          # pre-fix: 3 (inside)


# ── RR37-32..53 + 03: the Extension-V batches ────────────────────────

def test_rr37_32_exotic_separator_in_a_string_keeps_scoped_imports():
    """Red pre-fix: the whole-text mask desynced from the raw line list
    and the depth guard read 0 exactly where it exists to read 1 — the
    nested use was DELETED."""
    from capybase.file_linker import deduplicate_imports
    ff = chr(12)                      # a real form feed in the string
    src = ("use std::io;\nmod inner {\n    const S: &str = \""
           + ff * 3 + "\";\n    use std::io;\n"
           "    fn go() { io::stdout(); }\n}\n")
    text, removed = deduplicate_imports(src)
    assert text.count("use std::io;") == 2
    assert removed == 0
    # the calibration's guard: a MULTI-LINE comment's interior lines
    # carry braces with no comment opener on them — per-line masking
    # (the first fix) read them as code and deleted the nested use again
    ml = ("use std::io;\nmod inner {\n    /* a doc {\n       } comment */\n"
          "    use std::io;\n    fn go() { io::stdout(); }\n}\n")
    text2, removed2 = deduplicate_imports(ml)
    assert removed2 == 0 and text2 == ml


def test_rr37_33_indented_bare_calls_stay_evidence(tmp_path):
    """Red pre-fix: the third exclusion clause anchored on the STRIPPED
    line — every indented bare call was misread as the definition and
    vanished from the callers evidence."""
    from capybase.search_expansion import (
        STRATEGY_ORIGINAL_CALLERS, SearchExpander)
    (tmp_path / "a.py").write_text(
        "def run():\n    pass\n\nrun()\n\n"
        "def main():\n    run()\n\nx.run()\n")
    expander = SearchExpander(tmp_path)
    res = expander.expand(STRATEGY_ORIGINAL_CALLERS, "run")
    # the INDENTED bare call and the qualified call stay; the column-0
    # bare head remains the designed exclusion (the third clause's own
    # law) — pre-fix the indented one vanished too (1 hit)
    assert {h.anchor.line for h in res.hits} == {7, 9}


def test_rr37_34_the_ladder_speaks_one_line_space():
    """Red pre-fix: snippet labels were numbered by splitlines() while
    the occurrence walk counts count("\\n") — a \\f made the model's
    lines=(5,) scope rewrite the SECOND occurrence while the audit
    reported the first."""
    from capybase.causal_validation import Diagnostic
    from capybase.repair_graph import (
        CandidateEdit, build_repair_graph, extract_repair_cluster)
    cand = "import conn\n\x0c\ndef a():\n    conn.close()\n    conn.close()\n"
    texts = {"m.py": cand}
    edit = CandidateEdit(id="m.py:3-3", file="m.py", span=(3, 3),
                         before="def a():", after="def a():",
                         provenance="resolver")
    diag = Diagnostic(tool="gcc", message="'conn' undeclared",
                      symbol="conn", path="m.py", line=4)
    g = build_repair_graph(candidate_texts=texts, target_texts=texts,
                           edits=[edit], new_diagnostics=[diag])
    cluster = extract_repair_cluster(g, "D0:m.py:conn",
                                     candidate_texts=texts)
    # the observable: the snippet LABEL of the first conn.close() line
    # (the model scopes by what the label says) — \x0c is NOT a line
    # boundary post-fix
    snippet = next(f.snippet for f in cluster.files if f.path == "m.py")
    first_label = next(
        int(ln[:5]) for ln in snippet.split("\n")
        if ln[:5].strip().isdigit()
        and ln[6:].strip() == "conn.close()")
    assert first_label == 4      # pre-fix: 5 (the \f split)


def test_rr37_35_cargo_compile_needs_the_completion_veto():
    """Red pre-fix: a failing test's captured stdout carrying `error:`
    won the precedence — the behavioral regression read compile_error
    and the continuity diff was suppressed."""
    from capybase.test_output import parse_cargo
    out = ("---- cli::test_help stdout ----\n"
           "error: invalid input 'x'\n"
           "\ntest result: FAILED. 1 passed; 1 failed; 0 ignored\n")
    v = parse_cargo(out, "", returncode=101)
    assert v.kind == "failed"                  # pre-fix: compile_error


def test_rr37_36_same_named_entities_keep_their_own_spans():
    """Red pre-fix: the span map collapsed same-named methods onto the
    first in file order — the cluster showed the model the WRONG body."""
    from capybase.repair_graph import build_repair_graph
    src = ("class A:\n    def render(self):\n        pass\n"
           "class B:\n    def render(self, scale):\n        pass\n")
    g = build_repair_graph(candidate_texts={"m.py": src},
                           target_texts={"m.py": src}, edits=[])
    assert g._spans_for("m.py", "render") == [(1, 2), (4, 5)]


def test_rr37_37_nan_features_wall_to_zero():
    """Red pre-fix: NaN rode into predict_proba — sigmoid(NaN)=NaN and
    the gate's NaN >= threshold accepted everything it cannot rank."""
    from capybase.calibration import features_to_vector
    assert features_to_vector(
        {"c": float("nan"), "d": 2.0}, ("c", "d")) == [0.0, 2.0]


def test_rr37_38_unreadable_and_exotic_charges_fold_honestly(tmp_path):
    """Red pre-fix: a chmod-000 journal crashed `capybase costs`; a
    U+2028 in a charge tore the record into two unreadable halves."""
    import os
    from capybase.cost_ledger import fold_costs
    s = tmp_path / "sess" / ".rebase-agent" / "sessions" / "s1"
    s.mkdir(parents=True)
    j = s / "journal.jsonl"
    import json as _json
    j.write_text(_json.dumps({
        "session_id": "s1", "event_type": "cost_recorded",
        "payload": {"mechanism": "a\u2028b", "wall_ms": 3, "tokens": 5}})
        + "\n", encoding="utf-8")
    out = fold_costs([tmp_path / "sess"])
    assert out["overall"]["records"] == 1
    os.chmod(j, 0)
    try:
        out2 = fold_costs([tmp_path / "sess"])   # pre-fix: raises
        assert out2.get("unreadable", 0) >= 1
    finally:
        os.chmod(j, 0o644)


def test_rr37_40_receiver_regexes_are_identifier_bounded(tmp_path):
    """Red pre-fix: `web.render()` matched receiver `b`; `return b - 1;`
    read as a DECLARATION with type `return`."""
    from capybase.search_expansion import (
        STRATEGY_DISTRIBUTED, STRATEGY_RECEIVER_OWNERSHIP, SearchExpander)
    (tmp_path / "x.cpp").write_text(
        "int b;\nint web;\nb.foo();\nweb.render();\ntab.hide();\n"
        "return b - 1;\n")
    d = SearchExpander(tmp_path).expand(STRATEGY_DISTRIBUTED, "foo")
    uses = [h.line_text for h in d.hits if h.kind == "same_data_use"]
    assert uses == ["b.foo();"]
    (tmp_path / "y.cpp").write_text("return b - 1;\nint b;\n")
    o = SearchExpander(tmp_path).expand(
        STRATEGY_RECEIVER_OWNERSHIP, "render")
    decls = [h.line_text for h in o.hits if h.kind == "receiver_decl"]
    assert all(not t.startswith("return ") for t in decls)


def test_rr37_41_probe_env_scrubs_the_git_context(monkeypatch):
    """Wiring pin (the RF-732 gate form): the probe env comes from the
    ONE scrub, not a hand-rolled 2-pop block."""
    import inspect
    import capybase.semantic_assurance as sa
    src = inspect.getsource(sa._run_one_version)
    assert "plumbing_env()" in src
    assert 'env.pop("GIT_DIR"' not in src


def test_rr37_42_u2028_evidence_records_load():
    """Red pre-fix: splitlines() tore the ensure_ascii=False record
    mid-JSON and the tolerant skip deleted it from the flywheel."""
    from capybase.experience import (
        ExperienceStore, PROVENANCE_DETERMINISTIC_PROVEN,
        RepairExperience)

    def _exp(keys, evidence):
        return RepairExperience(
            provenance=PROVENANCE_DETERMINISTIC_PROVEN,
            problem_keys=keys, problem_evidence=evidence,
            plan_id="plan-1", plan_origin="census",
            mechanisms=(), files=("f.py",), rewrites=(),
            rounds=1)

    p = tmp_path_local() / "exp.jsonl"
    store = ExperienceStore(p)
    store.append(_exp(("k2",), ()))
    store.append(_exp(("k1",), ("path/to\u2028file: reason",)))
    rows = ExperienceStore(p).load()
    assert {r.problem_keys for r in rows} == {("k1",), ("k2",)}
def tmp_path_local():
    import tempfile
    from pathlib import Path
    d = Path(tempfile.mkdtemp(prefix="rr3742-"))
    import atexit, shutil
    atexit.register(lambda: shutil.rmtree(d, ignore_errors=True))
    return d


def test_rr37_43_comment_rewrites_keep_the_files_endings():
    """Red pre-fix: the multi-line joins and the block interior were
    bare-LF — a rewritten CRLF comment became the file's only LF lines."""
    from capybase.comment_reconciler import _format_comment
    assert _format_comment(
        "note a\nnote b", "// old\r\n", "cpp") == "// note a\r\n// note b"
    assert _format_comment(
        "new note\nspanning two lines", "/* old\r\n */",
        "cpp") == "/* new note\r\nspanning two lines */"


def test_rr37_44_rebuilt_import_lines_keep_their_terminator():
    """Red pre-fix: endswith("\\n") is true of "\\r\\n" — the rebuilt
    line was the file's only LF line."""
    from capybase.file_linker import deduplicate_imports
    crlf = chr(13) + chr(10)
    src = ("use std::io;" + crlf + "use std::{io, sync::Arc};" + crlf
           + "fn main() {}" + crlf)
    text, _removed = deduplicate_imports(src)
    assert text.count(chr(10)) == text.count(crlf)


def test_rr37_45_cluster_injection_speaks_the_files_convention():
    """Red pre-fix: the keepends reconstruction was byte-exact but the
    INJECTED declaration carried its own bare "\n" — one LF line inside
    an otherwise-CRLF file under an accepted deterministic repair (the
    fix rode b909f873's sweep; this is its pin)."""
    from capybase.causal_validation import Diagnostic
    from capybase.cluster_repair import attempt_cluster_repairs
    from capybase.repair_graph import (
        CandidateEdit, build_repair_graph, extract_repair_cluster)
    cand = ("#include <stdio.h>\r\nint main(void) {\r\n    count++;\r\n"
            "    return 0;\r\n}\r\n")
    target = ("#include <stdio.h>\r\nstatic int count;\r\n"
              "int main(void) {\r\n    count++;\r\n    return 0;\r\n}"
              "\r\n")
    texts = {"main.c": cand}
    targets = {"main.c": target}
    edit = CandidateEdit(id="main.c:2-2", file="main.c", span=(2, 2),
                         before="int main(void) {",
                         after="int main(void) {", provenance="resolver")
    diag = Diagnostic(tool="gcc", message="'count' undeclared",
                      symbol="count", path="main.c", line=3)
    g = build_repair_graph(candidate_texts=texts, target_texts=targets,
                           edits=[edit], new_diagnostics=[diag])
    cluster = extract_repair_cluster(g, "D0:main.c:count",
                                     candidate_texts=texts)
    apps = attempt_cluster_repairs(cluster, graph=g,
                                   candidate_texts=texts,
                                   target_texts=targets,
                                   diagnostics=[diag])
    assert apps, "the injection must fire"
    out = apps[0].new_text
    assert "static int count;\r\n" in out     # pre-fix: ";\n"
    assert out.count("\n") == out.count("\r\n")


def test_rr37_46_malformed_priors_entries_disable_quietly():
    """Red pre-fix: a string "n" or JSON-null pass_rate loaded and
    detonated TypeError in prior_for — through the caller's advisory
    blanket, "disable priors" became "disable the accept report"."""
    import json
    from capybase.calibration_priors import load_priors, prior_for
    d = tmp_path_local() / "priors.json"
    d.write_text(json.dumps({
        "python": {"n": "22", "pass_rate": "0.9"},
        "rust": {"n": 30, "pass_rate": 0.8}}))
    table = load_priors(d)
    assert table is not None and set(table) == {"rust"}
    assert prior_for(table, "python") is None   # pre-fix: TypeError


def test_rr37_47_unreadable_configs_refuse_by_name(tmp_path):
    """Red pre-fix: a chmod-000 profile raised raw PermissionError past
    the CLI's handling."""
    import os
    from capybase.calibration_profile import ModelProfile
    p = tmp_path / "profile.json"
    p.write_text("{}")
    os.chmod(p, 0)
    try:
        assert ModelProfile.load(p) is None     # pre-fix: raises
    finally:
        os.chmod(p, 0o644)
    from capybase.provider_config import ProviderError, load_provider_file
    q = tmp_path / "provider.json"
    q.write_text("{}")
    os.chmod(q, 0)
    try:
        try:
            load_provider_file(q)
            raise AssertionError("must refuse")
        except ProviderError as e:
            assert "could not be read" in str(e)
    finally:
        os.chmod(q, 0o644)


def test_rr37_48_boolean_seats_refuse_non_booleans():
    """Red pre-fix: bool() coerced any truthy — `"json_mode": "false"`
    loaded as True with problems() empty."""
    from capybase.calibration_profile import ModelProfile
    try:
        ModelProfile.from_dict({"capability": {"json_mode": "false"},
                                "quality": {}, "prompt": {}})
        raise AssertionError("must refuse")
    except ValueError as e:
        assert "json_mode must be a boolean" in str(e)


def test_rr37_49_the_k9_refusal_is_named():
    """Red pre-fix: the documented limit fired as KeyError: 9."""
    from capybase.calibration_design import fractional_factorial_2k
    try:
        fractional_factorial_2k(list(range(9)))
        raise AssertionError("must refuse")
    except ValueError as e:
        assert "at most 8 factors" in str(e)


def test_rr37_50_the_test_runner_consumes_stdin():
    """Wiring pin (s27-85 at the spawn): an interactive test command
    must not inherit the orchestrator's terminal."""
    import inspect
    from capybase.adapters import tests as mod
    src = inspect.getsource(mod)
    i = src.index("subprocess.Popen(")
    assert "stdin=subprocess.DEVNULL" in src[i:i + 700]


def test_rr37_51_all_skipped_pytest_is_no_tests():
    """Red pre-fix: rc==0 with zero parsed tests certified `passed`."""
    from capybase.test_output import parse_pytest
    v = parse_pytest("== 10 skipped in 0.02s ==", "", returncode=0)
    assert v.kind == "no_tests"


def test_rr37_52_trailing_separator_symbols_never_match_everything():
    """Red pre-fix: bare='' and ''.find matched at EVERY index — any
    failure signal refuted a `std::`-shaped claim."""
    from capybase.revision import _signal_names
    assert _signal_names(
        "error: unresolved import in 'main.rs'", "std::") is False
    assert _signal_names("error (no details here)", "obj.") is False


def test_rr37_53_containment_is_token_bounded():
    """Red pre-fix: `return 1` matched inside `xreturn 1` — a corrupted
    candidate certified correct."""
    from capybase.quality import _is_correct
    assert _is_correct("xreturn 1", "return 1") is False
    assert _is_correct("foo(bar) bazzy qux", "foo(bar) baz") is False
    assert _is_correct("return 1", "return 1") is True


def test_rr37_03_v0_routes_by_the_mechanisms_own_gates():
    """Red pre-fix: bare basename substrings journaled a false reason
    for history.py / news_feed.py / authorship.go — paths the
    mechanisms decline."""
    from capybase.policy_v0 import routing_features
    def feats(path):
        return routing_features(SimpleNamespace(
            path=path, current=SimpleNamespace(text="a"),
            replayed=SimpleNamespace(text="b"),
            base=SimpleNamespace(text=""), refined_sides=None))
    assert feats("CHANGELOG.md")["changelog_path"] is True
    assert feats("src/history.py")["changelog_path"] is False
    assert feats("NEWS")["changelog_path"] is True
    assert feats("AUTHORS")["list_path"] is True
    assert feats("authorship.go")["list_path"] is False
