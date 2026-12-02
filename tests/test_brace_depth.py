"""A coherence failure the region causes is the unit's (brace_depth.py).

php-history-0037: both arms of a block left it at net brace depth +2 (they
open braces that the lines AFTER the block close); the model's region was
self-contained at 0, those lines over-closed, and the whole-file coherence
check failed on a line outside the unit. The failure read as context-owned
(the latch that skips the model re-resolve), so nothing re-asked the unit.
The region's depth disagreement with its arms now names the unit, hands it
the depths as the failure, and leaves the context-owned latch alone.
"""
from __future__ import annotations

from pathlib import Path

from capybase.brace_depth import (
    depth_disagreements,
    depth_feedback,
    net_brace_depth,
)
from capybase.config import Config
from capybase.conflict_model import CandidateResolution, ConflictSide, ConflictUnit
from capybase.orchestrator import Orchestrator
from capybase.verification import VerificationFailure

PATH = "ext/f.c"
CUR = "\tif (a) {\n\t\tif (b) {\n\t\t\tx = 1;\n"        # net +2
REP = "\tif (a) {\n\t\tif (b) {\n\t\t\tx = 2;\n"        # net +2
WEAVE = "\tif (a && b) {\n\t\t\tx = 3;\n\t}\n"          # net 0: self-contained
ORIGINAL = ("int f(void) {\n<<<<<<< A\n" + CUR + "=======\n" + REP
            + ">>>>>>> B\n\t\t}\n\t}\n\treturn 0;\n}\n")


def _unit(span=(1, 9), cur=CUR, rep=REP, uid="ext/f.c:1:0") -> ConflictUnit:
    return ConflictUnit(
        session_id="s", step_index=1, path=PATH, language="c",
        conflict_type="UU", unit_id=uid, unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=""),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=cur),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=rep),
        original_worktree_text=ORIGINAL, marker_span=span,
        structural_metadata={})


def _cand(unit, text, provenance="plain_llm") -> CandidateResolution:
    return CandidateResolution(
        candidate_id=f"{unit.unit_id}:weave", unit_id=unit.unit_id,
        model_name="m", prompt_version="v", resolved_text=text,
        provenance=provenance)


def test_net_depth_ignores_strings_and_comments():
    assert net_brace_depth(CUR, "c") == 2
    assert net_brace_depth("{ } { }", "c") == 0
    assert net_brace_depth('char s[] = "{"; /* } */ // {\n', "c") == 0
    assert net_brace_depth("", "c") == 0


def test_only_an_agreeing_pair_of_arms_can_disagree_with_the_region():
    u = _unit()
    weave, take = _cand(u, WEAVE), _cand(u, CUR)
    assert depth_disagreements([(u, weave)], "c") == [(0, 2, 0)]
    assert depth_disagreements([(u, take)], "c") == []        # a side: agrees
    # the arms disagree with each other: the surroundings' expectation is
    # not known, so nothing is claimed
    v = _unit(rep="\tif (a && b) {\n\t\tx = 2;\n\t}\n")
    assert depth_disagreements([(v, _cand(v, WEAVE))], "c") == []
    # a blank arm: no agreement to appeal to
    w = _unit(rep="")
    assert depth_disagreements([(w, _cand(w, WEAVE))], "c") == []
    # a whole-file unit has no arms
    whole = _unit(span=None)
    assert depth_disagreements([(whole, _cand(whole, WEAVE))], "c") == []
    # every disagreeing unit, in file order
    a, b = _unit((1, 9), uid="ext/f.c:1:0"), _unit((20, 28), uid="ext/f.c:1:1")
    both = depth_disagreements(
        [(a, _cand(a, WEAVE)), (b, _cand(b, WEAVE))], "c")
    assert [i for i, _d, _g in both] == [0, 1]


def test_the_feedback_states_both_depths():
    text = depth_feedback(2, 0)
    assert "net brace depth is +0" in text and "block at +2" in text
    assert "keep the region's net depth at +2" in text
    assert depth_feedback(-1, 3).count("+3") == 1 and "block at -1" in depth_feedback(-1, 3)


def _orch(tmp_path: Path) -> Orchestrator:
    from tests.conftest import git
    repo = tmp_path / "r"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    return Orchestrator(Config(), repo=str(repo), resolution_engine=None)


def _events(orch, name):
    return [e.payload for e in orch.journal.read_events() if e.event_type == name]


def test_the_imbalance_is_the_regions_own_not_the_contexts(tmp_path):
    u = _unit()
    # composed: int f(void) { / the weave (3 lines, depth 0) / } } ... — the
    # first over-closing brace sits AFTER the unit's composed range
    failure = VerificationFailure(
        validator="syntax", severity="error",
        message=("splice coherence: unbalanced braces at line 5 (extra "
                 "closing brace — depth went negative (remove a stray '}' "
                 "near line 5))"),
        detail={"brace_imbalance_line": 5})
    orch = _orch(tmp_path)
    orch._whole_file_repair(
        PATH, [(u, _cand(u, WEAVE))], ORIGINAL, [failure],
        deterministic_only=True)
    attributions = [e for e in _events(orch, "candidate_validated")
                    if e.get("fault_attribution")]
    att, = attributions
    assert att["fault_attribution"] == "brace_depth_disagreement"
    assert att["attributed_unit_index"] == 0
    assert att["arms_net_depth"] == 2 and att["region_net_depth"] == 0
    assert att["units_at_fault"] == [0]
    # the context-owned latch — the one that skips the unit's re-resolve —
    # never engaged for this path
    assert _events(orch, "context_failure_detected") == []
    assert PATH not in getattr(orch, "_context_owned_failure", set())


def test_a_line_inside_the_unit_keeps_its_own_attribution(tmp_path):
    u = _unit()
    failure = VerificationFailure(
        validator="syntax", severity="error",
        message="splice coherence: unbalanced braces at line 2 (brace mismatch)",
        detail={"brace_imbalance_line": 2})
    orch = _orch(tmp_path)
    orch._whole_file_repair(
        PATH, [(u, _cand(u, WEAVE))], ORIGINAL, [failure],
        deterministic_only=True)
    # already the disagreeing unit's: nothing to re-attribute
    assert not [e for e in _events(orch, "candidate_validated")
                if e.get("fault_attribution") == "brace_depth_disagreement"]
    assert _events(orch, "context_failure_detected") == []


def test_a_region_that_agrees_with_its_arms_stays_context_owned(tmp_path):
    u = _unit()
    failure = VerificationFailure(
        validator="syntax", severity="error",
        message="splice coherence: unbalanced braces at line 9 (brace mismatch)",
        detail={"brace_imbalance_line": 9})
    orch = _orch(tmp_path)
    orch._whole_file_repair(
        PATH, [(u, _cand(u, CUR))], ORIGINAL, [failure],     # a side: depth +2
        deterministic_only=True)
    assert not [e for e in _events(orch, "candidate_validated")
                if e.get("fault_attribution") == "brace_depth_disagreement"]
    ev, = _events(orch, "context_failure_detected")
    assert ev["path"] == PATH


def test_depth_owned_imbalance_skips_pre_model_side_pick_so_model_sees_feedback(tmp_path):
    """php-history-0037: when brace_depth_disagreement owns the failure during
    a model-allowed repair round, pre-model side-pick must NOT preempt
    _resolve_unit — the model must receive depth_feedback first."""
    from types import SimpleNamespace
    from capybase.conflict_model import VerificationResult
    from capybase.unit_outcomes import UnitOutcome

    u = _unit()
    failure = VerificationFailure(
        validator="syntax", severity="error",
        message=("splice coherence: unbalanced braces at line 5 (extra "
                 "closing brace — depth went negative (remove a stray '}' "
                 "near line 5))"),
        detail={"brace_imbalance_line": 5})
    orch = _orch(tmp_path)
    # Even if verify_file would accept current's side, side-pick must not steal
    # the turn from the model re-resolve when _depth_owned is True.
    orch.verification = SimpleNamespace(
        verify_file=lambda *a, **kw: VerificationResult(
            candidate_id="sp", unit_id=u.unit_id, passed=True, hard_failures=[]))
    seen_failures: list[str] = []
    repaired_cand = _cand(u, "\tif (a && b) {\n\t\tif (c) {\n\t\t\tx = 3;\n")

    def fake_resolve(unit, seed_failures=None, **kw):
        seen_failures.extend(
            getattr(f, "message", "") or str(f) for f in (seed_failures or ()))
        return UnitOutcome(unit=unit, accepted=repaired_cand)

    orch._resolve_unit = fake_resolve
    got = orch._whole_file_repair(
        PATH, [(u, _cand(u, WEAVE))], ORIGINAL, [failure],
        deterministic_only=False)
    assert _events(orch, "side_pick_applied") == []
    assert any("net brace depth is +0" in m and "keep the region's net depth at +2" in m
               for m in seen_failures)
    assert got is not None and got[0][1].resolved_text == repaired_cand.resolved_text
