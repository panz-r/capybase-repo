"""Tests for per-unit resolution loop guards (oversized prompt, side-probe
diagnostics, and stage-2 sibling publication)."""
from __future__ import annotations

import subprocess
from pathlib import Path
from types import SimpleNamespace as NS

from capybase.config import Config
from capybase.conflict_model import ConflictSide, ConflictUnit
from capybase.orchestrator import Orchestrator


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
