"""R75-IC1 — the churn-fallback evidence flip (duckdb-0020's catch:
FLAG-GRADUATED (RR51-13: default ON, fb081396)).

The live case (TRIAL-R75, ESCALATE, no-compile): the whole-file UU
conflict's Phase-2 tree build FAILED on the staged replayed-only
bytes (the tree's current-era .cpp companion — TableIndex /
ProjectionIndex — cannot compile against the replayed-era idx_t
signatures). Both whole-side probes then passed side-coherently, the
tier-2 adjudicator said "neither" at confidence 1.0 ("both sides
introduced non-overlapping functional changes"), every repair rung
lawfully declined — and the ChurnFallbackTakeover, selection-blind
to all of it, re-shipped the EXACT bytes that had already failed the
session's tree build (near-symmetric churn 9 vs 13 -> replayed).
The oracle keeps CURRENT's signatures plus REPLAYED's additions (a
weave no single side equals — REGISTERED, the 0012 family); but
CURRENT was the only tree-compatible single side in evidence.

Under CAPYBASE_CHURN_EVIDENCE_FLIP, when the fallback's chosen bytes
are byte-identical to a buffer that already failed a tree build this
session AND the other side passed the compile probe, the OTHER side
is taken instead (journal: churn_fallback_evidence_flip). Default
OFF keeps the standing churn law byte-identically.
"""
import json
import os
from types import SimpleNamespace as NS

import pytest

from capybase.orchestrator import _churn_evidence_flip


CASE = os.path.join(
    os.path.dirname(__file__), os.pardir, "extracted-testdata",
    "realworld", "duckdb-history-0020.json")


def _sides():
    with open(CASE) as fh:
        c = json.load(fh)
    return {"current": c["current"], "replayed": c["replayed"]}


def _orch(armed: bool, events: list, failed: dict | None):
    o = NS(config=NS(features=NS(churn_evidence_flip=armed)),
           journal=NS(emit=lambda name, payload, **kw:
                      events.append((name, payload))),
           step=1)
    if failed is not None:
        o._failed_tree_buffers = failed
    return o


def test_r75_ic1_flag_off_stays_silent():
    """RR51-13: graduated fb081396 (the zero-flags law) — default ON; the env kill switch off-hands it. The standing churn law is untouched — no flip, no
    event (the flag is the entire change)."""
    sides = _sides()
    events: list = []
    out = _churn_evidence_flip(
        _orch(False, events, {"/p": sides["replayed"]}),
        "/p", "replayed", sides["replayed"], sides,
        {"current": True, "replayed": True})
    assert out is None
    assert events == []


def test_r75_ic1_known_failed_bytes_flip_to_the_probe_clean_side():
    """THE LIVE SHAPE: the chosen side's bytes already failed a
    session tree build; the other side is probe-clean — the flip
    returns the other side and journals the evidence event."""
    sides = _sides()
    events: list = []
    out = _churn_evidence_flip(
        _orch(True, events, {"/p": sides["replayed"]}),
        "/p", "replayed", sides["replayed"], sides,
        {"current": True, "replayed": True})
    assert out == "current"
    assert [e[0] for e in events] == ["churn_fallback_evidence_flip"]
    payload = events[0][1]
    assert payload["from_side"] == "replayed"
    assert payload["to_side"] == "current"
    assert "tree build" in payload["evidence"]


def test_r75_ic1_unrecorded_or_different_bytes_do_not_flip():
    """No record for the path, or bytes that never failed — the
    fallback's choice stands (the flip needs exact-bytes evidence)."""
    sides = _sides()
    events: list = []
    # no record at all
    assert _churn_evidence_flip(
        _orch(True, events, {"/other": sides["replayed"]}),
        "/p", "replayed", sides["replayed"], sides,
        {"current": True, "replayed": True}) is None
    # recorded failure is for DIFFERENT bytes
    assert _churn_evidence_flip(
        _orch(True, events, {"/p": sides["current"]}),
        "/p", "replayed", sides["replayed"], sides,
        {"current": True, "replayed": True}) is None
    assert events == []


def test_r75_ic1_other_side_not_compiling_does_not_flip():
    """The flip target must have passed the compile probe — a side
    that never verified is not evidence, it is a guess."""
    sides = _sides()
    events: list = []
    assert _churn_evidence_flip(
        _orch(True, events, {"/p": sides["replayed"]}),
        "/p", "replayed", sides["replayed"], sides,
        {"current": False, "replayed": True}) is None
    assert events == []


def test_r75_ic1_identical_sides_have_nothing_to_flip_to():
    """Byte-identical sides: flipping changes nothing — decline (the
    standing take is not re-derived for a no-op)."""
    text = "same();\n"
    events: list = []
    assert _churn_evidence_flip(
        _orch(True, events, {"/p": text}),
        "/p", "replayed", text,
        {"current": text, "replayed": text},
        {"current": True, "replayed": True}) is None
    assert events == []


def test_r75_ic1_the_live_case_current_is_tree_compatible():
    """REAL-BYTES corroboration of the flip's direction: the corpus
    oracle keeps CURRENT's TableIndex signature (the tree's .cpp
    era) — the flip's target is the tree-compatible side, not merely
    the other side."""
    with open(CASE) as fh:
        c = json.load(fh)
    assert "UpdateTopmostBindings(TableIndex window_idx" in c["current"]
    assert "UpdateTopmostBindings(TableIndex window_idx" in c[
        "expected_resolved"]
    assert "UpdateTopmostBindings(idx_t window_idx" in c["replayed"]
    # and the flip's target is exactly that current side
    sides = {"current": c["current"], "replayed": c["replayed"]}
    events: list = []
    assert _churn_evidence_flip(
        _orch(True, events, {"/p": sides["replayed"]}),
        "/p", "replayed", sides["replayed"], sides,
        {"current": True, "replayed": True}) == "current"


def test_r75_ic1_second_landing_side_takeover_rescue_flips(monkeypatch):
    """THE RE-PROOF'S DRAW (the flip's SECOND landing): the rescue's
    nearest_side choice lands on replayed bytes that already failed a
    session tree build, current is probe-clean — the rescue takes
    CURRENT instead, with the same journal event."""
    import capybase.orchestrator as orch_mod
    from capybase.orchestrator import Orchestrator

    cur = "int f(void) { return cur(); }\n"
    rep = "int f(void) { return rep_rep(); }\n"   # nearer the buffer
    buf = "int f(void) { return rep_rep_spliced(); }\n"

    events: list = []
    orch = Orchestrator.__new__(Orchestrator)
    orch.config = NS(features=NS(churn_evidence_flip=True))
    orch.journal = NS(emit=lambda name, payload, **kw: events.append(
        (name, payload)))
    orch.step = 1
    orch.git = NS(repo="stub-repo")
    orch.verification = NS(verify_file=lambda *a, **k: NS(
        passed=True, hard_failures=[], resolved_text=None))
    orch._write_worktree_only = lambda *a, **k: None
    orch._failed_tree_buffers = {"p.cpp": rep}
    monkeypatch.setattr(
        orch_mod, "_true_stage_sides",
        lambda git, path: ({"current": cur, "replayed": rep}, "base"))
    monkeypatch.setattr(
        orch_mod, "_takeover_resurrection_blocks",
        lambda self, base, cur_t, take_t: None)

    units = [NS(session_id="s", step_index=1, path="p.cpp",
                language="cpp", unit_id="p.cpp:1:0",
                marker_span=(0, 5), original_worktree_text=buf)]
    out = orch._try_side_takeover_rescue(
        "p.cpp", "cpp", buf, units, buf)
    assert out is not None
    assert out[1] == cur                     # the flipped side's text
    flips = [p for n, p in events
             if n == "churn_fallback_evidence_flip"]
    assert len(flips) == 1
    assert flips[0]["from_side"] == "replayed"
    assert flips[0]["to_side"] == "current"
    rescues = [p for n, p in events if n == "side_takeover_rescue"]
    assert rescues and rescues[0]["side"] == "current"
