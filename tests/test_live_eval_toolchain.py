"""Sprint-20 S20.2 — toolchain-era preflight probe (ESCALATE_TOOLCHAIN).

tokio-0109 class: historical code where BOTH pristine sides AND the
oracle fail the gate with identical compile errors under the eval's
newer toolchain. The preflight classifies such cases in one cached
probe triple instead of burning full majority-of-3 budgets, and must
NEVER fire on passable cases (strict: all three fail, real compile
errors, identical side signatures; python/crateless-rust/degraded-gate
skip entirely — standalone rustc on one file fails on `use crate::`
paths for era-independent reasons).
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest


def _load_module():
    spec = importlib.util.spec_from_file_location(
        "live_eval_realworld_toolchain",
        Path(__file__).resolve().parent.parent / "scripts" / "live_eval_realworld.py",
    )
    mod = importlib.util.module_from_spec(spec)
    sys.modules["live_eval_realworld_toolchain"] = mod
    try:
        spec.loader.exec_module(mod)  # type: ignore[arg-type]
    finally:
        # RR47-16 (RR46-33's residue): the entry was inserted and left
        # — sys.modules pollution across the whole suite; the module
        # object survives via _M, the registry entry does not
        sys.modules.pop("live_eval_realworld_toolchain", None)
    return mod


_M = _load_module()


def _case(**kw):
    base = {
        "id": "tokio-history-0109", "path": "src/lib.rs", "language": "rust",
        "base": "fn a() {}\n", "current": "fn a() { 1 }\n",
        "replayed": "fn a() { 2 }\n", "expected_resolved": "fn a() { 3 }\n",
        "marker_original": "<<<<<<<\n=======\n>>>>>>>\n",
        "dataset": "tokio-history",
    }
    base.update(kw)
    return _M.Case(**base)


class TestSignature:
    def test_rust_lines_kept_whole(self):
        out = ("warning: unused import\n"
               "error[E0658]: `#[deprecated]` is experimental\n"
               "  --> tokio/src/x.rs:10:5\n"
               "error: `ManuallyDrop` cannot be dropped\n"
               "error: could not compile `tokio` (lib) due to 6 previous "
               "errors; 71 warnings emitted\n")
        assert _M._compile_error_signature(out, "rust") == [
            "error: `ManuallyDrop` cannot be dropped",
            "error[E0658]: `#[deprecated]` is experimental",
        ]

    def test_rust_summary_counts_do_not_break_equality(self):
        # tokio-0109 live: the sides differ by ONE warning, and cargo's
        # summary line carried "71" vs "70" — the only signature
        # difference. Summaries are excluded, so the sides compare equal.
        a = ("error: `#[deprecated]` attribute cannot be used on trait impl "
             "blocks\nerror: could not compile `tokio` (lib) due to 6 "
             "previous errors; 71 warnings emitted\n")
        b = ("error: `#[deprecated]` attribute cannot be used on trait impl "
             "blocks\nerror: could not compile `tokio` (lib) due to 6 "
             "previous errors; 70 warnings emitted\n")
        assert _M._compile_error_signature(a, "rust") == \
            _M._compile_error_signature(b, "rust")

    def test_c_locations_stripped(self):
        out = ("src/foo.c:30:2: error: 'tokenizer_' does not name a type\n"
               "src/foo.c:31:2: error: expected ';' before '}'\n"
               "make: *** [Makefile:200: foo.o] Error 1\n")
        assert _M._compile_error_signature(out, "c") == [
            "error: 'tokenizer_' does not name a type",
            "error: expected ';' before '}'",
        ]

    def test_driver_noise_yields_empty_signature(self):
        # The cf50f4b broken-gate class: make usage text, no compile errors.
        out = ("Usage: make [options] [target] ...\n"
               "make: invalid option -- 'j'\n")
        assert _M._compile_error_signature(out, "c") == []
        assert _M._compile_error_signature(out, "cpp") == []


class TestVerdictChain:
    def test_toolchain_dead_short_circuits(self):
        r = _M.CaseResult(id="x", language="rust", dataset="d")
        r.escalated = True
        r.toolchain_dead = True
        assert _M._verdict_chain(r) == "ESCALATE_TOOLCHAIN"

    def test_plain_escalate_unchanged(self):
        r = _M.CaseResult(id="x", language="rust", dataset="d")
        r.escalated = True
        assert _M._verdict_chain(r) == "ESCALATE"


class TestTerminalReason:
    def test_toolchain_era_category(self):
        assert _M._classify_terminal_reason(
            "toolchain-era: both pristine sides and the oracle fail the gate "
            "with identical compile errors (cargo check)"
        ) == "TOOLCHAIN_ERA"


def _fake_gate(responses):
    """responses: list of (rc, output) consumed per call."""
    calls = []

    def fake(cmd, **kw):
        calls.append({"cmd": cmd, "cwd": kw.get("cwd")})
        rc, out = responses[len(calls) - 1] if len(calls) <= len(responses) \
            else responses[-1]
        return SimpleNamespace(returncode=rc, stdout="", stderr=out)

    fake.calls = calls
    return fake


# the --> line is realistic (rustc always locates tree errors) and
# inert to the sig (only error lines enter it)
_ERA_ERR = ("error[E0658]: `#[deprecated]` is experimental\n"
            "  --> src/lib.rs:9:5\n")


class TestProbe:
    def _repo(self, tmp_path, conflicted=b"<<<<<<<\nx\n=======\nyn>>>>>>>\n"):
        repo = tmp_path / "r"
        (repo / "src").mkdir(parents=True)
        target = repo / "src" / "lib.rs"
        target.write_bytes(conflicted)
        return repo, target, conflicted

    def test_classifies_identical_failures_and_restores_file(
            self, tmp_path, monkeypatch):
        repo, target, conflicted = self._repo(tmp_path)
        fake = _fake_gate([(1, _ERA_ERR), (1, _ERA_ERR), (1, _ERA_ERR)])
        monkeypatch.setattr(_M, "_run_shell_tree", fake)
        probe = _M._toolchain_era_probe(
            repo, _case(), has_crate=True)
        assert probe is not None and probe["toolchain_dead"] is True
        assert probe["gate"] == _M._rust_gate_command(_case())
        assert len(fake.calls) == 3  # current, replayed, oracle
        assert all(c["cmd"] == probe["gate"] for c in fake.calls)
        assert target.read_bytes() == conflicted  # byte-exact restore

    def test_oracle_compiles_declines(self, tmp_path, monkeypatch):
        repo, target, _ = self._repo(tmp_path)
        monkeypatch.setattr(_M, "_run_shell_tree",
                            _fake_gate([(1, _ERA_ERR), (1, _ERA_ERR), (0, "")]))
        probe = _M._toolchain_era_probe(repo, _case(), has_crate=True)
        assert probe is not None and probe["toolchain_dead"] is False

    def test_differing_side_signatures_decline(self, tmp_path, monkeypatch):
        repo, target, _ = self._repo(tmp_path)
        monkeypatch.setattr(_M, "_run_shell_tree", _fake_gate([
            (1, "error[E0658]: era one\n"),
            (1, "error: something else entirely\n"),
            (1, "error[E0658]: era one\n"),
        ]))
        probe = _M._toolchain_era_probe(repo, _case(), has_crate=True)
        assert probe is not None and probe["toolchain_dead"] is False

    def test_no_real_errors_declines(self, tmp_path, monkeypatch):
        # Broken gate (usage text, rc=2) on every probe: never classifies.
        repo, target, _ = self._repo(tmp_path)
        monkeypatch.setattr(_M, "_run_shell_tree", _fake_gate([
            (2, "Usage: make [options] [target] ...\n")] * 3))
        c = _case(language="cpp", path="src/foo.cc")
        (repo / "src" / "foo.cc").write_text("int f();\n")
        monkeypatch.setattr(_M, "_DETECTED_BUILD_CMD", {c.id: "make -j4"})
        probe = _M._toolchain_era_probe(repo, c, has_crate=False)
        assert probe is not None and probe["toolchain_dead"] is False

    def test_skips_python_crateless_rust_and_true_gate(
            self, tmp_path, monkeypatch):
        repo, target, _ = self._repo(tmp_path)
        fake = _fake_gate([(1, _ERA_ERR)] * 3)
        monkeypatch.setattr(_M, "_run_shell_tree", fake)
        assert _M._toolchain_era_probe(repo, _case(language="python"),
                                       has_crate=False) is None
        assert _M._toolchain_era_probe(repo, _case(), has_crate=False) is None
        c = _case(language="c", path="src/foo.c")
        (repo / "src" / "foo.c").write_text("int f(void);\n")
        monkeypatch.setattr(_M, "_DETECTED_BUILD_CMD", {c.id: "true"})
        assert _M._toolchain_era_probe(repo, c, has_crate=False) is None
        assert not fake.calls  # nothing ran — all skips are pre-gate


#: the registered Rust gate of a family whose suite is the plain
#: ``cargo test --workspace``: the same workspace and one job, and the
#: targets that suite compiles.
_CARGO_GATE = "cargo check -j1 --workspace --lib --bins --tests --examples"


class TestRustGate:
    """The harness's own Rust gates judge a tree by the family's REGISTERED
    build. A bare ``cargo check`` is none: it takes the root package's
    library with its default features and no environment of the tree's own,
    and so refused every tree of a registered family (serde-history-0005 to
    -0023 read "toolchain dead" on a lint their trees deny, and sea-orm's
    oracle read "does not build") while the registered suite built them.
    """

    def test_a_registered_family_s_gate_is_its_suite_under_check(self):
        gate = _M._rust_gate_command(_case())
        assert gate == _CARGO_GATE
        # the probe's gate is this one, and it is what the probe runs
        repo_gates = [_M._rust_gate_command(_case(dataset=d)) for d in (
            "clap-history", "axum-history", "tokio-history", "sea-orm-history")]
        assert repo_gates == [_CARGO_GATE] * 4

    def test_a_family_s_environment_rides_its_gate(self):
        # serde's trees deny their own lints and hold a crate no stable
        # compiler builds: the suite caps the one and leaves out the other,
        # and the gate runs under both
        gate = _M._rust_gate_command(_case(dataset="serde-history"))
        suite = _M.family_registration("serde-history")["test"]
        assert gate.startswith("export RUSTFLAGS=--cap-lints=warn; ")
        assert gate[:gate.index("cargo check")] == suite[:suite.index("cargo test")]
        assert gate.endswith(
            'cargo check -j1 --workspace --lib --bins --tests --examples '
            '${N:+--exclude "$N"}')

    def test_a_family_without_a_gate_keeps_the_bare_check(self):
        # nothing was verified for such a family: its gate is what it was
        assert _M._rust_gate_command(_case(dataset="swc-history")) == "cargo check"

    def test_the_probe_classifies_under_the_registered_gate(
            self, tmp_path, monkeypatch):
        repo, target, _ = TestProbe()._repo(tmp_path)
        fake = _fake_gate([(1, _ERA_ERR)] * 3)
        monkeypatch.setattr(_M, "_run_shell_tree", fake)
        probe = _M._toolchain_era_probe(
            repo, _case(dataset="serde-history"), has_crate=True)
        assert probe is not None and probe["toolchain_dead"] is True
        assert probe["gate"].startswith("export RUSTFLAGS=--cap-lints=warn; ")
        assert all(c["cmd"] == probe["gate"] for c in fake.calls)
        # the row's reason names the cargo command, not the environment
        r = _M._mark_toolchain_dead(
            _M.CaseResult(id="x", language="rust", dataset="d"), probe, 0.0)
        assert r.reason.endswith(
            'identical compile errors (cargo check -j1 --workspace --lib '
            '--bins --tests --examples ${N:+--exclude "$N"})')
        assert _M._classify_terminal_reason(r.reason) == "TOOLCHAIN_ERA"

    def test_the_text_gate_runs_the_registered_gate(self, tmp_path, monkeypatch):
        fake = _fake_gate([(0, "")])
        monkeypatch.setattr(_M, "_run_shell_tree", fake)
        assert _M._text_gate(tmp_path, _case(), "fn a() {}\n", tmp_path) == (True, "")
        assert _M._text_gate(tmp_path, _case(dataset="serde-history"),
                             "fn a() {}\n", tmp_path) == (True, "")
        assert [c["cmd"] for c in fake.calls] == [
            _CARGO_GATE, _M._rust_gate_command(_case(dataset="serde-history"))]
        # a tree that does not build under it is a tree that does not build
        fake2 = _fake_gate([(101, _ERA_ERR)])
        monkeypatch.setattr(_M, "_run_shell_tree", fake2)
        assert _M._text_gate(tmp_path, _case(), "fn a() {}\n", tmp_path) == (
            False, "cargo_check_failed")

    def test_the_oracle_probe_runs_the_registered_gate(self, tmp_path, monkeypatch):
        # the probe's "real gate" leg: with the diagnostic delta quiet, the
        # command that runs on the oracle text is the registered one
        from capybase.adapters import lsp as lsp_mod

        class _QuietRunner:
            def __init__(self, timeout=None):
                pass

            def check(self, text, path=None, repo_root=None):
                return SimpleNamespace(checked=True, errors=[])

        monkeypatch.setattr(lsp_mod, "RustAnalyzerRunner", _QuietRunner)
        repo, target, _ = TestProbe()._repo(tmp_path)
        fake = _fake_gate([(0, "")])
        monkeypatch.setattr(_M, "_run_shell_tree", fake)
        assert _M._oracle_builds_uncached(repo, _case(), tmp_path) is True
        assert [c["cmd"] for c in fake.calls] == [_CARGO_GATE]

    def test_the_bare_check_says_so_where_no_gate_is_registered(
            self, tmp_path, monkeypatch):
        # a family with no gate of its own is judged by the bare check, and
        # the row says so: in the text gate's cause, on the era probe, and in
        # the era cause when the pristine tree is refused
        c = _case(dataset="swc-history")
        repo, target, _ = TestProbe()._repo(tmp_path)
        monkeypatch.setattr(_M, "_run_shell_tree", _fake_gate([(101, _ERA_ERR)]))
        assert _M._text_gate(repo, c, "fn a() {}\n", tmp_path) == (
            False, "bare_cargo_check_failed")
        assert _M._toolchain_era_probe(repo, c, has_crate=True)["gate_registered"] is False
        assert _M._toolchain_era_probe(
            repo, _case(), has_crate=True)["gate_registered"] is True
        # the pristine tree, refused by the bare check: the era cause names it
        r = _M.CaseResult(id=c.id, language="rust", dataset=c.dataset)
        r.baseline_build, r.baseline_tests = _M._pristine_baseline(repo, c, tmp_path)
        assert r.baseline_build is False
        assert _M._era_cause_detail(r) == \
            "pristine_tree_does_not_build_under_bare_check"
        r2 = _M.CaseResult(id="x", language="rust", dataset="tokio-history")
        r2.baseline_build = False
        assert _M._era_cause_detail(r2) == "pristine_tree_does_not_build"


class TestCTargetGate:
    """The per-file build of a C family is its registered one at every
    seat: the session's own gate, the harness's scoring build and the era
    probe's object leg. A bare `make aof.o` on a tree of 2011 builds the
    vendored allocator the registered command opts out of, which today's
    libc no longer compiles — and the harness read a tree whose registered
    build passed, the oracle's included, as one that does not build
    (redis-history-0033)."""

    @staticmethod
    def _redis():
        return _case(id="redis-history-0033", path="src/aof.c", language="c",
                     dataset="redis-history")

    def test_the_table_is_the_corpus_s(self):
        from corpus import _realworld_build as _B
        assert _M._C_BUILD_TARGETS == _B.C_BUILD_TARGET_COMMANDS

    def test_the_scoring_gate_and_the_session_gate_run_it(self, monkeypatch):
        from types import SimpleNamespace as NS
        c = self._redis()
        monkeypatch.setitem(_M._DETECTED_BUILD_CMD, c.id, "make -j1")
        want = _M._C_BUILD_TARGETS["redis-history"].format(stem="aof")
        assert _M._scoring_gate_command(c) == want
        assert "FORCE_LIBC_MALLOC=yes" in want  # the registered command's opt-out
        monkeypatch.setattr(_M, "_require_provider", lambda: NS())
        monkeypatch.setattr(_M, "apply_to_config", lambda cfg, p: (cfg, None, {}))
        cfg = _M._config_for(c, has_crate=False)
        assert cfg.validation.cc_build_target_template \
            == _M._C_BUILD_TARGETS["redis-history"]

    def test_the_probe_s_object_leg_runs_it(self, tmp_path, monkeypatch):
        repo = tmp_path / "r"
        (repo / "src").mkdir(parents=True)
        (repo / "src" / "aof.c").write_text("int aof_load(FILE *fp);\n")
        monkeypatch.setitem(_M._DETECTED_BUILD_CMD, "redis-history-0033", "make -j1")
        fake = _fake_gate([(0, "")])
        monkeypatch.setattr(_M, "_run_shell_tree", fake)
        probe = _M._toolchain_era_probe(repo, self._redis(), has_crate=False)
        want = _M._C_BUILD_TARGETS["redis-history"].format(stem="aof")
        assert probe["conflict_target_probe"]["cmd"] == want
        # the three texts under the full gate, then the three under the object's
        assert [x["cmd"] for x in fake.calls] == ["make -j1"] * 3 + [want] * 3


class TestCensus:
    def test_census_classifies_toolchain(self, tmp_path, capsys):
        # Drive the REAL census classifier (nested in _print_census) with a
        # fixture results file — defect review pass 3: the prior version
        # re-asserted the input contract instead of the classifier.
        import json as _json
        recs = [
            {"id": "era", "escalated": True, "verdict": "ESCALATE_TOOLCHAIN",
             "reason": "toolchain-era: both pristine sides and the oracle "
                       "fail the gate with identical compile errors",
             "terminal_reason": "TOOLCHAIN_ERA", "toolchain_dead": True},
            {"id": "fine", "escalated": False, "verdict": "PASS",
             "reason": "", "terminal_reason": ""},
        ]
        f = tmp_path / "r.json"
        f.write_text(_json.dumps(recs))
        # RR46-33: no blanket swallow — a census crash must FAIL here
        # (the old `except Exception: pass` let a pre-print crash pass
        # and a post-print crash fail with a misleading message)
        _M._print_census(str(f))
        out = capsys.readouterr().out
        assert "toolchain_era" in out, out[-400:]


def test_environmental_failures_never_classify(tmp_path, monkeypatch):
    """E2 post-reboot regression: a dependency-fetch failure is identical
    across all three probe texts BY CONSTRUCTION — without the
    environmental blocklist it trivially satisfies the strict identical-
    signature condition (six sea-orm cases misclassified era-dead)."""
    repo = tmp_path / "r"
    (repo / "src").mkdir(parents=True)
    (repo / "src" / "lib.rs").write_text("fn a() {}\n")
    fetch_err = ("error: failed to get `sea-query` as a dependency of "
                 "package `sea-orm v0.3.1`\n")
    monkeypatch.setattr(_M, "_run_shell_tree",
                        _fake_gate([(101, fetch_err)] * 3))
    c = _case()
    probe = _M._toolchain_era_probe(repo, c, has_crate=True)
    assert probe is not None
    assert probe["toolchain_dead"] is False
    assert probe["environmental"] is True


def test_mixed_signatures_still_classify(tmp_path, monkeypatch):
    """S21.1: environmental lines co-occurring with genuine era compile
    errors must NOT block classification (the 8-case fold-back lesson:
    any-pattern decline over-triggers)."""
    repo = tmp_path / "r"
    (repo / "src").mkdir(parents=True)
    (repo / "src" / "lib.rs").write_text("fn a() {}\n")
    mixed = ("error: failed to get `sea-query` as a dependency\n"
             "error[E0658]: `#[deprecated]` is experimental\n"
             "  --> src/lib.rs:9:5\n")
    monkeypatch.setattr(_M, "_run_shell_tree", _fake_gate([(101, mixed)] * 3))
    probe = _M._toolchain_era_probe(repo, _case(), has_crate=True)
    assert probe is not None and probe["toolchain_dead"] is True
    assert probe["environmental"] is False


def test_dependency_selection_failures_never_classify(tmp_path, monkeypatch):
    """S29-110: the polars 0017-0026 class — a yanked requirement stops
    fresh resolution before the gate compiles anything, and the failure
    is identical across the three probe texts by construction. The
    harvest classified all ten era-dead on this environment fact; the
    dep-selection marker joins the environmental blocklist so the class
    reads cargo_infra instead."""
    repo = tmp_path / "r"
    (repo / "src").mkdir(parents=True)
    (repo / "src" / "lib.rs").write_text("fn a() {}\n")
    dep_sel = ("error: failed to select a version for the requirement "
               "`ahash = \"^0.5\"`\n")
    monkeypatch.setattr(_M, "_run_shell_tree", _fake_gate([(101, dep_sel)] * 3))
    probe = _M._toolchain_era_probe(repo, _case(), has_crate=True)
    assert probe is not None and probe["toolchain_dead"] is False
    assert probe["environmental"] is True


def test_cache_integrity_failures_never_classify(tmp_path, monkeypatch):
    """S29-110: the poisoned-cache class (the tikv harvest-era rows the
    delta-2 re-run recovered) — cache-source and checksum failures are
    registry state, not era signal."""
    repo = tmp_path / "r"
    (repo / "src").mkdir(parents=True)
    (repo / "src" / "lib.rs").write_text("fn a() {}\n")
    cache_err = ("error: failed to load source for dependency `ahash v0.5.2`\n"
                 "Caused by:\n  failed to verify the checksum of "
                 "`ahash v0.5.2`\n")
    monkeypatch.setattr(_M, "_run_shell_tree", _fake_gate([(101, cache_err)] * 3))
    probe = _M._toolchain_era_probe(repo, _case(), has_crate=True)
    assert probe is not None and probe["toolchain_dead"] is False
    assert probe["environmental"] is True


def test_infra_marker_source_is_unified():
    """S29-110: the cargo_infra class and the probe's decline guard read
    the SAME source — the environmental tuple (minus "network", whose
    substring appears in genuine compile errors) — replacing the old
    private _infra_markers list (which missed the dep-selection class).
    Pin the markers the classifier must recognize, including the old
    private list's members."""
    for m in ("failed to download", "failed to parse manifest",
              "unable to get packages"):
        assert m in _M._CARGO_INFRA_MARKERS
    for m in ("failed to select a version", "failed to load source for "
              "dependency", "failed to verify the checksum"):
        assert m in _M._CARGO_INFRA_MARKERS
    # the review tightening: "network" stays in the probe guard (every
    # line must match there) but never in the classifier's any-substring
    # test — a rust error naming a `network*` symbol is content, not infra
    assert "network" in _M._PROBE_ENVIRONMENTAL_PATTERNS
    assert "network" not in _M._CARGO_INFRA_MARKERS


_DEP_SEL = ("error: failed to select a version for the requirement "
            '`ahash = "^0.5"`\n')


class TestDepRelax:
    """S29-110: the yanked-requirement relaxation pass (the polars
    0017-0026 dep patch)."""

    def _tree(self, tmp_path):
        repo = tmp_path / "r"
        (repo / "polars").mkdir(parents=True)
        (repo / "Cargo.toml").write_text(
            "[workspace]\nmembers = [\"polars\"]\n")
        (repo / "polars" / "Cargo.toml").write_text(
            "[dependencies]\nahash = \"0.5\"\n")
        return repo

    @staticmethod
    def _fake(n_failures):
        calls = []

        def fake(cmd, **kw):
            calls.append(cmd)
            rc = 101 if len(calls) <= n_failures else 0
            out = _DEP_SEL if rc else ""
            return SimpleNamespace(returncode=rc, stdout="", stderr=out)
        fake.calls = calls
        return fake

    def _run(self, monkeypatch, repo, fake):
        monkeypatch.setattr(_M, "_run_shell_tree", fake)
        _M._relax_yanked_requirements(repo, "polars-history-0019")

    _FEAT_SEL = ("error: package `sea-orm` depends on `sea-query` with "
                 "feature `sqlx-mysql` but `sea-query` does not have that "
                 "feature\n")

    def _feat_tree(self, tmp_path):
        repo = tmp_path / "r"
        (repo / "sea-orm").mkdir(parents=True)
        (repo / "Cargo.toml").write_text(
            "[workspace]\nmembers = [\"sea-orm\"]\n")
        # the post-wildcard state: the earlier round wrote "*"
        (repo / "sea-orm" / "Cargo.toml").write_text(
            "[dependencies]\nsea-query = \"*\"\n")
        return repo

    def test_feature_aware_pin_from_index(self, tmp_path, monkeypatch):
        """S29-166's overshoot: the wildcard picked sea-query 1.0.2, which
        lacks `sqlx-mysql`. The pass now reads the sparse index and pins
        the newest stable version carrying the feature."""
        repo = self._feat_tree(tmp_path)
        calls = []

        def fake(cmd, **kw):
            calls.append(cmd)
            rc = 101 if len(calls) == 1 else 0
            out = self._FEAT_SEL if rc else ""
            return SimpleNamespace(returncode=rc, stdout="", stderr=out)

        monkeypatch.setattr(_M, "_run_shell_tree", fake)
        monkeypatch.setattr(_M, "_index_versions_with_feature",
                            lambda c, f: ["0.26.4", "0.12.6"])
        _M._relax_yanked_requirements(repo, "sea-orm-history-0007")
        assert (repo / "sea-orm" / "Cargo.toml").read_text() == (
            "[dependencies]\nsea-query = \"0.26.4\"\n")
        import json as _json
        diag = _M._DEP_RELAX_DIAG["sea-orm-history-0007"]["rounds"]
        assert any("feature-aware: sqlx-mysql" in r for r in diag), diag

    def test_pin_is_never_relaxed_back(self, tmp_path, monkeypatch):
        """The select-error branch must NOT undo a deliberate feature-aware
        pin: after the pin, a resolution failure naming the pinned
        requirement is recorded and the loop stops — the wildcard that
        re-selects the feature-less newest would undo the fix."""
        repo = self._feat_tree(tmp_path)
        calls = []

        def fake(cmd, **kw):
            calls.append(cmd)
            if len(calls) == 1:
                return SimpleNamespace(returncode=101, stdout="",
                                       stderr=self._FEAT_SEL)
            # the pin conflicts with another manifest's requirement
            return SimpleNamespace(
                returncode=101, stdout="",
                stderr="error: failed to select a version for the "
                       'requirement `sea-query = "^0.26.4"`\n')

        monkeypatch.setattr(_M, "_run_shell_tree", fake)
        monkeypatch.setattr(_M, "_index_versions_with_feature",
                            lambda c, f: ["0.26.4", "0.12.6"])
        _M._relax_yanked_requirements(repo, "sea-orm-history-0007")
        assert (repo / "sea-orm" / "Cargo.toml").read_text() == (
            "[dependencies]\nsea-query = \"0.26.4\"\n")
        diag = _M._DEP_RELAX_DIAG["sea-orm-history-0007"]["rounds"]
        assert any("pinned feature-aware" in r for r in diag), diag

    def test_second_missing_feature_accumulates(self, tmp_path, monkeypatch):
        """The multi-feature churn guard: a second missing feature on the
        same pinned crate must pick a version carrying BOTH features, not
        one that drops the first."""
        repo = self._feat_tree(tmp_path)
        calls = []

        def fake(cmd, **kw):
            calls.append(cmd)
            rc = 101 if len(calls) <= 2 else 0
            if rc:
                feat = "sqlx-mysql" if len(calls) == 1 else "sqlx-sqlite"
                out = ("error: package `sea-orm` depends on `sea-query` "
                       f"with feature `{feat}` but `sea-query` does not "
                       "have that feature\n")
            else:
                out = ""
            return SimpleNamespace(returncode=rc, stdout="", stderr=out)

        seen = []

        def fake_index(c, feats):
            seen.append(set(feats) if not isinstance(feats, str) else {feats})
            return ["0.30.1"] if feats >= {"sqlx-mysql", "sqlx-sqlite"} else (
                ["0.26.4"] if feats == {"sqlx-mysql"} else ["0.12.6"])

        monkeypatch.setattr(_M, "_run_shell_tree", fake)
        monkeypatch.setattr(_M, "_index_versions_with_feature", fake_index)
        _M._relax_yanked_requirements(repo, "sea-orm-history-0007")
        # the SECOND query carries BOTH features
        assert seen[0] == {"sqlx-mysql"}
        assert seen[1] == {"sqlx-mysql", "sqlx-sqlite"}, seen
        assert (repo / "sea-orm" / "Cargo.toml").read_text() == (
            "[dependencies]\nsea-query = \"0.30.1\"\n")

    def test_feature_index_failure_stops_honestly(
            self, tmp_path, monkeypatch):
        """The index lookup failing (network, parse) records the reason
        and stops — the manifest is untouched, today's behavior."""
        repo = self._feat_tree(tmp_path)
        calls = []

        def fake(cmd, **kw):
            calls.append(cmd)
            rc = 101 if len(calls) == 1 else 0
            out = self._FEAT_SEL if rc else ""
            return SimpleNamespace(returncode=rc, stdout="", stderr=out)

        def boom(c, f):
            raise OSError("index unreachable")

        monkeypatch.setattr(_M, "_run_shell_tree", fake)
        monkeypatch.setattr(_M, "_index_versions_with_feature", boom)
        _M._relax_yanked_requirements(repo, "sea-orm-history-0007")
        # untouched: still the wildcard
        assert (repo / "sea-orm" / "Cargo.toml").read_text() == (
            "[dependencies]\nsea-query = \"*\"\n")
        diag = _M._DEP_RELAX_DIAG["sea-orm-history-0007"]["rounds"]
        assert any("index lookup failed" in r for r in diag), diag

    def test_pin_in_manifests_covers_line_and_table(self, tmp_path):
        repo = tmp_path / "r"
        repo.mkdir()
        (repo / "Cargo.toml").write_text(
            '[dependencies]\nsea-query = "*"\nother = { version = "*", '
            'features = ["x"] }\n')
        n = _M._pin_in_manifests(repo, "sea-query", "0.26.4")
        assert n == 1
        text = (repo / "Cargo.toml").read_text()
        assert 'sea-query = "0.26.4"' in text
        assert 'other = { version = "*"' in text  # untouched crate

    def test_rewrites_named_requirement_then_stops(self, tmp_path, monkeypatch):
        repo = self._tree(tmp_path)
        fake = self._fake(1)
        self._run(monkeypatch, repo, fake)
        assert (repo / "polars" / "Cargo.toml").read_text() == \
            "[dependencies]\nahash = \"*\"\n"
        assert _M._DEP_RELAX_DIAG["polars-history-0019"] == {
            "rounds": ['ahash="^0.5" -> "*"']}
        assert len(fake.calls) == 2  # failed round + confirmation

    def test_multi_round_until_resolvable(self, tmp_path, monkeypatch):
        repo = self._tree(tmp_path)
        (repo / "polars" / "Cargo.toml").write_text(
            "[dependencies]\nahash = \"0.5\"\nrand = \"0.7\"\n")
        calls = []

        def fake(cmd, **kw):
            calls.append(cmd)
            reqs = ["ahash = \"^0.5\"", "rand = \"^0.7\"", None]
            i = len(calls) - 1
            if i < 2:
                out = ("error: failed to select a version for the "
                       f"requirement `{reqs[i]}`\n")
                return SimpleNamespace(returncode=101, stdout="",
                                       stderr=out)
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        monkeypatch.setattr(_M, "_run_shell_tree", fake)
        _M._relax_yanked_requirements(repo, "polars-history-0019")
        txt = (repo / "polars" / "Cargo.toml").read_text()
        assert "ahash = \"*\"" in txt and "rand = \"*\"" in txt
        assert len(_M._DEP_RELAX_DIAG["polars-history-0019"]["rounds"]) == 2

    def test_resolvable_tree_is_untouched(self, tmp_path, monkeypatch):
        repo = self._tree(tmp_path)
        fake = self._fake(0)
        self._run(monkeypatch, repo, fake)
        assert (repo / "polars" / "Cargo.toml").read_text() == \
            "[dependencies]\nahash = \"0.5\"\n"
        assert "polars-history-0019" not in _M._DEP_RELAX_DIAG

    def test_unparseable_requirement_gives_up(self, tmp_path, monkeypatch):
        repo = self._tree(tmp_path)
        calls = []

        def fake(cmd, **kw):
            calls.append(cmd)
            return SimpleNamespace(returncode=101, stdout="", stderr=(
                "error: failed to resolve dependencies for workspace\n"))
        monkeypatch.setattr(_M, "_run_shell_tree", fake)
        _M._relax_yanked_requirements(repo, "polars-history-0019")
        assert (repo / "polars" / "Cargo.toml").read_text() == \
            "[dependencies]\nahash = \"0.5\"\n"
        assert "polars-history-0019" not in _M._DEP_RELAX_DIAG
        assert len(calls) == 1  # no blind retries without a named requirement

    def test_capped_at_three_rounds(self, tmp_path, monkeypatch):
        repo = self._tree(tmp_path)
        (repo / "polars" / "Cargo.toml").write_text(
            "[dependencies]\nahash = \"0.5\"\nrand = \"0.7\"\n"
            "tempfile = \"3.2\"\n")
        reqs = ['ahash = "^0.5"', 'rand = "^0.7"', 'tempfile = "^3.2"',
                'tempfile = "^3.2"']
        calls = []

        def fake(cmd, **kw):
            calls.append(cmd)
            i = min(len(calls) - 1, 3)
            out = ("error: failed to select a version for the "
                   f"requirement `{reqs[i]}`\n")
            return SimpleNamespace(returncode=101, stdout="", stderr=out)
        monkeypatch.setattr(_M, "_run_shell_tree", fake)
        _M._relax_yanked_requirements(repo, "polars-history-0019")
        assert len(calls) == 3  # the cap — no infinite loop on a stuck tree

    def test_unlineable_requirement_stops_immediately(self, tmp_path,
                                                      monkeypatch):
        """S29-163c: a requirement whose manifest line is TABLE-form
        (`crate = { version = ... }`) relaxes via the in-braces version
        wildcard — the sea-orm-0007 shape (sea-query = { version =
        "0.18" }) that the ran-None diagnosis named."""
        repo = self._tree(tmp_path)
        (repo / "polars" / "Cargo.toml").write_text(
            "[dependencies]\nahash = { version = \"0.5\" }\n")
        calls = []

        def fake(cmd, **kw):
            calls.append(cmd)
            return SimpleNamespace(returncode=101, stdout="", stderr=_DEP_SEL)
        monkeypatch.setattr(_M, "_run_shell_tree", fake)
        _M._relax_yanked_requirements(repo, "polars-history-0019")
        # S29-163c: the TABLE form relaxes too — the version inside the
        # braces wildcards, and the confirmation metadata call runs.
        assert len(calls) == 2
        assert 'version = "*"' in (
            repo / "polars" / "Cargo.toml").read_text()
        assert "polars-history-0019" in _M._DEP_RELAX_DIAG

    def test_materialize_gate(self, tmp_path, monkeypatch):
        """RR46-30 re-armed + RR47-08 (RF-936): the stub case now
        carries a merge_sha (the round's probed one-line achievability
        — without it _materialize_conflict skips extraction entirely
        and the drive never reaches the gate, so `assert not fired`
        was vacuously true on BOTH arms and the docstring's "the flag
        arms fire it" was false). A COMMITTED crate carrying a root
        Cargo.toml reaches the gate END-TO-END: flag on fires the
        relax pass; flag off stays silent."""
        import subprocess as _sp
        fired = []

        def fake_relax(repo, case_id):
            fired.append(case_id)
        monkeypatch.setattr(_M, "_relax_yanked_requirements", fake_relax)
        case = _case()
        case.language = "rust"
        crate = tmp_path / "clone"
        crate.mkdir()
        env = {**__import__("os").environ,
               "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@x",
               "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@x"}

        def _git(*a):
            _sp.run(["git", "-C", str(crate), *a], check=True, env=env,
                    capture_output=True)
        _git("init", "-q", "-b", "main")
        (crate / "Cargo.toml").write_text("[package]\nname = \"x\"\n")
        (crate / "src").mkdir()
        (crate / "src" / "lib.rs").write_text("fn a() {}\n")
        _git("add", "-A")
        _git("commit", "-qm", "root manifest")
        # RR47-08: the extraction precondition — a merge_sha the crate
        # can archive. Without it the gate is unreachable and every
        # arm of this test was vacuous.
        case.merge_sha = _sp.run(
            ["git", "-C", str(crate), "rev-parse", "HEAD"],
            capture_output=True, text=True,
            env=env).stdout.strip()

        def _drive(flag):
            fired.clear()
            repo = tmp_path / f"repo-{flag}"
            monkeypatch.setattr(_M, "_DEP_RELAX", flag)
            _M._materialize_conflict(case, repo, crate_source=crate)

        _drive(True)
        assert fired == ["tokio-history-0109"], (
            "flag ON must fire the relax pass end-to-end through "
            "_materialize_conflict (extraction -> root manifest -> "
            "gate)")
        _drive(False)
        assert not fired, "flag OFF must stay silent"
        # RR46-30: the GATE itself driven through the production helper —
        # both arms, each conjunct load-bearing (the inline fixture could
        # not reach it: the stub case's extraction never lands a root
        # manifest, and the old body swallowed the evidence)
        r_on = tmp_path / "r-on"
        r_on.mkdir()
        (r_on / "Cargo.toml").write_text("[package]\n")
        r_off = tmp_path / "r-off"
        r_off.mkdir()
        (r_off / "Cargo.toml").write_text("[package]\n")
        monkeypatch.setattr(_M, "_DEP_RELAX", True)
        assert _M._dep_relax_gate(r_on, "rust") is True
        assert _M._dep_relax_gate(r_off, "c") is False      # language conjunct
        r_nom = tmp_path / "r-nom"
        r_nom.mkdir()
        assert _M._dep_relax_gate(r_nom, "rust") is False    # manifest conjunct
        monkeypatch.setattr(_M, "_DEP_RELAX", False)
        assert _M._dep_relax_gate(r_on, "rust") is False     # flag conjunct

    @pytest.fixture(autouse=True)
    def _clear_diag(self):
        _M._DEP_RELAX_DIAG.clear()
        yield
        _M._DEP_RELAX_DIAG.clear()


class TestDepSourceErrors:
    """S29-118: the dependency-era guard — tikv-0013's era lock dies in
    rustc-serialize/nix/getopts (registry sources) before the tree's own
    code compiles; delta-2 PASSED that row through the two-judge
    machinery, so the strict era-dead class must not fire on the
    all-dependency-errors shape."""

    def test_all_registry_locations_read_dep_errors(self):
        out = ("error[E0642]: patterns aren't allowed\n"
               "  --> /home/x/.cargo/registry/src/index.crates.io-1949"
               "cf8c6b5b557f/rustc-serialize-0.3.18/src/serialize.rs:145:45\n"
               "error[E0591]: can't transmute zero-sized type\n"
               "  --> /home/x/.cargo/git/checkouts/rust-protobuf-9710073d"
               "97ba1e09/76b317f/src/lib/core.rs:135:28\n")
        assert _M._cargo_dep_source_errors(out) is True

    def test_any_tree_location_declines(self):
        out = ("error[E0034]: multiple applicable items in scope\n"
               "  --> src/server/server.rs:210:22\n"
               "error[E0642]: patterns aren't allowed\n"
               "  --> /home/x/.cargo/registry/src/index.crates.io-1949"
               "cf8c6b5b557f/rustc-serialize-0.3.18/src/serialize.rs:145:45\n")
        assert _M._cargo_dep_source_errors(out) is False

    def test_no_locations_read_dep_side(self):
        # S29-132: a rust output with error lines and no locations is a
        # non-compilation failure (the tikv-0039 'duplicate key' class)
        # — environment by construction. The empty output also reads
        # True, which is inert: the strict class requires non-empty sigs.
        assert _M._cargo_dep_source_errors("error: duplicate key "
                                           "`x` in Cargo.lock\n") is True
        assert _M._cargo_dep_source_errors("") is True

    def test_pure_dep_failure_never_classifies(self, tmp_path, monkeypatch):
        """The tikv-0013 probe shape end-to-end: identical
        registry-source failures on all three texts — not era-dead."""
        repo = tmp_path / "r"
        (repo / "src").mkdir(parents=True)
        (repo / "src" / "lib.rs").write_text("fn a() {}\n")
        dep_out = ("error[E0642]: patterns aren't allowed in functions "
                   "without bodies\n"
                   "  --> /home/x/.cargo/registry/src/index.crates.io-1949"
                   "cf8c6b5b557f/rustc-serialize-0.3.18/src/serialize.rs"
                   ":145:45\n")
        monkeypatch.setattr(_M, "_run_shell_tree",
                            _fake_gate([(101, dep_out)] * 3))
        probe = _M._toolchain_era_probe(repo, _case(), has_crate=True)
        assert probe is not None and probe["toolchain_dead"] is False
        assert probe["probes"]["current"]["dep_errors"] is True

    def test_tree_error_still_classifies(self, tmp_path, monkeypatch):
        """A tree-side era error (box_syntax in tikv's own components)
        keeps the strict class: the gate DID see the tree's code."""
        repo = tmp_path / "r"
        (repo / "src").mkdir(parents=True)
        (repo / "src" / "lib.rs").write_text("fn a() {}\n")
        out = ("error: `box_syntax` has been removed\n"
               "  --> components/raft/src/store.rs:12:5\n"
               "error[E0642]: patterns aren't allowed\n"
               "  --> /home/x/.cargo/registry/src/index.crates.io-1949"
               "cf8c6b5b557f/rustc-serialize-0.3.18/src/serialize.rs:145:45\n")
        monkeypatch.setattr(_M, "_run_shell_tree",
                            _fake_gate([(101, out)] * 3))
        probe = _M._toolchain_era_probe(repo, _case(), has_crate=True)
        assert probe is not None and probe["toolchain_dead"] is True


class TestUnverifiedGuDoor:
    """S29-150: the UNVERIFIED band extends to the GU door — the 7-row
    redis/prusaslicer/sea-orm/libuv GU class (sims 0.85-0.99) reads
    UNVERIFIED (scoreable content, an oracle-failing gate) instead of
    GATE_UNAVAILABLE. GU stays sub-threshold and when the relabel is
    off."""

    def _row(self, sim, marker_free=True):
        # RR57-39: the relabel param was inert, the types import dead
        return _M.CaseResult(id="x", language="rust", dataset="d",
                             escalated=True, matches_oracle=sim,
                             marker_free=marker_free, oracle_builds=False)

    def test_high_sim_marker_free_reads_unverified(self, monkeypatch):
        monkeypatch.setattr(_M, "_UNVERIFIED_RELABEL", True)
        r = self._row(0.99)
        assert _M._verdict_chain(r) == "UNVERIFIED"

    def test_sub_threshold_stays_escalate(self, monkeypatch):
        # no GU door fires sub-threshold — the honest base verdict is
        # the escalation itself
        monkeypatch.setattr(_M, "_UNVERIFIED_RELABEL", True)
        r = self._row(0.60)
        assert _M._verdict_chain(r) == "ESCALATE"

    def test_relabel_off_stays_gu(self, monkeypatch):
        monkeypatch.setattr(_M, "_UNVERIFIED_RELABEL", False)
        r = self._row(0.99)
        assert _M._verdict_chain(r) == "GATE_UNAVAILABLE"

    def test_marker_laden_stays_gu(self, monkeypatch):
        monkeypatch.setattr(_M, "_UNVERIFIED_RELABEL", True)
        r = self._row(0.99, marker_free=False)
        assert _M._verdict_chain(r) == "GATE_UNAVAILABLE"


def test_rr45b_timeout_exit_preserves_the_live_flight(tmp_path):
    """FU-RR45b(a): the CASE_TIMEOUT exit snapshots the live session —
    the worker's flight copy lives in its post-run() path, which the
    abandoned daemon never reaches, and deferred_cleanup rmtree's the
    tree (php-0058's 'endless CEGIS retries' had NO journal to
    census). The helper copies the NEWEST live session under
    flights/<case>/TIMEOUT-<session>, best-effort like the worker's
    own copy."""
    import sys
    sys.path.insert(0, "scripts")
    try:
        from live_eval_realworld import _preserve_timeout_flight
    finally:
        sys.path.pop(0)

    sess = tmp_path / "repo0" / ".rebase-agent" / "sessions" / "deadbeef"
    sess.mkdir(parents=True)
    (sess / "journal.jsonl").write_text('{"seq": 1}\n')
    older = tmp_path / "repo0" / ".rebase-agent" / "sessions" / "old0"
    older.mkdir()
    import os, time
    os.utime(older / ".", (0, 0))          # older mtime

    flights = tmp_path / "flights"
    # RR46-33: the dead sorted-glob residue deleted (its result was
    # overwritten by the hand-built list one line later)
    journals = [older / "journal.jsonl", sess / "journal.jsonl"]
    dest = _preserve_timeout_flight(flights, "php-history-0058", journals)
    assert dest is not None
    copied = flights / "flights" / "php-history-0058" / "TIMEOUT-deadbeef"
    assert (copied / "journal.jsonl").read_text() == '{"seq": 1}\n'
    # None when there is nothing to preserve — never raises
    assert _preserve_timeout_flight(flights, "x", []) is None


def test_rr45ra_timeout_reason_names_the_phase():
    """FU-RR45R-a: the CASE_TIMEOUT reason names WHERE the wall died.
    php-0058 burned its wall twice inside the unbounded S30-240 prepare
    (pre-session — the preserved-TIMEOUT-flight pointer had nothing to
    point at); the reason must carry the worker's live phase stamp, not
    a session-centric pointer alone. Pre-fix: the reason said only 'no
    completion signal before the wall' with no phase at all."""
    import sys
    sys.path.insert(0, "scripts")
    try:
        from live_eval_realworld import _phase_stamp, _phase_read, _CASE_PHASE
    finally:
        sys.path.pop(0)

    # RR53-07: the module-global pop was BARE — an assert failure at
    # the lines above leaked the entry worker-wide (the RR52-04/10
    # family in a seat the wave didn't reach); try/finally now
    try:
        _phase_stamp("probe-case-0058", "prepare")
        info = _phase_read("probe-case-0058")
        assert "phase=prepare" in info
        assert "s in phase" in info       # the elapsed-in-phase is named
        # unknown when no stamp exists (the pre-fix world for EVERY case)
        assert _phase_read("never-stamped") == "phase=unknown"
    finally:
        _CASE_PHASE.pop("probe-case-0058", None)


def test_rr45rd_worktree_diff_sha_pairs_the_gate_with_the_runner(tmp_path):
    """FU-RR45R-d: the pre-continue gate and the post-run runner build
    carry the SAME worktree fingerprint (sha16 of `git diff`), so a
    fail-then-pass divergence arbitrates ITSELF from the row: equal
    fingerprints + divergent outcomes = a lying incremental object;
    different fingerprints = the content changed between the builds
    (duckdb-0114's rerun: 6 failing gates then a passing runner build,
    previously undecidable)."""
    import subprocess
    import sys
    sys.path.insert(0, "scripts")
    try:
        from live_eval_realworld import _lift_session_build_records
    finally:
        sys.path.pop(0)
    from capybase.orchestrator import Orchestrator

    r = tmp_path / "repo"
    r.mkdir()
    subprocess.run(["git", "-C", str(r), "init", "-q", "-b", "main"],
                   capture_output=True, check=True)
    (r / "f.c").write_text("int f() { return 1; }\n")
    subprocess.run(["git", "-C", str(r), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(r), "-c", "user.email=t@t",
                    "-c", "user.name=t", "commit", "-qm", "base"],
                   capture_output=True, check=True)
    (r / "f.c").write_text("int f() { return 2; }\n")   # the worktree change

    orch = object.__new__(Orchestrator)
    orch.git = type("G", (), {"repo": r})()
    sha1 = orch._worktree_diff_sha()
    assert isinstance(sha1, str) and len(sha1) == 16

    # the fingerprint is CONTENT-sensitive: a different worktree hashes apart
    (r / "f.c").write_text("int f() { return 3; }\n")
    assert orch._worktree_diff_sha() != sha1

    # the harness lift carries the orchestrator's field onto the row
    rows, _sigs = _lift_session_build_records([
        type("E", (), {
            "event_type": "pre_continue_build",
            "payload": {"outcome": "fail", "duration_s": 3.0,
                        "worktree_diff_sha": sha1}})(),
    ])
    assert rows[0]["worktree_diff_sha"] == sha1
    # absent field stays absent (the pre-fix row shape)
    rows2, _ = _lift_session_build_records([
        type("E", (), {
            "event_type": "pre_continue_build",
            "payload": {"outcome": "pass", "duration_s": 1.0}})(),
    ])
    assert "worktree_diff_sha" not in rows2[0]


def test_rr45t_divergence_detector_v2_and_vacuous_census():
    """FU-SEATS-TRIAL-1/2: the equal-fingerprint divergence detector.
    The old LAST-build_probe heuristic missed BOTH live cases
    (protobuf-0059/duckdb-0111: the tail's warm stall-frame probes
    PASS after the mid-loop gate failures and masked them); v2 keys
    on the decisive pair — a pre_continue gate FAIL at the same
    worktree_diff_sha the runner build PASSED — with the legacy
    last-gate-fail shape as the no-fingerprint fallback. Plus the
    vacuous-pass census: a sub-150ms pass with failing gates rebuilt
    nothing."""
    import sys
    sys.path.insert(0, "scripts")
    try:
        from live_eval_realworld import _divergence_fields
    finally:
        sys.path.pop(0)

    def gate(sha, outcome="fail", d=2.6):
        return {"site": "pre_continue_gate", "outcome": outcome,
                "duration_s": d, "worktree_diff_sha": sha}
    def runner(sha, outcome="pass", d=2.6):
        return {"site": "runner_c_build", "outcome": outcome,
                "duration_s": d, "worktree_diff_sha": sha}

    # THE 0059 shape: mid-list gate fails, equal-sha runner pass
    builds = [gate("6f29f57f"), gate("6f29f57f"), gate("044f6301"),
              gate("9cedd879"), runner("6f29f57f"),
              {"site": "oracle_probe", "outcome": "pass", "duration_s": 0.1}]
    div, rv, ov = _divergence_fields(builds, True)
    assert div is True
    assert rv is False            # runner 2.6s — not the instant class
    assert ov is True             # oracle 0.1s pass with failing gates

    # different fingerprints: the content CHANGED — honest, no divergence
    div2, _, _ = _divergence_fields(
        [gate("aaaa"), runner("bbbb")], True)
    assert div2 is False

    # the legacy no-fingerprint arm: last gate fail + runner pass
    div3, _, _ = _divergence_fields(
        [gate(None), {"site": "runner_c_build", "outcome": "pass",
                      "duration_s": 3.0}], True)
    assert div3 is True

    # no failing gates: a fast pass is just a warm build
    div4, rv4, _ = _divergence_fields(
        [gate("x", "pass", 4.0), runner("x", "pass", 0.1)], True)
    assert div4 is False and rv4 is False

    # the vacuous runner: instant pass with failing gates
    _, rv5, _ = _divergence_fields(
        [gate("x"), runner("x", "pass", 0.05)], True)
    assert rv5 is True


def test_rr45t_content_blame_unproven_note():
    """FU-SEATS-TRIAL-1: a compiler-authority escalation on content
    whose same fingerprint passed the scoring build carries the
    UNPROVEN note (the verdict class is unchanged — GATE_UNAVAILABLE
    still requires a real oracle failure, never a vacuous pass)."""
    import sys
    sys.path.insert(0, "scripts")
    try:
        import live_eval_realworld as le
    finally:
        sys.path.pop(0)

    class _R:
        escalated = True
        gate_divergence_suspect = True
        runner_vacuous_pass = True
        oracle_probe_vacuous = True
        reason = ("compiler authority: pre-continue build failed with "
                  "errors attributed to a merged file")
        content_blame_unproven = False

    r = _R()
    # RR46-29: the PRODUCTION arbitration (the inline replication was a
    # test-local if-statement certifying itself — RF-878's disease)
    assert le._content_blame_arbitration(r) is True
    # (RR53-07 deleted the two self-certifying ASSERTS here; its
    # commit message over-claimed "four assign-then-assert lines …
    # deleted" — the two manual ASSIGNMENTS survived, and
    # `content_blame_unproven = True` was a fresh dead binding (the
    # arbitration above read the PRE-assignment value; every negative
    # arm builds a fresh object) — RR55-08 deleted it. The reason
    # mutation below is LIVE: it feeds the verdict-chain leg. The
    # "drive the production path" alternative was PARTIALLY taken:
    # the arbitration IS the real production function, driven on a
    # synthetic result — the runner path that SETS the flag sits in
    # the live harness, out of unit reach.)
    r.reason = (r.reason + " — CONTENT BLAME UNPROVEN")
    # the negative arms: each conjunct is load-bearing
    assert le._content_blame_arbitration(
        type("X", (), {"escalated": False, "gate_divergence_suspect": True,
                       "reason": "compiler authority: x"})()) is False
    assert le._content_blame_arbitration(
        type("X", (), {"escalated": True, "gate_divergence_suspect": False,
                       "reason": "compiler authority: x"})()) is False
    assert le._content_blame_arbitration(
        type("X", (), {"escalated": True, "gate_divergence_suspect": True,
                       "reason": "some other escalation"})()) is False
    # the verdict chain is UNCHANGED by the note (an escalation stays
    # an escalation; GU still keys on the oracle's real failure)
    chain_r = le.CaseResult(id="x", language="cpp", dataset="d",
                            escalated=True, reason=r.reason)
    assert le._verdict_chain(chain_r) == "ESCALATE"


def test_rr45t_touch_gate_failed_sources_forces_rejudge(tmp_path, monkeypatch):
    """FU-SEATS-TRIAL build-reconcile: the failing build gates' ERROR-
    NAMED sources are freshened (absolute log paths normalized against
    the repo root), so the scoring build's make must recompile exactly
    the TUs the gate rejected — a real error fails the runner too; a
    stale-state error passes legitimately. Passing gates and non-gate
    events contribute nothing."""
    import sys
    import os
    import time
    # RR47-16 (RR46-35's residue): syspath_prepend restores on teardown
    # (the bare insert was the sixth un-restored one)
    monkeypatch.syspath_prepend("scripts")
    from live_eval_realworld import _touch_gate_failed_sources

    repo = tmp_path / "r"
    (repo / "upb").mkdir(parents=True)
    (repo / "upb" / "decode.int.h").write_text("struct x;\n")
    (repo / "upb" / "decode.c").write_text("#include \"decode.int.h\"\n")
    before_h = os.path.getmtime(repo / "upb" / "decode.int.h")

    class _E:
        def __init__(self, et, payload):
            self.event_type = et
            self.payload = payload

    abs_h = str(repo / "upb" / "decode.int.h")
    abs_c = str(repo / "upb" / "decode.c")
    events = [
        _E("tests_finished", {        # THE protobuf-0059 shape
            "build_gate": True, "passed": False,
            "stderr_tail": (
                f"In file included from {abs_c}:7:\n"
                f"{abs_h}:27:42: error: 'upb_msglayout' has no member "
                "named 'table_m'")}),
        _E("tests_finished", {        # a PASSING gate: no contribution
            "build_gate": True, "passed": True,
            "stderr_tail": f"{abs_c}:5:1: error: never seen"}),
        _E("tests_finished", {        # not a build gate
            "build_gate": False, "passed": False,
            "stderr_tail": f"{abs_h}:9:9: error: pytest noise"}),
    ]
    before_c = os.path.getmtime(repo / "upb" / "decode.c")
    time.sleep(0.01)
    n = _touch_gate_failed_sources(repo, events)
    # only the ERROR-named site is freshened — the include-note line
    # (decode.c:7, no 'error:') is not an error site, and touching the
    # HEADER is what forces the dependent TU's rebuild (make's depfiles)
    assert n == 1
    assert os.path.getmtime(repo / "upb" / "decode.int.h") > before_h
    assert os.path.getmtime(repo / "upb" / "decode.c") == before_c
