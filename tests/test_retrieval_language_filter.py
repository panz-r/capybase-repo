"""A language-filtered embedding retrieval must not stand at the
"never called" status.

Synthetic: a store holding one accepted experience (python) and a
healthy endpoint, retrieved with a language no row carries. The language
filter empties the scored list while the store and its vectors are
non-empty; both status arms need a non-empty scored list, so the status
stood at "" — the value the vocabulary reserves for a retriever that
never ran. The orchestrator journals only statuses that begin with
"abstained", so a retrieval that made an endpoint request was
indistinguishable in the journal from one that never ran.
"""

from capybase.conflict_model import HistoricalExample
from capybase.memory.retriever import EmbeddingRetriever
from capybase.memory.store import Experience, ExperienceStore


class _HealthyEndpoint:
    """Embedding endpoint answers with a constant vector."""

    def embed(self, texts):
        if isinstance(texts, str):
            texts = [texts]
        return [[0.4, 0.4] for _ in texts]


def _exp(base, current, replayed, resolved, *, language="python"):
    return Experience(
        example=HistoricalExample(
            summary="s", base=base, current=current,
            replayed=replayed, resolved=resolved),
        outcome="accepted",
        language=language,
    )


def test_language_filtered_retrieval_names_the_filter(tmp_path):
    """An empty scored list over a non-empty store is the filter's doing."""
    store = ExperienceStore(tmp_path / "exp.jsonl")
    store.append(_exp("alpha config", "alpha config two",
                      "alpha config", "alpha config"))
    emb = EmbeddingRetriever(store, _HealthyEndpoint())

    assert emb.retrieve_scored("alpha config", k=3, language="ruby") == []
    # The query embed ran and every stored row was excluded by the
    # language filter; the status must say so, not stand at "" (the
    # never-called default).
    assert emb.last_retrieval_status == "abstained: language_filtered=1"
