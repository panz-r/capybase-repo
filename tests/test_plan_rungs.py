"""M8 / RP8 (S29-313b, M8-H): the P68 rung hierarchy at plan level —
the descent (six rungs, freedom-ordered), the parse-side vocabulary
enforcement (P68's lesson), escalation via floor, and the
MODEL_PROPOSAL contract: the rung accepts, RP2's verifier judges.
"""

from __future__ import annotations

from dataclasses import dataclass

from capybase.patch_map.partial import (
    ObligationState,
    PatchObligation,
)
from capybase.plan_rungs import (
    PlanProposal,
    PlanRung,
    apply_choice,
    parse_rung_response,
    select_plan_rung,
)
from capybase.plan_solve import PlanCandidate, SolveReport
from capybase.replay_plan import (
    ReplayOperation,
    build_replay_plan,
    verify_replay_plan,
)
from capybase.residual_cluster import ResidualCluster


@dataclass(frozen=True)
class _Hole:
    hole_id: str
    template_id: str


def _ob(oid, op="MODIFY", path="f.py", span=(2, 2)):
    return PatchObligation(
        obligation_id=oid, path=path, operation=op,
        source_span=span, target_span=span,
        preimage=("x",), postimage=("x",),
        state=ObligationState.RESOLVED_RESIDUAL, replacement=("x",))


def _cand(oid, file="f.py", span=(2, 2)):
    op = ReplayOperation(oid, file, span, ("x",), via="direct")
    return PlanCandidate.from_operation(op)


def _report(n):
    return SolveReport(solutions=[
        {"O1": _cand("O1", span=(2, 2)),
         "O2": _cand("O2", span=(5 + i, 5 + i))}
        for i in range(n)])


def test_rung1_unique_has_no_model_job():
    d = select_plan_rung(_report(1))
    assert d.rung is PlanRung.DETERMINISTIC_UNIQUE
    assert d.job is None
    assert "no model job" in d.reason
    # rung 1 asks nothing; nothing parses
    assert parse_rung_response(None, {"choose": 0}) is None


def test_rung2_choose_among_grounded():
    d = select_plan_rung(_report(3))
    assert d.rung is PlanRung.CHOOSE_AMONG_GROUNDED
    assert "choosing precedes inventing" in d.reason
    assert d.job.solutions == (0, 1, 2)
    assert d.job.obligation_ids == ("O1", "O2")
    p = parse_rung_response(d.job, {"choose": 1})
    assert p is not None
    assert p.rung is PlanRung.CHOOSE_AMONG_GROUNDED
    assert p.chosen == 1
    assert p.origin == "model"
    assert p.is_model_proposal


def test_rung2_parse_declines_out_of_vocabulary():
    job = select_plan_rung(_report(2)).job
    # out of range / non-int / bool / extra keys / a FREEFORM blob
    assert parse_rung_response(job, {"choose": 5}) is None
    assert parse_rung_response(job, {"choose": "1"}) is None
    assert parse_rung_response(job, {"choose": True}) is None
    assert parse_rung_response(
        job, {"choose": 0, "why": "looks safer"}) is None
    assert parse_rung_response(
        job, {"plan": "just rewrite the file"}) is None


def test_rung3_fill_template_parameters():
    infeasible = SolveReport(solutions=[],
                             pruned={"O1": ["target_preservation"]})
    d = select_plan_rung(infeasible,
                         templates=[_Hole("opts", "send_v2"),
                                    _Hole("mode", "send_v3")])
    assert d.rung is PlanRung.FILL_TEMPLATE_PARAMETERS
    assert len(d.job.holes) == 2
    ok = parse_rung_response(d.job, {
        "fill": {"opts": "RequestOptions",
                 "mode": "SendMode.fast"}})
    assert ok is not None and ok.fills["opts"] == "RequestOptions"
    # the grammar IS the guard: commas, semicolons, statements
    assert parse_rung_response(d.job, {
        "fill": {"opts": "a, b", "mode": "x"}}) is None
    assert parse_rung_response(d.job, {
        "fill": {"opts": "import os", "mode": "x"}}) is None
    # missing or extra holes are out of vocabulary
    assert parse_rung_response(d.job, {
        "fill": {"opts": "A"}}) is None
    assert parse_rung_response(d.job, {
        "fill": {"opts": "A", "mode": "B", "extra": "C"}}) is None


def test_rung4_bounded_plan_operations():
    infeasible = SolveReport(solutions=[], pruned={})
    obligations = [_ob("O1", span=(2, 2)), _ob("O2", span=(8, 9))]
    d = select_plan_rung(infeasible, obligations=obligations)
    assert d.rung is PlanRung.BOUNDED_PLAN_OPERATIONS
    assert [b.obligation_id for b in d.job.bounds] == ["O1", "O2"]
    ok = parse_rung_response(d.job, {"operations": [
        {"obligation_id": "O1", "kind": "MODIFY",
         "span": [2, 2], "content": ["a"]},
        {"obligation_id": "O2", "kind": "APPLY",
         "span": [8, 9], "content": ["b", "c"]}]})
    assert ok is not None and len(ok.operations) == 2
    # outside the declared region
    assert parse_rung_response(d.job, {"operations": [
        {"obligation_id": "O1", "kind": "MODIFY",
         "span": [1, 3], "content": ["a"]},
        {"obligation_id": "O2", "kind": "MODIFY",
         "span": [8, 9], "content": ["b"]}]}) is None
    # the review's probe, pinned: an INVERTED span inside a wide
    # bound was accepted (containment without order) — a corrupt
    # span that would poison construction. RR-N-21: the patch-map
    # EMPTY form (k, k-1) is now LEGAL (a pure insertion, RR-F-43's
    # convention) — the corrupt example uses (2, 0), and (2, 1) is
    # pinned as ACCEPTED below.
    assert parse_rung_response(d.job, {"operations": [
        {"obligation_id": "O1", "kind": "MODIFY",
         "span": [2, 0], "content": ["a"]},
        {"obligation_id": "O2", "kind": "MODIFY",
         "span": [8, 9], "content": ["b"]}]}) is None
    # the EMPTY span (2, 1) — a pure insertion before line 2 — is
    # accepted (RR-N-21; the old gate rejected every INSERT)
    assert parse_rung_response(d.job, {"operations": [
        {"obligation_id": "O1", "kind": "INSERT",
         "span": [2, 1], "content": ["a"]},
        {"obligation_id": "O2", "kind": "MODIFY",
         "span": [8, 9], "content": ["b"]}]}) is not None
    # an obligation silently dropped (coverage)
    assert parse_rung_response(d.job, {"operations": [
        {"obligation_id": "O1", "kind": "MODIFY",
         "span": [2, 2], "content": ["a"]}]}) is None
    # out-of-vocabulary kind / unknown obligation / duplicate
    assert parse_rung_response(d.job, {"operations": [
        {"obligation_id": "O1", "kind": "FREEFORM",
         "span": [2, 2], "content": ["a"]},
        {"obligation_id": "O2", "kind": "MODIFY",
         "span": [8, 9], "content": ["b"]}]}) is None
    assert parse_rung_response(d.job, {"operations": [
        {"obligation_id": "OZ", "kind": "MODIFY",
         "span": [1, 1], "content": ["a"]},
        {"obligation_id": "O2", "kind": "MODIFY",
         "span": [8, 9], "content": ["b"]}]}) is None
    assert parse_rung_response(d.job, {"operations": [
        {"obligation_id": "O1", "kind": "MODIFY",
         "span": [2, 2], "content": ["a"]},
        {"obligation_id": "O1", "kind": "MODIFY",
         "span": [2, 2], "content": ["a"]}]}) is None


def test_rung5_localized_residual():
    infeasible = SolveReport(solutions=[], pruned={})
    # one obligation is NOT boundable (unsupported kind) — the
    # whole-commit bounds collapse; the clusters carry the work
    obligations = [_ob("O1"), _ob("O2", op="RENAME", span=(8, 8))]
    cluster = ResidualCluster(obligation_ids=["O1", "O2"])
    d = select_plan_rung(infeasible, obligations=obligations,
                         clusters=[cluster])
    assert d.rung is PlanRung.LOCALIZED_RESIDUAL
    assert d.job.clusters == (("O1+O2", ("O1", "O2")),)
    ok = parse_rung_response(d.job, {
        "cluster": cluster.key,
        "resolutions": {"O1": ["a"], "O2": ["b", "c"]}})
    assert ok is not None
    assert ok.resolutions == {"O1": ("a",), "O2": ("b", "c")}
    # an unbounded cluster / a partially-resolved unit declines
    assert parse_rung_response(d.job, {
        "cluster": "some-other-cluster",
        "resolutions": {"O1": ["a"], "O2": ["b"]}}) is None
    assert parse_rung_response(d.job, {
        "cluster": cluster.key,
        "resolutions": {"O1": ["a"]}}) is None


def test_rung6_free_form_last():
    infeasible = SolveReport(solutions=[], pruned={})
    d = select_plan_rung(infeasible)
    assert d.rung is PlanRung.FREE_FORM
    assert "last resort" in d.reason
    ok = parse_rung_response(
        d.job, {"plan": {"anything": "goes"}})
    assert ok is not None and ok.free_form == {"anything": "goes"}
    assert parse_rung_response(d.job, {"plan": ""}) is None
    assert parse_rung_response(d.job, {"plan": {}}) is None


def test_escalation_via_floor():
    # an honest decline at rung 2 escalates: re-select with the
    # floor above it — the ladder grants the NEXT freedom that can
    # carry, never free-form on the first decline
    report = _report(2)
    d2 = select_plan_rung(report)
    assert parse_rung_response(d2.job, {"plan": "rewrite it"}) is None
    d3 = select_plan_rung(
        report, templates=[_Hole("opts", "send_v2")],
        floor=PlanRung.CHOOSE_AMONG_GROUNDED + 1)
    assert d3.rung is PlanRung.FILL_TEMPLATE_PARAMETERS
    d4 = select_plan_rung(
        report, obligations=[_ob("O1")],
        floor=PlanRung.FILL_TEMPLATE_PARAMETERS + 1)
    assert d4.rung is PlanRung.BOUNDED_PLAN_OPERATIONS


def test_the_verifier_judges_the_model_selected_plan():
    # the contract end-to-end: the rung ACCEPTS a choice; the plan
    # built from it is judged INDEPENDENTLY by RP2's verifier — a
    # clean choice verifies, and the model's overlapping operations
    # reject the whole plan regardless of the rung's acceptance
    report = _report(2)
    d = select_plan_rung(report)
    p = parse_rung_response(d.job, {"choose": 1})
    assert p is not None and p.is_model_proposal
    sol = apply_choice(report, p)
    assert sol is not None and set(sol) == {"O1", "O2"}
    obligations = [_ob("O1", path="f.py", span=(2, 2)),
                   _ob("O2", path="f.py", span=(6, 6))]
    transport = {oid: {"file": cand.operation.file,
                       "span": cand.operation.span,
                       "content": cand.operation.content}
                 for oid, cand in sol.items()}
    plan = build_replay_plan(obligations, source_commit="c0",
                             target_tree="t0",
                             transport_ops=transport)
    assert plan is not None
    assert verify_replay_plan(plan, obligations) == []
    # the tampered model plan: both operations land on overlapping
    # spans in one file — construction REFUSES it (P55: build
    # validates; the rung's acceptance never substitutes for the
    # plan's own gates)
    transport["O1"]["span"] = (6, 7)
    tampered = build_replay_plan(obligations, source_commit="c0",
                                 target_tree="t0",
                                 transport_ops=transport)
    assert tampered is None
    # a non-choice proposal never bridges
    assert apply_choice(report, PlanProposal(
        rung=PlanRung.FREE_FORM)) is None


def test_rr18_07_unhashable_model_values_are_honest_none():
    """RR18-07 (fails pre-fix): parse_rung_response's contract is
    'any out-of-vocabulary shape ... is an honest None; the caller
    escalates' — but a model answering {"cluster": ["c1"], ...}
    raised TypeError (cannot use 'list' as a dict key) instead,
    aborting the unit's planning step through whatever handler
    wraps it. An unhashable obligation_id (rung 4) and an
    unhashable cluster key (rung 5) are vocabulary violations:
    honest None, never a raise."""
    from capybase.plan_rungs import ModelPlanJob, PlanRung
    job5 = ModelPlanJob(rung=PlanRung.LOCALIZED_RESIDUAL,
                        clusters=(("c1", ("O1",)),))
    assert parse_rung_response(
        job5, {"cluster": ["c1"], "resolutions": {}}) is None
    assert parse_rung_response(
        job5, {"cluster": {"k": 1}, "resolutions": {}}) is None


def test_rr24_06_an_empty_bound_accepts_its_single_line_realization():
    """RR24-06 (fails pre-fix; the report's matrix CALIBRATED: the
    tail-insertion and non-empty cases it walks through were already
    accepted — the flat comparison carries the insertion law
    algebraically (s0-1 <= hi <=> s0 <= hi+1); the ONE live victim is
    the empty bound): an EMPTY bound (k, k-1) is a pure insertion
    slot, and the old comparison refused the model's honest
    single-line realization (k, k) — replacing the insertion point
    with content IS the same edit — forcing valid proposals up the
    ladder to FREE_FORM (probe pre-fix: (5,5) MODIFY on (5,4)
    declined). The slot now accepts exactly its insertion form and
    its single-line form; everything outside stays out."""
    from capybase.plan_rungs import (ModelPlanJob, OperationBound,
                                     PlanRung, parse_rung_response)

    def probe(bound, span, kind):
        b = OperationBound(obligation_id="o1", path="a.py",
                           span=bound)
        job = ModelPlanJob(rung=PlanRung.BOUNDED_PLAN_OPERATIONS,
                           bounds=(b,))
        return parse_rung_response(job, {"operations": [
            {"obligation_id": "o1", "kind": kind,
             "span": list(span), "content": ["x"]}]})

    # the victim: the single-line realization of the empty slot
    assert probe((5, 4), (5, 5), "MODIFY") is not None  # pre: None
    # the slot's exact insertion form rides unchanged
    assert probe((5, 4), (5, 4), "INSERT") is not None
    # nothing outside the slot leaks in
    assert probe((5, 4), (6, 5), "INSERT") is None
    assert probe((5, 4), (4, 3), "INSERT") is None
    # non-empty bounds: the pre-existing laws byte-unchanged (the
    # blueprint's split legs are the same test there)
    assert probe((10, 10), (11, 10), "INSERT") is not None  # tail
    assert probe((5, 10), (5, 4), "INSERT") is not None     # head
    assert probe((5, 10), (8, 7), "INSERT") is not None     # mid
    assert probe((5, 10), (7, 8), "MODIFY") is not None
    assert probe((5, 10), (12, 11), "INSERT") is None       # above
    assert probe((5, 10), (4, 3), "INSERT") is None         # below
    assert probe((5, 10), (9, 11), "MODIFY") is None        # overhang
