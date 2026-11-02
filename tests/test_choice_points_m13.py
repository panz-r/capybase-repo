"""M13-9 (S30-60): RETAIN VALID SERIES CHOICE POINTS — the
registration's laws pinned: retention ONLY from the comparator's
tie set (>= 2 candidates at the same acceptance level; the
rejected list never reaches the store — structurally); a single
realization retains nothing; the IDENTITY LAW (the same tree under
a different parent is a DIFFERENT validated point; an identity is
recorded once); git-clean commits are IMPLICIT points only,
reopenable explicitly with the acceptance floor that any generated
alternative must MEET OR EXCEED; and the COMPLETION FIXTURE — an
unused earlier candidate recoverable after several later commits,
while weaker-current-correctness candidates are never retained."""

from __future__ import annotations

from capybase.choice_points import (
    EXPLICIT,
    IMPLICIT,
    ChoicePointStore,
    SeriesChoicePoint,
)
from capybase.comparator import ResolutionCandidate as RC, \
    rank_candidates


def _ranking(preserve_a, preserve_b, weak=False):
    """A two-valid-one-weak ranking: a (keeper), b (alternative),
    and a weaker-current-correctness candidate that must never be
    retained."""
    cands = [
        RC("a", current_verdict="VALID",
           downstream_preserved=preserve_a),
        RC("b", current_verdict="VALID",
           downstream_preserved=preserve_b),
    ]
    if weak:
        cands.append(RC("weak", current_verdict="REJECTED",
                        downstream_preserved=99,
                        next_replay_clean=True))
    return rank_candidates(cands)


def test_retention_from_a_real_ranking():
    store = ChoicePointStore()
    r = _ranking(3, 1, weak=True)
    p = store.retain_from_ranking(
        "C1", "parent-oid", r,
        tree_oids={"a": "tree-a", "b": "tree-b"},
        acceptance_floor=0.92,
        validation_fingerprint="vf", plan_fingerprint="pf")
    assert p is not None
    assert p.accepted_identity == "a" and p.accepted_tree_oid == "tree-a"
    assert p.acceptance_tier == "VALID" and p.acceptance_floor == 0.92
    assert [x.candidate_identity for x in p.alternatives] == ["b"]
    assert p.alternatives[0].rung_values["downstream_preserved"] == 1
    # the weak candidate NEVER reached the store — structurally
    ids = [p.accepted_identity] + [x.candidate_identity
                                   for x in p.alternatives]
    assert "weak" not in ids


def test_a_single_realization_retains_nothing():
    store = ChoicePointStore()
    r = rank_candidates([
        RC("solo", current_verdict="VALID",
           downstream_preserved=2)])
    assert store.retain_from_ranking(
        "C1", "parent", r, tree_oids={"solo": "tree-s"}) is None
    assert store.points() == ()


def test_the_identity_law():
    """The SAME tree under a DIFFERENT parent is a DIFFERENT
    validated choice point; and an identity is recorded once."""
    store = ChoicePointStore()
    r1 = _ranking(3, 1)
    r2 = _ranking(3, 1)
    p1 = store.retain_from_ranking(
        "C1", "parent-1", r1, tree_oids={"a": "tree-a", "b": "tree-b"})
    p2 = store.retain_from_ranking(
        "C1", "parent-2", r2, tree_oids={"a": "tree-a", "b": "tree-b"})
    assert p1.key() != p2.key()          # same tree, different parent
    assert p1.accepted_tree_oid == p2.accepted_tree_oid
    assert store.get(p1.key()) is p1 and store.get(p2.key()) is p2
    # re-recording the same identity refuses
    try:
        store.retain_from_ranking(
            "C1", "parent-1", _ranking(3, 1),
            tree_oids={"a": "tree-a", "b": "tree-b"})
    except ValueError:
        pass
    else:
        raise AssertionError("duplicate identity accepted")


def test_implicit_points_and_the_reopen_floor():
    """Git-clean commits are IMPLICIT, alternatives are never
    invented for them; reopening goes explicit and the acceptance
    floor gates generated alternatives: meet-or-exceed passes,
    below refuses."""
    store = ChoicePointStore()
    p = store.expand_implicit(
        "C2", "parent-2", "tree-clean", acceptance_tier="VALID",
        acceptance_floor=0.88)
    assert p.kind == IMPLICIT and p.alternatives == []
    reopened = store.reopen_implicit(p)
    assert reopened.kind == EXPLICIT
    assert store.get(p.key()) is reopened
    # the floor law
    assert store.alternative_meets_floor(reopened, 0.88) is True
    assert store.alternative_meets_floor(reopened, 0.90) is True
    assert store.alternative_meets_floor(reopened, 0.87) is False
    # a point with no floor recorded: the law is vacuous
    bare = store.expand_implicit(
        "C3", "p", "t", acceptance_tier="VALID", acceptance_floor=None)
    assert store.alternative_meets_floor(bare, -1.0) is True
    # an explicit point cannot be reopened again
    try:
        store.reopen_implicit(reopened)
    except ValueError:
        pass
    else:
        raise AssertionError("an explicit point was reopened")


def test_the_completion_fixture_recovery_after_later_commits():
    """THE REGISTRATION'S COMPLETE-WHEN: a multi-commit series —
    three positions each with a retained choice point (and a weak
    candidate that must never be retained anywhere) — the FIRST
    position's unused alternative remains recoverable after the
    later commits' points are recorded."""
    store = ChoicePointStore()
    for pos, (item, parent) in enumerate(
            [("C1", "p0"), ("C2", "p1"), ("C3", "p2")]):
        r = _ranking(3 - pos, 1, weak=True)
        p = store.retain_from_ranking(
            item, parent, r,
            tree_oids={"a": f"tree-a-{pos}", "b": f"tree-b-{pos}"})
        assert p is not None
    assert len(store.points()) == 3
    # the EARLIEST alternative is still recoverable after the later
    # commits
    first = store.get(("C1", "p0", "tree-a-0"))
    assert first is not None
    assert [x.candidate_identity for x in first.alternatives] == ["b"]
    assert first.alternatives[0].candidate_tree_oid == "tree-b-0"
    # and no weak candidate was retained at ANY position
    for p in store.points():
        ids = ([p.accepted_identity]
               + [x.candidate_identity for x in p.alternatives])
        assert "weak" not in ids, p.key()


def test_a_missing_tree_oid_for_a_tie_candidate_refuses():
    store = ChoicePointStore()
    r = _ranking(3, 1)
    try:
        store.retain_from_ranking(
            "C1", "p", r, tree_oids={"a": "tree-a"})   # b missing
    except ValueError:
        pass
    else:
        raise AssertionError("incomplete tree mapping accepted")


def test_an_unknown_floor_cannot_claim_to_meet():
    """The None-input trap: an alternative with an UNKNOWN floor
    reads fail-closed False — never a TypeError crash, never a
    pass-by-accident."""
    store = ChoicePointStore()
    p = store.expand_implicit(
        "C2", "p", "t", acceptance_tier="VALID",
        acceptance_floor=0.88)
    assert store.alternative_meets_floor(p, None) is False
    assert store.alternative_meets_floor(p, 0.88) is True


def test_generated_alternatives_attach_under_the_floor():
    """The flow reopen_implicit exists for: attach the generated
    alternatives, each floor-gated — meet-or-exceed attaches; below
    or unknown refuses WITH the reason (never silent); and
    attaching to an unreopened (implicit) point refuses outright."""
    from capybase.choice_points import SeriesAlternative
    store = ChoicePointStore()
    p = store.expand_implicit(
        "C4", "p4", "tree-clean-4", acceptance_tier="VALID",
        acceptance_floor=0.88)
    good = SeriesAlternative("gen-keep", "tree-gen-keep",
                             acceptance_tier="VALID")
    equal = SeriesAlternative("gen-equal", "tree-gen-equal",
                              acceptance_tier="VALID")
    bad = SeriesAlternative("gen-bad", "tree-gen-bad",
                            acceptance_tier="VALID")
    unknown = SeriesAlternative("gen-unknown", "tree-gen-unknown",
                                acceptance_tier="VALID")
    # implicit points take no attachments
    try:
        store.attach_alternatives(p, [(good, 0.95)])
    except ValueError:
        pass
    else:
        raise AssertionError("an implicit point took an attachment")
    reopened = store.reopen_implicit(p)
    attached, refused = store.attach_alternatives(reopened, [
        (good, 0.95), (equal, 0.88), (bad, 0.5), (unknown, None)])
    assert [a.candidate_identity for a in attached] == [
        "gen-keep", "gen-equal"]
    assert [a.candidate_identity for a, _ in refused] == [
        "gen-bad", "gen-unknown"]
    assert any("below" in r for _, r in refused)
    assert any("unknown floor" in r for _, r in refused)
    assert [a.candidate_identity
            for a in store.get(p.key()).alternatives] == [
        "gen-keep", "gen-equal"]


def test_alternative_tiers_are_recorded():
    """A mixed-verdict tie set (admitted={PASS, WORKING} — the
    caller-owned equivalence classes): the point keeps the
    accepted's tier AND each alternative's own token — the record
    is complete, never silently monochrome."""
    store = ChoicePointStore()
    r = rank_candidates(
        [RC("pw", current_verdict="PASS",
            downstream_preserved=3),
         RC("wk", current_verdict="WORKING",
            downstream_preserved=1),
         RC("nr", current_verdict="NEAR_MATCH",
            downstream_preserved=9)],
        admitted={"PASS", "WORKING"})
    p = store.retain_from_ranking(
        "C5", "p5", r, tree_oids={"pw": "t-pw", "wk": "t-wk"})
    assert p.acceptance_tier == "PASS"
    assert p.alternatives[0].acceptance_tier == "WORKING"


def test_rr17_25_the_vacuous_floor_admits_an_unknown_alternative():
    """RR17-25 (fails pre-fix): attach_alternatives's inline
    unknown-floor refusal fired even on a point with NO floor
    recorded — the exact case alternative_meets_floor's own
    precedence declares vacuous (point floor None returns True
    before the alternative's None is ever consulted). An unranked
    candidate on an unfloored point now attaches; against a
    RECORDED floor the unknown still refuses (the fail-closed law,
    pinned above)."""
    store = ChoicePointStore()
    bare = store.expand_implicit(
        "C9", "p", "t", acceptance_tier="D0", acceptance_floor=None)
    reopened = store.reopen_implicit(bare)
    attached, refused = store.attach_alternatives(
        reopened, [("cand", None)])
    assert attached == ["cand"] and refused == []   # pre-fix: refused
    assert store.get(bare.key()).alternatives == ["cand"]


def test_rr21_12_duplicate_tree_oids_refuse_attachment():
    """RR21-12 (fails pre-fix): attach_alternatives had no tree-OID
    dedup — an alternative realizing the ACCEPTED tree (different
    prompt, identical merge output) attached anyway, and in-batch
    duplicates both attached (probe pre-fix: all four attached) —
    speculative exploration then re-ran the identical build and
    test per duplicate, wasting evaluation budget on guaranteed
    no-ops. The accepted tree and every attached OID now refuse
    duplicates with an explicit reason; oid-less alternatives (the
    RR17-25 plain-string fixtures) attach as before."""
    from capybase.choice_points import ChoicePointStore, SeriesAlternative
    store = ChoicePointStore()
    p = store.expand_implicit(
        "CD", "p", "tree-accepted", acceptance_tier="VALID",
        acceptance_floor=0.8)
    reopened = store.reopen_implicit(p)
    same = SeriesAlternative("gen-same", "tree-accepted",
                             acceptance_tier="VALID")
    dup_a = SeriesAlternative("gen-a", "tree-dup",
                              acceptance_tier="VALID")
    dup_b = SeriesAlternative("gen-b", "tree-dup",
                              acceptance_tier="VALID")
    fresh = SeriesAlternative("gen-fresh", "tree-fresh",
                              acceptance_tier="VALID")
    attached, refused = store.attach_alternatives(reopened, [
        (same, 0.95), (dup_a, 0.95), (dup_b, 0.95), (fresh, 0.95)])
    assert [a.candidate_identity for a in attached] == \
        ["gen-a", "gen-fresh"]
    assert [a.candidate_identity for a, _ in refused] == \
        ["gen-same", "gen-b"]
    assert all("duplicate candidate tree OID" in r for _, r in refused)
    # the store's point carries exactly the attached pair
    assert [a.candidate_identity
            for a in store.get(p.key()).alternatives] == \
        ["gen-a", "gen-fresh"]
    # oid-less alternatives (RR17-25's plain strings) still attach
    store2 = ChoicePointStore()
    p2 = store2.expand_implicit("CE", "p2", "t", acceptance_tier="D0",
                                acceptance_floor=None)
    reopened2 = store2.reopen_implicit(p2)
    attached2, refused2 = store2.attach_alternatives(
        reopened2, [("cand", None), ("cand2", None)])
    assert attached2 == ["cand", "cand2"] and refused2 == []


def test_rr23_12_dedup_survives_the_batch_boundary():
    """RR23-12 (fails pre-fix): the RR21-12 tree-OID dedup seeded
    its existing-set from the ACCEPTED tree only — a SECOND
    generation rung on the same reopened point re-entered with an
    empty alternative memory, admitting a tree already attached by
    rung 1 (probe pre-fix: point.alternatives == ['tree_x',
    'tree_x'] with zero refusals). The seed must read the point's
    already-attached alternatives: "already attached" is per-point
    state, not per-batch."""
    from capybase.choice_points import SeriesAlternative
    store = ChoicePointStore()
    p = store.expand_implicit("CF", "p", "tree-accepted",
                              acceptance_tier="VALID",
                              acceptance_floor=None)
    reopened = store.reopen_implicit(p)
    # rung 1 attaches tree_x
    a1, f1 = store.attach_alternatives(reopened, [
        (SeriesAlternative("gen-1", "tree_x",
                           acceptance_tier="VALID"), 0.9)])
    assert [a.candidate_identity for a in a1] == ["gen-1"] \
        and f1 == []
    # rung 2 re-synthesizes the SAME tree under a new identity —
    # refused as the redundant permutation it is (pre-fix: attached,
    # the identical build/test booked twice)
    a2, f2 = store.attach_alternatives(reopened, [
        (SeriesAlternative("gen-2", "tree_x",
                           acceptance_tier="VALID"), 0.9)])
    assert a2 == []
    assert [a.candidate_identity for a, _ in f2] == ["gen-2"]
    assert "duplicate candidate tree OID" in f2[0][1]
    # a genuinely fresh tree in rung 2 still attaches (the seed is a
    # dedup guard, not a closure of the point)
    a3, f3 = store.attach_alternatives(reopened, [
        (SeriesAlternative("gen-3", "tree_new",
                           acceptance_tier="VALID"), 0.9)])
    assert [a.candidate_identity for a in a3] == ["gen-3"] \
        and f3 == []
    assert [a.candidate_identity
            for a in store.get(p.key()).alternatives] == \
        ["gen-1", "gen-3"]
    # oid-less alternatives (plain strings) across batches: still
    # beyond tree-dedup, attaching as before — the seed's None
    # filter keeps the RR17-25 law untouched
    a4, f4 = store.attach_alternatives(reopened, [("cand", None)])
    assert a4 == ["cand"] and f4 == []
