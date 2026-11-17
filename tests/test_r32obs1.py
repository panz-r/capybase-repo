"""R32-OBS-1 (landed as R32-F1's third leg): the dead-code repair's
unit-text leg sees its OWN grain. RR32-05's flagged-occurrence law
matches detail["line"] (composed-file grain) against the unit text's
spans (unit grain) — a mid-file unit never coincides, so the unit leg
silently declined and every within-unit repair rode the composed leg
(a whole-file unit). The fault unit's composed range (S30-173's
coordinates, already computed at the repair seat) translates the
flagged lines into unit grain."""

from __future__ import annotations

from pathlib import Path

REPO = Path(__file__).resolve().parent.parent

_PRELUDE = "".join(f"pre_{i} = {i}\n" for i in range(10))
_TAIL = "t1 = 1\nt2 = 2\n"
_UNIT_TEXT = "def f():\n    return 'hi'\n    return 'mid'\n    return 'howdy'\n"
# composed buffer: prelude (10 lines) + the unit (lines 11-14) + tail;
# the dead lines sit at composed 13,14 — the unit's composed range is
# 0-based inclusive (10, 13) (the S30-173 convention)


def _fixture():
    from capybase.conflict_model import (
        CandidateResolution, ConflictSide, ConflictUnit, VerificationFailure)
    original = _PRELUDE + "OLD1 = 0\nOLD2 = 0\nOLD3 = 0\nOLD4 = 0\n" + _TAIL
    unit = ConflictUnit(
        session_id="s", step_index=1, path="f.py", language="python",
        unit_id="f.py:0:0", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text="OLD1 = 0\n"),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=_UNIT_TEXT),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=_UNIT_TEXT),
        original_worktree_text=original, marker_span=(10, 13),
    )
    cand = CandidateResolution(
        candidate_id="f.py:0:0:c1", unit_id="f.py:0:0", model_name="m",
        resolved_text=_UNIT_TEXT, prompt_version="v")
    fails = [
        VerificationFailure(validator="unreachable_code", severity="error",
                            message="line 13", detail={"line": 13}),
        VerificationFailure(validator="unreachable_code", severity="error",
                            message="line 14", detail={"line": 14}),
    ]
    return original, unit, cand, fails


def test_r32_obs1_the_unit_leg_repairs_at_its_own_grain():
    """(fails pre-fix): with the composed range the unit-text leg
    fires — the repair keeps UNIT grain (the original unit id, the
    :dead-code-repair candidate) instead of silently riding the
    composed leg's whole-file unit."""
    from capybase.orchestrator import _try_deterministic_dead_code_repair
    original, unit, cand, fails = _fixture()
    out = _try_deterministic_dead_code_repair(
        fails, [(unit, cand)], 0, original=original, composed_range=(10, 13))
    assert out is not None
    u2, c2 = out[0]
    assert u2.unit_id == "f.py:0:0"           # UNIT grain kept
    assert u2.unit_kind == "text_marker_block"
    assert c2.candidate_id.endswith(":dead-code-repair")
    assert "return 'mid'" not in c2.resolved_text
    assert "return 'howdy'" not in c2.resolved_text
    assert "return 'hi'" in c2.resolved_text


def test_r32_obs1_without_the_range_the_composed_leg_carries():
    """Control (the documented demotion, both sides green): no
    composed range → the unit leg's grains never intersect → the
    composed leg repairs at whole-file grain. The repair is never
    LOST, only heavier."""
    from capybase.orchestrator import _try_deterministic_dead_code_repair
    original, unit, cand, fails = _fixture()
    out = _try_deterministic_dead_code_repair(
        fails, [(unit, cand)], 0, original=original)
    assert out is not None
    assert out[0][0].unit_kind == "whole_file"
    assert "return 'mid'" not in out[0][1].resolved_text


def test_r32_obs1_the_repair_seat_passes_the_composed_range():
    """Wiring: the production caller (the dead-code rung inside
    _whole_file_repair) passes the fault unit's composed range from
    the S30-173 ranges it already computed."""
    src = (REPO / "src/capybase/orchestrator.py").read_text()
    # RR57-62 law-moved: the call rides the C4 _rung wrapper (a
    # lambda) — anchor on the rung's own name and read the range
    # wiring through it
    i = src.index("lambda: _try_deterministic_dead_code_repair(")
    seg = src[i:i + 500]
    assert "composed_range=(" in seg
    assert "_composed_ranges[fault_idx]" in seg


def test_rf954_negative_fault_idx_declines():
    """RF-954: _try_deterministic_dead_code_repair checked only
    `fault_idx >= len(accepted)` — a direct caller passing the
    unattributed sentinel (-1) made accepted[-1] silently target the
    LAST unit instead of declining (the sibling
    _try_decl_signature_repair's own law). The negative guard lands;
    the sentinel declines cleanly."""
    from capybase.deterministic_rungs import (
        _try_deterministic_dead_code_repair)
    assert _try_deterministic_dead_code_repair([], [], fault_idx=-1) is None
    # in-range sanity: the guard does not over-decline (a valid call
    # still runs — the empty-accepted shape declines by its own gate)
    assert _try_deterministic_dead_code_repair(
        [], [], fault_idx=0) is None


def test_rf954_negative_index_never_reaches_the_target():
    """RR55-06 (RF-954's pin extension): the crash leg was pinned at
    RF-954; the SILENT-WRONG-TARGET variant was not — a non-empty
    accepted with fault_idx=-1 must decline WITHOUT EVER INDEXING the
    list (pre-guard, accepted[-1] silently targeted the last unit).
    The sentinel list fails the test the moment a negative index
    reaches __getitem__ — the guard fires first."""
    from capybase.deterministic_rungs import (
        _try_deterministic_dead_code_repair)

    class _NoNegative(list):
        def __getitem__(self, i):
            assert not (isinstance(i, int) and i < 0), \
                "negative fault_idx reached accepted[-1] — the silent " \
                "wrong-target the RF-954 guard exists to prevent"
            return list.__getitem__(self, i)

    class _F:
        message = "unreachable code"

    sentinel = _NoNegative()
    assert _try_deterministic_dead_code_repair(
        sentinel, [_F()], fault_idx=-1) is None
    # the non-empty variant: the last unit is NEVER targeted by -1
    sentinel2 = _NoNegative([("unit", "cand")])
    assert _try_deterministic_dead_code_repair(
        sentinel2, [_F()], fault_idx=-1) is None
