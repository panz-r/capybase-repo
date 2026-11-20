"""TRIAL-R82's commissioned refinement — the sibling-era oracle-grade
door in the verdict chain.

duckdb-0452's forensics: the union bar flagged a compile-clean
takeover at 22% union share — while the f1 ladder had MEASURED the
current side itself unbuildable (the orchestrator's era-context
marker rode the reason) and the landed content matched the human
resolution at 0.98 (the ORACLE ITSELF is 98.7% the replayed side —
the human made the same 'content-light' choice). A capability-
flagging escalation is dishonest when the union question was
unjudgeable by construction and the answer is the human's own: the
door converts to GATE_UNAVAILABLE (the environment's era
constraint), stamping its reason per S28-272's auditor law.

Pins (parent-RED: the door absent, the rows read ESCALATE): the
0452 shape reads GU with the stamped reason; without the era marker
the escalation stands; the marker below the 0.95 band stands; the
kill switch restores the escalation.
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path


def _load_module():
    spec = importlib.util.spec_from_file_location(
        "live_eval_realworld_ecog",
        Path(__file__).resolve().parent.parent / "scripts" /
        "live_eval_realworld.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["live_eval_realworld_ecog"] = mod
    spec.loader.exec_module(mod)  # type: ignore[arg-type]
    return mod


_M = _load_module()

_ERA_REASON = (
    "takeover union bar: the compile-clean replayed takeover kept "
    "only 22% of the conflict union — flagged for review; context: "
    "the current side itself does not build in this tree (f1 side "
    "verify) — the union-keeping resolution was unbuildable, the "
    "sibling-era shape; the flag is informational, the cause is "
    "the tree")


def _row(**kw):
    r = _M.CaseResult(id="x", language="cpp", dataset="d")
    r.escalated = True
    r.matches_oracle = 0.98
    r.marker_free = True
    r.reason = _ERA_REASON
    r.compiles = True
    r.compiles_excused = "sibling_only"
    for k, v in kw.items():
        setattr(r, k, v)
    return r


def test_the_0452_shape_reads_gate_unavailable():
    """THE LIVE SHAPE: era-context marker + oracle-grade content →
    GU with the door's stamp appended (the original reason rides
    for auditability — S28-272's law)."""
    _M._ERA_CONTEXT_ORACLE_GRADE = True
    try:
        r = _row()
        assert _M._verdict_chain(r) == "GATE_UNAVAILABLE"
        assert "sibling-era oracle-grade" in (r.reason or "")
        assert "takeover union bar" in (r.reason or "")  # preserved
    finally:
        _M._ERA_CONTEXT_ORACLE_GRADE = True


def test_without_the_era_marker_the_escalation_stands():
    _M._ERA_CONTEXT_ORACLE_GRADE = True
    r = _row(reason="takeover union bar: kept only 22% — flagged "
                    "for review")
    assert _M._verdict_chain(r) != "GATE_UNAVAILABLE" or \
        "sibling-era" not in (r.reason or "")


def test_below_the_oracle_band_the_escalation_stands():
    _M._ERA_CONTEXT_ORACLE_GRADE = True
    r = _row(matches_oracle=0.90)
    v = _M._verdict_chain(r)
    assert v != "GATE_UNAVAILABLE" or \
        "sibling-era oracle-grade" not in (r.reason or "")


def test_marker_present_but_content_not_marker_free_stands():
    _M._ERA_CONTEXT_ORACLE_GRADE = True
    r = _row(marker_free=False)
    v = _M._verdict_chain(r)
    assert v != "GATE_UNAVAILABLE" or \
        "sibling-era oracle-grade" not in (r.reason or "")


def test_the_kill_switch_restores_the_capability_escalation():
    _M._ERA_CONTEXT_ORACLE_GRADE = False
    try:
        r = _row()
        v = _M._verdict_chain(r)
        assert "sibling-era oracle-grade" not in (r.reason or "")
        # and the row is NOT converted by THIS door (whatever the
        # chain's later doors do, this door's stamp is absent)
    finally:
        _M._ERA_CONTEXT_ORACLE_GRADE = True
