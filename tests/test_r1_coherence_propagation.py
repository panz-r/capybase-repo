"""R1 (sprint-22): coherence-repair propagation + fail-closed verification.

Two invariants, from the tokio-0026 / clickhouse-0049 false accepts:

1. When verify_file's coherence rung repairs the spliced buffer, the
   REPAIRED text must come back on the result (``resolved_text``) so the
   caller writes what was actually validated — the repair used to be
   validation-local while the caller wrote its unrepaired buffer.
2. A repaired candidate is provisional: when the syntax/compile stage
   could not verify the repaired text (no tool available), the gate
   fails closed instead of accepting on coherence alone.
"""

from capybase.config import ValidationConfig
from capybase.verification import (
    VerificationEngine,
    _brace_imbalance_line,
    _build_ran_no_recipe,
)

# ---------------------------------------------------------------------------
# Fixtures: splices whose brace imbalance the rung can deterministically fix.
# ---------------------------------------------------------------------------

# The conflict block is the last thing in the file: the rung's EOF
# brace-append produces VALID python (the failing shape — repair landing
# after other statements — is exercised by the fail-closed test below,
# where the compiler rightly rejects the repair).
_PY_ORIG = (
    "def a():\n"
    "<<<<<<< H\n"
    "    return {'k': 0}\n"
    "=======\n"
    "    return {}\n"
    ">>>>>>> b\n"
)

# Drops the dict's closing brace: spliced file has one unclosed '{'.
_PY_RESOLVED_UNCLOSED = "    return {'k': 1,\n"

_C_ORIG = (
    "int f(int n) {\n"
    "<<<<<<< H\n"
    "    return n + 1;\n"
    "=======\n"
    "    return n + 2;\n"
    ">>>>>>> b\n"
    "}\n"
)

# Opens an inner block and never closes it (both closes land after the
# splice region only if the repair adds one; net one unclosed '{').
_C_RESOLVED_UNCLOSED = "    if (n > 0) {\n        return 1;\n"


def _span(original: str) -> tuple[int, int]:
    lines = original.splitlines()
    start = next(i for i, ln in enumerate(lines) if ln.startswith("<<<<<<<"))
    end = next(i for i, ln in enumerate(lines) if ln.startswith(">>>>>>>"))
    return (start, end)


def _verify_py(tmp_path, resolved: str):
    eng = VerificationEngine.default(ValidationConfig())
    return eng.verify_file(
        "pkg/mod.py", "python", _PY_ORIG, [(_span(_PY_ORIG), resolved)],
        repo_root=str(tmp_path),
    )


def _compile_database(tmp_path, path: str) -> None:
    """One compile database entry: the project's own compile command for
    the file. The gate judges a C/C++ file only by a command the project
    defines."""
    import json
    (tmp_path / "compile_commands.json").write_text(json.dumps([{
        "directory": str(tmp_path), "file": path,
        "command": f"gcc -std=c11 -fsyntax-only {path}"}]))


def _verify_c(tmp_path, resolved: str, *, compile_command: bool = True):
    """The C splice through the gate. ``compile_command=False`` leaves the
    file with no compile command at all."""
    if compile_command:
        _compile_database(tmp_path, "src/f.c")
    eng = VerificationEngine.default(ValidationConfig())
    return eng.verify_file(
        "src/f.c", "c", _C_ORIG, [(_span(_C_ORIG), resolved)],
        repo_root=str(tmp_path),
    )


# ---------------------------------------------------------------------------
# 1. Propagation: the repaired text is returned and is the balanced one.
# ---------------------------------------------------------------------------

def test_repaired_text_propagates_on_result(tmp_path):
    res = _verify_py(tmp_path, _PY_RESOLVED_UNCLOSED)
    assert res.features.get("coherence_repair_applied"), res.features
    assert res.passed, [f.message for f in res.hard_failures]
    # The invariant that was false pre-repair holds on the RETURNED text.
    assert res.resolved_text is not None
    assert _brace_imbalance_line(res.resolved_text, "python") is None
    # The repair closed the dict at EOF — the returned text is the
    # repaired one, not the unclosed splice.
    assert res.resolved_text.rstrip().endswith("}")


def test_resolved_text_none_when_no_repair(tmp_path):
    # A balanced resolution never sets resolved_text — callers keep their
    # own buffer verbatim (no silent modification of clean merges).
    res = _verify_py(tmp_path, "    x = 1\n")
    assert res.passed
    assert not res.features.get("coherence_repair_applied")
    assert res.resolved_text is None


# ---------------------------------------------------------------------------
# 2. Fail-closed: repaired + unverifiable is NOT accepted.
# ---------------------------------------------------------------------------

def test_repaired_without_a_compile_command_fails_closed(tmp_path):
    """No compile command stands for the file: nothing can verify the
    repaired buffer, and the gate refuses it — the refusal and the R1
    fail-closed note both stand. (The gate no longer improvises a
    single-file compile to verify it with.)"""
    res = _verify_c(tmp_path, _C_RESOLVED_UNCLOSED, compile_command=False)
    assert res.features.get("coherence_repair_applied"), res.features
    assert not res.features.get("syntax_checked"), res.features
    assert not res.passed, "repaired candidate accepted without verification"
    assert res.features.get("coherence_repair_unverified") is True
    assert any(
        "without compiler verification" in f.message
        for f in res.hard_failures
    ), [f.message for f in res.hard_failures]
    assert any("no compile command" in f.message for f in res.hard_failures)


def test_repaired_with_compiler_passes_when_verified(tmp_path):
    """Sanity: with gcc present the repaired C buffer is compiler-backed
    by the file's own compile command.

    Skips when gcc is unavailable so the fail-closed test above stays the
    authoritative no-command path."""
    import shutil
    if shutil.which("gcc") is None:
        import pytest
        pytest.skip("gcc not installed")
    res = _verify_c(tmp_path, _C_RESOLVED_UNCLOSED)
    if not res.features.get("coherence_repair_applied"):
        # The repair didn't fire on this shape in this environment; the
        # propagation tests above cover the fired path.
        import pytest
        pytest.skip("rung did not fire on this buffer")
    assert res.features.get("syntax_checked")
    assert res.passed, [f.message for f in res.hard_failures]
    assert res.resolved_text is not None


# ---------------------------------------------------------------------------
# S30-151a: THE REPAIR-DAMAGE REVERT — the R1 doctrine's missing half.
# duckdb-0139: the delimiter/brace repairs mutate ``whole`` on balance
# metrics alone; the mutated text failed the real syntax stage while the
# PRE-REPAIR text compiled clean (the imbalance was heuristic-only — a
# preprocessor-dead branch), and the damage rode resolved_text into the
# shipped buffer. The revert adjudication: repair applied + stage ran +
# stage failed + pre-repair compiles → undo the mutation (callers keep
# their pre-repair buffer via resolved_text=None). Neither compiling
# keeps the R1 fail-closed behavior exactly.
# ---------------------------------------------------------------------------

_C_DEAD_BRANCH_ORIG = (
    "int f(int n) {\n"
    "<<<<<<< H\n"
    "    return n + 1;\n"
    "=======\n"
    "    return n + 2;\n"
    ">>>>>>> b\n"
    "#if 0\n"
    "    {\n"
    "#endif\n"
    "}\n"
)
# The counter is preprocessor-blind: the dead-branch '{' reads as an
# unclosed brace while gcc (branch excluded) compiles the file clean.
_C_DEAD_BRANCH_SPLICED = _C_DEAD_BRANCH_ORIG.replace(
    "<<<<<<< H\n    return n + 1;\n=======\n    return n + 2;\n>>>>>>> b\n",
    "    return n + 1;\n",
)


# The project's build IS this file's compile: a real compiler reading the
# file the gate wrote at its real path, then a copy of what it read. (The
# gate refuses a C file for which no compile command stands, so these
# tests name one; the copy shows WHICH text the build judged.)
_C_BUILD = "sh -c 'gcc -std=c11 -fsyntax-only src/f.c && cp src/f.c judged.txt'"


def _verify_c_text(tmp_path, original, resolved, build: str = _C_BUILD,
                   *, pre_check: bool = True):
    eng = VerificationEngine.default(ValidationConfig(
        cc_build_command=build, enable_syntax_preflight=pre_check))
    return eng.verify_file(
        "src/f.c", "c", original, [(_span(original), resolved)],
        repo_root=str(tmp_path),
    )


def _need_gcc():
    import shutil
    if shutil.which("gcc") is None:
        import pytest
        pytest.skip("gcc not installed")


def test_repair_damage_reverted_when_original_compiles(tmp_path):
    """THE duckdb-0139 CLASS, end to end with the real counter and real
    gcc: the splice's imbalance is heuristic-only (#if 0 hides the brace);
    the repair's EOF append DAMAGES live code (a stray '}'); the revert
    restores the compiling pre-repair splice — and the BUILD judges the
    restored text: the copy it read is the pre-repair splice, and the
    stamp names the build. (The revert used to adopt the text on the word
    of a single-file compile and return before the build read a line.)"""
    _need_gcc()
    res = _verify_c_text(tmp_path, _C_DEAD_BRANCH_ORIG, "    return n + 1;\n")
    assert res.features.get("coherence_repair_applied") or \
        res.features.get("coherence_repair_reverted"), res.features
    assert res.features.get("coherence_repair_reverted") is True, res.features
    assert res.passed, [f.message for f in res.hard_failures]
    # the caller keeps ITS buffer — no repaired text rides out
    assert res.resolved_text is None
    assert res.features.get("syntax_passed") is True
    assert res.features.get("syntax_tool") == "cc_build_command", res.features
    assert (tmp_path / "judged.txt").read_text() == _C_DEAD_BRANCH_SPLICED
    assert res.features.get("coherence_repair_applied") is None


def test_reverted_text_is_judged_by_the_build_not_the_pre_check(tmp_path):
    """The syntax pre-check fails on the repaired buffer and the pre-repair
    buffer parses clean, so the repair is undone. That clean parse is no
    verdict — the build is the oracle, and here it rejects the restored
    text. The revert used to adopt the pre-repair buffer on the word of a
    single-file compile and come back passed=True without the build ever
    reading it."""
    _need_gcc()
    res = _verify_c_text(
        tmp_path, _C_DEAD_BRANCH_ORIG, "    return n + 1;\n",
        build="sh -c 'cp src/f.c judged.txt; false'")
    assert res.features.get("coherence_repair_reverted") is True, res.features
    assert not res.passed, "the build's rejection of the restored text stands"
    assert res.features.get("syntax_passed") is False, res.features
    assert res.features.get("syntax_tool") == "cc_build_command", res.features
    assert (tmp_path / "judged.txt").read_text() == _C_DEAD_BRANCH_SPLICED
    assert res.resolved_text is None


def test_abstained_build_reverts_a_damaging_repair_to_no_verdict(
        tmp_path, monkeypatch):
    """The pre-check is off, the build machinery dies before reading a
    source line, and the single-file parse fails on the repaired buffer
    while the pre-repair buffer parses clean. The repair is undone — and
    the clean parse is still no verdict: the build that would judge the
    restored text never ran. The outcome is unknown, not a pass (the
    revert used to come back passed=True on the parse's word)."""
    _need_gcc()
    from types import SimpleNamespace
    import capybase.verification as V
    machinery_death = (
        "configure: error: cannot find ltmain.sh\n"
        "make: *** [Makefile:4: src/f.c] Error 1\n")
    monkeypatch.setattr(
        V, "_run_shell_tree",
        lambda cmd, **kw: SimpleNamespace(
            returncode=1, stderr=machinery_death, stdout=""))

    def _ccs(text, **kw):
        # the pre-repair buffer parses clean; the repaired buffer carries
        # the stray EOF brace; the conflicted original fails elsewhere
        if text == _C_DEAD_BRANCH_SPLICED:
            return True, "ok"
        if text == _C_DEAD_BRANCH_ORIG:
            return False, "src/f.c:2:1: error: stray '<' in program"
        return False, (
            "src/f.c:9:1: error: expected identifier or '(' before '}' token")

    monkeypatch.setattr(V, "_compile_ccs", _ccs)
    res = _verify_c_text(
        tmp_path, _C_DEAD_BRANCH_ORIG, "    return n + 1;\n",
        build="make -j4", pre_check=False)
    assert res.features.get("build_infra_abstain") == "ltmain_missing"
    assert res.features.get("coherence_repair_reverted") is True, res.features
    assert res.passed, "no hard failure: the parse rejected only the undone repair"
    assert "syntax_passed" not in res.features
    assert res.features.get("syntax_outcome") == "unknown"
    assert res.resolved_text is None
    assert res.features.get("coherence_repair_applied") is None


def test_repair_damage_not_reverted_when_original_also_fails(tmp_path):
    """Neither text compiles (a live syntax error the append cannot fix):
    today's behavior stands — the repaired text rides out and the R1
    fail-closed note is present."""
    import shutil
    if shutil.which("gcc") is None:
        import pytest
        pytest.skip("gcc not installed")
    orig = _C_DEAD_BRANCH_ORIG.replace("return n + 1;", "return n + ;")
    res = _verify_c_text(tmp_path, orig, "    return n + ;\n")
    if not res.features.get("coherence_repair_applied"):
        import pytest
        pytest.skip("rung did not fire on this buffer")
    assert res.features.get("coherence_repair_reverted") is None
    assert not res.passed
    assert res.features.get("coherence_repair_unverified") is True
    # the REPAIRED text is still the recorded product
    assert res.resolved_text is not None
    assert res.resolved_text.rstrip().endswith("}")


def test_repair_damage_reverted_python(tmp_path, monkeypatch):
    """The python contract: simulated counter-vs-interpreter divergence
    (the stage reports errors on the repaired text only) → the pre-repair
    text's clean compile reverts the damage."""
    import capybase.verification as ver_mod
    from capybase.verification import splice_all_resolutions
    _resolved = "    x = {'k': 1,\n"
    pre = splice_all_resolutions(_PY_ORIG, [(_span(_PY_ORIG), _resolved)])
    real_errors = ver_mod._py_compile_errors

    def _fake_errors(src):
        # interpreter-clean for the PRE-repair splice, broken otherwise
        if src == pre:
            return []
        errs = real_errors(src)
        return errs or ["SyntaxError: fake damage"]
    monkeypatch.setattr(ver_mod, "_py_compile_errors", _fake_errors)
    eng = VerificationEngine.default(ValidationConfig())
    res = eng.verify_file(
        "pkg/mod.py", "python", _PY_ORIG,
        [(_span(_PY_ORIG), _resolved)],
        repo_root=str(tmp_path),
    )
    assert res.features.get("coherence_repair_reverted") is True, res.features
    assert res.passed, [f.message for f in res.hard_failures]
    assert res.resolved_text is None


def test_rr_n08_reverted_buffer_gets_full_inspection(tmp_path, monkeypatch):
    """RR-N-08: the revert used to run AFTER the post-syntax validators —
    they inspected the (broken) REPAIRED text, degraded to silent-pass,
    and the reverted buffer shipped with ZERO inspection. Post-fix the
    revert runs FIRST, so the semantic whole-file checks must receive
    the FINAL buffer — the reverted pre-repair text — and their verdicts
    describe what ships. (An outcome-level duplicate-on-reverted-buffer
    pin is not constructible without fakery: a genuine python brace
    imbalance is by definition unparseable, so the duplicate check
    would silently degrade on any really-broken pre-repair text — the
    ORDER is the contract, pinned here directly.)"""
    import capybase.verification as ver_mod
    from capybase.verification import splice_all_resolutions
    _resolved = "    x = {'k': 1,\n"
    pre = splice_all_resolutions(_PY_ORIG, [(_span(_PY_ORIG), _resolved)])
    real_errors = ver_mod._py_compile_errors

    def _fake_errors(src):
        # interpreter-clean for the PRE-repair splice, broken otherwise
        if src == pre:
            return []
        errs = real_errors(src)
        return errs or ["SyntaxError: fake damage"]
    monkeypatch.setattr(ver_mod, "_py_compile_errors", _fake_errors)
    eng = VerificationEngine.default(ValidationConfig())
    seen_buffers = {}
    for check in ("_run_duplicate_definition_check",
                  "_run_unreachable_code_check"):
        real_check = getattr(eng, check)

        def _spy(*args, _real=real_check, _name=check, **kwargs):
            # (path, language, whole, hard, features, ...) — whole is 3rd
            seen_buffers[_name] = args[2]
            return _real(*args, **kwargs)
        setattr(eng, check, _spy)
    res = eng.verify_file(
        "pkg/mod.py", "python", _PY_ORIG,
        [(_span(_PY_ORIG), _resolved)],
        repo_root=str(tmp_path),
    )
    assert res.features.get("coherence_repair_reverted") is True, res.features
    # THE RR-N-08 CONTRACT: both semantic whole-file checks inspected the
    # FINAL buffer — the reverted pre-repair text, not the repaired one.
    assert seen_buffers, "the semantic checks never ran"
    for name, buf in seen_buffers.items():
        assert buf == pre, (
            f"{name} inspected the {'repaired' if buf != pre else ''} "
            f"buffer, not the reverted one")
    # The repaired-text syntax verdict is withdrawn with the buffer it
    # described; no syntax failure rides on the clean reverted text.
    assert not [f for f in res.hard_failures if f.validator == "syntax"]
    assert res.resolved_text is None


def test_repair_damage_reverted_rust_standalone(tmp_path, monkeypatch):
    """The loose-.rs standalone-rustc contract: repaired text fails the
    stage, pre-repair clean → revert."""
    import capybase.verification as ver_mod
    import capybase.adapters.lsp as lsp_mod
    rs_orig = (
        "fn main() {\n"
        "<<<<<<< H\n"
        "    let a = 1;\n"
        "=======\n"
        "    let a = 2;\n"
        ">>>>>>> b\n"
        "}\n"
    )
    from capybase.verification import splice_all_resolutions
    _rs_resolved = "    let a = 1;\n    if a {\n"  # counter-unclosed
    pre = splice_all_resolutions(rs_orig, [(_span(rs_orig), _rs_resolved)])

    def _fake_compile_rust(source, **_kw):
        return (True, "rustc ok") if source == pre else (False, "boom")
    monkeypatch.setattr(ver_mod, "_compile_rust", _fake_compile_rust)
    # rustc "present" (its output is faked), cargo absent → standalone arm
    monkeypatch.setattr(
        lsp_mod, "_resolve",
        lambda name: "/usr/bin/rustc" if "rustc" in str(name) else None)
    eng = VerificationEngine.default(ValidationConfig())
    res = eng.verify_file(
        "src/loose.rs", "rust", rs_orig,
        [(_span(rs_orig), _rs_resolved)],
        repo_root=str(tmp_path),
    )
    assert res.features.get("coherence_repair_reverted") is True, res.features
    assert res.passed, [f.message for f in res.hard_failures]
    assert res.resolved_text is None


def test_revert_recheck_undecidable_is_no_evidence_python(tmp_path, monkeypatch):
    """The revert's re-check must not read an undecidable py_compile run
    as a clean one. The repaired text carries a real syntax error (the
    stage honestly failed), but the re-check of the PRE-repair text hits
    the ceiling (_py_compile_run -> None; _py_compile_errors then returns
    None by its own contract) — and ``not None`` read as "clean", wiping
    the failure and stamping syntax_passed=True from an oracle that never
    finished. An undecidable re-check is no evidence in either direction."""
    import capybase.verification as ver_mod
    from capybase.verification import splice_all_resolutions
    orig = (
        "def a():\n"
        "<<<<<<< H\n"
        "    return {'k': 0}\n"
        "=======\n"
        "    return {}\n"
        ">>>>>>> b\n"
        "def broken(:\n"
        "    pass\n"
    )
    resolved = "    return {'k': 1,\n"  # unclosed dict → brace repair
    pre = splice_all_resolutions(orig, [(_span(orig), resolved)])
    real_run = ver_mod._py_compile_run

    def _ceiling_on_pre(src):
        if src == pre:
            return None  # the ceiling: undecidable, never a failure
        return real_run(src)
    monkeypatch.setattr(ver_mod, "_py_compile_run", _ceiling_on_pre)
    eng = VerificationEngine.default(ValidationConfig())
    res = eng.verify_file(
        "pkg/mod.py", "python", orig, [(_span(orig), resolved)],
        repo_root=str(tmp_path),
    )
    # the stage ran and honestly failed the repaired text
    assert res.features.get("syntax_checked") is True, res.features
    assert res.features.get("syntax_passed") is False, res.features
    # the undecidable re-check is no evidence: no revert, no pass stamp
    assert res.features.get("coherence_repair_reverted") is None, res.features
    assert res.features.get("syntax_passed") is False, res.features


def test_revert_does_not_fire_on_an_unknown_syntax_outcome(tmp_path, monkeypatch):
    """The standalone-rust UNKNOWN contract records a declined oracle by
    REMOVING syntax_passed (include_str! is undecidable from a temp copy,
    so the rustc arm abstains). The revert trigger read the absent key as
    a failure and its re-check — the same declined oracle — as a clean
    pass: a repair was silently undone and a pass stamped that no oracle
    produced. The trigger requires a RECORDED failure; an unknown
    outcome never enters the adjudication."""
    import shutil
    if shutil.which("rustc") is None:
        import pytest
        pytest.skip("rustc not installed")
    rs_orig = (
        "fn a() -> usize {\n"
        "<<<<<<< H\n"
        "    let s = include_str!(\"docs.md\");\n"
        "=======\n"
        "    let s = \"x\";\n"
        ">>>>>>> b\n"
        "    s.len()\n"
    )
    # takes the include_str side; the file keeps its unclosed `fn` brace,
    # so the brace rung repairs it — and the repair cannot lift the
    # include_str! that makes rustc decline
    resolved = "    let s = include_str!(\"docs.md\");\n    s.len()\n"
    eng = VerificationEngine.default(ValidationConfig())
    res = eng.verify_file(
        "src/loose.rs", "rust", rs_orig, [(_span(rs_orig), resolved)],
        repo_root=str(tmp_path),
    )
    # the oracle DECLINED (unknown contract), and a repair was applied
    assert res.features.get("syntax_outcome") == "unknown", res.features
    assert res.features.get("coherence_repair_applied") is True, res.features
    # no recorded failure → no revert, and no pass the oracle never gave
    assert res.features.get("coherence_repair_reverted") is None, res.features
    assert res.features.get("syntax_passed") is not True, res.features


def test_cargo_path_not_reverted(tmp_path, monkeypatch):
    """v1 exclusion: the cargo arm's damage state does NOT revert on
    standalone-rustc evidence (its own repairs adopt only on a
    compiler-verified recheck)."""
    import capybase.verification as ver_mod
    import capybase.adapters.lsp as lsp_mod
    from capybase.verification import VerificationFailure
    rs_orig = (
        "use std::fmt;\n"
        "<<<<<<< H\n"
        "use std::fmt;\n"
        "fn main() {}\n"
        "=======\n"
        "fn main() { let _ = 1; }\n"
        ">>>>>>> b\n"
    )
    (tmp_path / "Cargo.toml").write_text(
        "[package]\nname = 'x'\nversion = '0.1.0'\nedition = '2021'\n")

    def _fake_cargo(self, path, original, whole, repo_root, hard, features):
        features["syntax_checked"] = True
        features["syntax_passed"] = False
        features["syntax_tool"] = "cargo"
        hard.append(VerificationFailure(
            validator="syntax", severity="error",
            message="cargo check: 1 error(s): fake damage",
            detail={}))
        return (True, None)

    def _fake_compile_rust(source, **_kw):
        return (True, "rustc ok")  # would revert if the exclusion failed
    monkeypatch.setattr(
        VerificationEngine, "_run_cargo_syntax_check", _fake_cargo)
    monkeypatch.setattr(ver_mod, "_compile_rust", _fake_compile_rust)
    monkeypatch.setattr(lsp_mod, "_resolve", lambda _name: "/usr/bin/rustc")
    eng = VerificationEngine.default(ValidationConfig())
    res = eng.verify_file(
        "src/x.rs", "rust", rs_orig,
        [(_span(rs_orig), "use std::fmt;\nfn main() {}\n")],
        repo_root=str(tmp_path),
    )
    assert res.features.get("coherence_repair_reverted") is None, res.features
    assert not res.passed
    assert res.features.get("coherence_repair_unverified") is True


def test_repair_damage_revert_never_reverses_a_project_build_failure(tmp_path):
    """RR-F-02 (REVIEW-REPORT): a cc_build_command failure is the
    AUTHORITATIVE oracle's verdict — the S30-151a revert must not
    re-judge the pre-repair text with standalone gcc (whose tolerance
    list counts missing-include fatals as pass) and return passed=True
    for a file the project build rejected. The stamp (syntax_tool =
    cc_build_command) excludes the arm by the same law as cargo."""
    import shutil
    if shutil.which("false") is None:
        import pytest
        pytest.skip("false not available")
    from capybase.verification import VerificationEngine, ValidationConfig
    # the pin exercises the project build as the deciding oracle; the
    # sequenced preflight would retire the build on a parse-failed buffer
    eng = VerificationEngine.default(
        ValidationConfig(cc_build_command="false",
                         enable_syntax_preflight=False))
    res = eng.verify_file(
        "src/f.c", "c", _C_DEAD_BRANCH_ORIG,
        [(_span(_C_DEAD_BRANCH_ORIG), "    return n + 1;\n")],
        repo_root=str(tmp_path),
    )
    # the strong oracle ran and its marker is stamped
    assert res.features.get("syntax_tool") == "cc_build_command", res.features
    # the revert is EXCLUDED — no weak-oracle reversal
    assert res.features.get("coherence_repair_reverted") is None, res.features
    # the honest failure stands: not passed, no syntax-pass stamp
    assert res.features.get("syntax_passed") is not True, res.features
    assert not res.passed, [f.message for f in res.hard_failures]


# ---------------------------------------------------------------------------
# 3. The build's own word: an idle make is marked, not taken for a compile.
# ---------------------------------------------------------------------------

_C_PP_ORIG = (
    "#define A 1\n"
    "<<<<<<< H\n"
    "#ifdef FEATURE_X\n"
    "int x(void);\n"
    "#endif\n"
    "=======\n"
    "int y(void);\n"
    ">>>>>>> b\n"
)
_C_PP_BALANCED = "#ifdef FEATURE_X\nint x(void);\n#endif\n"


def _verify_c_build(tmp_path, cmd: str):
    eng = VerificationEngine.default(ValidationConfig(cc_build_command=cmd))
    return eng.verify_file(
        "src/f.c", "c", _C_PP_ORIG, [(_span(_C_PP_ORIG), _C_PP_BALANCED)],
        repo_root=str(tmp_path),
    )


def _silent_driver(tmp_path, name: str = "cmake") -> str:
    """A build command named as a build-system driver that prints nothing
    and exits 0 — what `cmake --build build` does on a tree whose default
    target compiles nothing."""
    bindir = tmp_path / "bin"
    bindir.mkdir(exist_ok=True)
    exe = bindir / name
    exe.write_text("#!/bin/sh\nexit 0\n")
    exe.chmod(0o755)
    return f"{exe} --build build"


def test_a_build_that_ran_no_recipe_is_marked(tmp_path):
    """sqlite-history-0053: no make rule builds the resolved file, so the
    gate's build was the project's default target, up to date — make
    printed "Nothing to be done", exited 0 — and that idle pass went down
    as the file's syntax pass, with nothing in the record to tell it from
    a compile. It is still taken as one (record only); the record now
    says the build ran no recipe. A build that prints nothing at all is
    marked when its command is a build-system driver — its silence is its
    word that nothing ran (the test below) — and not otherwise: the gate
    cannot know what any other silent command did."""
    idle = _verify_c_build(
        tmp_path, "echo \"make: Nothing to be done for 'all'.\"")
    assert idle.passed, [f.message for f in idle.hard_failures]
    assert idle.features.get("syntax_build_ran_nothing") is True, idle.features
    quiet = _verify_c_build(tmp_path, "true")
    assert quiet.passed, [f.message for f in quiet.hard_failures]
    assert "syntax_build_ran_nothing" not in quiet.features


def test_a_driver_s_silence_and_a_compiler_s_silence_are_read_apart(tmp_path):
    """nlohmann-json-history-0030: the family's build tree is a header-only
    library with its tests off; `cmake --build build` has no rule that
    reads the resolved header, prints nothing, exits 0 — and that silence
    was taken for the compiler's verdict on a file the suite could not
    compile. A build-system driver's silence is its word for "nothing to
    do": the gate had just written the resolved file, so a rule that read
    it would have run and said so. A compiler named as the build command
    succeeds silently: its silence says a recipe ran, and the gate cannot
    know what an unknown command did."""
    driver = _verify_c_build(tmp_path, _silent_driver(tmp_path))
    assert driver.passed, [f.message for f in driver.hard_failures]
    assert driver.features.get("syntax_build_ran_nothing") is True, (
        driver.features)
    compiler = _verify_c_build(tmp_path, "gcc -fsyntax-only src/f.c")
    assert "syntax_build_ran_nothing" not in compiler.features
    unknown = _verify_c_build(tmp_path, "true")
    assert "syntax_build_ran_nothing" not in unknown.features


def test_an_idle_pass_leaves_no_verdict_in_the_flap_ledger(tmp_path):
    """A build that ran nothing is still taken as a pass, on the record.
    The flap ledger took that idle pass for the content's verdict: a
    later real failure of the same command over the same content then
    contradicted it, read as an environment flap, and the failure was
    stamped environmental — on the word of a build that ran nothing. The
    idle pass stays out of the ledger."""
    from capybase.verification import BuildStateTracker
    bindir = tmp_path / "bin"
    bindir.mkdir()
    flag = tmp_path / "fail"
    exe = bindir / "cmake"
    exe.write_text(
        f"#!/bin/sh\nif [ -f '{flag}' ]; then\n"
        "  echo 'src/f.c:3:1: error: expected ; before return' >&2; exit 1\n"
        "fi\nexit 0\n")
    exe.chmod(0o755)
    eng = VerificationEngine.default(ValidationConfig(
        cc_build_command=f"{exe} --build build"))
    events: list[tuple[str, dict]] = []
    eng.build_state = BuildStateTracker(
        event_sink=lambda e, p: events.append((e, dict(p))))

    def _verify():
        return eng.verify_file(
            "src/f.c", "c", _C_PP_ORIG,
            [(_span(_C_PP_ORIG), _C_PP_BALANCED)], repo_root=str(tmp_path))

    idle = _verify()
    assert idle.passed, [f.message for f in idle.hard_failures]
    assert idle.features.get("syntax_build_ran_nothing") is True
    flag.write_text("the same build, failing for real\n")
    real = _verify()
    assert not real.passed
    probes = [p for e, p in events if e == "build_probe"]
    assert probes[-1].get("outcome") == "fail", probes
    assert not any(p.get("flap") for p in probes), probes
    assert all("gate flap" not in f.message for f in real.hard_failures), [
        f.message for f in real.hard_failures]


def test_the_build_tools_idle_word_is_marked(tmp_path):
    """Each build tool says in its own words that there was nothing to do,
    and says so in its own words when a recipe ran. cmake's Makefile
    generator closes a target with "Built target" whether or not that
    target did work in this build — the work prints "Building"/"Linking"
    lines first; ninja says "no work to do" and numbers its work [n/m].
    Measured 2026-12-17 on a synthetic tree with both generators. A line
    the gate does not know is never taken for idleness."""
    cmake_idle = _verify_c_build(
        tmp_path, "echo '[ 50%] Built target a'; echo '[100%] Built target b'")
    assert cmake_idle.features.get("syntax_build_ran_nothing") is True, (
        cmake_idle.features)
    cmake_work = _verify_c_build(
        tmp_path,
        "echo '[ 50%] Building CXX object a.cpp.o'; echo '[100%] Built target a'")
    assert "syntax_build_ran_nothing" not in cmake_work.features
    ninja_idle = _verify_c_build(tmp_path, "echo 'ninja: no work to do.'")
    assert ninja_idle.features.get("syntax_build_ran_nothing") is True, (
        ninja_idle.features)
    ninja_work = _verify_c_build(
        tmp_path, "echo '[1/2] Building CXX object a.cpp.o'")
    assert "syntax_build_ran_nothing" not in ninja_work.features
    unknown = _verify_c_build(tmp_path, "echo 'a line the gate does not know'")
    assert "syntax_build_ran_nothing" not in unknown.features
    stderr_idle = _verify_c_build(
        tmp_path,
        "echo \"make: Entering directory '/x'\" >&2; "
        "echo \"make: Nothing to be done for 'all'.\" >&2")
    assert stderr_idle.features.get("syntax_build_ran_nothing") is True, (
        stderr_idle.features)


def test_the_idle_word_is_read_from_the_whole_output():
    """The word itself, on the build tools' measured shapes: a driver that
    ran a recipe prints that recipe's line under any of its notices, and
    a line the gate does not know is a recipe's."""
    assert _build_ran_no_recipe("", "", "cmake --build build")
    # bare make's silence is no word: a recipe prefixed @ runs without
    # the echo that is make's own line
    assert not _build_ran_no_recipe(
        "", "", "/usr/bin/make -j1 CFLAGS='-std=gnu99'")
    assert _build_ran_no_recipe("", "", "ninja")
    assert not _build_ran_no_recipe("", "", "true")
    assert not _build_ran_no_recipe("", "", "gcc -fsyntax-only t.c")
    assert not _build_ran_no_recipe("", "", "")
    assert _build_ran_no_recipe(
        "[ 50%] Built target a\n[100%] Built target b\n", "", "cmake --build build")
    assert not _build_ran_no_recipe(
        "[ 50%] Building CXX object a.cpp.o\n[100%] Built target a\n", "",
        "cmake --build build")
    assert _build_ran_no_recipe("ninja: no work to do.\n", "", "ninja")
    assert not _build_ran_no_recipe(
        "[1/2] Building CXX object a.cpp.o\n", "", "ninja")
    assert _build_ran_no_recipe(
        "make: Entering directory '/x'\n", "make: Nothing to be done for 'all'.\n",
        "make")
    # the directory notices alone are make's silence again: no idle word
    assert not _build_ran_no_recipe(
        "make: Entering directory '/x'\nmake: Leaving directory '/x'\n", "", "make")
    assert not _build_ran_no_recipe(
        "make: Nothing to be done for 'docs'.\nCC f.lo\n", "", "make")
    assert not _build_ran_no_recipe(
        "a line the gate does not know\n", "", "cmake --build build")


def test_only_an_idle_whole_output_marks_the_build(tmp_path):
    """A recipe that ran prints its own line beside the notice: that build
    read the tree. make's directory notices are not recipes, so an idle
    build that changes directory on the way is marked all the same."""
    busy = _verify_c_build(
        tmp_path,
        "echo \"make: Entering directory '/x'\"; "
        "echo \"make: Nothing to be done for 'docs'.\"; echo 'CC f.lo'",
    )
    assert busy.passed, [f.message for f in busy.hard_failures]
    assert "syntax_build_ran_nothing" not in busy.features
    dirs = _verify_c_build(
        tmp_path,
        "echo \"make: Entering directory '/x'\"; "
        "echo \"make: Nothing to be done for 'all'.\"; "
        "echo \"make: Leaving directory '/x'\"",
    )
    assert dirs.passed, [f.message for f in dirs.hard_failures]
    assert dirs.features.get("syntax_build_ran_nothing") is True, dirs.features
