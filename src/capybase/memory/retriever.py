"""Retrieval over the experience store for RAG few-shot demonstrations.

Given a new conflict, the retriever finds the most similar past merges in the
experience corpus and returns them as ``HistoricalExample`` objects. These flow
into ``ContextBundle.retrieved_examples`` (the existing contract seam) and are
rendered into the prompt as dynamic few-shot — "here is how a similar conflict
was resolved before."

Two retrievers implement the same Protocol:

- ``LexicalRetriever`` (default): dependency-free BM25 over tokenized code. Splits
  identifiers (camelCase, snake_case), drops stopwords/punctuation, ranks by BM25.
- ``EmbeddingRetriever``: semantic retrieval via the llama-server ``/v1/embeddings``
  endpoint (LLMinus pattern). Catches "same intent, different
  identifiers" that lexical matching misses. Used only when the endpoint supports
  embeddings (``capybase calibrate`` detects this); otherwise falls back to BM25.
- ``HybridRetriever``: fuses the two via RRF (default) or DBSF so BM25's
  exact-identifier strength and embeddings' semantic strength combine — degrading
  to lexical ranking when the embedding endpoint is unavailable.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass
from typing import Protocol

from capybase.conflict_model import HistoricalExample
from capybase.config import (
    DEFAULT_EMBEDDING_MIN_SIMILARITY,
    FUSION_METHODS,
)
from capybase.memory.store import Experience, ExperienceStore
from capybase.stats import mad as _mad, median as _median


@dataclass(frozen=True)
class RetrievalExplanation:
    """Why a retrieved example was chosen (#9 step 5).

    Makes retrieval debuggable: for each example returned, records the signals
    that ranked it (same path, same region kind, same conflict shape) plus the
    final score and what boosted it. Especially important for small local
    models, where one misleading few-shot example can dominate the output.
    """

    score: float
    same_path: bool = False
    same_region_kind: bool = False
    same_conflict_shape: bool = False
    prior_outcome: str = ""
    boosted_by: tuple[str, ...] = ()

    def render(self) -> str:
        """One-line human rendering for accept reports / dry-run."""
        parts = []
        if self.same_path:
            parts.append("same path")
        if self.same_region_kind:
            parts.append("same region kind")
        if self.same_conflict_shape:
            parts.append("same conflict shape")
        sig = ", ".join(parts) if parts else "lexical match"
        boost = f" (+{', '.join(self.boosted_by)})" if self.boosted_by else ""
        return f"{sig}{boost}, score={self.score:.3f}, prior={self.prior_outcome or 'unknown'}"


class Retriever(Protocol):
    """Retrieve similar past merges for a new conflict."""

    def retrieve(
        self, query: str, *, k: int = 3, language: str | None = None,
        path: str | None = None,
    ) -> list[HistoricalExample]: ...


# ---------------------------------------------------------------------------
# Tokenization
# ---------------------------------------------------------------------------

# Split camelCase / PascalCase / snake_case into lowercase terms.
_SPLIT_IDENT = re.compile(r"[A-Z]?[a-z]+|[A-Z]+(?=[A-Z]|$)|[0-9]+")
_STOPWORDS = frozenset(
    {
        "def", "class", "return", "import", "from", "self", "cls", "the",
        "a", "an", "is", "are", "was", "were", "be", "been", "to", "of", "in",
        "on", "for", "with", "and", "or", "not", "if", "else", "elif", "while",
        "for", "try", "except", "finally", "with", "as", "pass", "break",
        "continue", "lambda", "yield", "global", "nonlocal", "assert", "del",
        # RR57-92: lowercase — the table sees lowercased tokens only
        "raise", "true", "false", "none", "fn", "let", "mut", "pub", "impl",
        "struct", "enum", "trait", "mod", "use", "match", "where", "ref",
        "move", "const", "static", "type", "async", "await", "box", "dyn",
    }
)


def tokenize(text: str) -> list[str]:
    """Tokenize source/text into lowercase terms for BM25.

    Splits camelCase and snake_case identifiers, drops stopwords, numbers, and
    single characters. Designed for code: ``getUserName`` → ``[get, user, name]``.
    """
    if not text:
        return []
    # First split on non-alphanumeric boundaries, then sub-split identifiers.
    raw_tokens: list[str] = []
    for chunk in re.split(r"[^A-Za-z0-9_]+", text):
        if not chunk:
            continue
        parts = _SPLIT_IDENT.findall(chunk)
        if parts:
            raw_tokens.extend(p.lower() for p in parts)
        elif chunk.isalpha():
            raw_tokens.append(chunk.lower())
    # RR57-87: the CJK fallback — the ASCII class consumed CJK runs as
    # separators, so a Chinese/Korean document tokenized to NOTHING
    # (only synthetic field names survived) and a CJK query returned
    # []: the row unreachable by its content forever, silently. CJK
    # runs ride as bigrams (the lexical-grain compromise: single
    # chars match too promiscuously, bigrams carry the shape).
    for cjk_run in re.findall(
            r"[\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]+", text):
        joined = cjk_run.lower()
        if len(joined) == 1:
            raw_tokens.append(joined)
        else:
            raw_tokens.extend(joined[i:i + 2]
                              for i in range(len(joined) - 1))
    return [
        t
        for t in raw_tokens
        if len(t) > 1 and not t.isdigit() and t not in _STOPWORDS
    ]


# ---------------------------------------------------------------------------
# BM25
# ---------------------------------------------------------------------------


class _BM25Index:
    """A minimal in-memory BM25 index over a set of documents."""

    def __init__(self, docs: list[list[str]], k1: float = 1.5, b: float = 0.75) -> None:
        self.k1 = k1
        self.b = b
        self.docs = docs
        self.n = len(docs)
        self.doc_len = [len(d) for d in docs]
        self.avgdl = sum(self.doc_len) / self.n if self.n else 0.0
        # Term frequency per doc.
        self.tf: list[Counter] = [Counter(d) for d in docs]
        # Document frequency per term.
        df: Counter = Counter()
        for c in self.tf:
            for term in c:
                df[term] += 1
        self.df = df
        # Inverse document frequency.
        self.idf = {
            term: math.log(1 + (self.n - dft + 0.5) / (dft + 0.5))
            for term, dft in df.items()
        }

    def score(self, query: list[str]) -> list[float]:
        """Return BM25 scores for each document against ``query``."""
        scores = [0.0] * self.n
        for i in range(self.n):
            tf_i = self.tf[i]
            dl = self.doc_len[i] or 1
            denom_norm = self.k1 * (1 - self.b + self.b * dl / (self.avgdl or 1))
            s = 0.0
            for term in query:
                if term not in tf_i:
                    continue
                idf = self.idf.get(term, 0.0)
                f = tf_i[term]
                s += idf * f * (self.k1 + 1) / (f + denom_norm)
            scores[i] = s
        return scores


# ---------------------------------------------------------------------------
# LexicalRetriever
# ---------------------------------------------------------------------------


class LexicalRetriever:
    """BM25 retrieval over accepted experiences in the store.

    Builds an index lazily from the store's accepted examples, tokenizing the
    concatenation of base/current/replayed (the conflict's "signature"). For a
    new conflict, tokenizes the query the same way and returns the top-k
    HistoricalExamples by BM25 score.
    """

    def __init__(self, store: ExperienceStore) -> None:
        self.store = store
        self._index: _BM25Index | None = None
        self._accepted: list[Experience] = []

    @property
    def _examples(self) -> list[HistoricalExample]:
        return [e.example for e in self._accepted]

    def _build(self) -> None:
        """Build the BM25 index from accepted experiences."""
        self._accepted = self.store.accepted()
        docs = [
            tokenize(
                " ".join([e.example.base, e.example.current, e.example.replayed])
            )
            for e in self._accepted
        ]
        self._index = _BM25Index(docs) if docs else _BM25Index([])

    def retrieve_scored(
        self, query: str, *, k: int = 3, language: str | None = None,
        path: str | None = None,
    ) -> list[tuple[float, HistoricalExample]]:
        """Return ``(bm25_score, example)`` pairs for the top-k matches.

        Same ranking as :meth:`retrieve` but keeps the score, so the retrieval-
        score diagnostic can observe lexical-retrieval confidence too.

        ``path`` (#history step 3): when set, adds a small same-path boost to the
        BM25 score so examples from the same file rank higher among ties — a
        history-aware tiebreak, not a re-ranking (BM25 dominates).
        """
        return self._retrieve_explained_impl(
            query, k=k, language=language, path=path, return_examples=True,
        )

    def retrieve_explained(
        self, query: str, *, k: int = 3, language: str | None = None,
        path: str | None = None, region_kind: str | None = None,
        conflict_shape: str | None = None,
    ) -> list[tuple[RetrievalExplanation, HistoricalExample]]:
        """Return ``(explanation, example)`` pairs for the top-k matches (#9 step 5).

        Like :meth:`retrieve_scored` but each result carries a
        :class:`RetrievalExplanation` recording WHY it ranked: same path, same
        region kind, same conflict shape, and what boosted it. ``region_kind``
        and ``conflict_shape`` (from the new conflict) enable the same-kind /
        same-shape signals; when omitted, only the lexical + same-path signals
        apply.
        """
        return self._retrieve_explained_impl(
            query, k=k, language=language, path=path,
            region_kind=region_kind, conflict_shape=conflict_shape,
            return_examples=False,
        )

    def _retrieve_explained_impl(
        self, query: str, *, k: int = 3, language: str | None = None,
        path: str | None = None, region_kind: str | None = None,
        conflict_shape: str | None = None, return_examples: bool = False,
    ) -> list:
        """Shared ranking core for retrieve_scored / retrieve_explained.

        Computes the BM25 scores, applies the same-path boost, and builds a
        RetrievalExplanation per result. ``return_examples=True`` returns
        ``(score, example)`` (the legacy retrieve_scored contract); False returns
        ``(explanation, example)``.
        """
        if self._index is None:
            self._build()
        assert self._index is not None
        if not self._accepted:
            return []
        q_tokens = tokenize(query)
        if not q_tokens:
            return []
        scores = self._index.score(q_tokens)
        ranked = sorted(
            (
                (s, exp)
                for s, exp in zip(scores, self._accepted)
                if s > 0 and (language is None or exp.language == language)
            ),
            key=lambda t: -t[0],
        )
        # Same-path boost: add 10% of the BM25 score for same-file examples,
        # over-fetching k*2 to allow re-ranking. Build explanations alongside.
        candidate_pool = ranked[:k * 2] if (path or region_kind or conflict_shape) else ranked[:k]
        scored_with_expl: list[tuple[float, RetrievalExplanation, Experience]] = []
        for raw_score, exp in candidate_pool:
            boosted = raw_score
            boosted_by: list[str] = []
            if path and exp.path == path:
                boosted += raw_score * 0.1
                boosted_by.append("same-path")
            expl = RetrievalExplanation(
                score=boosted,
                same_path=bool(path and exp.path == path),
                same_region_kind=bool(
                    region_kind and exp.region_kind and exp.region_kind == region_kind
                ),
                same_conflict_shape=bool(
                    conflict_shape and exp.conflict_shape
                    and exp.conflict_shape == conflict_shape
                ),
                prior_outcome=exp.outcome,
                boosted_by=tuple(boosted_by),
            )
            scored_with_expl.append((boosted, expl, exp))
        # Re-sort by the (possibly boosted) score, take top-k.
        scored_with_expl.sort(key=lambda t: -t[0])
        top = scored_with_expl[:k]
        if return_examples:
            return [(score, exp.example) for score, _expl, exp in top]
        return [(_expl, exp.example) for _score, _expl, exp in top]

    def retrieve(
        self, query: str, *, k: int = 3, language: str | None = None,
        path: str | None = None,
    ) -> list[HistoricalExample]:
        """Return the top-k most similar past merges for ``query``.

        ``query`` is typically the concatenation of the new conflict's sides.
        ``language`` filters examples to the same language when given. Returns
        an empty list if the corpus is too small or no matches score above 0.
        Delegates to :meth:`retrieve_scored` and drops the scores.
        """
        return [ex for _, ex in self.retrieve_scored(query, k=k, language=language, path=path)]

    def refresh(self) -> None:
        """Force a rebuild of the index (after new experiences are appended)."""
        self._index = None
        self._accepted = []


# ---------------------------------------------------------------------------
# EmbeddingRetriever (LLMinus-style semantic RAG)
# ---------------------------------------------------------------------------


def _cosine(a: list[float], b: list[float]) -> float:
    """Cosine similarity of two equal-length vectors. Returns 0 for zero vectors.

    Thin delegate to the canonical ``diff.cosine_similarity``.
    """
    from capybase.diff import cosine_similarity
    return cosine_similarity(a, b)


def _cal_score(calibration: "object | None", raw: float) -> float:
    """Apply an attached calibration's transform to a raw cosine.

    Calls ``calibration.calibrated_score(raw)`` when present; returns ``raw``
    unchanged otherwise (no calibration → identity). Typed loose to avoid the
    import cycle between retriever and embeddings_calibration.
    """
    if calibration is None:
        return raw
    fn = getattr(calibration, "calibrated_score", None)
    if fn is None:
        return raw
    try:
        return float(fn(raw))
    except Exception:  # noqa: BLE001 - best-effort; never break retrieval
        return raw


class EmbeddingRetriever:
    """Semantic retrieval over accepted experiences via vector embeddings.

    Embeds each accepted example's signature (base+current+replayed concatenated,
    same as the lexical retriever's document text) ONCE and caches the vectors.
    For a new conflict, embeds the query and cosine-ranks the corpus. Returns the
    top-k above a small similarity floor (so unrelated conflicts aren't force-fit
    as few-shot).

    Falls back gracefully: if embedding fails (endpoint down/unsupported, empty
    vectors), ``retrieve`` returns an empty list — the context builder then gets
    no few-shot, exactly as when the corpus is too small. Selection is
    config-driven (``memory.retriever`` = embedding/hybrid — no probe at
    selection time; the probe runs only in the offline harness), so
    FIRST-USE failures (endpoint down, unsupported) hit this fallback too,
    not just transient mid-run ones.
    """

    # Minimum cosine similarity to surface an example as a few-shot. Embeddings on
    # a small local model are noisier than OpenAI-scale ones; a modest floor keeps
    # genuinely-unrelated conflicts out of the prompt. This is the DEFAULT, the
    # config's own guess; the applied value comes from a calibrated profile
    # (``calibrate-embeddings``) and is injected via the ``min_similarity``
    # constructor parameter.
    MIN_SIMILARITY = DEFAULT_EMBEDDING_MIN_SIMILARITY

    def __init__(
        self, store: ExperienceStore, client: object, *,
        min_similarity: float = MIN_SIMILARITY,
        calibration: "object | None" = None,
        cache: "object | None" = None,
    ) -> None:
        self.store = store
        self.client = client  # EmbeddingsClient (Protocol); typed loose to avoid import cycle
        self.min_similarity = float(min_similarity)
        # RR58-19 (RF-975 leg d): the abstain-vs-empty telemetry —
        # "" (never called), "ok: k=K", or "abstained: corpus=N /
        # unreadable=1 / floor_dropped=D / build_failed=1 /
        # language_filtered=N". A corpus build failure is carried in the
        # status so a dead embedding endpoint over a non-empty store does
        # not read as ``corpus=0``.
        self.last_retrieval_status: str = ""
        # True when the last _build could not embed the corpus (nothing
        # could be embedded at all — the direct embed raised, or the
        # cache branch yielded no rows); retrieve_scored turns the
        # status's ``corpus=0`` into an explicit build failure.
        self._build_failed = False
        # An optional EmbeddingCalibration (typed loose to avoid the import cycle
        # with embeddings_calibration). When present and carrying an isotonic fit,
        # retrieve_scored applies the transform to each raw cosine BEFORE the
        # min_similarity filter — so the floor is evaluated on the calibrated
        # scale and the journaled scores reflect it. None → byte-identical to the
        # pre-calibration behavior.
        self.calibration = calibration
        # An optional persisted VectorCache. When set,
        # ``_build`` consults the cache and embeds only NEW entries (content_keys
        # not yet cached), persisting them for the next process. When None, every
        # accepted example is re-embedded each run (the prior behavior). Typed
        # loose to avoid an import cycle with vector_index.
        self.cache = cache
        self._accepted: list[Experience] | None = None
        self._vectors: list[list[float]] | None = None

    def _signature(self, exp: Experience) -> str:
        ex = exp.example
        return " ".join([ex.base, ex.current, ex.replayed])

    def _build(self) -> None:
        """Embed every accepted example. Cached until ``refresh``.

        With a persisted VectorCache : consults the cache
        and embeds only NEW entries (content_keys not yet seen), persisting them
        for the next process. Without a cache: re-embeds every accepted example
        each run (the prior behavior — fine for small corpora).
        """
        accepted = self.store.accepted()
        self._accepted = accepted
        self._build_failed = False
        if not accepted:
            self._vectors = []
            return
        sigs = [self._signature(e) for e in accepted]
        if self.cache is not None:
            try:
                from capybase.memory.vector_index import (
                    build_cached_vectors, content_key)

                # RR38-47: the key folds the EMBEDDER's model — the
                # cache is per-embedding-space; a model swap re-embeds
                # instead of serving the old space forever.
                # RR57-92: the Protocol's model FIELD first (a
                # wrapper client keys "" through the config chain —
                # RR38-47's stale-vector threat, latent).
                _embed_model = (
                    getattr(self.client, "model", "")
                    or getattr(
                        getattr(self.client, "config", None), "model", ""))
                keys = [
                    content_key(e.example.base, e.example.current,
                                e.example.replayed, e.example.resolved,
                                model=_embed_model)
                    for e in accepted
                ]
                vecs, keys2 = build_cached_vectors(self.cache, self.client, sigs, keys)  # type: ignore[arg-type]
                # RR37-17: align on the RETURNED keys — the short-return
                # (a partial embed failure) filters BOTH lists to what
                # resolved, and discarding the keys made the positional
                # zip pair each experience with a DIFFERENT experience's
                # vector (the contract's own words: "the returned keys
                # exist precisely so callers can align").
                by_key = dict(zip(keys2, vecs))
                # the lookup reuses the SAME keys the build used — the
                # first RR38-47 form recomputed them WITHOUT the model
                # axis, so with a real embedder (config.model always
                # set) nothing matched and retrieval returned no
                # examples, silently (no exception, no fallback)
                _paired = [(a, k) for a, k in zip(accepted, keys)
                           if k in by_key]
                if not _paired:
                    # The cache builder never raises: a dead endpoint
                    # over a cold cache was swallowed inside it and
                    # reached here as no embedded rows for a non-empty
                    # store — the same build failure the direct arm
                    # arms the marker for.
                    self._build_failed = True
                self._accepted = [a for a, _k in _paired]
                self._vectors = [by_key[k] for _a, k in _paired]
                return
            except Exception:  # noqa: BLE001 - cache failure → fall through to full embed
                pass
        try:
            self._vectors = self.client.embed(sigs)  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001 - degrade to no few-shot on any embed failure
            self._accepted = []
            self._vectors = []
            self._build_failed = True

    def retrieve_scored(
        self, query: str, *, k: int = 3, language: str | None = None,
        path: str | None = None,
    ) -> list[tuple[float, HistoricalExample]]:
        """Return ``(score, example)`` pairs for the top-k matches.

        Same ranking/filtering as :meth:`retrieve`, but keeps the score so callers
        (the retrieval-score diagnostic, embeddings calibration) can observe the
        confidence of each retrieved example. Pairs are sorted by descending
        score.

        When a calibration with an isotonic fit is attached, the score is the
        CALIBRATED value (the raw cosine passed through the fitted transform) and
        the floor filter uses the calibration's ``red_threshold`` — so few-shot
        admission and the journaled scores both reflect the model-agnostic
        calibrated scale. Without a fit, the score is the raw
        cosine and the filter uses ``min_similarity`` exactly as before.
        """
        if self._accepted is None:
            self._build()
        assert self._accepted is not None and self._vectors is not None
        # RR58-19 (RF-975 leg d): the abstain-vs-empty telemetry — []
        # meant >= 4 distinct causes with no marker; the status rides
        # beside the result for the orchestrator's journal seat.
        self.last_retrieval_status = ""
        if not self._accepted or not self._vectors:
            _failed = " / build_failed=1" if self._build_failed else ""
            self.last_retrieval_status = (
                f"abstained: corpus={len(self._accepted or [])}{_failed}")
            return []
        try:
            q_vec = self.client.embed(query)  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001 - transient embed failure → no few-shot
            self.last_retrieval_status = "abstained: unreadable=1"
            return []
        if not q_vec:
            self.last_retrieval_status = "abstained: unreadable=1"
            return []
        q = q_vec[0]
        # Apply the calibration transform if a fit is present; else raw cosine.
        # ``_cal_score`` is the identity when no calibration/fit is attached.
        cal = self.calibration
        has_fit = cal is not None and getattr(cal, "has_isotonic_fit", False)
        floor = (
            float(getattr(cal, "red_threshold", 0.0))
            if has_fit
            else self.min_similarity
        )
        scored = [
            (_cal_score(cal, _cosine(q, vec)) if has_fit else _cosine(q, vec), exp)
            for vec, exp in zip(self._vectors, self._accepted)
            if language is None or exp.language == language
        ]
        scored.sort(key=lambda t: -t[0])
        # Return the top-k scored pairs (above the floor) — scores preserved.
        kept = [
            (s, exp.example) for s, exp in scored[:k] if s >= floor
        ]
        if not kept and scored:
            self.last_retrieval_status = (
                f"abstained: floor_dropped={len(scored)}")
        elif not scored and self._accepted:
            # The language filter emptied the candidate list over a
            # non-empty store — the query embed already ran, so the
            # status must not stand at the never-called default.
            self.last_retrieval_status = (
                f"abstained: language_filtered={len(self._accepted or [])}")
        elif kept:
            self.last_retrieval_status = f"ok: k={len(kept)}"
        return kept

    def retrieve(
        self, query: str, *, k: int = 3, language: str | None = None,
        path: str | None = None,
    ) -> list[HistoricalExample]:
        """Return the top-k semantically-similar past merges for ``query``.

        Embeds the query, cosine-ranks the cached corpus, filters by language and
        the similarity floor, and returns the top-k. Returns [] if the corpus is
        empty, embedding fails, or nothing clears the floor. Delegates to
        :meth:`retrieve_scored` and drops the scores.
        """
        return [
            ex for _, ex in self.retrieve_scored(query, k=k, language=language)
        ]

    def retrieve_explained(
        self, query: str, *, k: int = 3, language: str | None = None,
        path: str | None = None, region_kind: str | None = None,
        conflict_shape: str | None = None,
    ) -> list[tuple[RetrievalExplanation, HistoricalExample]]:
        """Semantic retrieval with explanations (#9 step 5).

        Lighter than the lexical variant: embeddings don't carry path/region
        metadata at index time, so the explanation records the same-path/
        same-region-kind/same-shape signals by comparing against the matched
        Experience's stored fields (when present), plus the cosine score and
        prior outcome.
        """
        scored = self.retrieve_scored(query, k=k, language=language)
        # Re-derive the matched experiences for their metadata fields.
        if self._accepted is None:
            self._build()
        assert self._accepted is not None
        # RR37-18: RR17-15's identity law at this surviving twin — the
        # summary ({path}:{unit_id}) collides by construction on the
        # recurring conflict the store exists to serve; last-wins let
        # one example's metadata be attributed to another
        by_key = {_identity_key(e.example): e for e in self._accepted}
        out: list[tuple[RetrievalExplanation, HistoricalExample]] = []
        for score, ex in scored:
            exp = by_key.get(_identity_key(ex))
            expl = RetrievalExplanation(
                score=score,
                same_path=bool(path and exp and exp.path == path),
                same_region_kind=bool(
                    region_kind and exp and exp.region_kind
                    and exp.region_kind == region_kind
                ),
                same_conflict_shape=bool(
                    conflict_shape and exp and exp.conflict_shape
                    and exp.conflict_shape == conflict_shape
                ),
                prior_outcome=(exp.outcome if exp else ""),
            )
            out.append((expl, ex))
        return out

    def refresh(self) -> None:
        """Force a rebuild of the vector cache (after new experiences appended)."""
        self._accepted = None
        self._vectors = None


# ---------------------------------------------------------------------------
# HybridRetriever (BM25 + dense fusion)
# ---------------------------------------------------------------------------

# RRF constant. The literature default (k=60) smooths the rank contribution so a
# single retriever's rank-1 doesn't dominate; it's scale-robust across models.
_RRF_K = 60


def _identity_key(ex: HistoricalExample) -> tuple[str, ...]:
    """RR37-18 (RF-739): the identity key RR17-15 standardized — summary
    plus all four sides — for ATTRIBUTION and per-example gating. Not
    :func:`_example_key` (the four-side fusion key): fusion deliberately
    merges same-content examples, while attribution must not — the
    summary ({path}:{unit_id}) collides by construction on the
    recurring conflict the store exists to serve."""
    return (ex.summary, ex.base, ex.current, ex.replayed, ex.resolved)


def _example_key(ex: HistoricalExample) -> tuple[str, ...]:
    """A stable content-based key for a HistoricalExample.

    The two retrievers call ``store.accepted()`` independently and get distinct
    Python objects for the same logical example, so fusing by ``id()`` would
    double-count it. Keying on the example's content (the three conflict sides +
    the resolved text) merges them correctly.
    """
    return (ex.base, ex.current, ex.replayed, ex.resolved)


def _rrf_scores(ranked: list[tuple[float, HistoricalExample]]) -> dict[tuple[str, ...], float]:
    """Reciprocal Rank Fusion scores for one retriever's ranked results.

    Maps each example (by content key) to ``1 / (k + rank)`` where rank is
    0-indexed. RRF is scale-agnostic: it uses only rank position, so BM25's
    unbounded scores and cosine's bounded scores contribute comparably without
    normalization.
    """
    return {_example_key(ex): 1.0 / (_RRF_K + r) for r, (_, ex) in enumerate(ranked)}


def _dbsf_scores(
    ranked: list[tuple[float, HistoricalExample]],
) -> dict[tuple[str, ...], float]:
    """Distribution-Based Score Fusion with ROBUST normalization ( 2 §5.1).

    Normalizes one retriever's raw scores to [0,1] via a median+MAD robust
    z-score rather than min-max: ``z = (s - median) / MAD``, clipped to [-3, 3],
    then shifted to [0,1]. 50% breakdown point — a single extreme BM25 score (or
    a near-zero cosine) no longer skews the whole fusion the way min-max would.
    Returns content-key -> normalized score.

    Degenerate cases: MAD=0 (all scores equal, or a step-function's tied
    values) → every result gets the scale's NEUTRAL midpoint (0.5 — the
    z=0 point where score == median; RR20-24: the old 1.0, inherited
    from the min-max contract, read as z=+3 MAXIMUM confidence and let
    an uninformative retriever — BM25 with zero keyword matches —
    dominate the hybrid fusion); empty input → {}.
    """
    if not ranked:
        return {}
    vals = [s for s, _ in ranked]
    med = _median(vals)
    scale = _mad(vals)
    if scale <= 0:
        # No robust spread — the neutral midpoint, matching z=0 where
        # score == median, never max confidence.
        return {_example_key(ex): 0.5 for _, ex in ranked}
    out: dict[tuple[str, ...], float] = {}
    for s, ex in ranked:
        z = (s - med) / scale
        # Clip to [-3, 3] (a robust-σ bound) then shift to [0, 1].
        z = max(-3.0, min(3.0, z))
        out[_example_key(ex)] = (z + 3.0) / 6.0
    return out


class HybridRetriever:
    """Fuses lexical (BM25) and semantic (embedding) retrieval.

    BM25 and embeddings catch complementary failures: BM25 nails exact-identifier
    matches (``getUserName`` vs ``get_user_name``) that a semantic model may rank
    as paraphrases; embeddings catch same-intent-different-identifiers (``fetch``
    vs ``retrieve``) that BM25 misses entirely. Combining them is strictly better
    when both work, and degrades to lexical ranking when the embedding endpoint is
    unavailable (the embedding retriever returns []).

    Two fusion methods:

    - ``"rrf"`` (default): Reciprocal Rank Fusion. Uses only rank position
      (``score = Σ 1/(k+rank)``), so it needs no labeled data and is robust to the
      incompatible score scales. The's "no-tuning baseline" (§4.2).
    - ``"dbsf"``: Distribution-Based Score Fusion. Normalizes each retriever's
      raw scores to [0,1] via a median+MAD robust z-score ( 2 §5.1), then
      sums them. 50% breakdown — a single extreme score no longer dominates.
      Better when the score magnitudes carry signal beyond rank (§4.1); pairs
      with the calibrated score scale from the isotonic transform when available.

    Implements the same ``retrieve_scored`` / ``retrieve`` / ``refresh`` shape as
    the single retrievers so it drops into the context builder unchanged. Never
    raises: an embedding failure just drops that retriever's contribution.
    """

    # RR57-88: the fusion's scores are RANK-BASED (RRF max ~2/60, DBSF
    # <= 1 by construction but not cosine) — a cosine-scale floor
    # (repair_retrieval_min_similarity=0.55) dropped EVERYTHING on this
    # path: the repair few-shot seat silently void. Consumers skip
    # scale-mismatched floors.
    score_scale = "rank"

    def __init__(
        self,
        lexical: LexicalRetriever,
        embedding: EmbeddingRetriever,
        *,
        fusion: str = "rrf",
    ) -> None:
        self.lexical = lexical
        self.embedding = embedding
        # the valid methods are the config's one spelling — a value the
        # TOML and profile doors accept is a value here too
        self.fusion = fusion if fusion in FUSION_METHODS else "rrf"

    def retrieve_scored(
        self, query: str, *, k: int = 3, language: str | None = None,
        path: str | None = None,
    ) -> list[tuple[float, HistoricalExample]]:
        """Return ``(fused_score, example)`` pairs for the top-k matches.

        Asks each retriever for its own top-k (so a result only one retriever
        notices can still surface), fuses the two rankings by the configured
        method, and returns the top-k by fused score. The score is the FUSED
        value (RRF weight or summed normalized score), not either retriever's raw
        score — so it's comparable across examples but not on a raw-cosine scale.

        ``path`` (s27-84): the Retriever Protocol's same-path boost — the
        hybrid path previously rejected the kwarg with TypeError (shielded
        only because callers preferred retrieve_explained).
        """
        # Each retriever contributes its own top-k. Retrieve failures degrade to
        # [] (the existing per-retriever contract), never raise.
        try:
            lex_ranked = self.lexical.retrieve_scored(
                query, k=k, language=language, path=path)
        except Exception:  # noqa: BLE001 - best-effort fusion
            lex_ranked = []
        try:
            emb_ranked = self.embedding.retrieve_scored(
                query, k=k, language=language, path=path)
        except Exception:  # noqa: BLE001 - best-effort fusion
            emb_ranked = []

        if self.fusion == "dbsf":
            lex_scores = _dbsf_scores(lex_ranked)
            emb_scores = _dbsf_scores(emb_ranked)
        else:  # "rrf"
            lex_scores = _rrf_scores(lex_ranked)
            emb_scores = _rrf_scores(emb_ranked)

        # Merge by example CONTENT key (not id() — the two retrievers return
        # distinct objects for the same logical example). Keep the example from
        # whichever retriever surfaced it first.
        by_key: dict[tuple[str, ...], HistoricalExample] = {}
        for _, ex in lex_ranked + emb_ranked:
            by_key.setdefault(_example_key(ex), ex)

        # Sum the two retrievers' contributions per example (missing = 0).
        keys = set(lex_scores) | set(emb_scores)
        fused: list[tuple[float, HistoricalExample]] = []
        for key in keys:
            ex = by_key.get(key)
            if ex is None:
                continue
            total = lex_scores.get(key, 0.0) + emb_scores.get(key, 0.0)
            fused.append((total, ex))
        # RR57-92: the CONTENT key breaks fused ties — the set's
        # iteration order rode PYTHONHASHSEED into which examples
        # entered the k=3 prompt.
        fused.sort(key=lambda t: (-t[0], _example_key(t[1])))
        return fused[:k]

    def retrieve(
        self, query: str, *, k: int = 3, language: str | None = None,
        path: str | None = None,
    ) -> list[HistoricalExample]:
        """Top-k past merges by fused rank. Delegates to :meth:`retrieve_scored`."""
        return [ex for _, ex in self.retrieve_scored(query, k=k, language=language, path=path)]

    def retrieve_explained(
        self, query: str, *, k: int = 3, language: str | None = None,
        path: str | None = None, region_kind: str | None = None,
        conflict_shape: str | None = None,
    ) -> list[tuple[RetrievalExplanation, HistoricalExample]]:
        """Fused retrieval with explanations (#9 step 5).

        Delegates the explanation to the lexical sub-retriever (which carries
        the path/region/shape metadata) when available, falling back to a basic
        score-only explanation. The fusion ranking is unchanged.
        """
        # Prefer the lexical retriever's explained view (it has the metadata),
        # but honor the hybrid's fused ordering by re-scoring against fusion.
        # s27-85: thread `path` — the same-path boost was dropped here, and
        # this is the path production actually takes (context_builder
        # prefers retrieve_explained).
        scored = self.retrieve_scored(query, k=k, language=language, path=path)
        # Reuse the lexical retriever to build explanations from metadata.
        try:
            # RR17-15: key by the example's FULL identity (_identity_key,
            # the one spelling every attribution seat shares) — summaries
            # collide routinely, and a summary-keyed dict let one
            # example's explanation be attributed to a DIFFERENT example
            # sharing the string.
            lex_explained = dict(
                (_identity_key(ex), expl)
                for expl, ex in self.lexical.retrieve_explained(
                    query, k=k * 2, language=language, path=path,
                    region_kind=region_kind, conflict_shape=conflict_shape,
                )
            )
        except Exception:  # noqa: BLE001 - degrade to score-only
            lex_explained = {}
        out: list[tuple[RetrievalExplanation, HistoricalExample]] = []
        for score, ex in scored:
            expl = lex_explained.get(_identity_key(ex))
            if expl is None:
                expl = RetrievalExplanation(score=score, prior_outcome="")
            else:
                # Override the score with the fused score (the explanation's
                # score was the lexical-only one).
                expl = RetrievalExplanation(
                    score=score, same_path=expl.same_path,
                    same_region_kind=expl.same_region_kind,
                    same_conflict_shape=expl.same_conflict_shape,
                    prior_outcome=expl.prior_outcome, boosted_by=expl.boosted_by,
                )
            out.append((expl, ex))
        return out

    def refresh(self) -> None:
        """Force both sub-retrievers to rebuild their indexes/caches."""
        self.lexical.refresh()
        self.embedding.refresh()


# ---------------------------------------------------------------------------
# QualityFilteredRetriever 
# ---------------------------------------------------------------------------


class QualityFilteredRetriever:
    """Wrap a retriever to apply a retry-count + score-floor quality filter.

    The repair/retry path is the A/B failure site where
    the model reproduces the same dropped-side merge. Injecting a retrieved
    example helps ONLY if the example is trustworthy: prior work's §1 index-
    quality rule excludes merges that took many retries to converge (they may
    have converged by luck, not a generalizable strategy). This wrapper looks up
    each retrieved example's ``retry_count`` in the store and drops any above
    ``max_retries`` (``-1`` disables), then applies a higher score floor than
    fresh-generation (a misleading example costs more when the model is already
    fixing a specific error).

    Implements the ``Retriever`` Protocol by delegation: it calls the wrapped
    retriever with an OVER-fetch (``k * 3``) so the filter still has ``k``
    survivors after pruning. The retry_count lookup is O(retrieved) against an
    in-memory dict built once per call from ``store.accepted()``.
    """

    def __init__(
        self, inner: "Retriever", store: "ExperienceStore",
        *, max_retries: int = 2, min_score: float = 0.0,
    ) -> None:
        self.inner = inner
        self.store = store
        self.max_retries = int(max_retries)
        self.min_score = float(min_score)

    def _retry_count_by_key(self) -> dict[tuple, int]:
        """Map each example's identity → its worst ``retry_count``.

        The key is the example's full identity (``_identity_key``, the
        layer's one key), not its summary: two experiences sharing a
        ``{path}:{unit_id}`` summary are two examples, and a map keyed on
        the summary let one pass the gate on the other's count.
        """
        # RR37-18: keyed by the full identity (the layer's one key
        # helper) — first-wins on the summary let a session-2 example
        # pass the max_retries gate on session 1's count
        out: dict[tuple, int] = {}
        for exp in self.store.accepted():
            k = _identity_key(exp.example)
            # RR57-92: full-identity collisions aggregate by MAX —
            # first-wins keyed whichever session iterated first (the
            # gate's count must be the identity's worst observation).
            out[k] = max(out.get(k, exp.retry_count), exp.retry_count)
        return out

    def _floor_applies(self) -> bool:
        """Whether the score floor can be read on the wrapped retriever's
        own scale. Both of the wrapper's seats ask it: the scored path
        skipped the floor on a rank scale, and the explained path — the one
        the context builder prefers — applied it there and dropped every
        example a hybrid retriever found."""
        # RR57-88: the floor applies on the wrapped retriever's OWN
        # scale — a rank-based fusion (RRF max ~2/60) against the
        # cosine-default 0.55 was a vacuous always-firing guard that
        # voided the seat; the retry-count filter still applies.
        return getattr(self.inner, "score_scale", "similarity") != "rank"

    def _filtered(
        self, scored: list[tuple[float, HistoricalExample]], k: int,
    ) -> list[tuple[float, HistoricalExample]]:
        if not scored:
            return []
        rc = self._retry_count_by_key() if self.max_retries >= 0 else {}
        out: list[tuple[float, HistoricalExample]] = []
        floor = self._floor_applies()
        for score, ex in scored:
            if floor and score < self.min_score:
                continue
            if self.max_retries >= 0:
                if rc.get(_identity_key(ex), 1 << 30) > self.max_retries:
                    continue
            out.append((score, ex))
            if len(out) >= k:
                break
        return out

    def retrieve_scored(
        self, query: str, *, k: int = 3, language: str | None = None,
        path: str | None = None,
    ) -> list[tuple[float, HistoricalExample]]:
        # Over-fetch so the quality filter still yields k survivors.
        got = self.inner.retrieve_scored(query, k=max(k * 3, k), language=language, path=path)  # type: ignore[attr-defined]
        return self._filtered(got, k)

    def retrieve(
        self, query: str, *, k: int = 3, language: str | None = None,
        path: str | None = None,
    ) -> list[HistoricalExample]:
        return [ex for _, ex in self.retrieve_scored(query, k=k, language=language, path=path)]

    def retrieve_explained(
        self, query: str, *, k: int = 3, language: str | None = None,
        path: str | None = None, region_kind: str | None = None,
        conflict_shape: str | None = None,
    ) -> list[tuple[RetrievalExplanation, HistoricalExample]]:
        try:
            got = self.inner.retrieve_explained(  # type: ignore[attr-defined]
                query, k=max(k * 3, k), language=language, path=path,
                region_kind=region_kind, conflict_shape=conflict_shape,
            )
        except Exception:  # noqa: BLE001 - delegate to scored path
            scored = self.retrieve_scored(query, k=k, language=language, path=path)
            return [(RetrievalExplanation(score=s, prior_outcome=""), ex) for s, ex in scored]
        if not got:
            return []
        rc = self._retry_count_by_key() if self.max_retries >= 0 else {}
        out: list[tuple[RetrievalExplanation, HistoricalExample]] = []
        floor = self._floor_applies()
        for expl, ex in got:
            if floor and expl.score < self.min_score:
                continue
            if self.max_retries >= 0 and rc.get(
                    _identity_key(ex), 1 << 30) > self.max_retries:
                continue
            out.append((expl, ex))
            if len(out) >= k:
                break
        return out

    def refresh(self) -> None:
        # s27-84: a stray copy of HybridRetriever.refresh shadowed this
        # delegating def (AttributeError on 'lexical' — the wrapper wraps
        # `inner`, not the two sub-retrievers).
        fn = getattr(self.inner, "refresh", None)
        if fn is not None:
            fn()
