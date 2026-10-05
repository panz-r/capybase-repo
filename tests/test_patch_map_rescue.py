"""P10: the conflict rescue (CAPYBASE_PATCH_MAP_TRANSPORT).

Git-first: the transport fires ONLY where git already conflicted, and
only when the WHOLE commit is APPLY/SATISFIED — anything else falls
through to the existing resolver, unchanged. The fully-eligible shape:
feat replaces a line while main DELETES the adjacent line above (an
adjacent-edit context conflict); the replaced line survives in the
target, so the change is EXACT/APPLY and the transport materializes
the correct adaptation without ever calling the model.
"""

from __future__ import annotations

import json
from pathlib import Path

from capybase.adapters.llm_openai import LLMResponse
from capybase.candidate_ref import run_candidate_rebase
from capybase.config import Config
from capybase.resolution_engine import ResolutionEngine

from tests.conftest import git


class CountingClient:
    def __init__(self):
        self.calls = 0

    def complete(self, messages, *, model, temperature, max_tokens,
                 json_mode):
        self.calls += 1
        return LLMResponse(text=json.dumps(
            {"resolved_text": "the model was called", "explanation": "x",
             "self_reported_confidence": 0.8}))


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
    cfg.features.structural_resolution = False
    return cfg


def _adjacent_conflict_repo(tmp_path: Path, name: str) -> tuple[Path, str]:
    """base [a,b,c,d,e]; feat replaces c -> C2; main DELETES the
    adjacent line above (b). Adjacent edits conflict in git; the
    replaced line survives in the target -> EXACT/APPLY."""
    repo = tmp_path / name
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "f.py").write_text("a\nb\nc\nd\ne\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "base")
    git(repo, "checkout", "-q", "-b", "feat")
    (repo / "f.py").write_text("a\nb\nC2\nd\ne\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "feat: c -> C2")
    head = git(repo, "rev-parse", "HEAD").stdout.strip()
    git(repo, "checkout", "-q", "main")
    (repo / "f.py").write_text("a\nc\nd\ne\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "main: delete b (adjacent)")
    git(repo, "checkout", "-q", "feat")
    return repo, head


def test_rescue_transports_conflict_without_model(tmp_path):
    """THE rescue: the fully-eligible conflict materializes from the
    plan — the model is never called — and the rebase completes.
    DEFAULT-ON since P12: no environment setup at all."""
    repo, head = _adjacent_conflict_repo(tmp_path, "rescued")
    client = CountingClient()
    report = run_candidate_rebase(
        _config(repo), repo, "main",
        resolution_engine=ResolutionEngine(_config(repo).model,
                                           client=client))
    assert report.would_succeed, report.summary()
    assert client.calls == 0  # THE point: the rescue needed no model
    # the candidate mode never mutates the repo: promote, THEN read —
    # the promoted tree carries the transported adaptation (c -> C2,
    # main's deletion of b preserved)
    from capybase.candidate_ref import promote_candidate
    result = promote_candidate(repo, approve=True)
    assert result.promoted, result.summary()
    text = git(repo, "show", "feat:f.py").stdout
    assert "C2" in text and "b\n" not in text
    events = _journal_events(report)
    assert any(e.get("event_type") == "patch_map_rescued"
               for e in events)
    conflict = [e for e in events
                if e.get("event_type") == "patch_map_conflict"]
    assert conflict and conflict[0]["payload"]["t_kind"] == "rebased_head"
    # S29-203: the conflict event carries the conflicted paths, and the
    # journal summarizer (the dryrun + candidate report fold) reads the
    # rescued step as the conflict it resolved via the transport — never
    # as "(no conflicts)".
    assert conflict[0]["payload"]["paths"] == ["f.py"]
    from capybase.dryrun import RehearsalReport, _summarize_journal

    folded = RehearsalReport(target="main")
    _summarize_journal(
        Path(report.state_path).parent / "session" / "journal.jsonl",
        folded)
    assert folded.steps, "the rescued step vanished from the fold"
    step = folded.steps[-1]
    assert step.files == ["f.py"]
    assert step.accepted
    assert not step.escalated
    assert folded.mechanism_counts.get("patch_map_transport") == 1


def test_kill_switch_disables_the_rescue(tmp_path, monkeypatch):
    """P12's permanent kill switch: CAPYBASE_PATCH_MAP_TRANSPORT=0 (or
    the CLI's --no-patch-map) restores the pure-resolver behavior —
    the operational way to answer 'is this regression the patch
    adaptation layer?'"""
    import os

    monkeypatch.setenv("CAPYBASE_PATCH_MAP_TRANSPORT", "0")
    repo, _head = _adjacent_conflict_repo(tmp_path, "off")
    client = CountingClient()
    report = run_candidate_rebase(
        _config(repo), repo, "main",
        resolution_engine=ResolutionEngine(_config(repo).model,
                                           client=client))
    assert report.escalated  # the resolver took it (and failed)
    assert client.calls > 0
    events = _journal_events(report)
    assert not [e for e in events
                if e.get("event_type") == "patch_map_rescued"]


def test_non_eligible_conflict_falls_through(tmp_path, monkeypatch):
    """The value conflict (both sides rewrote the same line): the rescue
    attempt records transport_skipped/TARGET_DIVERGED and the existing
    resolver takes over — unchanged."""
    import os

    repo = tmp_path / "value"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "cfg.py").write_text("header\nvalue = 0\nfooter\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "base")
    git(repo, "checkout", "-q", "-b", "feat")
    (repo / "cfg.py").write_text("header\nvalue = 111\nfooter\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "feat: 111")
    head = git(repo, "rev-parse", "HEAD").stdout.strip()
    git(repo, "checkout", "-q", "main")
    (repo / "cfg.py").write_text("header\nvalue = 222\nfooter\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "main: 222")
    git(repo, "checkout", "-q", "feat")
    monkeypatch.setenv("CAPYBASE_PATCH_MAP_TRANSPORT", "1")
    report = run_candidate_rebase(
        _config(repo), repo, "main",
        resolution_engine=ResolutionEngine(
            _config(repo).model, client=FailingClient()))
    assert report.escalated  # fell through to the resolver
    events = _journal_events(report)
    skipped = [e for e in events
               if e.get("event_type") == "patch_map_transport_skipped"]
    assert skipped
    assert skipped[0]["payload"]["reason"] == "target_diverged"
    assert not [e for e in events
                if e.get("event_type") == "patch_map_rescued"]


def _journal_events(report) -> list[dict]:
    journal = Path(report.state_path).parent / "session" / "journal.jsonl"
    return [json.loads(line) for line in journal.read_text().splitlines()]
