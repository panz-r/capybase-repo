"""RR61-04 — the series-lineage store's headline contract WIRED:
"VERIFICATION BEFORE AUTHORITATIVE USE ... matching spans PROMOTE it
(a fresh copy carrying the new last_verified_tree — persisting the
promotion is the caller's append)" was the module docstring's own
promise, and none of it executed in production: the live consult
re-derived span-fit + the digest belt INLINE (sound for the
region-only entries the live writer produces, but a second
implementation that already diverged — no entity leg, no
promotion), and last_verified_tree was write-never-read.

The wiring (per the report's blueprint): the consult's stale-check
gains the module judge's ENTITY LEG (armed for entity-bearing
entries — a no-op for the region-only live shape by design), and a
verified HIT appends the promotion copy (the docstring's "the
caller's append" becomes real; latest_lineages dedups superseded
states on every later read).

Pins run the REAL consult on a REAL store: (1) the promotion — an
entry consulted against a NEW tree with unchanged content lands a
fresh store line carrying last_verified_tree=<the new tree>
(parent-RED: the field never changed); (2) the divergence — an
entity-bearing entry whose span content still matches its digest
but whose entity no longer appears in the span goes STALE at the
wired judge (parent-RED: the inline check counted it a HIT — the
belt cannot see a renamed entity under a matching digest).
"""
import hashlib
from pathlib import Path
from types import SimpleNamespace as NS

from capybase.orchestrator import Orchestrator
from capybase.series_lineage import (
    EntityRegion, SeriesLineage, SeriesLineageStore)

CUR = "int landed(void) {\n    return 1;\n}\nint extra(void);\n"


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "surrogateescape")
                          ).hexdigest()


def _orch(tmp_path: Path, events: list, tree_oid: str):
    o = Orchestrator.__new__(Orchestrator)
    o.step = 1
    o._shadow_emit = (lambda name, payload, step=None:
                      events.append((name, payload)))
    store_path = tmp_path / "lineage.jsonl"
    o._series_store_path = lambda: store_path
    o.git = NS(_run_ok=lambda args, what="": tree_oid)
    return o, store_path


def _entry(entity: str = "") -> SeriesLineage:
    return SeriesLineage(
        series_id="s",
        original=EntityRegion(entity="", path="w.c", span=(1, 1)),
        current=EntityRegion(entity=entity, path="w.c", span=(1, 3)),
        evidence=(f"planner region sha256:{_digest(
            chr(10).join(CUR.split(chr(10))[0:3]))}\n",))


def _view():
    return {"stopped": "c" * 40, "head": "b" * 40,
            "target_texts": {"w.c": CUR},
            "obligations": [NS(path="w.c", source_span=(1, 1))]}


def test_rr61_04_the_promotion_append_lands(tmp_path):
    """PIN 1 (the report's own): an entry verified at its writing
    tree, consulted against a NEW tree with unchanged content — the
    promotion append fires: the store grows a fresh line carrying
    last_verified_tree=<the new tree's oid> (parent-RED: nothing was
    ever appended; the field never changed after creation)."""
    events: list = []
    o, store_path = _orch(tmp_path, events, tree_oid="t" * 40)
    store = SeriesLineageStore(store_path)
    store.append(_entry())
    assert store.load()[0].last_verified_tree == ""   # written bare
    o._consult_series_lineage(_view())
    used = [p for n, p in events if n == "series_lineage_used"]
    assert used and used[0]["hits"] == 1 and used[0]["stale"] == 0
    loaded = SeriesLineageStore(store_path).load()
    promoted = [e for e in loaded if e.last_verified_tree]
    assert promoted, "the promotion append landed"
    assert promoted[0].last_verified_tree == "t" * 40
    # the original record stands beside it (append-only; the
    # last-wins view dedups to the promoted copy)
    from capybase.series_lineage import latest_lineages
    latest = latest_lineages(SeriesLineageStore(store_path).load())
    assert latest and latest[0].last_verified_tree == "t" * 40


def test_rr61_04_the_entity_leg_goes_stale_where_the_belt_passes(tmp_path):
    """PIN 2 (the divergence made visible): an entity-bearing entry
    whose span content still matches its recorded digest but whose
    entity does not appear in the span — the wired judge stales it
    (parent-RED: the inline belt counted it a HIT; a renamed entity
    under a matching digest is exactly what the belt cannot see)."""
    events: list = []
    o, store_path = _orch(tmp_path, events, tree_oid="t" * 40)
    store = SeriesLineageStore(store_path)
    store.append(_entry(entity="renamed_away"))   # not in CUR's span
    o._consult_series_lineage(_view())
    used = [p for n, p in events if n == "series_lineage_used"]
    assert used and used[0]["stale"] == 1 and used[0]["hits"] == 0
    # and no promotion landed for the staled entry
    loaded = SeriesLineageStore(store_path).load()
    assert not [e for e in loaded if e.last_verified_tree]
