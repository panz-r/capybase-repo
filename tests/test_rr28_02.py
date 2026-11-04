"""REVIEW-REPORT-16 / RR28-02 — the enforcement ACTION is no longer
inside the advisory swallow: an exception while acting on jury outcomes
latches the RR-F-39 channel and returns None (never the buffer); the
jury RUN keeps today's shadow-swallow semantics."""

from types import SimpleNamespace

from tests.test_scaffold_floor_m12 import _orch


def _plan_action(text="the invariant holds", lineage="L1"):
    return SimpleNamespace(operation="rewrite", text=text,
                           lineage_id=lineage)


def _jury_outcome(actions=None, buffer="int main(){return 0;}\n"):
    return SimpleNamespace(
        succeeded=True, buffer=buffer,
        final_plan=SimpleNamespace(actions=actions or [_plan_action()]))


def test_rr28_02_enforce_action_exception_latches_never_the_buffer(tmp_path):
    """RR28-02 (fails pre-fix): one advisory swallow wrapped BOTH the
    jury run and the enforcement action — an exception inside the
    ACTION forfeited the RR-F-39 latch AND the None return, handing
    back the buffer (unknown -> acceptance). The action now fails
    closed: latched + journaled + None."""
    orch = _orch(tmp_path, "rr28-02")
    fake = _jury_outcome()
    orch._run_comment_pass = lambda *a, **k: fake
    orch._run_jury = lambda *a, **k: [SimpleNamespace(route="accept")]
    # language "python": _reconcile_comments only reaches the jury on a
    # jury-eligible language ("c" downgrades before the seam).
    def _boom(*a, **k):
        raise RuntimeError("aggregation fault")
    orch._apply_jury_enforcement = _boom
    orch.config.future.jury_mode = "enforce"
    res = orch._reconcile_comments(
        "m.py", "buf", [], "<<<<<<<\na\n=======\nb\n>>>>>>>\n", [],
        "python")
    assert res is None, "the enforcement action's failure must not return the buffer"
    assert "m.py" in orch._jury_blocked_paths
    evs = [e.payload for e in orch.journal.read_events()
           if e.event_type == "jury_enforce_action_failed"]
    assert len(evs) == 1 and "aggregation fault" in evs[0]["error"]


def test_rr28_02_shadow_jury_run_exception_keeps_the_swallow(tmp_path):
    """The shadow control: an exception in the jury RUN (bookkeeping,
    not authority) still degrades to today's behavior — the buffer
    comes back, nothing latches."""
    orch = _orch(tmp_path, "rr28-02s")
    fake = _jury_outcome()
    orch._run_comment_pass = lambda *a, **k: fake

    def _boom(*a, **k):
        raise RuntimeError("bookkeeping fault")
    orch._run_jury = _boom
    orch.config.future.jury_mode = "shadow"
    res = orch._reconcile_comments(
        "m.py", "buf", [], "<<<<<<<\na\n=======\nb\n>>>>>>>\n", [],
        "python")
    assert res == fake.buffer
    assert getattr(orch, "_jury_blocked_paths", set()) == set()
