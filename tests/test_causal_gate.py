"""P24-P29 (S29-224): the causal/differential gate — orchestrator-level
pins for the lazy counterfactual baseline, the conclusion integration,
the legacy-vs-causal shadow, the feedback filter, and the kill switch.

The flow template is the value conflict (both sides rewrite the same
line): the rescue honestly skips, the model resolves the unit, and the
PRE_CONTINUE gate is the decider — exactly the production shape where
differential attribution matters.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from capybase.adapters.llm_openai import LLMResponse
from capybase.candidate_ref import run_candidate_rebase
from capybase.config import Config
from capybase.orchestrator import Orchestrator, StepResult
from capybase.resolution_engine import ResolutionEngine

from tests.conftest import git


class ResolvingClient:
    def complete(self, messages, *, model, temperature, max_tokens,
                 json_mode):
        return LLMResponse(text=json.dumps(
            {"resolved_text": "header\nvalue = 333\nfooter\n",
             "explanation": "merge",
             "self_reported_confidence": 0.9}))


class FailingClient:
    def complete(self, messages, *, model, temperature, max_tokens,
                 json_mode):
        raise AssertionError("the model must never be drawn by these gates")

    calls = 0


def _config(repo: Path, pre_continue: str) -> Config:
    cfg = Config()
    cfg.model.model = "fake"
    cfg.tests.required = True
    cfg.tests.pre_continue = pre_continue
    cfg.tests.final = "true"
    cfg.future.enable_source_portfolio = False
    cfg.features.structural_resolution = False
    return cfg


def _value_conflict_repo(tmp_path: Path, name: str,
                         flag: str | None = None) -> Path:
    """cfg.py is the value conflict (the model resolves it); flag.txt is
    a clean-replay file the gate command can key on (None = absent)."""
    repo = tmp_path / name
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "cfg.py").write_text("header\nvalue = 0\nfooter\n")
    if flag:
        (repo / "flag.txt").write_text(flag + "\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "base")
    git(repo, "checkout", "-q", "-b", "feat")
    (repo / "cfg.py").write_text("header\nvalue = 111\nfooter\n")
    if flag:
        (repo / "flag.txt").write_text("BREAK\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "feat: value 111")
    git(repo, "checkout", "-q", "main")
    (repo / "cfg.py").write_text("header\nvalue = 222\nfooter\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "main: value 222")
    git(repo, "checkout", "-q", "feat")
    return repo


def _journal_events(report) -> list[dict]:
    j = Path(report.state_path).parent / "session" / "journal.jsonl"
    return [json.loads(ln) for ln in j.read_text().splitlines()]


_FAILING_SAME = "sh -c \"echo 'src/x.cpp:1:1: error: boom' >&2; exit 1\""


def test_no_new_regression_continues_with_degraded_evidence(
        tmp_path, monkeypatch):
    """P26/P29: the gate fails on BOTH the candidate and the pristine
    target with the SAME diagnostic — the candidate introduced nothing.
    The gate CONTINUES (degraded evidence, never recorded as a pass),
    and the journal shadows BOTH interpretations from the same run."""
    monkeypatch.delenv("CAPYBASE_CAUSAL_VALIDATION", raising=False)
    repo = _value_conflict_repo(tmp_path, "nnr")
    cfg = _config(repo, _FAILING_SAME)
    client = ResolvingClient()
    report = run_candidate_rebase(
        cfg, repo, "main",
        resolution_engine=ResolutionEngine(cfg.model, client=client))
    assert report.would_succeed, report.summary()
    events = _journal_events(report)
    causal = [e for e in events if e.get("event_type") == "causal_validation"]
    assert causal, "no causal_validation shadow event"
    ev = causal[0]["payload"]
    assert ev["legacy_interpretation"] == "fail"
    assert ev["causal_interpretation"] == "NO_NEW_REGRESSION"
    assert ev["persistent"] >= 1
    assert ev["baseline"]["tree_oid"]
    assert [e for e in events
            if e.get("event_type") == "causal_gate_continue"]


def test_candidate_regression_blocks_with_new_diagnostics(tmp_path, monkeypatch):
    """The causal core: the candidate fails a validator the PRISTINE
    target PASSES — the failure reports wherever it reports, it is a
    regression. The gate blocks and the shadow event carries the new
    diagnostic (P27's input)."""
    monkeypatch.delenv("CAPYBASE_CAUSAL_VALIDATION", raising=False)
    repo = _value_conflict_repo(tmp_path, "regr", flag="KEEP")
    cmd = ("sh -c \"grep -q KEEP flag.txt; rc=$?; "
           "[ $rc -ne 0 ] && echo 'error: candidate-only failure in "
           "flag.txt' >&2; exit $rc\"")
    cfg = _config(repo, cmd)
    report = run_candidate_rebase(
        cfg, repo, "main",
        resolution_engine=ResolutionEngine(cfg.model,
                                           client=ResolvingClient()))
    assert not report.would_succeed
    events = _journal_events(report)
    causal = [e for e in events if e.get("event_type") == "causal_validation"]
    assert causal
    ev = causal[0]["payload"]
    assert ev["causal_interpretation"] == "CANDIDATE_REGRESSION"
    assert ev["baseline"]["outcome"] == "PASS"
    assert ev["new"] == 1
    assert "candidate-only failure" in ev["new_samples"][0]
    # P26/P27: a proven-new failure arms the compiler-authority path
    # (legacy location attribution structurally misses the sibling-file
    # class) and the CEGIS feedback is the new-only diagnostics
    override = [e for e in events
                if e.get("event_type") == "causal_authority_override"]
    assert override, "the causal regression did not arm the authority path"
    assert any("candidate-only failure" in ln
               for ln in override[0]["payload"]["new_diagnostics"])


def test_kill_switch_restores_the_legacy_gate(tmp_path, monkeypatch):
    """P29's internal kill switch: CAPYBASE_CAUSAL_VALIDATION=0 restores
    the pure legacy semantics — the same-diagnostics scenario BLOCKS and
    no causal event is journaled."""
    monkeypatch.setenv("CAPYBASE_CAUSAL_VALIDATION", "0")
    repo = _value_conflict_repo(tmp_path, "kill")
    cfg = _config(repo, _FAILING_SAME)
    report = run_candidate_rebase(
        cfg, repo, "main",
        resolution_engine=ResolutionEngine(cfg.model,
                                           client=ResolvingClient()))
    assert not report.would_succeed
    events = _journal_events(report)
    assert not [e for e in events
                if e.get("event_type") in ("causal_validation",
                                           "causal_gate_continue")]


def test_baseline_cache_hits_on_the_second_call(tmp_path):
    """P24: the pristine-target baseline is cached by
    (tree oid + validator + command + toolchain) — the second call for
    the same tree never re-materializes the worktree; a different
    command misses."""
    repo = _value_conflict_repo(tmp_path, "cache")
    cfg = _config(repo, "true")
    orch = Orchestrator(cfg, repo=str(repo), resolution_engine=None)
    ev1, cached1 = orch._causal_baseline_evidence("pre_continue", "true", None)
    ev2, cached2 = orch._causal_baseline_evidence("pre_continue", "true", None)
    assert cached1 is False and cached2 is True
    assert ev1.outcome.value == "PASS" and ev2.outcome.value == "PASS"
    assert ev1.tree_oid == ev2.tree_oid
    _, cached3 = orch._causal_baseline_evidence("pre_continue", "true -v", None)
    assert cached3 is False
    # the cwd is part of the relevant environment (a multi-crate repo's
    # probe can compute a different test_cwd for the SAME tree)
    sub = repo / "crates" / "a"
    sub.mkdir(parents=True, exist_ok=True)
    _, cached4 = orch._causal_baseline_evidence(
        "pre_continue", "true", str(sub))
    assert cached4 is False


# ---------------------------------------------------------------------------
# P30 (S29-235): NO_NEW_REGRESSION reachability — a target whose gate has
# a GENUINE pre-existing failure the era probe does not consume, and a
# candidate that preserves exactly it. Expected: NO_NEW_REGRESSION +
# gated continuation, through the persistent-diagnostic path.
# ---------------------------------------------------------------------------

def test_p30_no_new_regression_reachable_end_to_end(tmp_path, monkeypatch):
    """flag.txt = BREAK lives on MAIN (the pristine target T carries the
    failure; it is a shell gate, not an era artifact); feat only edits
    cfg.py. The candidate inherits BREAK from main, the gate fails on
    BOTH sides with the SAME diagnostic, and the causal layer continues
    the rebase with degraded evidence. The state is REACHABLE — no dead
    semantics to remove."""
    monkeypatch.delenv("CAPYBASE_CAUSAL_VALIDATION", raising=False)
    repo = tmp_path / "p30"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "cfg.py").write_text("header\nvalue = 0\nfooter\n")
    (repo / "flag.txt").write_text("KEEP\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "base")
    git(repo, "checkout", "-q", "-b", "feat")
    (repo / "cfg.py").write_text("header\nvalue = 111\nfooter\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "feat: value 111")   # flag.txt untouched
    git(repo, "checkout", "-q", "main")
    (repo / "cfg.py").write_text("header\nvalue = 222\nfooter\n")
    (repo / "flag.txt").write_text("BREAK\n")        # T's pre-existing failure
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "main: value 222 + flag BREAK")
    git(repo, "checkout", "-q", "feat")
    cmd = ("sh -c \"grep -q KEEP flag.txt || "
           "{ echo 'error: PRE-EXISTING: flag gate is broken'; exit 1; }\"")
    cfg = _config(repo, cmd)
    report = run_candidate_rebase(
        cfg, repo, "main",
        resolution_engine=ResolutionEngine(cfg.model,
                                           client=ResolvingClient()))
    assert report.would_succeed, report.summary()
    events = _journal_events(report)
    causal = [e for e in events
              if e.get("event_type") == "causal_validation"]
    assert causal
    ev = causal[0]["payload"]
    assert ev["causal_interpretation"] == "NO_NEW_REGRESSION"
    assert ev["persistent"] >= 1                    # the diagnostic path
    assert ev["baseline"]["outcome"] == "FAIL"      # T genuinely fails
    assert [e for e in events
            if e.get("event_type") == "causal_gate_continue"]


# ---------------------------------------------------------------------------
# P31 (S29-235): stability handling — a first-comparison
# CANDIDATE_REGRESSION on a potentially-nondeterministic validator gets
# ONE confirmation run; disagreement downgrades to VALIDATION_UNKNOWN
# and never arms the authority path. Deterministic validators confirm.
# ---------------------------------------------------------------------------

def _cand_only_fail_cmd(*, pytest_word: bool) -> str:
    """Deterministic per-materialization discrimination: the candidate and
    confirmation runs happen in the session worktree; the lazy baseline
    runs in the capybase-causal-* worktree and gets ITS OWN diagnostic.
    pytest_word embeds the runner name so the command classifies
    potentially-nondeterministic; without it the gate is deterministic."""
    import shlex
    if pytest_word:
        cand = "FAILED tests/t.py::test_cand - cand-only"
        base = "FAILED tests/t.py::test_base - base-only"
    else:
        cand = "error: cand-only failure"
        base = "error: base-only failure"
    inner = (f'case "$PWD" in *capybase-causal*) echo {base!r}; '
             f"exit 1;; *) echo {cand!r}; exit 1;; esac")
    suffix = " # pytest" if pytest_word else ""
    return "sh -c " + shlex.quote(inner) + suffix


def test_p31_flaky_regression_downgrades_to_unknown(tmp_path, monkeypatch):
    """P31's machinery, pinned at the seam: the first gate run fails
    (pytest-class diagnostic), the lazy baseline passes, the first
    comparison reads CANDIDATE_REGRESSION — and because the validator is
    potentially nondeterministic, the gate confirmation-runs ONCE. The
    confirmation passes -> VALIDATION_UNKNOWN: the authority path is
    never armed and the legacy verdict stands. (The scripted sequence
    bypasses the side-picker probe, whose own two side-runs would
    otherwise consume the flake state before the analyzed gate.)"""
    from types import SimpleNamespace as NS

    monkeypatch.delenv("CAPYBASE_CAUSAL_VALIDATION", raising=False)
    repo = _value_conflict_repo(tmp_path, "p31-down")
    cfg = _config(repo, "sh -c 'exit 1' # pytest")
    orch = Orchestrator(cfg, repo=str(repo), resolution_engine=None)

    failed_run = NS(passed=False, returncode=1, timed_out=False,
                    stdout="FAILED tests/t.py::test_x - flaky\n",
                    stderr="",
                    verdict=NS(kind="failed", summary="1 test failed",
                               diagnostics=[], is_transient=False))
    passed_run = NS(passed=True, returncode=0, timed_out=False,
                    stdout="", stderr="",
                    verdict=NS(kind="passed", summary="ok", diagnostics=[],
                               is_transient=False))
    calls = {"n": 0}

    def _scripted_run(cmd, cwd=None):
        calls["n"] += 1
        # execution 1 = the analyzed candidate gate (fails);
        # execution 2 = the lazy baseline (passes — the flake resolved);
        # execution 3 = the confirmation (passes). Any further call
        # (defensive) passes too.
        return failed_run if calls["n"] == 1 else passed_run

    orch.tests = NS(run=_scripted_run)
    result = StepResult(step_index=1)
    ok = orch._run_tests("pre_continue", result)
    assert ok is False                      # the legacy verdict stands
    assert not getattr(orch, "_last_tests_compiler_indictment", False)
    events = [e for e in orch.journal.read_events()]
    kinds = [e.event_type for e in events]
    assert "causal_confirmation_started" in kinds
    assert "causal_confirmation_downgrade" in kinds
    assert "causal_authority_override" not in kinds
    causal = [e.payload for e in events
              if e.event_type == "causal_validation"]
    assert causal[0]["causal_interpretation"] == "CANDIDATE_REGRESSION"
    conf = [c for c in causal if c.get("confirmation_run")]
    assert conf, "the confirmation run was not tagged"
    # the confirmation PASSED (that IS the disagreement), so it consults
    # no baseline; the first comparison's baseline ran fresh (execution 2)
    assert conf[0]["causal_interpretation"] == "VALIDATED_PASS"
    assert conf[0]["baseline"] is None
    assert causal[0]["baseline"]["from_cache"] is False


def test_p31_reproduced_regression_confirms(tmp_path, monkeypatch):
    """The confirmation run REPRODUCES the candidate-only failure (same
    worktree, same diagnostic) -> CANDIDATE_REGRESSION stands and the
    authority path arms."""
    monkeypatch.delenv("CAPYBASE_CAUSAL_VALIDATION", raising=False)
    repo = _value_conflict_repo(tmp_path, "p31-conf")
    cfg = _config(repo, _cand_only_fail_cmd(pytest_word=True))
    report = run_candidate_rebase(
        cfg, repo, "main",
        resolution_engine=ResolutionEngine(cfg.model,
                                           client=ResolvingClient()))
    assert not report.would_succeed
    events = _journal_events(report)
    assert [e for e in events
            if e.get("event_type") == "causal_confirmation_confirmed"]
    assert [e for e in events
            if e.get("event_type") == "causal_authority_override"]


def test_p31_deterministic_validators_never_confirm_run(tmp_path,
                                                        monkeypatch):
    """A compile-shaped gate (deterministic class) skips the confirmation
    entirely — its failures are trusted on the first comparison."""
    monkeypatch.delenv("CAPYBASE_CAUSAL_VALIDATION", raising=False)
    repo = _value_conflict_repo(tmp_path, "p31-det")
    cfg = _config(repo, _cand_only_fail_cmd(pytest_word=False))
    report = run_candidate_rebase(
        cfg, repo, "main",
        resolution_engine=ResolutionEngine(cfg.model,
                                           client=ResolvingClient()))
    assert not report.would_succeed
    events = _journal_events(report)
    assert not [e for e in events
                if e.get("event_type") == "causal_confirmation_started"]
    # deterministic candidate-only regression: the authority arms
    # directly, no confirmation detour
    assert [e for e in events
            if e.get("event_type") == "causal_authority_override"]


def test_p52_cc_index_absolute_cmake_entries_repo_relative(tmp_path):
    """THE P52 review catch: cmake emits ABSOLUTE file fields. The cc
    index must store REPO-RELATIVE canonical paths (an absolute key
    would make canonicalization return absolute paths that never equal
    a repo-relative diagnostic — missed attribution through the whole
    repair chain). The entries use the orchestrator's RESOLVED repo
    path — production-faithful, since cmake emits paths under the
    worktree it actually runs in."""
    import json as _json

    repo = _value_conflict_repo(tmp_path, "ccidx")
    cfg = _config(repo, "true")
    orch = Orchestrator(cfg, repo=str(repo), resolution_engine=None)
    resolved = str(orch.git.repo)                      # the resolved root
    build_dir = resolved + "/build"
    Path(build_dir).mkdir(parents=True, exist_ok=True)
    cc_entries = [
        {"file": resolved + "/src/main/capi/v2/x.cpp",
         "directory": build_dir, "command": "cc -c x.cpp"},
        {"file": "src/relative.cpp",
         "directory": resolved, "command": "cc -c relative.cpp"},
    ]
    (Path(build_dir) / "compile_commands.json").write_text(
        _json.dumps(cc_entries))
    orch._cc_path_index = None                          # reset the memo
    idx = orch._compile_commands_index()
    assert "src/main/capi/v2/x.cpp" in idx
    assert "src/relative.cpp" in idx
    assert not any(k.startswith("/") for k in idx), \
        f"absolute keys leaked: {idx}"
    # and the build-mirror diagnostic canonicalizes onto the key
    from capybase.causal_validation import canonicalize_build_path
    assert canonicalize_build_path(
        "build/src/main/capi/v2/x.cpp", idx.keys()) \
        == "src/main/capi/v2/x.cpp"
