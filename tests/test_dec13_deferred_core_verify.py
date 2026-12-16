"""The deferred-core patch is verified before its candidate is accepted.

A structural resolution that left a mini-conflict's core open takes the
core's answer from the model and splices it into the resolved text. The
candidate was verified once, before the splice, and the accept record
paired the patched text with that verdict: the patched text had met only
a brace check and the identifier gate.
"""

from __future__ import annotations

import pytest

import capybase.structural_resolver as sr
from capybase.conflict_model import (
    SIDE_LABEL_BASE,
    SIDE_LABEL_CURRENT_UPSTREAM,
    SIDE_LABEL_REPLAYED,
    ConflictSide,
    ConflictUnit,
)
from capybase.config import Config
from capybase.orchestrator import Orchestrator
from capybase.structural_resolver import StructuralResolution


@pytest.fixture(autouse=True)
def _no_patch_map(monkeypatch):
    monkeypatch.setenv("CAPYBASE_PATCH_MAP", "0")


def _unit() -> ConflictUnit:
    text = "x = 1\n"
    def side(label):
        return ConflictSide(label=label, text=text)

    return ConflictUnit(
        session_id="s", step_index=1, path="app.py", language="python",
        unit_id="app.py:1:0", base=side(SIDE_LABEL_BASE),
        current=side(SIDE_LABEL_CURRENT_UPSTREAM),
        replayed=side(SIDE_LABEL_REPLAYED), original_worktree_text=text,
        marker_span=(1, 1),
        structural_metadata={"whole_file_sides": {
            "base": text, "current": text, "replayed": text}})


def _resolve(orch, monkeypatch, patched_text):
    """Drive the structural acceptance with a resolution whose core was
    left open; ``patched_text`` is what the core's answer splices in.
    Returns the outcome and the verifications the engine was asked for,
    as ``(text, fast_verify)`` in call order."""
    calls: list = []
    real = orch.verification.verify

    def spy(unit, cand, *args, **kwargs):
        calls.append((cand.resolved_text, kwargs.get("fast_verify")))
        return real(unit, cand, *args, **kwargs)

    monkeypatch.setattr(orch.verification, "verify", spy)
    monkeypatch.setattr(
        sr, "resolve_structurally",
        lambda unit, declines=None: StructuralResolution(
            rule="partial_disjoint_merge", text="x = 1\n",
            deferred_core=("x = 1\n", "x = 2\n", "x = 3\n"),
            deferred_core_offset=0))
    monkeypatch.setattr(orch, "_resolve_deferred_core",
                        lambda *a, **k: patched_text)
    return orch._try_structural_resolve(_unit()), calls


def _orch(repo) -> Orchestrator:
    cfg = Config()
    cfg.model.model = "fake"
    cfg.tests.required = False
    cfg.tests.pre_continue = "true"
    cfg.tests.final = "true"
    return Orchestrator(cfg, repo=str(repo), out=lambda *_a, **_k: None)


def test_a_patch_that_fails_verification_declines_the_candidate(repo, monkeypatch):
    """The text before the splice passes; the spliced text does not. The
    candidate was accepted with the broken text aboard."""
    outcome, calls = _resolve(_orch(repo), monkeypatch, "def broken(:\n")
    assert [c[0] for c in calls] == ["x = 1\n", "def broken(:\n"]
    assert outcome is None


def test_the_accept_record_carries_the_patched_texts_verdict(repo, monkeypatch):
    outcome, calls = _resolve(_orch(repo), monkeypatch, "y = 2\n")
    assert outcome is not None and outcome.accepted is not None
    assert outcome.accepted.resolved_text == "y = 2\n"
    # the splice is a model answer: it gets the full verification, and the
    # record pairs it with that verdict, not with the one before the splice
    assert calls == [("x = 1\n", False), ("y = 2\n", False)]
    assert outcome.validation.passed is True


def test_the_strictness_gate_judges_the_patched_text_too(repo, monkeypatch):
    """The strictness gate stood before the splice: it passed the text
    the deterministic rule produced and was not asked about the text the
    core's answer went into — a model's answer, which the gate exists to
    judge. The accept record then paired a mode decision with a verdict
    it never saw. The gate is asked again on the re-verified text, and a
    block declines the candidate as the first one does."""
    orch = _orch(repo)
    asked: list[str] = []

    def gate(unit, cand, validation, via):
        asked.append(cand.resolved_text)
        return "the patched text is refused" if cand.resolved_text == "y = 2\n" else ""

    monkeypatch.setattr(orch, "_strictness_blocks_pre_llm", gate)
    outcome, calls = _resolve(orch, monkeypatch, "y = 2\n")
    assert calls == [("x = 1\n", False), ("y = 2\n", False)]
    assert asked == ["x = 1\n", "y = 2\n"]      # once per text it judges
    assert outcome is None                      # the second ask blocks
