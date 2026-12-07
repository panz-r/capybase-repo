"""Persisted vector cache for the embedding retriever.

Without this, ``EmbeddingRetriever._build`` re-embeds every accepted experience
on every process start — fine at tens of entries, a re-embed cliff as the corpus
grows past hundreds. This module provides a durable cache so only NEW corpus
entries (content_keys not yet seen) get embedded; cached vectors load from disk.

Three backends, selected by ``MemoryConfig.vector_cache``:

- **sqlite-vec** (primary when ``auto``): a ``vec0`` virtual table keyed by
  ``content_key``. ANN ``KNN`` search; handles tens of thousands of vectors with
  sub-millisecond query latency on CPU. Requires the ``sqlite-vec`` package.
- **numpy** (fallback): a flat ``(N, dim)`` float32 ``.npy`` array, L2-normalized
  so cosine = dot-product, plus a JSONL manifest mapping row → content_key.
  Linear scan (``N×dim`` dot), fast enough to low-thousands.
- **in-memory** (when both deps absent, or ``vector_cache="off"``): the prior
  behavior — re-embed everything each run, vectors held in a Python list.

The cache is **content-keyed**, not store-position-keyed: the key is the
``(base, current, replayed, resolved)`` tuple (the same key ``HybridRetriever``
fuses on), rendered as a stable JSON string. So a re-embed is skipped iff the
*exact* example content was embedded before — robust to store reordering, dedup,
and appends interleaved across sessions.

Lazy-imported: numpy / sqlite_vec are optional. Any import failure or open error
degrades one tier (sqlite_vec → numpy → in-memory); the retriever never hard-
fails because of the cache. All public methods are best-effort and never raise.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Protocol


class Embedder(Protocol):
    """Minimal embed contract (mirrors EmbeddingsClient)."""

    def embed(self, texts: str | list[str]) -> list[list[float]]: ...


def content_key(base: str, current: str, replayed: str, resolved: str,
                 *, model: str = "") -> str:
    """Stable string key for an experience's content.

    Mirrors ``retriever._example_key`` (the tuple the HybridRetriever fuses on),
    rendered as compact JSON so it's hash-stable across processes and survives
    JSONL round-trips. Two examples with identical four sides share a key — so a
    re-embed is skipped on cache hit regardless of store ordering.

    RF-765/RR38-47: the key carries the EMBEDDER's model identity —
    a cache entry is only valid for the embedder that produced it,
    and a content-only key served a warm cache forever across an
    embeddings-model swap (wrong-space vectors as few-shot evidence,
    or permanent dead retrieval when dimensions differ; the
    dimension healing lives in ``add`` and never fires when nothing
    is "missing").
    """
    # RR61-06: ensure_ascii — a carrier side made the KEY a carrier
    # string; the sqlite bind strict-encodes and the whole add()
    # batch died at the FIRST carrier key (every clean example in
    # the call lost too — the cache permanently cold). The retriever's
    # cache path reads this one function: the second derivation it
    # kept in step by a docstring is gone.
    return json.dumps(
        [model, base, current, replayed, resolved],
        ensure_ascii=True, separators=(",", ":"))


# ---------------------------------------------------------------------------
# Backend Protocol
# ---------------------------------------------------------------------------


class VectorCache:
    """The cache contract the retriever talks to.

    ``load`` returns the vectors+keys already cached (or empty if cold). ``add``
    persists newly-embedded vectors alongside their content_keys. ``rebuild``
    replaces the cache wholesale (used after pruning deleted content_keys).
    Implementations are best-effort: a disk write failure is swallowed (the
    vectors still work in-memory for this run; next run re-embeds).
    """

    def load(self) -> tuple[list[list[float]], list[str]]:
        """Return ``(vectors, content_keys)`` from disk, or ``([], [])`` if cold."""
        raise NotImplementedError

    def add(self, vectors: list[list[float]], keys: list[str]) -> None:
        """Persist ``vectors`` with parallel ``keys`` (append)."""
        raise NotImplementedError

    def rebuild(self, vectors: list[list[float]], keys: list[str]) -> None:
        """Replace the cache wholesale with ``vectors``/``keys``."""
        raise NotImplementedError


class InMemoryCache(VectorCache):
    """No persistence — the prior behavior (re-embed every run).

    Returned when no durable backend is available. ``load`` is always empty;
    ``add``/``rebuild`` are no-ops. The retriever still works for the current
    process; the only cost is re-embedding on the next start.
    """

    def load(self) -> tuple[list[list[float]], list[str]]:
        return [], []

    def add(self, vectors: list[list[float]], keys: list[str]) -> None:
        pass

    def rebuild(self, vectors: list[list[float]], keys: list[str]) -> None:
        pass


# ---------------------------------------------------------------------------
# numpy backend (fallback)
# ---------------------------------------------------------------------------


class NumpyVectorCache(VectorCache):
    """Flat normalized ``.npy`` array + JSONL row→key manifest.

    Vectors are L2-normalized on write so cosine = ``dot(query, row)`` (a single
    matrix-vector product at query time). Linear scan over ``N`` rows; fast
    enough to low-thousands of vectors, which covers the vast majority of rebase
    histories. The manifest is a JSONL file (one key per line, aligned to row
    index) so it's grep-able and append-friendly.
    """

    def __init__(self, path_stem: str | Path) -> None:
        self.array_path = Path(str(path_stem) + ".npy")
        self.manifest_path = Path(str(path_stem) + ".npy.manifest.jsonl")

    def load(self) -> tuple[list[list[float]], list[str]]:
        if not self.array_path.is_file() or not self.manifest_path.is_file():
            return [], []
        try:
            import numpy as np  # lazy; optional dep

            arr = np.load(self.array_path)
            if arr.ndim != 2 or arr.shape[0] == 0:
                return [], []
            keys = self._read_manifest()
            if len(keys) != arr.shape[0]:
                # Manifest/array drift — treat as cold (rebuild will reconcile).
                return [], []
            return arr.tolist(), keys
        except Exception:  # noqa: BLE001 - cache is best-effort
            return [], []

    def add(self, vectors: list[list[float]], keys: list[str]) -> None:
        if not vectors:
            return
        try:
            import numpy as np

            new = self._normalize(np.asarray(vectors, dtype="float32"))
            # RR15-09: a DIMENSION change (model switch) discards the
            # existing rows — the manifest must be REWRITTEN with them,
            # or it keeps the old keys and every future load() sees
            # manifest/array drift and returns cold forever (probe
            # pre-fix: permanently ([], []) after one 768->1536 add).
            # RR19-11: stacking the array is only sound when the
            # manifest is IN LOCKSTEP with it (present, and its key
            # count == the existing rows). The old code stacked on
            # dims-match alone while _write appended the manifest
            # only when its file existed — an orphaned ARRAY
            # (manifest pruned/lost) stacked N+K rows over a "w"
            # manifest of K keys, and the MIRROR (orphaned manifest,
            # array lost) appended N+K keys over K rows: both drift
            # permanently and every future load() reads cold
            # (re-embedding the whole store each run).
            append = False
            if self.array_path.is_file() \
                    and self.manifest_path.is_file():
                existing = np.load(self.array_path)
                if (existing.ndim == 2
                        and existing.shape[1] == new.shape[1]
                        and len(self._read_manifest())
                        == existing.shape[0]):
                    new = np.vstack([existing, new])
                    append = True
            self._write(new, keys, append_manifest=append)
        except Exception:  # noqa: BLE001 - never break the run for a cache write
            pass

    def rebuild(self, vectors: list[list[float]], keys: list[str]) -> None:
        if not vectors:
            self._clear()
            return
        try:
            import numpy as np

            arr = self._normalize(np.asarray(vectors, dtype="float32"))
            self._write(arr, keys, append_manifest=False)
        except Exception:  # noqa: BLE001
            pass

    def _write(self, arr, keys: list[str], *, append_manifest: bool) -> None:
        import os

        import numpy as np

        self.array_path.parent.mkdir(parents=True, exist_ok=True)
        # RR24-03: STAGED write — np.save used to hit the LIVE array
        # first and the manifest second, so any failure in the
        # manifest leg (SIGTERM, ENOSPC mid-write, a refused open)
        # landed N+K rows over N keys: RR19-11's lockstep guard then
        # read every future load() as PERMANENT cold and add()
        # rebuilt over the corpse — the whole cache re-embedded per
        # run after one interrupted write. Both halves now stage to
        # pid-unique temps (np.save through an open HANDLE — the
        # path form appends '.npy' to the temp name and the replace
        # would miss), fsync, then replace back-to-back with the
        # MANIFEST LAST: the manifest is the commit marker — a state
        # where the manifest is NEW always has the array NEW too,
        # and the only intermediate state (new array, old manifest)
        # is the SAFE drift the lockstep guard already refuses.
        tmp_arr = self.array_path.with_name(
            f".{self.array_path.name}.{os.getpid()}.tmp")
        tmp_man = self.manifest_path.with_name(
            f".{self.manifest_path.name}.{os.getpid()}.tmp")
        try:
            with open(tmp_arr, "wb") as fh:
                np.save(fh, arr)
                fh.flush()
                os.fsync(fh.fileno())
            lines: list[str] = []
            if append_manifest and self.manifest_path.is_file():
                lines = self._read_manifest()
            with open(tmp_man, "w", encoding="utf-8") as fh:
                for k in [*lines, *keys]:
                    fh.write(k + "\n")
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp_arr, self.array_path)
            os.replace(tmp_man, self.manifest_path)
        except BaseException:
            # the temps never graduate: no half-state on the live pair
            for t in (tmp_arr, tmp_man):
                try:
                    t.unlink(missing_ok=True)
                except OSError:
                    pass
            raise

    def _read_manifest(self) -> list[str]:
        out: list[str] = []
        with open(self.manifest_path, encoding="utf-8") as fh:
            for line in fh:
                line = line.rstrip("\n")
                if line:
                    out.append(line)
        return out

    def _clear(self) -> None:
        for p in (self.array_path, self.manifest_path):
            try:
                p.unlink(missing_ok=True)
            except Exception:  # noqa: BLE001
                pass

    @staticmethod
    def _normalize(arr):
        import numpy as np

        norms = np.linalg.norm(arr, axis=1, keepdims=True)
        norms[norms == 0] = 1.0
        return arr / norms


# ---------------------------------------------------------------------------
# sqlite-vec backend (primary)
# ---------------------------------------------------------------------------


class SqliteVecCache(VectorCache):
    """A ``vec0`` virtual table keyed by ``content_key``.

    Schema: ``CREATE VIRTUAL TABLE vec_examples USING vec0(embedding float[<dim>],
    content_key text)``. The dimension is fixed at table-creation from the first
    vector seen; a dimension mismatch on ``add`` drops the table and recreates
    (handles a model swap that changed the embedding width). Query is ANN ``KNN``;
    for the retriever's cosine need, raw float32 vectors are stored (sqlite-vec's
    default L2 distance is monotonic in cosine for normalized vectors, and the
    retriever post-filters by the calibrated floor anyway).
    """

    def __init__(self, path_stem: str | Path) -> None:
        self.db_path = Path(str(path_stem) + ".vec.sqlite")
        self._conn: sqlite3.Connection | None = None

    @property
    def conn(self) -> sqlite3.Connection:
        if self._conn is None:
            self._conn = self._open()
        return self._conn

    def _open(self) -> sqlite3.Connection:
        import sqlite_vec  # lazy; optional dep

        # RR22-07: the cache is a shared-workspace concurrency point
        # (parallel workers) — a 30s busy wait instead of the 5s
        # default, and WAL so readers never queue behind a writer's
        # exclusive lock. The blueprint's post-DDL commit and explicit
        # busy_timeout PRAGMA were calibrated off: Python's sqlite3
        # autocommits DDL (in_transaction is False after CREATE, live-
        # probed) and connect(timeout=...) already installs the busy
        # handler the PRAGMA would duplicate.
        db = sqlite3.connect(str(self.db_path), timeout=30.0)
        db.enable_load_extension(True)
        sqlite_vec.load(db)
        db.enable_load_extension(False)
        try:
            db.execute("PRAGMA journal_mode=WAL")
        except sqlite3.OperationalError:
            # RR22-07 review pass: filesystems without WAL's shared-memory
            # primitives (network mounts, some overlayfs) refuse the
            # pragma — the default journal beats a crashed cache:
            # ensure_embedded's own contract is 'Never raises', and
            # load()'s _table_exists sits outside its try.
            pass
        return db

    def _table_exists(self) -> bool:
        row = self.conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='vec_examples'"
        ).fetchone()
        return row is not None

    def _ensure_table(self, dim: int) -> None:
        if self._table_exists():
            return
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn.execute(
            f"CREATE VIRTUAL TABLE vec_examples USING vec0(embedding float[{dim}], content_key text)"
        )

    def _drop_table(self) -> None:
        if self._table_exists():
            self.conn.execute("DROP TABLE vec_examples")
            self.conn.commit()

    def load(self) -> tuple[list[list[float]], list[str]]:
        # RR37-22: the whole body inside the envelope — _table_exists
        # lazily OPENS the connection (connect + sqlite_vec.load + WAL),
        # so a corrupt db file (DatabaseError) or a held lock raised out
        # of load() BEFORE the never-raises contract's try existed; one
        # garbage file then silently converted the cache path to a
        # full re-embed every run (the numpy twin's shape).
        try:
            if not self.db_path.is_file() or not self._table_exists():
                return [], []
            rows = self.conn.execute(
                "SELECT embedding, content_key FROM vec_examples ORDER BY rowid"
            ).fetchall()
            import sqlite_vec as sv  # noqa: F811 - re-import for deserialize

            vecs: list[list[float]] = []
            keys: list[str] = []
            for emb, key in rows:
                # sqlite-vec stores floats as a packed blob; unpack to a list.
                # RR57-92: PER-ROW try — one corrupt blob used to raise
                # out of the whole loop and the except returned the
                # COLD cache forever (the row never left the table;
                # zero healing callers). A bad row skips; the rest
                # serve.
                try:
                    import struct

                    n = len(emb) // 4
                    vecs.append(list(struct.unpack(f"{n}f", emb)))
                    keys.append(key)
                except Exception:  # noqa: BLE001 — skip the corrupt row
                    continue
            return vecs, keys
        except Exception:  # noqa: BLE001 - cache is best-effort
            return [], []

    def add(self, vectors: list[list[float]], keys: list[str]) -> None:
        if not vectors:
            return
        try:
            import sqlite_vec as sv

            dim = len(vectors[0])
            self._ensure_table(dim)
            existing_dim = self._existing_dim()
            if existing_dim is not None and existing_dim != dim:
                # Model swap changed the embedding width — rebuild from scratch.
                self._drop_table()
                self._ensure_table(dim)
            with self.conn:
                # RR57-92: dedup-by-key — every process re-ran add()
                # over the same corpus and INSERTed duplicates without
                # bound (a rebuild was the only check, and nothing
                # called it). An already-present key skips.
                _have = {
                    r[0] for r in self.conn.execute(
                        "SELECT content_key FROM vec_examples").fetchall()}
                for vec, key in zip(vectors, keys):
                    if key in _have:
                        continue
                    self.conn.execute(
                        "INSERT INTO vec_examples(embedding, content_key) "
                        "VALUES (?, ?)",
                        (sv.serialize_float32(vec), key),
                    )
                    _have.add(key)
        except Exception:  # noqa: BLE001 - never break the run for a cache write
            pass

    def rebuild(self, vectors: list[list[float]], keys: list[str]) -> None:
        try:
            self._drop_table()
            if not vectors:
                return
            self.add(vectors, keys)
        except Exception:  # noqa: BLE001
            pass

    def _existing_dim(self) -> int | None:
        if not self._table_exists():
            return None
        try:
            # RR15-10: read the dimension from the TABLE DDL, not a
            # sample row — an empty-but-created table returned None and
            # the drop/recreate never fired, so every insert of a new
            # dimension failed silently inside add's except (probe:
            # table created at float[4], empty; an 8-dim add loaded
            # zero rows back).
            row = self.conn.execute(
                "SELECT sql FROM sqlite_master WHERE type='table' "
                "AND name='vec_examples'"
            ).fetchone()
            if not row or not row[0]:
                return None
            import re
            m = re.search(r"float\[(\d+)\]", row[0])
            return int(m.group(1)) if m else None
        except Exception:  # noqa: BLE001
            return None


# ---------------------------------------------------------------------------
# Factory
# ---------------------------------------------------------------------------


def _have_sqlite_vec() -> bool:
    try:
        import sqlite_vec  # noqa: F401

        return True
    except Exception:  # noqa: BLE001
        return False


def _have_numpy() -> bool:
    try:
        import numpy  # noqa: F401

        return True
    except Exception:  # noqa: BLE001
        return False


def make_vector_cache(
    backend: str, path_stem: str | Path
) -> VectorCache:
    """Construct the configured cache, degrading across backends.

    ``backend``: ``"auto"`` (sqlite-vec → numpy → in-memory), ``"sqlite_vec"``,
    ``"numpy"``, or ``"off"``. A forced backend that's unavailable raises
    ``ValueError`` so a misconfiguration is loud; ``"auto"`` never raises.
    """
    b = (backend or "auto").lower()
    if b == "off":
        return InMemoryCache()
    if b == "sqlite_vec":
        if not _have_sqlite_vec():
            raise ValueError("vector_cache='sqlite_vec' but the sqlite_vec package is not installed")
        return SqliteVecCache(path_stem)
    if b == "numpy":
        if not _have_numpy():
            raise ValueError("vector_cache='numpy' but numpy is not installed")
        return NumpyVectorCache(path_stem)
    if b == "auto":
        if _have_sqlite_vec():
            return SqliteVecCache(path_stem)
        if _have_numpy():
            return NumpyVectorCache(path_stem)
        return InMemoryCache()
    raise ValueError(f"unknown vector_cache backend: {backend!r}")


# ---------------------------------------------------------------------------
# Reconcile helper (the build path the retriever calls)
# ---------------------------------------------------------------------------


def build_cached_vectors(
    cache: VectorCache,
    embedder: Embedder,
    signatures: list[str],
    keys: list[str],
) -> tuple[list[list[float]], list[str]]:
    """Return ``(vectors, keys)`` aligned to ``keys``, embedding only NEW entries.

    The cache is consulted first: any ``content_key`` already cached loads from
    disk. The remainder (keys not in the cache, or a cold cache) are embedded in
    bounded ``BatchEmbeddingClient`` batches (RR57-92) and persisted via
    ``cache.add``. If a cached key is absent from the current ``keys`` set
    (the store pruned it), it's dropped; on embed failure the short-return
    filters BOTH lists — they can be SHORTER than ``len(keys)`` and remain
    aligned to each other.

    Never raises: an embed failure returns whatever cached vectors exist (the
    retriever then sees a partial corpus, which is correct — it just won't have
    few-shot for the un-embeddable entries this run).
    """
    if not keys:
        return [], []
    cached_vecs, cached_keys = cache.load()
    cached: dict[str, list[float]] = dict(zip(cached_keys, cached_vecs))

    missing_idx = [i for i, k in enumerate(keys) if k not in cached]
    if missing_idx:
        missing_texts = [signatures[i] for i in missing_idx]
        missing_keys = [keys[i] for i in missing_idx]
        try:
            # RR57-92: the re-embed cliff rides the BATCH client — the
            # old ONE request for the whole corpus hit the server's
            # per-request cap (a failure silently voided few-shot for
            # the run), and each bounded batch that lands is CACHED
            # before the next leaves (a later batch's failure keeps
            # the earlier batches' vectors).
            from capybase.memory.embeddings import BatchEmbeddingClient
            batcher = BatchEmbeddingClient(embedder)
            bs = batcher.batch_size
            for i in range(0, len(missing_texts), bs):
                seg_t = missing_texts[i:i + bs]
                seg_k = missing_keys[i:i + bs]
                seg_v = batcher.client.embed(seg_t)
                if len(seg_v) != len(seg_t):
                    # a short batch (endpoint hiccup) keeps its aligned
                    # head only
                    seg_v = seg_v[: len(seg_t)]
                    seg_k = seg_k[: len(seg_v)]
                for k, v in zip(seg_k, seg_v):
                    cached[k] = v
                cache.add(seg_v, seg_k)
        except Exception:  # noqa: BLE001 - embed failure → the cached
            # subset (the batches that landed are already persisted)
            pass

    out_vecs: list[list[float]] = []
    out_keys: list[str] = []
    for k in keys:
        v = cached.get(k)
        if v:
            out_vecs.append(v)
            out_keys.append(k)
    return out_vecs, out_keys
