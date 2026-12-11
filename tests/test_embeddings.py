"""Tests for embedding-based RAG: the embeddings client, capability detection,
and the EmbeddingRetriever (cosine ranking + graceful fallback).

All via a fake embeddings client — no network. The retriever is tested behind
the same Protocol as LexicalRetriever, with controllable vectors so cosine
similarity is deterministic.
"""

from __future__ import annotations

import pytest

from capybase.conflict_model import HistoricalExample
from capybase.memory.embeddings import (
    EmbeddingsNotSupportedError,
    probe_embeddings_support,
)
from capybase.memory.retriever import EmbeddingRetriever, _cosine
from capybase.memory.store import Experience, ExperienceStore


# ---------------------------------------------------------------------------
# cosine helper
# ---------------------------------------------------------------------------


def test_cosine_identical_vectors_is_one():
    assert _cosine([1.0, 2.0, 3.0], [1.0, 2.0, 3.0]) == pytest.approx(1.0)


def test_cosine_orthogonal_is_zero():
    assert _cosine([1.0, 0.0], [0.0, 1.0]) == pytest.approx(0.0)


def test_cosine_zero_vector_is_zero():
    assert _cosine([0.0, 0.0], [1.0, 1.0]) == 0.0


def test_cosine_opposite_is_minus_one():
    assert _cosine([1.0, 1.0], [-1.0, -1.0]) == pytest.approx(-1.0)


# ---------------------------------------------------------------------------
# capability detection
# ---------------------------------------------------------------------------


class FakeEmbeddingsClient:
    """Returns deterministic vectors. Optionally simulates unsupported/failure."""

    def __init__(self, *, supported: bool = True, fail: bool = False,
                 vector_for=None):
        self.supported = supported
        self.fail = fail
        self._vector_for = vector_for or (lambda _t: [1.0, 0.0, 0.0])
        self.calls = 0

    def embed(self, texts):
        self.calls += 1
        if self.fail:
            raise RuntimeError("embeddings endpoint exploded")
        if not self.supported:
            raise EmbeddingsNotSupportedError("not supported")
        inputs = [texts] if isinstance(texts, str) else list(texts)
        return [list(self._vector_for(t)) for t in inputs]


def test_probe_embeddings_support_true_for_working_endpoint():
    client = FakeEmbeddingsClient(supported=True)
    assert probe_embeddings_support(client) is True


def test_probe_embeddings_support_false_when_unsupported():
    client = FakeEmbeddingsClient(supported=False)
    assert probe_embeddings_support(client) is False


def test_probe_embeddings_support_false_on_failure():
    client = FakeEmbeddingsClient(fail=True)
    assert probe_embeddings_support(client) is False


def test_probe_embeddings_support_false_on_empty_vector():
    client = FakeEmbeddingsClient(vector_for=lambda _t: [])
    assert probe_embeddings_support(client) is False


# ---------------------------------------------------------------------------
# EmbeddingRetriever — cosine ranking over the corpus
# ---------------------------------------------------------------------------


def _example(base: str, cur: str, rep: str, resolved: str = "OK") -> HistoricalExample:
    return HistoricalExample(summary="s", base=base, current=cur,
                             replayed=rep, resolved=resolved)


def _store_with(*examples: HistoricalExample, tmp_path) -> ExperienceStore:
    store = ExperienceStore(tmp_path / "exp.jsonl")
    for ex in examples:
        store.append(Experience(example=ex, outcome="accepted", language="python"))
    return store


def test_embedding_retriever_ranks_most_similar_first(tmp_path):
    # Three examples; query is semantically closest to the second.
    store = _store_with(
        _example("color = red", "color = blue", "color = red", "color = blue"),
        _example("shape = square", "shape = circle", "shape = square", "shape = circle"),
        _example("size = 1", "size = 2", "size = 1", "size = 2"),
        tmp_path=tmp_path,
    )
    # Map each example's signature to a distinct basis vector; query matches #2.
    basis = {0: [1.0, 0, 0], 1: [0, 1.0, 0], 2: [0, 0, 1.0]}
    def vec_for(text):
        for i, b in enumerate(basis.values()):
            # The build embeds signatures; the query embeds the new conflict text.
            return b if any(needle in text for needle in ("color", "shape", "size")) else [0, 0, 0]
    # Simpler: drive similarity by which keyword appears.
    def vec_kw(text):
        if "shape" in text:
            return [0, 1.0, 0]
        if "color" in text:
            return [1.0, 0, 0]
        if "size" in text:
            return [0, 0, 1.0]
        return [0, 0, 0]
    client = FakeEmbeddingsClient(vector_for=vec_kw)
    r = EmbeddingRetriever(store, client)
    results = r.retrieve("shape = x", k=3)
    assert results, "expected at least one match above the floor"
    # The shape example must rank first.
    assert "shape" in results[0].resolved


def test_embedding_retriever_filters_below_similarity_floor(tmp_path):
    store = _store_with(
        _example("aaa", "aaa", "aaa", "resolved-aaa"),
        tmp_path=tmp_path,
    )
    # Query vector orthogonal to the example vector → below floor → no results.
    client = FakeEmbeddingsClient(vector_for=lambda t: [1.0, 0.0] if "aaa" in t else [0.0, 1.0])
    r = EmbeddingRetriever(store, client)
    # Query "zzz" embeds to [0,1], orthogonal to the corpus [1,0] → cosine 0.
    assert r.retrieve("zzz", k=3) == []


def test_embedding_retriever_empty_corpus_returns_empty(tmp_path):
    store = _store_with(tmp_path=tmp_path)  # no examples
    client = FakeEmbeddingsClient()
    r = EmbeddingRetriever(store, client)
    assert r.retrieve("anything", k=3) == []


def test_embedding_retriever_falls_back_on_embed_failure(tmp_path):
    """If embedding fails at query time, retrieve returns [] (no few-shot),
    exactly as when the corpus is too small — never raises."""
    store = _store_with(_example("a", "b", "c"), tmp_path=tmp_path)
    # Build succeeds (supported), but the query embed fails.
    client = FakeEmbeddingsClient(supported=True)
    r = EmbeddingRetriever(store, client)
    r._build()  # populate cache
    # Now make query-time embed fail.
    client.fail = True
    assert r.retrieve("query", k=3) == []


def test_embedding_retriever_falls_back_when_build_embed_fails(tmp_path):
    """If the corpus embedding fails entirely, retrieve returns [] gracefully."""
    store = _store_with(_example("a", "b", "c"), tmp_path=tmp_path)
    client = FakeEmbeddingsClient(fail=True)
    r = EmbeddingRetriever(store, client)
    assert r.retrieve("query", k=3) == []


def test_embedding_retriever_language_filter(tmp_path):
    store = _store_with(_example("a", "b", "c"), tmp_path=tmp_path)
    client = FakeEmbeddingsClient(vector_for=lambda t: [1.0, 0.0])
    r = EmbeddingRetriever(store, client)
    r._build()
    # The stored experience is language="python"; asking for rust excludes it.
    assert r.retrieve("query", k=3, language="rust") == []
    assert r.retrieve("query", k=3, language="python") != []


def test_embedding_retriever_refresh_rebuilds_cache(tmp_path):
    store = _store_with(_example("a", "b", "c"), tmp_path=tmp_path)
    client = FakeEmbeddingsClient()
    r = EmbeddingRetriever(store, client)
    r._build()
    assert r._vectors is not None
    r.refresh()
    assert r._accepted is None and r._vectors is None


# ---------------------------------------------------------------------------
# probe_embeddings (calibrate integration)
# ---------------------------------------------------------------------------


def test_probe_embeddings_reports_unsupported_for_501(monkeypatch):
    """When the endpoint returns 501, probe_embeddings reports not-supported."""
    from capybase.config import ModelConfig
    from capybase.probes import probe_embeddings

    def fake_init(self, config, **kw):
        self.config = config
    monkeypatch.setattr(
        "capybase.memory.embeddings.OpenAIEmbeddingsClient.__init__", fake_init
    )
    monkeypatch.setattr(
        "capybase.memory.embeddings.OpenAIEmbeddingsClient.embed",
        lambda self, t: (_ for _ in ()).throw(EmbeddingsNotSupportedError("501")),
    )
    cfg = ModelConfig(base_url="http://x/v1", model="m")
    result = probe_embeddings(cfg)
    assert result.ok is False
    assert "embeddings" in result.detail.lower()


def test_probe_embeddings_reports_supported_when_working(monkeypatch):
    from capybase.config import ModelConfig
    from capybase.probes import probe_embeddings

    monkeypatch.setattr(
        "capybase.memory.embeddings.OpenAIEmbeddingsClient.__init__",
        lambda self, config, **kw: setattr(self, "config", config) or None,
    )
    monkeypatch.setattr(
        "capybase.memory.embeddings.OpenAIEmbeddingsClient.embed",
        lambda self, t: [[0.1, 0.2, 0.3]],
    )
    cfg = ModelConfig(base_url="http://x/v1", model="m")
    result = probe_embeddings(cfg)
    assert result.ok is True


def test_probe_embeddings_uses_embeddings_model_alias_not_completion(monkeypatch):
    """Multi-model llama-server: the embeddings slot only accepts the EMBEDDING
    model's id/alias, not the completion model's. probe_embeddings must construct
    the client with the embedding model name when given. Regression guard for the
    bug where the completion model name was sent to /v1/embeddings (→ 400 'model
    not found' → spurious unsupported verdict)."""
    from capybase.config import ModelConfig
    from capybase.probes import probe_embeddings

    seen_models: list[str] = []

    def fake_init(self, config, **kw):
        self.config = config
        seen_models.append(config.model)

    monkeypatch.setattr(
        "capybase.memory.embeddings.OpenAIEmbeddingsClient.__init__", fake_init
    )
    monkeypatch.setattr(
        "capybase.memory.embeddings.OpenAIEmbeddingsClient.embed",
        lambda self, t: [[0.1, 0.2, 0.3]],
    )
    # Completion model is "chat"; embedding slot is the alias "embed".
    cfg = ModelConfig(base_url="http://x/v1", model="chat")
    result = probe_embeddings(cfg, embeddings_model="embed")
    assert result.ok is True
    # The client was constructed with the EMBEDDING model, not "chat".
    assert seen_models == ["embed"], seen_models


def test_probe_embeddings_falls_back_to_completion_model_when_no_alias(monkeypatch):
    """When embeddings_model is empty (single-model server that also embeds), the
    probe reuses the completion model name — the original behavior."""
    from capybase.config import ModelConfig
    from capybase.probes import probe_embeddings

    seen_models: list[str] = []
    monkeypatch.setattr(
        "capybase.memory.embeddings.OpenAIEmbeddingsClient.__init__",
        lambda self, config, **kw: (seen_models.append(config.model), setattr(self, "config", config))[1],
    )
    monkeypatch.setattr(
        "capybase.memory.embeddings.OpenAIEmbeddingsClient.embed",
        lambda self, t: [[0.1, 0.2, 0.3]],
    )
    cfg = ModelConfig(base_url="http://x/v1", model="singlemodel")
    result = probe_embeddings(cfg, embeddings_model="")
    assert result.ok is True
    assert seen_models == ["singlemodel"], seen_models


def test_probe_embeddings_builds_client_on_embeddings_base_url(monkeypatch):
    """A second-host embeddings setup: the probe is one of the calibration's
    client builders, so it must accept the embeddings base_url and build its
    client on it — the run-time retriever honors ``memory.embeddings_base_url``
    and the capability verdict has to describe that same endpoint (red before
    the fix: the builder had no way to receive the host at all)."""
    from capybase.config import ModelConfig
    from capybase.probes import probe_embeddings

    seen_cfgs: list = []

    def fake_init(self, config, **kw):
        seen_cfgs.append(config)

    monkeypatch.setattr(
        "capybase.memory.embeddings.OpenAIEmbeddingsClient.__init__", fake_init
    )
    monkeypatch.setattr(
        "capybase.memory.embeddings.OpenAIEmbeddingsClient.embed",
        lambda self, t: [[0.1, 0.2, 0.3]],
    )
    cfg = ModelConfig(base_url="http://127.0.0.1:8000/v1", model="chat")
    result = probe_embeddings(
        cfg,
        embeddings_model="embed",
        embeddings_base_url="http://127.0.0.1:9997/v1",
    )
    assert result.ok is True
    assert len(seen_cfgs) == 1, seen_cfgs
    assert seen_cfgs[0].base_url == "http://127.0.0.1:9997/v1", seen_cfgs[0]
    assert seen_cfgs[0].model == "embed", seen_cfgs[0]


def test_rr19_18_empty_batch_is_not_a_request():
    """RR19-18 (fails pre-fix): embed([]) dispatched {"input": []} to the
    server — the OpenAI schema rejects it (HTTP 400, 'array cannot be
    empty'), so every filtered-to-nothing query list paid a guaranteed
    failing network roundtrip (probe pre-fix against an unroutable host:
    RuntimeError from the URLError path). Zero inputs are zero vectors —
    no request at all."""
    from capybase.config import ModelConfig
    from capybase.memory.embeddings import OpenAIEmbeddingsClient

    cfg = ModelConfig(model="emb", base_url="http://127.0.0.1:1")
    client = OpenAIEmbeddingsClient(cfg, timeout=0.2)
    assert client.embed([]) == []


def test_rr25_26_normalizer_and_response_validation():
    """RR25-26 (probes verbatim: a C block comment rode verbatim
    into the normalized body; a Rust raw string r#"hello # world"#
    matched the INNER "hello " as a plain string, left the closing
    # exposed, and the # line-comment rule then deleted the rest of
    the line — 'let s = r<STR>' instead of 'let s = r<STR>;
    let y = 2;'; two lifetimes on one line collapsed 'a>(x: &'
    into <STR>; probe_embeddings_support accepted a NaN vector).
    Block comments strip (single- and multi-line), raw strings and
    lifetimes and digit separators ride intact, char literals and
    Python shapes are unchanged, the transport failure family is
    complete, and the response validates shape, finiteness, and
    dimension uniformity."""
    import math
    from types import SimpleNamespace

    import pytest

    from capybase.memory.embeddings import (
        OpenAIEmbeddingsClient, normalize_body_for_embedding,
        probe_embeddings_support)

    n = normalize_body_for_embedding
    assert n("int x = 1; /* block */ return x;") == \
        "int x = 1; return x;"
    assert n("a();\n/* one\ntwo */\nb();") == "a(); b();"
    assert n('let s = r#"hello # world"#; let y = 2;') == \
        "let s = <STR>; let y = 2;"
    assert n('let s = br##"x"##; done();') == \
        "let s = <STR>; done();"
    assert n("fn foo<'a>(x: &'a str) -> &'a str { x }") == \
        "fn foo<'a>(x: &'a str) -> &'a str { x }"
    assert n("int n = 1'000'000; return n;") == \
        "int n = 1'000'000; return n;"
    assert n("char c = 'x'; return c;") == \
        "char c = <STR>; return c;"
    assert n('def f():\n    s = "a # b"  # note\n    return s') == \
        "def f(): s = <STR> return s"
    assert n('doc = """a # b"""\nreturn doc') == \
        "doc = <STR> return doc"

    class NaN:
        def embed(self, t):
            return [[float("nan")]]
    assert probe_embeddings_support(NaN()) is False

    class Ok:
        def embed(self, t):
            return [[0.1, 0.2]]
    assert probe_embeddings_support(Ok()) is True

    # the response validation through the real client
    import urllib.request
    import json as _json

    def _client():
        c = OpenAIEmbeddingsClient.__new__(
            OpenAIEmbeddingsClient)
        c.config = SimpleNamespace(
            base_url="http://x", model="m", api_key="k")
        c.timeout = 5
        return c

    def _with_body(body, data=None):
        cls = _client()
        payload = body if data is None else data

        class FakeResp:
            headers = {}
            def __enter__(self):
                return self
            def __exit__(self, *a):
                return False
            def read(self):
                return payload if isinstance(payload, bytes) \
                    else _json.dumps(payload).encode()

        def fake_urlopen(*a, **k):
            if isinstance(payload, Exception):
                raise payload
            return FakeResp()
        return cls, fake_urlopen

    good = {"data": [{"index": 0, "embedding": [0.1, 0.2]}]}
    bad_shapes = [
        [1, 2],                                   # non-dict body
        {"data": "nope"},                         # non-list data
        {"data": [{"index": 0, "embedding": [1.0]},
                  {"index": 1, "embedding": [1.0, 2.0]}]},
        # dimension disagreement
        {"data": [{"index": 0, "embedding": []}]},
        {"data": [{"index": 0}]},                 # no embedding
        {"data": [{"index": None, "embedding": [1.0]}]},
        {"data": [{"index": 0,
                   "embedding": [1.0, float("nan")]}]},
    ]
    orig = urllib.request.urlopen
    for payload in bad_shapes:
        cls, fake = _with_body(None, payload)
        urllib.request.urlopen = fake
        try:
            with pytest.raises(RuntimeError):
                cls.embed("t")
        finally:
            urllib.request.urlopen = orig
    cls, fake = _with_body(None, good)
    urllib.request.urlopen = fake
    try:
        assert cls.embed("t") == [[0.1, 0.2]]
    finally:
        urllib.request.urlopen = orig
    # the transport family: truncated JSON wraps as RuntimeError
    cls, fake = _with_body(None, b'{"data": [trunc')
    urllib.request.urlopen = fake
    try:
        with pytest.raises(RuntimeError):
            cls.embed("t")
    finally:
        urllib.request.urlopen = orig
