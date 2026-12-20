"""S28-38: the empty_fast_fail fallback iterates sides in CHURN order.

Pre-fix the fallback tried ("current", "replayed") in fixed iteration
order, so when both pristine sides pass verification the FIRST side won
regardless of evidence — the churn loser in 11 of the 14 corpus firings
(zenodo-hdiff-0100's oracle sat in replayed; the fallback took current).
The S28-38 census licenses churn-ordering: +1.36 oracle-sim over the 14
firings, ZERO counterexamples. Both directions here: the churn winner
must win whichever side it is, and a churn-computation failure must
degrade to the old fixed order without crashing.
"""

from __future__ import annotations

from pathlib import Path

from capybase.conflict_model import CandidateResolution
from capybase.config import Config
from capybase.conflict_model import ConflictSide, ConflictUnit
from capybase.orchestrator import Orchestrator
from capybase.resolution_engine import ResolutionEngine
from capybase.verification import VerificationResult

from tests.conftest import git


def _unit(base: str, current: str, replayed: str) -> ConflictUnit:
    return ConflictUnit(
        session_id="s", step_index=0, path="f.py", language="python",
        unit_id="f.py:0",
        base=ConflictSide(label="BASE", text=base),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=current),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=replayed),
        original_worktree_text=(
            f"<<<<<<< HEAD\n{current}=======\n{replayed}>>>>>>> branch\n"),
    )


def _pass_all_engine():
    """Stub verification: both pristine sides pass (the S28-38 firing
    precondition — the fallback only picks when a side verifies)."""

    class _PassAll:
        def verify(self, unit, cand, **kw):
            return VerificationResult(
                candidate_id=cand.candidate_id, unit_id=cand.unit_id,
                passed=True, hard_failures=[], warnings=[], features={},
            )

        def verify_file(self, *a, **kw):
            raise AssertionError(
                "P2 whole-side fallback must not run when a unit-level "
                "side already passed")

    return _PassAll()


def _orch(tmp_path: Path) -> Orchestrator:
    repo = tmp_path / "r"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    cfg = Config()
    cfg.model.model = "fake"
    cfg.tests.required = False
    cfg.tests.pre_continue = "true"
    cfg.tests.final = "true"
    orch = Orchestrator(
        cfg, repo=str(repo),
        resolution_engine=ResolutionEngine(cfg.model),
        out=lambda *_a, **_k: None,
    )
    orch.verification = _pass_all_engine()
    return orch


def _failed_candidate(unit: ConflictUnit) -> CandidateResolution:
    return CandidateResolution(
        candidate_id=f"{unit.unit_id}:empty", unit_id=unit.unit_id,
        model_name="fake", prompt_version="t", resolved_text="",
    )


# 6-line base; current flips one line (churn 2); replayed flips three
# (churn 6) — the zenodo-hdiff-0100 shape: the oracle side churns more.
_ZENODO_BASE = "\n".join(f"line{i} = {i}" for i in range(6)) + "\n"
_ZENODO_CURRENT = _ZENODO_BASE.replace("line2 = 2", "line2 = 22")
_ZENODO_REPLAYED = "\n".join(
    f"line{i} = {i}0" if i in (1, 3, 4) else f"line{i} = {i}"
    for i in range(6)) + "\n"


def test_churn_winner_replayed_is_picked(tmp_path: Path):
    """zenodo-hdiff-0100 direction: replayed churns more and BOTH sides
    verify — the fallback must take replayed (pre-fix took current by
    iteration order)."""
    orch = _orch(tmp_path)
    unit = _unit(_ZENODO_BASE, _ZENODO_CURRENT, _ZENODO_REPLAYED)
    outcome = orch._empty_fast_fail_recovery(unit, _failed_candidate(unit))
    assert outcome is not None
    assert outcome.accepted.provenance == "deterministic_source_replayed_only", (
        "the churn winner (replayed) must be tried first when both sides "
        "pass verification")


def test_churn_winner_current_is_picked(tmp_path: Path):
    """cython-history-0092 direction: current is the churn winner — the
    pick is unchanged (churn-ordering must not bias against current)."""
    orch = _orch(tmp_path)
    unit = _unit(_ZENODO_BASE, _ZENODO_REPLAYED, _ZENODO_CURRENT)
    outcome = orch._empty_fast_fail_recovery(unit, _failed_candidate(unit))
    assert outcome is not None
    assert outcome.accepted.provenance == "deterministic_source_current_only"


def test_churn_failure_degrades_to_fixed_order(tmp_path: Path, monkeypatch):
    """A broken churn computation must not crash the fallback — it
    degrades to the old fixed order and still lands a passing side."""
    def _boom(*a, **kw):
        raise RuntimeError("simulated churn failure")
    monkeypatch.setattr("capybase.merge_intent.side_churn", _boom)
    orch = _orch(tmp_path)
    unit = _unit(_ZENODO_BASE, _ZENODO_CURRENT, _ZENODO_REPLAYED)
    outcome = orch._empty_fast_fail_recovery(unit, _failed_candidate(unit))
    assert outcome is not None
    assert outcome.accepted.provenance == "deterministic_source_current_only", (
        "degraded ordering must reproduce the pre-fix behavior exactly")


# The same law one scope down: the whole-file sides the second arm tries
# when no unit-level side verified. Current adds one line, replayed two.
_WF_BASE = "fn keep() {\n    done();\n}\n"
_WF_CUR = _WF_BASE + "cur_only();\n"
_WF_REP = _WF_BASE + "rep_a();\nrep_b();\n"


def _whole_file_unit(current: str, replayed: str) -> ConflictUnit:
    return ConflictUnit(
        session_id="s", step_index=0, path="lib.rs", language="rust",
        unit_id="lib.rs:whole", unit_kind="whole_file", marker_span=None,
        base=ConflictSide(label="BASE", text=_WF_BASE),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=current),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=replayed),
        original_worktree_text=current,
    )


def _p2_orch(tmp_path: Path, *, current: str, replayed: str) -> Orchestrator:
    """No unit-level side verifies; both whole-file sides do — the
    whole-side arm picks between two passing candidates."""

    class _WholeSidesPass:
        def verify(self, unit, cand, **kw):
            return VerificationResult(
                candidate_id=cand.candidate_id, unit_id=cand.unit_id,
                passed=False, hard_failures=[], warnings=[], features={},
            )

        def verify_file(self, *a, **kw):
            return VerificationResult(
                candidate_id="lib.rs:whole", unit_id="lib.rs:whole",
                passed=True, hard_failures=[], warnings=[], features={},
            )

    orch = _orch(tmp_path)
    orch.verification = _WholeSidesPass()
    orch._micro_stage_sides = lambda p: (
        {"current": current, "replayed": replayed}, _WF_BASE)
    return orch


def _recover(orch: Orchestrator, current: str, replayed: str):
    unit = _whole_file_unit(current, replayed)
    return orch._empty_fast_fail_recovery(unit, _failed_candidate(unit))


def test_whole_side_arm_takes_the_churn_winner(tmp_path: Path):
    """Both whole sides verify and replayed churns more: replayed ships.
    The arm kept a fixed order while its sibling sorted by churn, so
    current shipped whatever the churn said."""
    orch = _p2_orch(tmp_path, current=_WF_CUR, replayed=_WF_REP)
    outcome = _recover(orch, _WF_CUR, _WF_REP)
    assert outcome is not None
    assert outcome.mechanism == "p2_whole_side_fallback"
    assert outcome.accepted.resolved_text == _WF_REP
    assert any(e == "p2_wholeside_accept" and p.get("side") == "replayed"
               for e, p in _events(orch.journal))


def test_whole_side_arm_takes_current_when_current_churns_more(tmp_path: Path):
    orch = _p2_orch(tmp_path, current=_WF_REP, replayed=_WF_CUR)
    outcome = _recover(orch, _WF_REP, _WF_CUR)
    assert outcome is not None
    assert outcome.accepted.resolved_text == _WF_REP


def test_whole_side_arm_churn_failure_degrades_to_fixed_order(
        tmp_path: Path, monkeypatch):
    """A broken churn computation must not lose the arm: it degrades to
    the fixed order, as the sibling arm does, and still lands a side."""
    def _boom(*a, **kw):
        raise RuntimeError("simulated churn failure")
    monkeypatch.setattr("capybase.merge_intent.side_churn", _boom)
    orch = _p2_orch(tmp_path, current=_WF_CUR, replayed=_WF_REP)
    outcome = _recover(orch, _WF_CUR, _WF_REP)
    assert outcome is not None
    assert outcome.mechanism == "p2_whole_side_fallback"
    assert outcome.accepted.resolved_text == _WF_CUR


def _events(journal):
    """(event, payload) pairs from a journal, read back from its file."""
    return [(e.event_type, e.payload) for e in journal.read_events()]
