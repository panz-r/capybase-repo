"""Tests for the Rust compile floor (rustc --emit=metadata) in Phase B.

These exercise ``_compile_rust``, ``_infer_rust_edition``, and the
``verify_file`` Rust syntax branch. The rustc-backed tests skip when rustc
is absent (CI without a toolchain); the edition-inference and wiring tests
run unconditionally.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from capybase.verification import (
    ValidationConfig,
    VerificationEngine,
    _compile_rust,
    _infer_rust_edition,
)


RUSTC = shutil.which("rustc")
skip_no_rustc = pytest.mark.skipif(RUSTC is None, reason="rustc not installed")
CARGO = shutil.which("cargo")
skip_no_cargo = pytest.mark.skipif(CARGO is None, reason="cargo not installed")


# ---------------------------------------------------------------------------
# _compile_rust (real rustc)
# ---------------------------------------------------------------------------


@skip_no_rustc
def test_compile_rust_clean_source():
    ok, msg = _compile_rust("pub fn x() -> u32 { 1 }\n", edition="2021")
    assert ok is True
    assert msg == "rustc ok"


@skip_no_rustc
def test_compile_rust_detects_syntax_error():
    # Missing comma in a macro call + a syntax error.
    src = 'pub fn bad() { println!("{}" 1) }\n'
    ok, msg = _compile_rust(src, edition="2021")
    assert ok is False
    # The returned message is the actionable error line, not the "aborting"
    # summary.
    assert msg.startswith("error")


@skip_no_rustc
def test_compile_rust_detects_missing_field():
    # A struct initializer missing a field — a semantic error rustc catches.
    src = (
        "pub struct C { pub a: u32, pub b: u32 }\n"
        "pub fn make() -> C { C { a: 1 } }\n"
    )
    ok, msg = _compile_rust(src, edition="2021")
    assert ok is False
    # RR47-26: the informative leg ALONE (the old `or "error" in msg`
    # leg was trivially true — every rustc diagnostic begins with it)
    assert "missing field" in msg, msg[:200]


@skip_no_rustc
def test_compile_rust_edition_2015_accepted():
    ok, _ = _compile_rust("pub fn x() -> u32 { 1 }\n", edition="2015")
    assert ok is True


@skip_no_rustc
def test_compile_rust_edition_2024_accepted():
    # Edition 2024 stabilized in Rust 1.85 (Feb 2025); the default for new
    # crates. rustc 1.85+ accepts --edition 2024.
    ok, _ = _compile_rust("pub fn x() -> u32 { 1 }\n", edition="2024")
    assert ok is True


@skip_no_rustc
def test_compile_rust_edition_2024_rejects_bogus():
    # An edition rustc doesn't recognize must surface as a failure (caught),
    # not silently pass. 2099 is not a valid edition.
    ok, msg = _compile_rust("pub fn x() -> u32 { 1 }\n", edition="2099")
    assert ok is False
    # RR47-26: the informative leg alone (the "error" leg subsumed it)
    assert "edition" in msg.lower(), msg[:200]


@skip_no_rustc
def test_compile_rust_missing_binary_raises_file_not_found():
    # A non-existent rustc path raises FileNotFoundError (the caller gates on
    # _resolve first, so this never reaches a false syntax failure in practice).
    with pytest.raises(FileNotFoundError):
        _compile_rust("pub fn x() {}\n", rustc_path="definitely-not-rustc-xyz")


# ---------------------------------------------------------------------------
# _infer_rust_edition (no toolchain needed)
# ---------------------------------------------------------------------------


def test_infer_edition_default_when_no_cargo(tmp_path):
    # No Cargo.toml anywhere → modern default.
    assert _infer_rust_edition(str(tmp_path), str(tmp_path / "src" / "x.rs")) == "2021"


def test_infer_edition_from_cargo_toml(tmp_path):
    (tmp_path / "Cargo.toml").write_text(
        '[package]\nname = "x"\nversion = "0.1.0"\nedition = "2018"\n'
    )
    src_dir = tmp_path / "src"
    src_dir.mkdir()
    assert _infer_rust_edition(str(tmp_path), str(src_dir / "lib.rs")) == "2018"


def test_infer_edition_2024_from_cargo_toml(tmp_path):
    # Edition 2024 (the default for cargo new since Rust 1.85) is recognized.
    (tmp_path / "Cargo.toml").write_text(
        '[package]\nname = "x"\nversion = "0.1.0"\nedition = "2024"\n'
    )
    assert _infer_rust_edition(str(tmp_path), str(tmp_path / "src" / "lib.rs")) == "2024"


def test_rust_editions_constant_includes_2024():
    from capybase.verification import _RUST_EDITIONS

    assert "2024" in _RUST_EDITIONS
    assert "2021" in _RUST_EDITIONS


def test_infer_edition_walks_up_to_nearest_manifest(tmp_path):
    # Cargo.toml at repo root, source in a nested dir.
    (tmp_path / "Cargo.toml").write_text('edition = "2015"\n')
    nested = tmp_path / "src" / "net"
    nested.mkdir(parents=True)
    assert _infer_rust_edition(str(tmp_path), str(nested / "conn.rs")) == "2015"


def test_infer_edition_ignores_commented_edition_line(tmp_path):
    (tmp_path / "Cargo.toml").write_text(
        '[package]\n# edition = "2015"\nedition = "2021"\n'
    )
    assert _infer_rust_edition(str(tmp_path), str(tmp_path / "x.rs")) == "2021"


def test_infer_edition_handles_single_quotes(tmp_path):
    (tmp_path / "Cargo.toml").write_text("edition = '2018'\n")
    assert _infer_rust_edition(str(tmp_path), str(tmp_path / "x.rs")) == "2018"


def test_infer_edition_unknown_value_falls_back(tmp_path):
    # A bogus edition value falls back to the default rather than passing a
    # bad flag to rustc.
    (tmp_path / "Cargo.toml").write_text('edition = "2099"\n')
    assert _infer_rust_edition(str(tmp_path), str(tmp_path / "x.rs")) == "2021"


def test_infer_edition_does_not_escape_repo_root(tmp_path):
    # A manifest outside the repo_root chain is not consulted.
    (tmp_path / "Cargo.toml").write_text('edition = "2015"\n')
    # path inside tmp but repo_root a subdir without a manifest
    nested = tmp_path / "inner"
    nested.mkdir()
    (tmp_path / "src").mkdir()
    assert _infer_rust_edition(str(nested), str(tmp_path / "src" / "x.rs")) == "2021"


def test_infer_edition_relative_path_anchored_at_root(tmp_path, monkeypatch):
    # s27-44: the live harness runs with cwd = the workspace, not the
    # worktree. A repo-relative unit path resolved against the CWD silently
    # missed the crate's manifest (always defaulted 2021); it must anchor at
    # repo_root.
    (tmp_path / "Cargo.toml").write_text('edition = "2015"\n')
    (tmp_path / "src").mkdir()
    monkeypatch.chdir(tmp_path.parent)
    assert _infer_rust_edition(str(tmp_path), "src/lib.rs") == "2015"


# ---------------------------------------------------------------------------
# verify_file Rust syntax branch
# ---------------------------------------------------------------------------


# A small, self-contained Rust conflict for the wiring tests. The block sits
# inside a valid impl so a correct merge compiles.
_RUST_CONFLICT = (
    "pub struct Cfg {\n"
    '    pub name: String,\n'
    "}\n"
    "\n"
    "impl Cfg {\n"
    "    pub fn greet(&self) -> String {\n"
    "<<<<<<< H\n"
    '        format!("hi {}", self.name)\n'
    "=======\n"
    '        format!("howdy {}", self.name)\n'
    ">>>>>>> b\n"
    "    }\n"
    "}\n"
)
# A correct merge that combines both greetings (differs from each side).
_RUST_CORRECT = '        format!("hi and howdy {}", self.name)'
# A broken merge with an unclosed delimiter.
_RUST_BROKEN = '        format!("hi {}", self.name'


def _span_of_markers(original: str) -> tuple[int, int]:
    """Return the (start, end) marker span of the only conflict block."""
    lines = original.split("\n")
    start = next(i for i, l in enumerate(lines) if l.startswith("<<<<<<<"))
    end = next(i for i, l in enumerate(lines) if l.startswith(">>>>>>>"))
    return (start, end)


@skip_no_rustc
def test_verify_file_rust_accepts_compiling_merge(tmp_path):
    span = _span_of_markers(_RUST_CONFLICT)
    eng = VerificationEngine.default(ValidationConfig())
    res = eng.verify_file(
        "src/cfg.rs", "rust", _RUST_CONFLICT, [(span, _RUST_CORRECT)],
        repo_root=str(tmp_path),
    )
    assert res.passed, [f.message for f in res.hard_failures]
    assert res.features["syntax_checked"] is True
    assert res.features["syntax_passed"] is True


@skip_no_rustc
def test_verify_file_rust_rejects_noncompiling_merge(tmp_path):
    span = _span_of_markers(_RUST_CONFLICT)
    eng = VerificationEngine.default(ValidationConfig())
    res = eng.verify_file(
        "src/cfg.rs", "rust", _RUST_CONFLICT, [(span, _RUST_BROKEN)],
        repo_root=str(tmp_path),
    )
    assert not res.passed
    syntax_fails = [f for f in res.hard_failures if f.validator == "syntax"]
    assert len(syntax_fails) == 1
    assert syntax_fails[0].message.startswith("error")


@skip_no_rustc
def test_verify_file_rust_suppresses_crate_path_errors_standalone(tmp_path):
    """A correct Rust merge that uses ``crate::`` paths passes whole-file
    validation even under standalone rustc (no Cargo.toml context), because
    E0432/E0433 (unresolved crate paths) are undecidable standalone and are
    suppressed per ``rust_suppress_codes``. Without this suppression, correct
    merges cycle: rustc false-positives on ``use crate::...``, the candidate is
    rejected + repaired identically, and it converges. Surfaced by the
    gemma-4-e4b Rust run (6 E0433 escalation cases at sim 0.89-1.0)."""
    # A conflict whose correct merge references crate:: paths (unresolvable
    # standalone → E0433). Standalone rustc fails; the suppression must drop it.
    conflict = (
        "use crate::config::Setting;\n"
        "\n"
        "pub fn label(s: &Setting) -> String {\n"
        "<<<<<<< H\n"
        '    format!("[{}]", s.name)\n'
        "=======\n"
        '    format!("({})", s.name)\n'
        ">>>>>>> b\n"
        "}\n"
    )
    span = _span_of_markers(conflict)
    correct = '    format!("[{}] {}", s.name, s.name)'
    cfg = ValidationConfig(rust_suppress_codes=["E0432", "E0433"])
    eng = VerificationEngine.default(cfg)
    res = eng.verify_file(
        "src/cfg.rs", "rust", conflict, [(span, correct)],
        repo_root=str(tmp_path),  # no Cargo.toml → standalone rustc path
    )
    # The crate-path E0433 is suppressed → the merge passes.
    assert res.passed, (
        f"crate-path error should be suppressed standalone; got: "
        f"{[f.message for f in res.hard_failures]}")
    assert res.features["syntax_checked"] is True


@skip_no_rustc
def test_verify_file_rust_does_not_suppress_real_syntax_errors(tmp_path):
    """A genuine syntax error (unclosed delimiter) is NOT suppressed even with
    rust_suppress_codes set — only crate-path resolution errors are."""
    span = _span_of_markers(_RUST_CONFLICT)
    cfg = ValidationConfig(rust_suppress_codes=["E0432", "E0433"])
    eng = VerificationEngine.default(cfg)
    res = eng.verify_file(
        "src/cfg.rs", "rust", _RUST_CONFLICT, [(span, _RUST_BROKEN)],
        repo_root=str(tmp_path),
    )
    assert not res.passed  # the broken merge (unclosed delim) still fails


@skip_no_rustc
def test_verify_file_rust_respects_edition_override(tmp_path):
    # An explicit edition override is honored. config.rust_edition set to 2021
    # with a source valid in 2021.
    span = _span_of_markers(_RUST_CONFLICT)
    cfg = ValidationConfig(rust_edition="2021")
    eng = VerificationEngine.default(cfg)
    res = eng.verify_file(
        "src/cfg.rs", "rust", _RUST_CONFLICT, [(span, _RUST_CORRECT)],
        repo_root=str(tmp_path),
    )
    assert res.features["syntax_checked"] is True
    assert res.passed


@skip_no_rustc
def test_verify_file_rust_inference_uses_cargo_toml(tmp_path):
    # When no explicit edition is set, inference reads Cargo.toml.
    (tmp_path / "Cargo.toml").write_text('edition = "2021"\n')
    span = _span_of_markers(_RUST_CONFLICT)
    eng = VerificationEngine.default(ValidationConfig())
    res = eng.verify_file(
        "src/cfg.rs", "rust", _RUST_CONFLICT, [(span, _RUST_CORRECT)],
        repo_root=str(tmp_path),
    )
    assert res.passed


def test_verify_file_rust_missing_rustc_is_not_checked(monkeypatch, tmp_path):
    # When rustc is absent, syntax is reported as not-checked and never fails.
    import capybase.adapters.lsp as lsp_mod

    monkeypatch.setattr(lsp_mod, "_resolve", lambda cmd: None)
    span = _span_of_markers(_RUST_CONFLICT)
    eng = VerificationEngine.default(ValidationConfig())
    res = eng.verify_file(
        "src/cfg.rs", "rust", _RUST_CONFLICT, [(span, _RUST_BROKEN)],
        repo_root=str(tmp_path),
    )
    assert res.features["syntax_checked"] is False
    # No syntax failure is added (the broken code wasn't checked).
    assert not any(f.validator == "syntax" for f in res.hard_failures)


@skip_no_rustc
def test_verify_file_rust_disabled_when_require_syntax_off(tmp_path):
    # With require_syntax_if_supported off, a broken merge is checked but the
    # failure is NOT a hard error (it's recorded in features only).
    span = _span_of_markers(_RUST_CONFLICT)
    cfg = ValidationConfig(require_syntax_if_supported=False)
    eng = VerificationEngine.default(cfg)
    res = eng.verify_file(
        "src/cfg.rs", "rust", _RUST_CONFLICT, [(span, _RUST_BROKEN)],
        repo_root=str(tmp_path),
    )
    assert res.features["syntax_checked"] is True
    assert res.features["syntax_passed"] is False
    assert not any(f.validator == "syntax" for f in res.hard_failures)


# ---------------------------------------------------------------------------
# Unchecked-baseline abstention (tokio-0110, sprint-17 WS1b)
# ---------------------------------------------------------------------------

class _SeqRunner:
    """Fake RustAnalyzerRunner returning a scripted sequence of Diagnostics.

    The baseline check runs first, the candidate check second — the live
    ordering inside _run_cargo_syntax_check."""

    def __init__(self, results):
        self._results = list(results)
        self.calls = []

    def check(self, source, *, path, repo_root):
        self.calls.append(source)
        return self._results.pop(0)


def _diags(checked, messages=()):
    from capybase.adapters.lsp import Diagnostic, Diagnostics
    return Diagnostics(
        checked=checked, tool="cargo",
        diagnostics=[Diagnostic(severity="error", message=m, line=1, column=1,
                                code="E0599", source="cargo") for m in messages])


def _syntax_engine():
    return VerificationEngine.default(ValidationConfig())


def test_unchecked_baseline_abstains_never_fails():
    # tokio-0110: the baseline's cold compile blew the subprocess timeout —
    # Diagnostics(checked=False) with an EMPTY error list. Deltaing against
    # it counted the candidate's (pre-existing) errors as "new" and rejected
    # a sim-0.999 merge whose oracle carries the same errors. Undecidable
    # delta must abstain.
    import capybase.adapters.lsp as lsp_mod
    eng = _syntax_engine()
    fake = _SeqRunner([
        _diags(False),                      # baseline: timed out, unchecked
        _diags(True, ["no method named `remove` found"]),
    ])
    from unittest.mock import patch
    with patch.object(lsp_mod, "RustAnalyzerRunner", return_value=fake):
        hard = []
        features: dict = {}
        ran, _repaired = eng._run_cargo_syntax_check(
            "f.rs", "<<<<<<<\na\n=======\nb\n>>>>>>>\n", "fn a() {}\n",
            "/tmp/r", hard, features)
    assert ran is False                      # abstained — cargo "didn't run"
    assert features["syntax_checked"] is False
    # s27-71 (B5): abstain records the UNKNOWN contract (no oracle ran —
    # acceptance degrades, never silently improves), not a stamped pass.
    assert "syntax_passed" not in features
    assert features["syntax_outcome"] == "unknown"
    assert hard == []                        # no failure recorded


def test_checked_baseline_still_fails_new_errors():
    # The true-positive path is unchanged: a checked baseline with no such
    # error + a candidate introducing it remains a hard failure.
    from unittest.mock import patch
    import capybase.adapters.lsp as lsp_mod
    eng = _syntax_engine()
    fake = _SeqRunner([
        _diags(True),                        # baseline clean
        _diags(True, ["no method named `remove` found"]),
    ])
    with patch.object(lsp_mod, "RustAnalyzerRunner", return_value=fake):
        hard = []
        features: dict = {}
        eng._run_cargo_syntax_check(
            "f.rs", "<<<<<<<\na\n=======\nb\n>>>>>>>\n", "fn a() {}\n",
            "/tmp/r", hard, features)
    assert features["syntax_checked"] is True
    assert features["syntax_passed"] is False
    assert hard and "remove" in hard[0].message


def test_preexisting_errors_in_baseline_are_not_new():
    # The delta still cancels errors the baseline already had (the
    # no-worse-than-before contract).
    from unittest.mock import patch
    import capybase.adapters.lsp as lsp_mod
    eng = _syntax_engine()
    fake = _SeqRunner([
        _diags(True, ["no method named `remove` found"]),
        _diags(True, ["no method named `remove` found"]),
    ])
    with patch.object(lsp_mod, "RustAnalyzerRunner", return_value=fake):
        hard = []
        features: dict = {}
        eng._run_cargo_syntax_check(
            "f.rs", "<<<<<<<\na\n=======\nb\n>>>>>>>\n", "fn a() {}\n",
            "/tmp/r", hard, features)
    assert features["syntax_checked"] is True
    assert features["syntax_passed"] is True
    assert hard == []


def test_lsp_import_failure_returns_the_pair_contract(monkeypatch):
    # The arm exists for the case the lsp adapter cannot import at all;
    # it kept the pre-pair return shape and gave back the scalar False,
    # so the caller's `used_cargo, cargo_repaired = ...` unpack raised
    # TypeError and the whole file gate aborted instead of falling back
    # to standalone rustc — the fallback this arm is the door to.
    import sys
    import capybase.adapters as adapters_pkg
    monkeypatch.setitem(sys.modules, "capybase.adapters.lsp", None)
    monkeypatch.delattr(adapters_pkg, "lsp", raising=False)
    eng = _syntax_engine()
    hard = []
    features: dict = {}
    ran, repaired = eng._run_cargo_syntax_check(
        "f.rs", "<<<<<<<\na\n=======\nb\n>>>>>>>\n", "fn a() {}\n",
        "/tmp/r", hard, features)
    assert ran is False and repaired is None


# ---------------------------------------------------------------------------
# S30-115: the use rung's FIRE-SITE — _run_cargo_syntax_check composes
# _try_cross_file_use (its first caller ever; the C arm's ladder seat is
# is_c_family-only). The cargo gate is the verifier: adoption ONLY on a
# clean re-run delta; a still-dirty or undecidable re-gate adopts nothing
# and the original errors stand.
# ---------------------------------------------------------------------------

def _fire_repo(tmp_path):
    """A committed polars-layout crate with a caller module: the
    definition chain (lib.rs -> datatypes/mod.rs -> dtype.rs) the
    resolver verifies against. The lookup greps git — committed."""
    repo = tmp_path / "ws"
    crate = repo / "polars-core"
    (crate / "src" / "datatypes").mkdir(parents=True)
    (crate / "Cargo.toml").write_text(
        '[package]\nname = "polars-core"\nversion = "0.1.0"\n')
    (crate / "src" / "lib.rs").write_text(
        "pub mod caller;\npub mod datatypes;\n")
    (crate / "src" / "datatypes" / "mod.rs").write_text(
        "pub mod dtype;\n")
    (crate / "src" / "datatypes" / "dtype.rs").write_text(
        "pub enum UInt64 { X }\n")
    (crate / "src" / "caller.rs").write_text("pub fn go() {}\n")
    import subprocess
    for a in (["init", "-q", "-b", "main"], ["add", "-A"],
              ["-c", "user.email=t@t", "-c", "user.name=t",
               "commit", "-qm", "c"]):
        subprocess.run(["git", "-C", str(repo), *a],
                       capture_output=True, check=True)
    return repo


# S30-115b: the PROBED live rendering (rustc 1.92 backticks) — the
# scripted straight-quote era forms are pinned at the rung level in
# test_member_lookup_s30.py; both are accepted.
_MISSING = "cannot find type `UInt64` in this scope"


def test_use_rung_fire_site_adopts_on_clean_recheck(tmp_path):
    """The full composition: the delta's new not-found error drives the
    rung; the resolver's use line is inserted; the CLEAN re-gate adopts
    (features + no hard failure + the repaired text rides out)."""
    from unittest.mock import patch
    import capybase.adapters.lsp as lsp_mod
    repo = _fire_repo(tmp_path)
    eng = _syntax_engine()
    fake = _SeqRunner([
        _diags(True),                    # baseline: clean
        _diags(True, [_MISSING]),        # after: the dropped use line
        _diags(True),                    # re-gate on the repaired text
    ])
    body = "pub fn go() -> Option<UInt64> { None }\n"
    with patch.object(lsp_mod, "RustAnalyzerRunner", return_value=fake):
        hard = []
        features: dict = {}
        ran, repaired = eng._run_cargo_syntax_check(
            "polars-core/src/caller.rs", "<<<<<<<\n", body,
            str(repo), hard, features)
    assert ran is True
    assert repaired is not None
    assert "use crate::datatypes::dtype::UInt64;" in repaired
    assert features["syntax_passed"] is True
    assert features["syntax_new_error_count"] == 0
    assert features["cross_file_use_added"] is True
    assert features["coherence_repair_applied"] is True
    assert hard == []                    # the failure never lands


def test_use_rung_fire_site_declines_when_recheck_still_dirty(tmp_path):
    """A repair that still fails is NOT adopted (the C-ladder
    discipline): the original error stands as the hard failure."""
    from unittest.mock import patch
    import capybase.adapters.lsp as lsp_mod
    repo = _fire_repo(tmp_path)
    eng = _syntax_engine()
    fake = _SeqRunner([
        _diags(True),                    # baseline: clean
        _diags(True, [_MISSING]),        # after
        _diags(True, [_MISSING]),        # re-gate: STILL dirty
    ])
    body = "pub fn go() -> Option<UInt64> { None }\n"
    with patch.object(lsp_mod, "RustAnalyzerRunner", return_value=fake):
        hard = []
        features: dict = {}
        ran, repaired = eng._run_cargo_syntax_check(
            "polars-core/src/caller.rs", "<<<<<<<\n", body,
            str(repo), hard, features)
    assert (ran, repaired) == (True, None)
    assert features["syntax_passed"] is False
    assert "cross_file_use_added" not in features
    assert hard and "UInt64" in hard[0].message


def test_use_rung_fire_site_never_adopts_on_unchecked_recheck(tmp_path):
    """An undecidable re-gate (timeout/absent) adopts nothing — UNKNOWN
    is not pass, and never the basis for a repair adoption."""
    from unittest.mock import patch
    import capybase.adapters.lsp as lsp_mod
    repo = _fire_repo(tmp_path)
    eng = _syntax_engine()
    fake = _SeqRunner([
        _diags(True),                    # baseline: clean
        _diags(True, [_MISSING]),        # after
        _diags(False),                   # re-gate: unchecked
    ])
    body = "pub fn go() -> Option<UInt64> { None }\n"
    with patch.object(lsp_mod, "RustAnalyzerRunner", return_value=fake):
        hard = []
        features: dict = {}
        ran, repaired = eng._run_cargo_syntax_check(
            "polars-core/src/caller.rs", "<<<<<<<\n", body,
            str(repo), hard, features)
    assert (ran, repaired) == (True, None)
    assert features["syntax_passed"] is False
    assert hard                          # the original error stands


def test_use_rung_fire_site_ignores_non_not_found_errors(tmp_path):
    """Only not-found-shaped delta strings may drive the rung — a
    method error (or any other new error) never fires it. The REAL
    repo is deliberate: if the filter wrongly admitted the message,
    the rung WOULD fire here (the repo makes it producible) and the
    third runner call would exhaust the script — failing loudly."""
    from unittest.mock import patch
    import capybase.adapters.lsp as lsp_mod
    repo = _fire_repo(tmp_path)
    eng = _syntax_engine()
    fake = _SeqRunner([
        _diags(True),
        _diags(True, ["no method named `remove` found"]),
    ])
    with patch.object(lsp_mod, "RustAnalyzerRunner", return_value=fake):
        hard = []
        features: dict = {}
        ran, repaired = eng._run_cargo_syntax_check(
            "polars-core/src/caller.rs",
            "<<<<<<<\na\n=======\nb\n>>>>>>>\n", "fn a() {}\n",
            str(repo), hard, features)
    assert (ran, repaired) == (True, None)
    assert features["syntax_passed"] is False
    assert "cross_file_use_added" not in features


def test_verify_file_propagates_use_rung_repair(tmp_path):
    """The caller-level law (R1): the validated repair rides out as the
    file's resolved_text — the orchestrator writes what was actually
    checked. The resolution introduces a cross-module reference without
    its use line (both conflict sides are reference-free, so the
    blanked baseline is clean and the error is genuinely NEW)."""
    from unittest.mock import patch
    import capybase.adapters.lsp as lsp_mod
    from capybase.adapters.lsp import Diagnostic, Diagnostics

    repo = _fire_repo(tmp_path)

    class _TolerantRunner:
        """Deterministic by CONTENT: any checked source that references
        UInt64 without the resolved use line carries the not-found
        error; everything else is clean."""
        def check(self, source, *, path, repo_root):
            missing = ("UInt64" in source
                       and "use crate::datatypes::dtype::UInt64;"
                       not in source)
            return Diagnostics(
                checked=True, tool="cargo",
                diagnostics=(
                    [Diagnostic(severity="error", message=_MISSING,
                                line=1, column=1, code="E0412",
                                source="cargo")] if missing else []))

    original = (
        "pub fn go() {\n"
        "<<<<<<< HEAD\n"
        "    let _x = 1u32;\n"
        "=======\n"
        "    let _x = 2u32;\n"
        ">>>>>>> other\n"
        "}\n"
    )
    resolution = "    let _y: Option<UInt64> = None;\n"
    span = _span_of_markers(original)
    eng = VerificationEngine.default(ValidationConfig())
    with patch.object(lsp_mod, "RustAnalyzerRunner",
                      return_value=_TolerantRunner()), \
         patch.object(eng, "_run_lsp_diagnostics"), \
         patch.object(eng, "_run_clippy_check"), \
         patch.object(eng, "_run_shadow_tests"):
        res = eng.verify_file(
            "polars-core/src/caller.rs", "rust", original,
            [(span, resolution)], repo_root=str(repo),
        )
    assert res.passed, (
        f"the repaired merge should pass; got: "
        f"{[f.message for f in res.hard_failures]}")
    assert res.features["cross_file_use_added"] is True
    assert res.features["syntax_passed"] is True
    assert res.resolved_text is not None
    assert "use crate::datatypes::dtype::UInt64;" in res.resolved_text


@skip_no_cargo
def test_use_rung_real_cargo_adopts_correct_repair(tmp_path):
    """REAL-CARGO E2E (no fakes): the merge drops the enum's import;
    rustc's live backticked not-found error drives the rung; the
    resolver's use line lands; the real cargo re-gate goes clean; the
    repair is ADOPTED. This is the composition exactly as it runs in
    production — the S30-115b finding was that the scripted shapes
    never matched this live rendering."""
    repo = _fire_repo(tmp_path)
    eng = _syntax_engine()
    hard = []
    features: dict = {}
    ran, repaired = eng._run_cargo_syntax_check(
        "polars-core/src/caller.rs",
        "<<<<<<< HEAD\npub fn go() {}\n=======\n"
        "pub fn go() -> u64 { 1 }\n>>>>>>> other\n",
        "pub fn go() -> Option<UInt64> { None }\n",
        str(repo), hard, features)
    assert ran is True
    assert repaired is not None
    assert "use crate::datatypes::dtype::UInt64;" in repaired
    assert features["syntax_passed"] is True
    assert features["cross_file_use_added"] is True
    assert features["coherence_repair_applied"] is True
    assert hard == []


@skip_no_cargo
def test_use_rung_real_cargo_variant_repairs_enumerated(tmp_path):
    """REAL-CARGO E2E (S30-116): the variant-aware path — a BARE
    variant reference now derives the ENUM-QUALIFIED import (`use
    ...::DataType::UInt64;` — rust admits a variant import only
    through its enum); the real cargo re-gate goes clean and the
    repair is ADOPTED. Before S30-116 the kind-blind resolver
    emitted the bare form (E0432, never adopted — the S30-115b
    fail-closed pin; the fix turns that decline into a repair)."""
    repo = _fire_repo(tmp_path)
    # the enum with a tuple variant, not a bare enum
    (repo / "polars-core/src/datatypes/dtype.rs").write_text(
        "pub enum DataType {\n    UInt64(u64),\n}\n")
    import subprocess
    subprocess.run(["git", "-C", str(repo), "add", "-A"],
                   capture_output=True, check=True)
    subprocess.run(
        ["git", "-C", str(repo), "-c", "user.email=t@t",
         "-c", "user.name=t", "commit", "-qm", "variant"],
        capture_output=True, check=True)
    eng = _syntax_engine()
    hard = []
    features: dict = {}
    ran, repaired = eng._run_cargo_syntax_check(
        "polars-core/src/caller.rs",
        "<<<<<<< HEAD\npub fn go() {}\n=======\n"
        "pub fn go() -> u8 { 1 }\n>>>>>>> other\n",
        "pub fn go() { let _x = UInt64(1); }\n",
        str(repo), hard, features)
    assert ran is True
    assert repaired is not None            # the enum-qualified repair lands
    assert "use crate::datatypes::dtype::DataType::UInt64;" in repaired
    assert features["syntax_passed"] is True
    assert features["cross_file_use_added"] is True
    assert hard == []
