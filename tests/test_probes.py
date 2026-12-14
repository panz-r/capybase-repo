"""Tests for the calibration probes — no network, all via a fake client.

The fake client controls ``finish_reason`` and parseability as a function of
``max_tokens``/``json_mode`` so we can drive the binary search, capability
detection, and end-to-end paths deterministically.
"""

from __future__ import annotations

import pytest

from capybase.adapters.llm_openai import LLMResponse
from capybase.config import ModelConfig
from capybase.probes import (
    _DEFAULT_MAX_TOKENS,
    _LATENCY_HEADROOM,
    _MAX_TOKENS_CEIL,
    _MAX_TOKENS_TIMEOUT_SCALE,
    _MIN_GEN_TIMEOUT,
    _apply_max_tokens_headroom,
    _gen_timeout_from_latency,
    probe_context_window,
    probe_end_to_end,
    probe_json_mode,
    probe_logprobs,
    probe_max_tokens,
    probe_reachability,
    run_calibration,
)

_VALID = '{"resolved_text": "x = 3", "needs_human": false}'


def _resp(text: str, finish: str = "stop", entropy: float | None = None) -> LLMResponse:
    return LLMResponse(
        text=text,
        raw={"_accumulated": {"finish_reason": finish}},
        mean_token_entropy=entropy,
    )


class CalibClient:
    """A fake LLMClient scripted by call-arity rather than call-order.

    Behavior is decided from the incoming kwargs (``max_tokens``/``json_mode``),
    which is how the real probes vary their calls. Records every call so tests
    can assert which probes fired and with what parameters.
    """

    def __init__(
        self,
        *,
        truncate_below: int = 0,        # finish_reason="length" when max_tokens < this
        text: str = _VALID,
        finish: str = "stop",
        entropy: float | None = None,
        reject_json_mode: bool = False,  # raise when json_mode=True
        reachable: bool = True,
    ) -> None:
        self.truncate_below = truncate_below
        self.text = text
        self.finish = finish
        self.entropy = entropy
        self.reject_json_mode = reject_json_mode
        self.reachable = reachable
        self.calls: list[dict] = []

    def complete(self, messages, *, model, temperature, max_tokens, json_mode):
        self.calls.append(
            {"max_tokens": max_tokens, "json_mode": json_mode, "temperature": temperature}
        )
        if not self.reachable:
            raise RuntimeError("server down")
        if json_mode and self.reject_json_mode:
            raise RuntimeError("400 response_format unsupported")
        # entropy is a server capability orthogonal to finish_reason: a server
        # that returns logprobs does so on truncated and complete responses alike.
        if max_tokens < self.truncate_below:
            return _resp(self.text, finish="length", entropy=self.entropy)
        return _resp(self.text, finish=self.finish, entropy=self.entropy)


def _cfg(**over) -> ModelConfig:
    return ModelConfig(model="vibethink", **over)


# ---------------------------------------------------------------------------
# reachability
# ---------------------------------------------------------------------------


def test_reachability_ok():
    r = probe_reachability(CalibClient(), _cfg())
    assert r.ok and r.name == "reachability"


def test_reachability_reports_failure_without_raising():
    r = probe_reachability(CalibClient(reachable=False), _cfg())
    assert not r.ok
    assert "request failed" in r.detail


def test_reachability_empty_response_is_failure():
    client = CalibClient(text="   ")
    r = probe_reachability(client, _cfg())
    assert not r.ok


# ---------------------------------------------------------------------------
# max_tokens binary search
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "first_success, expected",
    [
        (1024, 2048),    # 1.5x = 1536 -> snap up to 2048
        (2048, 4096),    # 1.5x = 3072 -> snap up to 4096
        (8192, 16384),   # 1.5x = 12288 -> snap up to 16384
        (16384, 32768),  # 1.5x = 24576 -> snap up to 32768
        (32768, 32768),  # already at ceiling -> stays (1.5x capped)
        (100000, 32768), # way over ceiling -> capped
    ],
)
def test_apply_max_tokens_headroom_snaps_up(first_success, expected):
    """Headroom accounts for reasoning-chain variance: the budget that fit once
    must accommodate a longer chain next time, so we multiply and snap up."""
    assert _apply_max_tokens_headroom(first_success) == expected
    assert _apply_max_tokens_headroom(first_success) <= _MAX_TOKENS_CEIL


def test_max_tokens_returns_smallest_sufficient_budget():
    # Truncates below 8192 → first success at 8192. Headroom (1.5x = 12288) snaps
    # UP to the next ladder rung, 16384, so the stored budget has room for a
    # longer-than-average <think> chain on a reasoning model.
    client = CalibClient(truncate_below=8192)
    result, budget, latencies, first_success = probe_max_tokens(client, _cfg())
    assert result.ok
    assert budget == 16384  # 8192 first success -> 12288 target -> snap up to 16384
    assert first_success == 8192  # the rung at which latency was measured
    assert len(latencies) == 1  # latency recorded only on the successful rung
    # Tried every rung at and below the first-success 8192.
    tried = [c["max_tokens"] for c in client.calls]
    assert tried == [1024, 2048, 4096, 8192]


def test_max_tokens_succeeds_at_first_rung_when_no_truncation():
    # First success at 1024. Headroom 1.5x = 1536 → snap up to 2048.
    client = CalibClient()
    result, budget, _, first_success = probe_max_tokens(client, _cfg())
    assert result.ok and budget == 2048
    assert first_success == 1024


def test_max_tokens_falls_back_to_default_when_never_parses():
    # Garbage output never parses → no rung succeeds.
    client = CalibClient(text="not json at all")
    result, budget, _, first_success = probe_max_tokens(client, _cfg())
    assert not result.ok
    assert budget == _DEFAULT_MAX_TOKENS
    assert first_success == 0  # nothing succeeded → no probe budget


def test_max_tokens_falls_back_when_all_rungs_truncate():
    # A huge truncate threshold (beyond the ladder) → every rung truncates.
    client = CalibClient(truncate_below=10**9)
    result, budget, _, first_success = probe_max_tokens(client, _cfg())
    assert not result.ok
    assert budget == _DEFAULT_MAX_TOKENS


# ---------------------------------------------------------------------------
# json_mode / logprobs capability detection
# ---------------------------------------------------------------------------


def test_json_mode_supported():
    r = probe_json_mode(CalibClient(), _cfg())
    assert r.ok and "honors" in r.detail


def test_json_mode_rejected_by_server_disables_it():
    client = CalibClient(reject_json_mode=True)
    r = probe_json_mode(client, _cfg())
    assert not r.ok
    assert "rejected" in r.detail


def test_json_mode_unparseable_output_disables_it():
    client = CalibClient(text="not json")
    r = probe_json_mode(client, _cfg())
    assert not r.ok
    assert "unparseable" in r.detail


def test_logprobs_detected_when_entropy_present():
    r = probe_logprobs(CalibClient(entropy=1.234), _cfg())
    assert r.ok and "1.234" in r.detail


def test_logprobs_absent_when_no_entropy():
    r = probe_logprobs(CalibClient(), _cfg())
    assert not r.ok


# ---------------------------------------------------------------------------
# context window discovery (/v1/models GET)
# ---------------------------------------------------------------------------


def _models_resp(body: bytes):
    from unittest.mock import MagicMock
    resp = MagicMock()
    resp.__enter__ = lambda self: self
    resp.__exit__ = MagicMock(return_value=False)
    resp.read.return_value = body
    return resp


def test_context_window_discovered_from_models_endpoint():
    from unittest.mock import patch
    body = b'{"data":[{"id":"vibethink","context_length":32768},{"id":"other","context_length":4096}]}'
    with patch("urllib.request.urlopen", return_value=_models_resp(body)):
        r, window = probe_context_window(_cfg())
    assert r.ok and window == 32768


def test_context_window_accepts_alias_field_names():
    from unittest.mock import patch
    for field in ("context_length", "max_context_length", "context_window"):
        body = f'{{"data":[{{"id":"vibethink","{field}":16384}}]}}'.encode()
        with patch("urllib.request.urlopen", return_value=_models_resp(body)):
            r, window = probe_context_window(_cfg())
        assert r.ok and window == 16384, (field, window)


def test_context_window_model_not_listed_returns_zero():
    from unittest.mock import patch
    body = b'{"data":[{"id":"other","context_length":4096}]}'
    with patch("urllib.request.urlopen", return_value=_models_resp(body)):
        r, window = probe_context_window(_cfg())
    assert not r.ok and window == 0
    assert "not found" in r.detail


def test_context_window_endpoint_error_returns_zero():
    from unittest.mock import patch
    with patch("urllib.request.urlopen", side_effect=ConnectionError("boom")):
        r, window = probe_context_window(_cfg())
    assert not r.ok and window == 0


def test_context_window_no_data_list_returns_zero():
    from unittest.mock import patch
    body = b'{"data":[]}'
    with patch("urllib.request.urlopen", return_value=_models_resp(body)):
        r, window = probe_context_window(_cfg())
    assert not r.ok and window == 0


def test_context_window_discovered_from_meta_n_ctx():
    """Newer llama.cpp builds put the window in meta.n_ctx, not a top-level
    field. Without this fallback, a real server reports context_window=0."""
    from unittest.mock import patch
    body = (b'{"data":[{"id":"vibethink","meta":{"n_ctx":32768,"n_vocab":151936}},'
            b'{"id":"other","meta":{"n_ctx":4096}}]}')
    with patch("urllib.request.urlopen", return_value=_models_resp(body)):
        r, window = probe_context_window(_cfg())
    assert r.ok and window == 32768
    assert "meta.n_ctx" in r.detail


def test_context_window_falls_back_to_props():
    """Older single-model builds don't populate /v1/models' context fields at
    all; the window is only in /props n_ctx. The probe falls back to /props."""
    from unittest.mock import patch
    # /v1/models: model listed but no window field (direct or meta.n_ctx).
    models_body = b'{"data":[{"id":"vibethink"}]}'
    # /props: the actual server ctx-size.
    props_body = b'{"default_generation_settings":{"params":{"n_ctx":8192}}}'
    # The probe calls /v1/models first, then /props on fallback.
    with patch("urllib.request.urlopen",
               side_effect=[_models_resp(models_body), _models_resp(props_body)]):
        r, window = probe_context_window(_cfg())
    assert r.ok and window == 8192
    assert "/props" in r.detail


def test_context_window_props_router_zero_is_not_a_window():
    """A router/multi-model build reports n_ctx:0 in /props (it doesn't know any
    one model's window). A 0 return from /props means 'not found', not a real
    window — the probe must not adopt it."""
    from unittest.mock import patch
    models_body = b'{"data":[{"id":"vibethink"}]}'
    props_body = b'{"default_generation_settings":{"params":{"n_ctx":0}}}'
    with patch("urllib.request.urlopen",
               side_effect=[_models_resp(models_body), _models_resp(props_body)]):
        r, window = probe_context_window(_cfg())
    assert not r.ok and window == 0


# ---------------------------------------------------------------------------
# end-to-end
# ---------------------------------------------------------------------------


def test_end_to_end_ok_with_valid_candidate():
    r = probe_end_to_end(CalibClient(), _cfg())
    assert r.ok


def test_end_to_end_truncated_is_failure():
    # max_tokens is the tuned/default 8192 here; force truncation on every call.
    r = probe_end_to_end(CalibClient(truncate_below=10**9), _cfg())
    assert not r.ok and "truncated" in r.detail


def test_a_cut_under_the_servers_cap_is_no_rungs_success():
    """The probes read the bare length reason. A server that names its own
    cap (max_tokens) cut every reply, and the ladder read each rung as a
    success: the smallest budget was stored, and the end-to-end probe
    passed on a cut reply."""
    client = CalibClient(finish="max_tokens")
    result, budget, latencies, first_success = probe_max_tokens(client, _cfg())
    assert not result.ok and budget == _DEFAULT_MAX_TOKENS
    assert first_success == 0 and latencies == []
    r = probe_end_to_end(CalibClient(finish="max_tokens"), _cfg())
    assert not r.ok and "truncated" in r.detail


def test_a_cut_sample_is_no_json_success():
    """The capability probe's samples read the bare length reason too: a
    cut reply that parsed counted as a success."""
    from capybase.probes import probe_capabilities_detailed

    client = CalibClient(finish="max_tokens")
    _result, cap = probe_capabilities_detailed(
        client, ModelConfig(model="m"), n_samples=5)
    assert cap.json_success_rate == 0.0


def test_end_to_end_unparseable_is_failure():
    r = probe_end_to_end(CalibClient(text="garbage"), _cfg())
    assert not r.ok and "resolved_text" in r.detail


# ---------------------------------------------------------------------------
# run_calibration orchestration
# ---------------------------------------------------------------------------


def test_run_calibration_assembles_profile_for_healthy_server():
    client = CalibClient(truncate_below=8192, entropy=0.5)
    report = run_calibration(client, _cfg())
    assert report.ok
    p = report.profile
    assert p.model == "vibethink"
    assert p.max_tokens == 16384         # 8192 first success -> 1.5x -> snap up to 16384
    assert p.json_mode is True           # supported
    assert p.capture_token_entropy is True
    assert p.generation_timeout_seconds >= _MIN_GEN_TIMEOUT
    # All eleven probes ran (RR52-08: the comment said "nine" over an
    # eleven-name list, with a mid-sentence editing artifact):
    # context_window discovery, embeddings capability, the two-phase
    # designed calibration (screening + refinement), plus the derived
    # mechanism/prompt-profile summary rows. context_window is 0
    # because the test's fake server doesn't serve /v1/models.
    assert [r.name for r in report.results] == [
        "reachability",
        "max_tokens",
        "context_window",
        "json_mode",
        "logprobs",
        "embeddings",
        "end_to_end",
        "capabilities",
        "two_phase",
        "mechanisms",
        "prompt_profile",
    ]
    assert p.context_window == 0  # /v1/models not served in the fake harness
    assert p.enable_embedding_rag is False  # CalibClient doesn't serve embeddings


def test_interrupted_adopt_needs_strict_majority(monkeypatch):
    """The adopt gate's "majority-correct" must read as MORE than half —
    the replicated evaluator's own majority vote is strict > half. On
    an even-size epoch prefix the at-least-half reading adopted a point
    that resolved exactly half the corpus, replacing the known-good
    configuration with a coin-flip one."""
    import capybase.calibration_corpus as corpus_mod
    import capybase.quality as quality_mod
    from capybase.quality import ConflictScore, SettingScore

    # An 18-conflict corpus: the fidelity schedule is (6, 12, 18), so
    # epoch 1 screens on an EVEN prefix of 6.
    fake_corpus = [(object(), object()) for _ in range(18)]
    monkeypatch.setattr(corpus_mod, "conflicts_with_context",
                        lambda *a, **k: list(fake_corpus))

    def _score(n: int) -> SettingScore:
        return SettingScore(
            n_correct=n // 2, proxy_sum=0.0, mean_latency_ms=1.0,
            per_conflict=[ConflictScore(f"c{i}", True, 0.0, 1.0, "")
                          for i in range(n)])

    def fake_eval(resolve_one, cfg, *, n_reps=1, corpus=None):
        # exactly HALF of every prefix resolves correctly
        n = len(corpus) if corpus is not None else len(fake_corpus)
        if n >= 12:
            raise KeyboardInterrupt  # the epoch-2 sweep never completes
        return _score(n)

    monkeypatch.setattr(quality_mod, "evaluate_setting_replicated", fake_eval)
    report = run_calibration(CalibClient(), _cfg())
    two_phase = next(r for r in report.results if r.name == "two_phase")
    assert "not majority-correct" in two_phase.detail, two_phase.detail
    assert "adopted best-so-far" not in two_phase.detail, two_phase.detail


def test_calibration_keep_records_the_base_config_not_defaults(monkeypatch):
    """A calibration that KEEPS the existing configuration must record
    the base config's own mechanism fields into the profile — the
    baseline the probe measured. The seed was a fresh all-defaults
    choices object, and on every keep path (tie, baseline wins,
    phase-1 only) nothing updated it: the profile then overrode the
    TOML with the defaults at every later run (samples=3 read back as
    1, two_pass=true as false), because apply_profile overlays every
    knob the profile carries. "Decides fresh from the TOML-known-good
    baseline" means the baseline's values survive, not the defaults."""
    import capybase.prompt_profile as pp

    pp.set_active_profile(None)
    # A tuned base config; the fake client resolves nothing, so no
    # design point beats the baseline and the run keeps it.
    cfg = ModelConfig(model="vibethink", samples=3, two_pass=True)
    report = run_calibration(CalibClient(), cfg)
    assert report.profile.samples == 3, report.profile.samples
    assert report.profile.two_pass is True, report.profile.two_pass
    pp.set_active_profile(None)


def test_run_calibration_disables_json_mode_when_rejected():
    client = CalibClient(reject_json_mode=True, truncate_below=4096, entropy=0.5)
    report = run_calibration(client, _cfg())
    # max_tokens still tuned (probed without json_mode at that rung), profile ok.
    assert report.ok
    assert report.profile.json_mode is False
    assert any("json_mode disabled" in n for n in report.profile.notes)


def test_run_calibration_unreachable_returns_defaults_and_not_ok():
    client = CalibClient(reachable=False)
    report = run_calibration(client, _cfg())
    assert not report.ok
    # Only reachability ran.
    assert [r.name for r in report.results] == ["reachability"]
    assert report.profile.max_tokens == _DEFAULT_MAX_TOKENS
    assert report.profile.json_mode is True  # conservative default
    # RR39-27 moved-law carry: the note carries the probe's OWN detail
    # (the static "endpoint unreachable" string misdiagnosed empty
    # responses — a model-behavior finding — as connectivity failure).
    assert any("calibration aborted" in n for n in report.profile.notes)
    assert any("request failed" in n for n in report.profile.notes)


def test_run_calibration_generation_timeout_respects_floor():
    # Impossibly fast (0 latency) → timeout should still hit the floor.
    report = run_calibration(CalibClient(), _cfg())
    assert report.profile.generation_timeout_seconds == _MIN_GEN_TIMEOUT


# ---------------------------------------------------------------------------
# generation-timeout derivation: latency × headroom × max_tokens-scaling
# ---------------------------------------------------------------------------


def test_gen_timeout_no_latencies_returns_default():
    from capybase.probes import _DEFAULT_GEN_TIMEOUT
    assert _gen_timeout_from_latency([]) == _DEFAULT_GEN_TIMEOUT


def test_gen_timeout_respects_floor_even_for_fast_model():
    # A 5s-average model: 5 × 3 headroom = 15s, floored at _MIN_GEN_TIMEOUT.
    t = _gen_timeout_from_latency([5000.0])
    assert t == _MIN_GEN_TIMEOUT


def test_gen_timeout_scales_by_max_tokens_ratio():
    # Probe measured 20s latency at a 2048-token budget; real budget is 16384.
    # Base: 20 × 3 headroom = 60s. Scale: 16384/2048 = 8× → 480s (×8 = the cap).
    t = _gen_timeout_from_latency([20000.0], max_tokens=16384, probed_budget=2048)
    assert t == 480, t
    # Above the floor, so the floor doesn't clamp it.


def test_gen_timeout_scaling_capped():
    # Pathological: real budget 1000000, probed 1024 → ratio ~977, capped at 8×.
    # Base: 30 × 3 = 90s. × 8 cap = 720s.
    t = _gen_timeout_from_latency([30000.0], max_tokens=1_000_000, probed_budget=1024)
    assert t == 720, t


def test_gen_timeout_no_scaling_when_budgets_equal():
    # max_tokens == probed_budget → ratio 1 → no scaling, just headroom × floor.
    # 40s × 3 = 120s, floored at 180.
    t = _gen_timeout_from_latency([40000.0], max_tokens=2048, probed_budget=2048)
    assert t == _MIN_GEN_TIMEOUT


def test_gen_timeout_scaling_matches_real_rebase_scenario():
    # The bug: 30s probe latency, calibrated max_tokens 16384, probed at 2048.
    # Old derivation: 30 × 2 = 60s (floored 60) → killed real 4146-token conflict.
    # New: 30 × 3 = 90s base × (16384/2048 = 8, capped) = 720s. Real conflict
    # now gets ample time. Floor (180) is well below, so the scaled value wins.
    t = _gen_timeout_from_latency([30000.0], max_tokens=16384, probed_budget=2048)
    assert t == 720, t  # the real-rebase scenario now gets 720s, not 60s


def test_run_calibration_uses_tuned_budget_for_capability_probes():
    # Truncates below 16384 → first success 16384 → headroom snaps up to 32768;
    # the json_mode probe must use that tuned budget, not the original default.
    client = CalibClient(truncate_below=16384)
    run_calibration(client, _cfg())
    jm_calls = [c for c in client.calls if c["json_mode"]]
    assert jm_calls, "expected at least one json_mode=True probe call"
    assert any(c["max_tokens"] == 32768 for c in jm_calls)


# ---------------------------------------------------------------------------


def _json_text(resolved: str) -> str:
    """Wrap a resolved_text in the candidate-JSON envelope the parser expects."""
    import json as _json
    return _json.dumps({"resolved_text": resolved, "needs_human": False})


class CorpusAwareClient:
    """Fake LLMClient that resolves corpus conflicts by matching the prompt.

    Inspects the user message for each known conflict's *side text* and returns
    the blessed merge (so it always scores correct). Used to exercise the
    mechanism A/B machinery: by subclassing and overriding resolution quality per
    mechanism, tests can drive which mechanisms get enabled.
    """

    def __init__(self) -> None:
        self.calls: list[dict] = []

    def _resolve_for(self, messages) -> str:
        from capybase.calibration_corpus import CALIBRATION_CONFLICTS

        user = next((m["content"] for m in messages if m["role"] == "user"), "")
        for c in CALIBRATION_CONFLICTS:
            # Match on a distinctive slice of the conflict's replayed side.
            if c.unit.replayed.text[:20] in user:
                return _json_text(c.expected_text)
        return _json_text("WRONG")  # unmatched prompt → wrong answer

    def complete(self, messages, *, model, temperature, max_tokens, json_mode):
        self.calls.append({"temperature": temperature, "max_tokens": max_tokens})
        return LLMResponse(
            text=self._resolve_for(messages),
            raw={"_accumulated": {"finish_reason": "stop"}},
        )




class SingleSampleWrongClient(CorpusAwareClient):
    """Returns a WRONG answer at low temperature (single-sample path) but the
    CORRECT blessed merge at high temperature (the multi-sample/exploratory
    path). Drives the decision to enable multi-sampling."""

    def complete(self, messages, *, model, temperature, max_tokens, json_mode):
        self.calls.append({"temperature": temperature})
        from capybase.calibration_corpus import CALIBRATION_CONFLICTS

        user = next((m["content"] for m in messages if m["role"] == "user"), "")
        # High temperature (the diverse/sampling pass) → correct; low → wrong.
        correct = temperature is not None and temperature >= 0.6
        for c in CALIBRATION_CONFLICTS:
            if c.unit.replayed.text[:20] in user:
                return LLMResponse(
                    text=_json_text(c.expected_text if correct else "WRONG"),
                    raw={"_accumulated": {"finish_reason": "stop"}},
                )
        return LLMResponse(text=_json_text("WRONG"),
                           raw={"_accumulated": {"finish_reason": "stop"}})












# ---------------------------------------------------------------------------


class _LayoutSensitiveClient(CorpusAwareClient):
    """Returns the CORRECT merge when the active profile is markdown_code, WRONG
    otherwise. Simulates a model that escapes code reliably only under the raw-
    fenced-block layout (the 3B failure mode the layout was built for)."""

    def complete(self, messages, *, model, temperature, max_tokens, json_mode):
        import capybase.prompt_profile as pp
        from capybase.calibration_corpus import CALIBRATION_CONFLICTS

        user = next((m["content"] for m in messages if m["role"] == "user"), "")
        correct = pp.active_profile().output_layout.value == "markdown_code"
        for c in CALIBRATION_CONFLICTS:
            if c.unit.replayed.text[:20] in user:
                return LLMResponse(
                    text=_json_text(c.expected_text if correct else "WRONG"),
                    raw={"_accumulated": {"finish_reason": "stop"}},
                )
        return LLMResponse(
            text=_json_text("WRONG"),
            raw={"_accumulated": {"finish_reason": "stop"}},
        )










def test_run_calibration_writes_prompt_section():
    """The assembled ModelProfile carries the two-phase probe's winning prompt profile."""
    from capybase.probes import run_calibration
    import capybase.prompt_profile as pp

    pp.set_active_profile(None)
    client = _LayoutSensitiveClient()  # markdown_code is the dominant factor
    # The two-phase probe unifies mechanism + prompt selection; running it
    # (the default) discovers markdown_code via the screening design. Force the
    # output_layout factor so the early-exit (which fires for near-perfect
    # models) doesn't skip the DOE — the LayoutSensitiveClient tricks the
    # pre-probe into seeing 100% success under the default profile.
    report = run_calibration(
        client, ModelConfig(model="vibethink"),
        force_factors=("output_layout",),
    )
    assert report.profile.prompt.profile.output_layout is pp.OutputLayout.MARKDOWN_CODE
    pp.set_active_profile(None)


# ---------------------------------------------------------------------------
# Calibration harness correctness (bugs found via the E4B calibrate run)
# ---------------------------------------------------------------------------


def test_resolve_under_config_self_consistency_unpacks_tuple():
    """propose_with_consensus returns (candidates, report); the harness must
    unpack it, not treat it as a bare list. Regression: the self-consistency
    A/B errored on every prior calibrate (AttributeError: 'list' object has no
    attribute 'resolved_text')."""
    from capybase.probes import _resolve_under_config
    from capybase.calibration_corpus import CALIBRATION_CONFLICTS
    from capybase.context_builder import ResolveContextBuilder

    class _Stub:
        def complete(self, messages, **kw):
            return LLMResponse(
                text=_json_text("merged"),
                raw={"_accumulated": {"finish_reason": "stop"}},
            )

    cfg = ModelConfig(model="m", samples=3, enable_self_consistency=True)
    c = CALIBRATION_CONFLICTS[0]
    ctx = ResolveContextBuilder().build(c.unit)
    winner, latency = _resolve_under_config(_Stub(), cfg, c, ctx)
    assert winner is not None
    assert winner.resolved_text == "merged"  # not an AttributeError


def test_evaluate_setting_replicated_majority_votes():
    """A noisy model that resolves a conflict correctly 2/3 reps → majority
    correct. This is the noise-robustness fix for thinking models whose
    per-call success is a coin-flip."""
    from capybase.quality import evaluate_setting_replicated
    from capybase.calibration_corpus import CALIBRATION_CONFLICTS
    from capybase.context_builder import ResolveContextBuilder
    from capybase.conflict_model import CandidateResolution, VerificationResult

    # Per-conflict call counter so the alternating pattern is reset for each
    # conflict (rep 1,3 correct; rep 2 wrong → 2/3 majority correct).
    call_counts: dict[str, int] = {}

    class _FlakyClient:
        def complete(self, messages, **kw):
            from capybase.calibration_corpus import CALIBRATION_CONFLICTS as CC
            user = next((m["content"] for m in messages if m["role"] == "user"), "")
            for c in CC:
                if c.unit.replayed.text[:20] in user:
                    key = c.unit.unit_id
                    call_counts[key] = call_counts.get(key, 0) + 1
                    # Reps 1,3 → correct (odd); rep 2 → wrong (even).
                    correct = (call_counts[key] % 2 == 1)
                    return LLMResponse(
                        text=_json_text(c.expected_text if correct else "WRONG"),
                        raw={"_accumulated": {"finish_reason": "stop"}},
                    )
            return LLMResponse(text=_json_text("WRONG"), raw={"_accumulated": {"finish_reason": "stop"}})

    def resolve_one(conflict, context, cfg):
        from capybase.probes import _resolve_under_config
        winner, lat = _resolve_under_config(client, cfg, conflict, context)
        if winner is None:
            raise RuntimeError("no candidate")
        return winner, None, lat

    client = _FlakyClient()
    cfg = ModelConfig(model="m")
    triple = evaluate_setting_replicated(resolve_one, cfg, n_reps=3)
    assert triple.reps == 3
    assert len(triple.per_conflict_agreement) == triple.total
    # Every conflict was correct in the majority (2/3 = 0.67 > 0.5).
    assert all(a >= 0.5 for a in triple.per_conflict_agreement), triple.per_conflict_agreement
    # And the majority-vote n_correct reflects all-correct (each conflict 2/3).
    assert triple.n_correct == triple.total


def test_evaluate_setting_replicated_single_rep_matches_evaluate_setting():
    """n_reps=1 is byte-identical to evaluate_setting (the default for stable models)."""
    from capybase.quality import evaluate_setting, evaluate_setting_replicated

    def resolve_one(conflict, context, cfg):
        cand = CandidateResolution(
            candidate_id="c", unit_id=conflict.unit.unit_id, model_name="m",
            prompt_version="x", resolved_text=conflict.expected_text,
        )
        return cand, None, 100.0

    cfg = ModelConfig(model="m")
    a = evaluate_setting(resolve_one, cfg)
    b = evaluate_setting_replicated(resolve_one, cfg, n_reps=1)
    assert a.n_correct == b.n_correct
    assert a.proxy_sum == b.proxy_sum
    assert b.reps == 1


def test_two_phase_evals_under_complete_configs():
    """Each two-phase design point is a COMPLETE config (mechanism + prompt axes
    together), so the layout comparison always runs under the point's own
    mechanism settings — the regression the old test guarded against is now
    structurally guaranteed by the unified design. This pins it by asserting a
    design point carrying samples=3 actually resolves at samples=3."""
    from capybase.probes import _two_phase_factors, _apply_design_point
    from capybase.calibration_design import DesignPoint

    cfg = ModelConfig(model="m", samples=1)
    # A design point that sets samples=3 (the high level).
    point = DesignPoint(config_id="test", levels={"samples": 3})
    applied_cfg, _ = _apply_design_point(cfg, point)
    assert applied_cfg.samples == 3, "design point's samples must reach the config"


# ---------------------------------------------------------------------------
# probe_two_phase — screening design + focused refinement
# ---------------------------------------------------------------------------


def test_probe_two_phase_finds_dominant_layout_factor():
    """When output_layout is the ONLY factor that drives correctness, Phase 1
    ranks it #1 and Phase 2 selects the markdown_code layout."""
    from capybase.probes import probe_two_phase
    import capybase.prompt_profile as pp

    pp.set_active_profile(None)
    client = _LayoutSensitiveClient()  # correct only under markdown_code
    cfg = ModelConfig(model="vibethink")
    result, choices, profile = probe_two_phase(client, cfg)
    # The dominant factor should be output_layout, and it should win.
    assert profile.output_layout is pp.OutputLayout.MARKDOWN_CODE, (
        f"expected markdown_code, got {profile.output_layout}"
    )
    assert "Phase 1 ranking" in result.detail
    assert result.ok  # a non-default profile was selected
    pp.set_active_profile(None)


def test_probe_two_phase_keeps_default_when_nothing_helps():
    """When the model is correct regardless of layout (CorpusAwareClient), no
    factor is significant → Phase 2 keeps the default, samples=1."""
    from capybase.probes import probe_two_phase
    import capybase.prompt_profile as pp

    pp.set_active_profile(None)
    client = CorpusAwareClient()  # always correct
    cfg = ModelConfig(model="vibethink")
    result, choices, profile = probe_two_phase(client, cfg)
    # Nothing beats the perfect baseline → default profile, samples=1.
    assert profile == pp.DEFAULT_PROFILE
    assert choices.samples == 1
    pp.set_active_profile(None)


def test_probe_two_phase_small_corpus_preserves_existing(monkeypatch):
    """Below the min-corpus floor, the probe refuses and returns existing."""
    from capybase import probes
    from capybase.probes import probe_two_phase, MechanismChoices
    import capybase.prompt_profile as pp

    monkeypatch.setattr(probes, "_MIN_CORPUS_FOR_MECHANISM_SELECTION", 10 ** 9)
    pp.set_active_profile(None)
    existing_choices = MechanismChoices(samples=3, diverse_sampling=True)
    existing_profile = pp.PromptProfile(output_layout=pp.OutputLayout.MARKDOWN_CODE)
    client = CorpusAwareClient()
    cfg = ModelConfig(model="vibethink")
    result, choices, profile = probe_two_phase(
        client, cfg,
        existing_choices=existing_choices, existing_profile=existing_profile,
    )
    assert choices is existing_choices  # preserved
    assert profile is existing_profile  # preserved
    assert "too small" in result.detail
    pp.set_active_profile(None)


def test_probe_two_phase_phase1_only_reports_ranking():
    """run_phase2=False runs only the screening and reports the factor ranking
    without committing to a Phase-2 selection (keeps existing config)."""
    from capybase.probes import probe_two_phase
    import capybase.prompt_profile as pp

    pp.set_active_profile(None)
    client = _LayoutSensitiveClient()
    cfg = ModelConfig(model="vibethink")
    result, choices, profile = probe_two_phase(client, cfg, run_phase2=False)
    assert "Phase 1 ranking" in result.detail
    # Phase 2 didn't run → default config retained.
    assert choices.samples == 1
    pp.set_active_profile(None)


# ---------------------------------------------------------------------------
# Multi-fidelity epoch calibration: anytime halt + successive refinement
# ---------------------------------------------------------------------------


def test_fidelity_schedule():
    """The schedule produces evenly-spaced corpus prefixes; last epoch is full."""
    from capybase.probes import _fidelity_schedule

    # 15-conflict corpus, 3 epochs → (5, 10, 15).
    assert _fidelity_schedule(15) == (5, 10, 15)
    # 12-conflict corpus → (4, 8, 12).
    assert _fidelity_schedule(12) == (4, 8, 12)
    # Small corpus (< n_epochs): floored at full size (no artificial subsampling).
    assert _fidelity_schedule(2) == (2, 2, 2)
    # 3-conflict corpus: just enough to subsample minimally.
    assert _fidelity_schedule(3) == (1, 2, 3)
    # Empty corpus.
    assert _fidelity_schedule(0) == ()


def test_epoch_tracker_best_so_far():
    """The tracker returns the best point from the highest epoch with data."""
    from capybase.probes import _EpochTracker
    from capybase.calibration_design import DesignPoint

    def _score(n_correct, total=10, proxy=0.0):
        from capybase.quality import SettingScore
        return SettingScore(n_correct=n_correct, proxy_sum=proxy,
                            mean_latency_ms=100.0, per_conflict=[{}] * total)

    tr = _EpochTracker()
    p_a = DesignPoint("a", {"samples": 1})
    p_b = DesignPoint("b", {"samples": 3})
    # Epoch 1: point a is better.
    tr.record(p_a, _score(3), epoch=1)
    tr.record(p_b, _score(1), epoch=1)
    best1 = tr.best_so_far
    assert best1 is not None
    assert best1[0].config_id == "a"
    # Epoch 2: point b is now better at higher fidelity.
    tr.record(p_b, _score(8, total=15), epoch=2)
    tr.record(p_a, _score(5, total=15), epoch=2)
    best2 = tr.best_so_far
    assert best2 is not None
    assert best2[0].config_id == "b"  # highest epoch wins
    # Top-k within an epoch.
    top = tr.top_k(2, epoch=1)
    assert top[0][0].config_id == "a"
    assert top[1][0].config_id == "b"


def test_evaluate_setting_replicated_with_corpus_subset():
    """The corpus= param evaluates on a subset; total reflects the subset size."""
    from capybase.calibration_corpus import conflicts_with_context
    from capybase.quality import evaluate_setting_replicated

    subset = conflicts_with_context()[:3]

    def resolve_one(conflict, context, cfg):
        from capybase.conflict_model import CandidateResolution
        cand = CandidateResolution(
            candidate_id="c", unit_id=conflict.unit.unit_id,
            model_name="m", prompt_version="t", resolved_text=conflict.expected_text,
        )
        return cand, None, 10.0

    score = evaluate_setting_replicated(
        resolve_one, ModelConfig(model="m"), n_reps=1, corpus=subset,
    )
    assert score.total == 3
    assert score.n_correct == 3


def test_probe_two_phase_multifidelity_finds_layout():
    """The epoch loop still finds the dominant layout factor end-to-end."""
    from capybase.probes import probe_two_phase
    import capybase.prompt_profile as pp

    pp.set_active_profile(None)
    client = _LayoutSensitiveClient()
    cfg = ModelConfig(model="vibethink")
    result, choices, profile = probe_two_phase(client, cfg)
    assert profile.output_layout is pp.OutputLayout.MARKDOWN_CODE
    assert "Phase 1 ranking" in result.detail
    assert result.ok
    pp.set_active_profile(None)


class _InterruptingClient(_LayoutSensitiveClient):
    """Raises KeyboardInterrupt ONCE after ``raise_after`` complete() calls —
    simulates a user Ctrl-C mid-calibration (a real signal fires momentarily,
    not on every subsequent call). After the raise, behaves normally so the
    finalize path can complete. Subclasses _LayoutSensitiveClient so the epoch-1
    best-so-far is the markdown_code point (correct under that layout).

    ``call_count_at_interrupt`` records how many calls were made when the
    interrupt fired — finalize-fast must NOT add any calls beyond this."""

    def __init__(self, raise_after):
        super().__init__()
        self._raise_after = raise_after
        self._n = 0
        self._fired = False
        self.call_count_at_interrupt = 0

    def complete(self, messages, **kw):
        self._n += 1
        if not self._fired and self._n > self._raise_after:
            self._fired = True
            self.call_count_at_interrupt = self._n
            raise KeyboardInterrupt("simulated user interrupt")
        return super().complete(messages, **kw)


def test_probe_two_phase_interrupted_after_epoch1_adopts_best(monkeypatch):
    """Ctrl-C after Epoch 1 completes → best-so-far (markdown_code) is adopted,
    with NO baseline re-eval (fast finalize: no extra client calls)."""
    from capybase import probes
    from capybase.probes import probe_two_phase
    import capybase.prompt_profile as pp

    # Force epoch 1 to use just 2 conflicts (cheaper → fewer calls to interrupt
    # past). The default 7-factor design × 16 points: ~half have samples=3.
    monkeypatch.setattr(probes, "_fidelity_schedule",
                        lambda n, **kw: (2, 5, n))
    pp.set_active_profile(None)
    # Epoch 1 = 16 points × 2 conflicts × (8×1 + 8×3) = 64 calls. Raise on the
    # 65th to interrupt at the first epoch-2 call (epoch 1 fully completed).
    client = _InterruptingClient(raise_after=64)
    cfg = ModelConfig(model="vibethink")
    result, choices, profile = probe_two_phase(client, cfg)
    # Didn't crash — returned normally with best-so-far.
    assert "INTERRUPTED" in result.detail
    # Fast finalize: no baseline re-eval. (A few in-flight parallel-sample
    # calls may complete after the interrupt, but finalize starts NO new eval.)
    assert "no baseline re-eval" in result.detail
    # The epoch-1 best (markdown_code layout) was adopted.
    assert profile.output_layout is pp.OutputLayout.MARKDOWN_CODE
    assert result.ok
    pp.set_active_profile(None)


def test_probe_two_phase_interrupted_mid_epoch_keeps_existing():
    """Ctrl-C mid-Epoch-1 (before any point fully scored) → graceful, keeps
    existing config (no best-so-far to adopt)."""
    from capybase.probes import probe_two_phase
    import capybase.prompt_profile as pp

    pp.set_active_profile(None)
    # Raise after 3 calls — the first design point needs 5+ calls to complete,
    # so nothing is fully scored when the interrupt fires.
    client = _InterruptingClient(raise_after=3)
    cfg = ModelConfig(model="vibethink")
    result, choices, profile = probe_two_phase(client, cfg)
    # No crash; existing (default) config retained since nothing was scored.
    assert "INTERRUPTED" in result.detail
    assert profile == pp.DEFAULT_PROFILE
    pp.set_active_profile(None)


def test_probe_two_phase_fast_finalize_no_extra_calls(monkeypatch):
    """On interrupt, finalize makes ZERO new client calls — no baseline
    re-eval. Isolates the fast-finalize path by disabling parallel sampling
    (so no in-flight calls complete after the interrupt)."""
    from capybase import probes
    from capybase.probes import probe_two_phase
    import capybase.prompt_profile as pp

    # Tiny epoch-1 corpus + samples=1 throughout (no parallel in-flight calls).
    monkeypatch.setattr(probes, "_fidelity_schedule",
                        lambda n, **kw: (2, 5, n))
    pp.set_active_profile(None)
    # samples=1 + parallel_samples=False → fully sequential, so the call count
    # is exact (no threads completing after the interrupt).
    cfg = ModelConfig(model="vibethink", samples=1, parallel_samples=False)
    # Epoch 1 with the forced 2-conflict corpus: each point is 2 calls (samples=1).
    # The design includes samples=3 points which raise the count, so pick a
    # raise_after past epoch 1. Use the tracking field to verify zero growth.
    client = _InterruptingClient(raise_after=100)  # past all of epoch 1
    result, choices, profile = probe_two_phase(client, cfg)
    # The interrupt fired somewhere in epoch 2; finalize added 0 new calls.
    assert client.call_count_at_interrupt > 0
    assert client._n == client.call_count_at_interrupt, (
        f"fast finalize made {client._n - client.call_count_at_interrupt} "
        f"extra calls after interrupt (expected 0 with sequential sampling)"
    )
    pp.set_active_profile(None)


# ---------------------------------------------------------------------------
# Structured capability probe + early-exit + adaptive factor selection
# ---------------------------------------------------------------------------


def test_probe_capabilities_detailed_measures_signals():
    """The pre-probe measures JSON success rate, CoT length, thinking tags."""
    from capybase.probes import probe_capabilities_detailed

    class _Client:
        def __init__(self, responses):
            self._r = list(responses)
            self._i = 0

        def complete(self, messages, **kw):
            t = self._r[self._i % len(self._r)]
            self._i += 1
            return LLMResponse(text=t, raw={"_accumulated": {"finish_reason": "stop"}})

    # 3 good JSON responses, 2 with thinking tags
    good = '{"resolved_text": "x = 1"}'
    # RR57-22: a REAL newline — the old double-backslash made the
    # witness a one-line string unlike any real response.
    thinking = '<think>reasoning</think>\n{"resolved_text": "y = 2"}'
    client = _Client([good, good, good, thinking, thinking])
    cfg = ModelConfig(model="m")
    result, cap = probe_capabilities_detailed(client, cfg, n_samples=5)
    assert cap.json_success_rate == 1.0  # all 5 parsed (thinking still has resolved_text)
    assert cap.is_thinking_model is True  # <think> tags detected
    assert cap.n_samples == 5
    assert "json_success=" in result.detail


def test_early_exit_for_near_perfect_model():
    """A model that scores 100% JSON success + 100% corpus correctness +
    follows instructions + not thinking triggers the early-exit (DOE skipped)."""
    from capybase.probes import ModelCapability, run_calibration

    cap = ModelCapability(
        json_success_rate=1.0, mean_cot_chars=50,
        is_thinking_model=False, follows_instructions=True, n_samples=5,
        corpus_correct_rate=1.0, corpus_spotcheck_n=3,
    )
    assert cap.is_strong_model is True

    # The CorpusAwareClient returns correct merges for corpus conflicts (it
    # matches expected_text) AND valid JSON for the trivial probe → early-exit
    # fires on both axes.
    client = CorpusAwareClient()
    report = run_calibration(client, ModelConfig(model="m"))
    # The early-exit produces a "two_phase" result with the early-exit detail
    tp = [r for r in report.results if r.name == "two_phase"]
    assert tp and "early-exit" in tp[0].detail


def test_early_exit_profile_records_base_mechanism_config():
    """The early exit skips the mechanism DOE, but the profile it writes is
    applied over the TOML at run time: seeding the six mechanism fields from
    fresh defaults would replace a tuned configuration (samples=3 reads back
    as 1, mechanisms re-off) on exactly the run that decided nothing — and
    the early exit's own spot-check verdict was measured UNDER that tuned
    configuration. The early exit must record the base configuration it ran
    with, the same seed the mechanism probe's keep paths use."""
    from capybase.probes import ModelCapability, run_calibration

    cap = ModelCapability(
        json_success_rate=1.0, mean_cot_chars=50,
        is_thinking_model=False, follows_instructions=True, n_samples=5,
        corpus_correct_rate=1.0, corpus_spotcheck_n=3,
    )
    assert cap.is_strong_model is True

    client = CorpusAwareClient()
    tuned = ModelConfig(model="m", samples=3, enable_self_consistency=True)
    report = run_calibration(client, tuned)
    tp = [r for r in report.results if r.name == "two_phase"]
    assert tp and "early-exit" in tp[0].detail  # the branch this pins
    assert report.profile.samples == 3, report.profile.samples
    assert report.profile.enable_self_consistency is True


def test_early_exit_does_not_fire_when_corpus_imperfect():
    """A model that parses fine (100% on the trivial probe) but gets corpus
    conflicts wrong does NOT trigger the early-exit — the DOE should run to
    find improvements. This is the E2B scenario: 100% parseable, 80% correct."""
    from capybase.probes import ModelCapability

    # 100% parseable, but only 80% correct on the spot-check (4/5).
    cap = ModelCapability(
        json_success_rate=1.0, follows_instructions=True,
        is_thinking_model=False, corpus_correct_rate=0.8, corpus_spotcheck_n=5,
    )
    assert not cap.is_strong_model, (
        "a model with 80% corpus correctness should NOT early-exit — "
        "the DOE has room to find improvements (E2B: 80% → 100%)"
    )
    # And it's the corpus_correct_rate that blocks it, not the parseability.
    cap_perfect_corpus = ModelCapability(
        json_success_rate=1.0, follows_instructions=True,
        is_thinking_model=False, corpus_correct_rate=1.0, corpus_spotcheck_n=5,
    )
    assert cap_perfect_corpus.is_strong_model


def test_corpus_spotcheck_uses_representative_conflicts():
    """The spot-check picks combine + pick + structural shapes (one of each),
    not three of the same type."""
    from capybase.probes import _corpus_spotcheck_conflicts

    picks = _corpus_spotcheck_conflicts()
    assert len(picks) == 3
    titles = [c.title for c in picks]
    # The stratified selection: combine, pick, structural.
    assert "list-combine" in titles, f"expected a combine shape, got {titles}"
    assert "same-line-pick" in titles, f"expected a pick shape, got {titles}"
    assert "rust-struct-fields" in titles, f"expected a structural shape, got {titles}"


def test_probe_capabilities_measures_corpus_correctness():
    """The capability probe resolves real corpus conflicts and reports the
    correctness rate, not just parseability."""
    from capybase.probes import probe_capabilities_detailed

    # CorpusAwareClient returns correct merges for corpus conflicts.
    client = CorpusAwareClient()
    cfg = ModelConfig(model="m")
    result, cap = probe_capabilities_detailed(client, cfg, n_samples=3)
    assert cap.corpus_spotcheck_n == 3
    # CorpusAwareClient matches expected_text for corpus conflicts → 100%.
    assert cap.corpus_correct_rate == 1.0, (
        f"expected 100% corpus correctness, got {cap.corpus_correct_rate}"
    )
    assert "corpus_correct" in result.detail


def test_adaptive_factor_selection_low_json_success():
    """When json_success_rate < 0.5, the factor set includes output_layout."""
    from capybase.probes import _two_phase_factors, ModelCapability

    cap = ModelCapability(json_success_rate=0.2, is_thinking_model=False)
    factors = _two_phase_factors(ModelConfig(model="m"), capabilities=cap)
    names = [f.name for f in factors]
    assert "output_layout" in names  # low JSON → layout matters
    assert "samples" in names  # always included


def test_adaptive_factor_selection_strong_model_minimal():
    """A strong model (high success, not thinking) gets a minimal factor set."""
    from capybase.probes import _two_phase_factors, ModelCapability

    cap = ModelCapability(json_success_rate=0.9, is_thinking_model=False, follows_instructions=True)
    factors = _two_phase_factors(ModelConfig(model="m"), capabilities=cap)
    names = [f.name for f in factors]
    # Strong model → just the core {samples, diverse_sampling}
    assert "output_layout" not in names
    assert "samples" in names


def test_force_factors_override():
    """--enable-factor forces a factor in regardless of capabilities."""
    from capybase.probes import _two_phase_factors, ModelCapability

    cap = ModelCapability(json_success_rate=0.9, is_thinking_model=False)
    factors = _two_phase_factors(ModelConfig(model="m"), capabilities=cap,
                                 force_factors=("rule_emphasis", "side_ordering"))
    names = [f.name for f in factors]
    assert "rule_emphasis" in names
    assert "side_ordering" in names


# ---------------------------------------------------------------------------
# Task families (feedback §4)
# ---------------------------------------------------------------------------


def test_task_families_exist():
    """The corpus has multiple task families with tagged conflicts."""
    from capybase.calibration_corpus import (
        ALL_CONFLICTS_BY_TASK, conflicts_with_context,
    )
    assert "merge_conflict_resolution" in ALL_CONFLICTS_BY_TASK
    assert "config_merge" in ALL_CONFLICTS_BY_TASK
    assert "test_port" in ALL_CONFLICTS_BY_TASK
    # Each family has at least 2 conflicts
    for family, corpus in ALL_CONFLICTS_BY_TASK.items():
        assert len(corpus) >= 2
    # The task_type filter works
    cfg_conflicts = conflicts_with_context("config_merge")
    # RR43-41: the old line compared over an EMPTY list (`or True`
    # smoke) — assert the filter's actual discrimination
    assert cfg_conflicts, "the filter must return the family's conflicts"
    # the pairs are (CalibrationConflict, ContextBundle) — task_type
    # rides the CONFLICT
    assert all(c.task_type == "config_merge" for c, _ in cfg_conflicts)
    assert len(cfg_conflicts) == len(ALL_CONFLICTS_BY_TASK["config_merge"])


def test_self_consistency_factor_forced():
    """--enable-factor enable_self_consistency adds it to the screening."""
    from capybase.probes import _two_phase_factors, _apply_design_point
    factors = _two_phase_factors(ModelConfig(model="m"),
                                 force_factors=("enable_self_consistency",))
    names = [f.name for f in factors]
    assert "enable_self_consistency" in names


def test_self_consistency_factor_low_is_the_current_setting():
    """The screening explores VARIATIONS of the known-good config: a
    factor's 'low' level is the CURRENT setting, the 'high' level the
    alternative — the law the docstring states and diverse_sampling and
    prompt_variants follow. With the mechanism already on in the config,
    the forced factor's low arm must measure it on: a hard-coded off
    low makes every later-epoch point inherit 'off' for the axis it
    does not vary, so the ranking runs with a tuned-on mechanism off
    while the baseline it must beat runs with it on."""
    from capybase.probes import _two_phase_factors
    on = ModelConfig(model="m", enable_self_consistency=True)
    factors = _two_phase_factors(on,
                                 force_factors=("enable_self_consistency",))
    f = next(f for f in factors if f.name == "enable_self_consistency")
    assert f.low is True and f.high is False
    off = ModelConfig(model="m", enable_self_consistency=False)
    factors = _two_phase_factors(off,
                                 force_factors=("enable_self_consistency",))
    f = next(f for f in factors if f.name == "enable_self_consistency")
    assert f.low is False and f.high is True


def test_apply_design_point_threads_self_consistency():
    """A design point setting enable_self_consistency=True reaches the config."""
    from capybase.probes import _apply_design_point
    from capybase.calibration_design import DesignPoint
    cfg = ModelConfig(model="m")
    point = DesignPoint(config_id="t", levels={"enable_self_consistency": True})
    applied, _ = _apply_design_point(cfg, point)
    assert applied.enable_self_consistency is True


def test_safety_profile_round_trip():
    """SafetyProfile round-trips through to_dict/from_dict."""
    from capybase.calibration_profile import ModelProfile, SafetyProfile
    mp = ModelProfile(model="m", max_tokens=4096,
                      safety=SafetyProfile(max_retries_per_unit=5))
    d = mp.to_dict()
    assert d["safety"]["max_retries_per_unit"] == 5
    mp2 = ModelProfile.from_dict(d)
    assert mp2 == mp
    assert mp2.safety.max_retries_per_unit == 5


def test_safety_profile_missing_is_default():
    """A profile without a SAFETY section loads with defaults (that section
    is optional); the PROMPT section is required (STRICT load)."""
    import pytest as _pytest
    from capybase.calibration_profile import ModelProfile
    _prompt = {"output_layout": "json_v6", "history_framing": "untrusted",
               "instruction_position": "bottom", "outline": "none",
               "example_limit": 2, "rule_emphasis": "plain",
               "conflict_summary_mode": "full", "side_ordering": "current_first",
               "parse_repair_mode": "auto_repair", "retry_schedule": "standard"}
    mp = ModelProfile.from_dict(
        {"model": "x", "max_tokens": 4096, "prompt": _prompt})
    assert mp.safety.is_default is True
    with _pytest.raises(ValueError, match="no 'prompt' section"):
        ModelProfile.from_dict({"model": "x", "max_tokens": 4096})


# ---------------------------------------------------------------------------
# S28-129/132: the calibration mirror draws lazily — samples is an upper
# limit with early exit on the first CORRECT draw; self-consistency keeps
# its batch (the vote needs the full set).
# ---------------------------------------------------------------------------


def _mirror_fixtures():
    from capybase.calibration_corpus import CALIBRATION_CONFLICTS
    from capybase.conflict_model import ContextBundle

    conflict = CALIBRATION_CONFLICTS[0]
    context = ContextBundle(primary_text="")
    return conflict, ContextBundle


def _scripted_client(responses):
    import json as _json

    from capybase.adapters.llm_openai import LLMResponse

    class Client:
        def __init__(self):
            self._responses = list(responses)
            self.calls = 0

        def complete(self, messages, **kw):
            self.calls += 1
            i = min(self.calls - 1, len(self._responses) - 1)
            # Every response is the DESIRED resolved_text, wrapped in the
            # resolve-prompt's JSON contract (a raw non-JSON response would
            # parse-fail to an empty candidate and never score correct).
            payload = _json.dumps({"resolved_text": self._responses[i],
                                   "explanation": "m"})
            return LLMResponse(text=payload,
                               raw={"_accumulated": {"finish_reason": "stop"}})

    return Client()


def test_mirror_early_exits_on_first_correct_draw():
    """samples=3 with a correct SECOND draw: exactly 2 completion requests
    (the third draw is never made — the ceiling is an upper limit), and the
    winner is the correct one."""
    from capybase.calibration_corpus import CALIBRATION_CONFLICTS
    from capybase.config import ModelConfig
    from capybase.probes import _resolve_under_config

    conflict = CALIBRATION_CONFLICTS[0]
    correct = conflict.expected_text
    client = _scripted_client(["def wrong(:\n", correct])
    winner, _lat = _resolve_under_config(
        client, ModelConfig(samples=3), conflict,
        __import__("capybase.conflict_model", fromlist=["ContextBundle"])
        .ContextBundle(primary_text=""))
    assert winner is not None and winner.resolved_text == correct
    assert client.calls == 2, (
        f"early exit expected 2 requests, got {client.calls}")


def test_mirror_all_wrong_returns_last_draw_at_ceiling():
    from capybase.calibration_corpus import CALIBRATION_CONFLICTS
    from capybase.config import ModelConfig
    from capybase.probes import _resolve_under_config

    conflict = CALIBRATION_CONFLICTS[0]
    client = _scripted_client(["def wrong(:\n"])
    winner, _lat = _resolve_under_config(
        client, ModelConfig(samples=3), conflict,
        __import__("capybase.conflict_model", fromlist=["ContextBundle"])
        .ContextBundle(primary_text=""))
    assert winner is not None  # the last draw is returned, scored as a miss
    assert client.calls == 3, "the ceiling must bound the requests"


def test_mirror_self_consistency_keeps_batch():
    """The batch exception: enable_self_consistency draws the FULL set (the
    vote needs it) even though the standard path is single-draw."""
    from capybase.calibration_corpus import CALIBRATION_CONFLICTS
    from capybase.config import ModelConfig
    from capybase.probes import _resolve_under_config

    conflict = CALIBRATION_CONFLICTS[0]
    client = _scripted_client(["    return 0\n"])
    winner, _lat = _resolve_under_config(
        client, ModelConfig(samples=3, enable_self_consistency=True),
        conflict, __import__("capybase.conflict_model",
                             fromlist=["ContextBundle"])
        .ContextBundle(primary_text=""))
    assert client.calls == 3, (
        f"self-consistency must draw the full batch, got {client.calls}")
    assert winner is not None


def test_rr17_56_transport_errors_are_named_in_the_failure_detail():
    """RR17-56 (fails pre-fix): every rung's exception was discarded
    — a mid-calibration auth expiry (401 on every rung) reported
    'no rung produced a complete parseable answer (tried ...)' and
    the operator tuned budgets instead of fixing the credential.
    The failure detail now carries the last few transport errors
    with their rung, type and message; a clean (unparseable-only)
    failure keeps the old detail shape."""
    from capybase.config import ModelConfig

    class _AuthExpired:
        def complete(self, *a, **k):
            raise RuntimeError("401 Unauthorized: token expired")

    result, fallback, _lat, first = probe_max_tokens(
        _AuthExpired(), ModelConfig())
    assert result.ok is False and first == 0
    assert "401 Unauthorized" in result.detail       # pre-fix: absent
    assert "RuntimeError" in result.detail
    from capybase.probes import _MAX_TOKENS_LADDER
    assert str(_MAX_TOKENS_LADDER[0]) in result.detail  # rung named
    # the unparseable-only shape keeps the old message (no errors list)
    class _Gibberish:
        def complete(self, *a, **k):
            from types import SimpleNamespace as NS
            return NS(text="not json", raw={
                "choices": [{"finish_reason": "stop"}]})

    result2, _fb2, _l2, _f2 = probe_max_tokens(
        _Gibberish(), ModelConfig())
    assert "errors" not in result2.detail
    assert "no rung produced" in result2.detail


def test_rr23_08_props_fallback_carries_authorization():
    """RR23-08 (fails pre-fix): /v1/models carried the Authorization
    header but the /props fallback never did — a llama-server behind
    --api-key (or an authenticating proxy) answered 401, the
    best-effort catch read it as 0, and the calibration profile
    permanently shipped context_window=0 (unbounded prompts into a
    small-window server). An authorizing /props now receives the
    bearer token; a keyless config sends no header."""
    import urllib.error
    from unittest.mock import patch

    models_body = b'{"data":[{"id":"vibethink"}]}'
    props_body = (b'{"default_generation_settings":'
                  b'{"params":{"n_ctx":8192}}}')
    seen = {}

    def demanding_opener(req, timeout=None):
        auth = req.headers.get("Authorization")
        if "/props" in req.full_url:
            seen["props_auth"] = auth
            if auth != "Bearer secret123":
                raise urllib.error.HTTPError(
                    req.full_url, 401, "Unauthorized", hdrs=None, fp=None)
            return _models_resp(props_body)
        seen["models_auth"] = auth
        return _models_resp(models_body)

    with patch("urllib.request.urlopen", side_effect=demanding_opener):
        r, window = probe_context_window(
            _cfg(api_key="secret123"))
    assert r.ok and window == 8192
    assert seen["props_auth"] == "Bearer secret123"
    assert seen["models_auth"] == "Bearer secret123"
    # a keyless config sends no Authorization header on either leg
    seen.clear()

    def plain_opener(req, timeout=None):
        if "/props" in req.full_url:
            seen["props_auth"] = req.headers.get("Authorization")
            return _models_resp(props_body)
        return _models_resp(models_body)

    with patch("urllib.request.urlopen", side_effect=plain_opener):
        r2, w2 = probe_context_window(ModelConfig(model="m", api_key=""))
    assert r2.ok and w2 == 8192
    assert seen["props_auth"] is None
