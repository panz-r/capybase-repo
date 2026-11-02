"""RR26-14: the similarity-probe corpus's own contract.

The corpus calibrates the embedding retriever's similarity floor from
(query, related, unrelated) triples — a probe that measures a text
against itself, or carries an empty side, collapses the KS separation
the floor is derived from. And the corpus's query builder must stay
byte-identical to the RETRIEVER's runtime signature format: the floor
is calibrated on the same distribution production queries produce.
"""

import pytest

from capybase.embeddings_corpus import SIMILARITY_PROBES, SimilarityProbe, _py


def test_rr26_14_degenerate_and_tautological_probes_refuse():
    """RR26-14 Leg A (fails pre-fix: the tautological triple
    constructed silently): a probe's whole job is to separate two
    distributions — query == unrelated or related == unrelated
    collapses the KS distance min_similarity is derived from, an
    empty side embeds a degenerate vector. The corpus is
    hand-authored, so a violation is an authoring bug and refuses
    at construction."""
    # the report's exact victim: every side identical
    with pytest.raises(ValueError, match="unrelated side"):
        SimilarityProbe(label="bad", language="python",
                        query="def x(): pass", related="def x(): pass",
                        unrelated="def x(): pass")
    with pytest.raises(ValueError, match="unrelated side"):
        SimilarityProbe(label="r2", language="python",
                        query="def a()", related="def b()",
                        unrelated="def b()")
    for blank in ("query", "related", "unrelated", "label", "language"):
        full = dict(label="l", language="python", query="q",
                    related="r", unrelated="u")
        full[blank] = "   "
        with pytest.raises(ValueError, match=blank):
            SimilarityProbe(**full)
    # the shipped corpus itself is clean under its own law
    assert len(SIMILARITY_PROBES) >= 20


def test_rr26_14_py_mirrors_the_runtime_signature_format():
    """RR26-14 Leg B REJECTED AS OBSERVATION-FALSE (freeze pin): the
    report claimed the retriever joins signatures with "distinct line
    boundaries" and _py's single space diverges — the live runtime
    joins with single spaces on EVERY surface (retriever._signature,
    the context builder's retrieve/repair queries, the BM25 docs), so
    _py mirrors production byte-for-byte and a newline join HERE would
    calibrate the floor on a distribution nothing at runtime produces
    — the exact drift the report warns about. Multiline sides join
    with the space too: that IS the runtime format."""
    from capybase.memory.retriever import EmbeddingRetriever

    base, current, replayed = ("x = 1\ny = 2", "x = 2\ny = 2",
                               "x = 1\ny = 3")
    assert _py(base, current, replayed) == \
        " ".join([base, current, replayed])
    # the mirror law: the corpus query equals the retriever's own
    # signature for the same sides (what an embedded Experience of
    # this conflict would be indexed under)
    sig = EmbeddingRetriever._signature
    probe_sig = sig(
        "self", type("E", (), {"example": type("X", (), {
            "base": base, "current": current,
            "replayed": replayed})()})())
    assert _py(base, current, replayed) == probe_sig
