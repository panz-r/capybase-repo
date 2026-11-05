"""R38-F1 — the wholesale side-take's resurrection pre-commit.

TRIAL-R38's sqlite-0011 forensics: the side-takeover rescue swapped a
0.994-sim buffer for the only BUILDING side (0.72, replayed) — a take
that resurrected 4 lines the current side deleted — and the
end-of-rebase resurrection stop then refused to ship the swap, so the
escalation carried the least-similar buffer. Both takeover seats (the
side-takeover rescue and the whole-side-repair rung) now pre-commit
the pure path-local resurrection instrument and DECLINE the take,
leaving the pre-take state in the repair stack's hands.

Victim pins stash-verified RED pre-fix on the one-file stash
(orchestrator.py); controls green both sides.
"""
from __future__ import annotations

from types import SimpleNamespace

# the sqlite-0011 shape: current DELETED a 4-line base block (lines
# 10-13); replayed keeps it — a wholesale replayed take resurrects it.
_V_BASE = "".join(f"base line {i}\n" for i in range(50))
_DELETED_BLOCK = "".join(f"base line {i}\n" for i in range(10, 14))
_V_CUR = _V_BASE.replace(_DELETED_BLOCK, "").replace(
    "base line 3\n", "cur line 3\n")
_V_REP = _V_BASE.replace("base line 7\n", "rep line 7\n")


def _takeover_orch(ver, stages):
    """A side-takeover stub in the test_side_takeover_rescue shape,
    with custom stage texts."""
    from tests.test_side_takeover_rescue import _FakeGit, _PassVer
    from capybase.orchestrator import Orchestrator
    orch = object.__new__(Orchestrator)
    orch.resolution_engine = None
    orch.journal = SimpleNamespace(
        events=[],
        emit=lambda ev, p, **k: orch.journal.events.append((ev, p)),
    )
    orch.step = 1
    orch.git = _FakeGit(stages)
    orch.verification = ver or _PassVer(ok_texts=set())
    orch.config = SimpleNamespace(
        future=SimpleNamespace(enable_side_takeover_rescue=True))
    writes: list = []
    orch._write_worktree_only = (
        lambda path, buffer, *, accepted=None: writes.append(buffer))
    orch._writes = writes
    return orch


def _takeover_args(orch, original):
    from tests.test_side_takeover_rescue import _args
    from capybase.conflict_model import ConflictSide, ConflictUnit
    unit = ConflictUnit(
        session_id="s", step_index=1, path="f.c", language="c",
        unit_id="f.c:0:0", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=_V_BASE),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE",
                             text=_V_CUR),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=_V_REP),
        original_worktree_text=original, marker_span=(0, 4))
    return ("f.c", "c", original, [unit], original)


def test_r38f1_takeover_declines_a_resurrecting_take():
    """R38-F1 (fails pre-fix): only the replayed side builds, but its
    wholesale take resurrects the 4-line block current deleted — the
    take DECLINES (journaled), the worktree restores the pre-probe
    text, and None returns so the repair stack keeps the near-answer.
    The sqlite-0011 ordering, closed at the seat."""
    from tests.test_side_takeover_rescue import _PassVer
    orch = _takeover_orch(_PassVer(ok_texts={_V_REP}),
                          {1: _V_BASE, 2: _V_CUR, 3: _V_REP})
    out = orch._try_side_takeover_rescue(
        *_takeover_args(orch, _V_BASE))
    assert out is None
    decl = [p for e, p in orch.journal.events
            if e == "side_takeover_rescue_declined"]
    assert decl and decl[-1]["reason"] == "take_resurrects_deleted_content"
    assert decl[-1]["side"] == "replayed" and decl[-1]["lines"] >= 4
    assert orch._writes[-1] == _V_BASE       # restored, not the take


def test_r38f1_takeover_takes_clean_sides():
    """R38-F1 controls (green both sides): a replayed take with NO
    resurrection (the stock near-symmetric single-line churn) and a
    current take both land exactly as before — the veto is a
    content-undo signal, not an era vote (every rebase takes replayed
    content against current-leaning era votes by design)."""
    from tests.test_side_takeover_rescue import _PassVer
    # stock stages: single-line edits, no >=3-line deletion either way
    orch = _takeover_orch(_PassVer(ok_texts={_V_REP}),
                          {1: _V_BASE, 2: _V_BASE.replace(
                              "base line 3\n", "cur line 3\n"),
                           3: _V_REP})
    out = orch._try_side_takeover_rescue(*_takeover_args(
        orch, _V_BASE))
    assert out is not None and out[1] == _V_REP
    # a current take cannot resurrect wrt current by construction
    orch2 = _takeover_orch(_PassVer(ok_texts={_V_CUR}),
                           {1: _V_BASE, 2: _V_CUR, 3: _V_REP})
    out2 = orch2._try_side_takeover_rescue(*_takeover_args(
        orch2, _V_BASE))
    assert out2 is not None and out2[1] == _V_CUR


def test_r38f1_wsr_twin_declines_a_resurrecting_take():
    """R38-F1's twin leg (fails pre-fix): the whole-side-repair rung's
    single-compiling-side swap (adjudicated 'superseded') declines the
    same way when the take resurrects current-deleted content."""
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from test_whole_side_repair import (
        _FakeGit, _PassVer, _ScriptedEngine, _units,
    )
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
    original = _V_BASE
    out = orch._try_whole_side_repair_rung(
        "f.c", "c", original, _units(), original,
        wall_deadline=None)
    assert out is None
    decl = [p for e, p in orch.journal.events
            if e == "whole_side_repair_declined"]
    assert decl and decl[-1]["reason"] == "take_resurrects_deleted_content"
    assert orch._writes[-1] == original


def test_r38f1_the_pure_instrument_on_the_sqlite_arithmetic():
    """The helper (the module-level law, pin-callable): fires on the
    crafted 4-line resurrection, silent when current deleted nothing
    (near-symmetric) and when the take IS current's own text."""
    from capybase.orchestrator import _takeover_resurrection_blocks

    class _Cfg:
        config = SimpleNamespace(validation=SimpleNamespace(
            resurrection_min_block_lines=3,
            resurrection_min_similarity=0.85))
    blocks = _takeover_resurrection_blocks(
        _Cfg, _V_BASE, _V_CUR, _V_REP)
    assert blocks and blocks[0].result_line_count >= 4
    assert _takeover_resurrection_blocks(
        _Cfg, _V_BASE, _V_BASE, _V_REP) == []      # nothing deleted
    assert _takeover_resurrection_blocks(
        _Cfg, _V_BASE, _V_CUR, _V_CUR) == []       # take == current
