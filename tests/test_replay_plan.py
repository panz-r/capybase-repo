"""M8 / RP2 (S29-313b, M8-B): the ReplayPlan IR — the seven
terminal states, the no-silent-satisfaction invariant, the
OBSOLETE_WITH_PROOF strong-evidence bar, and the whole-plan
verifier.
"""

from __future__ import annotations

from capybase.intent_graph import CandidateTransformation
from capybase.patch_map.partial import (
    ObligationState,
    PatchObligation,
)
from capybase.replay_plan import (
    ReplayObligationState,
    ReplayPlan,
    build_replay_plan,
    meets_obsolete_bar,
    verify_replay_plan,
)

STRONG_PROOF = (
    "proven evolution: compute -> compute_fast "
    "(attributed edit + 7 migrated sites)",
    "the new form subsumes the effect: compute_fast(a) covers "
    "every call compute(a) served")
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
            "O4": {"file": "caller.py", "span": (8, 8),
                   "content": ("transformed",)}},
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
