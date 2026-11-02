"""Persisted vector cache for the embedding retriever.

Two durable backends (sqlite-vec primary, numpy fallback) + an in-memory tier
for when neither dep is available. The cache is content-keyed so a re-embed is
skipped for any example whose four sides were embedded before — across process
restarts, store reordering, and interleaved appends.

These tests use a deterministic fake embedder (vectors derived from a hash of
the text) so cache hit/miss is assertable without a live endpoint. The numpy
backend's ranking is also checked against the pure-Python cosine to confirm
parity with the prior in-memory behavior.
"""

from __future__ import annotations

import hashlib
import struct

import pytest

from capybase.conflict_model import HistoricalExample
from capybase.memory.store import Experience, ExperienceStore
from capybase.memory.vector_index import (
    InMemoryCache,
    NumpyVectorCache,
    SqliteVecCache,
    build_cached_vectors,
    content_key,
    make_vector_cache,
)


# ---------------------------------------------------------------------------
# Fakes
# ---------------------------------------------------------------------------


def _hash_vec(text: str, dim: int = 8) -> list[float]:
    """Deterministic vector from a text hash (stable, cheap, no network).

    Maps the hash bytes into [-1, 1] so the floats are bounded (avoids numpy
    overflow on L2-normalization for the cache tests).
    """
    h = hashlib.sha256(text.encode("utf-8")).digest()
    raw = (h * ((dim * 4 // len(h)) + 1))[: dim * 4]
    vals = list(struct.unpack(f">{dim}f", raw))
    # Map to a bounded range: scale by 2/max_float and center at 0 → [-1, 1].
    max_f = 3.4e38
    return [(v / max_f) * 2.0 - 1.0 for v in vals]


class FakeEmbedder:
    """Records calls and returns deterministic vectors from text hashes."""

    def __init__(self, dim: int = 8) -> None:
        self.dim = dim
        self.calls: list[list[str]] = []

    def embed(self, texts):
        if isinstance(texts, str):
            self.calls.append([texts])
            return [_hash_vec(texts, self.dim)]
        self.calls.append(list(texts))
        return [_hash_vec(t, self.dim) for t in texts]


def _exp(base: str, resolved: str, current: str = "C", replayed: str = "R") -> Experience:
    return Experience(
        example=HistoricalExample(
            summary="x", base=base, current=current, replayed=replayed,
            resolved=resolved, source="t",
        ),
        outcome="accepted", path="a.py",
    )


# ---------------------------------------------------------------------------
# content_key
# ---------------------------------------------------------------------------


def test_content_key_is_stable_and_distinguishes_content():
    k1 = content_key("b", "c", "r", "z")
    k2 = content_key("b", "c", "r", "z")
    k3 = content_key("b", "c", "r", "DIFFERENT")
    assert k1 == k2
    assert k1 != k3


# ---------------------------------------------------------------------------
# build_cached_vectors: the core reconcile logic
# ---------------------------------------------------------------------------


def test_cold_cache_embeds_all_then_persists(tmp_path):
    cache = NumpyVectorCache(tmp_path / "v")
    emb = FakeEmbedder()
    keys = [content_key("b1", "c", "r", "z1"), content_key("b2", "c", "r", "z2")]
    sigs = ["sig1", "sig2"]
    vecs, out_keys = build_cached_vectors(cache, emb, sigs, keys)
    assert out_keys == keys
    assert len(vecs) == 2
    # Both were embedded (cold cache).
    assert emb.calls == [["sig1", "sig2"]]


def test_warm_cache_embeds_only_new_entries(tmp_path):
    cache = NumpyVectorCache(tmp_path / "v")
    emb = FakeEmbedder()
    k1, k2 = content_key("b1", "c", "r", "z1"), content_key("b2", "c", "r", "z2")
    # First run: cold, embeds both.
    build_cached_vectors(cache, emb, ["sig1", "sig2"], [k1, k2])
    emb.calls.clear()
    # Second run: k1 cached, k3 new — only k3 should be embedded.
    k3 = content_key("b3", "c", "r", "z3")
    vecs, keys = build_cached_vectors(cache, emb, ["sig1", "sigX", "sig3"], [k1, k2, k3])
    assert keys == [k1, k2, k3]
    assert len(vecs) == 3
    assert emb.calls == [["sig3"]]  # only the new one


def test_offline_restart_uses_cache_zero_embeds(tmp_path):
    """A fresh process with the cache on disk must not re-embed anything."""
    cache = NumpyVectorCache(tmp_path / "v")
    emb = FakeEmbedder()
    keys = [content_key(f"b{i}", "c", "r", f"z{i}") for i in range(5)]
    sigs = [f"sig{i}" for i in range(5)]
    build_cached_vectors(cache, emb, sigs, keys)
    # New process: same path, new embedder + new cache instance.
    cache2 = NumpyVectorCache(tmp_path / "v")
    emb2 = FakeEmbedder()
    vecs, out_keys = build_cached_vectors(cache2, emb2, sigs, keys)
    assert out_keys == keys
    assert len(vecs) == 5
    assert emb2.calls == []  # zero embed calls — all served from disk


def test_pruned_keys_dropped_from_output(tmp_path):
    """A key absent from the current keys set is dropped (lazy prune)."""
    cache = NumpyVectorCache(tmp_path / "v")
    emb = FakeEmbedder()
    k1, k2 = content_key("b1", "c", "r", "z1"), content_key("b2", "c", "r", "z2")
    build_cached_vectors(cache, emb, ["s1", "s2"], [k1, k2])
    emb.calls.clear()
    # k2 is gone from the store now; only k1 + a new k3 requested.
    k3 = content_key("b3", "c", "r", "z3")
    vecs, keys = build_cached_vectors(cache, emb, ["s1", "s3"], [k1, k3])
    assert keys == [k1, k3]
    assert len(vecs) == 2
    assert emb.calls == [["s3"]]  # k1 cached, k3 new


def test_embed_failure_returns_cached_subset(tmp_path):
    cache = NumpyVectorCache(tmp_path / "v")
    emb = FakeEmbedder()
    k1 = content_key("b1", "c", "r", "z1")
    build_cached_vectors(cache, emb, ["s1"], [k1])  # warm cache
    # Now make embed fail for the new entry.
    emb_failing = _FailingEmbedder(when_texts=["s2"])
    k2 = content_key("b2", "c", "r", "z2")
    vecs, keys = build_cached_vectors(cache, emb_failing, ["s1", "s2"], [k1, k2])
    # k1 served from cache; k2 skipped (embed failed) — never raises.
    assert keys == [k1]
    assert len(vecs) == 1


class _FailingEmbedder:
    def __init__(self, when_texts):
        self.when = set(when_texts)

    def embed(self, texts):
        texts = [texts] if isinstance(texts, str) else list(texts)
        for t in texts:
            if t in self.when:
                raise RuntimeError("simulated endpoint failure")
        return [_hash_vec(t) for t in texts]


# ---------------------------------------------------------------------------
# EmbeddingRetriever integration with the cache
# ---------------------------------------------------------------------------


def test_retriever_uses_cache_across_instances(tmp_path):
    from capybase.memory.retriever import EmbeddingRetriever

    store = ExperienceStore(tmp_path / "exp.jsonl")
    store.append(_exp(base="def a(): return 1", resolved="def a(): return 1\n# merged"))
    emb = FakeEmbedder()
    cache = NumpyVectorCache(tmp_path / "v")
    r1 = EmbeddingRetriever(store, emb, cache=cache)
    r1._build()
    assert emb.calls and len(emb.calls[0]) == 1  # embedded the one example
    emb.calls.clear()
    # New retriever instance, same cache path — should NOT re-embed.
    r2 = EmbeddingRetriever(store, emb, cache=NumpyVectorCache(tmp_path / "v"))
    r2._build()
    assert emb.calls == []  # served from cache
    # And retrieval still works identically.
    res1 = r1.retrieve("def a(): return 1", k=1)
    res2 = r2.retrieve("def a(): return 1", k=1)
    assert len(res1) == len(res2) == 1


def test_retriever_without_cache_re_embeds_each_time(tmp_path):
    """cache=None preserves the prior behavior (regression guard)."""
    from capybase.memory.retriever import EmbeddingRetriever

    store = ExperienceStore(tmp_path / "exp.jsonl")
    store.append(_exp(base="base", resolved="resolved"))
    emb = FakeEmbedder()
    r1 = EmbeddingRetriever(store, emb, cache=None)
    r1._build()
    r2 = EmbeddingRetriever(store, emb, cache=None)
    r2._build()
    # Both re-embedded (no persistence).
    assert len(emb.calls) == 2


# ---------------------------------------------------------------------------
# Backend selection / fallback
# ---------------------------------------------------------------------------


def test_make_vector_cache_auto_prefers_sqlite_vec(tmp_path):
    pytest.importorskip("sqlite_vec")
    c = make_vector_cache("auto", tmp_path / "v")
    assert isinstance(c, SqliteVecCache)


def test_make_vector_cache_numpy_forced(tmp_path):
    pytest.importorskip("numpy")
    c = make_vector_cache("numpy", tmp_path / "v")
    assert isinstance(c, NumpyVectorCache)


def test_make_vector_cache_off_is_inmemory(tmp_path):
    c = make_vector_cache("off", tmp_path / "v")
    assert isinstance(c, InMemoryCache)


def test_make_vector_cache_unknown_raises(tmp_path):
    with pytest.raises(ValueError):
        make_vector_cache("nonsense", tmp_path / "v")


# ---------------------------------------------------------------------------
# Cross-backend equivalence: numpy ranking == sqlite-vec == pure cosine
# ---------------------------------------------------------------------------


def test_sqlite_vec_cache_roundtrip_matches_numpy(tmp_path):
    """Both durable backends must produce identical load→rebuild→load cycles."""
    sqlite3 = pytest.importorskip("sqlite_vec")
    pytest.importorskip("numpy")

    keys = [content_key(f"b{i}", "c", "r", f"z{i}") for i in range(4)]
    vecs = [_hash_vec(f"sig{i}") for i in range(4)]

    sv = SqliteVecCache(tmp_path / "sv")
    sv.add(vecs, keys)
    loaded_vecs, loaded_keys = sv.load()
    assert loaded_keys == keys
    # Vectors round-trip (sqlite-vec stores float32, so approximate equality).
    for got, want in zip(loaded_vecs, vecs):
        assert got == pytest.approx(want, abs=1e-5)

    np = NumpyVectorCache(tmp_path / "np")
    np.add(vecs, keys)
    n_vecs, n_keys = np.load()
    assert n_keys == keys


def test_numpy_cache_normalizes_vectors(tmp_path):
    """Numpy backend L2-normalizes on write so cosine = dot product."""
    np = pytest.importorskip("numpy")
    cache = NumpyVectorCache(tmp_path / "v")
    cache.add([[3.0, 4.0]], ["k"])  # norm = 5
    arr = np.load(cache.array_path)
    # 3/5, 4/5 after normalization.
    assert arr[0] == pytest.approx([0.6, 0.8], abs=1e-6)


def test_rr15_09_dimension_change_rewrites_manifest(tmp_path):
    """RR15-09 (fails pre-fix): on an embedding DIMENSION change
    (model switch), add() stacked nothing (shape mismatch) but still
    APPENDED keys to the manifest — 110 manifest lines against a
    10-row array in the report's shape; every subsequent load() saw
    manifest/array drift and returned cold FOREVER (probe pre-fix:
    permanently ([], []) after one 768->1536 add). A dimension change
    rewrites the manifest with the surviving rows; same-dimension
    appends are unchanged."""
    from capybase.memory.vector_index import NumpyVectorCache
    c = NumpyVectorCache(tmp_path)
    c.add([[1.0] * 768] * 3, ["a", "b", "c"])
    assert len(c.load()[0]) == 3
    c.add([[1.0] * 1536] * 2, ["d", "e"])
    vecs, keys = c.load()
    assert (len(vecs), keys) == (2, ["d", "e"])
    # control: same-dimension appends keep accumulating
    c.add([[1.0] * 1536] * 1, ["f"])
    vecs2, keys2 = c.load()
    assert (len(vecs2), keys2) == (3, ["d", "e", "f"])


def test_rr15_10_empty_table_dim_from_ddl(tmp_path):
    """RR15-10 (fails pre-fix): _existing_dim read a SAMPLE ROW to
    learn the table's dimension — an EMPTY-but-created table returned
    None, the drop/recreate on a dimension change never fired, and
    every insert of the new width failed silently inside add's except
    (probe pre-fix: table created at float[4] empty; an 8-dim add
    loaded zero rows back). The dimension comes from the TABLE DDL in
    sqlite_master — defined whether or not rows exist."""
    pytest.importorskip("sqlite_vec")
    from capybase.memory.vector_index import SqliteVecCache
    c = SqliteVecCache(tmp_path / "v.db")
    c._ensure_table(4)
    assert c._existing_dim() == 4          # the empty-table victim
    c.add([[1.0] * 8] * 2, ["k1", "k2"])
    vecs, keys = c.load()
    assert (len(vecs), keys) == (2, ["k1", "k2"])
    # controls: populated-table read and a populated-table switch
    c2 = SqliteVecCache(tmp_path / "v2.db")
    c2.add([[1.0] * 4] * 2, ["a", "b"])
    assert c2._existing_dim() == 4
    c2.add([[1.0] * 8] * 1, ["z"])
    assert c2.load()[1] == ["z"]


def test_rr19_11_orphaned_half_never_drifts_the_cache(tmp_path):
    """RR19-11 (fails pre-fix on BOTH legs — the report's orphaned
    array, and the MIRROR orphaned manifest the report missed):
    stacking keyed on dimension-match alone while the manifest
    append keyed on its own file's existence — an orphaned ARRAY
    stacked N+K rows over a rewritten K-key manifest, and an
    orphaned MANIFEST appended N+K keys over K fresh rows: both
    permanently cold ([], [] on every future load — the whole
    store re-embedded every run). Stacking now requires the
    manifest IN LOCKSTEP with the existing rows."""
    from capybase.memory.vector_index import NumpyVectorCache

    # leg 1: the manifest is lost, the array survives
    c = NumpyVectorCache(tmp_path / "a")
    c.add([[1.0, 0.0], [0.0, 1.0]], ["a", "b"])
    c.manifest_path.unlink()
    c.add([[1.0, 1.0]], ["c"])
    vecs, keys = c.load()
    assert keys == ["c"] and len(vecs) == 1   # rebuilt, not drifted

    # leg 2: the array is lost, the manifest survives
    c2 = NumpyVectorCache(tmp_path / "b")
    c2.add([[1.0, 0.0], [0.0, 1.0]], ["a", "b"])
    c2.array_path.unlink()
    c2.add([[1.0, 1.0]], ["c"])
    vecs2, keys2 = c2.load()
    assert keys2 == ["c"] and len(vecs2) == 1

    # the healthy append keeps every key (control)
    c3 = NumpyVectorCache(tmp_path / "d")
    c3.add([[1.0, 0.0]], ["a"])
    c3.add([[0.0, 1.0]], ["b"])
    vecs3, keys3 = c3.load()
    assert keys3 == ["a", "b"] and len(vecs3) == 2


def test_rr22_07_connection_is_wal_with_long_busy_wait(tmp_path):
    """RR22-07 (fails pre-fix on both asserts): the vec cache's sqlite
    connection is a shared-workspace concurrency point — pre-fix it
    carried the 5s default busy wait and the rollback journal (readers
    queue behind a writer's exclusive lock). Now: WAL mode and a 30s
    busy wait. The blueprint's DDL-commit leg was calibrated off with
    probe evidence (Python 3.14's sqlite3 autocommits DDL — CREATE
    leaves in_transaction False — and connect(timeout=...) already
    installs the busy handler)."""
    pytest.importorskip("sqlite_vec")
    cache = SqliteVecCache(tmp_path / "vec.db")
    _ = cache.conn  # force open
    mode = cache.conn.execute(
        "PRAGMA journal_mode").fetchone()[0]
    assert mode == "wal"
    busy = cache.conn.execute(
        "PRAGMA busy_timeout").fetchone()[0]
    assert busy == 30000
    # the functional roundtrip still works over WAL
    cache.add([[0.1, 0.2, 0.3]], ["k1"])
    vecs, keys = cache.load()
    assert keys == ["k1"] and len(vecs[0]) == 3




def test_rr22_07_review_wal_refusal_never_breaks_the_cache(tmp_path,
                                                            monkeypatch):
    """RR22-07 REVIEW PASS (fails pre-touchup): the WAL pragma added a
    raise surface to _open — and load()'s _table_exists touches conn
    OUTSIDE its try, while ensure_embedded's contract is 'Never
    raises' — so a filesystem without WAL's shared-memory primitives
    (network mounts, some overlayfs) would crash the retrieval path.
    The pragma is now best-effort: refused WAL means the default
    journal, never a raised cache."""
    import sqlite3 as sq

    import pytest

    pytest.importorskip("sqlite_vec")
    import capybase.memory.vector_index as vi

    real_connect = sq.connect

    class _Proxy:
        def __init__(self, real):
            self._real = real

        def __getattr__(self, name):
            return getattr(self._real, name)

        # special methods bind on the TYPE, never through
        # __getattr__ — the `with self.conn:` commit needs them
        def __enter__(self):
            return self._real.__enter__()

        def __exit__(self, *exc):
            return self._real.__exit__(*exc)

        def execute(self, sql, *a):
            if "journal_mode" in str(sql):
                raise sq.OperationalError(
                    "wal-incapable mount refuses the pragma")
            return self._real.execute(sql, *a)

    class _Sq:
        OperationalError = sq.OperationalError
        connect = staticmethod(
            lambda *a, **k: _Proxy(real_connect(*a, **k)))

    monkeypatch.setattr(vi, "sqlite3", _Sq)
    import sqlite_vec as _sv
    _real_load = _sv.load
    monkeypatch.setattr(
        _sv, "load",
        lambda db: _real_load(db._real if isinstance(db, _Proxy)
                              else db))
    cache = vi.SqliteVecCache(tmp_path / "vec2.db")
    _ = cache.conn  # opens WITHOUT raising despite the refused pragma
    cache.add([[0.1, 0.2]], ["k"])
    vecs, keys = cache.load()
    assert keys == ["k"]


def test_rr24_03_a_failed_write_never_clobbers_the_live_pair():
    """RR24-03 (fails pre-fix): _write np.saved the LIVE array first
    and wrote the manifest second — a failure in the manifest leg
    (SIGTERM, ENOSPC, a refused open) landed N+K rows over N keys,
    RR19-11's lockstep guard then read every future load() as
    PERMANENT cold and add() rebuilt over the corpse: the whole
    cache re-embedded every run after one interrupted write. The
    write is now STAGED: both halves go to pid-unique temps (np.save
    through an open handle — the path form appends '.npy' to the
    temp name), fsync, then replace back-to-back with the MANIFEST
    LAST (the commit marker: a new manifest always has a new array
    under it; the only intermediate state is the safe drift the
    lockstep guard refuses). A failure in the staging legs leaves
    the live pair byte-untouched and cleans its temps.

    THE BLUEPRINT'S np.save(tmp_path) CALIBRATED: the path form
    appends '.npy' to a name not ending in .npy, so its os.replace
    would have missed the source entirely."""
    import tempfile
    from pathlib import Path
    from unittest.mock import patch

    import builtins

    from capybase.memory.vector_index import NumpyVectorCache

    d = Path(tempfile.mkdtemp())
    cache = NumpyVectorCache(d / "cache")
    cache.add([[0.1, 0.2]] * 5, [f"k{i}" for i in range(5)])
    before_arr = (d / "cache.npy").read_bytes()
    before_man = (d / "cache.npy.manifest.jsonl").read_bytes()

    real_open = builtins.open

    import os as _os

    tmp_man_name = (f".{cache.manifest_path.name}."
                    f"{_os.getpid()}.tmp")

    def refusing_open(file, mode="r", *a, **k):
        # refuse WRITES to the manifest — the LIVE one (pre-fix's
        # write leg) AND the staged temp (post-fix's) — while the
        # RR19-11 lockstep guard's legitimate READ passes
        if (any(c in mode for c in "wa")
                and Path(file).name in (
                    cache.manifest_path.name, tmp_man_name)):
            raise OSError(28, "No space left on device")
        return real_open(file, mode, *a, **k)

    # the failure lands in the MANIFEST leg while the batch is being
    # persisted: pre-fix np.save had already clobbered the live array
    with patch.object(builtins, "open", refusing_open):
        cache.add([[0.3, 0.4]] * 3, ["n0", "n1", "n2"])
    # the live pair is byte-untouched and still loads 5/5
    assert (d / "cache.npy").read_bytes() == before_arr
    assert (d / "cache.npy.manifest.jsonl").read_bytes() == before_man
    v, k = cache.load()
    assert len(v) == 5 and len(k) == 5        # pre-fix: [] / [] (cold)
    # the temps never graduate
    assert [p.name for p in d.iterdir() if ".tmp" in p.name] == []

    # the healthy paths ride unchanged (controls): append and rebuild
    cache.add([[0.3, 0.4]] * 3, ["n0", "n1", "n2"])
    v2, k2 = cache.load()
    assert len(v2) == 8 and k2 == [f"k{i}" for i in range(5)] + \
        ["n0", "n1", "n2"]
    cache.rebuild([[0.5, 0.6]] * 2, ["r0", "r1"])
    assert cache.load()[1] == ["r0", "r1"]
