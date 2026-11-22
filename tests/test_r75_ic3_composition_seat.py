"""R75-IC3 — the composition seat's SECOND landing: the whole-side-
repair kept-neither (duckdb-0020's catch, the R71-registered wiring).

The live case: both pristine sides probe-verified, the repair
adjudication said "neither" at confidence 1.0 ("both sides
introduced non-overlapping functional changes" — the model NAMING
the woven class), and the rung declined straight into the repair
rungs while the region-scoped model merge seat (_both_rewrite_model_
merge — the v2 route, armed since R55) sat unwired at this landing.
Under CAPYBASE_SIDE_COLLAPSE_MERGE (the SAME flag, the same >= 0.90
confident-neither bar as the side-collapse landing), ONE bounded
weave round runs BEFORE the decline; the seat's own verify gate
judges the product; every seat decline falls through to the standing
decline byte-identically. The S30-42(b) neither-binding on the
exhaustion arms is set BEFORE the seat runs and survives its
success — a woven product does not unbind the semantic verdict.
"""
from types import SimpleNamespace as NS

import capybase.orchestrator as orch_mod
from capybase.orchestrator import Orchestrator


BASE = "int f(void) { return old(); }\n"
CURRENT = "int f(void) { return cur(); }\n"     # era refactor
REPLAYED = "int f(void) { return rep(); }\n"    # feature additions
SPLICED = "int f(void) { return spliced(); }\n"  # the failed take

MERGED = "int f(void) { return cur_and_rep(); }\n"
MERGE_VAL = NS(passed=True, hard_failures=[], resolved_text=None)
MERGE_PAIRS = [(NS(unit_id="p:1:0"), NS(resolved_text=MERGED))]


def _orch(armed: bool, events: list, merge_ret, calls: list):
    o = Orchestrator.__new__(Orchestrator)
    o.config = NS(features=NS(side_collapse_merge_route=armed))
    o.journal = NS(emit=lambda name, payload, **kw: events.append(
        (name, payload)))
    o.step = 1
    o.git = NS(repo="stub-repo")
    o.verification = NS(verify_file=lambda *a, **k: NS(
        passed=True, hard_failures=[], resolved_text=None))
    o._write_worktree_only = lambda *a, **k: None
    o._adjudicate_whole_side_pick = lambda *a, **k: {
        "choice": "neither", "confidence": 1.0,
        "reason": "both sides introduced non-overlapping functional "
                  "changes (type refinements in CURRENT)"}

    def _merge(path, language, base_text, sides, buffer, taken, adj,
               accepted, orig_for_verify):
        calls.append({"path": path, "sides": sides, "buffer": buffer,
                      "taken": taken, "adj": adj,
                      "orig": orig_for_verify})
        return merge_ret
    o._both_rewrite_model_merge = _merge
    return o


def _run(monkeypatch, orch, *, sides=None, adj=None):
    sides = sides or {"current": CURRENT, "replayed": REPLAYED}
    monkeypatch.setattr(
        orch_mod, "_true_stage_sides",
        lambda git, path: (sides, BASE))
    if adj is not None:
        orch._adjudicate_whole_side_pick = lambda *a, **k: adj
    units = [NS(unit_id="p:1:0", marker_span=(0, 10),
                original_worktree_text=BASE)]
    return orch._try_whole_side_repair_rung(
        "p.cpp", "cpp", BASE + "<<<<<<<\n", units, SPLICED,
        accepted=[(units[0], NS(resolved_text=SPLICED))])


def test_r75_ic3_the_flag_is_gone_but_the_law_stands(monkeypatch):
    """THE ZERO-FLAGS PURGE (2026-11-22, the user's stricter law):
    graduation REMOVES the flag — there is no off state to pin. What
    survives is the standing law the off-state used to guarantee: a
    run whose adjudication is a confident NEITHER with the seat
    wired and answering runs the seat (pinned by the confident-neither
    sibling); this pin now asserts the CONFIG SURFACE is gone — the
    graduated field no longer exists to be turned off."""
    from capybase.config import Config
    feats = Config().features
    assert not hasattr(feats, "side_collapse_merge_route"), (
        "the graduated field must not exist (the zero-flags purge)")


def test_r75_ic3_confident_neither_runs_the_seat_and_returns_it(
        monkeypatch):
    """THE LIVE SHAPE: neither@1.0 under the armed route — the seat
    runs with the rung's full context and the rung returns the seat's
    product in its (accepted, buffer, validation) contract."""
    events: list = []
    calls: list = []
    out = _run(monkeypatch, _orch(
        True, events, ("model_merge", MERGE_PAIRS, MERGED, MERGE_VAL),
        calls))
    assert out is not None
    acc, buf, val = out
    assert buf == MERGED and val is MERGE_VAL and acc == MERGE_PAIRS
    assert len(calls) == 1
    c = calls[0]
    assert c["path"] == "p.cpp"
    assert c["sides"] == {"current": CURRENT, "replayed": REPLAYED}
    assert c["buffer"] == SPLICED
    assert c["adj"]["choice"] == "neither"
    assert c["adj"]["confidence"] == 1.0
    assert "type refinements in CURRENT" in c["adj"]["reason"]


def test_r75_ic3_below_the_confident_bar_declines(monkeypatch):
    """neither at 0.80 — under the side-collapse landing's own 0.90
    bar, no model round-trip: the standing decline."""
    events: list = []
    calls: list = []
    out = _run(monkeypatch, _orch(
        True, events, "UNUSED", calls),
        adj={"choice": "neither", "confidence": 0.80, "reason": "meh"})
    assert out is None
    assert calls == []
    assert any(n == "whole_side_repair_declined" and
               p.get("reason") == "adjudication_declined"
               for n, p in events)


def test_r75_ic3_seat_decline_falls_through_byte_identically(
        monkeypatch):
    """The seat's own declines (window, weave-shape, verify) must not
    change the rung's outcome: the standing decline fires."""
    events: list = []
    calls: list = []
    out = _run(monkeypatch, _orch(True, events, None, calls))
    assert out is None
    assert len(calls) == 1
    assert any(n == "whole_side_repair_declined" and
               p.get("reason") == "adjudication_declined"
               for n, p in events)


def test_r75_ic3_neither_binding_survives_the_weave(monkeypatch):
    """S30-42(b): the confident neither BINDS the exhaustion arms —
    the binding is recorded BEFORE the seat runs and a successful
    weave does NOT unbind it (the semantic verdict stands even when
    its requested product ships)."""
    events: list = []
    calls: list = []
    orch = _orch(True, events,
                 ("model_merge", MERGE_PAIRS, MERGED, MERGE_VAL), calls)
    out = _run(monkeypatch, orch)
    assert out is not None
    bound = getattr(orch, "_wsr_neither_paths", None)
    assert bound == {"p.cpp": 1}
