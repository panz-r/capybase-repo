"""RR-N-11 (REVIEW-REPORT round 2, HIGH): S30-247's revalidation helper
cured only FOUR of thirteen deterministic whole-file repair rungs — nine
still emitted ``candidate_validated passed=True`` and returned on the
docstring's word. And the final-deterministic block overwrote
``accepted_by_path`` BEFORE its recheck, leaving the cache pointing at
an invalid repair (the end-of-step reconciliation mints accepted-outcomes
straight from that cache).
"""

from __future__ import annotations

import inspect
from types import SimpleNamespace

from capybase.conflict_model import (
    CandidateResolution,
    ConflictSide,
    ConflictUnit,
)
from capybase.orchestrator import Orchestrator


class _Journal:
    def __init__(self) -> None:
        self.events: list = []

    def emit(self, name, payload, **kw):
        self.events.append((name, payload))


def _mk_unit(span=(1, 5)):
    return ConflictUnit(
        session_id="s", step_index=1, path="src/f.c", language="c",
        conflict_type="UU", unit_id="src/f.c:1:0",
        unit_kind="text_marker_block" if span else "whole_file",
        base=ConflictSide(label="BASE", text="b"),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text="c"),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text="r"),
        original_worktree_text="a\n<<<<<<< H\nb\n=======\nc\n>>>>>>> b\nd\n",
        marker_span=span,
    )


def _cand(text, cid="c0"):
    return CandidateResolution(
        candidate_id=cid, unit_id="src/f.c:1:0", model_name="t",
        prompt_version="v", resolved_text=text, provenance="deterministic",
        explanation="rung")


class _FakeOrch:
    step = 1

    def __init__(self, passed=True, failures=None):
        self.journal = _Journal()
        _self = self

        class _Verification:
            def verify(self, unit, cand):
                _self.verify_calls.append(cand.candidate_id)
                return SimpleNamespace(
                    passed=passed,
                    hard_failures=list(failures or []),
                    features={}, warnings=[])

            def verify_file(self, *a, **kw):
                return SimpleNamespace(
                    passed=passed,
                    hard_failures=list(failures or []),
                    resolved_text="VALIDATED\n",
                    features={}, warnings=[])

        self.verification = _Verification()
        self.git = SimpleNamespace(repo="/tmp/fake-repo")
        self.verify_calls: list = []


# the unbound-method driving convention
_FakeOrch._accept_wf_deterministic_repair = (
    Orchestrator.__dict__["_accept_wf_deterministic_repair"])


# ---------------------------------------------------------------------------
# the helper: decline on failure, adopt on pass, extra payload carried
# ---------------------------------------------------------------------------


def test_rr_n11_helper_declines_failed_revalidation():
    orch = _FakeOrch(
        passed=False,
        failures=[SimpleNamespace(validator="syntax", message="boom")])
    det = [(_mk_unit(), _cand("bad"))]
    out = orch._accept_wf_deterministic_repair(
        "src/f.c", det, "det_dead", "deterministic_dead_code_repair")
    assert out is None
    names = [n for n, _p in orch.journal.events]
    assert "deterministic_dead_code_repair_failed_revalidation" in names
    # no pass was ever journaled
    assert not any(n == "candidate_validated" for n in names)


def test_rr_n11_helper_adopts_passing_with_extra_payload():
    orch = _FakeOrch(passed=True)
    det = [(_mk_unit(), _cand("good"))]
    out = orch._accept_wf_deterministic_repair(
        "src/f.c", det, "det_echo", "boundary_echo_strip",
        extra={"variant": "left", "left_overlap": 3})
    assert out is det
    evt = next(p for n, p in orch.journal.events
               if n == "candidate_validated")
    assert evt["passed"] is True and evt["revalidated"] is True
    assert evt["boundary_echo_strip"] is True
    assert evt["variant"] == "left" and evt["left_overlap"] == 3


def test_rr_n11_helper_gate_error_declines():
    class _Boom:
        def verify(self, unit, cand):
            raise RuntimeError("gate down")

        def verify_file(self, *a, **kw):
            raise RuntimeError("gate down")

    orch = _FakeOrch()
    orch.verification = _Boom()
    det = [(_mk_unit(), _cand("x"))]
    out = orch._accept_wf_deterministic_repair(
        "src/f.c", det, "det_cc", "deterministic_cc_repair")
    assert out is None
    assert any(n == "deterministic_cc_repair_revalidation_error"
               for n, _p in orch.journal.events)


# ---------------------------------------------------------------------------
# the wiring: all thirteen rung sites route through the helper
# ---------------------------------------------------------------------------


def test_rr_n11_all_deterministic_rungs_route_through_revalidation():
    """Four S30-247 sites + the nine RR-N-11 sites + the two TRIAL-R57
    IC-DECLDEF-MISMATCH seats (the weave + the alignment): every
    deterministic rung inside _whole_file_repair adopts ONLY through
    _accept_wf_deterministic_repair (or an inline verify_file — the
    alternation/side-pick/side-consistency precedent)."""
    src = inspect.getsource(Orchestrator._whole_file_repair)
    # TRIAL-R81 added det_ws_fold (the nbsp fold): 17 -> 18, the law
    # unchanged — the fold adopts ONLY through the shared accept.
    assert src.count("self._accept_wf_deterministic_repair(") == 18, (
        src.count("self._accept_wf_deterministic_repair("))
    # and no rung still fabricates a pass:
    assert '"passed": True' not in src, (
        "a rung still hardcodes candidate_validated passed=True")


# ---------------------------------------------------------------------------
# the final-deterministic block: state mutates only on the passed recheck
# ---------------------------------------------------------------------------


def test_rr_n11_final_det_block_rechecks_before_overwriting():
    """The source order is the contract: in the final-deterministic
    block, the verify_file recheck precedes the accepted_by_path
    overwrite (the old order left the cache stale on failure — and the
    end-of-step reconciliation mints outcomes straight from it)."""
    src = inspect.getsource(Orchestrator._resolve_step)
    marker = src.index("RR-N-11: the recheck runs FIRST")
    block = src[marker:]
    head = block[:block.index("final_deterministic_repair_failed_revalidation")]
    v_pos = head.index("verify_file")
    o_pos = head.index("accepted_by_path[path] = accepted")
    assert v_pos < o_pos, "the recheck must precede the cache overwrite"
