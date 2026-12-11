"""The whole-side-repair rung's clean take must record its landing.

_takeover_land's contract is the resurrection law at EVERY takeover
landing: a clean take records the path for the end-of-rebase scan. The
true-side portfolio and the side-takeover rescue record it; the
whole-side-repair rung pre-committed the resurrection check and
returned its take WITHOUT the record — a takeover it landed then
stopped the rebase where its siblings only warn (the scan downgrades a
flagged path from stop to warn only when every flagged path is in the
map). Synthetic stages; no real project's text.
"""

from __future__ import annotations

from types import SimpleNamespace

_V_BASE = "".join(f"base line {i}\n" for i in range(50))
# stock stages: single-line edits, no >=3-line deletion either way —
# a clean take by the resurrection instrument's own bar
_V_CUR = _V_BASE.replace("base line 3\n", "cur line 3\n")
_V_REP = _V_BASE.replace("base line 7\n", "rep line 7\n")


def _wsr_orch():
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from test_whole_side_repair import _FakeGit, _PassVer, _ScriptedEngine
    from capybase.orchestrator import Orchestrator

    orch = object.__new__(Orchestrator)
    orch.resolution_engine = _ScriptedEngine(
        ['{"verdict": "superseded", "confidence": 0.95,'
         ' "reason": "cosmetic"}'])
    orch.journal = SimpleNamespace(
        events=[],
        emit=lambda ev, p, **k: orch.journal.events.append((ev, p)),
    )
    orch.step = 1
    orch.git = _FakeGit({1: _V_BASE, 2: _V_CUR, 3: _V_REP})
    orch.verification = _PassVer(ok_texts={_V_REP})
    orch.config = SimpleNamespace(
        future=SimpleNamespace(enable_whole_side_repair_rung=True))
    writes: list = []
    orch._write_worktree_only = (
        lambda path, buffer, *, accepted=None: writes.append(buffer))
    orch._writes = writes
    return orch


def _units():
    from capybase.conflict_model import ConflictSide, ConflictUnit
    return [ConflictUnit(
        session_id="s", step_index=1, path="f.c", language="c",
        unit_id="f.c:0:0", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=_V_BASE),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=_V_CUR),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=_V_REP),
        original_worktree_text=_V_BASE,
        marker_span=(0, 1),
    )]


def test_wsr_clean_take_records_the_path():
    orch = _wsr_orch()
    out = orch._try_whole_side_repair_rung(
        "f.c", "c", _V_BASE, _units(), _V_BASE, wall_deadline=None)
    assert out is not None and out[1] == _V_REP
    landed = getattr(orch, "_takeover_landed_paths", None)
    assert landed is not None, "the landing never recorded the path"
    assert landed.get("f.c") == "replayed"
