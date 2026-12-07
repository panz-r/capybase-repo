"""Round 38 (REVIEW-REPORT-26) Phase 1 pins — the streaming client.

RR38-01: the in-stream generation-deadline raise must carry the
fail-fast carve-out's marker ("exceeded hard deadline") — the worker
wrap prefixes "LLM request failed: ", and the classifier's retryable
arm matches exactly that phrase, so the stall was re-routed into the
retryable class and the ladder relit the same prompt for another
full generation window (the queue-level twin was already fail-fast;
only the in-stream spelling lagged).

RR38-10: early-terminated streams must still carry usage — a usage
block can only arrive AFTER the answer's fence closes, so the old
break exited before any usage-carrying chunk and every fast-path
call booked zero tokens in the cost ledger.

§2.N companions: the non-stream usage intake walls NaN/string token
counts (json.loads admits NaN/Infinity; either poisons the ledger's
sum, and NaN never trips a budget comparison).
"""
import json
import time
from types import SimpleNamespace

import pytest

from capybase.adapters.llm_openai import (
    OpenAICompatibleClient, _from_non_stream, _is_retryable,
)
from capybase.config import ModelConfig


class _SSE:
    """Minimal SSE response double for direct _read_stream drives."""

    def __init__(self, lines, sleeper=None):
        self._lines = lines
        self._sleeper = sleeper

    headers = {"Content-Type": "text/event-stream"}

    def __iter__(self):
        for ln in self._lines:
            if self._sleeper is not None:
                self._sleeper(ln)
            yield ln

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _content_lines(*pieces):
    return [b"data: " + json.dumps(
        {"choices": [{"delta": {"content": p}}]}).encode() + b"\n"
        for p in pieces]


def test_rr38_01_instream_deadline_is_fail_fast(monkeypatch):
    """Red pre-fix: the in-stream raise said "exceeded total deadline"
    — _attempt's wrap prefixes "LLM request failed: " and the
    classifier's retryable arm matches exactly that, so the stall was
    re-routed into the retryable class (the ladder then relit the
    same stalled prompt, burning another full generation window and
    abandoning a daemon thread per attempt)."""
    import urllib.request

    def slow_after_first(ln):
        if ln is not None and ln.startswith(b"data"):
            pass

    state = {"n": 0}

    def sleeper(ln):
        state["n"] += 1
        if state["n"] == 2:
            time.sleep(0.35)          # past the 0.2s generation window

    lines = [
        b'data: {"choices": [{"delta": {"content": "x"}}]}\n',
        b'data: {"choices": [{"delta": {"content": "y"}}]}\n',
        b"data: [DONE]\n",
    ]
    monkeypatch.setattr(
        urllib.request, "urlopen",
        lambda *a, **k: _SSE(lines, sleeper))
    cfg = ModelConfig(base_url="http://x/v1", model="m")
    cfg.generation_timeout_seconds = 0.2
    cfg.request_timeout_seconds = 5
    client = OpenAICompatibleClient(cfg)
    with pytest.raises(RuntimeError) as ei:
        client._read_stream(None, "http://x")
    inner = str(ei.value)
    assert "exceeded hard deadline" in inner        # pre-fix: "total"
    wrapped = RuntimeError(f"LLM request failed: {inner}")
    assert _is_retryable(wrapped) is False          # pre-fix: True
    # Control: the queue-level twin was already fail-fast and must
    # stay that way (RR38-01 changes the in-stream spelling only).
    assert _is_retryable(RuntimeError(
        "LLM request exceeded hard deadline (180s); "
        "aborting stalled connection")) is False


def test_rr38_10_early_stop_still_carries_usage(monkeypatch):
    """Red pre-fix: the early-stop break fired the moment the fenced
    answer completed — before ANY usage-carrying chunk could arrive —
    so usage rode back None/None and the ledger's (p or 0) booked the
    fast-path majority as zero tokens."""
    import urllib.request

    answer = '```json\n{"resolved_text": "x = 1"}\n```\n'
    lines = _content_lines(answer[:4], answer[4:8], answer[8:])
    # Post-answer babble, then the usage tail a server emits once
    # generation actually finishes, then [DONE].
    lines.append(b"data: " + json.dumps(
        {"choices": [{"delta": {"content": "trailing babble"}}]}
    ).encode() + b"\n")
    lines.append(b"data: " + json.dumps(
        {"choices": [{"delta": {}}],
         "usage": {"prompt_tokens": 37, "completion_tokens": 91}}
    ).encode() + b"\n")
    lines.append(b"data: [DONE]\n")
    monkeypatch.setattr(
        urllib.request, "urlopen", lambda *a, **k: _SSE(lines))
    cfg = ModelConfig(base_url="http://x/v1", model="m")
    cfg.generation_timeout_seconds = 30
    cfg.request_timeout_seconds = 5
    client = OpenAICompatibleClient(cfg)
    out = client._read_stream(None, "http://x")
    assert out.raw["_accumulated"]["early_terminated"] is True
    assert out.usage_prompt_tokens == 37            # pre-fix: None
    assert out.usage_completion_tokens == 91        # pre-fix: None
    assert "trailing babble" not in out.text        # the drain never
    assert out.text == answer                       #   accumulates


def test_rr38_10_drain_cap_bounds_a_silent_server(monkeypatch):
    """The drain is best-effort accounting, never a delay the fast
    path pays: a server that answers and then streams babble with no
    usage tail must be released by the cap, with the completed answer
    intact and usage honestly None (absent, not zero-faked)."""
    import urllib.request

    answer = '```json\n{"resolved_text": "y = 2"}\n```\n'
    babble = [b"data: " + json.dumps(
        {"choices": [{"delta": {"content": "babble"}}]}).encode() + b"\n"]

    class Endless:
        headers = {"Content-Type": "text/event-stream"}

        def __iter__(self):
            yield from _content_lines(answer[:5], answer[5:])
            while True:
                time.sleep(0.05)
                yield babble[0]

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(urllib.request, "urlopen",
                        lambda *a, **k: Endless())
    client = OpenAICompatibleClient.__new__(OpenAICompatibleClient)
    client.config = SimpleNamespace(
        capture_token_entropy=False,
        request_timeout_seconds=5,
        generation_timeout_seconds=30,
        early_stop_usage_drain_seconds=0.2)
    t0 = time.monotonic()
    out = client._read_stream(None, "http://x")
    assert time.monotonic() - t0 < 2.0
    assert out.raw["_accumulated"]["early_terminated"] is True
    assert out.usage_prompt_tokens is None
    assert out.usage_completion_tokens is None
    assert out.text == answer


def test_rr38_usage_intake_walls_nonfinite_and_string_counts():
    """§2.N companion at the NON-STREAM seat (the streaming seat
    already walls): json.loads admits NaN/Infinity (Python literal
    parse below), and a nonconforming server can send counts as
    strings or bools — each poisons the ledger's sum (NaN never trips
    a budget comparison) or miscounts by 1."""
    raw = json.loads(
        '{"choices": [{"message": {"content": "ok"},'
        ' "finish_reason": "stop"}],'
        ' "usage": {"prompt_tokens": NaN, "completion_tokens": "91",'
        ' "total_tokens": true}}')
    out = _from_non_stream(raw)
    assert out.usage_prompt_tokens is None          # pre-fix: nan
    assert out.usage_completion_tokens is None      # pre-fix: "91"
    good = _from_non_stream({
        "choices": [{"message": {"content": "ok"}}],
        "usage": {"prompt_tokens": 37, "completion_tokens": 91}})
    assert good.usage_prompt_tokens == 37
    assert good.usage_completion_tokens == 91


def test_rr38_non_stream_intake_reads_the_logprobs():
    """The non-stream seat read the usage and the finish reason and
    dropped choices[0].logprobs.content, which the batch seat reduces to
    the mean token entropy. A body without logprobs, or with a logprobs
    that is not the object the API documents, yields None."""
    def _body(logprobs):
        choice = {"message": {"content": "ok"}}
        if logprobs is not None:
            choice["logprobs"] = logprobs
        return {"choices": [choice]}

    content = [{"token": "a", "logprob": -0.5}, {"token": "b", "logprob": -1.5}]
    out = _from_non_stream(_body({"content": content}))
    assert out.mean_token_entropy is not None
    assert abs(out.mean_token_entropy - 1.0) < 1e-6
    assert _from_non_stream(_body(None)).mean_token_entropy is None
    assert _from_non_stream(_body("none")).mean_token_entropy is None
    assert _from_non_stream(_body({"content": []})).mean_token_entropy is None


def test_rr38_streaming_usage_intake_walls_too(monkeypatch):
    """The drain's own capture must use the same typed wall: a NaN or
    string count in the usage tail rides None, never the raw value."""
    import urllib.request

    answer = '```json\n{"resolved_text": "z = 3"}\n```\n'
    lines = _content_lines(answer[:4], answer[4:])
    lines.append(b"data: " + json.dumps(
        {"choices": [], "usage": json.loads(
            '{"prompt_tokens": Infinity, "completion_tokens": "5"}')}
    ).encode() + b"\n")
    lines.append(b"data: [DONE]\n")
    monkeypatch.setattr(
        urllib.request, "urlopen", lambda *a, **k: _SSE(lines))
    cfg = ModelConfig(base_url="http://x/v1", model="m")
    cfg.generation_timeout_seconds = 30
    cfg.request_timeout_seconds = 5
    client = OpenAICompatibleClient(cfg)
    out = client._read_stream(None, "http://x")
    assert out.raw["_accumulated"]["early_terminated"] is True
    assert out.usage_prompt_tokens is None
    assert out.usage_completion_tokens is None
    assert out.text == answer
