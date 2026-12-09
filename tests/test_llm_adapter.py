"""Tests for the OpenAI-compatible adapter, including SSE streaming.

The streaming path is exercised with a fake urllib that yields SSE data lines,
simulating how llama-server emits token-by-token chunks. This locks in the
behavior that keeps long generations alive on flaky links.
"""

from __future__ import annotations

import io
import json

import pytest

from capybase.adapters.llm_openai import OpenAICompatibleClient
from capybase.config import ModelConfig


def _cfg() -> ModelConfig:
    return ModelConfig(base_url="http://x/v1", model="m")


class FakeResp:
    """Mimics an http.client.HTTPResponse for SSE."""

    def __init__(self, lines: list[bytes], content_type: str = "text/event-stream"):
        self._buf = io.BytesIO(b"".join(lines))
        self.headers = {"Content-Type": content_type}

    def __iter__(self):
        # iterate line by line, preserving trailing newlines
        for line in self._buf:
            yield line

    def read(self) -> bytes:
        return self._buf.getvalue()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _sse_chunks(
    text: str,
    finish: str = "stop",
    logprobs: list[dict] | None = None,
) -> list[bytes]:
    """Build SSE data lines that stream `text` char-by-char then a finish.

    ``logprobs``, when given, is a list of per-token logprob entry dicts aligned
    to the content slices (each entry: ``{"token": ..., "logprob": ...}``). The
    delta then carries ``logprobs.content`` in the OpenAI streaming shape, which
    the adapter reduces to mean token-entropy.
    """
    lines: list[bytes] = []
    # Send content in small slices to simulate token streaming.
    step = 4
    for i in range(0, len(text), step):
        delta: dict = {"content": text[i : i + step]}
        if logprobs is not None:
            # Pair each slice with its logprob entry (cycle if fewer entries).
            entry = logprobs[(i // step) % len(logprobs)]
            delta["logprobs"] = {"content": [entry]}
        lines.append(b"data: " + json.dumps({"choices": [{"delta": delta}]}).encode() + b"\n")
    lines.append(
        b"data: "
        + json.dumps({"choices": [{"delta": {}, "finish_reason": finish}]}).encode()
        + b"\n"
    )
    lines.append(b"data: [DONE]\n")
    return lines


def _patch_urlopen(monkeypatch, resp: FakeResp):
    captured = {}

    def fake_urlopen(req, timeout=None):
        captured["timeout"] = timeout
        captured["url"] = req.full_url
        return resp

    monkeypatch.setattr("capybase.adapters.llm_openai.urllib.request.urlopen", fake_urlopen)
    return captured


def test_streaming_accumulates_content(monkeypatch):
    payload = '{"resolved_text": "    return 1", "needs_human": false}'
    cap = _patch_urlopen(monkeypatch, FakeResp(_sse_chunks(payload)))
    client = OpenAICompatibleClient(_cfg())
    resp = client.complete(
        [{"role": "user", "content": "hi"}],
        model="m", temperature=0.2, max_tokens=8192, json_mode=True,
    )
    assert resp.text == payload
    assert cap["timeout"] == 600  # default request_timeout_seconds


def test_streaming_records_finish_reason(monkeypatch):
    cap = _patch_urlopen(monkeypatch, FakeResp(_sse_chunks("abc", finish="length")))
    client = OpenAICompatibleClient(_cfg())
    resp = client.complete(
        [{"role": "user", "content": "hi"}],
        model="m", temperature=0.2, max_tokens=8192, json_mode=True,
    )
    assert resp.text == "abc"
    assert resp.raw["_accumulated"]["finish_reason"] == "length"


def test_non_stream_fallback(monkeypatch):
    """If the server ignores stream=true, fall back to single JSON object."""
    raw = {"choices": [{"message": {"content": "hello"}, "finish_reason": "stop"}]}
    resp_obj = FakeResp(
        [json.dumps(raw).encode()],
        content_type="application/json",
    )
    _patch_urlopen(monkeypatch, resp_obj)
    client = OpenAICompatibleClient(_cfg())
    resp = client.complete(
        [{"role": "user", "content": "hi"}],
        model="m", temperature=0.2, max_tokens=8192, json_mode=True,
    )
    assert resp.text == "hello"


def test_non_stream_fallback_carries_the_entropy(monkeypatch):
    """A server that answers a streaming request with one JSON body, and
    the body carries choices[0].logprobs.content: the single path dropped
    it, and the mean token entropy was absent with capture_token_entropy
    on — present on the batch path (complete_many) from the same body."""
    raw = {"choices": [{
        "message": {"content": "hello"},
        "logprobs": {"content": [{"token": "h", "logprob": -0.5},
                                 {"token": "e", "logprob": -1.5}]},
        "finish_reason": "stop"}]}
    resp_obj = FakeResp(
        [json.dumps(raw).encode()],
        content_type="application/json",
    )
    _patch_urlopen(monkeypatch, resp_obj)
    client = OpenAICompatibleClient(_entropy_cfg())
    resp = client.complete(
        [{"role": "user", "content": "hi"}],
        model="m", temperature=0.2, max_tokens=8192, json_mode=True,
    )
    assert resp.text == "hello"
    assert abs(resp.mean_token_entropy - 1.0) < 1e-6


def test_urlopen_error_becomes_runtime_error(monkeypatch):
    import urllib.error

    def fake_urlopen(req, timeout=None):
        raise urllib.error.URLError("boom")

    monkeypatch.setattr("capybase.adapters.llm_openai.urllib.request.urlopen", fake_urlopen)
    client = OpenAICompatibleClient(_cfg())
    with pytest.raises(RuntimeError, match="LLM request failed"):
        client.complete(
            [{"role": "user", "content": "hi"}],
            model="m", temperature=0.2, max_tokens=8192, json_mode=True,
        )


def test_early_termination_on_complete_answer(monkeypatch):
    """Once a complete ```json block arrives, stop reading even if more would come."""
    payload = '{"resolved_text": "    return 1", "needs_human": false}'
    babble = "This is trailing prose the model emits after answering. " * 50
    # Build SSE chunks: the JSON block (with closing fence), then babble.
    json_lines = _sse_chunks(payload)
    babble_lines = _sse_chunks(babble, finish="stop")
    resp = FakeResp(json_lines + babble_lines)
    _patch_urlopen(monkeypatch, resp)
    client = OpenAICompatibleClient(_cfg())
    out = client.complete(
        [{"role": "user", "content": "hi"}],
        model="m", temperature=0.2, max_tokens=8192, json_mode=True,
    )
    # The answer is present...
    assert json.loads(out.text)["resolved_text"] == "    return 1"
    # ...and early termination fired (no babble read, finish_reason absent).
    assert out.raw["_accumulated"]["early_terminated"] is True
    assert babble not in out.text


def test_no_early_termination_without_complete_answer(monkeypatch):
    """No fenced JSON -> keep reading until [DONE]."""
    lines = _sse_chunks("just thinking, no json yet", finish="stop")
    resp = FakeResp(lines)
    _patch_urlopen(monkeypatch, resp)
    client = OpenAICompatibleClient(_cfg())
    out = client.complete(
        [{"role": "user", "content": "hi"}],
        model="m", temperature=0.2, max_tokens=8192, json_mode=True,
    )
    assert out.raw["_accumulated"]["early_terminated"] is False
    assert out.raw["_accumulated"]["finish_reason"] == "stop"


# ---------------------------------------------------------------------------
# TECP token-entropy capture: the adapter reduces the API's
# per-token logprobs to a scalar mean token-entropy (mean negative log-prob).
# ---------------------------------------------------------------------------


def _entropy_cfg() -> ModelConfig:
    cfg = ModelConfig(base_url="http://x/v1", model="m")
    cfg.capture_token_entropy = True
    return cfg


def test_entropy_captured_as_mean_negative_logprob(monkeypatch):
    """When capture_token_entropy is on, logprobs in the stream reduce to the
    mean of -logprob over the emitted tokens."""
    payload = '{"resolved_text": "    return 1", "needs_human": false}'
    # Two logprob entries: -0.5 (NLL 0.5) and -1.5 (NLL 1.5) → mean NLL 1.0.
    lps = [{"token": "a", "logprob": -0.5}, {"token": "b", "logprob": -1.5}]
    cap = _patch_urlopen(monkeypatch, FakeResp(_sse_chunks(payload, logprobs=lps)))
    client = OpenAICompatibleClient(_entropy_cfg())
    resp = client.complete(
        [{"role": "user", "content": "hi"}],
        model="m", temperature=0.2, max_tokens=8192, json_mode=True,
    )
    assert resp.text == payload
    assert resp.mean_token_entropy is not None
    assert abs(resp.mean_token_entropy - 1.0) < 1e-6


def test_entropy_none_when_flag_off(monkeypatch):
    """capture_token_entropy off → adapter never requests/reads logprobs, so
    mean_token_entropy stays None (the default, zero-cost path)."""
    payload = '{"resolved_text": "    return 1", "needs_human": false}'
    lps = [{"token": "a", "logprob": -0.5}, {"token": "b", "logprob": -1.5}]
    _patch_urlopen(monkeypatch, FakeResp(_sse_chunks(payload, logprobs=lps)))
    client = OpenAICompatibleClient(_cfg())  # flag off
    resp = client.complete(
        [{"role": "user", "content": "hi"}],
        model="m", temperature=0.2, max_tokens=8192, json_mode=True,
    )
    assert resp.mean_token_entropy is None


def test_entropy_none_when_stream_has_no_logprobs(monkeypatch):
    """Even with the flag on, a server that emits no logprobs yields None — the
    system degrades gracefully rather than crashing."""
    payload = '{"resolved_text": "    return 1", "needs_human": false}'
    _patch_urlopen(monkeypatch, FakeResp(_sse_chunks(payload)))  # no logprobs
    client = OpenAICompatibleClient(_entropy_cfg())
    resp = client.complete(
        [{"role": "user", "content": "hi"}],
        model="m", temperature=0.2, max_tokens=8192, json_mode=True,
    )
    assert resp.mean_token_entropy is None


def test_request_body_omits_logprobs_when_flag_off(monkeypatch):
    """The logprobs keys are absent from the request body unless opted in — so
    deployments that don't capture entropy see an unchanged request shape."""
    import urllib.request as ur

    captured = {}

    def fake_urlopen(req, timeout=None):
        captured["body"] = json.loads(req.data.decode("utf-8"))
        return FakeResp(_sse_chunks('{"resolved_text": "x", "needs_human": false}'))

    monkeypatch.setattr("capybase.adapters.llm_openai.urllib.request.urlopen", fake_urlopen)
    client = OpenAICompatibleClient(_cfg())
    client.complete(
        [{"role": "user", "content": "hi"}],
        model="m", temperature=0.2, max_tokens=8192, json_mode=True,
    )
    assert "logprobs" not in captured["body"]
    assert "top_logprobs" not in captured["body"]


def test_request_body_includes_logprobs_when_flag_on(monkeypatch):
    """Opting in adds the logprobs keys to the request body."""
    captured = {}

    def fake_urlopen(req, timeout=None):
        captured["body"] = json.loads(req.data.decode("utf-8"))
        return FakeResp(_sse_chunks('{"resolved_text": "x", "needs_human": false}'))

    monkeypatch.setattr("capybase.adapters.llm_openai.urllib.request.urlopen", fake_urlopen)
    client = OpenAICompatibleClient(_entropy_cfg())
    client.complete(
        [{"role": "user", "content": "hi"}],
        model="m", temperature=0.2, max_tokens=8192, json_mode=True,
    )
    assert captured["body"]["logprobs"] is True
    assert captured["body"]["top_logprobs"] == 1


def test_request_body_omits_response_format_when_json_mode_off(monkeypatch):
    """``json_mode=False`` (set by ``capybase calibrate`` when a server rejects
    ``response_format``) must drop the key from the body so resolution can fall
    back to the fenced-JSON parser."""
    captured = {}

    def fake_urlopen(req, timeout=None):
        captured["body"] = json.loads(req.data.decode("utf-8"))
        return FakeResp(_sse_chunks('{"resolved_text": "x", "needs_human": false}'))

    monkeypatch.setattr("capybase.adapters.llm_openai.urllib.request.urlopen", fake_urlopen)
    client = OpenAICompatibleClient(_cfg())
    client.complete(
        [{"role": "user", "content": "hi"}],
        model="m", temperature=0.2, max_tokens=8192, json_mode=False,
    )
    assert "response_format" not in captured["body"]


def test_non_stream_many_carries_per_choice_entropy(monkeypatch):
    """The server-side-n (complete_many) non-streaming path surfaces logprobs
    per choice via choices[i].logprobs.content[]."""
    raw = {
        "choices": [
            {
                "message": {"content": "first"},
                "logprobs": {"content": [{"token": "f", "logprob": -0.2}]},
                "finish_reason": "stop",
            },
            {
                "message": {"content": "second"},
                # No logprobs on this choice → None.
                "finish_reason": "stop",
            },
        ]
    }
    resp_obj = FakeResp(
        [json.dumps(raw).encode()],
        content_type="application/json",
    )
    _patch_urlopen(monkeypatch, resp_obj)
    client = OpenAICompatibleClient(_entropy_cfg())
    out = client.complete_many(
        [{"role": "user", "content": "hi"}],
        model="m", temperature=0.2, max_tokens=8192, json_mode=True, n=2,
    )
    assert len(out) == 2
    assert out[0].text == "first"
    assert abs(out[0].mean_token_entropy - 0.2) < 1e-6
    assert out[1].text == "second"
    assert out[1].mean_token_entropy is None


def test_rr_f14_open_think_block_never_terminates(monkeypatch):
    """RR-F-14: a reasoning model DRAFTS {'resolved_text': ...} inside
    <think> — the draft may be revised or rejected; an unclosed think
    block means still-thinking and must never terminate the stream."""
    from capybase.adapters.llm_openai import _has_complete_answer
    draft = 'Reasoning... {"resolved_text": "    return 1"} maybe not'
    assert _has_complete_answer(f"<think>\n{draft}") is False
    assert _has_complete_answer(
        f"<think>\n{draft}\n</think>\nmore prose") is False, (
        "a CLOSED think block's superseded draft must not terminate")


def test_rr_f14_closed_think_draft_does_not_terminate_stream(monkeypatch):
    """The stream shape: a closed think block whose INTERIOR drafted the
    answer, then the REAL answer, then babble. Pre-fix the bare-scan
    terminated on the DRAFT (wrong answer, real one never read)."""
    think = ('<think>let me try {"resolved_text": "    return 1"} — no, '
             'revise</think>\n')
    real = '{"resolved_text": "    return 2", "needs_human": false}'
    babble = "Trailing prose. " * 50
    resp = FakeResp(_sse_chunks(think + real) + _sse_chunks(
        babble, finish="stop"))
    _patch_urlopen(monkeypatch, resp)
    client = OpenAICompatibleClient(_cfg())
    out = client.complete(
        [{"role": "user", "content": "hi"}],
        model="m", temperature=0.2, max_tokens=8192, json_mode=True,
    )
    assert "    return 2" in out.text          # the REAL answer read
    assert babble not in out.text              # terminated at the answer
    assert out.raw["_accumulated"]["early_terminated"] is True
    assert "    return 1" not in out.text.replace(
        think, ""), "the draft must not be the served answer"


def test_rr_f14_bare_dict_with_fence_present_does_not_terminate(monkeypatch):
    """RR-F-14(b): with a fence present the answer is fence-delimited —
    a balanced dict in prose/merged code (a file embedding a
    resolved_text literal) is CONTENT; the bare scan runs only with no
    fence at all."""
    from capybase.adapters.llm_openai import _has_complete_answer
    prose = 'merged file says {"resolved_text": "embedded"} end\n```json\n{"partial'
    assert _has_complete_answer(prose) is False
    # no fence at all: a complete bare dict IS the streaming answer
    assert _has_complete_answer('pre\n{"resolved_text": "ok"}') is True


def test_rr_f14_complete_many_has_the_400_fallback(monkeypatch):
    """RR-F-14: complete_many lacked complete's response_format-400
    fallback — every consensus batch on a 400-rejecting server degraded
    to N sequential completes, each burning its own 400. The first
    request 400s; the retry carries no response_format and succeeds."""
    import urllib.error
    calls: list[dict] = []

    ok_body = {"choices": [
        {"message": {"content": "a"}, "finish_reason": "stop"},
        {"message": {"content": "b"}, "finish_reason": "stop"},
    ]}

    def fake_urlopen(req, timeout=None):
        body = json.loads(req.data.decode("utf-8"))
        calls.append(body)
        if "response_format" in body:
            err = urllib.error.HTTPError(
                req.full_url, 400,
                "response_format not supported",
                hdrs=None, fp=None)

            class _R:
                def read(self):
                    return (b'{"error": {"message": '
                            b'"response_format json_object unsupported"}}')
            err.read = _R().read
            raise err
        return FakeResp([json.dumps(ok_body).encode()],
                        content_type="application/json")

    monkeypatch.setattr(
        "capybase.adapters.llm_openai.urllib.request.urlopen",
        fake_urlopen)
    client = OpenAICompatibleClient(_cfg())
    out = client.complete_many(
        [{"role": "user", "content": "hi"}],
        model="m", temperature=0.2, max_tokens=8192,
        json_mode=True, n=2,
    )
    assert [r.text for r in out] == ["a", "b"]
    assert len(calls) == 2
    assert "response_format" not in calls[1], (
        "the retry drops the rejected response_format")


def test_open_tilde_fence_keeps_the_stream_reading():
    """The streaming early-stop guard must toggle on the fence grammar —
    backtick AND tilde runs (CommonMark §4.5). With only the backtick
    spelling, a still-open ~~~ fence left the guard's _open False and
    the bare balanced-object scan answered the DRAFT dict from the
    closed earlier fence while the real answer was still streaming —
    the early termination the guard pins for backticks. A closed tilde
    fence must parse as the answer through the fence path, not the
    scan."""
    from capybase.adapters.llm_openai import (
        _has_complete_answer, _try_parse_complete)

    partial = ('Here is a draft:\n~~~json\n'
               '{"resolved_text": "draft"}\n~~~\n'
               'Now the real answer:\n~~~json\n'
               '{"resolved_text": "real_part')
    assert _try_parse_complete(partial) == ({}, [])
    assert _has_complete_answer(partial) is False
    closed = '~~~json\n{"resolved_text": "real"}\n~~~\n'
    got, _warnings = _try_parse_complete(closed)
    assert got == {"resolved_text": "real"}


def test_rr25_25_token_nlls_usage_open_fence():
    """RR25-25 (probes verbatim: a bool logprob read as -1.0 and a
    -inf logprob poisoned the mean with inf; a draft closed fence
    followed by an OPEN second fence early-terminated the stream
    and returned {'resolved_text': 'draft'}). The token NLLs ride
    the stream (never per-chunk means — a 1-token chunk at 10.0
    beside a 9-token zero chunk read 5.0, not the true 1.0), bool
    and non-finite logprobs refuse, streaming usage is captured,
    a non-dict body is a named transport failure, and an unclosed
    trailing fence never terminates."""
    from capybase.adapters.llm_openai import (
        LLMResponse, OpenAICompatibleClient, _extract_token_nlls,
        _has_complete_answer, _mean_token_entropy_from_logprobs,
        _try_parse_complete)

    assert _mean_token_entropy_from_logprobs(
        [{"logprob": True}]) is None
    assert _mean_token_entropy_from_logprobs(
        [{"logprob": float("-inf")}]) is None
    assert _extract_token_nlls(
        [{"logprob": -0.5}, {"logprob": "nan"},
         {"logprob": False}, {"logprob": -1.5}]) == [0.5, 1.5]

    partial = ('Here is a draft:\n```json\n'
               '{"resolved_text": "draft"}\n```\n'
               'Now the real answer:\n```json\n'
               '{"resolved_text": "real_part')
    assert _try_parse_complete(partial) == ({}, [])
    assert _has_complete_answer(partial) is False
    closed = ('Draft:\n```json\n{"resolved_text": "draft"}\n```\n'
              'Real:\n```json\n{"resolved_text": "real"}\n```\n')
    got, _ = _try_parse_complete(closed)
    assert got == {"resolved_text": "real"}

    # the streaming reader: token-weighted entropy + usage capture
    import json as _json
    from types import SimpleNamespace
    from capybase.config import ModelConfig

    class FakeResp:
        headers = {"Content-Type": "text/event-stream"}
        def __iter__(self):
            body = "\n".join(
                "data: " + _json.dumps(chunk) for chunk in [
                    {"choices": [{"delta": {"content": "a"}}],
                     "choices_": None},
                    {"choices": [{"delta": {"content": "b",
                                            "logprobs": {"content": [
                                                {"logprob": -10.0}]}}}]},
                    {"choices": [{"delta": {"content": "c",
                                            "logprobs": {"content": [
                                                {"logprob": 0.0}] * 9}}}]},
                    {"choices": [], "usage": {"prompt_tokens": 7,
                                              "completion_tokens": 3}},
                ]) + "\ndata: [DONE]\n"
            return iter([ln.encode() + b"\n"
                         for ln in body.splitlines()])
        def __enter__(self):
            return self
        def __exit__(self, *a):
            return False

    client = OpenAICompatibleClient.__new__(OpenAICompatibleClient)
    client.config = SimpleNamespace(
        capture_token_entropy=True,
        request_timeout_seconds=5,
        generation_timeout_seconds=30)
    import urllib.request
    orig_urlopen = urllib.request.urlopen
    urllib.request.urlopen = lambda *a, **k: FakeResp()
    try:
        resp = client._read_stream(None, "http://x")
    finally:
        urllib.request.urlopen = orig_urlopen
    assert resp.usage_prompt_tokens == 7
    assert resp.usage_completion_tokens == 3
    # 10 tokens: one at 10.0, nine at 0.0 -> mean 1.0 (the old
    # average-of-chunk-means read 5.0)
    assert abs(resp.mean_token_entropy - 1.0) < 1e-9
