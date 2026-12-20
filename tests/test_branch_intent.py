"""Tests for branch final-intent summaries (#9 step 6).

A structural (non-LLM) summary of the source branch's net effect per file:
which symbols changed in which commits, and the final state (added/removed/
changed). Computed once per rebase from the source commits' patches.
"""

from __future__ import annotations

from capybase.branch_intent import BranchIntent, build_branch_intent
from capybase.history import RebasePlan, ReplayCommit


def _commit(oid, subject, files, index):
    return ReplayCommit(
        oid=oid, parent_oid="p", subject=subject, body_summary="",
        touched_files=files, diffstat={}, patch_id="", index=index,
    )


def _plan(commits):
    return RebasePlan(
        source_commits=commits, target_base_oid="base", target_tip_oid="tip",
        source_tip_oid="src", created_at="now",
    )


def _patch(path, added=(), removed=()):
    """Build a single-file patch with added/removed definition lines."""
    lines = [f"diff --git a/{path} b/{path}", "--- a/" + path, "+++ b/" + path,
             "@@ -1,1 +1,1 @@"]
    for d in removed:
        lines.append(f"-def {d}():")
        lines.append(f"-    pass")
    for d in added:
        lines.append(f"+def {d}():")
        lines.append(f"+    pass")
    return "\n".join(lines).encode()


# ---------------------------------------------------------------------------
# basic extraction
# ---------------------------------------------------------------------------


def test_no_plan_yields_empty_intent():
    assert build_branch_intent(None, {}).empty


def test_empty_source_commits_yields_empty_intent():
    plan = _plan([])
    assert build_branch_intent(plan, {}).empty


def test_single_commit_adding_a_symbol():
    """One commit adding parse_config → file intent with an 'added' symbol."""
    c1 = _commit("c1", "add config", ["cfg.py"], 1)
    plan = _plan([c1])
    patches = {"c1": _patch("cfg.py", added=["parse_config"])}
    intent = build_branch_intent(plan, patches)
    assert not intent.empty
    assert len(intent.files) == 1
    f = intent.files[0]
    assert f.path == "cfg.py"
    assert "parse_config" in f.added
    assert "parse_config" in f.symbols_changed


def test_symbol_touched_across_multiple_commits_lists_positions():
    """parse_config changed in commits 3, 7, 8 → positions [3,7,8]."""
    commits = [
        _commit("c1", "s1", ["cfg.py"], 1),
        _commit("c2", "s2", ["other.py"], 2),
        _commit("c3", "edit parse", ["cfg.py"], 3),
        _commit("c4", "s4", ["cfg.py"], 4),
    ]
    # commits 1, 3, 4 touch cfg.py and modify parse_config.
    plan = _plan(commits)
    patches = {
        "c1": _patch("cfg.py", added=["parse_config"]),
        "c3": _patch("cfg.py", added=["parse_config"]),  # re-edited
        "c4": _patch("cfg.py", added=["parse_config"]),  # re-edited
    }
    intent = build_branch_intent(plan, patches)
    f = intent.files[0]
    assert f.path == "cfg.py"
    assert f.symbols_changed["parse_config"] == {1, 3, 4}


def test_removed_symbol_marked_removed():
    """A symbol deleted across the branch → 'removed' tag."""
    c1 = _commit("c1", "rm helper", ["cfg.py"], 1)
    plan = _plan([c1])
    patches = {"c1": _patch("cfg.py", removed=["old_helper"])}
    intent = build_branch_intent(plan, patches)
    f = intent.files[0]
    assert "old_helper" in f.removed


def test_render_block_lists_files_and_symbols():
    c1 = _commit("c1", "add", ["cfg.py"], 1)
    plan = _plan([c1])
    patches = {"c1": _patch("cfg.py", added=["parse_config"])}
    intent = build_branch_intent(plan, patches)
    block = intent.render_block()
    assert "Branch final intent" in block
    assert "cfg.py" in block
    assert "parse_config" in block
    assert "added" in block


def test_render_block_empty_when_no_changes():
    c1 = _commit("c1", "noop", ["cfg.py"], 1)
    plan = _plan([c1])
    # A patch with no definition changes (e.g. only a comment edit).
    patches = {"c1": b"diff --git a/cfg.py b/cfg.py\n@@ -1,1 +1,1 @@\n+# comment\n"}
    intent = build_branch_intent(plan, patches)
    assert intent.render_block() == ""


# ---------------------------------------------------------------------------
# multi-file patches
# ---------------------------------------------------------------------------


def test_multi_file_patch_split_per_file():
    """A commit touching two files attributes changes to each."""
    c1 = _commit("c1", "two files", ["cfg.py", "util.py"], 1)
    plan = _plan([c1])
    # A combined patch with two diff --git sections.
    combined = (
        _patch("cfg.py", added=["parse_config"])
        + b"\n"
        + _patch("util.py", added=["normalize"])
    )
    intent = build_branch_intent(plan, {"c1": combined})
    paths = {f.path for f in intent.files}
    assert paths == {"cfg.py", "util.py"}


def test_files_sorted_most_changed_first():
    """The file with the most symbol changes is listed first."""
    c1 = _commit("c1", "many", ["cfg.py", "util.py"], 1)
    plan = _plan([c1])
    combined = (
        _patch("cfg.py", added=["a", "b", "c"])
        + b"\n"
        + _patch("util.py", added=["only_one"])
    )
    intent = build_branch_intent(plan, {"c1": combined})
    assert intent.files[0].path == "cfg.py"  # 3 symbols > 1 symbol


def _quoted_patch(path, added=(), removed=()):
    """A single-file patch whose header carries git's QUOTED path form
    (paths with spaces are always quoted)."""
    lines = [f'diff --git "a/{path}" "b/{path}"',
             f"--- a/{path}", f"+++ b/{path}", "@@ -1,1 +1,1 @@"]
    for d in removed:
        lines.append(f"-def {d}():")
        lines.append("-    pass")
    for d in added:
        lines.append(f"+def {d}():")
        lines.append("+    pass")
    return "\n".join(lines).encode()


def test_rr_n57_quoted_path_sections_split_per_file():
    """RR-N-57: git QUOTES paths containing spaces — the old bare
    'a/'-prefix regex never matched, so an all-quoted commit hit the
    whole-patch-to-every-file fallback and a mixed commit folded the
    quoted section into the PRECEDING file's segment."""
    # the all-quoted leg: each file carries ONLY its own symbols
    c1 = _commit("c1", "spaces", ["my file.py", "other file.py"], 1)
    plan = _plan([c1])
    combined = (_quoted_patch("my file.py", added=["mine"]) + b"\n"
                + _quoted_patch("other file.py", added=["other"]))
    intent = build_branch_intent(plan, {"c1": combined})
    by_path = {f.path: set(f.symbols_changed) for f in intent.files}
    assert by_path.get("my file.py") == {"mine"}, by_path
    assert by_path.get("other file.py") == {"other"}, by_path
    # the mixed leg: the quoted section no longer rides the unquoted
    # file's segment
    c2 = _commit("c2", "mixed", ["cfg.py", "my file.py"], 1)
    plan2 = _plan([c2])
    mixed = (_patch("cfg.py", added=["parse_config"]) + b"\n"
             + _quoted_patch("my file.py", added=["mine"]))
    intent2 = build_branch_intent(plan2, {"c2": mixed})
    by_path2 = {f.path: set(f.symbols_changed) for f in intent2.files}
    assert by_path2.get("cfg.py") == {"parse_config"}, by_path2
    assert by_path2.get("my file.py") == {"mine"}, by_path2


def test_rr16_04_deletions_keep_their_path_and_go_defs_visible():
    """RR16-04: _split_patch_by_file used the b/PATH unconditionally —
    a deleted file's destination is /dev/null, so EVERY deletion in the
    branch collapsed into one bogus 'dev/null' bucket (probe pre-fix:
    ['dev/null', 'dev/null'] for two distinct deletions), blinding the
    intent prompt to what was actually removed. The ADD/REM definition
    regexes also omitted Go func and const/static (probe: '+func
    ServeHTTP' no match). Deletions now carry their pre-delete path;
    func/const/static join the keyword family."""
    from types import SimpleNamespace as NS
    from capybase.branch_intent import (
        _ADD_DEF_RE, _REM_DEF_RE, _split_patch_by_file,
    )

    commit = NS(touched_files=["src/legacy.py", "src/old.py"])
    patch = (
        b"diff --git a/src/legacy.py b/dev/null\n"
        b"--- a/src/legacy.py\n+++ /dev/null\n"
        b"@@ -1,1 +0,0 @@\n-def old_one():\n"
        b"diff --git a/src/old.py b/dev/null\n"
        b"--- a/src/old.py\n+++ /dev/null\n"
        b"@@ -1,1 +0,0 @@\n-def old_two():\n"
    )
    assert [f for f, _ in _split_patch_by_file(patch, commit)] == \
        ["src/legacy.py", "src/old.py"]

    # controls: additions/renames still carry the b/ destination
    assert [f for f, _ in _split_patch_by_file(
        b"diff --git a/x.py b/src/renamed.py\n"
        b"--- a/x.py\n+++ b/src/renamed.py\n", NS(touched_files=[]))
    ] == ["src/renamed.py"]

    # the definition family: Go func + const/static added, controls hold
    assert _ADD_DEF_RE.match("+func ServeHTTP(w) {").group(1) == "ServeHTTP"
    assert _REM_DEF_RE.match("-const MAX: u32 = 3;").group(1) == "MAX"
    assert _ADD_DEF_RE.match("+static int helper(void) {").group(1) == \
        "helper"
    assert _ADD_DEF_RE.match("+def foo():").group(1) == "foo"
    assert _ADD_DEF_RE.match("+pub fn encode(&self) {").group(1) == "encode"


def test_rr18_20_signature_modifications_render_changed():
    """RR18-20 (fails pre-fix): a commit modifying a function's
    SIGNATURE (-def execute(query): / +def execute(query,
    timeout=None):) put the name in BOTH per-commit sets, the
    removed-loop ran after the added-loop, and the net state read
    REMOVED — the intent prompt then told the model the branch
    deleted the function, and it obligingly deleted every call
    site. A same-commit add+remove is a modification: the name
    lands in NEITHER net set and the renderer's own 'changed' tag
    names it."""
    c1 = _commit("c1", "sig change", ["q.py"], 1)
    plan = _plan([c1])
    patch = (
        "diff --git a/q.py b/q.py\n--- a/q.py\n+++ b/q.py\n"
        "@@ -1,1 +1,1 @@\n"
        "-def execute(query):\n-    pass\n"
        "+def execute(query, timeout=None):\n+    pass\n"
    ).encode()
    intent = build_branch_intent(plan, {"c1": patch})
    f = intent.files[0]
    assert "execute" not in f.removed          # pre-fix: removed
    assert "execute" not in f.added            # not a clean add
    block = f.render()
    assert "- execute: changed" in block       # the honest tag
    # and a GENUINE removal (remove-only) still reads removed
    c2 = _commit("c2", "rm", ["cfg.py"], 1)
    p2 = _plan([c2])
    intent2 = build_branch_intent(
        p2, {"c2": _patch("cfg.py", removed=["old_helper"])})
    assert "old_helper" in intent2.files[0].removed


def test_rr18_21_body_only_edits_keep_the_file_in_the_intent():
    """RR18-21 (fails pre-fix): the parser scanned only added/
    removed DEFINITION lines — a branch of pure body edits (bug
    fixes inside existing functions, no def-line change) produced
    zero symbols, and `if not b['symbols']: continue` dropped the
    FILE entirely: a pure bug-fix branch rendered no intent block
    at all. Git stamps each hunk header with the enclosing
    definition's head (the @@ tail), so the context names the
    function: it rides the symbols record and renders 'changed'."""
    c1 = _commit("c1", "fix validation", ["server.py"], 1)
    plan = _plan([c1])
    patch = (
        "diff --git a/server.py b/server.py\n--- a/server.py\n"
        "+++ b/server.py\n@@ -12,7 +12,7 @@ def handle_request(req):\n"
        "-    if not check(token):\n+    if not verify_strict(token):\n"
    ).encode()
    intent = build_branch_intent(plan, {"c1": patch})
    assert not intent.empty                     # pre-fix: empty
    f = intent.files[0]
    assert f.path == "server.py"
    # the symbols record keys the render (FileIntent exposes
    # added/removed; the changed names ride the render)
    block = f.render()
    assert "- handle_request: changed" in block


def test_rr20_01_empty_patch_early_exit_returns_the_full_arity():
    """RR20-01 (fails pre-fix with ValueError): the empty-patch early
    exit returned a 2-tuple while the happy path (and the caller's
    unpack) carry 3 — any route handing the seam b"" crashed at the
    unpack. The exit now returns the signature's full shape."""
    from capybase.branch_intent import _parse_file_patch
    added, removed, contexts = _parse_file_patch(b"")
    assert added == set() and removed == set() and contexts == set()


def test_rr20_02_ephemeral_symbols_are_net_zero_not_phantom_removals():
    """RR20-02 (fails pre-fix): a symbol ADDED in one branch commit and
    DELETED in a later one never existed in the upstream base — its
    net delta against base is ZERO. The old accumulator filed it under
    'removed', and the renderer's precedence rendered 'removed:
    dump_state' — the prompt claiming the branch deleted an upstream
    function that never existed (the hallucination vector). It now
    cancels out of both sets and renders 'changed'."""
    c1 = _commit("c1", "add wrapper", ["m.py"], 1)
    c3 = _commit("c3", "inline wrapper", ["m.py"], 3)
    plan = _plan([c1, c3])
    patches = {
        "c1": _patch("m.py", added=["dump_state"]),
        "c3": _patch("m.py", removed=["dump_state"]),
    }
    intent = build_branch_intent(plan, patches)
    f = intent.files[0]
    assert "dump_state" not in f.removed        # pre-fix: removed
    assert "dump_state" not in f.added
    assert "- dump_state: changed" in f.render()


def test_rr20_02_mirror_removed_then_restored_is_net_zero():
    """RR20-02's mirror leg (the report's blueprint missed it; the
    symmetric law): a BASE symbol removed in one branch commit and
    restored in a later one still exists at the tip — net zero. The
    old accumulator filed it under 'added' (the prompt claiming the
    branch introduced a symbol base already had)."""
    c1 = _commit("c1", "temporarily drop", ["m.py"], 1)
    c2 = _commit("c2", "restore", ["m.py"], 2)
    plan = _plan([c1, c2])
    patches = {
        "c1": _patch("m.py", removed=["calc_totals"]),
        "c2": _patch("m.py", added=["calc_totals"]),
    }
    intent = build_branch_intent(plan, patches)
    f = intent.files[0]
    assert "calc_totals" not in f.added         # pre-fix: added
    assert "calc_totals" not in f.removed
    assert "- calc_totals: changed" in f.render()


def test_rr20_02_three_commit_interleave_resolves_to_tip():
    """add(c1) -> remove(c2) -> add(c3): the tip HAS the symbol and
    base does NOT — the honest net is 'added' (the interleave the
    cancel-and-continue law must still resolve correctly)."""
    c1 = _commit("c1", "a", ["m.py"], 1)
    c2 = _commit("c2", "b", ["m.py"], 2)
    c3 = _commit("c3", "c", ["m.py"], 3)
    plan = _plan([c1, c2, c3])
    patches = {
        "c1": _patch("m.py", added=["fresh"]),
        "c2": _patch("m.py", removed=["fresh"]),
        "c3": _patch("m.py", added=["fresh"]),
    }
    intent = build_branch_intent(plan, patches)
    f = intent.files[0]
    assert "fresh" in f.added
    assert "fresh" not in f.removed
    assert "- fresh: added" in f.render()


def test_rr20_51_space_paths_split_at_the_true_separator():
    """RR20-51 (fails pre-fix: an unquoted path containing " b/"
    split at the IN-PATH's own " b/" — 'a/app b/c.py b/app b/c.py'
    read old='app', new='c.py b/app b/c.py'): the unquoted leg is
    greedy to the LAST " b/" (the separator between the two path
    copies); quoted forms, plain paths, and dev/null deletions
    unchanged; a mixed quoted/unquoted shape falls to the
    whole-patch fallback (advisory, no crash)."""
    from capybase.branch_intent import _split_patch_by_file

    c = _commit("c1", "touch spaced", ["app b/config.py"], 1)
    hdr = "diff --git a/app b/config.py b/app b/config.py\n"
    body = hdr + "--- a/app b/config.py\n+++ b/app b/config.py\n@@ -1 +1 @@\n-x\n+y\n"
    out = list(_split_patch_by_file(body.encode(), c))
    assert [p for p, _ in out] == ["app b/config.py"]
    assert b"-x" in out[0][1]              # the section body rides

    # quoted control
    c2 = _commit("c2", "q", ["my file.py"], 1)
    q = ('diff --git "a/my file.py" "b/my file.py"\n'
         "--- a/my file.py\n+++ b/my file.py\n@@ -1 +1 @@\n-x\n+y\n")
    out2 = list(_split_patch_by_file(q.encode(), c2))
    assert [p for p, _ in out2] == ["my file.py"]

    # plain + deletion controls
    c3 = _commit("c3", "p", ["x.py"], 1)
    plain = "diff --git a/x.py b/x.py\n@@ -1 +1 @@\n-x\n+y\n"
    assert [p for p, _ in _split_patch_by_file(plain.encode(), c3)] == ["x.py"]
    c4 = _commit("c4", "d", ["gone.py"], 1)
    dele = "diff --git a/gone.py b/dev/null\n@@ -1 +0,0 @@\n-x\n"
    assert [p for p, _ in _split_patch_by_file(dele.encode(), c4)] == ["gone.py"]

    # mixed shape: falls to the whole-patch fallback, no crash
    c5 = _commit("c5", "m", ["z.py"], 1)
    mixed = 'diff --git a/z.py "b/z.py"\n@@ -1 +1 @@\n-x\n+y\n'
    out5 = list(_split_patch_by_file(mixed.encode(), c5))
    assert [p for p, _ in out5] == ["z.py"]


def test_rr23_21_export_and_scoped_pub_definitions_are_symbols():
    """RR23-21 (fails pre-fix): the definition regexes' prefix group
    carried only `pub`/`async` — TypeScript/JS `export` and
    `export default` (nearly every public symbol in a modern TS
    codebase) and Rust's SCOPED visibility `pub(crate)`/`pub(super)`/
    `pub(in ...)` (the idiomatic library-internal form) all MISSED,
    so `export function calculateTax` and `pub(crate) fn
    verify_checksum` read as unstructured line edits: no `added`,
    no `symbols_changed`, and the branch intent under-reported the
    architecture the branch actually introduced. CALIBRATION: the
    blueprint still missed its own first PoC — `function` was not
    in the keyword family (`func` cannot match `function`: no \\s+
    follows the `func` inside it), so `function` joins the set
    alongside interface/type."""
    from capybase.branch_intent import (
        _ADD_DEF_RE, _HUNK_CTX_RE, _REM_DEF_RE,
    )
    adds = {
        "+export function calculateTax(rate: number) {":
            "calculateTax",
        "+export default class Router {": "Router",
        "+export async function f() {": "f",
        "+pub(crate) fn verify_checksum(buf: &[u8]) -> bool {":
            "verify_checksum",
        "+pub(in crate::sub) async fn deep() {": "deep",
        "+pub(super) struct Wrapper {": "Wrapper",
        "+export const MAX = 3;": "MAX",
        "+interface Session {": "Session",
        "+type ResultT = int;": "ResultT",
    }
    for line, name in adds.items():
        m = _ADD_DEF_RE.search(line)
        assert m and m.group(1) == name, line   # pre-fix: all None
    # the removed mirror follows suit
    assert _REM_DEF_RE.search(
        "-export function calculateTax() {").group(1) == "calculateTax"
    # hunk-header context: git stamps the enclosing def head with
    # the same qualifiers (RR18-21's channel, now qualifier-aware)
    assert _HUNK_CTX_RE.search(
        "@@ -1,2 +3,4 @@ pub(crate) fn inner()").group(1) == "inner"
    assert _HUNK_CTX_RE.search(
        "@@ -1,2 +3,4 @@ export function calcTax()").group(1) \
        == "calcTax"
    # prose/continuation lines never match (no false positives)
    for line in ("+    exported = True", "+publisher = 3",
                 "+funcy town", "+exporting stuff"):
        assert _ADD_DEF_RE.search(line) is None, line
    # the full flow: a TS-flavored patch lands its symbols in the
    # intent (added + symbols_changed), not as unstructured edits
    c1 = _commit("c1", "ts feature", ["events.ts"], 1)
    ts_patch = (
        "diff --git a/events.ts b/events.ts\n"
        "--- a/events.ts\n+++ b/events.ts\n@@ -1,1 +1,1 @@\n"
        "+export function calculateTax(rate: number) {\n"
        "+    return rate * 2;\n"
        "+}\n"
        "+pub(crate) fn not_rust_just_lines() {\n").encode()
    intent = build_branch_intent(_plan([c1]), {"c1": ts_patch})
    f = intent.files[0]
    assert "calculateTax" in f.added             # pre-fix: absent
    assert "calculateTax" in f.symbols_changed    # pre-fix: absent
    assert "not_rust_just_lines" in f.added


def test_c_family_definitions_name_the_symbol_not_the_type():
    """For ``def``/``fn``/``func``/``function`` the token after the
    keyword is the name. The ``static``/``const`` keywords were added
    for the C-family forms — ``static void foo(void)``, ``const int x
    = 5;`` — and there the token after the keyword is the TYPE: the
    intent block named ``void`` where the function belonged, never
    named the function, and the netting reasoned about ``int``. An
    optional run of type words now stands between the keyword and the
    captured name."""
    from capybase.branch_intent import (
        _ADD_DEF_RE, _HUNK_CTX_RE, _REM_DEF_RE,
    )
    adds = {
        "+static int helper(void) {": "helper",
        "+static void brand_new_helper(int x)": "brand_new_helper",
        "+static unsigned long long cache_size(void)": "cache_size",
        "+static inline const int limit(void)": "limit",
        "+const char *prog_name = \"x\";": "prog_name",
        "+static uint32_t mask = 7;": "mask",
        "+static struct config *cfg(void)": "cfg",
        "+static enum state initial(void)": "initial",
        "+enum class Color {": "Color",
    }
    for line, name in adds.items():
        m = _ADD_DEF_RE.match(line)
        assert m and m.group(1) == name, (line, m and m.group(1))
    m = _REM_DEF_RE.match("-static void doomed(int x)")
    assert m and m.group(1) == "doomed"
    m = _HUNK_CTX_RE.match("@@ -1,2 +3,4 @@ static void foo(void)")
    assert m and m.group(1) == "foo"      # pre-fix: void

    # Python, Go, Rust and TypeScript define the name right after the
    # keyword: no type word follows it, and a name that merely looks
    # like one (a ``_t`` suffix, a tag word) is still the name
    unchanged = {
        "+def foo():": "foo",
        "+async def foo_t(x):": "foo_t",
        "+class Foo:": "Foo",
        "+class Foo_t(Base):": "Foo_t",
        "+func ServeHTTP(w)": "ServeHTTP",
        "+type Foo_t struct {": "Foo_t",
        "+type Point struct {": "Point",
        "+const Pi = 3.14": "Pi",
        "+pub(crate) fn verify_checksum(buf)": "verify_checksum",
        "+struct Foo {": "Foo",
        "+struct Foo_t {": "Foo_t",
        "+enum E {": "E",
        "+const N: usize = 1;": "N",
        "+export function calculateTax(rate)": "calculateTax",
        "+interface Foo_t extends Base {": "Foo_t",
        "+type ResultT = int;": "ResultT",
        "+export const MAX = 3;": "MAX",
    }
    for line, name in unchanged.items():
        m = _ADD_DEF_RE.search(line)
        assert m and m.group(1) == name, (line, m and m.group(1))

    # the full flow: the added function lands in the intent under its
    # own name, and the type words name nothing
    c1 = _commit("c1", "add helper", ["engine.c"], 1)
    patch = (
        "diff --git a/engine.c b/engine.c\n"
        "--- a/engine.c\n+++ b/engine.c\n@@ -1,3 +1,4 @@\n"
        "+static void brand_new_helper(int x) {\n"
        "+    return;\n+}\n"
        "-static int doomed(int x) {\n-    return;\n-}\n"
    ).encode()
    f = build_branch_intent(_plan([c1]), {"c1": patch}).files[0]
    assert "brand_new_helper" in f.added         # pre-fix: absent
    assert "doomed" in f.removed
    assert not {"void", "int"} & set(f.symbols_changed)   # pre-fix: void
    assert "- brand_new_helper: added" in f.render()
    assert "- doomed: removed" in f.render()

    # a body-only edit inside a qualifier-led function: the hunk
    # header names the function, not its return type
    patch2 = (
        "diff --git a/engine.c b/engine.c\n--- a/engine.c\n"
        "+++ b/engine.c\n@@ -12,7 +12,7 @@ static void foo(void)\n"
        "-    if (!check(x))\n+    if (!verify_strict(x))\n"
    ).encode()
    f2 = build_branch_intent(_plan([c1]), {"c1": patch2}).files[0]
    assert "- foo: changed" in f2.render()       # pre-fix: "- void"
