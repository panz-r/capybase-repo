"""The triple-quote repair rung journals every derivation decline.

The rung's sibling rungs (the mismatched-closer, the unterminated
string, the seam delimiter) each emit a decline event when their
derivation finds nothing to fix in the assembly. When the triple-quote
derivation (``_python_triple_quote_fix``) returns None for a DETECTED
line — no opener lives before the detection line — the rung must
journal the decline the same way, not fall out silently.
"""
from types import SimpleNamespace as NS

from capybase.conflict_model import (
    CandidateResolution,
    ConflictSide,
    ConflictUnit,
)
from capybase.orchestrator import Orchestrator

PATH = "a.py"
# A clean assembly: the diagnostic claims an unterminated triple-quoted
# string at line 3, the assembly carries no opener at all, so the
# derivation has nothing to fix and must decline on the record.
CLEAN = "def f(x):\n    return 1\n"
FAILURE = (
    "a.py: SyntaxError: unterminated triple-quoted string literal "
    "(detected at line 3)")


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
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=CLEAN),
        replayed=ConflictSide(
            label="REPLAYED_COMMIT_SIDE", text=CLEAN),
        original_worktree_text=CLEAN, structural_metadata={})


def _orch():
    orch = object.__new__(Orchestrator)
    orch.journal = _Journal()
    orch.step = 1
    orch.config = NS(
        model=NS(context_window=0),
        policy=NS(max_whole_file_repair_seconds=0),
        future=NS(enable_micro_cegis=False),
    )
    orch.git = NS(repo="/var/tmp/capy-fixes-r66-unreachable-repo")
    orch.verification = NS(verify_file=lambda *a, **k: NS(
        passed=False, hard_failures=[NS(message="syntax error")]))
    orch._write_worktree_only = lambda *a, **k: None
    return orch


def _declines(orch, name):
    return [p for n, p in orch.journal.events if n == name]


def test_no_opener_declines_on_the_record():
    """The derivation finds no opener before the detected line: the
    rung journals the decline with the reason and the line."""
    orch = _orch()
    unit = _unit()
    cand = CandidateResolution(
        candidate_id="c1", unit_id=unit.unit_id, model_name="m",
        prompt_version="v", resolved_text=CLEAN)
    out = orch._whole_file_repair(
        PATH, [(unit, cand)], CLEAN,
        [NS(validator="syntax", message=FAILURE, detail={})],
        deterministic_only=True)
    assert out is None
    declines = _declines(orch, "triple_quote_declined")
    assert declines, (
        "the triple-quote rung fell out of a detected line with no "
        f"decline event at all; events: "
        f"{[n for n, _ in orch.journal.events]}")
    assert any(p.get("line") == 3 and p.get("reason") for p in declines)
