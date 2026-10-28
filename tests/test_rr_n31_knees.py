"""RR-N-31 leg 1: the ONE knee law for the per-file retry budget.

Phase 1's D3 fix (>40→0, >12→1) and Phase 2's per-file refresh had
drifted apart — the refresh recomputed the RETIRED >20→0 / >5→1
knees, so a 13-20-unit file silently dropped to 0 retries in Phase 2
(and 6-12-unit files to 1). Both phases now call the same helper;
these pins hold the law and the wiring.
"""

from __future__ import annotations

import inspect


def test_rr_n31_the_one_knee_law():
    from capybase.orchestrator import _file_retry_knees
    assert _file_retry_knees(78) == 0       # the wall-time class
    assert _file_retry_knees(41) == 0
    assert _file_retry_knees(40) == 1
    assert _file_retry_knees(13) == 1
    assert _file_retry_knees(12) is None    # the config default
    assert _file_retry_knees(6) is None     # the D3 starvation class
    assert _file_retry_knees(1) is None


def test_rr_n31_both_phases_call_the_helper():
    """The drift is structurally impossible: Phase 1's budget and
    Phase 2's per-file refresh both compute through _file_retry_knees
    (pre-fix the refresh carried its own copy of the OLD knees)."""
    import capybase.orchestrator as orch
    src = inspect.getsource(orch)
    assert src.count("_file_retry_knees(len(units))") == 2, (
        "both the Phase-1 budget and the Phase-2 refresh must call "
        "the shared knee law")
