"""The side-pick repair rung changes the unit that owns the failure only.

php-history-0029: three conflicts resolved by the structural rules; the
composed file failed to build on one unit's line; the side-pick rung
re-spliced ALL THREE units to the current side, it compiled, and it shipped
— two correct resolutions discarded, and the suite failed on the change one
of them carried. The pick now takes the owner's resolution only (the unit
the failure is attributed to; a whole-file unit is the file) and declines
by name when no unit owns the failure (php-history-0037: a coherence
failure outside the lone unit's range let the pick replace the weave with
the whole current file).
"""
from __future__ import annotations

from types import SimpleNamespace

from capybase.config import Config
from capybase.conflict_model import (
    CandidateResolution,
    ConflictSide,
    ConflictUnit,
    VerificationResult,
)
from capybase.orchestrator import Orchestrator
from capybase.verification import VerificationFailure

PATH = "src/f.c"
ORIGINAL = ("a\n<<<<<<< A\nW0-cur\n=======\nW0-rep\n>>>>>>> B\n"
            "b\n<<<<<<< A\nW1-cur\n=======\nW1-rep\n>>>>>>> B\nc\n")
SPAN0, SPAN1 = (1, 5), (7, 11)


def _unit(n: int, span) -> ConflictUnit:
    return ConflictUnit(
        session_id="s", step_index=1, path=PATH, language="c",
        conflict_type="UU", unit_id=f"src/f.c:1:{n}", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=""),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=f"W{n}-cur\n"),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=f"W{n}-rep\n"),
        original_worktree_text=ORIGINAL, marker_span=span,
        structural_metadata={})


def _weave(unit: ConflictUnit) -> CandidateResolution:
    return CandidateResolution(
        candidate_id=f"{unit.unit_id}:structural", unit_id=unit.unit_id,
        model_name="structural", prompt_version="structural",
        resolved_text=f"{unit.unit_id[-1]}-weave\n", provenance="deterministic_structural")


def _orch(tmp_path, *, passes_when):
    from tests.conftest import git
    repo = tmp_path / "r"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    orch = Orchestrator(Config(), repo=str(repo), resolution_engine=None)
    seen: list[str] = []

    def verify_file(path, language, original, spans, **kw):
        text = kw.get("whole_text") or ""
        seen.append(text)
        return VerificationResult(
            candidate_id="under-test", unit_id="src/f.c:1:0",
            passed=text == passes_when,
            hard_failures=[] if text == passes_when else [
                VerificationFailure(validator="syntax", severity="error",
                                    message="still broken", detail={})])

    orch.verification = SimpleNamespace(verify_file=verify_file)
    return orch, seen


def _failure(line: int) -> VerificationFailure:
    return VerificationFailure(
        validator="syntax", severity="error",
        message=f"SyntaxError: boom (at line {line})", detail={})


def _events(orch, name):
    return [e.payload for e in orch.journal.read_events() if e.event_type == name]


def test_the_pick_takes_the_owner_side_and_keeps_the_other_units(tmp_path):
    from capybase.marker_sides import _resolved_buffer
    from capybase.side_take_reopen import side_taken_units
    from capybase.unit_outcomes import StepResult, UnitOutcome
    from capybase.whole_file_outcomes import reconcile_whole_file_outcomes

    u0, u1 = _unit(0, SPAN0), _unit(1, SPAN1)
    accepted = [(u0, _weave(u0)), (u1, _weave(u1))]
    # composed: a / 0-weave / b / 1-weave / c — the failure sits on unit 1
    want = "a\n0-weave\nb\nW1-cur\nc\n"
    orch, seen = _orch(tmp_path, passes_when=want)
    got = orch._whole_file_repair(
        PATH, accepted, ORIGINAL, [_failure(4)], deterministic_only=True)
    assert got is not None
    assert _resolved_buffer(ORIGINAL, got) == want
    # marker-unit identity stays intact: unit 0 keeps its weave, unit 1 carries
    # the picked side text and marker_span so side_take_reopen can see the take
    assert len(got) == 2
    assert got[0][0].marker_span == SPAN0 and got[0][1].resolved_text == "0-weave\n"
    assert got[1][0].marker_span == SPAN1 and got[1][1].resolved_text == "W1-cur\n"
    assert got[1][1].prompt_version == "deterministic_side_pick"
    assert got[1][1].provenance == "deterministic_source_current_only"
    res = StepResult(step_index=1, outcomes=[
        UnitOutcome(unit=u, accepted=c) for u, c in accepted])
    reconcile_whole_file_outcomes(res, {PATH: got})
    taken = side_taken_units(res.outcomes)
    assert [(u.unit_id, side) for _o, u, _c, side in taken] == [
        ("src/f.c:1:1", "current")]
    ev, = _events(orch, "side_pick_applied")
    assert ev["owner_unit"] == "src/f.c:1:1" and ev["side"] == "current"
    assert ev["units_total"] == 2 and ev["units_overwritten"] == ["src/f.c:1:1"]
    assert u0.original_worktree_text == ORIGINAL       # nothing rewritten in place


def test_a_failure_no_unit_owns_declines_the_pick_by_name(tmp_path):
    u0, u1 = _unit(0, SPAN0), _unit(1, SPAN1)
    accepted = [(u0, _weave(u0)), (u1, _weave(u1))]
    # line 1 is the context above both blocks: nothing owns it
    orch, seen = _orch(tmp_path, passes_when="never")
    orch._whole_file_repair(
        PATH, accepted, ORIGINAL, [_failure(1)], deterministic_only=True)
    ev, = _events(orch, "side_pick_declined")
    assert ev["reason"] == "no_owning_unit" and ev["path"] == PATH
    assert _events(orch, "side_pick_applied") == []
    # no side swap was ever offered to the gate: nothing verified is the
    # file with a unit resolved to a pristine side
    assert "a\nW0-cur\nb\nW1-cur\nc\n" not in seen
    assert "a\nW0-cur\nb\nW1-weave\nc\n" not in seen
    assert "a\nW0-rep\nb\nW1-weave\nc\n" not in seen


def test_the_churn_guard_s_decline_names_itself_once(tmp_path):
    """The pick's churn guard refusing is a designed verdict, and its
    decline was the silent one: no event, no tried-mark, the pick
    asked again every round — while the no-owner decline beside it
    names itself and is marked."""
    u0, u1 = _unit(0, SPAN0), _unit(1, SPAN1)
    accepted = [(u0, _weave(u0)), (u1, _weave(u1))]
    orch, seen = _orch(tmp_path, passes_when="never")
    orch._side_pick_churn_ok = lambda path: False
    for _round in range(2):
        orch._whole_file_repair(
            PATH, accepted, ORIGINAL, [_failure(4)], deterministic_only=True)
    declined = _events(orch, "side_pick_declined")
    assert [e["reason"] for e in declined] == ["churn_guard"]
    assert _events(orch, "side_pick_applied") == []
    # the guard's refusal never reached the gate: no side swap was offered
    assert "a\nW0-cur\nb\nW1-cur\nc\n" not in seen
    assert "a\nW0-rep\nb\nW1-rep\nc\n" not in seen


def test_a_whole_file_unit_owns_its_failures(tmp_path):
    """One whole-file unit IS the file: an unattributed line still leaves
    nothing else to blame, and the pick takes the side's file."""
    unit = ConflictUnit(
        session_id="s", step_index=1, path=PATH, language="python",
        conflict_type="AA", unit_id="src/f.py:whole", unit_kind="whole_file",
        base=ConflictSide(label="BASE", text=""),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text="def f():\n    return 1\n"),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text="def f():\n    return 1\n"),
        original_worktree_text="def f():\nreturn 1\n", marker_span=None,
        structural_metadata={})
    broken = CandidateResolution(
        candidate_id="b", unit_id=unit.unit_id, model_name="m", prompt_version="v",
        resolved_text="def f():\nreturn 1\n", provenance="plain_llm")
    good = "def f():\n    return 1\n"
    orch, _seen = _orch(tmp_path, passes_when=good)
    got = orch._whole_file_repair(
        PATH, [(unit, broken)], unit.original_worktree_text, [_failure(2)],
        deterministic_only=True)
    assert got is not None and got[0][1].resolved_text == good
    ev, = _events(orch, "side_pick_applied")
    assert ev["owner_unit"] == unit.unit_id


def test_the_pick_allows_an_empty_side_on_a_marker_span_owner(tmp_path):
    """php-history-0029: when the owning marker unit's current side is a
    within-file block deletion (''), scoping side-pick to [_sp_owner_unit]
    must still offer that empty side rather than dropping it as a whole-file
    delete, while preserving every other unit's accepted resolution."""
    orig = ("a\n<<<<<<< A\n=======\nint dup;\n>>>>>>> B\n"
            "b\n<<<<<<< A\nW1-cur\n=======\nW1-rep\n>>>>>>> B\nc\n")
    u0 = ConflictUnit(
        session_id="s", step_index=1, path=PATH, language="c",
        conflict_type="UU", unit_id="src/f.c:1:0", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text="int dup;\n"),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=""),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text="int dup;\n"),
        original_worktree_text=orig, marker_span=(1, 4),
        structural_metadata={})
    u1 = ConflictUnit(
        session_id="s", step_index=1, path=PATH, language="c",
        conflict_type="UU", unit_id="src/f.c:1:1", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=""),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text="W1-cur\n"),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text="W1-rep\n"),
        original_worktree_text=orig, marker_span=(6, 10),
        structural_metadata={})
    broken0 = CandidateResolution(
        candidate_id="src/f.c:1:0:structural", unit_id=u0.unit_id,
        model_name="structural", prompt_version="structural",
        resolved_text="int dup;\nint dup;\n", provenance="deterministic_structural")
    accepted = [(u0, broken0), (u1, _weave(u1))]
    # composed: a / int dup; / int dup; / b / 1-weave / c -> failure on line 2 (unit 0)
    want = "a\nb\n1-weave\nc\n"
    orch, seen = _orch(tmp_path, passes_when=want)
    got = orch._whole_file_repair(
        PATH, accepted, orig, [_failure(2)], deterministic_only=True)
    assert got is not None
    assert want in seen
    ev, = _events(orch, "side_pick_applied")
    assert ev["owner_unit"] == "src/f.c:1:0" and ev["side"] == "current"
    assert ev["units_overwritten"] == ["src/f.c:1:0"]


def test_the_pick_refuses_an_empty_full_file_splice(tmp_path):
    """If a single marker block spans the entire file and its side is empty,
    splicing it produces an empty buffer — side-pick must never offer an
    empty file to verify_file."""
    orig = "<<<<<<< A\n=======\nint x;\n>>>>>>> B\n"
    u0 = ConflictUnit(
        session_id="s", step_index=1, path=PATH, language="c",
        conflict_type="UU", unit_id="src/f.c:1:0", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text="int x;\n"),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=""),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text="int x;\n"),
        original_worktree_text=orig, marker_span=(0, 3),
        structural_metadata={})
    broken0 = CandidateResolution(
        candidate_id="b", unit_id=u0.unit_id, model_name="m", prompt_version="v",
        resolved_text="int x;\nint x;\n", provenance="plain_llm")
    orch, seen = _orch(tmp_path, passes_when="")
    orch._whole_file_repair(
        PATH, [(u0, broken0)], orig, [_failure(1)], deterministic_only=True)
    assert "" not in seen
    assert _events(orch, "side_pick_applied") == []
