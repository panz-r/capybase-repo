"""RP18 (the integration arc): the residual handoff — the declined
plan's residual clusters become the EXISTING resolver's input: the
cluster evidence (the seven sections + the reasons) rides the
units as additive structured input, journaled per cluster, and the
downstream flow sees the SAME event conventions as today.
"""

from __future__ import annotations

import json
from pathlib import Path

from capybase.adapters.llm_openai import LLMResponse
from capybase.candidate_ref import run_candidate_rebase
from capybase.config import Config
from capybase.resolution_engine import ResolutionEngine

from tests.conftest import git


class Client:
    def __init__(self):
        self.calls = 0
        self.prompts: list[str] = []

    def complete(self, messages, *, model, temperature, max_tokens,
                 json_mode):
        self.calls += 1
        self.prompts.append("\n".join(
            str(m.get("content", "")) for m in messages))
        return LLMResponse(text=json.dumps(
            {"resolved_text": "t = 20", "explanation": "splice",
             "self_reported_confidence": 0.8}))


def _config(repo: Path) -> Config:
    cfg = Config()
    cfg.model.model = "fake"
    cfg.tests.required = False
    cfg.tests.pre_continue = "true"
    cfg.tests.final = "true"
    cfg.future.enable_source_portfolio = False
    cfg.features.structural_resolution = False
    return cfg


def _value_conflict_repo(tmp_path: Path, name: str) -> Path:
    repo = tmp_path / name
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "f.py").write_text("header\nt = 10\nfooter\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "S")
    git(repo, "checkout", "-q", "-b", "feat")
    (repo / "f.py").write_text("header\nt = 20\nfooter\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "feat")
    git(repo, "checkout", "-q", "main")
    (repo / "f.py").write_text("header\nt = 30\nfooter\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "main")
    git(repo, "checkout", "-q", "feat")
    return repo


def _events(report) -> list[dict]:
    journal = Path(report.state_path).parent / "session" / "journal.jsonl"
    return [json.loads(line) for line in
            journal.read_text().splitlines()]


def test_the_residual_handoff_in_the_live_flow(tmp_path,
                                               monkeypatch):
    monkeypatch.setenv("CAPYBASE_PATCH_MAP_TRANSPORT", "0")
    repo = _value_conflict_repo(tmp_path, "handoff")
    client = Client()
    report = run_candidate_rebase(
        _config(repo), repo, "main",
        resolution_engine=ResolutionEngine(_config(repo).model,
                                           client=client))
    events = _events(report)
    # the planner declined (residuals exist) and the resolver took
    # the stop exactly as before — the gates see today's
    # conventions
    declined = [e for e in events
                if e.get("event_type")
                == "replay_plan_rescue_declined"]
    assert declined
    assert declined[0]["payload"]["reason"] == "not_fully_verified"
    assert client.calls > 0
    # the cluster journaled with its seven sections and the reason
    clusters = [e for e in events
                if e.get("event_type") == "residual_cluster"]
    assert clusters
    c = clusters[0]["payload"]
    assert c["obligations"] and c["files"] == ["f.py"]
    assert set(c["sections"]) == {
        "declarations", "definitions", "callers", "imports",
        "mapped_regions", "evolution", "related"}
    assert c["sections"]["mapped_regions"] >= 1
    assert c["reasons"]
    # the handoff attached: the units of the cluster's paths carry
    # the evidence
    attached = [e for e in events
                if e.get("event_type")
                == "residual_cluster_attached"]
    assert attached and attached[0]["payload"]["units"] >= 1
    # THE ASK carries the evidence (the review's catch): the
    # model's prompt includes the planner context — the draft's
    # small-model-problem shape (why deferred + the region), not a
    # journaled-but-unconsumed attachment
    assert any("Planner context for this conflict" in p
               for p in client.prompts), \
        "the cluster evidence never reached the model task"
    the_ask = next(p for p in client.prompts
                   if "Planner context" in p)
    assert "Why the planner deferred" in the_ask


def test_no_clusters_when_the_plan_succeeds(tmp_path, monkeypatch):
    # the fully-verified rescue never hands off (nothing residual);
    # the stash stays empty and NO residual_cluster events fire
    monkeypatch.setenv("CAPYBASE_PATCH_MAP_TRANSPORT", "0")
    repo = tmp_path / "clean"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "f.py").write_text("a\nb\nc\nd\ne\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "base")
    git(repo, "checkout", "-q", "-b", "feat")
    (repo / "f.py").write_text("a\nb\nC2\nd\ne\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "feat: c -> C2")
    git(repo, "checkout", "-q", "main")
    (repo / "f.py").write_text("a\nc\nd\ne\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "main: delete b")
    git(repo, "checkout", "-q", "feat")
    client = Client()
    report = run_candidate_rebase(
        _config(repo), repo, "main",
        resolution_engine=ResolutionEngine(_config(repo).model,
                                           client=client))
    events = _events(report)
    assert [e for e in events
            if e.get("event_type") == "replay_plan_rescued"]
    assert not [e for e in events
                if e.get("event_type") == "residual_cluster"]
    assert client.calls == 0
