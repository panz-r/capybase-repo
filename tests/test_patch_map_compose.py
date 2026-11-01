"""P15 (the M3 arc): the micro-three-way composer — synthetic
micro-three-way tests, independent of Git.

The composer implements ONLY the two provable rules: disjoint-footprint
commutation (COMPOSED) and equivalence (SATISFIED). Genuine overlap and
same-boundary concurrent insertions stay RESIDUAL — the bridge (P16)
and its ordering machinery own those, never this module.
"""

from __future__ import annotations

import random

from capybase.patch_map.compose import (
    ComposeReason,
    ComposeVerdict,
    compose_triple,
)
from capybase.patch_map.residual import MappedConflict


def _mc(p, t, r) -> MappedConflict:
    return MappedConflict(
        change_id="t:0", path="t", operation="replace",
        reason="target_diverged",
        base=tuple(p), current=tuple(t), replayed=tuple(r),
        source_span=(1, 1), target_span=(1, 1))


def _compose(p, t, r):
    return compose_triple(_mc(p, t, r))


# ---------------------------------------------------------------------------
# The draft's disjoint bucket: before/after, adjacent, separated,
# multiple edits, insertion + replacement, deletion + replacement.
# ---------------------------------------------------------------------------


def test_draft_example_adjacent_lines_compose():
    out = _compose(["a();", "b();"],
                   ["a_changed();", "b();"],
                   ["a();", "b_changed();"])
    assert out.verdict is ComposeVerdict.COMPOSED
    assert out.lines == ("a_changed();", "b_changed();")


def test_separated_edits_compose():
    out = _compose(["l0", "l1", "l2", "l3", "l4"],
                   ["U0", "l1", "l2", "l3", "l4"],
                   ["l0", "l1", "l2", "l3", "R4"])
    assert out.verdict is ComposeVerdict.COMPOSED
    assert out.lines == ("U0", "l1", "l2", "l3", "R4")


def test_multiple_edits_both_sides_compose():
    p = [f"l{i}" for i in range(8)]
    t = ["U0", "l1", "U2", "l3", "l4", "l5", "l6", "l7"]
    r = ["l0", "l1", "l2", "l3", "R4", "l5", "R6", "l7"]
    out = _compose(p, t, r)
    assert out.verdict is ComposeVerdict.COMPOSED
    assert out.lines == ("U0", "l1", "U2", "l3", "R4", "l5", "R6", "l7")


def test_insertion_plus_replacement_compose():
    p = ["l0", "l1", "l2", "l3"]
    t = ["l0", "NEW1", "l2", "l3"]                  # replace line 1
    r = ["l0", "l1", "INS", "l2", "l3"]              # insert after line 1
    out = _compose(p, t, r)
    assert out.verdict is ComposeVerdict.COMPOSED
    assert out.lines == ("l0", "NEW1", "INS", "l2", "l3")


def test_deletion_plus_independent_replacement_compose():
    p = ["l0", "l1", "l2", "l3", "l4", "l5"]
    t = ["l0", "l2", "l3", "l4", "l5"]               # upstream deletes l1
    r = ["l0", "l1", "l2", "l3", "l4", "R5"]         # replay replaces l5
    out = _compose(p, t, r)
    assert out.verdict is ComposeVerdict.COMPOSED
    assert out.lines == ("l0", "l2", "l3", "l4", "R5")


def test_noop_side_reproduces_the_other_side():
    p = ["l0", "l1", "l2"]
    t = ["l0", "NEW1", "l2"]
    out = _compose(p, t, p)                          # replay changed nothing
    assert out.verdict is ComposeVerdict.COMPOSED
    assert out.lines == tuple(t)


def test_delete_immediately_before_insertion_composes():
    """The draft's nested-boundary case (the third shape of the test
    arc): upstream DELETES the line the replay's insertion anchors
    AFTER — the deletion sits immediately before the inserted line.
    The shape is alignment-unambiguous (a6/a7 anchor the deletion), so
    the upstream footprint is a clean deletion [a5..a5] and the
    replay's empty footprint at boundary 2 does not collide
    (ua < va <= ub is false at va == ua): both intents compose."""
    out = _compose(["a1", "a4", "a5", "a6", "a7"],
                   ["a1", "a4", "a6", "a7"],                # upstream: -a5
                   ["a1", "a4", "X", "a5", "a6", "a7"])     # replay: +X after a4
    assert out.verdict is ComposeVerdict.COMPOSED
    assert out.lines == ("a1", "a4", "X", "a6", "a7")


def test_delete_immediately_after_insertion_point_composes():
    """The boundary case's MIRROR (the other predicate corner): upstream
    deletes the line the replay's insertion anchors BEFORE — the
    deletion sits immediately AFTER the insertion point. The insertion's
    left neighbor is the deleted line, so X must anchor to the
    SURVIVING successor (the order-bearing coordinate trap): X lands
    before a5, not lost at the deletion seam."""
    out = _compose(["a1", "a4", "a5", "a6", "a7"],
                   ["a1", "a5", "a6", "a7"],                # upstream: -a4
                   ["a1", "a4", "X", "a5", "a6", "a7"])     # replay: +X after a4
    assert out.verdict is ComposeVerdict.COMPOSED
    assert out.lines == ("a1", "X", "a5", "a6", "a7")


def test_insertion_adjacent_to_replaced_block_composes():
    # insertion at the boundary immediately AFTER a replaced block —
    # footprint closure does not collide (before/after are disjoint)
    p = ["l0", "l1", "l2"]
    t = ["l0", "NEW1", "l2"]                         # block [1..1]
    r = ["l0", "l1", "INS", "l2"]                    # boundary 2
    out = _compose(p, t, r)
    assert out.verdict is ComposeVerdict.COMPOSED
    assert out.lines == ("l0", "NEW1", "INS", "l2")


# ---------------------------------------------------------------------------
# The refusals.
# ---------------------------------------------------------------------------


def test_genuine_overlap_stays_residual():
    out = _compose(["x = 1"], ["x = 2"], ["x = 3"])
    assert out.verdict is ComposeVerdict.RESIDUAL
    assert out.reason is ComposeReason.OVERLAP


def test_equivalent_transformations_satisfied():
    out = _compose(["x = 1", "tail"], ["x = 2", "tail"],
                   ["x = 2", "tail"])
    assert out.verdict is ComposeVerdict.SATISFIED
    assert out.reason is ComposeReason.EQUIVALENT


def test_concurrent_insertion_stays_residual():
    out = _compose(["A", "B"],
                   ["A", "up();", "B"],
                   ["A", "rp();", "B"])
    assert out.verdict is ComposeVerdict.RESIDUAL
    assert out.reason is ComposeReason.CONCURRENT_INSERTION


def test_divergent_budget_is_residual():
    p = [f"p{i}" for i in range(4100)]
    t = [f"t{i}" for i in range(4100)]
    r = [f"r{i}" for i in range(4100)]
    out = _compose(p, t, r)
    assert out.verdict is ComposeVerdict.RESIDUAL
    assert out.reason is ComposeReason.BUDGET


# ---------------------------------------------------------------------------
# The properties: order-independence for provably disjoint edits
# (construction-based ground truth — the expectation never touches the
# composer), and never-composed overlap.
# ---------------------------------------------------------------------------


def test_property_disjoint_edits_compose_to_both_applied():
    rng = random.Random(20261006)
    for _ in range(300):
        n = rng.randrange(3, 14)
        # unique labels: the correspondence is FORCED (a line survives
        # iff its label survives), so index-disjoint edits yield disjoint
        # LCS footprints. Duplicate labels are pinned separately below —
        # there the LCS may derive a different equivalent script whose
        # footprints collide, and the composer rightly refuses.
        p = [f"l{i}" for i in range(n)]
        # choose disjoint upstream/replay footprints BY CONSTRUCTION
        idx = list(range(n))
        rng.shuffle(idx)
        k = rng.randrange(0, n + 1)
        up_set, rp_set = set(idx[:k]), set(idx[k:])
        expected = list(p)
        t, r = list(p), list(p)
        for i in sorted(up_set):
            rep = f"U{i}"
            t[i] = rep
            expected[i] = rep                        # both applied
        for i in sorted(rp_set):
            rep = f"R{i}"
            r[i] = rep
            expected[i] = rep
        if tuple(t) == tuple(r):
            continue  # degenerate: identical scripts — equivalence path
        out = _compose(p, t, r)
        assert out.verdict is ComposeVerdict.COMPOSED, (p, t, r)
        assert out.lines == tuple(expected), (p, t, r, out.lines)


def test_duplicate_context_makes_disjoint_intent_refuse():
    """The honest limitation: with duplicate context lines the LCS may
    derive a different (equivalent) script — here upstream's l3 edit
    rides an insertion-shaped block — and two derived footprints can
    collide even though the edit INTENT was index-disjoint. The
    composer never composes a script the LCS did not derive: refusing
    is correct; the bridge's resolver owns the case."""
    p = ["l0", "dup", "l2", "dup", "dup", "dup", "l6"]
    t = ["U0", "dup", "U2", "U3", "dup", "U5", "l6"]
    r = ["l0", "R1", "l2", "dup", "R4", "dup", "l6"]
    out = _compose(p, t, r)
    assert out.verdict is ComposeVerdict.RESIDUAL


def test_property_overlapping_edits_never_compose():
    rng = random.Random(20261007)
    for _ in range(300):
        n = rng.randrange(2, 10)
        p = [f"l{i}" for i in range(n)]
        i = rng.randrange(n)
        t, r = list(p), list(p)
        t[i] = f"U{i}"
        r[i] = f"R{i}"                                # same line, always
        out = _compose(p, t, r)
        assert out.verdict is ComposeVerdict.RESIDUAL, (p, t, r)
        assert out.lines == ()


def test_rr19_03_block_deletion_plus_head_insertion_composes():
    """RR19-03 DISPOSITIONED REJECTED-AGAINST-PINNED-DESIGN (the
    report's exact shape, frozen): a whole-block deletion on one
    side and an insertion at the deleted block's head boundary on
    the other COMPOSE — ('@cached', 'tail();') — the orphan
    decorator included. This is the deliberate, thrice-pinned law
    ('strictly inside [ua..ub]' — test_delete_immediately_before/
    _after_insertion_composes quote the predicate corners): the
    composer is TEXTUAL (git merges this same shape identically,
    no conflict, orphan included) and cannot know the inserted
    line 'belongs' to the deleted entity; the blueprint's
    ua <= va <= ub+1 would residualize every benign adjacent
    insertion+replacement and break all three existing pins.
    Genuine garbage is the downstream syntax gates' catch."""
    out = _compose(
        ["def old():", "    body", "tail();"],
        ["tail();"],
        ["@cached", "def old():", "    body", "tail();"])
    assert out.verdict is ComposeVerdict.COMPOSED
    assert out.lines == ("@cached", "tail();")


def test_rr22_44_conflict_is_commutative_for_every_encoding():
    """RR22-44 (CALIBRATED: the asymmetric shape is UNREACHABLE — the
    Span convention encodes empty ranges as (start, start-1), the
    RR-N-25 law, and for vb == va-1 the stale-flag fallthrough is
    ALGEBRAICALLY IDENTICAL to the guarded branch (va-1 < ua <=>
    va <= ua), so no reachable verdict changed; the one-token fix
    recomputes emptiness post-swap, killing the stale-variable bug
    and restoring commutativity for ANY encoding)."""
    from capybase.patch_map.compose import _conflict
    # the report's asymmetric shape (fails pre-fix: False vs True)
    assert _conflict((1, -1), (0, 2)) is True
    assert _conflict((0, 2), (1, -1)) is True
    # reachable encodings: byte-identical verdicts, both orders
    for u, v, want in [
            ((1, 0), (0, 2), True),      # insertion inside block
            ((3, 2), (2, 5), True),
            ((1, 0), (2, 5), False),     # insertion past block
            ((0, 2), (2, 5), True),      # blocks sharing a line
            ((0, 2), (4, 6), False),     # disjoint blocks
    ]:
        assert _conflict(u, v) is want, (u, v)
        assert _conflict(v, u) is want, (u, v)
    # two insertions: same boundary conflicts, different boundaries do not
    assert _conflict((1, 0), (1, 0)) is True
    assert _conflict((1, 0), (2, 1)) is False
