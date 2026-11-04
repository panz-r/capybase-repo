"""REVIEW-REPORT-16 / RR28-01 — the jury's enforce mode fails closed at
the atomize seam (a transport fault constructs a HumanReviewOutcome,
never a silent skip); shadow keeps today's advisory semantics."""

from types import SimpleNamespace

from tests.test_scaffold_floor_m12 import _orch


def _plan_action(text="the invariant holds", lineage="L1"):
    return SimpleNamespace(operation="rewrite", text=text,
                           lineage_id=lineage)


def _jury_outcome(actions=None, buffer="int main(){return 0;}\n"):
    return SimpleNamespace(
        succeeded=True, buffer=buffer,
        final_plan=SimpleNamespace(actions=actions or [_plan_action()]))


def _raising_engine():
    def _boom(prompt):
        raise RuntimeError("transport fault")
    return SimpleNamespace(raw_complete=_boom)


def test_rr28_01_enforce_atomize_fault_fails_closed(tmp_path):
    """RR28-01 (fails pre-fix): mode="enforce", the LLM endpoint dies
    during atomization — today the claim is skipped with a
    jury_shadow_skipped event (naming the wrong mode) and the empty
    outcome list means acceptance-by-omission. The fix constructs a
    HumanReviewOutcome that rides the aggregation to a review bundle."""
    orch = _orch(tmp_path, "rr28-01")
    orch.resolution_engine = _raising_engine()
    out = orch._run_jury(
        "m.py", _jury_outcome(), [], "c",
        "int main(){return 0;}\n", "int main(){return 1;}\n",
        "int main(){return 2;}\n", mode="enforce")
    assert len(out) == 1
    eo = out[0]
    assert eo.route == "human_review"
    assert "atomize failed" in eo.reason
    evs = [e.payload for e in orch.journal.read_events()
           if e.event_type == "jury_enforce_degraded"]
    assert len(evs) == 1 and "atomize failed" in evs[0]["reason"]
    assert [e.event_type for e in orch.journal.read_events()
            if e.event_type == "jury_shadow_skipped"] == []


def test_rr28_01_shadow_atomize_fault_keeps_the_advisory_skip(tmp_path):
    """The shadow-mode control: the same fault journals
    jury_shadow_skipped and returns [] — today's semantics, byte for
    byte."""
    orch = _orch(tmp_path, "rr28-01s")
    orch.resolution_engine = _raising_engine()
    out = orch._run_jury(
        "m.py", _jury_outcome(), [], "c",
        "int main(){return 0;}\n", "int main(){return 1;}\n",
        "int main(){return 2;}\n", mode="shadow")
    assert out == []
    evs = [e.payload for e in orch.journal.read_events()
           if e.event_type == "jury_shadow_skipped"]
    assert len(evs) == 1 and "atomize failed" in evs[0]["reason"]
