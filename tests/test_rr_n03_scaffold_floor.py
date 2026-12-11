"""RR-N-03 (REVIEW-REPORT round 2, CRITICAL): the scaffold floor could
be voided by a NO-OP context merge — the floored-takeover seam passed
the gutted buffer as the merge base, a model response whose
replacements reproduced the regions' own content spliced to
``merged == buffer`` byte-for-byte, and the landing's
``model_context_merge`` provenance exempted the floor in the
recursive write — the floor's refusal voided by a call that changed
nothing.

Two guards, scoped so the S30-175b design survives: the no-op
decline inside ``_try_context_merge`` (a merge that changed nothing
is never a landing, at any call site), and the floored seam's floor
re-judge (the leg's RESULT must recover the scaffold — a merge still
under the SAME bar that refused the takeover falls through to the
honest escalation; a recovering merge stages exactly as designed).
"""

from __future__ import annotations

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


class _Git:
    def __init__(self) -> None:
        self.written: list[tuple[str, bytes]] = []
        self.staged: list[str] = []

    def write_worktree_file(self, path, data):
        self.written.append((path, bytes(data)))

    def stage_paths(self, paths):
        self.staged.extend(paths)


class _FakeOrch:
    step = 1

    def __init__(self):
        from capybase.config import Config
        self.config = Config()
        self.config.journal.enabled = False
        self.journal = _Journal()
        self.git = _Git()
        self._context_owned_failure = {"src/f.c"}
        self._context_owned_failures = {}
        self._scaffold_floor_trips = None


# the unbound-method driving convention (_cm_decline is the context
# merge's one decline seat, called from _try_context_merge)
for _name in ("_try_context_merge", "_write_and_stage", "_cm_decline"):
    setattr(_FakeOrch, _name, Orchestrator.__dict__[_name])


_ORIGINAL = "\n".join(f"line {i};" for i in range(100))
_GUTTED = "\n".join(f"take {i};" for i in range(5))       # share ~0.05
_RECOVERED = _ORIGINAL.replace("line 7;", "line 7; // touched")


def _unit(path="src/f.c"):
    _side = ConflictSide(label="BASE", text="")
    return ConflictUnit(
        session_id="s", step_index=1, path=path, language="c",
        unit_id=f"{path}:1:0", original_worktree_text=_ORIGINAL,
        base=_side,
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text="c"),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text="r"))


def _cand(provenance="plain_llm", text=_GUTTED):
    return CandidateResolution(
        candidate_id="c0", unit_id="src/f.c:1:0", model_name="t",
        prompt_version="v", resolved_text=text, provenance=provenance)


def _result():
    return SimpleNamespace(escalated=False, reason="", hard_failures=[])


# ---------------------------------------------------------------------------
# guard 1: the no-op decline inside _try_context_merge
# ---------------------------------------------------------------------------


def _noop_orch(buffer):
    orch = _FakeOrch()

    class _Engine:
        config = SimpleNamespace(max_tokens=4096)

        def raw_complete(self, prompt, **kw):
            return SimpleNamespace(text='{"1": "same"}')

    class _Core:
        window_budget = staticmethod(lambda m: 8192)

    class _Builder:
        core = _Core()

        def fitted_prompt(self, *a, **kw):
            return ("prompt", 1)

        def parse_replacements(self, text):
            return {1: buffer}          # the region's own content

        def regions_for(self, *a, **kw):
            return [("region-1",)]

        def apply_replacements(self, buf, regions, by_id):
            return buf                  # the splice changes nothing

    orch.resolution_engine = _Engine()
    orch.merge_context_builder = _Builder()
    orch._micro_stage_sides = lambda path: (
        {"current": "c", "replayed": "r"}, "")
    orch.verification = SimpleNamespace(
        verify_file=lambda *a, **kw: SimpleNamespace(passed=True))
    return orch


def test_rr_n03_noop_merge_declines():
    orch = _noop_orch(_GUTTED)
    out = Orchestrator._try_context_merge(
        orch, "src/f.c", "c", _ORIGINAL, [_unit()], [(_unit(), _cand())],
        _GUTTED, None)
    assert out is None, "a merge that changed nothing is never a landing"
    declined = [p for n, p in orch.journal.events
                if n == "context_merge_declined"]
    assert any("no-op merge" in (d.get("reason") or "")
               for d in declined), declined


# ---------------------------------------------------------------------------
# guard 2: the floored seam re-judges the floor on the leg's RESULT
# ---------------------------------------------------------------------------


def _seam_orch(cm_return, shares):
    """shares: a list consumed per scaffold_presence call (takeover,
    then the cm buffer).``cm_return`` is the leg's canned result."""
    orch = _FakeOrch()
    orch._try_context_merge = lambda *a, **kw: cm_return
    calls = {"n": 0}

    def _presence(original, buffer):
        i = min(calls["n"], len(shares) - 1)
        calls["n"] += 1
        return shares[i]

    import capybase.merge_intent as _mi
    _mi.scaffold_presence = _presence    # the function imports locally
    orch._try_post_stop_model_round = lambda *a, **kw: None
    return orch


def _restore_presence():
    import importlib
    import capybase.merge_intent as _mi
    importlib.reload(_mi)


def test_recovery_clears_only_the_tripping_path_escalation():
    """The write's recovery may clear only the escalation of the path
    that tripped — a sibling file's success cannot clear this file's
    block (the seam's own contract). Two files trip in one step, the
    second trip's escalation stands; the FIRST tripper's recovery must
    leave it untouched, and only the standing tripper's own recovery
    clears it. The prefix check alone cannot tell which path's trip
    set it: both trips write a "scaffold floor" reason."""
    orch = _seam_orch(None, shares=[0.05, 0.05, 0.95, 0.95])
    orch.config.journal.store_snapshots = False
    result = _result()
    try:
        # both files trip in one step
        Orchestrator._write_and_stage(
            orch, "src/a.c", _GUTTED, result,
            accepted=[(_unit("src/a.c"), _cand())])
        assert result.escalated
        assert result.reason.startswith("scaffold floor")
        Orchestrator._write_and_stage(
            orch, "src/b.c", _GUTTED, result,
            accepted=[(_unit("src/b.c"), _cand())])
        assert result.escalated
        # the FIRST tripper recovers: the standing escalation is the
        # second file's — it must NOT be cleared
        Orchestrator._write_and_stage(
            orch, "src/a.c", _RECOVERED, result,
            accepted=[(_unit("src/a.c"), _cand(_RECOVERED))])
        assert result.escalated, (
            "the first tripper's recovery cleared the second's escalation")
        # the standing tripper recovers: its own escalation clears
        Orchestrator._write_and_stage(
            orch, "src/b.c", _RECOVERED, result,
            accepted=[(_unit("src/b.c"), _cand(_RECOVERED))])
        assert not result.escalated
        assert result.reason == ""
    finally:
        _restore_presence()


def test_rr_n03_seam_rejects_still_gutted_merge():
    cm_cand = _cand(provenance="model_context_merge", text=_GUTTED)
    cm = [(_unit(), cm_cand)], _GUTTED      # the leg "merged" nothing
    orch = _seam_orch(cm, shares=[0.05, 0.05])
    try:
        result = _result()
        Orchestrator._write_and_stage(
            orch, "src/f.c", _GUTTED, result,
            accepted=[(_unit(), _cand())])
        # the floor's refusal STANDS: escalated, the original restored,
        # the gutted merge never written
        assert result.escalated is True, result.reason
        events = [n for n, _ in orch.journal.events]
        assert "scaffold_floor_context_merge_rejected" in events
        assert "file_written" not in events
        written_paths = [p for p, _ in orch.git.written]
        assert written_paths == ["src/f.c"]   # the marker-state restore
    finally:
        _restore_presence()


def test_rr_n03_seam_serves_the_recovering_merge():
    """The S30-175b design stays alive: a context merge that genuinely
    recovers the scaffold lands — the recursion stages the RECOVERED
    buffer under the provenance exemption, no escalation."""
    cm_cand = _cand(provenance="model_context_merge", text=_RECOVERED)
    cm = [(_unit(), cm_cand)], _RECOVERED
    orch = _seam_orch(cm, shares=[0.05, 0.95])
    try:
        result = _result()
        Orchestrator._write_and_stage(
            orch, "src/f.c", _GUTTED, result,
            accepted=[(_unit(), _cand())])
        assert result.escalated is False
        events = [n for n, _ in orch.journal.events]
        assert "scaffold_floor_context_merge_rejected" not in events
        assert "scaffold_floor_exempt" in events
        written = [b for p, b in orch.git.written]
        assert _RECOVERED.encode() in written   # the merge staged
    finally:
        _restore_presence()
