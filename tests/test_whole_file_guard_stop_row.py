"""Every escalation that stops a unit routes through ``_stop_decision``.

The whole-file fragment guard is the choke point every model accept of
a whole-file unit crosses. When it declines a region-scale fragment it
escalates the outcome — and a unit stopped by the guard must leave the
same auditable ``stop_decision`` row every other escalation leaves, so
the audit layer records WHY it stopped. The guard's own decline event
and the outcome's reason text stay as they are; the row is the
auditable layer, not a behavior change.
"""
from types import SimpleNamespace as NS

from capybase.conflict_model import (
    CandidateResolution,
    ConflictSide,
    ConflictUnit,
)
from capybase.orchestrator import Orchestrator
from capybase.unit_outcomes import UnitOutcome

PATH = "wf.py"
SCALE = "\n".join(f"line_{i} = {i}" for i in range(60)) + "\n"
FRAGMENT = "kept = 1\n"


class _Journal:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict]] = []

    def emit(self, name, payload=None, **kw):
        self.events.append((name, dict(payload or {})))


def _unit():
    return ConflictUnit(
        session_id="s", step_index=1, path=PATH, language="python",
        conflict_type="UU", unit_id=f"{PATH}:1:0", unit_kind="whole_file",
        marker_span=None,
        base=ConflictSide(label="BASE", text=""),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=SCALE),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=SCALE),
        original_worktree_text=SCALE,
        structural_metadata={"whole_file_sides": {
            "current": SCALE, "replayed": SCALE}})


def test_the_guard_leaves_a_stop_decision_row():
    orch = Orchestrator.__new__(Orchestrator)
    orch.journal = _Journal()
    orch.step = 1
    orch.config = NS(policy=NS(whole_file_fragment_ratio=0.5))
    unit = _unit()
    cand = CandidateResolution(
        candidate_id="c1", unit_id=unit.unit_id, model_name="m",
        prompt_version="p", resolved_text=FRAGMENT)
    outcome = UnitOutcome(unit=unit)
    outcome.accepted = cand
    out = orch._guard_whole_file_outcome(unit, outcome)
    assert out.escalated is True
    assert out.accepted is None
    assert out.reason.startswith("whole-file fragment guard:")
    declines = [p for n, p in orch.journal.events
                if n == "whole_file_fragment_declined"]
    assert declines, "the guard's own decline event went missing"
    rows = [p for n, p in orch.journal.events if n == "stop_decision"]
    assert rows, (
        "the guard escalated a unit with no stop_decision row — the "
        f"audit layer never recorded why it stopped; events: "
        f"{[n for n, _ in orch.journal.events]}")
    assert rows[0]["stop"] is True and rows[0]["reason"]
