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


# ---------------------------------------------------------------------------
# RR42-36 — the journal mirror stores the prompt the model received
# ---------------------------------------------------------------------------

def test_rr42_36_the_mirror_calls_the_ladder_predicate():
    # The coordinator's drive: at recovery_retry_count 1 after a truncated
    # draw, the model path takes reduced context (fix 12's truncation
    # shortcut) while the journal mirror's stale `>= 2` copy rebuilt the
    # FULL prompt — sent 3,084 bytes vs journaled 15,344. One predicate,
    # two consumers: the AST of _resolve_unit_core_inner must show the
    # mirror's recovery_reduced_context axis CALLING _recovery_strategy_for.
    import ast
    import capybase.orchestrator as O
    tree = ast.parse(Path(O.__file__).read_text(encoding="utf-8"))
    axes = [kw.value for n in ast.walk(tree) if isinstance(n, ast.Call)
            for kw in n.keywords if kw.arg == "recovery_reduced_context"]
    assert axes, "the mirror's recovery axis must exist"
    for value in axes:
        called = {getattr(c.func, "id", getattr(c.func, "attr", None))
                  for c in ast.walk(value) if isinstance(c, ast.Call)}
        assert "_recovery_strategy_for" in called, ast.unparse(value)
    # behavioral: the predicate both consumers now share
    from types import SimpleNamespace as NS
    real = O._recovery_strategy_for
    assert real(1, NS(finish_reason="length", failure_kind="")) == \
        "reduced_context"
    assert real(1, NS(finish_reason="stop", failure_kind="truncated")) == \
        "reduced_context"
    assert real(1, NS(finish_reason="stop", failure_kind="")) == "reframe"
    assert real(2, None) == "reduced_context"


# ---------------------------------------------------------------------------
# RR42-37 — a measured merge-introduced compile error is never UNVERIFIED
# ---------------------------------------------------------------------------

def _load_harness(name):
    import importlib.util
    sys.path.insert(0, str(_ROOT / "scripts"))
    spec = importlib.util.spec_from_file_location(
        name, _ROOT / "scripts" / "live_eval_realworld.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def _sqlite_row(le, **over):
    r = le.CaseResult(id="c", language="c", dataset="sqlite-history")
    r.escalated = True
    r.marker_free = True
    r.compiles = False
    r.matches_oracle = 0.992
    r.oracle_builds = None
    r.reason = ""
    for k, v in over.items():
        setattr(r, k, v)
    return r


def test_rr42_37_a_merge_introduced_error_exits_the_environment_doors(
        monkeypatch):
    # The coordinator's drive (CAPYBASE_UNVERIFIED_RELABEL=1): escalated +
    # marker-free + sim 0.992 + oracle_builds None + a measured
    # merge-introduced compile error -> "UNVERIFIED" with an empty reason
    # (fix 13 refused the identity door; the unguarded S28-244 door
    # absorbed it) — never counted as a failure.
    le = _load_harness("le_rr42_37a")
    monkeypatch.setattr(le, "_UNVERIFIED_RELABEL", True)
    monkeypatch.setattr(le, "_SHIP_GATE_READ", False)
    r = _sqlite_row(le, region_divergence=0.0,
                    merge_introduced_errors=["wal.c|error: 'sC' undeclared"])
    v = le._verdict_chain(r)
    assert v not in ("UNVERIFIED", "GATE_UNAVAILABLE"), v
    assert v == "ESCALATE"


def test_rr42_37_control_the_s28_244_band_still_relabels(monkeypatch):
    le = _load_harness("le_rr42_37b")
    monkeypatch.setattr(le, "_UNVERIFIED_RELABEL", True)
    monkeypatch.setattr(le, "_SHIP_GATE_READ", False)
    # the near-match band (0.80-0.99) with nothing measured against it
    r = _sqlite_row(le, matches_oracle=0.85, merge_introduced_errors=[])
    assert le._verdict_chain(r) == "UNVERIFIED"
    # a legacy row (nothing measured) keeps the door
    r = _sqlite_row(le, matches_oracle=0.85)
    assert le._verdict_chain(r) == "UNVERIFIED"


# ---------------------------------------------------------------------------
# RR42-38 — the recovery bullet speaks the engine's own vocabulary
# ---------------------------------------------------------------------------

def test_rr42_38_the_recovery_bullet_names_the_real_failure():
    from capybase.resolution_engine import build_recovery_prompt
    from tests.test_near_miss_seeding import _ctx, _engine, _unit
    from types import SimpleNamespace as NS

    eng = _engine()
    def _bullet(prev):
        p = build_recovery_prompt(_unit(), _ctx(), prev_candidate=prev,
                                  failures=[])
        i = p.index("- (the previous attempt")
        return p[i:p.index(")", i) + 1]
    # an EMPTY draw is a transport/endpoint failure, not a truncation —
    # "you were truncated" invites a shorter answer instead of a retry
    b = _bullet(NS(failure_kind="empty"))
    assert "stopped before it was complete" not in b, b
    assert "finish_reason" not in b, b
    assert "empty" in b or "no usable" in b or "transport" in b, b
    # parse_failed never claims a self-report the engine never stamps
    b2 = _bullet(NS(failure_kind="parse_failed"))
    assert "self-reported" not in b2, b2
    # controls: the honest kinds keep their phrasings — a cut reply is
    # named as stopped before it was complete, with its finish reason
    for prev in (NS(failure_kind="truncated"), NS(finish_reason="length")):
        cut = _bullet(prev)
        assert "stopped before it was complete" in cut, cut
        assert "finish_reason" in cut and "length" in cut, cut
    # MOVED-LAW CARRY (the RR42 review): a kind-less candidate used to
    # read "self-reported it could not merge" — only a refusal is a
    # self-report; kind-less reads neutral, a refusal keeps the claim
    assert "self-reported" not in _bullet(NS(failure_kind=""))
    assert "could not merge" in _bullet(NS(failure_kind="model_refusal"))


# ---------------------------------------------------------------------------
# RR42-39 — region_divergence measures the region, with a bounded ratio
# ---------------------------------------------------------------------------

_MK = ("a\n<<<<<<< HEAD\ncur1\ncur2\n=======\nrep1\nrep2\n>>>>>>> T\nb\n")


def test_rr42_39_outside_divergence_refuses_identity_and_the_share_caps():
    # CALIBRATED (RR42-39): the numerator stays WHOLE-FILE — the identity
    # doors' claim ("the content matches the human resolution") is
    # whole-file, so one changed line outside the region refuses identity
    # (pre-fix the recorded share was 0.25); the share caps at 1.0 (the
    # reviewer's 30-outside-lines-on-a-6-line-region probe read 7.5).
    le = _load_harness("le_rr42_39")
    oracle = "x\ncur1\ncur2\nb\n"
    same_region = "y\ncur1\ncur2\nb\n"
    assert le._region_divergence(same_region, oracle, _MK) > 0.0
    assert le._region_divergence(same_region, oracle, _MK) <= 0.34
    noisy = "".join(f"noise{i}\n" for i in range(40)) + "cur1\ncur2\nb\n"
    d = le._region_divergence(noisy, oracle, _MK)
    assert d is not None and d == 1.0, d
    # a region change still reads; no complete region is None
    assert le._region_divergence("x\ncurX\ncur2\nb\n", oracle, _MK) > 0
    assert le._region_divergence(oracle, oracle, "no markers") is None
