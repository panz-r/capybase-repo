"""M10-8 (S29-355's registration): CACHE REPEATED EXPENSIVE
FACTS, keyed by their real freshness fingerprints.

RR51-09 — STATUS: the module's original consumer (M10-6's re-ask
digest cache) was RETIRED (RR38-71, below); no consumer in
production today. The law and counters are kept for the next one.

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
#: real. Session-scale flows sit far below it — the bound is a safety
#: net against unbounded growth in long-running multi-commit
#: sessions, not a behavioral change for realistic flows.
#: RR38-71 note: the digest cache this module was built for was
#: RETIRED (its key was an object address, not a content
#: fingerprint); the module keeps the law and counters for the next
#: consumer, and currently has none in production.
DEFAULT_MAX_ENTRIES = 4096


class FreshnessCache:
    """A keyed cache with hit/miss/eviction counters — the
    work-avoided proof is a counter, not a claim.

    Bounded LRU (RR17-34): the store is an OrderedDict, a get/put
    moves the key to the hot end, and a put past ``max_entries``
    evicts the coldest — the eviction count is part of the audit
    (``stats()``), never a silent drop."""

    def __init__(self, name: str,
                 max_entries: int = DEFAULT_MAX_ENTRIES):
        # RR26-12: the ceiling validates — a 0/negative capacity
        # admitted every put and evicted it in the same breath
        # (every get a miss, an eviction THRASH loop recomputing
        # every digest); and a bool is an int subclass (True read
        # as a one-entry cache)
        if not isinstance(name, str) or not name.strip():
            raise ValueError(
                f"name must be a non-empty string, got {name!r}")
        if (isinstance(max_entries, bool)
                or not isinstance(max_entries, int)
                or max_entries <= 0):
            raise ValueError(
                "max_entries must be a positive integer, got "
                f"{max_entries!r}")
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
        # RR26-12: a non-string key reads a MISS (an unhashable
        # list crashed the TypeError out of the session), and the
        # empty string is no fingerprint at all
        if not isinstance(key, str) or not key:
            self.misses += 1
            return default
        if key in self._store:
            self._store.move_to_end(key)
            self.hits += 1
            return self._store[key]
        self.misses += 1
        return default

    def __contains__(self, key: str) -> bool:
        """Membership without touching the audit counters (RR22-45)."""
        if not isinstance(key, str) or not key:
            return False
        return key in self._store

    def put(self, key: str, value) -> None:
        # RR26-12: the cache's own law — the key IS the freshness
        # fingerprint; a non-string or empty key is not one, and
        # storing under it would corrupt cross-context lookups
        if not isinstance(key, str) or not key:
            raise ValueError(
                f"key must be a non-empty string, got {key!r}")
        if key in self._store:
            self._store.move_to_end(key)
        self._store[key] = value
        if len(self._store) > self.max_entries:
            self._store.popitem(last=False)
            self.evictions += 1

    def clear(self) -> None:
        """RR26-12: flush every cached entry (a session reset, a
        new commit's world) while PRESERVING the audit counters —
        the history stays honest, only the store empties."""
        self._store.clear()

    def stats(self) -> dict:
        return {"name": self.name, "hits": self.hits,
                "misses": self.misses,
                "evictions": self.evictions,
                "entries": len(self._store)}
