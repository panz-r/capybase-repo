"""Tests for per-unit resolution loop guards (oversized prompt, side-probe
diagnostics, and stage-2 sibling publication)."""
from __future__ import annotations

import subprocess
from pathlib import Path
from types import SimpleNamespace as NS

from capybase.config import Config
from capybase.conflict_model import ConflictSide, ConflictUnit
from capybase.orchestrator import Orchestrator



def _ccs(orch):
    """The C syntax validator among those the publication reaches."""
    return next(v for v in orch._sibling_composing_validators
                if v.name == "ccs_syntax")

def _init_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    for cmd in (
        ["init", "-q", "-b", "main"],
        ["config", "user.email", "t@t"],
        ["config", "user.name", "t"],
    ):
        subprocess.run(["git", "-C", str(repo), *cmd], check=True)
    (repo / "a.c").write_text("int x = 1;\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "a.c"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-qm", "init"], check=True)
    return repo


def test_post_construction_oversized_guard_runs_with_journal_disabled(tmp_path):
    """The post-construction oversized-prompt guard and decompose rescue
    must still run when journal.enabled / journal.store_prompts are False;
    only store_prompt calls are gated by those storage flags."""
    repo = _init_repo(tmp_path)
    cfg = Config()
    cfg.model.model = "fake"
    cfg.model.context_window = 8192
    cfg.journal.enabled = False
    cfg.journal.store_prompts = False
    cfg.future.enable_source_portfolio = False

    propose_calls = []
    store_prompt_calls = []

    class _FakeEngine:
        config = cfg.model

        def build_attempt_prompt(self, unit, context, **kw):
            # > 10K tokens and > 8192 window
            return ("word " * 12000, "v1", [])

        def propose(self, *a, **kw):
            propose_calls.append(1)
            raise AssertionError("propose() must not be called for an oversized prompt")

    orch = Orchestrator(cfg, repo=str(repo), resolution_engine=_FakeEngine())
    orch.step = 1
    orch.journal.store_prompt = lambda *a, **kw: store_prompt_calls.append(a)
    orch._accept_decomposed_resolve = lambda unit: None
    orch._try_structural_resolve = lambda unit: None
    orch._try_combination_search = lambda unit: None
    orch._try_test_gated_side = lambda unit: None
    orch._try_block_capture = lambda unit: None

    unit = ConflictUnit(
        session_id=orch.session_id,
        step_index=1,
        path="a.c",
        language="c",
        conflict_type="UU",
        unit_id="a.c:1:0",
        unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text="int x = 1;\n"),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text="int x = 2;\n"),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text="int x = 3;\n"),
        original_worktree_text="int x = 2;\n",
        marker_span=(0, 1),
    )

    outcome = orch._resolve_unit(unit)
    assert outcome.escalated is True
    assert "oversized prompt" in (outcome.reason or "")
    assert propose_calls == []
    assert store_prompt_calls == []


def test_the_post_construction_oversized_decline_is_in_the_ledger(tmp_path):
    """The pre-construction oversized decline — the essential tokens alone
    over the window — writes the attempt ledger's skip row for the model
    mechanism. The post-construction one, the built prompt over the
    window, wrote none: the ledger saw the mechanism considered and
    never its outcome."""
    repo = _init_repo(tmp_path)
    cfg = Config()
    cfg.model.model = "fake"
    cfg.model.context_window = 8192
    cfg.future.enable_source_portfolio = False

    class _FakeEngine:
        config = cfg.model

        def build_attempt_prompt(self, unit, context, **kw):
            return ("word " * 12000, "v1", [])

        def propose(self, *a, **kw):
            raise AssertionError("propose() must not be called for an oversized prompt")

    orch = Orchestrator(cfg, repo=str(repo), resolution_engine=_FakeEngine())
    orch.step = 1
    rows = []
    orch._record_resolution_attempt = lambda outcome, **kw: rows.append(kw)
    orch._accept_decomposed_resolve = lambda unit: None
    orch._try_structural_resolve = lambda unit: None
    orch._try_combination_search = lambda unit: None
    orch._try_test_gated_side = lambda unit: None
    orch._try_block_capture = lambda unit: None

    unit = ConflictUnit(
        session_id=orch.session_id, step_index=1, path="a.c",
        language="c", conflict_type="UU", unit_id="a.c:1:0",
        unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text="int x = 1;\n"),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text="int x = 2;\n"),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text="int x = 3;\n"),
        original_worktree_text="int x = 2;\n", marker_span=(0, 1),
    )
    outcome = orch._resolve_unit(unit)
    assert outcome.escalated is True and "oversized prompt" in outcome.reason
    llm_skips = [r for r in rows
                 if r.get("mechanism") == "llm" and r.get("decision") == "skip"]
    assert len(llm_skips) == 1, rows
    assert llm_skips[0]["reason"].startswith("oversized:"), llm_skips[0]


def test_declined_side_probe_diagnostics_do_not_skip_pre_llm_cascade(tmp_path):
    """When _try_test_gated_side declines and records _last_side_probe_failures,
    the remaining pre-LLM cascade (source_portfolio, oversized guard) must still
    run as a fresh resolve, and the diagnostics must still reach the LLM loop."""
    repo = _init_repo(tmp_path)
    cfg = Config()
    cfg.model.model = "fake"
    cfg.model.context_window = 0
    cfg.future.enable_source_portfolio = True

    seen = {"portfolio": 0, "oversized_guard": 0, "llm_failures": []}

    class _FakeEngine:
        config = cfg.model

        def build_attempt_prompt(self, unit, context, **kw):
            seen["llm_failures"].append(kw.get("failures"))
            return ("prompt", "v1", [])

        def propose(self, *a, **kw):
            from capybase.conflict_model import CandidateResolution
            return [CandidateResolution(
                candidate_id="c1",
                unit_id="a.c:1:0",
                model_name="fake",
                prompt_version="v1",
                resolved_text="",
                failure_kind="parse_failed",
                explanation="stop",
                parse_warnings=[],
                self_reported_confidence=0.0,
                provenance="model",
            )]

        propose_recovery = propose

    orch = Orchestrator(cfg, repo=str(repo), resolution_engine=_FakeEngine())
    orch.step = 1
    orch._try_structural_resolve = lambda unit: None
    orch._try_combination_search = lambda unit: None

    def fake_side_probe(unit):
        orch._last_side_probe_failures = ["a.c:1: error: side probe diag"]
        return None

    orch._try_test_gated_side = fake_side_probe
    orch._try_block_capture = lambda unit: None

    def fake_portfolio(unit):
        seen["portfolio"] += 1
        return None

    orch._try_source_candidate_portfolio = fake_portfolio
    orig_oversized = orch._llm_oversized_for_window

    def spy_oversized(unit):
        seen["oversized_guard"] += 1
        return orig_oversized(unit)

    orch._llm_oversized_for_window = spy_oversized

    unit = ConflictUnit(
        session_id=orch.session_id,
        step_index=1,
        path="a.c",
        language="c",
        conflict_type="UU",
        unit_id="a.c:1:0",
        unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text="int x = 1;\n"),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text="int x = 2;\n"),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text="int x = 3;\n"),
        original_worktree_text="int x = 2;\n",
        marker_span=(0, 1),
    )

    orch._resolve_unit(unit, max_retries=0)
    assert seen["portfolio"] == 1
    assert seen["oversized_guard"] == 1
    assert seen["llm_failures"][0] == ["a.c:1: error: side probe diag"]


def test_sibling_publication_keeps_deletions_and_covers_ordered_splice(tmp_path):
    """_publish_sibling_resolutions must include siblings accepted as
    deletions (resolved_text == '') and stay active across _try_ordered_splice
    in _resolve_unit_loop, clearing only in its finally block."""
    from capybase.conflict_model import CandidateResolution
    from capybase.unit_outcomes import UnitOutcome

    repo = _init_repo(tmp_path)
    cfg = Config()
    cfg.model.model = "fake"
    orch = Orchestrator(cfg, repo=str(repo), resolution_engine=None)
    orch.step = 1

    u0 = ConflictUnit(
        session_id=orch.session_id,
        step_index=1,
        path="a.c",
        language="c",
        conflict_type="UU",
        unit_id="a.c:1:0",
        unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text="int old;\n"),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text="int old;\n"),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=""),
        original_worktree_text="int old;\n",
        marker_span=(0, 3),
    )
    u1 = ConflictUnit(
        session_id=orch.session_id,
        step_index=1,
        path="a.c",
        language="c",
        conflict_type="UU",
        unit_id="a.c:1:1",
        unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text="int x = 1;\n"),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text="int x = 2;\n"),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text="int x = 3;\n"),
        original_worktree_text="int x = 2;\n",
        marker_span=(5, 8),
    )
    deleted_cand = CandidateResolution(
        candidate_id="c0",
        unit_id=u0.unit_id,
        model_name="structural",
        prompt_version="v1",
        resolved_text="",
        provenance="delete_side",
    )
    orch._step_accepted_by_path = {"a.c": [(u0, deleted_cand)]}

    # Verify deletion sibling "" is published directly
    orch._publish_sibling_resolutions(u1)
    assert _ccs(orch)._sibling_resolutions == {
        "path": "a.c",
        "spans": {(0, 3): ""},
    }
    orch._publish_sibling_resolutions(None)
    assert _ccs(orch)._sibling_resolutions is None

    # Verify sibling publication stays live across real _resolve_unit_core into _try_ordered_splice
    seen_during_splice = []
    orch._resolve_unit_core_inner = lambda u, **kw: UnitOutcome(unit=u, escalated=True)

    def spy_ordered_splice(u):
        seen_during_splice.append(_ccs(orch)._sibling_resolutions)
        return None

    orch._try_ordered_splice = spy_ordered_splice
    orch._resolve_unit_loop(u1)
    assert seen_during_splice == [{"path": "a.c", "spans": {(0, 3): ""}}]
    assert _ccs(orch)._sibling_resolutions is None


