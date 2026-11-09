"""Round 42 (REVIEW-REPORT-30) pins — Extensions II and III
(RR42-29..45). Each pin was driven red against the pre-fix code before
its fix landed.
"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parent.parent

_needs_rustfmt = pytest.mark.skipif(shutil.which("rustfmt") is None,
                                    reason="rustfmt not available")


# ---------------------------------------------------------------------------
# RR42-29 — the rust parse floor never crashes on surrogate text
# ---------------------------------------------------------------------------

@_needs_rustfmt
def test_rr42_29_surrogate_text_returns_did_not_run_or_a_verdict(tmp_path):
    # The coordinator's probe: valid Rust carrying a lone surrogate (the
    # house's decode of a non-UTF-8 byte, RR17-46) raised
    # UnicodeEncodeError out of the helper whose contract is
    # "(None, why) when rustfmt did not run".
    from capybase.verification import _rust_parse_floor
    ok, why = _rust_parse_floor('fn main() { let s = "x\udcff"; }\n',
                                str(tmp_path), "src/a.rs")
    # undecidable input: the floor cannot read the bytes, so it neither
    # certifies nor refutes their syntax
    assert ok is None and "non-UTF-8" in why, (ok, why)


@_needs_rustfmt
def test_rr42_29_control_clean_and_garbage_rust(tmp_path):
    from capybase.verification import _rust_parse_floor
    assert _rust_parse_floor("fn main() {}\n", str(tmp_path), "a.rs") == (
        True, "")
    ok, why = _rust_parse_floor("fn main( {\n", str(tmp_path), "a.rs")
    assert ok is False and why


# ---------------------------------------------------------------------------
# RR42-30 — the dependency slicer never cites code inside conflict markers
# ---------------------------------------------------------------------------

_CONFLICTED_MOD = (
    "fn keep_me() -> u32 {\n    1\n}\n"
    "<<<<<<< HEAD\n"
    "fn current_side() {}\n"
    "||||||| base\n"
    "fn exec_scan() {\n    scan();\n}\n"
    "=======\n"
    "fn replayed_side() {}\n"
    ">>>>>>> topic\n"
)


def test_rr42_30_an_interior_defined_name_is_not_a_definition(tmp_path):
    # The coordinator's probe: a base-section `fn exec_scan` inside the
    # markers was returned by find_symbol_definitions — its text began at
    # `=======` (tikv-0015's advisory corruption, one scanner over).
    from capybase.adapters.structural import find_symbol_definitions
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "mod.rs").write_text(_CONFLICTED_MOD)
    got = find_symbol_definitions(
        ["exec_scan"], [str(tmp_path / "src" / "**" / "*.rs")], "rust",
        items_only=True)
    assert got == [], [s.text[:40] for s in got]


def test_rr42_30_control_definitions_outside_the_markers_still_found(tmp_path):
    from capybase.adapters.structural import find_symbol_definitions
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "mod.rs").write_text(_CONFLICTED_MOD)
    (tmp_path / "src" / "clean.rs").write_text("fn helper() -> i32 {\n    2\n}\n")
    pat = [str(tmp_path / "src" / "**" / "*.rs")]
    got = find_symbol_definitions(["keep_me", "helper"], pat, "rust",
                                  items_only=True)
    assert {s.reason for s in got} == {"keep_me", "helper"}
    keep = next(s for s in got if s.reason == "keep_me")
    assert "<<<<<<<" not in keep.text and "=======" not in keep.text


# ---------------------------------------------------------------------------
# RR42-32 — the catalog's build_markers is hermetic (the fixture tier)
# ---------------------------------------------------------------------------

_needs_git = pytest.mark.skipif(shutil.which("git") is None,
                                reason="git not available")
_B = "fn f() {\n    base();\n}\n"
_C = "fn f() {\n    cur();\n}\n"
_R = "fn f() {\n    rep();\n}\n"


@_needs_git
def test_rr42_32_catalog_markers_identical_under_a_diff3_global(
        tmp_path, monkeypatch):
    # The coordinator's drive: a host with merge.conflictStyle = diff3
    # emitted ||||||| base sections into the fixture bytes.
    sys.path.insert(0, str(_ROOT / "tests"))
    import rust_conflict_catalog as rcc
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    plain = rcc.build_markers(_B, _C, _R)
    cfg = tmp_path / "gitconfig"
    cfg.write_text("[merge]\n\tconflictStyle = diff3\n")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(cfg))
    styled = rcc.build_markers(_B, _C, _R)
    assert "|||||||" not in styled
    assert styled == plain


def test_rr42_32_an_infra_failure_is_named_never_empty(monkeypatch):
    sys.path.insert(0, str(_ROOT / "tests"))
    import rust_conflict_catalog as rcc
    import subprocess as sp
    monkeypatch.setattr(
        rcc, "_git",
        lambda repo, *a, **k: sp.CompletedProcess(a, 255, "", "fatal: x"))
    with pytest.raises(RuntimeError, match="merge-file failed"):
        rcc.build_markers(_B, _C, _R)
