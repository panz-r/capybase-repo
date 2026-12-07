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

