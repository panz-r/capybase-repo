"""M10-8 (S29-355's registration): CACHE REPEATED EXPENSIVE
FACTS, keyed by their real freshness fingerprints.

v1's honest scope: the registration names "the analyses
currently recomputed during rerouting" — M10-6's re-ask path
recomputes the per-unit obligation/evidence digests on every
attempt. The cache is a freshness-keyed store with OBSERVABLE
hit/miss counters (the work-avoided proof the registration
demands: a counter, not a claim). The bigger analyses
(correspondence, evolution, validator baselines) do not
repeat within a session today — they gain caches when
re-routing makes them repeat, each with its own freshness
key; the module is the shared substrate.

THE LAW: the key IS the freshness fingerprint (content-
derived — the S29-315x doctrine); a key change is a
recompute, a key hit is avoided work, and the counters are
the audit.
"""

from __future__ import annotations

from collections import OrderedDict

#: RR17-34: the ceiling that makes the docstring's eviction counter
#: real. Session-scale flows (the per-unit obligation digests, the
#: only wired consumer) sit far below it — the bound is a safety
#: net against unbounded growth in long-running multi-commit
#: sessions, not a behavioral change for realistic flows.
DEFAULT_MAX_ENTRIES = 4096


class FreshnessCache:
    """A keyed cache with hit/miss/eviction counters — the
    work-avoided proof is a counter, not a claim.

    Bounded LRU (RR17-34): the store is an OrderedDict, a get/put
    moves the key to the hot end, and a put past ``max_entries``
    evicts the coldest — the eviction count is part of the audit
    (``stats()``), never a silent drop."""

    def __init__(self, name: str, max_entries: int = DEFAULT_MAX_ENTRIES):
        self.name = name
        self.max_entries = max_entries
        self._store: OrderedDict = OrderedDict()
        self.hits = 0
        self.misses = 0
        self.evictions = 0

    def get(self, key: str, default=None):
        """The cached value, or ``default`` (None) on a miss.

        RR22-45: a cached None (a valid negative fact) and a miss
        both returned None — the caller re-ran the avoided work and
        the audit counted a hit for it. Callers holding negative
        facts pass their own sentinel (``get(k, _MISSING)``) or use
        ``in``; the historical ``get(key) -> None``-on-miss behavior
        is unchanged for the string-valued production caller."""
        if key in self._store:
            self._store.move_to_end(key)
            self.hits += 1
            return self._store[key]
        self.misses += 1
        return default

    def __contains__(self, key: str) -> bool:
        """Membership without touching the audit counters (RR22-45)."""
        return key in self._store

    def put(self, key: str, value) -> None:
        if key in self._store:
            self._store.move_to_end(key)
        self._store[key] = value
        if len(self._store) > self.max_entries:
            self._store.popitem(last=False)
            self.evictions += 1

    def stats(self) -> dict:
        return {"name": self.name, "hits": self.hits,
                "misses": self.misses,
                "evictions": self.evictions,
                "entries": len(self._store)}
