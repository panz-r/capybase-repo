"""TRIAL-R86's commissioned fix — the probe-verified rescue exemption
(duckdb-0293's seam, closed).

THE LIVE CHAIN: the wsr rung probed both pristine sides (current
failed in 2.9s on the decldef mismatch; REPLAYED PASSED in 415.5s —
a whole duckdb build), then correctly declined on a confidence-1.0
subsumption-keep (current's work is essential — the woven doctrine).
The repair loop then failed (the deterministic decldef-removal was
accepted and superseded by its own failed ship gate), and the LAST
arm — side_takeover_rescue, permitted after a keep-decline by design
— declined on ``wall_deadline``: the eval's 360s wall is calibrated
for MODEL iterations, but the guard read the raw clock, and the
415.5s probe alone had outlived it.

THE FIX (one law, two seams): the wsr rung RECORDS each pristine
side that file-validates (``_wsr_probe_passes[path] = (step, side)``)
— sunk cost — and the rescue's deadline guard consults the record: a
probe-verified side for THIS step exempts the decline (the expensive
part already happened; the re-verify rides the warm build cache).
Step-keyed like the neither-bind (a later step's re-conflict is new
content, S30-42b).

Pins behavioral, parent-RED (the record and the exemption absent).
"""
from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace as NS

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))


class _Jrn:
    def __init__(self):
        self.events = []

    def emit(self, et, payload, **kw):
        self.events.append((et, payload))


class _Stub:
    def __init__(self, **kw):
        self.journal = _Jrn()
        self.step = 1
        self.git = NS(repo="/tmp/repo")
        self.config = NS(features=NS(side_collapse_merge_route=False))
        # TRIAL-R97-a: the rescue's wall guardrail reads the ACTIVE
        # clock (the real method bound; no deposits on a stub — the
        # calendar semantics these pins exercise are unchanged).
        from capybase.orchestrator import Orchestrator
        self._wall_active_now = Orchestrator._wall_active_now.__get__(self)
        for k, v in kw.items():
            setattr(self, k, v)

    def _write_worktree_only(self, *a, **kw):
        pass


def _verify(passed_texts):
    class _V:
        def verify_file(self, path, language, original, fails, **kw):
            ok = (kw.get("whole_text") or "") in passed_texts
            return NS(passed=ok, resolved_text=None, hard_failures=[])

    return _V()


def _rescue(stub, deadline=0.0):
    from capybase.orchestrator import Orchestrator
    return Orchestrator._try_side_takeover_rescue(
        stub, "f.cpp", "cpp", "orig", [], "buf", wall_deadline=deadline)


def _events(stub):
    return [(et, p) for et, p in stub.journal.events]


def test_the_probe_verified_side_exempts_the_deadline(monkeypatch):
    """THE REPORT'S PIN: the wall is long past, but the wsr rung's
    probe PASSED a side for this step — the rescue proceeds past the
    guard (proven by reaching the next decline) instead of returning
    on the clock. Parent-RED: the wall_deadline decline fired."""
    from capybase import orchestrator as ORC

    def _boom(git, path):
        raise RuntimeError("stage sides unreachable in the pin")

    monkeypatch.setattr(ORC, "_true_stage_sides", _boom)
    stub = _Stub(_wsr_probe_passes={"f.cpp": (1, "replayed")})
    out = _rescue(stub)
    assert out is None  # the no_stage_sides decline, LATER in the flow
    kinds = [et for et, _ in _events(stub)]
    assert "side_takeover_rescue_deadline_exempt" in kinds
    payload = next(p for et, p in _events(stub)
                   if et == "side_takeover_rescue_deadline_exempt")
    assert payload["probe_side"] == "replayed"
    assert any(et == "side_takeover_rescue_declined"
               and p.get("reason") == "no_stage_sides"
               for et, p in _events(stub))


def test_without_evidence_the_deadline_decline_stands(monkeypatch):
    """No probe on record (or nothing ever verified) — the 120s
    margin law is untouched (the R75-era budgeting stands)."""
    from capybase import orchestrator as ORC

    monkeypatch.setattr(ORC, "_true_stage_sides",
                        lambda git, path: (_ for _ in ()).throw(RuntimeError))
    stub = _Stub()  # no _wsr_probe_passes at all
    out = _rescue(stub)
    assert out is None
    assert any(et == "side_takeover_rescue_declined"
               and p.get("reason") == "wall_deadline"
               for et, p in _events(stub))
    assert not any(et == "side_takeover_rescue_deadline_exempt"
                   for et, _ in _events(stub))


def test_a_stale_step_probe_does_not_exempt(monkeypatch):
    """Step-keyed (the S30-42b doctrine): a probe from a LATER step's
    re-conflict is evidence for that step, not this one."""
    from capybase import orchestrator as ORC

    monkeypatch.setattr(ORC, "_true_stage_sides",
                        lambda git, path: (_ for _ in ()).throw(RuntimeError))
    stub = _Stub(_wsr_probe_passes={"f.cpp": (2, "replayed")})
    stub.step = 1
    out = _rescue(stub)
    assert out is None
    assert any(et == "side_takeover_rescue_declined"
               and p.get("reason") == "wall_deadline"
               for et, p in _events(stub))


def test_the_rung_records_the_verified_side(monkeypatch):
    """The recording seam: the wsr rung's probe loop writes
    _wsr_probe_passes[path] = (step, side) for every side that
    file-validates — 0293's replayed pass at 415.5s is the evidence a
    later rescue will consult. Parent-RED: the attribute never
    existed."""
    from capybase import orchestrator as ORC

    monkeypatch.setattr(
        ORC, "_true_stage_sides",
        lambda git, path: ({"current": "C-text", "replayed": "R-text"},
                           "BASE-text"))
    stub = _Stub(
        verification=_verify({"R-text"}),
        _adjudicate_subsumption=lambda *a, **kw: None,
    )
    out = ORC.Orchestrator._try_whole_side_repair_rung(
        stub, "f.cpp", "cpp", "orig", [], "spliced")
    assert out is None  # the subsumption adjudication declined (keep)
    assert getattr(stub, "_wsr_probe_passes", {}) == {
        "f.cpp": (1, "replayed")}
    # the probe itself is journaled (the evidence trail)
    assert any(et == "whole_side_probe" and p.get("side") == "replayed"
               and p.get("passed")
               for et, p in _events(stub))
