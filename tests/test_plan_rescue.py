"""RP11 (the M8 arc, S29-313b/c's corrected order): the
conflict-rescue integration — a FULLY VERIFIED ReplayPlan
short-circuits to the planned candidate (no model call); anything
less falls through to the current pipeline UNCHANGED. The strict
transport rescue keeps precedence; the planner's own kill switch
defaults OFF until RP16's acceptance.
"""

from __future__ import annotations

import json
from pathlib import Path

from capybase.adapters.llm_openai import LLMResponse
from capybase.candidate_ref import (
    promote_candidate,
    run_candidate_rebase,
)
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
            {"resolved_text": "the model was called", "explanation":
             "x", "self_reported_confidence": 0.8}))


def _config(repo: Path) -> Config:
    cfg = Config()
    cfg.model.model = "fake"
    cfg.tests.required = True
    cfg.tests.pre_continue = "true"
    cfg.tests.final = "true"
    cfg.future.enable_source_portfolio = False
    cfg.features.structural_resolution = False
    return cfg


def _adjacent_conflict_repo(tmp_path: Path, name: str) -> Path:
    """base [a,b,c,d,e]; feat replaces c -> C2; main DELETES the
    adjacent line above — the fully-mappable conflict (one APPLY
    change)."""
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
    git(repo, "commit", "-qm", "main: delete b (adjacent)")
    git(repo, "checkout", "-q", "feat")
    return repo


def _value_conflict_repo(tmp_path: Path, name: str) -> Path:
    """feat and main rewrite the SAME line differently: one BLOCKED
    change, nothing transportable, nothing provable — the honest
    not-fully-verified decline."""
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


def _journal_events(report) -> list[dict]:
    journal = Path(report.state_path).parent / "session" / "journal.jsonl"
    return [json.loads(line) for line in
            journal.read_text().splitlines()]


def test_plan_rescue_short_circuits_without_model(tmp_path,
                                                  monkeypatch):
    # the strict transport rescue OFF (its fine switch — the
    # planner's window is what the transport's all-or-nothing
    # verdict rejects or cedes), the planner's switch ON: the
    # fully-verified plan constructs, stages, continues — the model
    # is NEVER called and the promoted tree carries the planned
    # adaptation
    monkeypatch.setenv("CAPYBASE_PATCH_MAP_TRANSPORT", "0")
    monkeypatch.setenv("CAPYBASE_REPLAY_PLANNER", "1")
    repo = _adjacent_conflict_repo(tmp_path, "planned")
    client = CountingClient()
    report = run_candidate_rebase(
        _config(repo), repo, "main",
        resolution_engine=ResolutionEngine(_config(repo).model,
                                           client=client))
    assert report.would_succeed, report.summary()
    assert client.calls == 0        # THE point: no model call
    result = promote_candidate(repo, approve=True)
    assert result.promoted, result.summary()
    text = git(repo, "show", "feat:f.py").stdout
    assert "C2" in text and "b\n" not in text
    events = _journal_events(report)
    rescued = [e for e in events
               if e.get("event_type") == "replay_plan_rescued"]
    assert rescued
    payload = rescued[0]["payload"]
    assert payload["plan_id"].startswith("replay-")
    assert payload["states"].get("direct_transport") == 1
    assert payload["paths"] == ["f.py"]


def test_the_strict_transport_keeps_precedence(tmp_path,
                                                monkeypatch):
    # the transport at its default (ON) and the planner ON: the
    # strict whole-commit transport rescues FIRST — the planner is
    # the SECOND opinion, never a bypass of the transport's own
    # window
    monkeypatch.setenv("CAPYBASE_REPLAY_PLANNER", "1")
    repo = _adjacent_conflict_repo(tmp_path, "precedence")
    client = CountingClient()
    report = run_candidate_rebase(
        _config(repo), repo, "main",
        resolution_engine=ResolutionEngine(_config(repo).model,
                                           client=client))
    assert report.would_succeed, report.summary()
    events = _journal_events(report)
    assert [e for e in events
            if e.get("event_type") == "patch_map_rescued"]
    assert not [e for e in events
                if e.get("event_type") == "replay_plan_rescued"]


def test_the_all_satisfied_whole_commit_skip(tmp_path, monkeypatch):
    # the review's probe, pinned: feat's c->C2 while main ALREADY
    # carries C2 (plus the b-deletion that forces the conflict) —
    # every obligation proven ALREADY_SATISFIED, the construction
    # is EMPTY, and the restored-to-T pick is dropped by continue:
    # the draft's whole-commit SKIP, journaled with its exact
    # phrase — never a silent empty rescue, and no model call
    monkeypatch.setenv("CAPYBASE_PATCH_MAP_TRANSPORT", "0")
    monkeypatch.setenv("CAPYBASE_REPLAY_PLANNER", "1")
    repo = tmp_path / "skip"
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
    client = CountingClient()
    report = run_candidate_rebase(
        _config(repo), repo, "main",
        resolution_engine=ResolutionEngine(_config(repo).model,
                                           client=client))
    assert report.would_succeed, report.summary()
    assert client.calls == 0
    events = _journal_events(report)
    skips = [e for e in events
             if e.get("event_type") == "replay_plan_skip"]
    assert skips
    payload = skips[0]["payload"]
    assert payload["summary"] == ("1/1 ALREADY_SATISFIED -> "
                                  "EMPTY COMMIT/SKIP")
    assert payload["states"].get("already_satisfied") == 1
    # the empty pick is dropped: the promoted feat carries main's
    # content (the effect was already there)
    result = promote_candidate(repo, approve=True)
    assert result.promoted, result.summary()
    text = git(repo, "show", "feat:f.py").stdout
    assert "C2" in text and "b\n" not in text


def test_not_fully_verified_declines_to_the_resolver(tmp_path,
                                                     monkeypatch):
    # the value conflict: one BLOCKED change, no transport, nothing
    # RP6 can prove — the honest not_fully_verified decline and the
    # resolver takes the stop exactly as before
    monkeypatch.setenv("CAPYBASE_PATCH_MAP_TRANSPORT", "0")
    monkeypatch.setenv("CAPYBASE_REPLAY_PLANNER", "1")
    repo = _value_conflict_repo(tmp_path, "declined")
    client = CountingClient()
    report = run_candidate_rebase(
        _config(repo), repo, "main",
        resolution_engine=ResolutionEngine(_config(repo).model,
                                           client=client))
    events = _journal_events(report)
    declined = [e for e in events
                if e.get("event_type")
                == "replay_plan_rescue_declined"]
    assert declined
    assert declined[0]["payload"]["reason"] == "not_fully_verified"
    # the resolver took the stop (the model answered)
    assert client.calls > 0


def test_the_switch_off_is_byte_identical(tmp_path, monkeypatch):
    # RP16's acceptance, pinned: CAPYBASE_REPLAY_PLANNER=0 kills
    # the WHOLE planner layer — the shadow pass included — and the
    # resolver takes the stop exactly as pre-M8 (the one-switch A/B)
    monkeypatch.setenv("CAPYBASE_REPLAY_PLANNER", "0")
    monkeypatch.setenv("CAPYBASE_PATCH_MAP_TRANSPORT", "0")
    repo = _adjacent_conflict_repo(tmp_path, "switch-off")
    client = CountingClient()
    report = run_candidate_rebase(
        _config(repo), repo, "main",
        resolution_engine=ResolutionEngine(_config(repo).model,
                                           client=client))
    events = _journal_events(report)
    assert not [e for e in events
                if e.get("event_type", "").startswith(
                    "replay_plan_")]
    assert client.calls > 0


def test_the_shadow_pass_journals_never_acts(tmp_path):
    # RP16: DEFAULTS (the planner ON since the flip, the transport
    # at its default ON) — the transport rescues the stop AND the
    # shadow pass journaled its plan for the same commit: the
    # planner EXAMINED what the transport took, and did NOT act
    # (no replay_plan_rescued for it)
    repo = _adjacent_conflict_repo(tmp_path, "shadow")
    client = CountingClient()
    report = run_candidate_rebase(
        _config(repo), repo, "main",
        resolution_engine=ResolutionEngine(_config(repo).model,
                                           client=client))
    assert report.would_succeed, report.summary()
    events = _journal_events(report)
    shadow = [e for e in events
              if e.get("event_type") == "replay_plan_shadow"]
    assert shadow
    assert shadow[0]["payload"]["states"] == {"direct_transport": 1}
    assert shadow[0]["payload"]["fully_verified"] is True
    assert [e for e in events
            if e.get("event_type") == "patch_map_rescued"]
    assert not [e for e in events
                if e.get("event_type") == "replay_plan_rescued"]


def test_on_with_no_verified_plan_is_byte_identical(tmp_path):
    # RP16's acceptance, pinned: the DEFAULTS (planner ON) over a
    # stop the planner cannot fully verify — the decline journals,
    # the resolver takes the stop, the model answers: identical to
    # pre-M8 behavior for this shape
    repo = _value_conflict_repo(tmp_path, "default-on")
    client = CountingClient()
    report = run_candidate_rebase(
        _config(repo), repo, "main",
        resolution_engine=ResolutionEngine(_config(repo).model,
                                           client=client))
    events = _journal_events(report)
    declined = [e for e in events
                if e.get("event_type")
                == "replay_plan_rescue_declined"]
    assert declined
    assert client.calls > 0


def test_fail_open_never_a_gate(tmp_path, monkeypatch):
    # a broken plan rescue is contained: the error is journaled and
    # the resolver takes the stop — the run still completes
    monkeypatch.setenv("CAPYBASE_PATCH_MAP_TRANSPORT", "0")
    monkeypatch.setenv("CAPYBASE_REPLAY_PLANNER", "1")

    def _boom(self):
        raise RuntimeError("planner exploded")

    from capybase.orchestrator import Orchestrator
    monkeypatch.setattr(Orchestrator, "_plan_rescue_attempt", _boom)
    repo = _value_conflict_repo(tmp_path, "failopen")
    client = CountingClient()
    report = run_candidate_rebase(
        _config(repo), repo, "main",
        resolution_engine=ResolutionEngine(_config(repo).model,
                                           client=client))
    events = _journal_events(report)
    errors = [e for e in events
              if e.get("event_type") == "replay_plan_error"]
    assert errors and errors[0]["payload"]["stage"] == "rescue"
    assert client.calls > 0    # the resolver stood
