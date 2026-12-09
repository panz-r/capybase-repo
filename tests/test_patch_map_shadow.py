"""P6a/P6b: the shadow integration (CAPYBASE_PATCH_MAP).

The shadow pass is READ-ONLY and ADVISORY: runs produce `patch_map` /
`patch_map_conflict` journal events and report files, and must not
change outcomes. P6a maps every source commit against the target tip
(up-front); P6b maps the stopped commit against the TRUE rebased HEAD
at conflict time (the headline metric's source). DEFAULT-ON since
P21's consolidation (the M3 draft's intended defaults);
CAPYBASE_PATCH_MAP=0 is the coarse kill switch (the whole layer).
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from capybase.adapters.llm_openai import LLMResponse
from capybase.candidate_ref import run_candidate_rebase
from capybase.config import Config
from capybase.resolution_engine import ResolutionEngine

from tests.conftest import git


class CyclingClient:
    def __init__(self, responses: list[str]):
        self.responses = list(responses)

    def complete(self, messages, *, model, temperature, max_tokens,
                 json_mode):
        if len(self.responses) > 1:
            return LLMResponse(text=self.responses.pop(0))
        return LLMResponse(text=self.responses[0])


class FailingClient:
    def complete(self, messages, *, model, temperature, max_tokens,
                 json_mode):
        return LLMResponse(text=json.dumps(
            {"resolved_text": "    x\n<<<<<<< still\n"}))


def _config(repo: Path) -> Config:
    cfg = Config()
    cfg.model.model = "fake"
    cfg.tests.required = True
    cfg.tests.pre_continue = "true"
    cfg.tests.final = "true"
    cfg.future.enable_source_portfolio = False
    return cfg


def _payload(text: str) -> str:
    return json.dumps(
        {"resolved_text": text, "explanation": "merge",
         "self_reported_confidence": 0.8})


def _journal_events(report) -> list[dict]:
    journal = Path(report.state_path).parent / "session" / "journal.jsonl"
    return [json.loads(line) for line in journal.read_text().splitlines()]


def test_shadow_series_events_and_reports(
        py_repo_before_rebase, monkeypatch):
    """P6a: the flag-on success run journals a `patch_map` event per
    source commit and writes the full report file; the mapped changes
    carry their kinds; the outcome is unchanged (advisory)."""
    monkeypatch.setenv("CAPYBASE_PATCH_MAP", "1")
    repo = py_repo_before_rebase["repo"]
    engine = ResolutionEngine(
        _config(repo).model,
        client=CyclingClient([_payload(py_repo_before_rebase["merged_block"])]))
    report = run_candidate_rebase(
        _config(repo), repo, "main", resolution_engine=engine)
    assert report.would_succeed, report.summary()
    events = [e for e in _journal_events(report)
              if e.get("event_type") == "patch_map"]
    assert events, "no patch_map events in the journal"
    ev = events[0]
    assert ev["payload"]["t_kind"] == "target_tip"
    assert ev["payload"]["counts"], ev
    # the report lives in the RETAINED audit bundle (relative path)
    report_file = (Path(report.state_path).parent / "session"
                   / ev["payload"]["report"])
    assert report_file.is_file(), report_file
    data = json.loads(report_file.read_text())
    assert data["counts_by_kind"]
    assert data["mapped_changes"]


def test_shadow_on_by_default(py_repo_before_rebase, monkeypatch):
    """P21: the SERIES flag is ON by default (the M3 draft's intended
    defaults, what the corpus-scale evaluation tests) — the up-front
    pass journals patch_map events with NO env set. The transport
    rescue's conflict events are a different feature and do not count
    here. (delenv: hermetic against an exported coarse switch.)"""
    monkeypatch.delenv("CAPYBASE_PATCH_MAP", raising=False)
    repo = py_repo_before_rebase["repo"]
    engine = ResolutionEngine(
        _config(repo).model,
        client=CyclingClient([_payload(py_repo_before_rebase["merged_block"])]))
    report = run_candidate_rebase(
        _config(repo), repo, "main", resolution_engine=engine)
    assert report.would_succeed, report.summary()
    events = [e for e in _journal_events(report)
              if e.get("event_type") == "patch_map"]
    assert events, "the shadow pass must be default-ON (P21)"


def test_coarse_switch_disables_the_shadow(
        py_repo_before_rebase, monkeypatch):
    """P21's coarse kill switch: CAPYBASE_PATCH_MAP=0 (the CLI's
    --no-patch-map) kills the shadow passes with the rest of the
    layer — no up-front events, no at-conflict events."""
    monkeypatch.setenv("CAPYBASE_PATCH_MAP", "0")
    repo = py_repo_before_rebase["repo"]
    engine = ResolutionEngine(
        _config(repo).model, client=FailingClient())
    report = run_candidate_rebase(
        _config(repo), repo, "main", resolution_engine=engine)
    assert report.escalated  # the resolver took it, as ever
    events = _journal_events(report)
    assert not [e for e in events if e.get("event_type") == "patch_map"]
    assert not [e for e in events
                if e.get("event_type") == "patch_map_conflict"]


def test_shadow_conflict_event_at_conflict_time(
        py_repo_before_rebase, monkeypatch):
    """P6b: at a conflict, the stopped commit maps against the TRUE
    rebased HEAD (t_kind rebased_head) — the headline metric's source."""
    monkeypatch.setenv("CAPYBASE_PATCH_MAP", "1")
    repo = py_repo_before_rebase["repo"]
    engine = ResolutionEngine(
        _config(repo).model, client=FailingClient())
    report = run_candidate_rebase(
        _config(repo), repo, "main", resolution_engine=engine)
    assert report.escalated
    events = [e for e in _journal_events(report)
              if e.get("event_type") == "patch_map_conflict"]
    assert events, "no patch_map_conflict event at conflict time"
    # two producers journal this event for a stop the transport rescue
    # declines: the rescue's flat summary and the at-conflict shadow's
    # full report, each under its own filename — the headline metric
    # reads the shadow's
    shadow = [e for e in events
              if not e["payload"]["report"].endswith("-transport.json")]
    assert len(shadow) == 1, [e["payload"]["report"] for e in events]
    ev = shadow[0]
    assert ev["payload"]["t_kind"] == "rebased_head"
    assert ev["payload"]["commit"]
    report_file = (Path(report.state_path).parent / "session"
                   / ev["payload"]["report"])
    data = json.loads(report_file.read_text())
    assert data["mapped_changes"]


def test_shadow_series_covers_every_commit(
        py_repo_before_rebase, monkeypatch):
    """The per-commit loop: a THREE-commit series journals one patch_map
    event per commit, each with its own report file."""
    monkeypatch.setenv("CAPYBASE_PATCH_MAP", "1")
    repo = py_repo_before_rebase["repo"]
    # extend the series: two more feat commits after the conflict commit
    (repo / "second.txt").write_text("second\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "feat second")
    (repo / "third.txt").write_text("third\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "feat third")
    engine = ResolutionEngine(
        _config(repo).model,
        client=CyclingClient([_payload(py_repo_before_rebase["merged_block"])]))
    report = run_candidate_rebase(
        _config(repo), repo, "main", resolution_engine=engine)
    assert report.would_succeed, report.summary()
    events = [e for e in _journal_events(report)
              if e.get("event_type") == "patch_map"]
    assert len(events) == 3, [e["payload"]["commit"] for e in events]
    commits = {e["payload"]["commit"] for e in events}
    assert len(commits) == 3  # distinct commits, one each
    bundle = Path(report.state_path).parent / "session"
    for ev in events:
        assert (bundle / ev["payload"]["report"]).is_file()
