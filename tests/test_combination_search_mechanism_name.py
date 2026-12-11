"""The combination search journals under ONE mechanism name.

The search's skip decline at the hard-band door names the mechanism by
its bracket spelling (``combination_search``); the search's own rows
inside the mechanism — the search-declined row and the accept record —
must carry the same name, or a count by either name is a partial class
of the same mechanism's engagements.
"""
from types import SimpleNamespace as NS

from capybase.conflict_model import (
    ConflictSide,
    ConflictUnit,
)
from capybase.orchestrator import Orchestrator

PATH = "cfg.py"
# A modification conflict: a non-empty base puts the shape out of the
# search's scope, so the search declines and journals its row.
BASE = "x = 1\n"
CUR = "x = 2\n"
REP = "x = 3\n"


class _Journal:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict]] = []

    def emit(self, name, payload=None, **kw):
        self.events.append((name, dict(payload or {})))


def _unit():
    return ConflictUnit(
        session_id="s", step_index=1, path=PATH, language="python",
        conflict_type="UU", unit_id=f"{PATH}:1:0",
        unit_kind="text_marker_block", marker_span=(0, 2),
        base=ConflictSide(label="BASE", text=BASE),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=CUR),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=REP),
        original_worktree_text=BASE + CUR + REP, structural_metadata={})


def test_the_search_declined_row_carries_the_bracket_name():
    orch = Orchestrator.__new__(Orchestrator)
    orch.journal = _Journal()
    orch.step = 1
    orch.config = NS(future=NS(
        sbcr_floor=0.6, sbcr_max_iterations=2000,
        sbcr_stagnation_limit=10, sbcr_max_time_seconds=15.0,
        sbcr_use_refined=True))
    out = orch._try_combination_search(_unit())
    assert out is None  # the search declined the modification conflict
    rows = [p for n, p in orch.journal.events
            if n == "resolution_attempt" and p.get("decision") == "skip"]
    assert rows, (
        "the search's decline left no resolution_attempt row; events: "
        f"{[n for n, _ in orch.journal.events]}")
    assert rows[0]["mechanism"] == "combination_search", (
        "the mechanism's own row spells the mechanism "
        f"{rows[0]['mechanism']!r} while its bracket spells "
        "'combination_search' — a count by either name is partial")
