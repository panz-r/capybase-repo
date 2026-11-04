"""REVIEW-REPORT-16 / Round 28 Phase 6 — the solver/series tail:
sym-entity fail-close, persisted-plan tolerance, and the EOF
realization decline."""


def test_rr28_26_sym_constraint_fails_closed_without_texts():
    """RR28-26 (fails pre-fix): a sym:path::name constraint with
    texts=None fell into the looks_path branch (path-shaped
    path_part) and was maintained by FILE TOUCH alone — the docstring
    says a SYMBOL entity needs TEXT evidence and fails closed without
    it (texts None — an absent map entry is NOT maintained). A later
    commit deleting the symbol while the trajectory touched the file
    for an unrelated edit used to ADMIT the dead end."""
    from types import SimpleNamespace
    from capybase.backward_feed import admission_over_trajectory

    ce = SimpleNamespace(
        counterexample_id="c1", failure_family="link",
        originating_commit=None, dependency_path=[],
        implicated_symbols=["sym:src/auth.py::verify_token"],
        implicated_regions=[])
    res = admission_over_trajectory(
        ce, {"src/auth.py"}, texts=None)
    assert res.decision != "admitted_from_speculative_search"
    assert res.eliminated is True
    assert any(c.entity == "sym:src/auth.py::verify_token"
               for c in res.violations)
    # control: WITH the text evidence (the symbol word-present in the
    # touched file's text) the constraint is maintained
    res2 = admission_over_trajectory(
        ce, {"src/auth.py"},
        texts={"src/auth.py": "def verify_token(t): ...\n"})
    assert res2.eliminated is False


def test_rr28_27_from_dict_degrades_on_garbage_index():
    """RR28-27 (fails pre-fix — raises): the docstring promises a
    corrupted/hand-edited rebase_plan.json is tolerated before it
    reaches history features; index=int(...) crashed on a non-numeric
    field. _safe_int (the same function's helper) governs now."""
    from capybase.history import ReplayCommit

    base = {"oid": "a" * 40, "parent_oid": "b" * 40, "subject": "s",
            "body_summary": "", "touched_files": ["f.py"],
            "diffstat": {}, "patch_id": "", "index": "x"}
    rc = ReplayCommit.from_dict(base)
    assert rc.index == 0
    assert ReplayCommit.from_dict(
        {**base, "index": None}).index == 0
    assert ReplayCommit.from_dict({**base, "index": 3}).index == 3


def test_rr28_28_eof_realization_declines_with_line_count():
    """RR28-28 (fails pre-fix): RR24-06 admits the (k, k)
    realization of an insertion slot unconditionally — but at an EOF
    slot (k = n+1) line k does not exist and the simulate fit law
    rejects it structurally: a wasted model ask +
    escalation-after-failure. With the bound's line_count known the
    parse declines the (k, k) form at EOF; the exact insertion form
    and mid-file realizations stay admitted."""
    from capybase.plan_rungs import (
        ModelPlanJob, OperationBound, PlanRung, parse_rung_response)

    b = OperationBound("o1", "a.py", (6, 5), line_count=5)
    job = ModelPlanJob(rung=PlanRung.BOUNDED_PLAN_OPERATIONS,
                       obligation_ids=("o1",), bounds=(b,))

    def _probe(span):
        return parse_rung_response(job, {
            "operations": [{"obligation_id": "o1", "kind": "INSERT",
                            "span": list(span), "content": ["x"]}]}
        )

    assert _probe((6, 6)) is None          # EOF realization — declined
    assert _probe((6, 5)) is not None      # the exact insertion stands
    # a MID-FILE slot keeps the (k, k) realization (RR24-06's purpose)
    bm = OperationBound("o1", "a.py", (5, 4), line_count=5)
    jobm = ModelPlanJob(rung=PlanRung.BOUNDED_PLAN_OPERATIONS,
                        obligation_ids=("o1",), bounds=(bm,))

    def _probe_mid(span):
        return parse_rung_response(jobm, {
            "operations": [{"obligation_id": "o1", "kind": "INSERT",
                            "span": list(span), "content": ["x"]}]}
        )

    assert _probe_mid((5, 5)) is not None  # k = 5 <= n = 5 — constructible
    # line_count None (today's composer) keeps the old admission
    b2 = OperationBound("o1", "a.py", (6, 5))
    job2 = ModelPlanJob(rung=PlanRung.BOUNDED_PLAN_OPERATIONS,
                        obligation_ids=("o1",), bounds=(b2,))
    assert parse_rung_response(job2, {
        "operations": [{"obligation_id": "o1", "kind": "INSERT",
                        "span": [6, 6], "content": ["x"]}]}) is not None
