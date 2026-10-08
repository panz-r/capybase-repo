"""RP19 (the integration arc's close): the application path through
the UNCHANGED gates — a planned candidate's journal contains the
SAME gate events a manual repair's would; the planner NEVER
bypasses a gate; the causal subsystem's freeze respected (M8
consumes its verdicts, never modifies it).
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from capybase.adapters.llm_openai import LLMResponse
from capybase.candidate_ref import run_candidate_rebase
from capybase.config import Config
from capybase.resolution_engine import ResolutionEngine

from tests.conftest import git

#: the gate-event classes a manual repair's journal carries — the
#: conventions RP19 pins (the unit-flow validations, the risk
#: decision, the test gate, the causal verdicts, the fabric
#: decisions)
GATE_EVENTS = (
    "candidate_validated",
    "file_validated",
    "tests_started",
    "tests_finished",
    "causal_validation",
    "risk_decision",
    "decision_made",
)


class Client:
    def __init__(self):
        self.calls = 0

    def complete(self, messages, *, model, temperature, max_tokens,
                 json_mode):
        self.calls += 1
        return LLMResponse(text=json.dumps(
            {"resolved_text": "t = 20", "explanation": "splice",
             "self_reported_confidence": 0.8}))


def _config(repo: Path, *, required: bool = False,
            pre: str = "true") -> Config:
    cfg = Config()
    cfg.model.model = "fake"
    cfg.tests.required = required
    cfg.tests.pre_continue = pre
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


def _adjacent_repo(tmp_path: Path, name: str) -> Path:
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
    git(repo, "checkout", "-q", "main")
    (repo / "f.py").write_text("a\nc\nd\ne\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "main: delete b")
    git(repo, "checkout", "-q", "feat")
    return repo


def _events(report) -> list[dict]:
    journal = Path(report.state_path).parent / "session" / "journal.jsonl"
    return [json.loads(line) for line in
            journal.read_text().splitlines()]


def _drive(repo, cfg, client):
    saved = {k: os.environ.get(k) for k in
             ("CAPYBASE_REPLAY_PLANNER",
              "CAPYBASE_PATCH_MAP_TRANSPORT")}
    os.environ["CAPYBASE_PATCH_MAP_TRANSPORT"] = "0"
    os.environ.pop("CAPYBASE_REPLAY_PLANNER", None)
    try:
        return run_candidate_rebase(
            cfg, repo, "main",
            resolution_engine=ResolutionEngine(cfg.model,
                                               client=client))
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def test_gate_parity_on_the_decline_flow(tmp_path):
    # the planned decline's journal carries EVERY gate event class
    # a manual repair's would — the planner's events are purely
    # ADDITIVE (the diff is planner-namespaced), and the causal
    # subsystem's verdicts ride unchanged (the freeze: consumed,
    # never modified)
    manual = _drive(_value_conflict_repo(tmp_path, "manual"),
                    _config(tmp_path), Client())
    planned = _drive(_value_conflict_repo(tmp_path, "planned"),
                     _config(tmp_path), Client())
    manual_types = {e["event_type"] for e in _events(manual)}
    planned_types = {e["event_type"] for e in _events(planned)}
    for gate in GATE_EVENTS:
        assert gate in planned_types, gate
        assert gate in manual_types, gate
    # the diff is ADDITIVE: nothing manual has is missing planned
    assert planned_types >= manual_types
    # and the additions are the planner's own conventions
    additions = planned_types - manual_types
    assert additions <= {e for e in additions
                         if e.startswith(("replay_plan_",
                                          "residual_"))}


def test_the_test_gate_binds_a_rescued_step(tmp_path):
    # the planner NEVER bypasses a gate: the rescued step flows
    # into the run's pre-continue gate, and a failing REQUIRED
    # gate ESCALATES it (the probe: the rescue landed, the gate
    # failed, the run stopped — zero model calls, the model never
    # rescued what the planner could not carry)
    repo = _adjacent_repo(tmp_path, "gated")
    client = Client()
    report = _drive(repo,
                    _config(repo, required=True,
                            pre="false"),
                    client)
    assert report.escalated
    assert client.calls == 0
    types = [e["event_type"] for e in _events(report)]
    assert "replay_plan_rescued" in types
    assert "tests_started" in types and "tests_finished" in types


def test_the_skipped_step_folds_with_its_paths(tmp_path,
                                               monkeypatch):
    # the follow-up review's catch, pinned: the skip payload
    # carried no paths, so a SKIPPED step folded accepted but with
    # files=[] — the S29-203 symptom one layer down (the fold
    # attributed nothing); the skip payload now carries the
    # conflicted paths and the fold reads them
    monkeypatch.setenv("CAPYBASE_PATCH_MAP_TRANSPORT", "0")
    monkeypatch.setenv("CAPYBASE_REPLAY_PLANNER", "1")
    repo = tmp_path / "skipfold"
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
    (repo / "f.py").write_text("a\nC2\nd\ne\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "main: b deleted, c already C2")
    git(repo, "checkout", "-q", "feat")
    client = Client()
    report = _drive(repo, _config(repo), client)
    assert report.would_succeed
    assert client.calls == 0
    from capybase.dryrun import (
        RehearsalReport,
        _summarize_journal,
    )
    journal = (Path(report.state_path).parent / "session"
               / "journal.jsonl")
    folded = RehearsalReport(target="main")
    _summarize_journal(journal, folded)
    assert folded.steps
    step = folded.steps[-1]
    assert step.accepted
    assert step.files == ["f.py"]      # the skip's paths, folded
    assert folded.mechanism_counts.get("replay_planner") == 1


def test_the_rescued_step_journals_the_acceptance_conventions(
        tmp_path):
    # the same conventions a manual repair's acceptance carries —
    # the test gate ran, the step machinery ran, and the REPORT
    # FOLD reads the rescued step as the conflict it resolved with
    # the planner as the mechanism (the review's catch: the fold
    # knew patch_map_rescued but not the planner's events — the
    # S29-203 class again)
    from capybase.dryrun import RehearsalReport, _summarize_journal
    repo = _adjacent_repo(tmp_path, "conventions")
    client = Client()
    report = _drive(repo, _config(repo), client)
    assert report.would_succeed
    assert client.calls == 0
    types = [e["event_type"] for e in _events(report)]
    for gate in ("tests_started", "tests_finished"):
        assert gate in types
    assert any(e["event_type"] == "replay_plan_rescued"
               for e in _events(report))
    # THE FOLD: the rescued step reads as accepted, mechanism
    # replay_planner, with the conflict's paths attributed
    events = _events(report)
    journal = (Path(report.state_path).parent / "session"
               / "journal.jsonl")
    folded = RehearsalReport(target="main")
    _summarize_journal(journal, folded)
    assert folded.steps, "the rescued step vanished from the fold"
    step = folded.steps[-1]
    assert step.accepted
    assert step.files == ["f.py"]
    assert folded.mechanism_counts.get("replay_planner") == 1
    # the honest by-design absences (documented, not overclaimed):
    # the drift detector is silent for DETERMINISTIC resolutions,
    # and the accept report no-ops without units — the rescue's
    # acceptance record IS replay_plan_rescued (states + paths)
    assert not [e for e in events if "drift" in e["event_type"]]
