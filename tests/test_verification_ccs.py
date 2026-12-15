"""Tests for the C/C++ compile floor (gcc/clang -fsyntax-only).

These exercise ``_compile_ccs`` directly and (in later-added test sections) the
``CcsSyntaxValidator`` per-unit check and the ``verify_file`` C/C++ branch. The
gcc/g++-backed tests skip when the compiler is absent (CI without a toolchain);
the wiring / graceful-degrade tests run unconditionally via monkeypatch.
"""

from __future__ import annotations

import json
import shutil

import pytest

from capybase.verification import (
    VerificationEngine,
    _compile_ccs,
    _is_ccs_resolution_error,
    _parse_cc_error_location,
    _is_cc_werror_warning,
    _missing_make_target,
    VerificationContext,
    CcsSyntaxValidator,
)
from capybase.conflict_model import (
    ConflictSide,
    ConflictUnit,
    CandidateResolution,
)
from capybase.config import ValidationConfig


GCC = shutil.which("gcc")
GXX = shutil.which("g++")
skip_no_gcc = pytest.mark.skipif(GCC is None, reason="gcc not installed")
skip_no_gxx = pytest.mark.skipif(GXX is None, reason="g++ not installed")


# ---------------------------------------------------------------------------
# _compile_ccs (real gcc/g++)
# ---------------------------------------------------------------------------


@skip_no_gcc
def test_compile_c_clean_source():
    ok, msg = _compile_ccs("int main(void) { return 0; }\n", cc_path="gcc",
                           std="c11", suffix=".c")
    assert ok is True
    assert msg == "cc ok"


@skip_no_gcc
def test_compile_c_detects_syntax_error():
    # Missing semicolon — a true parse error gcc must catch.
    src = "int main(void) { return 0 }\n"
    ok, msg = _compile_ccs(src, cc_path="gcc", std="c11", suffix=".c")
    assert ok is False
    # gcc format: "file:line:col: error: ..."; the message carries the error.
    assert "error" in msg
    assert "expected" in msg


@skip_no_gxx
def test_compile_cpp_clean_source():
    ok, msg = _compile_ccs("int main() { return 0; }\n", cc_path="g++",
                           std="c++17", suffix=".cpp")
    assert ok is True
    assert msg == "cc ok"


@skip_no_gxx
def test_compile_cpp_detects_syntax_error():
    # Unterminated string — a parse error.
    src = 'int main() { char *s = "unterminated; return 0; }\n'
    ok, msg = _compile_ccs(src, cc_path="g++", std="c++17", suffix=".cpp")
    assert ok is False
    assert "error" in msg


@skip_no_gcc
def test_compile_ccs_std_rejects_bogus():
    # An unrecognized -std= makes gcc emit a flag error (gcc: error: ...).
    ok, msg = _compile_ccs("int main(void){return 0;}\n", cc_path="gcc",
                           std="c999", suffix=".c")
    assert ok is False
    assert "error" in msg or "unrecognized" in msg


@skip_no_gcc
def test_compile_ccs_header_file_compiles_standalone():
    # Headers (.h) are valid translation units under -fsyntax-only (declarations
    # only); gcc needs no .c driver wrapper. This pins the header edge case.
    hdr = "#ifndef H\n#define H\nint add(int a, int b);\n#endif\n"
    ok, msg = _compile_ccs(hdr, cc_path="gcc", std="c11", suffix=".h")
    assert ok is True, msg


@skip_no_gcc
def test_compile_ccs_missing_binary_raises_file_not_found():
    # A missing compiler raises FileNotFoundError — the caller gates on this to
    # report "not checked" rather than a false failure.
    with pytest.raises(FileNotFoundError):
        _compile_ccs("int main(void){return 0;}\n",
                     cc_path="definitely-not-a-real-compiler-xyz",
                     std="c11", suffix=".c")


# ---------------------------------------------------------------------------
# _is_ccs_resolution_error (semantic vs parse classification; no toolchain)
# ---------------------------------------------------------------------------


def test_is_ccs_resolution_error_classifies_semantic():
    # Each semantic pattern → True (deferred to Phase B; not a per-unit defect).
    semantic = [
        "x.c:5:3: error: use of undeclared identifier 'foo'",
        "x.c:2:12: error: implicit declaration of function 'foo' "
        "[-Wimplicit-function-declaration]",
        "x.cpp:10:5: error: 'bar' was not declared in this scope",
        "x.c:3:2: error: 'T' has not been declared",
        "x.cpp:8:3: error: no matching function for call to 'f'",
        "x.cpp:9:3: error: cannot convert 'int' to 'char*'",
        "x.c:4:8: error: invalid use of incomplete type 'struct S'",
        "x.cpp:12:4: error: 'x' is not a member of 'Foo'",
        "x.cpp:1:1: error: 'Bar' does not name a type",
        # gcc wording for undefined typedef (project-internal type defined in a
        # sibling header standalone gcc can't see). The gcc analog of clang's
        # "does not name a type". Surfaced in the C live-eval (sqlite vdbe.h,
        # btree.h, vdbeInt.h referencing u8, BtCursor, sqlite3_vfs).
        "src/vdbe.h:42:3: error: unknown type name 'u8'",
        "src/vdbeInt.h:64:3: error: unknown type name 'BtCursor'",
        "x.cpp:7:3: error: 'class Foo' has no member named 'baz'",
        "x.cpp:1: undefined reference to `symbol'",
        # Missing project-internal headers — standalone gcc has no -I flags, so
        # any sibling #include is unresolved. The C analog of "undeclared
        # identifier": an artifact of compiling out of TU context. Surfaced in
        # the C live-eval (redis server.h, sqlite sqliteInt.h) as false-positive
        # hard failures that escalated sim-0.99 merges.
        "src/pubsub.c:30:10: fatal error: server.h: No such file or directory",
        "x.c:14:10: fatal error: sqliteInt.h: No such file or directory",
    ]
    for msg in semantic:
        assert _is_ccs_resolution_error(msg), f"expected True for: {msg!r}"


def test_ccs_syntax_validator_defers_missing_header():
    """A C fragment that #includes a project-internal header (server.h,
    sqliteInt.h) must NOT hard-fail the per-unit CcsSyntaxValidator — the header
    is unresolved only because standalone gcc has no -I flags. The whole-file
    build command (make) is the authoritative oracle for these. Regression guard
    for the C live-eval escalations (redis pubsub.c, sqlite mutex_w32.c)."""
    import capybase.verification as vmod
    # Force _resolve_tool so the gcc path engages (not the
    # absent-compiler skip). The missing-header error then defers via the
    # semantic filter. RR51-19: the old "/usr/bin/gcc" literal was EXEC'D
    # as a real binary — on a machine with gcc elsewhere the
    # graceful-degrade arm returned ccs_syntax_checked: False and the
    # test failed at the checked-assert; the module's own GCC (which
    # which-gcc resolved, with the sibling skip gate) is the honest
    # sentinel.
    if GCC is None:
        pytest.skip("gcc not installed")
    monkey = pytest.MonkeyPatch()
    monkey.setattr(vmod, "_resolve_tool", lambda name: GCC)
    try:
        worktree = (
            "int compute(int n) {\n"
            "<<<<<<< H\n"
            "    return n + 1;\n"
            "=======\n"
            "    return n + 2;\n"
            ">>>>>>> b\n"
            "}\n"
        )
        u = _unit(worktree=worktree, language="c", marker_span=(1, 3))
        # resolved_text is valid C, but standalone gcc will fail on the (absent)
        # sibling header. The semantic filter must defer it → passed=True.
        res = _verify(CcsSyntaxValidator(), u,
                      _candidate('#include "server.h"\n    return n + 1;\n'))
        assert res.passed, res.message  # deferred, not failed
        assert res.features["ccs_syntax_checked"] is True
        assert res.features["syntax_passed"] is True
    finally:
        monkey.undo()


def test_is_ccs_resolution_error_surfaces_parse_errors():
    # Parse errors don't match any semantic pattern → False (surfaced as defects).
    parse = [
        "x.c:5:3: error: expected ';' before '}' token",
        "x.c:1:1: error: expected '=', ',', ';', 'asm' or '__attribute__'",
        "x.c:2:5: error: stray '\\342' in program",
        "x.c:3:1: error: unterminated string literal",
        "x.c:4:8: error: missing terminating \" character",
        "x.c:5:3: error: expected expression before '}' token",
        "x.c:6:1: error: expected declaration specifiers or '...' before 'x'",
    ]
    for msg in parse:
        assert not _is_ccs_resolution_error(msg), f"expected False for: {msg!r}"


def test_is_ccs_resolution_error_empty_and_none():
    assert not _is_ccs_resolution_error("")
    assert not _is_ccs_resolution_error(None)  # type: ignore[arg-type]


def test_is_ccs_resolution_error_case_insensitive():
    # gcc/clang message case can vary by locale/version; matching is case-blind.
    assert _is_ccs_resolution_error("Error: Use of Undeclared Identifier 'x'")
    assert _is_ccs_resolution_error("X.C:1:1: ERROR: Cannot Convert 'int'")


# ---------------------------------------------------------------------------
# CcsSyntaxValidator (per-unit; mirrors test_syntax_repair.py shape)
# ---------------------------------------------------------------------------


def _unit(*, base="", current="", replayed="", worktree=None, language="c",
          marker_span=(0, 0)):
    wt = worktree if worktree is not None else base
    ext = ".cpp" if language in ("cpp", "c++") else ".c"
    return ConflictUnit(
        session_id="s", step_index=0, path=f"a{ext}", language=language,
        conflict_type="UU", unit_id="u", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=base),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=current),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=replayed),
        original_worktree_text=wt, marker_span=marker_span,
    )


def _candidate(resolved=""):
    return CandidateResolution(
        candidate_id="c", unit_id="u", model_name="m",
        prompt_version="v", resolved_text=resolved,
    )


def _verify(validator, unit, candidate):
    ctx = VerificationContext(unit=unit, candidate=candidate, config=ValidationConfig())
    return validator.verify(ctx)


# A minimal self-contained C TU: a function whose body is the conflict region.
# marker_span covers the function body so the spliced text is a complete TU.
_C_WORKTREE = (
    "int compute(int n) {\n"
    "<<<<<<< H\n"
    "    return n + 1;\n"
    "=======\n"
    "    return n + 2;\n"
    ">>>>>>> b\n"
    "}\n"
)
_C_SPAN = (1, 5)  # the whole block: opener..closer inclusive


@skip_no_gcc
def test_ccs_syntax_validator_passes_valid_c():
    u = _unit(worktree=_C_WORKTREE, language="c", marker_span=_C_SPAN)
    res = _verify(CcsSyntaxValidator(), u, _candidate("    return n + 1;\n"))
    assert res.passed, res.message
    assert res.features["ccs_syntax_checked"] is True
    assert res.features["syntax_passed"] is True


@skip_no_gcc
def test_ccs_syntax_validator_catches_parse_error():
    # Missing semicolon — a true parse error gcc must surface as a defect.
    u = _unit(worktree=_C_WORKTREE, language="c", marker_span=_C_SPAN)
    res = _verify(CcsSyntaxValidator(), u, _candidate("    return n + 1\n"))
    # (RR51-19: a three-layer dead block stood here — the else-leg's
    # `assert not res.passed` inside if-not-res.passed was
    # constant-true; the if-leg was dead at this seat
    # (coherence_repair_applied is set only by the whole-file
    # verify_file rungs, never by the unit-level
    # _StandaloneSyntaxValidator); and the comment claimed the
    # coherence-rung law this body cannot exercise. The unconditional
    # asserts below carry the real pin.)
    assert res.severity == "error"
    assert res.features["ccs_syntax_checked"] is True
    assert res.features["syntax_passed"] is False
    assert "error" in res.message


@skip_no_gcc
def test_ccs_syntax_validator_skips_semantic_error():
    # An undeclared identifier is a resolution error (deferred, not a defect):
    # standalone -fsyntax-only can't know whether 'foo' is defined in a header
    # the full TU would include.
    u = _unit(worktree=_C_WORKTREE, language="c", marker_span=_C_SPAN)
    res = _verify(CcsSyntaxValidator(), u, _candidate("    return foo(n);\n"))
    assert res.passed, res.message  # deferred, not failed
    assert res.features["ccs_syntax_checked"] is True
    assert res.features["syntax_passed"] is True


def test_ccs_syntax_validator_skips_non_ccs():
    # A python unit → no-op pass, ccs_syntax_checked=False.
    u = _unit(worktree="x = 1\n", language="python", marker_span=(0, 0))
    res = _verify(CcsSyntaxValidator(), u, _candidate("x = 1\n"))
    assert res.passed
    assert res.features["ccs_syntax_checked"] is False


def test_ccs_syntax_validator_skips_when_compiler_absent(monkeypatch):
    # The graceful-degrade contract: a missing compiler is NEVER a false fail.
    # Not skip-gated — runs unconditionally via monkeypatch.
    import capybase.verification as vmod
    monkeypatch.setattr(vmod, "_resolve_tool", lambda name: None)
    u = _unit(worktree=_C_WORKTREE, language="c", marker_span=_C_SPAN)
    res = _verify(CcsSyntaxValidator(), u, _candidate("    return n + 1\n"))
    assert res.passed  # acceptance-neutral (minimal installs must not fail)
    assert res.features["ccs_syntax_checked"] is False
    # P3-slice (s27): UNKNOWN IS NOT PASS — a check that never ran no
    # longer claims syntax_passed=True; the evidence records the truth.
    assert "syntax_passed" not in res.features
    assert res.features["syntax_outcome"] == "unknown"
    assert res.unknown is True


def test_ccs_syntax_validator_skips_unbalanced_braces():
    # A splice that leaves braces unbalanced defers to Phase B (a per-unit
    # fragment inside a larger construct is structurally incomplete). The brace
    # guard runs BEFORE tool resolution, so this needs no compiler — it tests
    # that imbalance short-circuits to a pass regardless of gcc availability.
    worktree = "void f() {\n<<<<<<< H\n    {\n=======\n    {\n>>>>>>> b\n}\n"
    u = _unit(worktree=worktree, language="c", marker_span=(1, 3))
    # resolved_text opens a brace but doesn't close it → unbalanced after splice.
    res = _verify(CcsSyntaxValidator(), u, _candidate("    g(); {\n"))
    assert res.passed, res.message
    assert res.features["ccs_syntax_checked"] is False
    # Deferred to the whole-file gate: neither pass nor unknown here (no
    # credit, no double-count when the whole-file oracle runs).
    assert "syntax_passed" not in res.features
    assert res.unknown is False


@skip_no_gxx
def test_ccs_syntax_validator_handles_cpp():
    # C++ uses g++ and cpp_std; a valid merge passes.
    worktree = (
        "int compute(int n) {\n"
        "<<<<<<< H\n"
        "    return n + 1;\n"
        "=======\n"
        "    return n + 2;\n"
        ">>>>>>> b\n"
        "}\n"
    )
    u = _unit(worktree=worktree, language="cpp", marker_span=_C_SPAN)
    res = _verify(CcsSyntaxValidator(), u, _candidate("    return n + 1;\n"))
    assert res.passed, res.message
    assert res.features["ccs_syntax_checked"] is True


@skip_no_gcc
def test_ccs_syntax_validator_registered_in_default_engine():
    # The validator is auto-registered via VerificationEngine.default; a C unit
    # with a parse error fails through the engine loop.
    engine = VerificationEngine.default(ValidationConfig())
    u = _unit(worktree=_C_WORKTREE, language="c", marker_span=_C_SPAN)
    res = engine.verify(u, _candidate("    return n + 1\n"))
    assert not res.passed
    assert any(f.validator == "ccs_syntax" for f in res.hard_failures)


# ---------------------------------------------------------------------------
# verify_file C/C++ branch (Phase B whole-file compile gate)
# ---------------------------------------------------------------------------

# A self-contained C conflict: a function whose body is the conflict region.
_C_FILE_CONFLICT = (
    "int compute(int n) {\n"
    "<<<<<<< H\n"
    "    return n + 1;\n"
    "=======\n"
    "    return n + 2;\n"
    ">>>>>>> b\n"
    "}\n"
)
_C_FILE_CORRECT = "    return n + 1;"   # valid C
_C_FILE_BROKEN = "    return n + 1"     # missing semicolon → parse error

# A self-contained C++ conflict.
_CPP_FILE_CONFLICT = (
    "int compute(int n) {\n"
    "<<<<<<< H\n"
    "    return n + 1;\n"
    "=======\n"
    "    return n + 2;\n"
    ">>>>>>> b\n"
    "}\n"
)
_CPP_FILE_BROKEN = "    return n + 1"   # missing semicolon


def _span_of_markers(original: str) -> tuple[int, int]:
    """Return the (start, end) marker span of the only conflict block."""
    lines = original.split("\n")
    start = next(i for i, l in enumerate(lines) if l.startswith("<<<<<<<"))
    end = next(i for i, l in enumerate(lines) if l.startswith(">>>>>>>"))
    return (start, end)


def _compile_database(tmp_path, *entries: tuple[str, str, str]) -> None:
    """Write a compile database with one entry per ``(path, compiler, std)``.

    The gate judges a C/C++ file by a compile command the project itself
    defines — its compile database, or a build command. A self-contained
    file has no build system, so its project is exactly one entry."""
    (tmp_path / "compile_commands.json").write_text(json.dumps([
        {"directory": str(tmp_path), "file": path,
         "command": f"{compiler} -std={std} -fsyntax-only {path}"}
        for path, compiler, std in entries]))


@skip_no_gcc
def test_verify_file_c_accepts_compiling_merge(tmp_path):
    span = _span_of_markers(_C_FILE_CONFLICT)
    _compile_database(tmp_path, ("src/cfg.c", "gcc", "c11"))
    eng = VerificationEngine.default(ValidationConfig())
    res = eng.verify_file(
        "src/cfg.c", "c", _C_FILE_CONFLICT, [(span, _C_FILE_CORRECT)],
        repo_root=str(tmp_path),
    )
    assert res.passed, [f.message for f in res.hard_failures]
    assert res.features["syntax_checked"] is True
    assert res.features["syntax_passed"] is True
    assert res.features["syntax_tool"] == "compile_commands"


@skip_no_gcc
def test_verify_file_c_rejects_noncompiling_merge(tmp_path):
    span = _span_of_markers(_C_FILE_CONFLICT)
    _compile_database(tmp_path, ("src/cfg.c", "gcc", "c11"))
    eng = VerificationEngine.default(ValidationConfig())
    res = eng.verify_file(
        "src/cfg.c", "c", _C_FILE_CONFLICT, [(span, _C_FILE_BROKEN)],
        repo_root=str(tmp_path),
    )
    assert not res.passed
    syntax_fails = [f for f in res.hard_failures if f.validator == "syntax"]
    assert len(syntax_fails) == 1
    assert "error" in syntax_fails[0].message


@skip_no_gxx
def test_verify_file_cpp_rejects_noncompiling_merge(tmp_path):
    span = _span_of_markers(_CPP_FILE_CONFLICT)
    _compile_database(tmp_path, ("src/cfg.cpp", "g++", "c++17"))
    eng = VerificationEngine.default(ValidationConfig())
    res = eng.verify_file(
        "src/cfg.cpp", "cpp", _CPP_FILE_CONFLICT, [(span, _CPP_FILE_BROKEN)],
        repo_root=str(tmp_path),
    )
    assert not res.passed
    assert any(f.validator == "syntax" for f in res.hard_failures)


@skip_no_gcc
def test_verify_file_c_disabled_when_require_syntax_off(tmp_path):
    # With require_syntax_if_supported=False, a broken merge is NOT hard-failed
    # (the check still runs and records syntax_passed=False, but no failure).
    span = _span_of_markers(_C_FILE_CONFLICT)
    _compile_database(tmp_path, ("src/cfg.c", "gcc", "c11"))
    cfg = ValidationConfig()
    cfg.require_syntax_if_supported = False
    eng = VerificationEngine.default(cfg)
    res = eng.verify_file(
        "src/cfg.c", "c", _C_FILE_CONFLICT, [(span, _C_FILE_BROKEN)],
        repo_root=str(tmp_path),
    )
    assert res.passed  # no hard failure despite the broken merge
    assert res.features["syntax_checked"] is True
    assert res.features["syntax_passed"] is False


@skip_no_gcc
def test_verify_file_c_unbalanced_braces_get_rich_diagnostic(tmp_path):
    # Consistency with rust: C/C++ is a brace language (Family A), so a splice
    # that leaves braces unbalanced is caught by the fast brace-coherence gate
    # (BEFORE the gcc run) with a line-specific diagnostic — not deferred to a
    # generic gcc error. A merge that opens a brace but never closes it.
    conflict = (
        "int compute(int n) {\n"
        "<<<<<<< H\n"
        "    if (n > 0) {\n"
        "        return n;\n"
        "=======\n"
        "    if (n > 0) {\n"
        "        return n;\n"
        ">>>>>>> b\n"
        "}\n"
    )
    # resolved_text opens an inner brace but never closes it → unbalanced.
    span = _span_of_markers(conflict)
    _compile_database(tmp_path, ("src/cfg.c", "gcc", "c11"))
    eng = VerificationEngine.default(ValidationConfig())
    res = eng.verify_file(
        "src/cfg.c", "c", conflict, [(span, "    if (n > 0) {\n        return n;\n")],
        repo_root=str(tmp_path),
    )
    # Sprint-21 coherence rung: a deterministically repairable imbalance
    # now gets REPAIRED (the rung's purpose) — that outcome passes with
    # the repair flag; an unrepairable one still fails with the rich
    # diagnostic. Both are correct; assert which one happened.
    # RR57-22: the repair law's UNCONDITIONAL leg — the fork alone
    # kept passing with the rung deleted (the else-leg absorbed it);
    # the rung's emitter must exist.
    import inspect as _insp
    from capybase import verification as _vmod
    assert "coherence_repair_applied" in _insp.getsource(_vmod)
    if res.passed:
        assert res.features.get("coherence_repair_applied")
    else:
        brace_fails = [f for f in res.hard_failures if f.validator == "syntax"]
        assert len(brace_fails) == 1
        # The rich diagnostic names the brace delta, not a generic gcc error.
        assert "unclosed" in brace_fails[0].message or "brace" in brace_fails[0].message
        assert "brace_imbalance_line" in brace_fails[0].detail


# ---------------------------------------------------------------------------
# verify_file C branch: user-supplied build command (cc_build_command)
# ---------------------------------------------------------------------------


def test_verify_file_c_a_pre_check_without_a_compiler_is_skipped(tmp_path, monkeypatch):
    """A build command stands, and the compiler the syntax pre-check would
    use cannot be resolved. The pre-check cannot run, and that is not a
    verdict against the buffer: it is skipped and the build decides. It
    used to fail the buffer here — a correct merge rejected because a
    pre-check's tool was missing while the real oracle stood ready."""
    import capybase.adapters.lsp as lsp_mod
    monkeypatch.setattr(lsp_mod, "_resolve", lambda cmd: None)
    conflict = "<<<<<<< H\n=======\n>>>>>>> b\nint main(void) { return 0; }\n"
    eng = VerificationEngine.default(ValidationConfig(cc_build_command="true"))
    res = eng.verify_file(
        "src/main.c", "c", conflict, [((0, 2), "")], repo_root=str(tmp_path))
    assert res.passed, [f.message for f in res.hard_failures]
    assert res.features["syntax_passed"] is True
    assert res.features["syntax_tool"] == "cc_build_command"


@skip_no_gcc
def test_verify_file_c_build_command_passes(tmp_path):
    """When cc_build_command is set, verify_file runs it (not standalone gcc).
    A trivial passing command (true) → syntax_passed=True."""
    span = _span_of_markers(_C_FILE_CONFLICT)
    cfg = ValidationConfig()
    cfg.cc_build_command = "true"  # always succeeds
    eng = VerificationEngine.default(cfg)
    res = eng.verify_file(
        "src/cfg.c", "c", _C_FILE_CONFLICT, [(span, _C_FILE_CORRECT)],
        repo_root=str(tmp_path),
    )
    assert res.passed, [f.message for f in res.hard_failures]
    assert res.features["syntax_checked"] is True
    assert res.features["syntax_passed"] is True


@skip_no_gcc
def test_verify_file_c_build_command_fails(tmp_path):
    """A failing build command (false) → syntax_passed=False, hard failure."""
    span = _span_of_markers(_C_FILE_CONFLICT)
    cfg = ValidationConfig()
    cfg.cc_build_command = "false"  # always fails
    eng = VerificationEngine.default(cfg)
    res = eng.verify_file(
        "src/cfg.c", "c", _C_FILE_CONFLICT, [(span, _C_FILE_CORRECT)],
        repo_root=str(tmp_path),
    )
    assert not res.passed
    assert res.features["syntax_checked"] is True
    assert res.features["syntax_passed"] is False
    syntax_fails = [f for f in res.hard_failures if f.validator == "syntax"]
    assert len(syntax_fails) == 1


@skip_no_gcc
def test_verify_file_c_build_command_restores_file(tmp_path):
    """The save/write/restore dance: after the build check, the file on disk is
    restored to its pre-check state (verify_file runs before the orchestrator
    writes the final buffer)."""
    # Write the conflict file to the repo so there's something to save/restore.
    (tmp_path / "src").mkdir(parents=True, exist_ok=True)
    conflict_path = tmp_path / "src" / "cfg.c"
    conflict_path.write_text(_C_FILE_CONFLICT)
    original_on_disk = conflict_path.read_text()
    span = _span_of_markers(_C_FILE_CONFLICT)
    cfg = ValidationConfig()
    cfg.cc_build_command = "true"
    eng = VerificationEngine.default(cfg)
    eng.verify_file(
        "src/cfg.c", "c", _C_FILE_CONFLICT, [(span, _C_FILE_CORRECT)],
        repo_root=str(tmp_path),
    )
    # The file on disk must be unchanged after the check (restored).
    assert conflict_path.read_text() == original_on_disk, (
        "verify_file must restore the file after the build check"
    )


@skip_no_gcc
def test_verify_file_c_without_a_compile_command_is_refused(tmp_path):
    """No build command stands and the compile database gave no verdict:
    the gate refuses the file. It used to improvise a single-file compile
    and stamp that as the verdict — a PASS for this buffer, which the
    compiler rejects on an undeclared function, because the message
    matched the out-of-context tolerance list. A single file compiled
    alone is a syntax check at best; it is never the answer to whether
    the file builds in its project."""
    conflict = (
        "<<<<<<< H\n"
        "=======\n"
        "int helper(void);\n"
        ">>>>>>> b\n"
        "int main(void) { return helper(); }\n"
    )
    eng = VerificationEngine.default(ValidationConfig())
    res = eng.verify_file(
        "src/main.c", "c", conflict, [((0, 3), "")],
        repo_root=str(tmp_path),
    )
    assert not res.passed, res.features
    refusal = [f for f in res.hard_failures if f.validator == "syntax"]
    assert len(refusal) == 1, [f.message for f in res.hard_failures]
    assert "no compile command" in refusal[0].message
    assert refusal[0].detail == {"source": "no_compile_command"}
    assert "syntax_passed" not in res.features
    assert res.features["syntax_outcome"] == "unknown"


def test_verify_file_a_compile_command_that_cannot_run_gives_no_verdict(tmp_path):
    """The database entry names a compiler that is not installed. The
    command ran to no verdict, no build stands behind it, and the gate
    refuses the file: a check that could not run is never a pass."""
    (tmp_path / "compile_commands.json").write_text(json.dumps([{
        "directory": str(tmp_path), "file": "src/main.c",
        "command": "no-such-compiler -std=c11 -fsyntax-only src/main.c"}]))
    src = "int main(void) { return 0; }\n"
    eng = VerificationEngine.default(ValidationConfig())
    res = eng.verify_file(
        "src/main.c", "c", src, [], repo_root=str(tmp_path), whole_text=src)
    assert not res.passed, res.features
    refusal = [f for f in res.hard_failures if f.validator == "syntax"]
    assert len(refusal) == 1, [f.message for f in res.hard_failures]
    assert "no compile command" in refusal[0].message
    assert "syntax_passed" not in res.features


@skip_no_gcc
def test_verify_file_c_refusal_does_not_honour_a_lenient_gate(tmp_path):
    """require_syntax_if_supported=False turns a compile FAILURE soft; it
    does not license a run with no compile command at all. The refusal is
    categorical: the same hard failure stands with the flag off."""
    conflict = "<<<<<<< H\n=======\n>>>>>>> b\nint main(void) { return 0; }\n"
    cfg = ValidationConfig()
    cfg.require_syntax_if_supported = False
    eng = VerificationEngine.default(cfg)
    res = eng.verify_file(
        "src/main.c", "c", conflict, [((0, 2), "")],
        repo_root=str(tmp_path),
    )
    assert not res.passed, res.features
    refusal = [f for f in res.hard_failures if f.validator == "syntax"]
    assert len(refusal) == 1, [f.message for f in res.hard_failures]
    assert "no compile command" in refusal[0].message


@skip_no_gxx
def test_verify_file_cpp_header_without_a_compile_command_is_refused(tmp_path):
    """A header is judged by the same law as a source file: no compile
    command, no verdict. The improvised compile used to take a .h with no
    command and answer for it."""
    hdr = "#pragma once\nnamespace buf { int widget_count(void); }\n"
    eng = VerificationEngine.default(ValidationConfig())
    res = eng.verify_file(
        "include/buffer.h", "cpp", hdr, [],
        repo_root=str(tmp_path), whole_text=hdr,
    )
    assert not res.passed, res.features
    refusal = [f for f in res.hard_failures if f.validator == "syntax"]
    assert len(refusal) == 1, [f.message for f in res.hard_failures]
    assert "no compile command" in refusal[0].message
    assert "syntax_passed" not in res.features


# ---------------------------------------------------------------------------
# Error localization: _parse_cc_error_location + _is_cc_werror_warning
# ---------------------------------------------------------------------------

def test_parse_cc_error_location_sibling_file():
    """A gcc error in a sibling file (tool/lemon.c) returns the sibling stem."""
    stem, line = _parse_cc_error_location(
        "tool/lemon.c:753:6: error: conflicting types for 'FindRulePrecedences'"
    )
    assert stem == "lemon"
    assert line == 753


def test_parse_cc_error_location_conflict_file():
    """A gcc error in the conflict file (src/delete.c) returns its stem."""
    stem, line = _parse_cc_error_location(
        "src/delete.c:42:3: error: expected ';' before '}' token"
    )
    assert stem == "delete"
    assert line == 42


def test_parse_cc_error_location_unparseable():
    """Non-gcc error lines (e.g. cmake errors) return (None, None)."""
    stem, line = _parse_cc_error_location(
        "Error: build is not a directory"
    )
    assert stem is None
    assert line is None


def test_parse_cc_error_location_header_file():
    """Header file errors parse correctly."""
    stem, line = _parse_cc_error_location(
        "json_object.h:15:5: error: unknown type name 'foo'"
    )
    assert stem == "json_object"
    assert line == 15


def test_is_cc_werror_warning_promoted():
    """-Werror=... tags are detected as warning promotions."""
    assert _is_cc_werror_warning(
        "error: 'calloc' sizes specified with sizeof... [-Werror=calloc-transposed-args]"
    )
    assert _is_cc_werror_warning(
        "error: right-hand operand of comma... [-Werror=unused-value]"
    )
    assert _is_cc_werror_warning(
        "error: passing argument 3... [-Werror=incompatible-pointer-types]"
    )


def test_is_cc_werror_warning_real_error():
    """Real errors (no -Werror tag) are NOT classified as warnings."""
    assert not _is_cc_werror_warning(
        "error: expected ';' before '}' token"
    )
    assert not _is_cc_werror_warning(
        "src/delete.c:42:3: error: conflicting types for 'foo'"
    )


def test_missing_make_target_extraction():
    """C17: make's missing-rule failure names its target file.

    protobuf-0051: upstream's merge_sha deleted field_access_listener.cc
    while leaving it in src/Makefile.am — the whole-tree gate fails with
    'No rule to make target' for ANY conflict-file content. The named file
    lets the gate classify it (sibling = infra, conflict file = defect)
    instead of falling back to the meaningless 'Error 1' driver line."""
    target = _missing_make_target([
        "make[2]: Entering directory '/repo/src'",
        "make[2]: *** No rule to make target "
        "'google/protobuf/field_access_listener.cc', needed by "
        "'google/protobuf/field_access_listener.lo'.  Stop.",
        "make[1]: *** [Makefile:1917: all-recursive] Error 1",
    ])
    assert target == "google/protobuf/field_access_listener.cc"
    # conflict-file target extracts too (classified as a real defect)
    assert _missing_make_target([
        "make: *** No rule to make target 'descriptor.cc', needed by "
        "'descriptor.lo'.  Stop.",
    ]) == "descriptor.cc"
    # ordinary make output: no match
    assert _missing_make_target([
        "make[1]: *** [Makefile:1917: all-recursive] Error 1",
    ]) is None


def test_is_cc_werror_warning_plain_warning():
    """Plain -W warnings (no -Werror=) are NOT classified as error promotions."""
    assert not _is_cc_werror_warning(
        "warning: unused variable 'x' [-Wunused-variable]"
    )


def test_is_cc_werror_warning_plain_tag_is_a_hard_error_without_werror():
    """php-history-0037 (fails pre-fix): gcc 14+ makes several warnings hard
    errors by DEFAULT and tags them with the option's plain name —
    ``error: … [-Wincompatible-pointer-types]`` — in the exact shape a
    -Werror promotion wears. The old classifier read the plain tag as a
    promotion from a category list alone; a wrong pointer type in the
    merged file was excused as environmental and a tree that could not
    build was committed. With no -Werror on the build's compile line the
    line is a real error; with one, it is a promotion."""
    hard = ("ext/standard/user_filters.c:191:51: error: passing argument 3 "
            "of 'userfilter_assign_stream' from incompatible pointer type "
            "[-Wincompatible-pointer-types]")
    compile_line = ("cc -I. -DZEND_SIGNALS -c user_filters.c -o user_filters.o")
    # no build output at hand: nothing is assumed — a real error
    assert not _is_cc_werror_warning(hard)
    # the compile line carries no -Werror: a real error
    assert not _is_cc_werror_warning(hard, compile_line)
    assert not _is_cc_werror_warning(hard, compile_line + " -Wall -Wextra")
    # the compile line promotes warnings: a promotion
    assert _is_cc_werror_warning(hard, compile_line + " -Werror")
    assert _is_cc_werror_warning(hard, compile_line + " -Werror=incompatible-pointer-types")
    # an explicit [-Werror=…] tag stays a promotion by construction
    assert _is_cc_werror_warning(hard.replace("[-W", "[-Werror="))
    # a specific -Wno-error= turns that one category back off (last wins)
    assert not _is_cc_werror_warning(
        hard, compile_line + " -Werror -Wno-error=incompatible-pointer-types")
    # -Werror=OTHER promotes only OTHER: this line's error stays a real one
    # (the php compile line carries -Werror=implicit-fallthrough=1)
    assert not _is_cc_werror_warning(
        hard, compile_line + " -Werror=implicit-fallthrough=1")
    assert _is_cc_werror_warning(
        "user_filters.c:9:3: error: this statement may fall through "
        "[-Wimplicit-fallthrough]",
        compile_line + " -Werror=implicit-fallthrough")
    # the compile line must be the DIAGNOSTIC'S OWN FILE's: another file's
    # -Werror=implicit-fallthrough promotes nothing for this one
    assert not _is_cc_werror_warning(
        "f.c:9:3: error: this statement may fall through "
        "[-Wimplicit-fallthrough]",
        compile_line + " -Werror=implicit-fallthrough")
    # a structural diagnostic is never a promotion, whatever the line says
    assert not _is_cc_werror_warning(
        "a.cc:4:1: error: expected '}' at end of input [-Wtemplate-body]",
        compile_line + " -Werror")


def test_cmd_promotes_warnings_reads_the_compile_line_per_category():
    from capybase.verification import _cmd_promotes_warnings
    assert _cmd_promotes_warnings(None) is False
    assert _cmd_promotes_warnings("") is False
    assert _cmd_promotes_warnings("cc -c a.c -o a.o\nmake: *** Error 1") is False
    assert _cmd_promotes_warnings("cc -Werror -c a.c", "unused-variable") is True
    assert _cmd_promotes_warnings("g++ -Werror=vla -c a.cc", "vla") is True
    assert _cmd_promotes_warnings("g++ -Werror=vla -c a.cc", "unused-variable") is False
    assert _cmd_promotes_warnings("-Wno-error -c a.c", "unused-variable") is False
    assert _cmd_promotes_warnings(
        "-Werror -Wno-error=unused-variable -c a.c", "unused-variable") is False
    assert _cmd_promotes_warnings(
        "-Werror -Wno-error=unused-variable -c a.c", "format") is True
    # the php compile line's own shape
    php = ("cc -Wall -Wextra -Wno-unused-parameter -Wimplicit-fallthrough=1 "
           "-Werror=implicit-fallthrough=1 -c ext/standard/user_filters.c")
    assert _cmd_promotes_warnings(php, "incompatible-pointer-types") is False
    assert _cmd_promotes_warnings(php, "implicit-fallthrough") is True


# ---------------------------------------------------------------------------
# Build-gate error localization: sibling-file errors pass, conflict-file
# errors fail. Uses shell commands that emit gcc-style error output.
# ---------------------------------------------------------------------------

def test_build_gate_sibling_file_error_passes(tmp_path):
    """A build that fails ONLY on a sibling file (tool/lemon.c) should PASS —
    the merge didn't touch lemon.c, so the error is pre-existing infrastructure."""
    span = _span_of_markers(_C_FILE_CONFLICT)
    # Emit a gcc-style sibling error to stderr, exit 1.
    cfg = ValidationConfig()
    cfg.cc_build_command = (
        'echo "tool/lemon.c:753:6: error: conflicting types for '
        "'FindRulePrecedences'\" >&2; false"
    )
    eng = VerificationEngine.default(cfg)
    res = eng.verify_file(
        "src/delete.c", "c", _C_FILE_CONFLICT, [(span, _C_FILE_CORRECT)],
        repo_root=str(tmp_path),
    )
    # The conflict file is delete.c; lemon.c is a sibling → compile-pass.
    assert res.features["syntax_checked"] is True
    assert res.features["syntax_passed"] is True
    assert res.passed


def test_build_gate_conflict_file_error_fails(tmp_path):
    """A build that fails on the CONFLICT file (src/delete.c) should FAIL —
    genuine error in the merged code."""
    span = _span_of_markers(_C_FILE_CONFLICT)
    cfg = ValidationConfig()
    cfg.cc_build_command = (
        'echo "src/delete.c:42:3: error: expected \';\' before \'}\' token" >&2; false'
    )
    eng = VerificationEngine.default(cfg)
    res = eng.verify_file(
        "src/delete.c", "c", _C_FILE_CONFLICT, [(span, _C_FILE_CORRECT)],
        repo_root=str(tmp_path),
    )
    assert res.features["syntax_checked"] is True
    assert res.features["syntax_passed"] is False
    assert not res.passed


def test_build_gate_werror_warning_passes(tmp_path):
    """A build that fails ONLY on -Werror warnings should PASS — the code
    compiled successfully but triggered a strictness flag."""
    span = _span_of_markers(_C_FILE_CONFLICT)
    cfg = ValidationConfig()
    cfg.cc_build_command = (
        'echo "arraylist.c:36:43: error: \'calloc\' sizes specified... '
        '[-Werror=calloc-transposed-args]" >&2; false'
    )
    eng = VerificationEngine.default(cfg)
    res = eng.verify_file(
        "json_object.c", "c", _C_FILE_CONFLICT, [(span, _C_FILE_CORRECT)],
        repo_root=str(tmp_path),
    )
    assert res.features["syntax_checked"] is True
    assert res.features["syntax_passed"] is True
    assert res.passed


def test_build_gate_mixed_sibling_and_conflict_fails(tmp_path):
    """When BOTH sibling and conflict-file errors exist, the conflict-file
    error takes precedence → FAIL (conservative: never pass a real defect)."""
    span = _span_of_markers(_C_FILE_CONFLICT)
    cfg = ValidationConfig()
    cfg.cc_build_command = (
        'echo "tool/lemon.c:753:6: error: conflicting types" >&2; '
        'echo "src/delete.c:42:3: error: expected \';\'" >&2; false'
    )
    eng = VerificationEngine.default(cfg)
    res = eng.verify_file(
        "src/delete.c", "c", _C_FILE_CONFLICT, [(span, _C_FILE_CORRECT)],
        repo_root=str(tmp_path),
    )
    assert res.features["syntax_passed"] is False
    assert not res.passed


def test_build_gate_sibling_error_with_make_driver_line_passes(tmp_path):
    """When stderr has both a sibling gcc error AND a make-driver summary line
    (``make[2]: *** [Makefile:89: hiredis.o] Error 1``), the driver line must
    NOT be attributed to the conflict file. The gcc line classifies it as a
    sibling error → compile-pass.

    This is the redis hiredis va_arg pattern: deps/hiredis.c has a pre-existing
    error, make reports it via a driver line + the gcc line, but the conflict
    file (src/aof.c) is fine."""
    span = _span_of_markers(_C_FILE_CONFLICT)
    cfg = ValidationConfig()
    cfg.cc_build_command = (
        'echo "hiredis.c:700:31: error: second argument to \'va_arg\' is of incomplete type \'void\'" >&2; '
        'echo "make[2]: *** [Makefile:89: hiredis.o] Error 1" >&2; false'
    )
    eng = VerificationEngine.default(cfg)
    res = eng.verify_file(
        "src/aof.c", "c", _C_FILE_CONFLICT, [(span, _C_FILE_CORRECT)],
        repo_root=str(tmp_path),
    )
    # hiredis.c is a sibling of aof.c → compile-pass.
    assert res.features["syntax_checked"] is True
    assert res.features["syntax_passed"] is True
    assert res.passed


def test_build_gate_reads_werror_compile_line_from_stdout(tmp_path):
    """make/cmake/ninja echo the compile command on stdout while GCC writes
    diagnostics to stderr; verify_file must pass stdout+stderr to
    _is_cc_werror_warning so real -Werror promotions are still excused."""
    span = _span_of_markers(_C_FILE_CONFLICT)
    cfg = ValidationConfig()
    cfg.cc_build_command = (
        'echo "gcc -Wall -Werror -c src/foo.c -o src/foo.o"; '
        'echo "src/foo.c:12:5: error: unused variable \'x\' [-Wunused-variable]" >&2; '
        'false'
    )
    eng = VerificationEngine.default(cfg)
    res = eng.verify_file(
        "src/foo.c", "c", _C_FILE_CONFLICT, [(span, _C_FILE_CORRECT)],
        repo_root=str(tmp_path),
    )
    assert res.passed
    assert res.features["syntax_passed"] is True


def test_an_lld_undefined_symbol_line_names_the_merge_when_a_side_defines_it(tmp_path):
    """lld — and rust-lld, which links every Rust binary — prints
    ``undefined symbol: helper``; the arm triggered on the binutils
    ``undefined reference`` spelling only and extracted with its inline
    regex, so the line never entered the arm and the attribution the
    gate computes (a definition a pristine side holds and the merge
    dropped) was spelled by no seat on that toolchain. The shared
    reader — the module's ONE WORDING for linker lines, read by every
    seat that classifies build output — matches both spellings."""
    span = _span_of_markers(_C_FILE_CONFLICT)
    cfg = ValidationConfig()
    cfg.cc_build_command = (
        'echo "ld.lld: error: undefined symbol: helper" >&2; false'
    )
    eng = VerificationEngine.default(cfg)
    res = eng.verify_file(
        "src/delete.c", "c", _C_FILE_CONFLICT, [(span, _C_FILE_CORRECT)],
        repo_root=str(tmp_path),
        pristine_side_texts=["int helper(int x) {\n    return x;\n}\n"],
    )
    assert not res.passed
    assert any(
        "merge-attributable" in f.message and "helper" in f.message
        for f in res.hard_failures), [f.message for f in res.hard_failures]


def test_a_signature_bearing_symbol_is_blamed_when_a_side_defines_it(tmp_path):
    """A linker prints an overloaded name WITH its parameter list —
    ``undefined symbol: bar(int)``. The demangled NAME is the chain; the
    signature is not part of it. Read with the list, the evidence law
    found no definition for a function a pristine side defines, and a
    merge that dropped it was excused as infrastructure (the arm's own
    regex, before the shared reader, stopped at the parenthesis)."""
    span = _span_of_markers(_C_FILE_CONFLICT)
    cfg = ValidationConfig()
    cfg.cc_build_command = (
        'echo "ld.lld: error: undefined symbol: bar(int)" >&2; false'
    )
    eng = VerificationEngine.default(cfg)
    res = eng.verify_file(
        "src/delete.c", "c", _C_FILE_CONFLICT, [(span, _C_FILE_CORRECT)],
        repo_root=str(tmp_path),
        pristine_side_texts=["int bar(int x) {\n    return x;\n}\n"],
    )
    assert not res.passed
    assert any(
        "merge-attributable" in f.message and "bar" in f.message
        for f in res.hard_failures), [f.message for f in res.hard_failures]


def test_ccs_undeclared_is_deferred_regardless_of_utf8_locale(monkeypatch):
    """Both ASCII and UTF-8 curly-quote undeclared diagnostics defer, and
    _ccs_syntax_compile pins LC_ALL=C so GCC output does not vary by host
    locale."""
    from capybase.verification import _is_ccs_resolution_error

    assert _is_ccs_resolution_error(
        "f.c:2:5: error: 'no_such_thing' undeclared (first use in this function)"
    )
    assert _is_ccs_resolution_error(
        "f.c:2:5: error: \u2018no_such_thing\u2019 undeclared (first use in this function)"
    )
    if GCC:
        monkeypatch.setenv("LC_ALL", "en_US.UTF-8")
        ok, msg = _compile_ccs(
            "int f(void) { return no_such_thing; }\n",
            cc_path=GCC, std="c11", suffix=".c",
        )
        assert not ok
        assert "'no_such_thing' undeclared" in msg
        assert _is_ccs_resolution_error(msg)


def test_ccs_validator_resets_last_candidate_range_for_whole_file_units():
    """_StandaloneSyntaxValidator is reused across units in a session; a
    whole-file unit (marker_span=None) must clear _last_candidate_range set
    by an earlier marker unit so own-file errors are not treated as
    out_of_region."""
    from capybase.conflict_model import CandidateResolution, ConflictSide, ConflictUnit
    from capybase.verification import CcsSyntaxValidator, VerificationContext

    v = CcsSyntaxValidator()
    v._last_candidate_range = (1, 2)
    wf_unit = ConflictUnit(
        session_id="s", step_index=1, path="src/a.c", language="c",
        unit_id="src/a.c:wf", unit_kind="whole_file",
        base=ConflictSide(label="BASE", text="int a = 1;\n"),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text="int a = 1;\n"),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text="int a = 2;\n"),
        original_worktree_text="int a = 1;\n",
        marker_span=None,
    )
    cand = CandidateResolution(
        candidate_id="c1", unit_id=wf_unit.unit_id, model_name="m",
        resolved_text="int a = 1;\n", prompt_version="v", provenance="plain_llm",
    )
    v.verify(VerificationContext(
        unit=wf_unit, candidate=cand, config=ValidationConfig(),
    ))
    assert v._last_candidate_range is None


# ---------------------------------------------------------------------------
# _compile_ccs include_paths: header files can resolve sibling includes
# ---------------------------------------------------------------------------

@skip_no_gcc
def test_compile_ccs_include_paths_resolves_sibling_header(tmp_path):
    """When include_paths are provided, gcc can resolve #include of a sibling
    header in that directory. Without the path, it fails with 'No such file'."""
    # Create a sibling header that defines a type.
    sibling = tmp_path / "mytypes.h"
    sibling.write_text("typedef int my_type;\n")
    # Source that includes the sibling header.
    src = '#include "mytypes.h"\nmy_type x = 0;\n'
    # Without include_paths: gcc can't find mytypes.h → fatal error.
    ok_no_ip, msg_no_ip = _compile_ccs(src, cc_path=GCC, std="c11", suffix=".c")
    assert not ok_no_ip
    assert "No such file" in msg_no_ip or "fatal error" in msg_no_ip
    # With include_paths pointing at the dir containing mytypes.h: resolves.
    ok_ip, msg_ip = _compile_ccs(
        src, cc_path=GCC, std="c11", suffix=".c",
        include_paths=[str(tmp_path)],
    )
    assert ok_ip, f"expected compile success with include_paths, got: {msg_ip}"


# ---------------------------------------------------------------------------
# Session-degraded build skip (prior full-build timeout)
# ---------------------------------------------------------------------------

@skip_no_gcc

def test_whole_file_unit_block_shaped_answer_fails():
    """sqlite-0029 regression: a whole-file unit (marker_span None) whose
    candidate is BLOCK-interior content — the model answered a whole-file
    prompt with the conflict region only, resolved_text starting with a
    file-scope `if(`. The old blanket "no marker span" pass let it skip
    unit validation entirely; the file-level build caught it too late for
    a cheap retry. The raw text IS the file for whole-file units — a
    parse error must fail here."""
    from capybase.verification import CcsSyntaxValidator

    unit = _unit(marker_span=None, worktree="int f(void);\n")
    unit = unit.model_copy(update={"unit_kind": "whole_file"})
    # Block-shaped answer: function-body interior at file scope.
    cand = _candidate(
        "  if( job->state & JOB_QUEUED ){\n"
        "    retry_count += 1;\n"
        "  }\n"
    )
    result = _verify(CcsSyntaxValidator(), unit, cand)
    assert not result.passed, (
        "block-interior content for a whole-file unit must fail validation"
    )


def test_whole_file_unit_valid_tu_passes():
    """A whole-file unit whose candidate is a complete, valid TU passes the
    same pipeline (the intended shape for whole-file prompts)."""
    from capybase.verification import CcsSyntaxValidator

    unit = _unit(marker_span=None, worktree="int f(void);\n")
    unit = unit.model_copy(update={"unit_kind": "whole_file"})
    cand = _candidate(
        "int compute(int n) {\n"
        "  if (n > 0) { return n; }\n"
        "  return -n;\n"
        "}\n"
    )
    result = _verify(CcsSyntaxValidator(), unit, cand)
    assert result.passed


# ---------------------------------------------------------------------------
# S30-174 stage 2: real-TU semantics wired into the per-unit gate
# ---------------------------------------------------------------------------


def _reset_cc_caches(monkeypatch):
    from capybase import verification as V
    monkeypatch.setattr(V, "_COMPILE_COMMANDS_CACHE", {})
    monkeypatch.setattr(V, "_UNITY_MAP_CACHE", {})
    monkeypatch.setattr(V, "_CC_REAL_CACHE", {})


_CPP_WORKTREE = (
    '#include "answer.h"\n'
    "<<<<<<< H\n"
    "X\n"
    "=======\n"
    "Y\n"
    ">>>>>>> b\n"
)
_CPP_SPAN = (1, 5)


def _cpp_unit(path="src/x.cpp"):
    return ConflictUnit(
        session_id="s", step_index=0, path=path, language="cpp",
        conflict_type="UU", unit_id="u", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=""),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text="X"),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text="Y"),
        original_worktree_text=_CPP_WORKTREE, marker_span=_CPP_SPAN,
    )


def _repo_with_unity(tmp_path):
    """A repo whose src/x.cpp compiles only inside a generated unity TU
    (the duckdb shape), with the header the TU's -I resolves."""
    (tmp_path / "include").mkdir()
    (tmp_path / "include" / "answer.h").write_text(
        "#pragma once\nstruct Answer { int v; };\n", encoding="utf-8")
    (tmp_path / "build").mkdir()
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "x.cpp").write_text("int anchor;\n", encoding="utf-8")
    (tmp_path / "build" / "ub_x.cpp").write_text(
        '#include "../src/x.cpp"\n', encoding="utf-8")
    (tmp_path / "build" / "compile_commands.json").write_text(json.dumps([
        {"file": "build/ub_x.cpp",
         "command": f"g++ -std=c++17 -I{tmp_path / 'include'} -c build/ub_x.cpp",
         "directory": str(tmp_path)}]), encoding="utf-8")
    return str(tmp_path)


def _verify_repo(validator, unit, candidate, repo_root):
    ctx = VerificationContext(
        unit=unit, candidate=candidate, config=ValidationConfig(),
        repo_root=repo_root)
    return validator.verify(ctx)


@skip_no_gxx
def test_stage2_unity_catches_cross_line_type_error(tmp_path, monkeypatch):
    """duckdb-0099's class: stage 1 defers (the #include dies without
    project paths — every semantic pattern hits the defer list) while the
    candidate genuinely fails the real TU. Stage 2 fails the unit candidate
    with the real gcc message so unit retries see it."""
    _reset_cc_caches(monkeypatch)
    repo = _repo_with_unity(tmp_path)
    bad = "Answer f() { Answer a; return a.nope; }\n"
    res = _verify_repo(CcsSyntaxValidator(), _cpp_unit(), _candidate(bad), repo)
    assert res.passed is False
    assert "real-TU semantics (unity)" in res.message
    assert "nope" in res.message or "member" in res.message
    assert res.features["ccs_real_semantics"] == "unity"
    assert res.features["ccs_real_error"] is True


@skip_no_gxx
def test_stage2_unity_pass_keeps_the_defer_envelope(tmp_path, monkeypatch):
    _reset_cc_caches(monkeypatch)
    repo = _repo_with_unity(tmp_path)
    good = "Answer f() { Answer a; return a; }\n"
    res = _verify_repo(CcsSyntaxValidator(), _cpp_unit(), _candidate(good), repo)
    assert res.passed is True
    assert res.features["ccs_real_semantics"] == "unity"
    assert res.features["ccs_real_error"] is False
    # Stage 1's envelope survives (the check RAN and deferred/passed).
    assert res.features["ccs_syntax_checked"] is True


@skip_no_gxx
def test_stage2_no_route_keeps_legacy_verdict_byte_identical(
        tmp_path, monkeypatch):
    _reset_cc_caches(monkeypatch)
    empty_repo = tmp_path / "empty"
    empty_repo.mkdir()
    good = "Answer f() { Answer a; return a; }\n"
    res = _verify_repo(
        CcsSyntaxValidator(), _cpp_unit(), _candidate(good), str(empty_repo))
    assert res.passed is True  # stage-1 defer
    assert "ccs_real_semantics" not in res.features
    assert "deferring to whole-file check" in res.message


@skip_no_gcc
def test_stage2_skipped_when_stage1_hard_fails(tmp_path, monkeypatch):
    """A genuine parse error fails stage 1 outright — stage 2 never runs
    (no real-semantics compile spent on a candidate already rejected). The
    self-contained C worktree has no includes to defer on, so the parse
    error is stage 1's own hard failure."""
    _reset_cc_caches(monkeypatch)
    repo = _repo_with_unity(tmp_path)
    u = _unit(worktree=_C_WORKTREE, language="c", marker_span=_C_SPAN)
    res = _verify_repo(
        CcsSyntaxValidator(), u, _candidate("    return (n + 1;\n"), repo)
    assert res.passed is False, res.message
    assert "ccs_real_semantics" not in res.features


@skip_no_gxx
def test_stage2_never_relitigates_an_excused_failure(
        tmp_path, monkeypatch):
    """The excuse doctrine outranks stage 2: when stage-1's failure is
    EXCUSED (the blanked baseline fails identically — the pristine
    region's pre-existing shape), stage 2 must not run — real semantics
    would hard-fail the same pre-existing error (it IS in our file) and
    override the excuse on every candidate of such files."""
    _reset_cc_caches(monkeypatch)
    (tmp_path / "include").mkdir()
    (tmp_path / "include" / "answer.h").write_text(
        "#pragma once\nstruct Answer { int v; };\n", encoding="utf-8")
    (tmp_path / "build").mkdir()
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "x.cpp").write_text("int anchor;\n", encoding="utf-8")
    (tmp_path / "build" / "ub_x.cpp").write_text(
        '#include "../src/x.cpp"\n', encoding="utf-8")
    (tmp_path / "build" / "compile_commands.json").write_text(json.dumps([
        {"file": "build/ub_x.cpp",
         "command": f"g++ -std=c++17 -I{tmp_path / 'include'} -c build/ub_x.cpp",
         "directory": str(tmp_path)}]), encoding="utf-8")
    from capybase import verification as V
    calls = []
    orig = V._real_semantics_check
    monkeypatch.setattr(
        V, "_real_semantics_check",
        lambda *a, **k: calls.append(a) or orig(*a, **k))
    # The pristine region is parse-broken BEFORE the span; the candidate
    # is clean — stage 1 fails and the baseline excuses it.
    worktree = (
        "int broken(;\n"
        "<<<<<<< H\n"
        "X\n"
        "=======\n"
        "Y\n"
        ">>>>>>> b\n"
    )
    u = _cpp_unit()
    u = u.model_copy(update={
        "original_worktree_text": worktree, "marker_span": (1, 5)})
    res = _verify_repo(
        CcsSyntaxValidator(), u,
        _candidate("int f() { return 1; }\n"), str(tmp_path))
    assert res.features.get("syntax_excused_preexisting"), res.message
    assert calls == []  # stage 2 never consulted
    assert "ccs_real_semantics" not in res.features


# ---------------------------------------------------------------------------
# S30-188: SIBLING-COMPOSED stage-2 — the manufactured-starvation fix.
# duckdb-0137: the fixed context carried a LIVE use whose declaration
# lives only in a sibling unit's replayed side; the old buffer kept the
# sibling at its CURRENT side, so every candidate for the dependent unit
# was rejected at a line outside its region (S30-187).
# ---------------------------------------------------------------------------

_SIB_WORKTREE = """#include "answer.h"
int token_source();
<<<<<<< HEAD
int unrelated_current();
=======
int token_sink();
>>>>>>> R
int dependent_unit_below();
<<<<<<< HEAD
int u1_current();
=======
int u1_replayed();
>>>>>>> R
int use_both() { return token_source() + token_sink(); }
int filler_b;
int filler_c;
int filler_d;
"""


def _sib_units(path="src/x.cpp"):
    """Two units over _SIB_WORKTREE: unit 1 (the SECOND block) is the
    verifying unit; unit 0's REPLAYED side carries `int token_sink();`
    — the declaration the fixed-context use at the tail needs."""
    from capybase.adapters.parsers import parse_marker_blocks
    blocks = parse_marker_blocks(_SIB_WORKTREE)
    assert len(blocks) == 2
    spans = [(b.start, b.end) for b in blocks]

    def mk(i, span):
        return ConflictUnit(
            session_id="s", step_index=0, path=path, language="cpp",
            conflict_type="UU", unit_id=f"u{i}",
            unit_kind="text_marker_block",
            base=ConflictSide(label="BASE", text=""),
            current=ConflictSide(label="CURRENT_UPSTREAM_SIDE",
                                 text="int current();"),
            replayed=ConflictSide(
                label="REPLAYED_COMMIT_SIDE",
                text="int token_sink();" if i == 0 else "int rep();"),
            original_worktree_text=_SIB_WORKTREE, marker_span=span)
    return mk(0, spans[0]), mk(1, spans[1])


@skip_no_gxx
def test_stage2_sibling_publication_unblocks_the_dependent_unit(
        tmp_path, monkeypatch):
    """THE 0137 pin: with the sibling's ACCEPTED (replayed-side)
    resolution published, the buffer carries the declaration and the
    innocent candidate PASSES; without the publication (the old
    current-side floor) the same candidate FAILS at the fixed-context
    use — the manufactured starvation, pinned as the old behavior."""
    _reset_cc_caches(monkeypatch)
    repo = _repo_with_unity(tmp_path)
    u0, u1 = _sib_units()
    v = CcsSyntaxValidator()
    cand = _candidate("int u1_final() { return 1; }\n")
    # OLD world (floor): the sibling block sits at its current side —
    # the starvation error fires at the FIXED-CONTEXT use, outside the
    # candidate's region, so the S30-188b line-scoped verdict DEFERS it
    # (the manufactured rejection is gone; the composition's deficiency
    # surfaces at the file gate instead of blaming this candidate)
    res_old = _verify_repo(v, u1, cand, repo)
    assert res_old.passed is True
    assert res_old.features.get("ccs_real_error") == "out_of_region"
    # NEW world: the accepted sibling published — the declaration rides
    # the composed buffer and the check runs CLEAN (no error at all)
    v.set_sibling_resolutions(u1.path, {u0.marker_span: "int token_sink();\n"})
    res_new = _verify_repo(v, u1, cand, repo)
    assert res_new.passed is True
    assert res_new.features.get("ccs_real_error") is False
    assert "token_sink" in v._last_spliced        # the composed truth


@skip_no_gxx
def test_stage2_true_positives_hold_with_siblings(
        tmp_path, monkeypatch):
    """The fix must not weaken real rejections: a candidate with its OWN
    error still fails with the sibling composed."""
    _reset_cc_caches(monkeypatch)
    repo = _repo_with_unity(tmp_path)
    u0, u1 = _sib_units()
    v = CcsSyntaxValidator()
    v.set_sibling_resolutions(u1.path, {u0.marker_span: "int token_sink();\n"})
    bad = "Answer f() { Answer a; return a.nope; }\n"
    res = _verify_repo(v, u1, _candidate(bad), repo)
    assert res.passed is False
    assert "nope" in res.message or "member" in res.message


def test_stage2_publication_scoping_and_clearing():
    """The publication is PATH-scoped and clearable — a stale or foreign
    publication never touches another path's verification."""
    v = CcsSyntaxValidator()
    u0, u1 = _sib_units("src/x.cpp")
    other = _cpp_unit("src/other.cpp")
    v.set_sibling_resolutions("src/x.cpp", {u0.marker_span: "int token_sink();\n"})
    assert v._sibling_resolutions["path"] == "src/x.cpp"
    v.verify(VerificationContext(
        unit=other, candidate=_candidate("int q;\n"),
        config=ValidationConfig(), repo_root=""))
    # the other path's buffer was NOT sibling-composed (no
    # declaration) — RR57-22: the assert only carries weight when a
    # splice happened at all (toolchain-present); on the None return
    # the old `or ""` form was trivially true.
    if v._last_spliced is not None:
        assert "token_sink" not in v._last_spliced
    v.set_sibling_resolutions(None, None)
    assert v._sibling_resolutions is None


def test_publish_sibling_resolutions_reads_accepted_state(tmp_path):
    """The orchestrator channel: accepted pairs for the SAME path,
    EXCLUDING the verifying unit, resolved_texts only; None clears."""
    from capybase.orchestrator import Orchestrator
    orch = object.__new__(Orchestrator)
    u0, u1 = _sib_units()
    from capybase.conflict_model import CandidateResolution
    acc0 = CandidateResolution(candidate_id="a", unit_id="u0",
                               model_name="m", prompt_version="v",
                               resolved_text="int token_sink();\n")
    orch._step_accepted_by_path = {"src/x.cpp": [(u0, acc0)]}
    orch._sibling_composing_validators = [CcsSyntaxValidator()]
    orch._publish_sibling_resolutions(u1)
    pub = orch._sibling_composing_validators[0]._sibling_resolutions
    assert pub == {"path": "src/x.cpp",
                   "spans": {u0.marker_span: "int token_sink();\n"}}
    # self-exclusion: publishing u1's own resolution publishes nothing
    orch._publish_sibling_resolutions(u0)
    assert orch._sibling_composing_validators[0]._sibling_resolutions is None
    # clear
    orch._publish_sibling_resolutions(u1)
    orch._publish_sibling_resolutions(None)
    assert orch._sibling_composing_validators[0]._sibling_resolutions is None


@skip_no_gxx
def test_stage2_out_of_region_error_defers_to_the_file_gate(
        tmp_path, monkeypatch):
    """S30-188b (the completing refinement, found live in rerun4): the
    sibling's ACCEPTED text may itself lack the declaration (0137's
    structural pick kept the current side) — the composed file then
    GENUINELY fails, but at a FIXED-CONTEXT line no unit-1 text can
    fix. The line-scoped verdict defers such errors to the file gate
    (where composed-range attribution + the context-merge act) instead
    of manufacturing another unpassable check."""
    _reset_cc_caches(monkeypatch)
    repo = _repo_with_unity(tmp_path)
    u0, u1 = _sib_units()
    v = CcsSyntaxValidator()
    # the sibling's ACCEPTED text ALSO lacks the declaration (the
    # structural current-side pick) — the composition is truly broken
    v.set_sibling_resolutions(
        u1.path, {u0.marker_span: "int current_side_pick();\n"})
    cand = _candidate("int u1_final() { return 1; }\n")
    res = _verify_repo(v, u1, cand, repo)
    assert res.passed is True      # deferred — not the candidate's fault
    assert res.features.get("ccs_real_error") == "out_of_region"
    # and the error line still lands inside the buffer for the file gate
    assert "token_sink" not in (res.message or "")


@skip_no_gxx
def test_stage2_exact_window_defers_adjacent_boundary_error(
        tmp_path, monkeypatch):
    """S30-195 Fix 3 (duckdb-0002's live shape): the drift at a
    fixed-context line ONE BEFORE the candidate's composed-range start
    (94 vs 95) — the old ±2 slop owned it and rejected the innocent
    candidate; the EXACT window defers (the line is not the
    candidate's)."""
    _reset_cc_caches(monkeypatch)
    repo = _repo_with_unity(tmp_path)
    u0, u1 = _sib_units()
    v = CcsSyntaxValidator()
    # the sibling's ACCEPTED text lacks the declaration (0002: the
    # structural pick) — the composition genuinely fails, but at the
    # fixed-context use line
    v.set_sibling_resolutions(
        u1.path, {u0.marker_span: "int current_side_pick();\n"})
    cand = _candidate("int u1_final() { return 1; }\n")
    res = _verify_repo(v, u1, cand, repo)
    rng = v._last_candidate_range
    # find the error line: the use sits just OUTSIDE the range
    from capybase.verification import _real_semantics_check
    _route, failed, _msg, err_line = _real_semantics_check(
        repo, "src/x.cpp", v._last_spliced, "cpp")
    assert failed is True and err_line is not None
    assert err_line not in range(rng[0], rng[1] + 1)  # outside, adjacent
    assert res.passed is True
    assert res.features.get("ccs_real_error") == "out_of_region"


def test_verify_file_c_build_runs_unbounded(tmp_path):
    """S30-240: no project-independent build cap — the C-verify build
    invocation carries timeout=None (the first build warms the shared
    ccache; a tree takes what it takes)."""
    import capybase.verification as V
    seen = {}

    def fake_rst(cmd, *a, **kw):
        seen["timeout"] = kw.get("timeout")
        import subprocess as _sp
        return _sp.CompletedProcess(str(cmd), 0, stdout="", stderr="")

    orig = V._run_shell_tree
    V._run_shell_tree = fake_rst
    try:
        eng = V.VerificationEngine.default(V.ValidationConfig())
        eng.config.cc_build_command = "make -j2"
        res = eng.verify_file(
            "a.c", "c", "int main(void) { return 0; }\n",
            [((0, 0), "int main(void) { return 0; }\n")],
            repo_root=str(tmp_path))
        assert res.passed, [f.message for f in res.hard_failures]
        assert seen["timeout"] is None       # UNBOUNDED — the new law
    finally:
        V._run_shell_tree = orig


def test_cc_error_location_accepts_severity_less_lines():
    """S31T4-IMPROVE β1 (the jsonc-0004 family): the harness's
    diagnostic extraction can strip the severity token — a
    severity-less line parsed to NOTHING, starving micro-CEGIS's
    stages and both forks' attribution. Warnings were already
    accepted; this adds the no-severity shape."""
    from capybase.verification import _parse_cc_error_location as loc
    assert loc("json_object.c:450:26: ‘struct json_object’ has no "
               "member named ‘o’") == ("json_object", 450)
    assert loc("json_object.c:106:1: no return statement in function "
               "returning non-void [-Werror=return-type]") == (
               "json_object", 106)
    assert loc("src/foo.c:12:3: error: x")[0] == "foo"
    assert loc("random prose with no location") == (None, None)


# ---------------------------------------------------------------------------
# RR-N-72: the general diagnostic-location grammar (any extension, three
# coordinate dialects) — the C-family whitelist stranded every non-C
# language: micro-CEGIS stages and multi-file stall attribution parsed
# (None, None) for rust/python/go/typescript errors.
# ---------------------------------------------------------------------------

def test_rr_n72_rust_diagnostic_location_parses():
    """rustc's colon dialect — the extension whitelist ([chp]+) never
    matched .rs, so a rust conflict's gate errors parsed to nothing and
    every stem-keyed consumer (micro injection, stall attribution)
    silently skipped."""
    stem, line = _parse_cc_error_location(
        "src/lib.rs:42:15: error[E0425]: cannot find value `x` in this scope")
    assert stem == "lib" and line == 42
    # cargo's arrow pointer form
    stem2, line2 = _parse_cc_error_location("    --> src/util.rs:7:9")
    assert stem2 == "util" and line2 == 7


def test_rr_n72_python_diagnostic_location_parses():
    """Python's two dialects: the traceback File-form and the
    colon form (mypy/ruff)."""
    stem, line = _parse_cc_error_location(
        'File "app/main.py", line 42, in <module>')
    assert stem == "main" and line == 42
    stem2, line2 = _parse_cc_error_location(
        "app/main.py:42: error: Incompatible types")
    assert stem2 == "main" and line2 == 42


def test_rr_n72_go_and_typescript_locations_parse():
    """go's colon dialect and tsc/MSVC's paren dialect."""
    stem, line = _parse_cc_error_location(
        "pkg/server.go:88:2: undefined: Config")
    assert stem == "server" and line == 88
    stem2, line2 = _parse_cc_error_location(
        "src/index.ts(12,5): error TS2304: Cannot find name 'X'.")
    assert stem2 == "index" and line2 == 12


def test_rr_n72_stall_attribution_resolves_rust_multi_file():
    """THE consumer victim: the real _stall_attributed_path on a
    multi-file rust step — pre-fix every error line parsed None, paths
    stayed empty, and multi-file stall recovery returned None (permanently
    disabled for non-C languages). Post-fix the errors attribute to the
    offending merged file."""
    from types import SimpleNamespace
    from capybase.orchestrator import Orchestrator

    class _FakeOrch:
        _micro_path_for_stem = Orchestrator._micro_path_for_stem
        _step_merged_paths = Orchestrator._step_merged_paths
        _seam_entry_diagnostics = [
            "src/lib.rs:42:15: error[E0425]: cannot find value `cfg`",
            "src/lib.rs:57:9: error[E0412]: cannot find type `Wrapper`",
        ]

    result = SimpleNamespace(units_by_path={
        "src/lib.rs": [object()], "src/util.rs": [object()]})
    assert Orchestrator._stall_attributed_path(_FakeOrch(), result) == \
        "src/lib.rs"
    # two DIFFERENT implicated files stay unattributed (the single-path law)
    class _FakeTwo(_FakeOrch):
        _seam_entry_diagnostics = [
            "src/lib.rs:42:15: error[E0425]: cannot find value `cfg`",
            "src/util.rs:7:9: error[E0412]: bad type",
        ]
    assert Orchestrator._stall_attributed_path(_FakeTwo(), result) is None


@skip_no_gxx
def test_rr_f07_sibling_composition_uses_batch_coordinates(tmp_path):
    """RR-F-07 leg 1: the sibling-composed buffer must be ONE batch
    splice. The old sequential loop spliced each sibling at its ORIGINAL
    marker_span into an ALREADY-SHIFTED buffer: verifying the THIRD unit,
    the first (line-shrinking) sibling shifted every later line, and the
    second sibling then spliced at its ORIGINAL span — overwriting the
    wrong lines and leaving ITS conflict markers in the composed buffer
    (poisoning the compile verdict)."""
    from capybase.adapters.parsers import parse_marker_blocks

    worktree = (
        '#include "answer.h"\n'
        "int token_source();\n"
        "<<<<<<< HEAD\n"
        "int z0_current_a();\n"
        "int z0_current_b();\n"
        "int z0_current_c();\n"
        "=======\n"
        "int z0_replayed();\n"
        ">>>>>>> R\n"
        "int between_zero_and_one;\n"
        "<<<<<<< HEAD\n"
        "int u1_current();\n"
        "=======\n"
        "int u1_replayed();\n"
        ">>>>>>> R\n"
        "int between_one_and_two;\n"
        "<<<<<<< HEAD\n"
        "int u2_current();\n"
        "=======\n"
        "int u2_replayed();\n"
        ">>>>>>> R\n"
        "int use_both() { return token_source(); }\n"
    )
    blocks = parse_marker_blocks(worktree)
    assert len(blocks) == 3
    spans = [(b.start, b.end) for b in blocks]

    def mk(i, span):
        return ConflictUnit(
            session_id="s", step_index=0, path="src/x.cpp", language="cpp",
            conflict_type="UU", unit_id=f"u{i}",
            unit_kind="text_marker_block",
            base=ConflictSide(label="BASE", text=""),
            current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text="X"),
            replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text="Y"),
            original_worktree_text=worktree, marker_span=span,
        )

    u2 = mk(2, spans[2])
    v = CcsSyntaxValidator()
    # sibling 0 SHRINKS its 7-line block to 1 line (the shift source);
    # sibling 1 replaces its block normally
    v.set_sibling_resolutions("src/x.cpp", {
        spans[0]: "int z0_kept();\n",
        spans[1]: "int u1_kept();\n",
    })
    res = _verify(v, u2, _candidate("int u2_final() { return 9; }\n"))
    composed = v._last_spliced
    # both siblings' ACCEPTED texts ride the composed buffer, at lines
    # that account for sibling 0's shrink
    assert "int z0_kept();" in composed and "int u1_kept();" in composed
    # the old sequential loop left the LATER sibling's markers behind
    # (spliced at its pre-shift span, the block was never replaced)
    assert "<<<<<<<" not in composed and "=======" not in composed
    # the candidate's composed range covers its own text
    lo, hi = v._last_candidate_range
    cands = composed.split("\n")
    assert lo <= _line_of(cands, "int u2_final") <= hi


def _line_of(lines, needle):
    for i, ln in enumerate(lines):
        if needle in ln:
            return i
    raise AssertionError(f"{needle} not in buffer")


def test_rr_f24_ladder_uses_compile_commands_and_guards_semicolon_rung():
    """RR-F-24 (the wiring pin, the F-01 getsource precedent): the
    ladder's shared re-verify consults compile_commands.json FIRST
    (the bare standalone carries only -I repo_root and -I file_dir —
    a rung repair needing the build's real flags parsed FALSE and the
    ladder discarded its own correct fixes), and the semicolon rung
    is guarded like every sibling (an unguarded fire after a
    successful rung could overwrite the good buffer)."""
    import inspect
    from capybase.verification import VerificationEngine

    src = inspect.getsource(VerificationEngine.verify_file)
    lad = src.index("def _ladder_reparse")
    fallback = src.index("_compile_ccs(", lad)
    cc = src.index("_try_compile_commands(", lad)
    assert cc < fallback, (
        "compile_commands must be consulted before the bare fallback")
    # the bare fallback still exists (no cc entry → the standalone).
    # (RR57-22: the two tail asserts restated what the index/rindex
    # calls above already proved — a failed lookup raises.)
    # the semicolon rung is guarded
    src.index("_try_repair_struct_semicolon(", lad)
    src.rindex("if not syntax_ok:", lad)


@skip_no_gxx  # RR57-22: its 11 siblings have it — the unity route
              # shells out to g++; a hard-fail became a skip
def test_rr19_51_review_deep_include_unity_translates_lines(tmp_path):
    """The RR19-51 review catch: the unity route's verdict line was
    TU-ABSOLUTE — the candidate is inlined at the include line's
    position, so a deep-include TU (include below line 1) reported its
    own candidate errors far outside the buffer's region and the unit
    gate DEFERRED on the candidate's own semantics (probe: include at
    TU line 5, candidate error on buffer line 2 -> err_line 6). The
    line now translates by the include's TU position; line-1 TUs
    (every existing fixture) are unchanged, and TU-preamble/tail errors
    land outside the buffer after translation and defer — correct."""
    import subprocess as _sp
    from pathlib import Path as _P
    from capybase.verification import _real_semantics_check
    repo = tmp_path / "r"
    repo.mkdir()
    def _git(*a):
        _sp.run(["git", "-C", str(repo), *a], check=True,
                capture_output=True)
    _git("init", "-q", "-b", "main")
    (repo / "build").mkdir()
    (repo / "build" / "unity.cpp").write_text(
        "// l1\n// l2\n// l3\n// l4\n"
        + '#include "../src/x.cpp"\n'
        + "int tail() { return 0; }\n")
    (repo / "src").mkdir()
    (repo / "src" / "x.cpp").write_text("int ok_func();\n")
    (repo / "answer.h").write_text("struct Answer { int a; };\n")
    (repo / "build" / "compile_commands.json").write_text(
        '[{"directory": "%s", "command":'
        ' "g++ -fsyntax-only -I%s build/unity.cpp",'
        ' "file": "build/unity.cpp"}]' % (repo, repo))
    _git("add", ".")
    _git("commit", "-qm", "base")
    spliced = '#include "answer.h"\nAnswer f() { Answer a; return a.nope; }\n'
    out = _real_semantics_check(str(repo), "src/x.cpp", spliced, "cpp")
    assert out is not None and out[1] is True
    # the candidate's error is on BUFFER line 2 — translated, not TU-6
    assert out[3] == 2, out[3]


def test_rr54_02_syntax_preflight_survives_no_build_state(tmp_path):
    """RR54-02: verify_file's syntax-preflight branch called
    `_bs.record_probe(...)` UNGUARDED — every sibling _bs site checks
    None, but this one raised AttributeError ('NoneType' has no
    attribute 'record_probe') inside the try when a harness or
    subclass ran without build state (only FileNotFoundError is caught
    downstream). With the guard: a real VerificationResult, never a
    crash."""
    from capybase.verification import VerificationEngine, ValidationConfig
    ve = VerificationEngine([], ValidationConfig(
        cc_build_command="true", enable_syntax_preflight=True,
        require_syntax_if_supported=True))
    ve.build_state = None
    code = "int main(void) { return 0; }\n"
    r = ve.verify_file("a.c", "c", code, [], repo_root=str(tmp_path),
                       whole_text=code)
    # a returned result, never a raised exception (the pre-fix
    # AttributeError propagated out of verify_file — only
    # FileNotFoundError is caught there). (RR57-22: the
    # hasattr-__traceback__ assert could never fire — any returned
    # object lacks it, a raise errors earlier.)
    assert r.passed, r.message
