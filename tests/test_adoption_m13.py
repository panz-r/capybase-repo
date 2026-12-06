"""M13-17 (S30-68): ADOPT VIA INTERNAL CAS + SERIES-PREFIX
INTEGRITY CHECK — the registration's laws pinned: THE CAS
PRECONDITION (the authoritative ref moved -> CAS_MISMATCH abort;
states never merge); THE PREFIX INTEGRITY CHECK (identities and
ordering position by position; todo-semantics fingerprints equal
and PRESENT on both sides — missing is a mismatch; every
reconstructed item accepted; the failing item now accepted); THE
ATOMIC SWITCH (runs once, only after every check; its failure
aborts with nothing changed); ON SUCCESS the fixed invalidation
set and the normal-git-first resumption; ON ALL-FAIL the deleted
speculative refs and the UNTOUCHED snapshot report plus the
backtracking audit appendix. THE COMPLETE-WHEN: one adoption test
and one all-fail test proving the latter reports EXACTLY the
original escalation candidate."""

from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

from capybase.adoption import (
    ADOPTED,
    CAS_MISMATCH,
    INVALIDATIONS,
    PREFIX_MISMATCH,
    SWITCH_FAILED,
    SeriesAdoption,
    verify_prefix,
)
from capybase.escalation_snapshot import (
    BRANCH_ATTEMPTED,
    DISCARDED,
    SPEC_STARTED,
    SpeculationJournal,
    capture_from_repo,
)
from capybase.speculative import (
    BRANCH_PASSED,
    NO_DISTINCT_ALTERNATIVE,
    SpeculativeOutcome,
)
from capybase.explicit_replay import ExplicitReplayMode, \
    ReplayOutcome
from capybase.series_plan import build_series_plan


def _git(repo, *a):
    return subprocess.run(["git", "-C", str(repo), *a], check=True,
                          capture_output=True, text=True)


def _fixture(tmp_path):
    """A real repo (for the snapshot capture) + a 4-commit plan +
    a passing speculative branch + matching todo semantics."""
    repo = Path(tempfile.mkdtemp(prefix="m13-adopt-",
                                 dir=str(tmp_path)))
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "seed", "--allow-empty")
    base = _git(repo, "rev-parse", "HEAD").stdout.strip()
    for msg, files in (
            ("C1", {"a.py": "def foo():\n    return 1\n"}),
            ("C2", {"b.txt": "x\n"}),
            ("C3", {"c.txt": "y\n"}),
            ("C4", {"a.py": "def foo():\n    return 2\n"})):
        for name, text in files.items():
            (repo / name).write_text(text)
        _git(repo, "add", "-A")
        _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
             "commit", "-qm", msg)
    plan = build_series_plan(repo, base, "HEAD")
    snapshot = capture_from_repo(
        repo, session_id="s-1", todo_position=3,
        candidate_tree="tree-cand", verdict="ESCALATE",
        root_diagnostics=["SyntaxError: x"],
        validation_evidence="ve", failure_state="fs")
    shas = [c.sha for c in plan.commits]
    steps = [ReplayOutcome(commit=s, realization="valid:x",
                           locally_valid=True)
             for s in shas]
    branch = SpeculativeOutcome(outcome=BRANCH_PASSED, steps=steps)
    semantics = {s: f"todo-fp-{i}" for i, s in enumerate(shas)}
    return repo, plan, snapshot, branch, semantics, shas


def _journal_with_refs():
    j = SpeculationJournal("s-1")
    r1 = j.next_ref()
    j.append(SPEC_STARTED, branch_ref=r1)
    j.append(BRANCH_ATTEMPTED, branch_ref=r1, resources=3.0)
    j.append(DISCARDED, branch_ref=r1)
    return j, [r1]


def test_the_adoption_path(tmp_path):
    """THE COMPLETE-WHEN, TEST 1: CAS holds, the prefix verifies,
    the switch runs once — ADOPTED, with the fixed invalidation
    set and the normal-git-first resumption."""
    repo, plan, snapshot, branch, semantics, shas = _fixture(
        tmp_path)
    j, _ = _journal_with_refs()
    switches = []

    def switch():
        switches.append(1)
        return True

    adoption = SeriesAdoption(snapshot, j, switch=switch)
    result = adoption.adopt(
        authoritative_ref_now=snapshot.head_fingerprint,
        plan=plan, origin_position=0, escalation_position=3,
        branch=branch, todo_semantics=semantics,
        expected_semantics=semantics)
    assert result.outcome == ADOPTED
    assert result.invalidated == list(INVALIDATIONS)
    assert result.resumed == "normal_git_first"
    assert switches == [1]                  # the switch ran ONCE


def test_the_cas_mismatch_aborts_without_merging(tmp_path):
    repo, plan, snapshot, branch, semantics, shas = _fixture(
        tmp_path)
    j, _ = _journal_with_refs()
    switches = []
    adoption = SeriesAdoption(
        snapshot, j, switch=lambda: switches.append(1) or True)
    result = adoption.adopt(
        authoritative_ref_now="moved-somewhere-else",
        plan=plan, origin_position=0, escalation_position=3,
        branch=branch, todo_semantics=semantics,
        expected_semantics=semantics)
    assert result.outcome == CAS_MISMATCH
    assert "never merge" in result.reason
    assert switches == []                   # the switch NEVER ran


def test_the_prefix_integrity_checks(tmp_path):
    repo, plan, snapshot, branch, semantics, shas = _fixture(
        tmp_path)
    # identities/ordering: a step on the wrong commit
    scrambled = SpeculativeOutcome(
        outcome=BRANCH_PASSED,
        steps=[ReplayOutcome(commit=shas[1], realization="v",
                             locally_valid=True)] + branch.steps[1:])
    bad = verify_prefix(plan, 0, 3, scrambled, semantics, semantics)
    assert bad.ok is False and "identity/order" in bad.mismatch
    # todo semantics: a MISSING fingerprint is a mismatch
    partial = dict(semantics)
    del partial[shas[2]]
    miss = verify_prefix(plan, 0, 3, branch, partial, semantics)
    assert miss.ok is False and "todo-semantics" in miss.mismatch
    # a reconstructed item not accepted normally
    wounded = SpeculativeOutcome(
        outcome=BRANCH_PASSED,
        steps=[ReplayOutcome(commit=shas[0], realization="v",
                             locally_valid=True),
               ReplayOutcome(commit=shas[1], realization="v",
                             locally_valid=False)]
        + branch.steps[2:])
    hurt = verify_prefix(plan, 0, 3, wounded, None, None)
    assert hurt.ok is False and "not accepted normally" \
        in hurt.mismatch
    # the failing item not accepted
    failed = SpeculativeOutcome(
        outcome=NO_DISTINCT_ALTERNATIVE, steps=branch.steps)
    nf = verify_prefix(plan, 0, 3, failed, None, None)
    assert nf.ok is False and "not accepted" in nf.mismatch
    # the clean prefix verifies
    ok = verify_prefix(plan, 0, 3, branch, semantics, semantics)
    assert ok.ok is True


def test_the_switch_failure_aborts_unchanged(tmp_path):
    repo, plan, snapshot, branch, semantics, shas = _fixture(
        tmp_path)
    j, _ = _journal_with_refs()
    adoption = SeriesAdoption(
        snapshot, j, switch=lambda: False)
    result = adoption.adopt(
        snapshot.head_fingerprint, plan, 0, 3, branch,
        semantics, semantics)
    assert result.outcome == SWITCH_FAILED
    assert "nothing changed" in result.reason


def test_the_all_fail_report_is_exactly_the_original(tmp_path):
    """THE COMPLETE-WHEN, TEST 2: on all-fail the speculative refs
    are deleted and the report is the UNTOUCHED snapshot state —
    EXACTLY the original escalation candidate, verdict, and
    diagnostics — plus the backtracking audit appendix with the
    REAL charges (discarded branches included)."""
    repo, plan, snapshot, branch, semantics, shas = _fixture(
        tmp_path)
    j, refs = _journal_with_refs()
    deleted = []

    def cleanup():
        deleted.extend(refs)
        return refs

    adoption = SeriesAdoption(snapshot, j, cleanup=cleanup)
    # every branch failed — the report:
    report = adoption.all_fail_report()
    assert deleted == refs
    original = report["original_escalation"]
    assert original["verdict"] == "ESCALATE"
    assert original["candidate_tree"] == "tree-cand"
    assert original["root_diagnostics"] == ["SyntaxError: x"]
    assert original["snapshot_fingerprint"] == \
        snapshot.snapshot_fingerprint
    # the snapshot itself is untouched
    assert snapshot.verify() is True
    audit = report["backtracking_audit"]
    assert audit["speculative_refs_deleted"] == refs
    assert audit["charges"]["total"] == 3.0
    assert audit["charges"]["discarded"] == 3.0
    # the appendix carries the FULL event record — detail,
    # resources, namespace included (never a two-field summary)
    assert all(set(e) == {"kind", "branch_ref", "detail",
                          "resources", "namespace"}
               for e in audit["events"])
    assert any(e["resources"] == 3.0 for e in audit["events"])
    # a non-passing branch reads PREFIX_MISMATCH (verify_prefix
    # owns the failing-item law — there is no NOT_PASSED outcome)
    failed_branch = SpeculativeOutcome(
        outcome=NO_DISTINCT_ALTERNATIVE, steps=branch.steps)
    result = adoption.adopt(
        snapshot.head_fingerprint, plan, 0, 3, failed_branch,
        semantics, semantics)
    assert result.outcome == PREFIX_MISMATCH
    assert "not accepted" in result.reason


def test_adoption_bounds_refuse_loudly(tmp_path):
    """Out-of-range positions refuse with a clear ValueError —
    never a bare IndexError mid-verification."""
    repo, plan, snapshot, branch, semantics, shas = _fixture(
        tmp_path)
    adoption = SeriesAdoption(snapshot, SpeculationJournal("s-1"))
    for bad in ((-1, 3), (0, 4), (3, 1), (5, 6)):
        try:
            adoption.adopt(
                snapshot.head_fingerprint, plan, bad[0], bad[1],
                branch, semantics, semantics)
        except ValueError as e:
            assert "bounds" in str(e)
        else:
            raise AssertionError(f"bounds {bad} accepted")


def test_rr19_01_cleanup_failure_never_aborts_the_all_fail_report(
        tmp_path):
    """RR19-01 (fails pre-fix on the cleanup leg): a teardown
    failure (locked ref, PermissionError) propagated straight
    through all_fail_report — aborting the report whose entire
    purpose is preserving the original escalation snapshot, and
    losing the bookmark deletion that follows it in the recovery
    loop. The failure is now isolated AND recorded (the house's
    observable-failure doctrine — never a silent swallow). The
    journal-schema leg of the report was CALIBRATED UNREACHABLE:
    the orchestrator's only constructor site passes the
    BridgedSpeculationJournal, a SpeculationJournal subclass with
    the exact pinned schema — the blueprint's getattr wall was
    rejected as dead hardening that fabricates 'unknown' events
    against the pinned audit shape."""
    repo, plan, snapshot, branch, semantics, shas = _fixture(
        tmp_path)
    j, refs = _journal_with_refs()

    def cleanup():
        raise PermissionError("/tmp locked")

    adoption = SeriesAdoption(snapshot, j, cleanup=cleanup)
    report = adoption.all_fail_report()          # no raise
    audit = report["backtracking_audit"]
    assert audit["speculative_refs_deleted"] == []
    assert "PermissionError" in audit["cleanup_error"]
    # the snapshot report itself is intact and untouched
    assert report["original_escalation"]["verdict"] == "ESCALATE"
    assert snapshot.verify() is True
    # a healthy cleanup still returns its refs and records no error
    adoption2 = SeriesAdoption(snapshot, j,
                               cleanup=lambda: list(refs))
    audit2 = adoption2.all_fail_report()["backtracking_audit"]
    assert audit2["speculative_refs_deleted"] == list(refs)
    assert audit2["cleanup_error"] == ""
