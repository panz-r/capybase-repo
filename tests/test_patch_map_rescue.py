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


def test_coarse_switch_disables_the_rescue(tmp_path, monkeypatch):
    """P21's consolidated kill switch: CAPYBASE_PATCH_MAP=0 (the
    CLI's --no-patch-map) restores the pure-resolver behavior — the
    WHOLE layer dies with one switch (no rescue, no shadow), the
    operational way to answer 'is this regression the patch
    adaptation layer?'"""
    import os

    monkeypatch.setenv("CAPYBASE_PATCH_MAP", "0")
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
    # the shadow passes died with it (the whole layer, P21)
    assert not [e for e in events
                if e.get("event_type") == "patch_map_conflict"]


def test_fine_switch_disables_only_the_rescue(tmp_path, monkeypatch):
    """P21's layering: CAPYBASE_PATCH_MAP_TRANSPORT=0 with the coarse
    switch unset kills the rescue ALONE (the FINE diagnostic) — the
    resolver takes the conflict and the shadow passes stay on.
    RP16 note: the replay planner now defaults ON and would rescue
    this fully-verified stop itself, so this test pins the PATCH-MAP
    layering in isolation — the planner's own switch is armed OFF
    here (the planner's rescue of this exact shape is pinned in
    test_plan_rescue.py)."""
    import os

    monkeypatch.setenv("CAPYBASE_PATCH_MAP_TRANSPORT", "0")
    monkeypatch.setenv("CAPYBASE_REPLAY_PLANNER", "0")
    repo, _head = _adjacent_conflict_repo(tmp_path, "fine-off")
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
    # ...while the layer itself stayed alive: the at-conflict shadow
    # pass still mapped the stop (the coarse switch would have killed
    # this event too)
    assert [e for e in events
            if e.get("event_type") == "patch_map_conflict"]


def test_cli_flag_sets_the_coarse_switch(monkeypatch):
    """P21's CLI wiring, pinned at the seam: --no-patch-map must arm
    the COARSE env before the mode dispatch — the candidate and the
    dry-run arms both see it (the in-place arm reads the same env at
    the same call-time gates) — and the FINE flag is untouched."""
    import os
    from types import SimpleNamespace as NS

    import capybase.candidate_ref as candidate_ref
    import capybase.dryrun as dryrun_mod
    from capybase.cli import _dispatch_rebase

    seen = {}

    def _fake_candidate(config, *, repo, target, **kw):
        seen["candidate"] = os.environ.get("CAPYBASE_PATCH_MAP")
        seen["fine_untouched"] = os.environ.get(
            "CAPYBASE_PATCH_MAP_TRANSPORT")
        return NS(would_succeed=True, summary=lambda: "")

    def _fake_rehearse(config, *, repo, target, **kw):
        seen["rehearse"] = os.environ.get("CAPYBASE_PATCH_MAP")
        return NS(would_succeed=True, summary_history=lambda: "")

    monkeypatch.setattr(candidate_ref, "run_candidate_rebase",
                        _fake_candidate)
    monkeypatch.setattr(dryrun_mod, "rehearse_rebase", _fake_rehearse)
    # setenv RECORDS the pre-state for teardown — delenv on an absent
    # key records nothing, and the raw os.environ write inside
    # _dispatch_rebase would then LEAK to every later test in the
    # session (the coarse switch silently killing their layers).
    monkeypatch.setenv("CAPYBASE_PATCH_MAP", "1")
    monkeypatch.setenv("CAPYBASE_PATCH_MAP_TRANSPORT", "1")

    args = NS(no_patch_map=True, in_place=False, dry_run=False,
              repo="r", target="main", autostash=False, fresh=False,
              abort_on_escalation=True, interactive=False)
    assert _dispatch_rebase(args, NS(), None) == 0
    assert seen["candidate"] == "0"     # the coarse switch, OVERWRITTEN
    assert seen["fine_untouched"] == "1"  # the fine flag: left alone

    args.dry_run = True
    assert _dispatch_rebase(args, NS(), None) == 0
    assert seen["rehearse"] == "0"      # the dry-run arm honors it too

    # belt: pop the key the code under test wrote — no leak can reach
    # later tests even if the record-restore contract ever slips
    os.environ.pop("CAPYBASE_PATCH_MAP", None)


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


def test_multi_conflict_series_records_the_rescued_commit(tmp_path):
    """S29-204: in a series with MULTIPLE conflicts, `git rebase --continue`
    commits the transported commit and exits non-zero at the NEXT conflict
    stop. The rescue must read that as SUCCESS for its commit (rescued) —
    not continue_failed (every multi-conflict series mis-recorded the
    transport as a skip). Commit 2 is a genuine value conflict (both sides
    rewrote the same line) so the resolver takes it — exactly one model
    call for the whole series."""
    repo = tmp_path / "series"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "f.py").write_text("a\nb\nc\nd\ne\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "base")
    git(repo, "checkout", "-q", "-b", "feat")
    # commit 1: the transportable adjacent-edit shape (c -> C2)
    (repo / "f.py").write_text("a\nb\nC2\nd\ne\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "feat: c -> C2")
    first = git(repo, "rev-parse", "HEAD").stdout.strip()
    # commit 2: rewrites e — main ALSO rewrites e (differently): a value
    # conflict the transport must refuse (target_diverged)
    (repo / "f.py").write_text("a\nb\nC2\nd\nE2\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "feat: e -> E2")
    second = git(repo, "rev-parse", "HEAD").stdout.strip()
    git(repo, "checkout", "-q", "main")
    (repo / "f.py").write_text("a\nc\nd\nE-main\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "main: delete b, e -> E-main")
    git(repo, "checkout", "-q", "feat")

    class MergingClient:
        def __init__(self):
            self.calls = 0

        def complete(self, messages, *, model, temperature, max_tokens,
                     json_mode):
            self.calls += 1
            return LLMResponse(text=json.dumps(
                {"resolved_text": "a\nC2\nd\nE2\n", "explanation": "merge",
                 "self_reported_confidence": 0.9}))

    client = MergingClient()
    report = run_candidate_rebase(
        _config(repo), repo, "main",
        resolution_engine=ResolutionEngine(_config(repo).model,
                                           client=client))
    assert report.would_succeed, report.summary()
    events = _journal_events(report)
    rescued = [e for e in events
               if e.get("event_type") == "patch_map_rescued"]
    skipped = [e for e in events
               if e.get("event_type") == "patch_map_transport_skipped"]
    # commit 1: RESCUED — its continue hit commit 2's conflict stop
    assert [e["payload"]["commit"] for e in rescued] == [first]
    assert not any(e["payload"].get("reason") == "continue_failed"
                   for e in skipped)
    # commit 2: the honest skip, then the resolver
    assert [e["payload"]["commit"] for e in skipped] == [second]
    assert skipped[0]["payload"]["reason"] in ("target_diverged",
                                               "one_sided_boundary")
    # only commit 2 drew candidates (1 draw + the repair loop's possible
    # retry — per-unit counts vary; the transportable commit drew NONE,
    # which the rescued/skip ordering above pins)
    assert client.calls >= 1
    # the promoted tree carries BOTH: the transported C2 and the model's E2
    from capybase.candidate_ref import promote_candidate
    result = promote_candidate(repo, approve=True)
    assert result.promoted, result.summary()
    text = git(repo, "show", "feat:f.py").stdout
    assert "C2" in text and "E2" in text and "b\n" not in text


def test_multi_conflict_series_transports_every_link(tmp_path):
    """THE S29-204 loop pin: BOTH commits of the series are transportable
    and conflict (each adjacent to main's deletion of b). The rescue must
    chain: land commit 1, continue into commit 2's stop, land commit 2,
    complete — two patch_map_rescued events, zero model calls, both
    adaptations in the promoted tree."""
    repo = tmp_path / "chain"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "f.py").write_text("a\nb\nc\nd\ne\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "base")
    git(repo, "checkout", "-q", "-b", "feat")
    (repo / "f.py").write_text("a\nb\nC2\nd\ne\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "feat: c -> C2")
    first = git(repo, "rev-parse", "HEAD").stdout.strip()
    (repo / "f.py").write_text("a\nb\nC3\nd\ne\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "feat: C2 -> C3")
    second = git(repo, "rev-parse", "HEAD").stdout.strip()
    git(repo, "checkout", "-q", "main")
    (repo / "f.py").write_text("a\nc\nd\ne\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "main: delete b")
    git(repo, "checkout", "-q", "feat")

    client = CountingClient()
    report = run_candidate_rebase(
        _config(repo), repo, "main",
        resolution_engine=ResolutionEngine(_config(repo).model,
                                           client=client))
    assert report.would_succeed, report.summary()
    events = _journal_events(report)
    rescued = [e["payload"]["commit"] for e in events
               if e.get("event_type") == "patch_map_rescued"]
    assert rescued == [first, second]
    assert not [e for e in events
                if e.get("event_type") == "patch_map_transport_skipped"]
    assert client.calls == 0  # the whole series transported
    from capybase.candidate_ref import promote_candidate
    result = promote_candidate(repo, approve=True)
    assert result.promoted, result.summary()
    text = git(repo, "show", "feat:f.py").stdout
    assert "C3" in text and "b\n" not in text


def _journal_events(report) -> list[dict]:
    journal = Path(report.state_path).parent / "session" / "journal.jsonl"
    return [json.loads(line) for line in journal.read_text().splitlines()]
