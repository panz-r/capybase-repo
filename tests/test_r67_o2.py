"""Batch r67-o2 pins.

First pin: the triple-quote rung's derivation decline. The fixer the
rung calls answers None for two causes — the detection line is out of
range for this buffer, or no opener lives strictly before it — but the
rung labelled every None "no_opener_before_detection_line". The rung
family's own line-number trust rule says a diagnostic's line may have
been computed against a different buffer: the out-of-range case is
exactly that, and must not be journaled as if this buffer had been
scanned and found clean.
"""
from types import SimpleNamespace as NS

from capybase.conflict_model import (
    CandidateResolution,
    ConflictSide,
    ConflictUnit,
)
from capybase.orchestrator import Orchestrator

PATH = "a.py"
# Two code lines: a detection line of 30 can only come from a different
# buffer — this one has no line 30 to scan. The decline must name THAT.
CLEAN = "def f(x):\n    return 1\n"
FAILURE = (
    "a.py: SyntaxError: unterminated triple-quoted string literal "
    "(detected at line 30)")


class _Journal:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict]] = []

    def emit(self, name, payload=None, **kw):
        self.events.append((name, dict(payload or {})))


def _orch():
    orch = object.__new__(Orchestrator)
    orch.journal = _Journal()
    orch.step = 1
    orch.config = NS(
        model=NS(context_window=0),
        policy=NS(max_whole_file_repair_seconds=0),
        future=NS(enable_micro_cegis=False),
    )
    orch.git = NS(repo="/var/tmp/capy-fixes-r67o2-pin-repo")
    orch.verification = NS(verify_file=lambda *a, **k: NS(
        passed=False, hard_failures=[NS(message="syntax error")]))
    orch._write_worktree_only = lambda *a, **k: None
    return orch


def test_triple_quote_decline_names_an_out_of_range_detection_line():
    """The detection line sits beyond the buffer: the decline row names
    the out-of-range cause, not a clean scan that found no opener."""
    orch = _orch()
    unit = ConflictUnit(
        session_id="s", step_index=1, path=PATH, language="python",
        conflict_type="UU", unit_id=f"{PATH}:1:0", unit_kind="whole_file",
        marker_span=None,
        base=ConflictSide(label="BASE", text=""),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=CLEAN),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=CLEAN),
        original_worktree_text=CLEAN, structural_metadata={})
    cand = CandidateResolution(
        candidate_id="c1", unit_id=unit.unit_id, model_name="m",
        prompt_version="v", resolved_text=CLEAN)
    out = orch._whole_file_repair(
        PATH, [(unit, cand)], CLEAN,
        [NS(validator="syntax", message=FAILURE, detail={})],
        deterministic_only=True)
    assert out is None
    declines = [p for n, p in orch.journal.events
                if n == "triple_quote_declined"]
    assert declines, "no decline row for the out-of-range detection line"
    # THE PIN: the row names the real cause.
    assert any(
        p.get("line") == 30
        and p.get("reason") == "detection_line_out_of_range"
        for p in declines), declines
