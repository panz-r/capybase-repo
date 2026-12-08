"""M8 / RP2 (S29-313b, M8-B): the ReplayPlan IR — the seven
terminal states, the no-silent-satisfaction invariant, the
OBSOLETE_WITH_PROOF strong-evidence bar, and the whole-plan
verifier.
"""

from __future__ import annotations

from tests.candidate_transformation import CandidateTransformation
from capybase.patch_map.partial import (
    ObligationState,
    PatchObligation,
)
from capybase.replay_plan import (
    ReplayObligationState,
    ReplayOperation,
    ReplayPlan,
    build_replay_plan,
    meets_obsolete_bar,
    verify_replay_plan,
)

# RR57-93 LAW-MOVED: the strong bar demands the marker AND the
# evolution parse on the SAME line (a negated marker-line + a separate
# parse-line used to pass the bar).
STRONG_PROOF = (
    "proven evolution: compute -> compute_fast (attributed edit + 7 "
    "migrated sites); the new form subsumes the effect: "
    "compute_fast(a) covers every call compute(a) served",)
WEAK_PROOF = ("failed to locate the old form anywhere in the "
              "target",)


def _ob(oid, op="MODIFY", path="caller.py", span=(3, 3)):
    return PatchObligation(
        obligation_id=oid, path=path, operation=op,
        source_span=span, target_span=span,
        preimage=("x",), postimage=("x",),
        state=ObligationState.RESOLVED_RESIDUAL,
        replacement=("x",))


def _mixed_build():
    obligations = [_ob("O1"), _ob("O2"), _ob("O3"), _ob("O4"),
                   _ob("O5"), _ob("O6"), _ob("O7")]
    return build_replay_plan(
        obligations,
        source_commit="c0ffee", target_tree="tree987",
        satisfied_oids=["O1"],
        resolved_oids=["O2"],
        transport_ops={
            "O3": {"file": "caller.py", "span": (3, 3),
                   "content": ("direct",)},
            # RR-N-21: the content carries the candidate's old symbol —
            # TRANSFORMED now requires the rewrite to APPLY (the old
            # unconditional marking shipped the stale content verbatim)
            "O4": {"file": "caller.py", "span": (8, 8),
                   "content": ("result = compute(x)",)}},
        transformations={
            "O4": CandidateTransformation(
                obligation_id="O4", old_symbol="compute",
                new_symbol="compute_fast",
                evidence=("attributed edit renames 'compute' -> "
                          "'compute_fast'",))},
        obsolete_proofs={"O5": STRONG_PROOF}), obligations


def test_the_mixed_plan_accounts_every_obligation():
    plan, obligations = _mixed_build()
    assert plan is not None
    assert plan.obligation_states == {
        "O1": ReplayObligationState.ALREADY_SATISFIED,
        "O2": ReplayObligationState.RESOLVED,
        "O3": ReplayObligationState.DIRECT_TRANSPORT,
        "O4": ReplayObligationState.TRANSFORMED,
        "O5": ReplayObligationState.OBSOLETE_WITH_PROOF,
        "O6": ReplayObligationState.RESIDUAL,
        "O7": ReplayObligationState.RESIDUAL,
    }
    assert plan.obsolete_proofs["O5"] == STRONG_PROOF
    via = {op.obligation_id: op.via for op in plan.operations}
    assert via["O3"] == "direct"
    assert via["O4"] == "transform:compute->compute_fast"
    reasons = {r.obligation_id for r in plan.residuals}
    assert reasons == {"O6", "O7"}
    # deterministic identity
    plan2, _ = _mixed_build()
    assert plan2.plan_id == plan.plan_id
    assert plan.plan_id.startswith("replay-")
    assert verify_replay_plan(plan, obligations) == []


def test_no_silent_satisfaction_the_invariant():
    """The unknown obligation is RESIDUAL with its reason — never
    dropped, never satisfied; and the verifier catches a hand-tam-
    pered plan that loses one (the belt over the builder's
    braces)."""
    plan, obligations = _mixed_build()
    assert plan.obligation_states["O6"] == \
        ReplayObligationState.RESIDUAL
    assert plan.residuals[-2].reason == \
        "no decidable state — the honest unknown"
    # the tamper: silently drop O6's accounting
    tampered = ReplayPlan(
        source_commit=plan.source_commit,
        target_tree=plan.target_tree,
        operations=list(plan.operations),
        residuals=[r for r in plan.residuals
                   if r.obligation_id != "O6"],
        obligation_states={k: v for k, v
                           in plan.obligation_states.items()
                           if k != "O6"})
    reasons = verify_replay_plan(tampered, obligations)
    assert any("O6: unaccounted" in r for r in reasons)
    assert any("no-silent-satisfaction" in r for r in reasons)


def test_the_strong_evidence_bar():
    """"failed to locate the old form" NEVER qualifies: the weak
    claim falls to RESIDUAL with the honest reason; a hand-built
    plan claiming obsolescence on weak evidence is rejected
    whole."""
    assert meets_obsolete_bar(STRONG_PROOF) is True
    assert meets_obsolete_bar(WEAK_PROOF) is False
    assert meets_obsolete_bar(()) is False
    plan = build_replay_plan(
        [_ob("O9")], source_commit="c", target_tree="t",
        obsolete_proofs={"O9": WEAK_PROOF})
    assert plan is not None
    assert plan.obligation_states["O9"] == \
        ReplayObligationState.RESIDUAL
    assert "failed the strong-evidence bar" in \
        plan.residuals[0].reason
    # the belt: a hand-built obsolete claim without proof
    hand = ReplayPlan(source_commit="c", target_tree="t")
    hand.obligation_states["O9"] = \
        ReplayObligationState.OBSOLETE_WITH_PROOF
    reasons = verify_replay_plan(hand, [_ob("O9")])
    assert any("without strong evidence" in r for r in reasons)


def test_unsupported_kinds_and_overlap():
    """An operation kind outside the vocabulary is UNSUPPORTED (an
    honest terminal state); overlapping operations reject the plan
    at construction."""
    plan = build_replay_plan(
        [_ob("O10", op="RENAME_DIRECTORY")],
        source_commit="c", target_tree="t")
    assert plan is not None
    assert plan.obligation_states["O10"] == \
        ReplayObligationState.UNSUPPORTED
    assert "no planner mechanism" in plan.residuals[0].reason
    # overlapping spans in one file: construction declines
    plan2 = build_replay_plan(
        [_ob("O11", span=(3, 5)), _ob("O12", span=(4, 6))],
        source_commit="c", target_tree="t",
        transport_ops={
            "O11": {"file": "a.py", "span": (3, 5),
                    "content": ("x",)},
            "O12": {"file": "a.py", "span": (4, 6),
                    "content": ("y",)}})
    assert plan2 is None
    # distinct files never conflict
    plan3 = build_replay_plan(
        [_ob("O11", path="a.py", span=(3, 5)),
         _ob("O12", path="b.py", span=(4, 6))],
        source_commit="c", target_tree="t",
        transport_ops={
            "O11": {"file": "a.py", "span": (3, 5),
                    "content": ("x",)},
            "O12": {"file": "b.py", "span": (4, 6),
                    "content": ("y",)}})
    assert plan3 is not None


def test_identity_fields_required():
    plan = build_replay_plan(
        [_ob("O1")], source_commit="", target_tree="t")
    assert plan is None          # construction validates identity
    hand = ReplayPlan(source_commit="c", target_tree="",
                      obligation_states={
                         "O1": ReplayObligationState.RESIDUAL})
    hand.residuals.append(__import__("capybase.replay_plan",
                                     fromlist=["ReplayResidual"])
                          .ReplayResidual("O1", "why"))
    assert any("identity fields missing" in r
               for r in verify_replay_plan(hand, [_ob("O1")]))


def test_residual_without_reason_is_caught():
    """The review's catch — the invariant's OTHER half: a RESIDUAL
    state with no reason entry is a dropped obligation in disguise,
    and the verifier catches it (as it catches a residual entry
    claiming a state that does not defer)."""
    hand = ReplayPlan(
        source_commit="c", target_tree="t",
        obligation_states={"O1": ReplayObligationState.RESIDUAL})
    reasons = verify_replay_plan(hand, [_ob("O1")])
    assert any("without a reason" in r for r in reasons)
    # a residual entry for a non-deferring state
    from capybase.replay_plan import ReplayResidual
    hand2 = ReplayPlan(
        source_commit="c", target_tree="t",
        obligation_states={
            "O1": ReplayObligationState.DIRECT_TRANSPORT},
        operations=[])
    hand2.residuals.append(ReplayResidual("O1", "leftover"))
    reasons2 = verify_replay_plan(hand2, [_ob("O1")])
    assert any("residual entry for a" in r for r in reasons2)


def test_the_plan_evidence_is_populated():
    """The registered evidence[] body rides the built plan: the
    operations' attestations plus the obsolete proofs."""
    plan, _obligations = _mixed_build()
    assert any("attributed edit renames" in e
               for e in plan.evidence)
    assert any("O5 obsolete:" in e and "subsumes" in e
               for e in plan.evidence)


# ---------------------------------------------------------------------------
# RR-N-21 — the empty-span (k, k-1) insertion convention across the plan
# family: duplicate insertions collide; rung gates accept the form; the
# TRANSFORMED state carries ADAPTED content
# ---------------------------------------------------------------------------


def test_rr_n21_duplicate_insertions_collide():
    """Two insertions at the same line ((k,k-1) empty spans) are a
    collision — the naive test evaluated k-1 < k and let duplicates
    pass silently through the plan verifier."""
    from capybase.replay_plan import _overlaps
    assert _overlaps((5, 4), (5, 4)) is True       # duplicate insertion
    assert _overlaps((5, 4), (6, 5)) is False      # distinct boundaries
    assert _overlaps((5, 4), (5, 9)) is False      # insert vs replace: adjacent
    assert _overlaps((5, 7), (6, 9)) is True       # replaces: unchanged
    # end-to-end through the plan verifier: two insertion ops at (4, 3)
    obligations = [_ob("A"), _ob("B")]
    plan = ReplayPlan(source_commit="c0", target_tree="t")
    for oid in ("A", "B"):
        plan.obligation_states[oid] = \
            ReplayObligationState.DIRECT_TRANSPORT
        plan.operations.append(ReplayOperation(
            oid, "f.py", (4, 3), ("x",), via="direct"))
    reasons = verify_replay_plan(plan, obligations)
    assert any("overlap" in r for r in reasons), reasons


def test_rr_n21_transformed_carries_adapted_content():
    """THE stale-content fix: a TRANSFORMED operation's content carries
    the REWRITTEN text (word-boundary) with the count attestation — the
    old branch emitted the stale transport content verbatim while the
    state claimed an upgrade."""
    plan, _obs = _mixed_build()
    op = next(o for o in plan.operations if o.obligation_id == "O4")
    assert "compute_fast(x)" in "\n".join(op.content)
    assert "compute(x)" not in "\n".join(op.content)
    assert any("site(s) rewritten" in e for e in op.evidence)


def test_rr_n21_zero_count_candidate_falls_to_direct():
    """The honest-silence doctrine: a candidate whose old form never
    appears (word-boundary) does NOT mint a no-op TRANSFORMED — the
    obligation lands as DIRECT_TRANSPORT with the content verbatim."""
    obligations = [_ob("O9")]
    plan = build_replay_plan(
        obligations, source_commit="c0", target_tree="t",
        transport_ops={"O9": {"file": "f.py", "span": (3, 3),
                              "content": ("unrelated text",)}},
        transformations={"O9": CandidateTransformation(
            obligation_id="O9", old_symbol="compute",
            new_symbol="compute_fast", evidence=("a rename claim",))})
    assert plan.obligation_states["O9"] == \
        ReplayObligationState.DIRECT_TRANSPORT
    op = next(o for o in plan.operations if o.obligation_id == "O9")
    assert op.content == ("unrelated text",)


def test_rr14_27_unanchored_sentinels_do_not_collide():
    """RR14-27 (fails pre-fix): (0, 0) is the UNANCHORED/file-level
    sentinel (partial.py assigns it to unmapped changes) — the naive
    interval test read it as a physical range, two file-level
    operations in one file "overlapped", and verify_replay_plan
    declined the whole valid multi-operation plan. Sentinels never
    collide; the empty-insertion and real-overlap laws are frozen."""
    from capybase.replay_plan import _overlaps
    assert _overlaps((0, 0), (0, 0)) is False
    assert _overlaps((0, 0), (3, 5)) is False
    assert _overlaps((3, 5), (0, 0)) is False
    # controls: the pinned overlap laws unchanged
    assert _overlaps((3, 2), (3, 2)) is True    # same-line double insert
    assert _overlaps((1, 4), (3, 6)) is True    # real overlap
    assert _overlaps((1, 3), (4, 6)) is False   # adjacency


def test_rr18_16_plan_id_covers_the_operations():
    """RR18-16 (fails pre-fix): plan_id hashed only (source_commit,
    target_tree, obligation_states) — two plans for the SAME commit
    under different span mappings or adapted content collided on
    one id, and the experience store's (plan_id, rewrites) dedup
    silently dropped every later session's record (the report's
    10-sessions-one-record class, starving the pattern miner). The
    identity now covers every operation: file, span, mechanism, and
    the content's digest."""
    from capybase.replay_plan import (ReplayObligationState,
                                      ReplayOperation, ReplayPlan)

    def mk(ops):
        return ReplayPlan(
            source_commit="c", target_tree="t", operations=ops,
            obligation_states={
                "O1": ReplayObligationState.DIRECT_TRANSPORT})

    a = mk([ReplayOperation("O1", "foo.py", (10, 20),
                            ("line",), "direct")])
    b = mk([ReplayOperation("O1", "foo.py", (50, 60),
                            ("other",), "direct")])
    assert a.plan_id != b.plan_id          # pre-fix: equal
    same = mk([ReplayOperation("O1", "foo.py", (10, 20),
                               ("line",), "direct")])
    assert a.plan_id == same.plan_id       # deterministic identity
    # content-only difference also separates
    c = mk([ReplayOperation("O1", "foo.py", (10, 20),
                            ("LINE",), "direct")])
    assert a.plan_id != c.plan_id


def test_rr24_58_residuals_and_proofs_are_plan_identity():
    """RR24-58 (fails pre-fix): the identity blob hashed
    operations/states but NOT the residual reasons or obsolete
    proofs — a plan failing on a syntax residual and one failing
    on a permission residual shared replay-7026f44b36ac, and the
    experience store's dedup silently dropped the second distinct
    failure mode from the corpus."""
    from capybase.replay_plan import (
        ReplayObligationState, ReplayPlan, ReplayResidual)

    p1 = ReplayPlan(
        "c1", "t1",
        obligation_states={"o1": ReplayObligationState.RESIDUAL},
        residuals=[ReplayResidual("o1", "Reason A: syntax error")])
    p2 = ReplayPlan(
        "c1", "t1",
        obligation_states={"o1": ReplayObligationState.RESIDUAL},
        residuals=[ReplayResidual("o1", "Reason B: permission denied")])
    assert p1.plan_id != p2.plan_id

    # byte-identical plans keep ONE id (dedup still dedups)
    p3 = ReplayPlan(
        "c1", "t1",
        obligation_states={"o1": ReplayObligationState.RESIDUAL},
        residuals=[ReplayResidual("o1", "Reason A: syntax error")])
    assert p1.plan_id == p3.plan_id

    # OBSOLETE_WITH_PROOF twins with different justifications split
    q1 = ReplayPlan(
        "c1", "t1", obligation_states={
            "o1": ReplayObligationState.OBSOLETE_WITH_PROOF},
        obsolete_proofs={"o1": ("target already has the symbol",)})
    q2 = ReplayPlan(
        "c1", "t1", obligation_states={
            "o1": ReplayObligationState.OBSOLETE_WITH_PROOF},
        obsolete_proofs={"o1": ("span subsumed by edit e7",)})
    assert q1.plan_id != q2.plan_id
