"""TRIAL-R65 (the REPORT-45 campaign's first live trial) follow-ups.

R65-IC1 (libuv-history-0018, GATE_UNAVAILABLE at oracle 0.964): the
truncated-retry law halved the PROMPT budget unconditionally — on a
674-token prompt of an 8192 window the halving trimmed NOTHING, the
retry was byte-identical, and it truncated identically (3 truncations
+ 2 empties -> escalate). The binding constraint was the COMPLETION
cap: reasoning tokens + a long merge ate max_tokens=2048. The halving
now fires only when the previous prompt actually crowds the halved
window, and a truncated retry ALWAYS arms a once-only completion-cap
doubling (bounded 8192).

R65-IC3: an EMPTY body cut at length shares the disease — the failed
candidate now carries finish_reason (the empty and truncated seats
pass it through; the s27-74 empty-first classification is untouched),
so the existing arming seat boosts the next plain retry for the
empty-with-length shape too. A genuine empty (no length signal) arms
nothing.
"""

from __future__ import annotations

from capybase.conflict_model import ConflictSide, ConflictUnit
from capybase.config import ModelConfig
from capybase.context_builder import ResolveContextBuilder
from capybase.resolution_engine import ResolutionEngine


def _unit():
    worktree = ("def f():\n<<<<<<< H\n    return 0\n=======\n"
                "    return 9\n>>>>>>> b\n")
    return ConflictUnit(
        session_id="s", step_index=1, path="f.py", language="python",
        conflict_type="UU", unit_id="u", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text="def f():\n    pass"),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text="    return 0"),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text="    return 9"),
        original_worktree_text=worktree, marker_span=(1, 5),
    )


def _engine(max_tokens=2048, window=0):
    return ResolutionEngine(ModelConfig(model="fake", max_tokens=max_tokens,
                                        context_window=window))


class _B:
    enabled = True
    total = 8192
    reserved_for_completion = 2048

    @property
    def available(self):
        return self.total - self.reserved_for_completion


def test_r65_ic1_small_prompt_does_not_halve_but_boosts():
    eng = _engine()
    class _B:
        enabled = True
        total = 8192
        reserved_for_completion = 2048
        @property
        def available(self):
            return self.total - self.reserved_for_completion
    eng.token_budget = _B()
    eng._last_prompt_est = 674          # the libuv shape: tiny prompt
    _p, _pv, trims = eng.build_attempt_prompt(
        _unit(), ResolveContextBuilder().build(_unit()),
        prev_candidate=type("C", (), {
            "finish_reason": "length", "failure_kind": "truncated",
            "resolved_text": ""})(),
        failures=[type("F", (), {
            "validator": "non_empty_resolution", "message": "empty",
            "detail": {}})()],
        attempt=1)
    details = " | ".join(t["detail"] for t in trims)
    assert "halved" not in details, details      # nothing to halve
    assert "completion cap boosted to 4096t" in details, details
    # the boost is consumed ONCE by the next call
    assert eng._effective_max_tokens() == 4096
    assert eng._effective_max_tokens() == 2048


def test_r65_ic1_crowding_prompt_still_halves():
    eng = _engine()
    eng.token_budget = _B()
    eng._last_prompt_est = 5500         # the tikv-0015 shape: big prompt
    _p, _pv, trims = eng.build_attempt_prompt(
        _unit(), ResolveContextBuilder().build(_unit()),
        prev_candidate=type("C", (), {
            "finish_reason": "length", "failure_kind": "truncated",
            "resolved_text": ""})(),
        failures=[type("F", (), {
            "validator": "non_empty_resolution", "message": "empty",
            "detail": {}})()],
        attempt=1)
    details = " | ".join(t["detail"] for t in trims)
    assert "prompt budget halved to 4096t" in details, details
    assert "completion cap boosted" in details, details


def test_r65_ic1_boost_bounded_by_the_window():
    """RR58-28: the absolute-8192 ceiling is dead (it no-op'd at the
    default and SHRANK above it); the bound is the WINDOW (minus the
    1024 prompt reserve) and never below the base. The window is the one
    the config states: this pin stated none and read 8192 into it; a
    config that states no window bounds nothing (the boost's own file
    pins that)."""
    eng = _engine(max_tokens=6000, window=8192)
    assert eng._effective_max_tokens() == 6000
    eng._completion_boost = 2
    assert eng._effective_max_tokens() == 7168   # the 8192 window - 1024
    eng2 = _engine(max_tokens=16384, window=8192)
    eng2._completion_boost = 2
    assert eng2._effective_max_tokens() == 16384  # never a shrink


def test_r65_ic3_empty_with_length_carries_the_signal():
    """R65-IC3: an EMPTY body cut at length is the same completion-
    budget disease wearing the empty classification (libuv-0018's
    rounds 4-5) — the failed record now carries finish_reason so the
    retry-arming seat can see it. The s27-74 CLASSIFICATION is
    untouched: the kind stays "empty", never "truncated"."""
    from types import SimpleNamespace as NS
    eng = _engine()
    resp = NS(text="ab", finish_reason="length", raw={},
              mean_token_entropy=None)
    cand = eng._candidate_from_response(_unit(), "v1", resp)
    assert cand.failure_kind == "empty"
    assert cand.finish_reason == "length"


def test_r65_ic3_empty_with_length_arms_the_boost():
    """The whole chain: the real empty-with-length candidate as
    prev_candidate arms the once-only completion boost on the next
    plain retry (the arming seat always read finish_reason == "length";
    the empty record was the one seat that dropped it)."""
    from types import SimpleNamespace as NS
    eng = _engine()
    eng.token_budget = _B()
    eng._last_prompt_est = 674              # the tiny-prompt shape: no halving
    prev = eng._candidate_from_response(_unit(), "v1", NS(
        text="ab", finish_reason="length", raw={}, mean_token_entropy=None))
    _p, _pv, trims = eng.build_attempt_prompt(
        _unit(), ResolveContextBuilder().build(_unit()),
        prev_candidate=prev,
        failures=[type("F", (), {
            "validator": "non_empty_resolution", "message": "empty",
            "detail": {}})()],
        attempt=1)
    details = " | ".join(t["detail"] for t in trims)
    assert "completion cap boosted to 4096t" in details, details
    assert "halved" not in details, details


def test_r65_ic3_empty_without_length_still_does_not_arm():
    """Control: a genuine empty (transport zero, or stop-with-nothing)
    carries no length signal and arms nothing — the boost is
    completion-budget medicine, not empty-recovery medicine."""
    from types import SimpleNamespace as NS
    eng = _engine()
    eng.token_budget = _B()
    eng._last_prompt_est = 674
    prev = eng._candidate_from_response(_unit(), "v1", NS(
        text="ab", finish_reason="stop", raw={}, mean_token_entropy=None))
    assert prev.finish_reason == "stop"
    _p, _pv, trims = eng.build_attempt_prompt(
        _unit(), ResolveContextBuilder().build(_unit()),
        prev_candidate=prev,
        failures=[type("F", (), {
            "validator": "non_empty_resolution", "message": "empty",
            "detail": {}})()],
        attempt=1)
    details = " | ".join(t["detail"] for t in trims)
    assert "completion cap boosted" not in details, details
    assert "halved" not in details, details
