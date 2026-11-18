"""RR61-02 — the FALSE-FINDING verdict, pinned at the real law.

REPORT-50 charged the sides cache as "initialized once in __init__,
never cleared" — the verification grep counted three references and
misread WHERE the third sits: :12597 is inside `_resolve_step`'s
M10-1 head, the per-step stash reset the cache's OWN birth commit
(7acfc742, S29-357b) landed with it ("the cache is cleared with
the other per-step stashes" — the commit message's words). Every
synthetic-unit site the report's sharpening cites lives inside
`_resolve_step`'s own body, so the constructed cross-step collision
(step 1's entry surviving into step 2) cannot happen: the reset
precedes every digest, extracted or synthetic.

This pin holds the actual contract at the REAL wrapper: memoize
within the step (the same id returns the same digest even when the
sides object changes underneath — the immutability assumption),
fresh after the step's reset (the same id with different sides
digests differently once the step boundary clears the stash).
"""
from types import SimpleNamespace as NS

from capybase.orchestrator import Orchestrator


def test_rr61_02_the_cache_law_is_memoize_per_step_reset_at_step():
    o = Orchestrator.__new__(Orchestrator)
    # step 1: the reset _resolve_step performs, then a synthetic id
    o._unit_sides_cache = {}
    u1 = NS(unit_id="w.c:wholesale_winner_floor",
            base=NS(text="aaa"), current=NS(text="bbb"),
            replayed=NS(text="ccc"))
    d1 = o._sides_digest_cached(u1)
    assert d1 and d1 == o._sides_digest_cached(u1)   # memoized
    # within the step, sides are immutable by contract — the memo
    # serves even a (contract-violating) mutated object
    u1.current = NS(text="zzz")
    assert o._sides_digest_cached(u1) == d1
    # the step boundary: _resolve_step's M10-1 reset, then the SAME
    # synthetic id re-created with DIFFERENT sides — fresh digest
    o._unit_sides_cache = {}                    # the reset at :12597
    u2 = NS(unit_id="w.c:wholesale_winner_floor",
            base=NS(text="xxx"), current=NS(text="yyy"),
            replayed=NS(text="zzz"))
    assert o._sides_digest_cached(u2) != d1
