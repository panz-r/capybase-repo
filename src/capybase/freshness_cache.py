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


class FreshnessCache:
    """A keyed cache with hit/miss/eviction counters — the
    work-avoided proof is a counter, not a claim."""

    def __init__(self, name: str):
        self.name = name
        self._store: dict = {}
        self.hits = 0
        self.misses = 0

    def get(self, key: str):
        if key in self._store:
            self.hits += 1
            return self._store[key]
        self.misses += 1
        return None

    def put(self, key: str, value) -> None:
        self._store[key] = value

    def stats(self) -> dict:
        return {"name": self.name, "hits": self.hits,
                "misses": self.misses,
                "entries": len(self._store)}
