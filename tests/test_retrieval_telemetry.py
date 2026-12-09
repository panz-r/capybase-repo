"""The embedding retriever's abstain-vs-empty status must distinguish a
failed corpus build from a genuinely empty store.

Synthetic: a store holding an accepted experience whose corpus embed
fails at first use. The status then read ``abstained: corpus=0`` —
byte-identical to an empty store — so a dead embedding endpoint was
indistinguishable from nothing to retrieve. The orchestrator's retrieval
journal seat (beside the retrieval-error advisory) reads the status; that
emission runs inside the resolve loop and has no unit-level seam, so the
wiring itself is checked by inspection and the reasoning stands in here.
"""

from capybase.conflict_model import HistoricalExample
from capybase.memory.retriever import EmbeddingRetriever
from capybase.memory.store import Experience, ExperienceStore


class _DeadEndpoint:
    """Embedding endpoint always fails (the corpus embed raises)."""

    def embed(self, texts):
        raise RuntimeError("endpoint down")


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


def test_failed_corpus_build_is_not_reported_as_an_empty_store(tmp_path):
    """A dead endpoint over a non-empty store must not read ``corpus=0``."""
    store = ExperienceStore(tmp_path / "exp.jsonl")
    store.append(_exp("alpha config", "alpha config two",
                      "alpha config", "alpha config"))
    emb = EmbeddingRetriever(store, _DeadEndpoint())

    assert emb.retrieve_scored("alpha config", k=3) == []
    # The store HAS an accepted example; the corpus EMBED failed. The
    # status must carry the build failure, not read as an empty store.
    assert "build_failed" in emb.last_retrieval_status


def test_empty_store_still_reads_corpus_zero(tmp_path):
    """Control: a genuinely empty store keeps the plain ``corpus=0`` form."""
    store = ExperienceStore(tmp_path / "exp.jsonl")
    emb = EmbeddingRetriever(store, _HealthyEndpoint())

    assert emb.retrieve_scored("alpha config", k=3) == []
    assert emb.last_retrieval_status == "abstained: corpus=0"
