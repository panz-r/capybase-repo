"""Two-phase critic guardrail: deterministic anchor + show-your-work reflection.

The verifier-model critic can return high-confidence false positives — claiming
a side's intent was dropped when the deterministic validators prove both sides
are preserved at ratio 1.0. This three-layer guardrail fixes that:

- Phase 1: inject the deterministic preservation math into the critic's initial
  prompt (SYSTEM ASSERTION) so it doesn't hallucinate drops.
- Phase 3: hard suppress when coverage is unanimously perfect (the backstop).
- Phase 2: show-your-work reflection — a second call demanding the critic quote
  the exact missing snippet, verified programmatically (substring match).

Tests use a fake LLM client recording call count + returning scripted verdicts.
"""

from __future__ import annotations

import re

import pytest

from capybase.conflict_model import (
    ConflictSide,
    ConflictUnit,
    ContextBundle,
)
from capybase.adapters.llm_openai import LLMResponse
from capybase.resolution_engine import (
    DeterministicPreservation,
    _deterministic_assertion_block,
    _deterministic_preservation,
    build_verifier_prompt,
    build_verifier_reassessment_prompt,
)
from capybase.verification import (
    VerificationContext,
    VerifierModelValidator,
)
from capybase.config import ValidationConfig


# Opt IN to the real verifier critic (the autouse _isolate_verifier_critic
# conftest fixture replaces verify() with a no-op; these tests need the real
# implementation to exercise the guardrail phases).
pytestmark = pytest.mark.usefixtures("verifier_critic_enabled")


# ---------------------------------------------------------------------------
# Fakes + fixtures
# ---------------------------------------------------------------------------


class _FakeClient:
    """Records calls; returns scripted verdict JSON per call index."""

    def __init__(self, responses: list[str]):
        self.responses = list(responses)
        self.calls: list[list[dict]] = []

    def complete(self, messages, *, model, temperature, max_tokens, json_mode):
        self.calls.append(list(messages))
        idx = len(self.calls) - 1
        text = self.responses[idx] if idx < len(self.responses) else self.responses[-1]
        return LLMResponse(text=text)


def _unit(*, base="", current="", replayed="", resolved="", language="python"):
    return ConflictUnit(
        session_id="s", step_index=0, path="a.py", language=language,
        conflict_type="UU", unit_id="u", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=base),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=current),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=replayed),
        original_worktree_text=base, marker_span=(0, 0),
    )


def _candidate(resolved=""):
    from capybase.conflict_model import CandidateResolution

    return CandidateResolution(
        candidate_id="c", unit_id="u", model_name="m",
        prompt_version="resolve_text_block.v1", resolved_text=resolved,
    )


def _verify(client, unit, candidate, *, cfg=None):
    cfg = cfg or ValidationConfig()
    v = VerifierModelValidator(client)
    ctx = VerificationContext(unit=unit, candidate=candidate, config=cfg)
    return v.verify(ctx)


_VERDICT_DROPS_REPLAYED = (
    '```json\n{"preserves_current": true, "preserves_replayed": false, '
    '"reason": "drops timeout_ms", "confidence": 1.0}\n```'
)
_VERDICT_PRESERVES_BOTH = (
    '```json\n{"preserves_current": true, "preserves_replayed": true, '
    '"reason": "ok", "confidence": 0.9}\n```'
)


# ---------------------------------------------------------------------------
# Phase 1: deterministic assertion in the prompt
# ---------------------------------------------------------------------------


def test_assertion_block_directive_when_unanimous():
    dp = DeterministicPreservation(
        cur_ratio=1.0, rep_ratio=1.0,
        dropped_cur_additions=False, dropped_replayed_additions=False,
        cur_dropped_names=[], rep_dropped_names=[],
        # LAW-MOVED (RR57-80): the directive requires structural
        # participation — pinned-1.0 ratios without the entity math
        # are not unanimous (the directive and the guardrail squash
        # cannot ride the token check alone).
        structural_participated=True,
    )
    block = _deterministic_assertion_block(dp)
    assert "SYSTEM ASSERTION" in block
    assert "MUST NOT flag missing additions" in block
    assert "1.00" in block


def test_assertion_block_pointer_when_imperfect():
    dp = DeterministicPreservation(
        cur_ratio=1.0, rep_ratio=0.5,
        dropped_cur_additions=False, dropped_replayed_additions=True,
        cur_dropped_names=[], rep_dropped_names=["load_config"],
    )
    block = _deterministic_assertion_block(dp)
    assert "GENUINE gaps" in block
    assert "load_config" in block
    assert "MUST NOT flag" not in block  # not directive when imperfect


def test_build_verifier_prompt_contains_assertion():
    unit = _unit(
        base="def f():\n    x = 1\n",
        current="def f():\n    x = 1\n    y = 2\n",
        replayed="def f():\n    x = 1\n    z = 3\n",
        resolved="def f():\n    x = 1\n    y = 2\n    z = 3\n",
    )
    cand = _candidate(resolved="def f():\n    x = 1\n    y = 2\n    z = 3\n")
    ctx = ContextBundle(primary_text="x")
    prompt = build_verifier_prompt(unit, cand, ctx)
    assert "SYSTEM ASSERTION" in prompt
    assert "MUST NOT flag missing additions" in prompt  # unanimous (both sides present)


def test_build_verifier_prompt_assertion_disabled():
    unit = _unit(base="x=1", current="x=1\ny=2", replayed="x=1\nz=3", resolved="x=1\ny=2\nz=3")
    cand = _candidate(resolved="x=1\ny=2\nz=3")
    ctx = ContextBundle(primary_text="x")
    prompt = build_verifier_prompt(unit, cand, ctx, assertion_enabled=False)
    assert "SYSTEM ASSERTION" not in prompt


# ---------------------------------------------------------------------------
# Phase 3: hard suppress (unanimous deterministic)
# ---------------------------------------------------------------------------


def test_phase3_hard_suppress_when_unanimous():
    """Critic flags replayed + both ratios 1.0 + no drops → suppressed, 1 call."""
    unit = _unit(
        base="def f():\n    x = 1\n",
        current="def f():\n    x = 1\n    y = 2\n",   # adds y
        replayed="def f():\n    x = 1\n    z = 3\n",  # adds z
        resolved="def f():\n    x = 1\n    y = 2\n    z = 3\n",  # both present
    )
    cand = _candidate(resolved="def f():\n    x = 1\n    y = 2\n    z = 3\n")
    client = _FakeClient([_VERDICT_DROPS_REPLAYED])  # critic wrongly flags
    res = _verify(client, unit, cand)
    assert res.passed is True  # suppressed
    assert res.features["verifier_guardrail_suppressed"] is True
    assert "unanimous" in res.features["verifier_guardrail_reason"]  # type: ignore
    assert len(client.calls) == 1  # no reassessment call (Phase 3 is zero-call)


def test_phase3_no_suppress_when_coverage_imperfect():
    """Critic flags + a real drop (ratio < 1.0) → no hard suppress."""
    unit = _unit(
        base="def f():\n    x = 1\n",
        current="def f():\n    x = 1\n    y = 2\n",
        replayed="def f():\n    x = 1\n    z = 3\n",
        resolved="def f():\n    x = 1\n    y = 2\n",  # z genuinely dropped
    )
    cand = _candidate(resolved="def f():\n    x = 1\n    y = 2\n")
    # Coverage imperfect → Phase 2 fires (need a reassessment response).
    client = _FakeClient([
        _VERDICT_DROPS_REPLAYED,
        '{"original_verdict_accurate": true, "reasoning": "z missing", '
        '"evidence_snippet": "z = 3"}',
    ])
    res = _verify(client, unit, cand)
    assert res.passed is False  # not suppressed — critic is right
    assert res.features["verifier_guardrail_suppressed"] is False


# ---------------------------------------------------------------------------
# Phase 2: show-your-work reflection
# ---------------------------------------------------------------------------


def test_phase2_revoke_on_null_evidence():
    """Critic flags + imperfect coverage + reassessment returns null evidence → squash."""
    # Construct a case where token-level coverage is imperfect (so Phase 3 doesn't fire)
    # but a side's distinctive token is absent — yet the reassessment can't ground it.
    # Uses real code (not comments) so the token check detects the drop — a
    # comment-only difference is no longer a drop after the r43 comment-blanking
    # fix to _deterministic_preservation.
    unit = _unit(
        base="def f():\n    x = 1\n",
        current="def f():\n    x = 1\n    y = 2\n",
        replayed="def f():\n    x = 1\n    z = 3\n",
        resolved="def f():\n    x = 1\n    y = 2\n",  # z = 3 absent
    )
    cand = _candidate(resolved="def f():\n    x = 1\n    y = 2\n")
    client = _FakeClient([
        _VERDICT_DROPS_REPLAYED,
        '{"original_verdict_accurate": false, "reasoning": "cant find it", '
        '"evidence_snippet": null}',
    ])
    res = _verify(client, unit, cand)
    assert res.passed is True  # squashed
    assert res.features["verifier_reassessed"] is True
    assert res.features["verifier_reassessment_outcome"] == "revoke"
    assert len(client.calls) == 2


def test_phase2_revoke_on_fabricated_evidence():
    """Evidence not a substring of any side/resolved → fabricated → squash."""
    unit = _unit(
        base="def f():\n    x = 1\n",
        current="def f():\n    x = 1\n    y = 2\n",
        replayed="def f():\n    x = 1\n    z = 3\n",
        resolved="def f():\n    x = 1\n    y = 2\n",  # z = 3 absent
    )
    cand = _candidate(resolved="def f():\n    x = 1\n    y = 2\n")
    client = _FakeClient([
        _VERDICT_DROPS_REPLAYED,
        '{"original_verdict_accurate": true, "reasoning": "missing", '
        '"evidence_snippet": "this string does not exist anywhere"}',  # fabricated
    ])
    res = _verify(client, unit, cand)
    assert res.passed is True  # squashed (fabricated)
    assert res.features["verifier_reassessment_outcome"] == "revoke"


def test_phase2_hold_on_grounded_evidence():
    """Evidence is a verbatim substring of a genuinely-absent side → stand."""
    unit = _unit(
        base="def f():\n    x = 1\n",
        current="def f():\n    x = 1\n    y = 2\n",
        replayed="def f():\n    x = 1\n    z = 3\n",
        resolved="def f():\n    x = 1\n    y = 2\n",  # z = 3 genuinely absent
    )
    cand = _candidate(resolved="def f():\n    x = 1\n    y = 2\n")
    client = _FakeClient([
        _VERDICT_DROPS_REPLAYED,
        '{"original_verdict_accurate": true, "reasoning": "z missing", '
        '"evidence_snippet": "z = 3"}',  # verbatim from replayed, absent from resolved
    ])
    res = _verify(client, unit, cand)
    assert res.passed is False  # stands — critic is right
    assert res.features["verifier_reassessment_outcome"] == "hold"


def test_phase2_revoke_on_evidence_only_the_base_carries():
    """The reflection's prompt shows the two sides and asks for text copied
    from one of them. A line only the base carries was dropped by both
    sides, so a resolution that leaves it out is faithful to both: a drop
    claim that cites it is not grounded, and the flag is revoked."""
    unit = _unit(
        base="def f():\n    x = 1\n    old = 0\n",
        current="def f():\n    x = 1\n    y = 2\n",
        replayed="def f():\n    x = 1\n    z = 3\n",
        resolved="def f():\n    x = 1\n    y = 2\n",
    )
    cand = _candidate(resolved="def f():\n    x = 1\n    y = 2\n")
    client = _FakeClient([
        _VERDICT_DROPS_REPLAYED,
        '{"original_verdict_accurate": true, "reasoning": "old missing", '
        '"evidence_snippet": "old = 0"}',  # only the base carries it
    ])
    res = _verify(client, unit, cand)
    assert res.passed is True  # revoked — no side's text grounds the claim
    assert res.features["verifier_reassessment_outcome"] == "revoke"


def test_phase2_revoke_when_evidence_actually_present():
    """Evidence is present in the resolved text → critic is wrong → squash."""
    unit = _unit(
        base="def f():\n    x = 1\n",
        current="def f():\n    x = 1\n    y = 2\n",
        replayed="def f():\n    x = 1\n    z = 3\n",
        resolved="def f():\n    x = 1\n    y = 2\n    z = 3\n",  # both present
    )
    cand = _candidate(resolved="def f():\n    x = 1\n    y = 2\n    z = 3\n")
    # Note: this case would hit Phase 3 (unanimous) first. To isolate Phase 2,
    # disable the guardrail so only reflection runs.
    cfg = ValidationConfig()
    cfg.enable_verifier_guardrail = False
    client = _FakeClient([
        _VERDICT_DROPS_REPLAYED,
        '{"original_verdict_accurate": true, "reasoning": "z missing", '
        '"evidence_snippet": "z = 3"}',  # present in resolved → critic wrong
    ])
    res = _verify(client, unit, cand, cfg=cfg)
    assert res.passed is True  # squashed (evidence is actually present)
    assert res.features["verifier_reassessment_outcome"] == "revoke"


def test_phase2_skipped_below_coverage_floor():
    """Min ratio < floor → no reflection, original verdict stands.

    Uses function-level entities so ``preservation_coverage`` computes a real
    ratio (module-level assignments aren't enumerated, so they'd default to 1.0).
    """
    base = "def base_fn():\n    return 0\n"
    # Replay side adds two functions; resolution drops both → ratio 0.0.
    replayed = base + "def alpha():\n    return 1\n\ndef beta():\n    return 2\n"
    current = base + "def gamma():\n    return 3\n"
    resolved = base + "def gamma():\n    return 3\n"  # alpha + beta dropped
    unit = _unit(base=base, current=current, replayed=replayed, resolved=resolved)
    cand = _candidate(resolved=resolved)
    client = _FakeClient([_VERDICT_DROPS_REPLAYED])
    res = _verify(client, unit, cand)
    assert res.passed is False
    assert res.features["verifier_reassessed"] is False
    assert len(client.calls) == 1  # no reassessment


# ---------------------------------------------------------------------------
# Toggles off (regression guards)
# ---------------------------------------------------------------------------


def test_guardrail_disabled_no_suppress():
    unit = _unit(
        base="def f():\n    x = 1\n",
        current="def f():\n    x = 1\n    y = 2\n",
        replayed="def f():\n    x = 1\n    z = 3\n",
        resolved="def f():\n    x = 1\n    y = 2\n    z = 3\n",
    )
    cand = _candidate(resolved="def f():\n    x = 1\n    y = 2\n    z = 3\n")
    cfg = ValidationConfig()
    cfg.enable_verifier_guardrail = False
    cfg.enable_verifier_reflection = False  # isolate: no suppression at all
    client = _FakeClient([_VERDICT_DROPS_REPLAYED])
    res = _verify(client, unit, cand, cfg=cfg)
    assert res.passed is False  # not suppressed
    assert res.features["verifier_guardrail_suppressed"] is False
    # RR48-33: the guardrail-OFF single-call law — no flag/reassess
    # second call when both toggles are off (exactly one critic consult)
    assert len(client.calls) == 1, len(client.calls)


def test_reflection_disabled_no_reassessment():
    unit = _unit(
        base="def f():\n    x = 1\n",
        current="def f():\n    x = 1\n    y = 2\n",
        replayed="def f():\n    x = 1\n    z = 3\n",
        resolved="def f():\n    x = 1\n    y = 2\n",  # z = 3 absent
    )
    cand = _candidate(resolved="def f():\n    x = 1\n    y = 2\n")
    cfg = ValidationConfig()
    cfg.enable_verifier_reflection = False
    client = _FakeClient([_VERDICT_DROPS_REPLAYED])
    res = _verify(client, unit, cand, cfg=cfg)
    assert res.passed is False  # stands (no reflection to revoke)
    assert res.features["verifier_reassessed"] is False
    assert len(client.calls) == 1


# ---------------------------------------------------------------------------
# Telemetry
# ---------------------------------------------------------------------------


def test_telemetry_features_set_on_suppress():
    unit = _unit(
        base="def f():\n    x = 1\n",
        current="def f():\n    x = 1\n    y = 2\n",
        replayed="def f():\n    x = 1\n    z = 3\n",
        resolved="def f():\n    x = 1\n    y = 2\n    z = 3\n",
    )
    cand = _candidate(resolved="def f():\n    x = 1\n    y = 2\n    z = 3\n")
    client = _FakeClient([_VERDICT_DROPS_REPLAYED])
    res = _verify(client, unit, cand)
    assert res.features["verifier_guardrail_suppressed"] is True
    assert res.features["verifier_reassessed"] is False
    assert res.features["verifier_reassessment_outcome"] == ""


# ---------------------------------------------------------------------------
# Preserves-both verdict (no guardrail needed)
# ---------------------------------------------------------------------------


def test_preserves_both_no_guardrail_fires():
    unit = _unit(
        base="def f():\n    x = 1\n",
        current="def f():\n    x = 1\n    y = 2\n",
        replayed="def f():\n    x = 1\n    z = 3\n",
        resolved="def f():\n    x = 1\n    y = 2\n    z = 3\n",
    )
    cand = _candidate(resolved="def f():\n    x = 1\n    y = 2\n    z = 3\n")
    client = _FakeClient([_VERDICT_PRESERVES_BOTH])
    res = _verify(client, unit, cand)
    assert res.passed is True
    assert res.features["verifier_guardrail_suppressed"] is False
    assert len(client.calls) == 1


# ---------------------------------------------------------------------------
# Round 43 — _deterministic_preservation comment-blanking
# ---------------------------------------------------------------------------


def test_r43_deterministic_preservation_blanks_comments():
    """r43 (HIGH): ``_deterministic_preservation._toks`` used raw
    ``re.findall(r'\\w+')`` with no comment/string blanking. A token that
    survived only inside a comment (e.g. a side's added ``validate`` call that
    the merge COMMENTED OUT: ``# validate(x)``) was found in the merged text →
    ``dropped_replayed_additions=False`` → ``unanimous=True`` → the Phase 3
    critic guardrail suppressed a CORRECT critic flag (silent wrong accept of a
    dropped safety check). Now blanks comments/strings first."""
    from capybase.conflict_model import ConflictUnit, ConflictSide
    unit = ConflictUnit(
        session_id="s", step_index=1, path="app.py", language="python",
        conflict_type="UU", unit_id="u", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text="def f():\n    pass\n"),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text="def f():\n    pass\n"),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text="def f():\n    validate(x)\n"),
        original_worktree_text="", marker_span=None,
    )
    cand = _candidate(resolved="def f():\n    # validate(x)\n")
    dp = _deterministic_preservation(
        unit, cand,
        cur_lines="def f():\n    pass\n",
        rep_lines="def f():\n    validate(x)\n",
        base_lines="def f():\n    pass\n",
    )
    # ``validate`` was replayed's real addition; the merge commented it out (a
    # genuine drop). The token check must detect the drop (not find ``validate``
    # in the comment), so unanimous=False and the critic flag is NOT suppressed.
    assert dp.dropped_replayed_additions is True, (
        f"comment-leak → dropped_replayed_additions=False (critic false-suppressed): "
        f"dp={dp}"
    )
    assert dp.unanimous is False


def test_rr_n07_deterministic_preservation_family_a():
    """RR-N-07: the r43 shape in RUST — the old language-omitted blanking
    rode the Family-B default, so ``// validate(x)`` was NOT blanked, the
    token leaked, ``dropped_replayed_additions`` read False, and the
    Phase 3 critic guardrail suppressed the correct flag."""
    from capybase.conflict_model import ConflictUnit, ConflictSide
    unit = ConflictUnit(
        session_id="s", step_index=1, path="src/lib.rs", language="rust",
        conflict_type="UU", unit_id="u", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text="fn f() {\n    ();\n}\n"),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text="fn f() {\n    ();\n}\n"),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text="fn f() {\n    validate(x);\n}\n"),
        original_worktree_text="", marker_span=None,
    )
    cand = _candidate(resolved="fn f() {\n    // validate(x);\n}\n")
    dp = _deterministic_preservation(
        unit, cand,
        cur_lines="fn f() {\n    ();\n}\n",
        rep_lines="fn f() {\n    validate(x);\n}\n",
        base_lines="fn f() {\n    ();\n}\n",
    )
    assert dp.dropped_replayed_additions is True, (
        f"// comment leak → critic false-suppressed: dp={dp}"
    )
    assert dp.unanimous is False


# ---------------------------------------------------------------------------
# S28-77: deterministic candidates never reach the critic (model-when-needed)
# ---------------------------------------------------------------------------


def test_deterministic_provenance_skips_the_critic_without_a_call():
    """A deterministic candidate is the cascade's deliberate answer — a
    pristine side-take drops the other side BY DEFINITION, so the
    intent-preservation judge has nothing to add. The critic must not bill
    a model call for it (the harvest's block-capture census and the
    side-take mechanisms are exactly this shape)."""
    unit = _unit(
        base="def f():\n    x = 1\n",
        current="def f():\n    x = 1\n    y = 2\n",
        replayed="def f():\n    x = 1\n    z = 3\n",
        resolved="def f():\n    x = 1\n    y = 2\n",  # a current_only take
    )
    cand = _candidate(resolved="def f():\n    x = 1\n    y = 2\n")
    cand.provenance = "deterministic_source_current_only"
    client = _FakeClient([_VERDICT_DROPS_REPLAYED])  # would flag the take
    res = _verify(client, unit, cand)
    assert res.passed is True
    assert len(client.calls) == 0, (
        "the critic must not make a model call on a deterministic candidate")
    assert res.features["verifier_checked"] is False
    assert "deterministic" in (res.message or "")


def test_model_candidates_still_reach_the_critic():
    """Direction 2: a non-deterministic (LLM) candidate still gets judged —
    the skip must not leak to the candidates the critic exists for."""
    unit = _unit(
        base="def f():\n    x = 1\n",
        current="def f():\n    x = 1\n    y = 2\n",
        replayed="def f():\n    x = 1\n    z = 3\n",
        resolved="def f():\n    x = 1\n    y = 2\n",
    )
    cand = _candidate(resolved="def f():\n    x = 1\n    y = 2\n")
    cand.provenance = "plain_llm"
    client = _FakeClient([_VERDICT_DROPS_REPLAYED])
    res = _verify(client, unit, cand)
    # RR48-33: the exact count (the old >= 1 admitted the reassess
    # machinery silently vanishing) — this fixture makes exactly two
    # calls: the flag pass and the reassess
    assert len(client.calls) == 2, (
        "an LLM candidate must be judged by the critic (flag + "
        "reassess)", len(client.calls))


# ---------------------------------------------------------------------------
# The window's law: the reply budget, and a prompt that cannot stand
# ---------------------------------------------------------------------------


class _BudgetClient(_FakeClient):
    """Records each call's reply budget beside its messages."""

    def __init__(self, responses: list[str]):
        super().__init__(responses)
        self.budgets: list[int] = []

    def complete(self, messages, *, model, temperature, max_tokens, json_mode):
        self.budgets.append(max_tokens)
        return super().complete(messages, model=model, temperature=temperature,
                                max_tokens=max_tokens, json_mode=json_mode)


def _critic(unit, cand, client, **kw):
    """``(validator, context)`` for a direct critic call."""
    v = VerifierModelValidator(client, **kw)
    return v, VerificationContext(unit=unit, candidate=cand,
                                  config=ValidationConfig())


def _sized(units_of_x: int):
    big = "def f():\n" + "    x = 1\n" * units_of_x
    unit = _unit(base="def f():\n", current=big, replayed=big + "    z = 3\n",
                 resolved=big)
    cand = _candidate(resolved=big)
    cand.provenance = "plain_llm"
    return unit, cand


def test_the_critics_calls_cap_their_reply_budget_by_the_window():
    """The critic's two calls — the verdict and the reassessment — passed
    the model's configured maximum as the reply budget, alone. The run
    loop's seats cap the same number by what the window leaves: a server
    that holds a budget to the window refuses the uncapped maximum, the
    call fails, and the critic degrades on every candidate. With a window
    configured, the critic's budget is the configured maximum capped by
    what that window leaves the reply, as theirs."""
    from capybase.conflict_model import estimate_tokens
    unit, cand = _sized(200)
    client = _BudgetClient([
        _VERDICT_DROPS_REPLAYED,
        '{"original_verdict_accurate": true, "evidence_snippet": "z = 3"}'])
    v, ctx = _critic(unit, cand, client, max_tokens=8192, context_window=4096)
    res = v.verify(ctx)
    assert res.features["verifier_checked"] is True
    # the reassessment, asked directly: its budget is under the same cap
    v._reassess(ctx, {"preserves_replayed": False}, None,
                lambda *_a: "y = 2\n" * 400)
    assert client.budgets, "the critic made no call"
    for n, messages in enumerate(client.calls):
        ptok = estimate_tokens("".join(str(m["content"]) for m in messages))
        assert 256 <= client.budgets[n] <= 4096 - ptok, (n, client.budgets)
        assert client.budgets[n] < 8192, (n, client.budgets)


def test_without_a_configured_window_the_critics_budget_is_what_it_was():
    """No window in the config is no cap to read: an assumed one would
    shrink a wide-window model's verdict budget. The critic's budget is
    the configured maximum, alone, as before."""
    unit, cand = _sized(900)
    client = _BudgetClient([_VERDICT_PRESERVES_BOTH])
    v, ctx = _critic(unit, cand, client, max_tokens=8192)
    res = v.verify(ctx)
    assert res.features["verifier_checked"] is True
    assert client.budgets and set(client.budgets) == {8192}, client.budgets


def test_a_critic_prompt_that_cannot_stand_beside_its_verdict_makes_no_call():
    """The pre-flight is the critic's too: a prompt that cannot stand
    beside the verdict's budget inside the window, less the drift margin,
    makes no call — a server would refuse it, and the refusal read as the
    critic's failure. The critic degrades as on any failed call, and says
    so. The reassessment declines the same way, and stands for nothing."""
    unit, cand = _sized(1500)
    client = _BudgetClient([_VERDICT_DROPS_REPLAYED])
    v, ctx = _critic(unit, cand, client, max_tokens=8192, context_window=2048)
    res = v.verify(ctx)
    assert client.budgets == []
    assert res.passed is True
    assert res.features["verifier_checked"] is False
    assert "window" in (res.message or "")
    assert v._reassess(ctx, {"preserves_replayed": False}, None,
                       lambda *_a: "y = 2\n" * 1500) is None
    assert client.budgets == []


def test_the_orchestrator_hands_the_critics_the_models_window():
    """The critic is built with the model's configured maximum; the window
    it caps that maximum by comes from the same config."""
    import inspect

    from capybase.orchestrator import Orchestrator
    src = inspect.getsource(Orchestrator.__init__)
    kwargs = src.index("critic_kwargs = dict(")
    block = src[kwargs:src.index("**critic_kwargs", kwargs)]
    assert "max_tokens=config.model.max_tokens" in block
    assert "context_window=config.model.context_window" in block
