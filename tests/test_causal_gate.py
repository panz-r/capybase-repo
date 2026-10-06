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
from capybase.orchestrator import Orchestrator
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
