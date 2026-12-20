"""REVIEW-REPORT-45 / Round 57 — Phase 1, wave 6: THE MEMORY-ABSTAIN
LAW (RR57-86/87/88).

- RR57-86: a torn multibyte byte is a NAMED-SKIP row — the corpus
  load barrier decodes per line INSIDE the try (the text iterator
  raised UnicodeDecodeError OUTSIDE it and crashed the entire load;
  context_builder converted the crash into silently zero few-shot
  for the rest of the session).
- RR57-87: the lexical tokenizer carries a CJK fallback — CJK runs
  ride as bigrams (the ASCII class consumed them as separators: a
  Chinese document tokenized to nothing and a CJK query returned
  [], the row unreachable by its content forever, silently).
- RR57-88: the quality floor respects the wrapped retriever's OWN
  scale — the hybrid/RRF fusion declares score_scale="rank" (max
  ~2/60) and the cosine-default 0.55 floor no longer voids the
  repair few-shot seat; similarity-scale retrievers stay floored.
"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path
from types import SimpleNamespace


def test_rr57_86_torn_byte_is_a_named_skip_not_a_crash():
    from capybase.memory.store import ExperienceStore
    d = tempfile.mkdtemp()
    p = Path(d) / "store.jsonl"
    p.write_bytes(b'{"torn": "line\xcf\xff')  # a mid-character tear
    s = ExperienceStore(p)
    rows = list(iter(s))       # must not raise
    assert rows == []
    assert s.count_unreadable() == 1


def test_rr57_87_cjk_bigrams_reach_the_memory():
    from capybase.memory.retriever import tokenize
    toks = tokenize("重构解析器的冲突处理")
    assert toks, "the CJK document tokenized to nothing"
    assert "重构" in toks and "冲突" in toks  # bigrams, not noise
    # ASCII behavior unchanged ("def" is the tokenizer's own stopword)
    assert tokenize("def foo_bar():") == ["foo", "bar"]


def test_a_lone_cjk_character_is_no_token():
    """The fallback carried a branch for a run of one CJK character,
    and the final filter drops every one-character token: the branch
    could not produce a token. Bigrams alone are the law, so a run of
    one character yields none."""
    from capybase.memory.retriever import tokenize

    assert tokenize("策") == []
    assert tokenize("策略") == ["策略"]
    assert tokenize("策略方") == ["策略", "略方"]


def test_rr57_88_the_floor_respects_the_scale():
    from capybase.memory.retriever import (
        HybridRetriever,
        QualityFilteredRetriever,
    )
    assert HybridRetriever.score_scale == "rank"
    store = SimpleNamespace(accepted=lambda: [])
    ex = SimpleNamespace(summary="p:u", base="b", current="c",
                         replayed="r", resolved="x")

    class _Rank:
        score_scale = "rank"

    class _Sim:
        pass

    rank_q = QualityFilteredRetriever(
        _Rank(), store, max_retries=-1, min_score=0.55)
    assert len(rank_q._filtered([(0.03, ex)], k=3)) == 1
    sim_q = QualityFilteredRetriever(
        _Sim(), store, max_retries=-1, min_score=0.55)
    assert len(sim_q._filtered([(0.03, ex)], k=3)) == 0


def test_the_floor_respects_the_scale_on_the_explained_path_too():
    """The wrapper has two seats and the scale was read at one of them. The
    context builder prefers the explained path, and there a hybrid's fused
    score (0.033 against the 0.55 cosine floor) was dropped: under a hybrid
    retriever every repair example was void on the path production takes."""
    from capybase.memory.retriever import (
        QualityFilteredRetriever, RetrievalExplanation)

    ex = SimpleNamespace(summary="p:u", base="b", current="c",
                         replayed="r", resolved="x")

    def _inner(scale):
        class _Inner:
            def retrieve_explained(self, query, **kw):
                return [(RetrievalExplanation(score=0.033, prior_outcome=""),
                         ex)]

            def retrieve_scored(self, query, **kw):
                return [(0.033, ex)]
        _Inner.score_scale = scale
        return _Inner()

    store = SimpleNamespace(accepted=lambda: [])
    rank_q = QualityFilteredRetriever(
        _inner("rank"), store, max_retries=-1, min_score=0.55)
    assert len(rank_q.retrieve_explained("q", k=3)) == 1
    sim_q = QualityFilteredRetriever(
        _inner("similarity"), store, max_retries=-1, min_score=0.55)
    assert len(sim_q.retrieve_explained("q", k=3)) == 0
    # the retry-count filter still applies on the rank scale
    tired = SimpleNamespace(accepted=lambda: [
        SimpleNamespace(example=ex, retry_count=5)])
    gated = QualityFilteredRetriever(
        _inner("rank"), tired, max_retries=2, min_score=0.55)
    assert gated.retrieve_explained("q", k=3) == []
