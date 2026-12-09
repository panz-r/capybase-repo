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




def test_a_continue_refused_at_the_same_stop_does_not_leak_the_landing(
        tmp_path, monkeypatch):
    """Both whole-commit landings restore-first (`checkout HEAD -- path`),
    which clears the index's unmerged stages before the constructed text is
    written and staged. The plan rescue undoes its landing when the continue
    fails at the SAME stop; the transport rescue — the older sibling, and
    the one that runs first — did not. The fall-through gather then found
    no unmerged path, the resolver never ran, and the loop continued the
    rebase over a staged text no full gate had judged."""
    from types import SimpleNamespace

    import capybase.git_backend as gb
    from capybase.orchestrator import Orchestrator

    real_continue = gb.GitBackend.continue_rebase_seeded
    refused = {"n": 0}

    def _refused_once(self, message):
        refused["n"] += 1
        if refused["n"] == 1:
            return SimpleNamespace(ok=False, returncode=1, stdout="",
                                   stderr="refused by a hook"), False
        return real_continue(self, message)

    monkeypatch.setattr(gb.GitBackend, "continue_rebase_seeded", _refused_once)
    seen = {}
    real_plan = Orchestrator._plan_rescue

    def _spy(self):
        # the next taker of the stop, after the transport declined it:
        # what the index holds for it
        if "unmerged" not in seen and any(
                e.event_type == "patch_map_transport_skipped"
                for e in self.journal.read_events()):
            seen["unmerged"] = [u.path for u in self.git.list_unmerged_paths()]
        return real_plan(self)

    monkeypatch.setattr(Orchestrator, "_plan_rescue", _spy)
    repo, _head = _adjacent_conflict_repo(tmp_path, "leaked")
    client = CountingClient()
    report = run_candidate_rebase(
        _config(repo), repo, "main",
        resolution_engine=ResolutionEngine(_config(repo).model,
                                           client=client))
    events = _journal_events(report)
    skipped = [e["payload"] for e in events
               if e.get("event_type") == "patch_map_transport_skipped"]
    assert skipped and skipped[0]["reason"] == "continue_failed"
    assert seen.get("unmerged") == ["f.py"]
    assert skipped[0]["restored"] is True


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
    # conflict the transport must refuse (one_sided_boundary —
    # the boundary edit is one-sided; RR47-42's probed reason)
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
    # RR47-42: the LIVE refusal reason, probed byte-exact — the
    # fixture's own comment named target_diverged, but this shape
    # (main deleted line b; the topic's commit-2 edit rides a
    # one-sided boundary) mints one_sided_boundary; the
    # disjunction's target_diverged leg was dead in this fixture
    assert skipped[0]["payload"]["reason"] == "one_sided_boundary"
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


# ---------------------------------------------------------------------------
# S30-183: THE LANDING GATE — a landing that INTRODUCES build regressions
# reverts itself and defers the stop to the resolver (duckdb-0124, S30-182:
# an ungated transport once bypassed the cascade entirely). The bar is
# introduced-regressions ONLY (the causal delta: baseline-at-HEAD vs the
# landed worktree, by diagnostic family) — absence of a gate, infra
# shapes, and no-new-regression landings all LAND (fail-open).
# ---------------------------------------------------------------------------


def _conflicted_repo_for_snapshot(tmp_path: Path, name: str):
    """A stopped rebase with one unmerged path — the raw snapshot/
    restore fixture (no orchestrator involvement)."""
    repo = tmp_path / name
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "f.py").write_text("a\nb\nc\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "base")
    git(repo, "checkout", "-q", "-b", "feat")
    (repo / "f.py").write_text("a\nB2\nc\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "feat")
    git(repo, "checkout", "-q", "main")
    (repo / "f.py").write_text("a\nX\nc\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "main")
    git(repo, "rebase", "main", "feat", check=False)
    return repo


def test_unmerged_snapshot_restore_round_trips(tmp_path):
    """The GitBackend mechanics: destroy the unmerged state exactly the
    way a landing does (restore-first checkout + write + add), then
    restore — the stage records and the marker worktree text come back
    BYTE-EXACT."""
    from capybase.git_backend import GitBackend

    repo = _conflicted_repo_for_snapshot(tmp_path, "snapround")
    gb = GitBackend(repo)
    snap = gb.snapshot_unmerged()
    assert snap is not None and "f.py" in snap
    want_records = sorted(gb._run_ok(["ls-files", "-u"]).splitlines())
    marker_text = (repo / "f.py").read_bytes()
    assert b"<<<<<<<" in marker_text  # the conflict as git materialized it
    # destroy: the landing's restore-first + write + stage
    gb._run_ok(["checkout", "HEAD", "--", "f.py"])
    (repo / "f.py").write_text("transported postimage\n")
    gb._run_ok(["add", "f.py"])
    assert not gb.list_unmerged_paths()  # stages collapsed
    # restore
    assert gb.restore_unmerged(snap)
    assert sorted(gb._run_ok(["ls-files", "-u"]).splitlines()) == want_records
    assert (repo / "f.py").read_bytes() == marker_text
    stages = gb.list_unmerged_paths()[0].stages
    assert sorted(stages) == [1, 2, 3]


def test_transport_reverts_on_introduced_regressions(tmp_path):
    """THE revert: the gate fails ONLY on the landed tree (the HEAD
    baseline passes) — an INTRODUCED regression. The landing reverts,
    the resolver takes the stop (never bypassed), and no
    patch_map_rescued is emitted."""
    repo, head = _adjacent_conflict_repo(tmp_path, "revert")
    cfg = _config(repo)
    # the candidate-only gate: HEAD's tree (no C2) passes; the landed
    # tree (C2 present) fails with a path-bearing error line.
    cfg.tests.pre_continue = (
        r"""sh -c 'grep -q C2 f.py && { echo "f.py:1:1: error: C2 present" >&2; exit 2; }; true'""")
    client = CountingClient()
    report = run_candidate_rebase(
        cfg, repo, "main",
        resolution_engine=ResolutionEngine(cfg.model, client=client))
    events = _journal_events(report)
    types = [e.get("event_type") for e in events]
    assert "patch_map_transport_reverted" in types
    assert "patch_map_rescued" not in types
    rev = next(e for e in events
               if e.get("event_type") == "patch_map_transport_reverted")
    assert rev["payload"]["restored"] is True
    assert rev["payload"]["paths"] == ["f.py"]
    # the routing inverted: the resolver took the stop (the gather and
    # unit extraction ran AFTER the revert — the cascade was never
    # bypassed). Model spend is NOT the claim: the deterministic
    # test-gated side may resolve the unit without a model call.
    gather = [e.get("seq") for e in events
              if e.get("event_type") == "conflict_unit_extracted"]
    rev_seq = rev.get("seq")
    assert gather and rev_seq is not None
    assert rev_seq < gather[0]
    assert any(e.get("event_type") == "file_staged" for e in events)


def test_transport_lands_on_no_new_regression(tmp_path):
    """The semantics pin (the user's scope choice): a gate failing
    IDENTICALLY on the baseline and the landed tree is NO_NEW_REGRESSION
    — degraded evidence, the landing stands (the resolver could not win
    a tree that was already broken the same way)."""
    repo, head = _adjacent_conflict_repo(tmp_path, "nonew")
    cfg = _config(repo)
    cfg.tests.pre_continue = (
        r"""sh -c 'echo "f.py:1:1: error: always broken" >&2; exit 2'""")
    client = CountingClient()
    report = run_candidate_rebase(
        cfg, repo, "main",
        resolution_engine=ResolutionEngine(cfg.model, client=client))
    events = _journal_events(report)
    types = [e.get("event_type") for e in events]
    assert "patch_map_rescued" in types
    assert "patch_map_transport_reverted" not in types
    rescued = next(e for e in events
                   if e.get("event_type") == "patch_map_rescued")
    assert rescued["payload"]["gate"] == "pass"
    assert any(e.get("event_type") == "causal_gate_continue"
               for e in events)  # the degraded-evidence record


def test_transport_gate_field_records_the_pass(tmp_path):
    """The auditability field: an ordinary passing gate lands with
    gate=pass on the rescued event."""
    repo, head = _adjacent_conflict_repo(tmp_path, "gatefield")
    client = CountingClient()
    report = run_candidate_rebase(
        _config(repo), repo, "main",
        resolution_engine=ResolutionEngine(_config(repo).model,
                                           client=client))
    rescued = next(e for e in _journal_events(report)
                   if e.get("event_type") == "patch_map_rescued")
    assert rescued["payload"]["gate"] == "pass"


def test_transport_lands_when_gate_unavailable(tmp_path):
    """Fail-open on ABSENCE: no pre_continue command configured (and
    not required) — the landing stands, gate=unavailable."""
    repo, head = _adjacent_conflict_repo(tmp_path, "nogate")
    cfg = _config(repo)
    cfg.tests.required = False
    cfg.tests.pre_continue = None
    client = CountingClient()
    report = run_candidate_rebase(
        cfg, repo, "main",
        resolution_engine=ResolutionEngine(cfg.model, client=client))
    events = _journal_events(report)
    types = [e.get("event_type") for e in events]
    assert "patch_map_rescued" in types
    assert "patch_map_transport_reverted" not in types
    rescued = next(e for e in events
                   if e.get("event_type") == "patch_map_rescued")
    assert rescued["payload"]["gate"] == "unavailable"


def test_transport_lands_on_infra_shaped_failure(tmp_path):
    """Fail-open on INFRA: a command that cannot even run (unknown
    verdict, no diagnostics) abstains — the landing stands."""
    repo, head = _adjacent_conflict_repo(tmp_path, "infra")
    cfg = _config(repo)
    cfg.tests.pre_continue = "definitely-not-a-command-capybase-test"
    client = CountingClient()
    report = run_candidate_rebase(
        cfg, repo, "main",
        resolution_engine=ResolutionEngine(cfg.model, client=client))
    events = _journal_events(report)
    types = [e.get("event_type") for e in events]
    assert "patch_map_rescued" in types
    assert "patch_map_transport_reverted" not in types


def test_the_landing_gate_puts_the_whole_verdict_back():
    """The landing's own gate judges the landed tree. Its verdict must not
    leak into the next between-steps decision: all eight attributes go back
    to what the gate before the landing said — the error lines and the
    reason with them, which the five-key list this seat carried left
    describing the landing's own run."""
    from types import SimpleNamespace

    from capybase.patch_map.landing_gate import transport_landing_gate
    from capybase.test_execution import gate_stash
    from tests.gate_verdict import gate_said

    orch = SimpleNamespace(step=1, config=SimpleNamespace(
        tests=SimpleNamespace(pre_continue="true")))
    gate_said(orch, "f.py:1:1: error: the tree's own failure")
    entry = gate_stash(orch)

    def _run_tests(label, result, **kw):
        gate_said(orch, "f.py:9:9: error: the landing's own")
        for k in ("_last_gate_error_lines", "_last_gate_reason",
                  "_last_causal_delta", "_last_gate_cmd"):
            setattr(orch, k, None)
        orch._last_tests_compiler_indictment = False   # a passing gate
        return True
    orch._run_tests = _run_tests
    assert transport_landing_gate(orch, {"f.py": (1, 2, 3)}, ["f.py"]) == ("pass", "")
    assert gate_stash(orch) == entry


def test_planner_landing_reverts_too(tmp_path, monkeypatch):
    """The planner twin (the user's both-landings scope): with the
    transport env-off, the replay planner's OWN landing goes through
    the same gate — an introduced regression reverts it (its own
    event family) and defers to the resolver."""
    monkeypatch.setenv("CAPYBASE_PATCH_MAP_TRANSPORT", "0")
    repo, head = _adjacent_conflict_repo(tmp_path, "planrev")
    cfg = _config(repo)
    cfg.tests.pre_continue = (
        r"""sh -c 'grep -q C2 f.py && { echo "f.py:1:1: error: C2 present" >&2; exit 2; }; true'""")
    client = CountingClient()
    report = run_candidate_rebase(
        cfg, repo, "main",
        resolution_engine=ResolutionEngine(cfg.model, client=client))
    events = _journal_events(report)
    types = [e.get("event_type") for e in events]
    assert "replay_plan_landing_reverted" in types
    assert "replay_plan_rescued" not in types
    assert "patch_map_rescued" not in types
    # the resolver took the stop after the planner's revert
    gather = [e.get("seq") for e in events
              if e.get("event_type") == "conflict_unit_extracted"]
    rev = next(e for e in events
               if e.get("event_type") == "replay_plan_landing_reverted")
    assert gather and rev.get("seq") < gather[0]


def test_rr23_07_unmerged_snapshot_replays_under_z(tmp_path):
    """RR23-07 (fails pre-fix — live-confirmed on a real conflict: a
    path with a LITERAL NEWLINE round-tripped False): the stage
    records are CAPTURED by ls-files -z (raw, un-C-quoted paths — the
    only form in which a newline-bearing filename survives intact),
    but the replay joined them with newlines into a non-z
    update-index — the stream split mid-path and git rejected it.
    (The report's quotes-alone scenario does NOT reproduce on git
    2.53 — its index-info reader accepts paths not LEADING with a
    quote; the newline split is the structural defect.) Protocol
    parity now: -z capture, -z NUL-terminated replay."""
    import subprocess

    repo = tmp_path / "repo"
    repo.mkdir()

    def g(*a):
        return subprocess.run(["git", "-C", str(repo), *a],
                              capture_output=True, text=True)
    g("init", "-q", "-b", "main")
    g("config", "user.email", "t@t")
    g("config", "user.name", "t")
    f = repo / "docs" / "weird\nname.md"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text("base\n")
    g("add", ".")
    g("commit", "-qm", "base")
    g("checkout", "-q", "-b", "feat")
    f.write_text("feature\n")
    g("add", ".")
    g("commit", "-qm", "feat")
    g("checkout", "-q", "main")
    f.write_text("main\n")
    g("add", ".")
    g("commit", "-qm", "main")
    assert g("merge", "feat").returncode == 1
    from capybase.git_backend import GitBackend
    gb = GitBackend(repo)
    snap = gb.snapshot_unmerged()
    assert snap is not None and len(snap) == 1
    assert gb.restore_unmerged(snap) is True
    out = gb._run_ok(["ls-files", "-u", "-z"])
    stages = [x for x in out.split("\0") if x.strip()]
    assert len(stages) == 3
    # a quoted (no newline) path also round-trips (control)
    repo2 = tmp_path / "repo2"
    repo2.mkdir()

    def g2(*a):
        return subprocess.run(["git", "-C", str(repo2), *a],
                              capture_output=True, text=True)
    g2("init", "-q", "-b", "main")
    g2("config", "user.email", "t@t")
    g2("config", "user.name", "t")
    f2 = repo2 / 'test "quoted" file.md'
    f2.write_text("base\n")
    g2("add", ".")
    g2("commit", "-qm", "base")
    g2("checkout", "-q", "-b", "feat")
    f2.write_text("feature\n")
    g2("add", ".")
    g2("commit", "-qm", "feat")
    g2("checkout", "-q", "main")
    f2.write_text("main\n")
    g2("add", ".")
    g2("commit", "-qm", "main")
    assert g2("merge", "feat").returncode == 1
    gb2 = GitBackend(repo2)
    assert gb2.restore_unmerged(gb2.snapshot_unmerged()) is True
