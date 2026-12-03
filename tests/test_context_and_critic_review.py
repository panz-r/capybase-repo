"""Tests for context canonicalization, window budget, Phase-2 critic
structural participation, and JSON null resolved_text handling."""
from __future__ import annotations

from types import SimpleNamespace

from capybase.conflict_model import CandidateResolution, ConflictSide, ConflictUnit
from capybase.context_builder import SharedBuilderCore, canonicalize_context


def test_canonicalize_context_keeps_multiline_string_and_drops_following_comment():
    """canonicalize_context must use line-preserving blank_strings so a
    multi-line docstring does not shift line indices, drop docstring lines,
    or preserve comments below it."""
    src = (
        "a = 1\n"
        '"""\n'
        "l1\n"
        "# inside docstring\n"
        "l2\n"
        '"""\n'
        "# real comment\n"
        "b = 2\n"
    )
    out = canonicalize_context(src, language="python")
    assert "l1" in out
    assert "# inside docstring" in out
    assert "l2" in out
    assert "# real comment" not in out
    assert "b = 2" in out


def test_window_budget_respects_explicit_zero_completion_reserve():
    """SharedBuilderCore.window_budget delegates to TokenBudget.from_config so
    completion_reserve=0 yields the full context_window rather than subtracting
    a 1024 fallback."""
    assert SharedBuilderCore.window_budget(
        SimpleNamespace(context_window=8192, completion_reserve=0)
    ) == 8192
    assert SharedBuilderCore.window_budget(
        SimpleNamespace(context_window=8192, completion_reserve=512)
    ) == 7680
    assert SharedBuilderCore.window_budget(
        SimpleNamespace(context_window=0, completion_reserve=0)
    ) == 0


def test_verifier_reassessment_skips_ast_disproof_when_structural_did_not_participate(
    verifier_critic_enabled,
):
    """For non-structural languages (e.g. C), DeterministicPreservation pins
    ratios to 1.0 with structural_participated=False. The reassessment prompt
    must not claim AST mathematical disproof, and VerifierModelValidator must
    not trigger Phase-2 reflection from those placeholder ratios."""
    from capybase.config import ValidationConfig
    from capybase.resolution_engine import (
        _deterministic_preservation,
        build_verifier_reassessment_prompt,
    )
    from capybase.verification import VerificationContext, VerifierModelValidator

    unit = ConflictUnit(
        session_id="s", step_index=1, path="src/f.c", language="c",
        conflict_type="UU", unit_id="src/f.c:1:0",
        base=ConflictSide(label="BASE", text="int a = 1;\n"),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text="int a = 1;\nint b = 2;\n"),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text="int a = 1;\nint c = 3;\n"),
        original_worktree_text="", marker_span=(0, 4),
    )
    cand = CandidateResolution(
        candidate_id="c1", unit_id=unit.unit_id, model_name="m",
        resolved_text="int a = 1;\nint b = 2;\n",
        prompt_version="v", provenance="plain_llm",
    )
    dp = _deterministic_preservation(
        unit, cand, unit.current.text, unit.replayed.text, unit.base.text,
    )
    assert dp is not None and dp.structural_participated is False
    prompt = build_verifier_reassessment_prompt(
        unit, cand, {"preserves_current": True, "preserves_replayed": False}, dp,
    )
    assert "AST mathematically disproves" not in prompt
    assert "Deterministic preservation ratios" not in prompt

    # VerifierModelValidator must not invoke _reassess on placeholder 1.0 ratios.
    reassess_calls: list[int] = []
    _resp = SimpleNamespace(
        text='{"preserves_current": true, "preserves_replayed": false, "confidence": 0.9, "reason": "dropped c"}',
    )
    client = SimpleNamespace(
        complete=lambda *a, **k: _resp,
        complete_json=lambda *a, **k: _resp,
        model="m",
    )
    val = VerifierModelValidator(client=client)
    val._reassess = lambda *a, **k: reassess_calls.append(1) or True
    cfg = ValidationConfig(
        llm_critic=True,
        enable_verifier_guardrail=True,
        enable_verifier_reflection=True,
    )
    res = val.verify(VerificationContext(unit=unit, candidate=cand, config=cfg))
    assert not res.passed
    assert reassess_calls == []


def test_json_null_resolved_text_is_treated_as_empty_not_literal_none():
    """A JSON reply with {"needs_human": true, "resolved_text": null} must
    trip the parsed-empty guard rather than shipping the 4-char string 'None'."""
    from capybase.adapters.llm_openai import LLMResponse
    from capybase.config import ModelConfig
    from capybase.resolution_engine import ResolutionEngine

    unit = ConflictUnit(
        session_id="s", step_index=1, path="src/f.c", language="c",
        conflict_type="UU", unit_id="src/f.c:1:0",
        base=ConflictSide(label="BASE", text="int a = 1;\n"),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text="int a = 2;\n"),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text="int a = 3;\n"),
        original_worktree_text="", marker_span=(0, 4),
    )
    eng = ResolutionEngine(ModelConfig(model="fake"), client=SimpleNamespace())
    resp = LLMResponse(
        text='{"needs_human": true, "resolved_text": null, "explanation": "unsure"}',
        finish_reason="stop",
    )
    cand = eng._candidate_from_response(unit, "v1", resp)
    assert cand.failure_kind == "empty"
    assert cand.resolved_text == ""


def test_normalize_model_nbsp_folds_artifacts_and_preserves_original_nbsp():
    """Model-emitted U+00A0 is folded to ASCII space when the reference
    buffer has no U+00A0 (in _candidate_from_response and apply_replacements),
    while files that legitimately contain U+00A0 stay untouched."""
    from capybase.adapters.llm_openai import LLMResponse
    from capybase.adapters.parsers import normalize_model_nbsp
    from capybase.config import ModelConfig
    from capybase.context_builder import MergeContextBuilder
    from capybase.resolution_engine import ResolutionEngine

    assert normalize_model_nbsp("\u00a0\u00a0return 1;", "int f() {\n}") == "  return 1;"
    assert normalize_model_nbsp(
        'const char *s = "\u00a0";', 'const char *s = "\u00a0";'
    ) == 'const char *s = "\u00a0";'

    # apply_replacements folds U+00A0 when composed_buffer has none.
    spliced = MergeContextBuilder.apply_replacements(
        "int f() {\n    return 0;\n}\n", [(1, 1)], {1: "\u00a0\u00a0return 1;"},
    )
    assert spliced is not None and "\u00a0" not in spliced and "  return 1;" in spliced

    # _candidate_from_response folds U+00A0 when original_worktree_text has none.
    unit = ConflictUnit(
        session_id="s", step_index=1, path="src/f.c", language="c",
        conflict_type="UU", unit_id="src/f.c:1:0",
        base=ConflictSide(label="BASE", text="int a = 1;\n"),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text="int a = 2;\n"),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text="int a = 3;\n"),
        original_worktree_text="int a = 1;\n", marker_span=(0, 0),
    )
    eng = ResolutionEngine(ModelConfig(model="fake"), client=SimpleNamespace())
    resp = LLMResponse(
        text='{"resolved_text": "\\u00a0\\u00a0int a = 4;\\n", "needs_human": false}',
        finish_reason="stop",
    )
    cand = eng._candidate_from_response(unit, "v1", resp)
    assert cand.resolved_text == "  int a = 4;\n"
