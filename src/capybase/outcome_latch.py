"""RF-702 (REPORT-22 §4): the no-repeat law with arm-on-outcome
semantics, stated once.

Every mechanism that must not repeat itself used to carry an inline
``set`` whose add-ordering versus its fallible steps had to be
re-audited per seat — and four audits found the same disease at a
new seat each time (RR34-02: a non-attempt consumed the one-shot
mechanism forever; RR34-16: a wire error left the consult latched,
blocking the still-due ask with a bare None journaled nowhere;
RR32-28/RR31-28/35 the same class underneath). The latch makes the
law the only expressible shape:

* an OUTCOME consumes (a completed attempt, an answered consult);
* an ERROR is not an answer — ``release`` un-consumes;
* a NON-ATTEMPT (a decline before the fallible step) never consumes.

Two idioms, one law:

* ``due(key)`` / ``consume(key)`` — arm AFTER the outcome (the
  mechanism seats: check the door, run the fallible work, consume
  only on success — RR34-02's form);
* ``register(key) -> bool`` — check-and-arm at the door, paired
  with ``release(key)`` on EVERY error arm (the consult seats: the
  ask is fallible, the except arm must give the key back —
  RR34-16's form).
"""

from __future__ import annotations

from typing import Iterable


class OutcomeLatch:
    """The no-repeat guard. Construct with an optional ``initial``
    of already-consumed keys (COPIED, never aliased — RR26-03's
    law: a caller's iterable is the caller's)."""

    __slots__ = ("_consumed",)

    def __init__(self, initial: "Iterable[str] | None" = None):
        self._consumed = (set(initial) if initial is not None
                          else set())

    def due(self, key: str) -> bool:
        """True when the key is still due (no outcome consumed it)."""
        return key not in self._consumed

    def consume(self, key: str) -> None:
        """An OUTCOME happened — the key is no longer due."""
        self._consumed.add(key)

    def register(self, key: str) -> bool:
        """Check-and-arm at the door: True when the key was due
        (and is now armed), False when an outcome already consumed
        it. Pair with release(key) on every error arm — an error is
        not an answer."""
        if key in self._consumed:
            return False
        self._consumed.add(key)
        return True

    def release(self, key: str) -> None:
        """The attempt errored — the key is due again."""
        self._consumed.discard(key)

    def __contains__(self, key: str) -> bool:
        return key in self._consumed
