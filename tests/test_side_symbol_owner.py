"""A diagnostic no composed range holds can still be a unit's own.

libuv-history-0011: a header's current-only take dropped an enum constant
the replayed side adds; its use in another translation unit failed the build
(``src/unix/loop.c:204:18: error: '…' undeclared``), and the repair seed
dropped the diagnostic as out of region — line 204 against the header
unit's composed range, a line number in another file's coordinates. No
model round was given to the unit whose side carries the symbol. The
fixtures are synthetic code of the same shape.
"""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from capybase.config import Config
from capybase.conflict_model import (
    CandidateResolution,
    ConflictSide,
    ConflictUnit,
    VerificationResult,
)
from capybase.orchestrator import Orchestrator
from capybase.unit_outcomes import UnitOutcome
from capybase.verification import VerificationFailure

PATH = "src/unix/internal.h"
CUR = "/* loop flags */\nenum {\n  UV_LOOP_BLOCK_SIGNAL = 1,\n};\n"
REP = ("/* loop flags */\nenum {\n  UV_LOOP_BLOCK_SIGNAL = 1,\n"
       "  UV_LOOP_BLOCK_SIGPROF = 2,\n};\n")
# the block alone: the opener at line 1, the closer at line 12
ORIGINAL = ("#ifndef INTERNAL_H\n<<<<<<< HEAD\n" + CUR + "=======\n" + REP
            + ">>>>>>> pick\n#endif\n")
# the same block, then a second one whose lines are 14 to 18
TWO_UNITS = ORIGINAL + "<<<<<<< HEAD\nint a;\n=======\nint b;\n>>>>>>> pick\n"
HEADER_SPAN = (1, 12)
TAIL_SPAN = (14, 18)
UNDECLARED = ("src/unix/loop.c:204:18: error: 'UV_LOOP_BLOCK_SIGPROF' "
              "undeclared (first use in this function); did you mean "
              "'UV_LOOP_BLOCK_SIGNAL'?")


def _unit(span, cur, rep, uid, original) -> ConflictUnit:
    return ConflictUnit(
        session_id="s", step_index=1, path=PATH, language="c",
        conflict_type="UU", unit_id=uid, unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=""),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=cur),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=rep),
        original_worktree_text=original, marker_span=span,
        structural_metadata={},
    )


def _header_unit(cur=CUR, rep=REP, original=ORIGINAL) -> ConflictUnit:
    return _unit(HEADER_SPAN, cur, rep, f"{PATH}:1:0", original)


def _cand(unit, text, provenance="deterministic_source_current_only"):
    return CandidateResolution(
        candidate_id=f"{unit.unit_id}:take", unit_id=unit.unit_id,
        model_name="m", prompt_version="v", resolved_text=text,
        provenance=provenance)


def _failure(message=UNDECLARED) -> VerificationFailure:
    return VerificationFailure(
        validator="syntax", severity="error", message=message,
        detail={"source": "whole_file_build"})


def _orch(tmp_path: Path) -> Orchestrator:
    from tests.conftest import git
    repo = tmp_path / "r"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    orch = Orchestrator(Config(), repo=str(repo), resolution_engine=None)
    # no deterministic repair verifies here: every rung declines, and the
    # routing under test is the one that decides
    orch.verification = SimpleNamespace(
        verify_file=lambda *a, **kw: VerificationResult(
            candidate_id="x", unit_id="x", passed=False,
            hard_failures=[_failure()]))
    return orch


def _events(orch, name):
    return [e.payload for e in orch.journal.read_events() if e.event_type == name]


def _asked(orch, answer):
    """``fake_resolve`` for the unit re-resolve: records the seed it is
    handed and returns ``answer``."""
    seen: list[str] = []

    def fake_resolve(unit, seed_failures=None, **kw):
        seen.extend(getattr(f, "message", "") or str(f)
                    for f in (seed_failures or ()))
        return UnitOutcome(unit=unit, accepted=_cand(unit, answer))
    return seen, fake_resolve


def test_the_diagnostic_reaches_the_unit_whose_side_carries_the_symbol(tmp_path):
    orch = _orch(tmp_path)
    unit = _header_unit()
    seen, fake = _asked(orch, REP)
    orch._resolve_unit = fake

    got = orch._whole_file_repair(
        PATH, [(unit, _cand(unit, CUR))], ORIGINAL, [_failure()],
        deterministic_only=False)
    assert any("'UV_LOOP_BLOCK_SIGPROF' undeclared" in m for m in seen), seen
    assert got is not None and got[0][1].resolved_text == REP
    (owner,) = _events(orch, "repair_symbol_owner")
    assert owner["unit"] == unit.unit_id
    assert owner["symbols"] == ["UV_LOOP_BLOCK_SIGPROF"]
    # the failure is the unit's: neither declined as out of region nor
    # latched as the context's
    assert _events(orch, "repair_seed_declined") == []
    assert _events(orch, "context_failure_detected") == []


def test_the_carrier_is_asked_when_no_range_holds_the_line(tmp_path):
    """Two units in the file and the line in neither: the one whose side
    carries the symbol, not the last one the fallback picks."""
    orch = _orch(tmp_path)
    first = _header_unit(original=TWO_UNITS)
    last = _unit(TAIL_SPAN, "int a;\n", "int b;\n", f"{PATH}:1:1", TWO_UNITS)
    seen, fake = _asked(orch, REP)
    asked: list = []
    inner = fake

    def recording(unit, seed_failures=None, **kw):
        asked.append(unit.unit_id)
        return inner(unit, seed_failures=seed_failures, **kw)
    orch._resolve_unit = recording

    orch._whole_file_repair(
        PATH, [(first, _cand(first, CUR)), (last, _cand(last, "int a;\n"))],
        TWO_UNITS, [_failure()], deterministic_only=False)
    assert asked == [first.unit_id]
    assert any("'UV_LOOP_BLOCK_SIGPROF' undeclared" in m for m in seen)


def test_a_symbol_no_side_carries_stays_the_contexts(tmp_path):
    """The mis-seed the seed routing exists to prevent (duckdb-0002: the
    model protested a symbol 'not present in the conflict'): a diagnostic
    whose symbol no side carries is dropped and latched as before."""
    orch = _orch(tmp_path)
    unit = _header_unit(cur=CUR, rep=CUR)
    seen, fake = _asked(orch, REP)
    orch._resolve_unit = fake

    got = orch._whole_file_repair(
        PATH, [(unit, _cand(unit, CUR))], ORIGINAL, [_failure()],
        deterministic_only=False)
    assert got is None and seen == []
    (declined,) = _events(orch, "repair_seed_declined")
    assert declined["reason"] == "out_of_region_failures"
    (latched,) = _events(orch, "context_failure_detected")
    assert latched["error_lines"] == [204]
    assert _events(orch, "repair_symbol_owner") == []


def test_the_compilers_suggestion_is_not_the_missing_symbol(tmp_path):
    """The diagnostic also names a symbol both sides carry — the one the
    compiler suggests. The symbol the merge lacks is the one that was
    reported; a side carrying the suggestion is no carrier."""
    orch = _orch(tmp_path)
    unit = _header_unit(cur=CUR, rep=CUR)     # both carry UV_LOOP_BLOCK_SIGNAL
    seen, fake = _asked(orch, REP)
    orch._resolve_unit = fake

    got = orch._whole_file_repair(
        PATH, [(unit, _cand(unit, CUR))], ORIGINAL,
        [_failure(UNDECLARED.replace("UV_LOOP_BLOCK_SIGPROF", "UV_LOOP_BLOCK_NEVER"))],
        deterministic_only=False)
    assert got is None and seen == []
    assert _events(orch, "repair_symbol_owner") == []


def test_an_in_range_line_keeps_its_unit_whatever_the_sides_carry(tmp_path):
    """A line a unit's composed range holds is that unit's by line, as
    before: the symbol test only decides what no range holds."""
    from capybase.cross_unit import _side_symbol_carriers
    first = _unit(TAIL_SPAN, "int a;\n", "int b;\n", f"{PATH}:1:1", TWO_UNITS)
    last = _header_unit(original=TWO_UNITS)
    # the line the first unit's composed range holds, read off the splice
    from capybase.adapters.parsers import splice_all_resolutions_with_ranges
    _, entries = splice_all_resolutions_with_ranges(
        TWO_UNITS, [(TAIL_SPAN, "int b;\n"), (HEADER_SPAN, "int old;\n")])
    tail_range = next(r for sp, r in entries if sp == TAIL_SPAN)
    inside = _failure(f"src/unix/loop.c:{tail_range[0] + 1}:1: error: "
                      "'UV_LOOP_BLOCK_SIGPROF' undeclared")
    assert _side_symbol_carriers([inside], [(first, None), (last, None)], "c") == [
        (inside, [1], ["UV_LOOP_BLOCK_SIGPROF"])]
    orch = _orch(tmp_path)
    asked: list = []
    seen, fake = _asked(orch, REP)

    def recording(unit, seed_failures=None, **kw):
        asked.append(unit.unit_id)
        return fake(unit, seed_failures=seed_failures, **kw)
    orch._resolve_unit = recording
    orch._whole_file_repair(
        PATH, [(first, _cand(first, "int b;\n")), (last, _cand(last, "int old;\n"))],
        TWO_UNITS, [inside], deterministic_only=False)
    assert asked == [first.unit_id]
    assert _events(orch, "repair_symbol_owner") == []
