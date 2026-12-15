"""Round 44 REVIEW-REPORT-32 pins — phase 1: RR44-01 (RF-903, the
diagnostic-file identity law). Each pin is RED at HEAD stash-verified
and green after (the controls pass both sides, as always)."""

from __future__ import annotations

from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
# RR52-14: scripts/ helpers imported by two tests — ONE module-level
# path insert (the 8 per-call inserts — 7 duplicating conftest's src
# path, this one re-inserted per call — accumulated up to 8 duplicate
# sys.path entries per session)
import sys as _sys
_sys.path.insert(0, str(REPO / "scripts"))


def _R():
    from capybase.verification import _decl_def_signature_repair
    return _decl_def_signature_repair


# The firing fixture: a stale prototype above the definition — the
# diagnostic anchors at the DEFINITION line and the repair rewrites
# the prototype from the definition's own signature.
_PROTO_DEF = "\n".join((
    "void log_name(const char *name, int lvl);",
    "void log_name(int a) { }",
    "",
))

_DEF_LINE_MSG = "2:6: error: conflicting types for 'log_name'"


def _fire(msg: str):
    why: list[str] = []
    out = _R()(_PROTO_DEF, msg, "c", path="main/t.c", decline=why)
    return out, why


# ---------------------------------------------------------------------------
# RR44-01 — the harness's own diagnostic shapes fire the rung
# ---------------------------------------------------------------------------

def test_rr44_01_route_a_placeholder_fires():
    """Route A — _first_error_line path-strips the temp file to the
    literal ``<file>:`` placeholder; BY CONSTRUCTION the conflict
    file's own copy compiled, so the placeholder IS this unit. Under
    RR43-19's gate this read foreign and the rung was dead on the
    route."""
    out, why = _fire(f"<file>:{_DEF_LINE_MSG}")
    assert out is not None and not why
    assert out[0].splitlines()[0] == "void log_name(int a);"


def test_rr44_01_route_c_standalone_copy_fires():
    """Route C — _compile_ccs emits the raw mkstemp copy path; the copy
    IS the unit's text."""
    out, why = _fire(f"/tmp/tmpab12cd34.c:{_DEF_LINE_MSG}")
    assert out is not None and not why


def test_rr44_01_route_ap_preflight_wrap_fires():
    """Route A′ — the S28-345 preflight wraps the standalone's message
    in prose (S28-349 already rewrote the tmp stem to the unit path);
    the real path rides after the wrap's open paren."""
    out, why = _fire(
        "build: preflight syntax failure "
        f"(main/t.c:{_DEF_LINE_MSG})")
    assert out is not None and not why


def test_rr44_01_route_b_raw_control_fires():
    """Route B (the full build's raw path) — the one form the old gate
    accepted; unchanged by the fix (the control, green both sides)."""
    out, why = _fire(f"main/t.c:{_DEF_LINE_MSG}")
    assert out is not None and not why


def test_rr44_01_genuine_foreign_file_still_declines():
    """The law's teeth stay: a diagnostic naming a DIFFERENT file
    (inc/x.h vs main/t.c) survives every normalization and declines —
    a foreign file's line numbers may coincide with this unit's
    (RR43-19's anchor). Control, green both sides."""
    out, why = _fire(f"inc/x.h:{_DEF_LINE_MSG}")
    assert out is None
    assert why and why[0] == "foreign_file_diagnostic"


def test_rr44_01_resolver_normalization_shapes():
    """_resolve_diag_file's own laws: the placeholder and the mkstemp
    copy resolve to the unit; the wrap unwraps to the inner path; a
    foreign file and a repo file that merely LOOKS like a tempfile
    name pass through unchanged (the mkstemp shape is tmp + exactly
    eight alphanumerics — tmp_parser.c must never match)."""
    from capybase.verification import _resolve_diag_file
    u = "main/t.c"
    assert _resolve_diag_file("<file>", u) == u
    assert _resolve_diag_file("/tmp/tmpab12cd34.c", u) == u
    assert _resolve_diag_file("/var/tmp/tmpZZyy99xx.cpp", u) == u
    assert _resolve_diag_file(
        "build: preflight syntax failure (main/t.c", u) == "main/t.c"
    assert _resolve_diag_file("inc/x.h", u) == "inc/x.h"
    assert _resolve_diag_file("src/tmp_parser.c", u) == "src/tmp_parser.c"
    assert _resolve_diag_file("", u) == ""


def test_mkstemp_copy_names_with_underscore_match():
    """tempfile mints its random stem from an alphabet that includes
    the underscore, and the standalone compiles mint their copies with
    NamedTemporaryFile — so a name like tmpab1_c1d2.c is a real draw
    ("tmp" + eight alphabet characters), not an exotic one. Under the
    underscore-less class the matcher declined the harness's own
    diagnostic as a foreign file and the decl/def repair rung died on
    it."""
    from capybase.verification import _diag_file_matches
    assert _diag_file_matches("/var/tmp/tmpab1_c1d2.c", "src/x.c") is True


def test_rr44_01_foreign_decline_does_not_disarm_blockdedup():
    """Source law (the orchestrator seat): foreign_file_diagnostic
    rides the benign decline tuple — with the matcher normalizing the
    harness's own shapes, a SURVIVING foreign-file decline means the
    diagnostic genuinely names another file: the rung never engaged
    this unit's class, and blockdedup keeps its chance."""
    src = (REPO / "src" / "capybase" / "orchestrator.py").read_text()
    seat = src.split('_ds_diag[0] not in (')[1].split('):')[0]
    assert "foreign_file_diagnostic" in seat
    # the other four laws keep their engage semantics
    for reason in ("not_conflict_class", "not_c_family",
                   "no_fault_unit", "splice_failed"):
        assert reason in seat


# ---------------------------------------------------------------------------
# RR44-02 — a macro body is never the rewrite target (RF-904)
# ---------------------------------------------------------------------------

_MACRO_BUF = "\n".join((
    "#define LOG(x) log_name(x, 1);",
    "void log_name(long name, int lvl) {",
    "}",
    "",
))

_CONT_BUF = "\n".join((
    "#define LOG(x) \\",
    "    log_name(x, 1);",
    "void log_name(long name, int lvl) {",
    "}",
    "",
))


def test_rr44_02_macro_body_never_rewritten():
    """The probed harm: the #define BODY sits textually at brace depth
    0 exactly like a prototype — under the depth-0 law alone the
    matcher rewrote the macro's body line into the declaration
    (deleting the live call at every expansion site; the reviewer's
    real-clang drive went rc=1 → rc=0). A preprocessor line is never a
    rewrite target."""
    why: list[str] = []
    out = _R()(_MACRO_BUF,
              "t.c:2:6: error: conflicting types for 'log_name'",
              "c", path="t.c", decline=why)
    assert out is None
    assert why and why[0] == "no_declaration_found"


def test_rr44_02_backslash_continuation_declines():
    """The continuation sibling: a backslash-continued #define puts
    call-shaped
    text on lines that do NOT start with '#' (the directive's LAST
    body line — the one without a trailing backslash — matches decl_re
    exactly like a prototype) — the chain guard skips those too."""
    why: list[str] = []
    out = _R()(_CONT_BUF,
              "t.c:3:6: error: conflicting types for 'log_name'",
              "c", path="t.c", decline=why)
    assert out is None
    assert why and why[0] == "no_declaration_found"


def test_rr44_02_plain_prototype_control_fires():
    """Control (green both sides): the plain prototype above the
    definition still fires — the guard added no over-fire on the
    RR43-18/19 shapes."""
    buf = "\n".join((
        "void log_name(const char *n, int l);",
        "void log_name(int a) { }",
        "",
    ))
    why: list[str] = []
    out = _R()(buf, "t.c:2:6: error: conflicting types for 'log_name'",
              "c", path="t.c", decline=why)
    assert out is not None and not why
    assert out[0].splitlines()[0] == "void log_name(int a);"


def test_rr44_02_pp_continuation_chain_law():
    """_pp_continuation's own law: a line whose predecessor ends the
    chain is NOT inside a directive; the direct #-body line and the
    chained continuation are; the file's first line never is."""
    from capybase.verification import _pp_continuation
    m = ["#define X do { \\",
         "  foo(); \\",
         "} while (0)",
         "void f() {"]
    assert _pp_continuation(m, 0) is False
    assert _pp_continuation(m, 1) is True
    assert _pp_continuation(m, 2) is True
    assert _pp_continuation(m, 3) is False


# ---------------------------------------------------------------------------
# RR44-03 — the measurement close-out resurrected (RF-906)
# ---------------------------------------------------------------------------

def _lerw():
    import importlib.util
    import sys
    name = "lerw_rr44_phase1"
    spec = importlib.util.spec_from_file_location(
        name, REPO / "scripts" / "live_eval_realworld.py")
    m = importlib.util.module_from_spec(spec)
    sys.modules[name] = m
    try:
        spec.loader.exec_module(m)
    finally:
        sys.modules.pop(name, None)
    return m


def test_rr44_03_run_summary_writes_artifacts(tmp_path):
    """The resurrected close-out: the final results write, the
    INFRA_LOST re-score queue (RR43-22's fix depends on it — at HEAD
    the queue write sat in the dead tail and --skip-existing treated
    every dead-child row as done), and the honest denominator census.
    RED at HEAD: the function never ran (the tail was unreachable)."""
    m = _lerw()
    rows = [
        m.CaseResult(id="ok-1", language="c", dataset="d1"),
        m.CaseResult(id="dead-1", language="c", dataset="d1"),
    ]
    rows[0].verdict = "PASS"
    rows[1].verdict = "ESCALATE"
    rows[1].escalated = True
    rows[1].terminal_reason = "INFRA_LOST"
    out = tmp_path / "res.json"
    from types import SimpleNamespace
    m._emit_run_summary(rows, SimpleNamespace(out=str(out)), dropped=[])
    import json
    assert out.exists()
    assert len(json.loads(out.read_text())) == 2
    queue = json.loads((tmp_path / "re-score-queue.json").read_text())
    assert queue["cases"] == ["dead-1"]
    # the denominator excludes the infra row from the real set
    assert "INFRA_LOST" in queue["reason"]
    assert not (tmp_path / "repeat-flip-queue.json").exists()


def test_rr44_03_no_function_carries_a_dead_tail():
    """RF-906's detector, module-wide: a function whose body carries
    statements AFTER a top-level return is a refactoring scar (how the
    tail shipped and survived three review passes — _verdict_fold's
    insertion left 24 unreachable statements inside its own body while
    main ended at an unused assignment). RED at HEAD: _verdict_fold
    itself is flagged."""
    import ast
    tree = ast.parse(
        (REPO / "scripts" / "live_eval_realworld.py").read_text())
    flagged = [
        node.name for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef)
        for i, st in enumerate(node.body)
        if isinstance(st, ast.Return) and node.body[i + 1:]]
    assert flagged == []


def test_rr44_03_main_wires_the_summary():
    """Source law: main's live tail CALLS the close-out (the wiring the
    dead tail lost)."""
    src = (REPO / "scripts" / "live_eval_realworld.py").read_text()
    assert "_emit_run_summary(results, args, dropped)" in src
    # the call sits in main's live body, after the real-conflict set
    tail = src.split("def _emit_run_summary", 1)[0]
    assert "real_conflicts = [" in tail.split("def main")[1]


# ---------------------------------------------------------------------------
# RR44-04 — the accept-accounting writer (RF-908, RF-902's completion)
# ---------------------------------------------------------------------------

def test_rr44_04_single_attempt_seat_writer():
    """Source law: ``self._phase2_model_used = True`` has EXACTLY ONE
    writer — RR43-44's attempt seat past both decline gates (where a
    model call is actually attempted; the region round and the direct
    re-resolve both sit below it). The accept-accounting composition
    writer is GONE: it keyed on the accepted list's provenance
    composition, which carries PHASE-1 candidates and the zero-call
    side-fallback's products, so a zero-call decline round on a mixed
    file set the flag and suppressed the coherence reopen's single
    model slot on a file the phase-2 model never saw. RED at HEAD: the
    module carried two True-writers."""
    src = (REPO / "src" / "capybase" / "orchestrator.py").read_text()
    assert src.count("self._phase2_model_used = True") == 1
    # the composition expression is absent from the module
    assert 'not str(getattr(c, "provenance", "") or "")' \
           ".startswith(\"deterministic\")" not in src
    # the cross-method refresh survives (RR29-46's four getattr readers)
    assert 'if getattr(self, "_phase2_model_used", False):' in src


def test_rr44_04_fallback_keeps_phase1_provenance():
    """The report's probe leg, on the REAL fallback: a 2-unit accepted
    list (one deterministic candidate differing from the sides, one
    PHASE-1 llm_merge candidate equal to the majority side) — the
    fallback KEEPS the llm_merge candidate, so the zero-call round's
    accepted list carries a non-deterministic provenance: exactly the
    false-positive fuel the composition writer consumed."""
    from types import SimpleNamespace
    from capybase.whole_file_outcomes import _empty_repair_side_fallback
    u1 = SimpleNamespace(
        unit_id="u1", marker_span=(1, 2), original_worktree_text="a\nb\n",
        current=SimpleNamespace(text="side text\n"),
        replayed=SimpleNamespace(text="other\n"))
    u2 = SimpleNamespace(
        unit_id="u2", marker_span=(3, 4), original_worktree_text="c\nd\n",
        current=SimpleNamespace(text="side text\n"),
        replayed=SimpleNamespace(text="other2\n"))
    c1 = SimpleNamespace(
        resolved_text="det text\n",
        provenance="deterministic_source_current_only")
    c2 = SimpleNamespace(
        resolved_text="side text\n", provenance="llm_merge")
    out = _empty_repair_side_fallback([(u1, c1), (u2, c2)])
    assert out is not None  # u1 swapped — the fallback engaged
    kept = [c.provenance for _u, c in out]
    # the phase-1 model provenance rides the zero-call round's list
    assert "llm_merge" in kept
    # the swapped entry is the fallback's deterministic product
    assert "deterministic_source_current_only_fallback" in kept


# ---------------------------------------------------------------------------
# RR44-05 — the report's conclusion and feed agree (RF-909)
# ---------------------------------------------------------------------------

def test_rr44_05_p38_feed_nonempty():
    """The p38 drive through the PRODUCTION evidence route
    (parse_build_output → classify_delta): every NEW root diagnostic in
    an UNOWNED caller, baseline failing only in owned files. Under
    RR43-02's half-fix the report carried conclusion=
    CANDIDATE_REGRESSION with new_diagnostics=[], root_new=[], and
    new_families=[] (properties over the filtered list) — the authority
    override armed with an empty set and _try_causal_repair silently
    declined on the class the fix's own comment calls the causal loop's
    whole job. Tree-own is an AUDIT annotation now, never a feed
    filter."""
    from capybase.causal_validation import (
        classify_delta, parse_build_output, ValidationConclusion,
        ValidationEvidence, ValidatorOutcome)
    roots = ("/tmp/capybase-wt-xyz", "/repo")

    def ev_from_output(out, tree):
        diags = parse_build_output(out, driver_tool="make", roots=roots)
        return ValidationEvidence(
            validator="pre_continue", command="make -j4",
            outcome=ValidatorOutcome.FAIL, diagnostics=tuple(diags),
            tree_oid=tree, toolchain="gcc-13")

    cand = ev_from_output(
        "src/caller.cpp:7:3: error: 'get_parser' was not declared in "
        "this scope\n"
        "make: *** [Makefile:99: all] Error 2\n", "tree-c")
    base = ev_from_output(
        "src/owned.c:3:2: error: 'old_api' undeclared here "
        "(not in a function)\n", "tree-b")
    rep = classify_delta(base, cand, roots=roots,
                         owned_paths=("src/owned.c",))
    assert rep.conclusion is ValidationConclusion.CANDIDATE_REGRESSION
    # the feed: the unowned NEW root rides (the override's input)
    assert [d.path for d in rep.root_new_diagnostics] == \
        ["src/caller.cpp"]
    assert rep.new_families
    # the audit annotation survives — tree-own is recorded, not filtered
    assert rep.tree_owned == 1
    assert rep.tree_owned_paths == ["src/caller.cpp"]


def test_rr44_05_p38_feedback_text_nonempty():
    """The RR-F-13 blank-feedback hazard: root_new_diagnostics rendered
    for the retry/repair prompt returned empty on the p38 shape — a
    repair loop pointed at nothing."""
    from capybase.causal_validation import (
        classify_delta, parse_build_output, render_diagnostic,
        ValidationConclusion, ValidationEvidence, ValidatorOutcome)
    roots = ("/tmp/capybase-wt-xyz", "/repo")

    def ev_from_output(out, tree):
        diags = parse_build_output(out, driver_tool="make", roots=roots)
        return ValidationEvidence(
            validator="pre_continue", command="make -j4",
            outcome=ValidatorOutcome.FAIL, diagnostics=tuple(diags),
            tree_oid=tree, toolchain="gcc-13")

    cand = ev_from_output(
        "src/caller.cpp:7:3: error: 'get_parser' was not declared in "
        "this scope\n", "tree-c")
    base = ev_from_output(
        "src/owned.c:3:2: error: 'old_api' undeclared here\n", "tree-b")
    rep = classify_delta(base, cand, roots=roots,
                         owned_paths=("src/owned.c",))
    assert rep.conclusion is ValidationConclusion.CANDIDATE_REGRESSION
    text = "\n".join(render_diagnostic(d) for d in rep.root_new_diagnostics)
    assert "get_parser" in text and "src/caller.cpp" in text


# ---------------------------------------------------------------------------
# RR44-06 — the caller note's truth/bounds law (RF-909's rider)
# ---------------------------------------------------------------------------

def _note_repo(tmp_path, files: dict):
    import subprocess
    import os
    repo = tmp_path / "r"
    for rel, text in files.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
    subprocess.run(
        ["git", "-C", str(repo), "commit", "-qm", "x", "--no-verify"],
        check=True,
        env={**os.environ, "GIT_COMMITTER_NAME": "t",
             "GIT_COMMITTER_EMAIL": "t@x",
             "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@x"})
    return repo


def _note_unit(region, path="src/hdr.hpp"):
    from types import SimpleNamespace
    return SimpleNamespace(
        structural_metadata={}, language="cpp",
        base=SimpleNamespace(text=region),
        current=SimpleNamespace(text=region),
        replayed=SimpleNamespace(text=region)), path


def _stash(tmp_path, files, region, path="src/hdr.hpp"):
    from capybase.git_backend import GitBackend
    from capybase.orchestrator import Orchestrator
    from types import SimpleNamespace
    repo = _note_repo(tmp_path, files)
    (repo / path).write_text("#pragma once\n")
    import subprocess
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
    subprocess.run(
        ["git", "-C", str(repo), "commit", "-qm", "h", "--no-verify"],
        check=True,
        env={"GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@x",
             "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@x",
             "PATH": "/usr/bin:/bin:/usr/local/bin"})
    unit, upath = _note_unit(region, path)
    Orchestrator._stash_header_caller_note(
        SimpleNamespace(git=GitBackend(str(repo))), upath, unit)
    return unit.structural_metadata.get("header_caller_note", "")


def test_rr44_06_keyword_only_region_declines(tmp_path):
    """The report's pin: the duckdb-shaped region whose identifiers are
    all keywords/common words produced a note asserting compile
    dependence over lines matching only 'void'/'const' — masked,
    stoplisted extraction declines instead."""
    note = _stash(
        tmp_path,
        {"src/a.cpp": "void f() { int x = 1; }\n",
         "src/b.cpp": "const int g = 2;\n"},
        "const unsigned long context_string_size;\n")
    assert note == ""


def test_rr44_06_word_boundary_and_earned_framing(tmp_path):
    """The real-repo drive: a genuine call line (g->GetTokenizer())
    earns the strong framing; the substring bait (CONTEXTS — the old
    un-word-boundary grep matched 'context' inside it) never rides."""
    note = _stash(
        tmp_path,
        {"src/catalog.cpp": "auto &t = g->GetTokenizer();\n",
         "benchmark/bench.cpp": "void f() { int CONTEXTS = 1; }\n"},
        "const Tokenizer &GetTokenizer() const;\n")
    assert "HOW THE TREE USES THIS FILE" in note
    assert "catalog.cpp" in note
    assert "GetTokenizer();" in note
    assert "CONTEXTS" not in note      # word-boundary law
    # RR52-15: the old `assert "void" not in ... or "void(void)" not
    # in ...` was a degenerate or-assert — the first disjunct
    # constant-true in-fixture (the region carries no `void`, so no
    # derived symbol can be), the second reachable only on a literal
    # no regression produces. The RR44-06 void law stated directly:
    # the region's keyword-only decl never leaks a symbol into the
    # note.
    assert "void" not in note.lower(), note


def test_rr44_06_bare_mentions_read_unverified(tmp_path):
    """The framing law's other arm: only bare word mentions (no
    sym(/./-> use position) degrade honestly to "references,
    UNVERIFIED" — never "must keep these compiling"."""
    note = _stash(
        tmp_path,
        {"src/m.cpp": "Parser Parser Parser\n" * 20},
        "void Parser::Run();\n")
    assert "UNVERIFIED" in note
    assert "must keep these compiling" not in note
    # per-file match cap: 20 bare mention lines contribute at most 2
    assert note.count("src/m.cpp") <= 2


# ---------------------------------------------------------------------------
# RR44-07 — the head law's siblings (RF-895's riders)
# ---------------------------------------------------------------------------

def _rr44_07(buf, def_line, path="t.c"):
    why: list[str] = []
    out = _R()(
        buf, f"{path}:{def_line}:6: error: conflicting types for "
        f"'log_name'", "c", path=path, decline=why)
    return out, why


def test_rr44_07_pointer_split_emits_typed_prototype():
    """(a) the pointer/call-conv sibling: `int` newline
    `*log_name(...)` previously skipped the walk (the prefix is
    non-empty) and emitted the TYPELESS `*log_name(...)` — gcc accepts
    it, so RR43-20's harm survived one sibling over. The star-only
    prefix is the split shape; the type lives above."""
    buf = "\n".join((
        "void log_name(int a);",
        "int",
        "*log_name(long name, int lvl)",
        "{",
        "}",
        "",
    ))
    out, why = _rr44_07(buf, 3)
    assert out is not None and not why
    assert out[0].splitlines()[0] == "int *log_name(long name, int lvl);"


def test_rr44_07_pointer_head_without_prefix_declines():
    """(a′) a pointer declarator with no resolvable head line declines
    BY NAME — never the typeless star form."""
    buf = "\n".join((
        "void log_name(int a);",
        "*log_name(long name, int lvl)",
        "{",
        "}",
        "",
    ))
    out, why = _rr44_07(buf, 2)
    assert out is None
    assert why and why[0] == "pointer_head_unresolved"


def test_rr44_07_head_comment_never_joins():
    """(c) a `//` comment on the head line previously joined RAW into
    the rewritten declaration (`int  // returns the level log_name(...)`)
    — the gate rejected, but the revalidation and the tried-mark were
    spent. The comment is stripped from the joined prefix."""
    buf = "\n".join((
        "void log_name(int a);",
        "int  // returns the level",
        "log_name(long name, int lvl)",
        "{",
        "}",
        "",
    ))
    out, why = _rr44_07(buf, 3)
    assert out is not None and not why
    first = out[0].splitlines()[0]
    assert first == "int log_name(long name, int lvl);"
    assert "//" not in first


def test_rr44_07_decl_attributes_ride_the_rewrite():
    """(b) `__attribute__((weak))` on the declaration is CODEGEN
    (binding/visibility the def may simply not restate), not part of
    the conflicting type — it rides the rewrite instead of being
    silently dropped (gcc rc=0 either way, the symbol's binding
    flipped). Storage classes do NOT ride (control below): static IS
    the linkage conflict and the definition is the truth."""
    buf = "\n".join((
        "__attribute__((weak)) void log_name(const char *n);",
        "void log_name(int a) { }",
        "",
    ))
    out, why = _rr44_07(buf, 2)
    assert out is not None and not why
    assert out[0].splitlines()[0] == \
        "__attribute__((weak)) void log_name(int a);"


def test_rr44_07_storage_class_stays_def_aligned():
    """(b′ control, green both sides): static decl + plain def rewrites
    def-aligned (dropping static IS the fix — internal-linkage decl
    with external def is the conflicting-types error)."""
    buf = "\n".join((
        "static void log_name(int a);",
        "void log_name(int a) { }",
        "",
    ))
    out, why = _rr44_07(buf, 2)
    assert out is not None and not why
    assert out[0].splitlines()[0] == "void log_name(int a);"


# ---------------------------------------------------------------------------
# RR44-08/09 — the terminal_reason consumer law (RF-907)
# ---------------------------------------------------------------------------

def _load_script(name):
    import importlib.util
    import sys
    spec = importlib.util.spec_from_file_location(
        name, REPO / "scripts" / f"{name}.py")
    m = importlib.util.module_from_spec(spec)
    sys.modules[name] = m
    try:
        spec.loader.exec_module(m)
    finally:
        sys.modules.pop(name, None)
    return m


def test_rr44_08_infra_row_reads_other_environment():
    """The INFRA_LOST row (RR43-22's dead-child shape: verdict=ESCALATE,
    terminal_reason=INFRA_LOST, the death-class reason) previously fell
    through every infra predicate — verdict-prefix, reason-prefix,
    class — and landed ACTIONABLE at distance R4, filling the harvest
    work list with infrastructure rows."""
    m = _load_script("harvest_analysis")
    row = {
        "verdict": "ESCALATE",
        "terminal_reason": "INFRA_LOST",
        "reason": "case child died before writing a result "
                  "(memory ceiling or crash — TRIAL-R46 IC19)",
        "escalated": True,
        "matches_oracle": 0.41,
    }
    out = m.classify_resolution_distance(row)
    assert out["status"] == "OTHER_ENVIRONMENT"
    assert out["distance"] == "N/A"
    # control: a genuine resolver escalation stays actionable
    out2 = m.classify_resolution_distance({
        "verdict": "ESCALATE", "escalated": True,
        "reason": "compiler authority: pre-continue build failed",
        "matches_oracle": 0.41,
    })
    assert out2["status"] == "ACTIONABLE"


def test_rr44_09_census_names_its_exclusion():
    """The PASS+infra drive: the infra row still shows as ESCALATE in
    the verdict table — the excluded_by_reason count is the only thing
    distinguishing a small clean denominator from a systematic spawn
    failure."""
    m = _load_script("harvest_census")
    out = m._verdict_census([
        {"id": "ok", "verdict": "PASS", "dataset": "d",
         "terminal_reason": ""},
        {"id": "dead", "verdict": "ESCALATE", "dataset": "d",
         "terminal_reason": "INFRA_LOST"},
    ])
    assert out["real_conflicts"] == 1
    assert out["verdicts"]["ESCALATE"] == 1  # still visible in the table
    assert out["excluded_by_reason"] == {"INFRA_LOST": 1}  # and NAMED


# ---------------------------------------------------------------------------
# RR44-10 — cleanup's fsdecode pair (RF-881's round-trip form)
# ---------------------------------------------------------------------------

def test_rr44_10_hostile_path_common_dir_and_clean(tmp_path):
    """The report's probe: a repo under a \\xff\\xfe directory with a
    linked worktree. errors="replace" mangled the common-dir path,
    is_dir() failed, _git_common_dir returned None, and the audit
    listed the REAL main worktree as an owned worktree to remove;
    :273's read_text(encoding="utf-8") under ``except OSError`` alone
    still crashed (UnicodeDecodeError is a ValueError). fsdecode-on-
    bytes round-trips both."""
    import os
    import shutil
    import subprocess
    from capybase import cleanup as C
    from tests.conftest import byte_transparent_mkdtemp
    # the scratch goes where the raw \xff bytes can be a name: a tmpfs,
    # not the pytest tmp root, whose filesystem refuses them at mkdir
    base = byte_transparent_mkdtemp(prefix="capy-r44-10-")
    try:
        _rr44_10_drive(base)
    finally:
        shutil.rmtree(base, ignore_errors=True)


def _rr44_10_drive(base):
    import os
    import subprocess
    from capybase import cleanup as C
    hostile = base / os.fsdecode(b"h\xff\xfffe")
    hostile.mkdir()
    main = hostile / "main"
    subprocess.run(["git", "init", "-q", str(main)], check=True)
    env = {**os.environ, "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@x",
           "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@x"}
    subprocess.run(["git", "-C", str(main), "commit", "-qm", "x",
                    "--allow-empty", "--no-verify"], check=True, env=env)
    wt = hostile / "wt"
    subprocess.run(["git", "-C", str(main), "worktree", "add", "-q",
                    str(wt), "-b", "wtx"], check=True, env=env)
    # the linked worktree's common dir resolves to the MAIN .git —
    # not None (the mangled-path blindness)
    assert C._git_common_dir(wt) == (main / ".git").resolve()
    # and the recovery tool completes from the main worktree (the :273
    # UnicodeDecodeError past the OSError-only belt)
    C.clean_capybase_state(main, dry_run=True)


# ---------------------------------------------------------------------------
# RR44-11 — the validator replays the applier's order (RF-894's
# completion)
# ---------------------------------------------------------------------------

def test_rr44_11_permuted_created_chain_declines():
    """The report's probe: (1,0)[a,b,c] + (3,3)[X] + (1,2)[q] —
    validated clean in DECLARED order (X's fit counted only the
    creation) while the applier's ascending replay shrank the file
    under X's span and it landed as a clamp-append (['q','c','X']).
    The created-chain fit check now counts deltas in the APPLY order
    (ascending, stable on equal starts) from the FULL per-file set."""
    from capybase.plan_simulate import _apply_operations
    from capybase.replay_plan import ReplayOperation
    ops = [
        ReplayOperation("O1", "n.py", (1, 0), ("a", "b", "c"), "direct"),
        ReplayOperation("O2", "n.py", (3, 3), ("X",), "direct"),
        ReplayOperation("O3", "n.py", (1, 2), ("q",), "direct"),
    ]
    work, reasons = _apply_operations({}, ops)
    assert reasons and "O2" in reasons[0] and "does not fit" in reasons[0]


def test_rr44_11_permuted_insertion_chain_stays_consistent():
    """The sibling (2,1)[i1,i2] permutation: the validator and the
    applier now AGREE (both speak the accumulated coordinates of the
    ascending replay — RR28-23's law), so the plan validates and lands
    exactly where the apply order puts line 3 — the replace overwrites
    i2, which IS what (3,3) means after a before-line-2 insertion.
    Control/documentation: green both sides, the landing asserted so a
    future validator/applier split shows here first."""
    from capybase.plan_simulate import _apply_operations
    from capybase.replay_plan import ReplayOperation
    ops = [
        ReplayOperation("O1", "n.py", (1, 0), ("a", "b", "c"), "direct"),
        ReplayOperation("O2", "n.py", (3, 3), ("X",), "direct"),
        ReplayOperation("O3", "n.py", (2, 1), ("i1", "i2"), "direct"),
    ]
    work, reasons = _apply_operations({}, ops)
    assert not reasons
    assert work["n.py"] == ["a", "i1", "X", "b", "c"]


# ---------------------------------------------------------------------------
# RR44-12 — the funnel quarantine's cap/render/crash band
# ---------------------------------------------------------------------------

def _funnel_events(names):
    return [{"seq": i, "event_type": n, "payload": {}}
            for i, n in enumerate(names, 1)]


def _load_funnel():
    import importlib.util
    import sys
    name = "attribution_funnel_rr44"
    spec = importlib.util.spec_from_file_location(
        name, REPO / "scripts" / "attribution_funnel.py")
    m = importlib.util.module_from_spec(spec)
    sys.modules[name] = m
    try:
        spec.loader.exec_module(m)
    finally:
        sys.modules.pop(name, None)
    return m


def test_rr44_12_quarantine_dedups_and_keeps_late_names():
    """RF-867's law on RR43-49's own bucket: 40 foo_declined events
    filled the 32-slot list and the 41st DISTINCT name (bar_rescued)
    never landed — cap-without-flag, the disease the bucket was built
    to catch."""
    m = _load_funnel()
    evs = _funnel_events(["foo_declined"] * 40 + ["bar_rescued"])
    fun = m.build_funnel("c/1", evs)
    names = [q["event"] for q in fun["quarantine"]]
    assert names == ["foo_declined", "bar_rescued"]
    by = {q["event"]: q["n"] for q in fun["quarantine"]}
    assert by["foo_declined"] == 40 and by["bar_rescued"] == 1


def test_rr44_12_quarantine_renders_and_survives_nonstrings():
    """The bucket shows in the HUMAN report (the comment called it
    "visible" while _render never read it), and a non-string
    event_type (None/int) no longer raises TypeError where the old
    pre-bucket code fell through."""
    m = _load_funnel()
    evs = _funnel_events(["foo_declined", "bar_rescued"]) + [
        {"seq": 9, "event_type": None, "payload": {}},
        {"seq": 10, "event_type": 42, "payload": {}}]
    fun = m.build_funnel("c/1", evs)
    text = m._render(fun, None)
    assert "[quarantine]" in text
    assert "foo_declined" in text


# ---------------------------------------------------------------------------
# RR44-13 — the fixup audit's fsdecode pair (RF-881's round-trip form)
# ---------------------------------------------------------------------------

def test_rr44_13_distinct_hostile_names_do_not_collide():
    """The report's probe: two parents each touching a DIFFERENT
    non-UTF-8 name (a\xff vs a\xfe) — errors="replace" mapped both to
    a\ufffd, the sides read equal, and the surface = {a\ufffd} fed the
    S30-233 arm/disarm audit a fixup surface that does not exist (the
    true intersection is empty). fsdecode-on-bytes keeps them
    distinct."""
    import os
    import shutil
    import subprocess
    from tests.conftest import byte_transparent_mkdtemp
    # RR52-14: scripts/ is not on conftest's path — one module-level
    # insert (below REPO) replaces this per-call site
    from audit_human_fixup_surface import fixup_surface
    base = byte_transparent_mkdtemp(prefix="capy-r44-13-")
    try:
        clone = base / "clone"
        subprocess.run(["git", "init", "-q", "-b", "main", str(clone)],
                       check=True)
        env = {**os.environ, "GIT_COMMITTER_NAME": "t",
               "GIT_COMMITTER_EMAIL": "t@x",
               "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@x"}
        (clone / "keep.txt").write_text("k\n")
        subprocess.run(["git", "-C", str(clone), "add", "-A"], check=True)
        subprocess.run(["git", "-C", str(clone), "commit", "-qm", "base",
                        "--no-verify"], check=True, env=env)
        subprocess.run(["git", "-C", str(clone), "checkout", "-q", "-b",
                        "p1"], check=True)
        (clone / os.fsdecode(b"a\xff")).write_bytes(b"one\n")
        subprocess.run(["git", "-C", str(clone), "add", "-A"], check=True)
        subprocess.run(["git", "-C", str(clone), "commit", "-qm", "p1",
                        "--no-verify"], check=True, env=env)
        subprocess.run(["git", "-C", str(clone), "checkout", "-q",
                        "main"], check=True)
        subprocess.run(["git", "-C", str(clone), "checkout", "-q", "-b",
                        "p2"], check=True)
        (clone / os.fsdecode(b"a\xfe")).write_bytes(b"two\n")
        subprocess.run(["git", "-C", str(clone), "add", "-A"], check=True)
        subprocess.run(["git", "-C", str(clone), "commit", "-qm", "p2",
                        "--no-verify"], check=True, env=env)
        subprocess.run(["git", "-C", str(clone), "checkout", "-q",
                        "main"], check=True)
        subprocess.run(["git", "-C", str(clone), "merge", "-q", "--no-ff",
                        "-m", "m", "p2"], check=True, env=env)
        ms = subprocess.run(
            ["git", "-C", str(clone), "rev-parse", "HEAD"],
            capture_output=True, text=True).stdout.strip()
        vs1, vs2, surface = fixup_surface(clone, ms, "conflict.c")
        assert vs1 != vs2          # the two names stay DISTINCT
        assert surface == set()    # the true intersection is empty
    finally:
        shutil.rmtree(base, ignore_errors=True)


# ---------------------------------------------------------------------------
# RR44-14 — the tolerant journal loader routes through the canonical
# reader (RF-900's completion)
# ---------------------------------------------------------------------------

def test_rr44_14_nonobject_json_lines_skip_counted(tmp_path):
    """The probed hole: a ``null`` line (valid JSON, non-object) parsed
    fine under the hand-rolled loader and raised AttributeError at
    _post_accept_activity's .get in the main thread at the wall check;
    torn lines were dropped uncounted. Routed through the canonical
    iter_journal_events: skipped by the shape law, the accept signal
    survives."""
    m = _lerw()
    jp = tmp_path / "journal.jsonl"
    jp.write_text(
        '{"seq": 1, "session_id": "s", "event_type": "candidate_accepted", '
        '"payload": {}}\n'
        "null\n"
        "42\n"
        '"proc-macro noise"\n'
        '{"seq": 2, "session_id": "s", "event_type": "gather_summary", '
        '"payload": {}}\n')
    events = m._journal_events_tolerant(jp)
    assert events is not None
    assert [e.get("event_type") for e in events] == [
        "candidate_accepted", "gather_summary"]
    # the post-accept consumer survives the same journal
    assert m._post_accept_activity([jp]) != ""


def test_rr44_14_none_contract_unchanged(tmp_path):
    """Control (green both sides): an unreadable/absent journal folds
    as None — the historical shape the callers key on."""
    m = _lerw()
    assert m._journal_events_tolerant(
        tmp_path / "absent.jsonl") is None  # journal_lines: absent = None


# ---------------------------------------------------------------------------
# RR44-15 — the specificity weight is strictly carrier-dominant
# ---------------------------------------------------------------------------

def test_rr44_15_long_prose_never_displaces_the_entity_list():
    """Probed by the report through the real merge: prose of
    24/900/1001 chars keeps the carrier, but 1500 chars displaced it —
    the ×1000 carrier head start loses to unbounded prose (message has
    no cap). The prose term is capped at the carrier constant, making
    the carrier STRICTLY dominant as K intended."""
    from capybase.conflict_model import VerificationWarning
    from capybase.critic_dedup import _dedupe_critic_warnings

    def warn(msg, du=None):
        detail = {"dropped_units": du} if du else {}
        return VerificationWarning(
            validator="verifier_model", message=msg, detail=detail)

    class _SameEmbedder:  # every pair at cosine 1.0 — the merge fires
        def embed(self, texts):
            return [[1.0, 0.0] for _ in texts]

    carrier = warn("dropped foo function", [("function", "foo")])
    long_prose = warn("may drop side intent: " + "x" * 1500)
    out = _dedupe_critic_warnings([carrier, long_prose], _SameEmbedder())
    assert len(out) == 1
    assert out[0].detail and out[0].detail.get("dropped_units") == \
        [("function", "foo")]  # the CARRIER survived


# ---------------------------------------------------------------------------
# RR44-17 — the scanner's bounds law (RF-905)
# ---------------------------------------------------------------------------

def test_rr44_17_digit_run_head_is_linear():
    """A pure DIGIT-run head drove the $-anchored head search
    quadratic (probed: 20k → 0.65s, 40k → 2.7s) — the RR43-21 pin
    covered the colon-free-LETTERS class only. The head parse now
    searches the line's last 256 characters: both sizes complete in
    milliseconds and the anchor still resolves."""
    import time
    from capybase.verification import _decl_def_conflict_scan
    for n in (20000, 40000):
        msgs = "x" + "9" * n + ":12:34: error: conflicting types for 'foo'"
        t0 = time.perf_counter()
        r = _decl_def_conflict_scan(msgs)
        dt = time.perf_counter() - t0
        assert r is not None and r[0] == 12 and r[1] == "foo"
        assert dt < 0.5, f"digit-run {n} took {dt:.2f}s"


def test_rr44_17_builtin_mismatch_note_never_captures():
    """The optional-quote core's first hit on "conflicting types for
    built-in function 'x' [-Wbuiltin-declaration-mismatch]" captured
    sym='built' and the scan RETURNED — the true conflict on the next
    line was never examined (the base ASCII-quote-required core
    skipped the line). The capture now declines the -in continuation
    and the scan reaches the real symbol."""
    from capybase.verification import _decl_def_conflict_scan
    msgs = (
        "t.c:3:6: error: conflicting types for built-in function "
        "'log_name' [-Wbuiltin-declaration-mismatch]\n"
        "t.c:9:1: error: conflicting types for 'log_name'; have "
        "'void(long, int)'\n")
    assert _decl_def_conflict_scan(msgs) == (9, "log_name", "t.c")
    # and the plain quoted shape (the RR43-21 base) is unchanged
    assert _decl_def_conflict_scan(
        "src/x.c:5:1: error: conflicting types for 'cfg'") == \
        (5, "cfg", "src/x.c")


# ---------------------------------------------------------------------------
# RR44-18 — the obligation swallow's non-measured sentinel (RF-910)
# ---------------------------------------------------------------------------

def test_rr44_18_sentinel_key_reads_stall_not_continue():
    """The report's probe through the REAL key/verdict chain, 6-slot
    lineage, prev (1,0,2,1,1,2): the honest key with obligations
    regressed to 3 reads STALL ('obligations regressed'); the OLD
    erased key (obligations 0) read CONTINUE — a wholly unproductive
    repair earned another model round on a dimension never measured.
    The sentinel (the PREVIOUS slot carried forward) also reads
    stall-eligible: it never claims progress."""
    from capybase.repair_loop import LoopState
    prev = (1, 0, 2, 1, 1, 2)
    honest = (1, 0, 2, 1, 1, 3)
    erased = (1, 0, 0, 1, 1, 3)
    sentinel = (1, 0, 2, 1, 1, prev[-1])
    st = LoopState()
    verdicts = {
        name: st.post_repair_verdict(key, prev)
        for name, key in (("honest", honest), ("erased", erased),
                          ("sentinel", sentinel))
    }
    assert verdicts["erased"] != verdicts["honest"], (
        "the erased key must differ from the honest one")
    assert verdicts["sentinel"] == verdicts["honest"], (
        "the sentinel must read exactly like the honest stall, not the "
        "erased continue")


def test_rr44_18_counts_or_declines_source_law():
    """Source law: the swallow is named (obligations_accounting_failed
    journaled), the failed accounting carries the previous obligations
    slot (never a silent 0), and the census row carries failed=."""
    src = (REPO / "src" / "capybase" / "orchestrator.py").read_text()
    # RR57-89's carry block grew the seat — the window widens with it
    seat = src.split("obl_preserved = obl_regressed = 0")[1][:6000]
    assert "obligations_accounting_failed" in seat
    # LAW-MOVED (RR57-89): the carry reads the slots it means —
    # obligations is slot 2, residuals slot 3 (prev_key[-1] was
    # cumulative_scope: a stalled unmeasured round read as strict
    # improvement and burned another model round).
    assert "prev_key[2] if prev_key else 0" in seat
    assert "prev_key[3] if prev_key else 0" in seat
    assert "prev_key[-1]" not in seat
    assert '"failed": _obl_failed' in seat
    # the telemetry-grade claim is gone from the seat
    assert "telemetry-grade" not in seat


# ---------------------------------------------------------------------------
# RR44-19 — the cargo reader's line-shape law (RF-911)
# ---------------------------------------------------------------------------

def test_rr44_19_nonobject_json_counts_torn_never_raises():
    """The probed hole: '42', 'null', 'true', '"proc-macro noise"'
    lines (legal JSON-lines output) parsed fine and raised
    AttributeError at msg.get — escaping every belt into verify_file,
    destroying the Rust syntax verification for the unit instead of
    the honest checked=False abstain. The reader's line contract is
    json.loads + isinstance(dict), else counted-torn."""
    from capybase.adapters.lsp import _parse_cargo_messages
    out = ('{"reason":"compiler-message","message":{"spans":[],"message":"x"}}\n'
           "42\n"
           "null\n"
           "true\n"
           '"proc-macro noise"\n')
    diags, torn = _parse_cargo_messages(out, "src/lib.rs")
    assert torn == 4
    assert len(diags) >= 1  # the real compiler message survived


def test_rr44_19_unlink_missing_ok_rider():
    """Source law (RR43-39's reattributed residue): the tmp target's
    unlink carries missing_ok — a concurrent clean between the probe
    and the unlink no longer aborts the created-parents walk."""
    src = (REPO / "src" / "capybase" / "adapters" / "lsp.py").read_text()
    assert "target_path.unlink(missing_ok=True)" in src
    assert "target_path.unlink()" not in src


# ---------------------------------------------------------------------------
# RR44-29 — the churn guard's surgical witness (RF-913)
# ---------------------------------------------------------------------------

def test_rr44_29_guard_semantics_survive_both_surgeries():
    """The report's two surgery shapes, both of which passed EVERY
    shipped pin: (a) `_churned = list(_unowned)` — a COMPLETE
    ownership-only regression (every unowned SECOND touch rejected
    regardless of history — the p38-breaking first cut); (b) a
    silently-disabled churn leg (`and False`) — the law dead with the
    suite green. This pin parses the REAL guard's AST: the churn
    membership test (`f in _causal_unowned_tried`) must gate the
    comprehension, the reject must key on _churned with the
    unowned_path_churn reason, the tried-set update must exist, and no
    constant-False may defuse the guard. VERIFIED BY REAL SOURCE
    SURGERY: both mutations of this file's own guard block fail it."""
    import ast
    import inspect
    from capybase.orchestrator import Orchestrator
    src = inspect.getsource(Orchestrator._try_causal_repair)
    import textwrap
    tree = ast.parse(textwrap.dedent(src))
    # the comprehension assigning _churned
    churn_assigns = [
        n for n in ast.walk(tree)
        if isinstance(n, ast.Assign)
        and getattr(n.targets[0], "id", "") == "_churned"]
    assert churn_assigns, "the churn-membership assignment must exist"
    comp = churn_assigns[0].value
    assert isinstance(comp, ast.ListComp), (
        "an ownership-only regression (list(_unowned)) removes the "
        "comprehension — the p38-breaking first cut")
    # the membership test gates it — with no constant defusal
    ifs = comp.generators[0].ifs
    assert ifs, "the comprehension must filter"
    flat = ast.unparse(ifs[0]) if len(ifs) == 1 else \
        " and ".join(ast.unparse(i) for i in ifs)
    assert "_causal_unowned_tried" in flat, (
        "the filter must key on the TRIED set, not bare ownership")
    assert "False" not in flat and "True" not in flat, (
        "no constant may defuse the churn leg")
    # the reject keys on _churned with the named reason
    assert "unowned_path_churn" in src
    reject = src.split("unowned_path_churn")[0][-200:]
    assert "if _churned" in reject, (
        "the reject must key on the CHURNED set (never bare _unowned)")
    # the tried-set update precedes the write path
    assert "_causal_unowned_tried.update(_unowned)" in src


def test_rr44_07_nested_paren_attributes_balance():
    """The review pass's catch: the non-greedy attribute regex clipped
    the closing paren on nested-paren arguments —
    __attribute__((visibility("default"))) emitted ...("default"))
    (malformed; a wasted gate round). _decl_attributes balances."""
    buf = "\n".join((
        '__attribute__((visibility("default"))) void log_name(const char *n);',
        "void log_name(int a) { }",
        "",
    ))
    out, why = _rr44_07(buf, 2)
    assert out is not None and not why
    first = out[0].splitlines()[0]
    assert first == (
        '__attribute__((visibility("default"))) '
        'void log_name(int a);')


def test_decl_attributes_finds_the_next_attribute_on_the_masked_line():
    """A quoted or commented keyword between two real attributes must not
    become an attribute: the next search runs on the MASKED line (the walk
    already does — the search between attributes did not), so what is
    appended is a real attribute, never a raw span of a string/comment."""
    from capybase.verification import _decl_attributes
    commented = (
        "int f(void) __attribute__((unused)) "
        "/* see __attribute__((noreturn)) docs */ "
        "__attribute__((deprecated));")
    assert _decl_attributes(commented) == [
        "__attribute__((unused))", "__attribute__((deprecated))"]
    quoted = (
        'int f(void) __attribute__((unused)) "say __attribute__((noreturn))" '
        "__attribute__((deprecated));")
    assert _decl_attributes(quoted) == [
        "__attribute__((unused))", "__attribute__((deprecated))"]
