"""M12-1 (S30-16) — THE UNIT-LEVEL VARIANT INJECTION.

The S30-15 live finding: sklearn-0005's failing UNIT carried the bracket
mismatch while the beam's whole-file assembly was balanced — the
deterministic syntax variants must reach the unit retry loop. At the
retry decision the closer/string families get their chance BEFORE the
next model draw: a variant that parses (the local gate) and whose every
changed line falls INSIDE the unit's region (THE FREEZE — M12-1's
mechanically-enforceable law, first live use) becomes the next candidate
and flows through the loop's full normal machinery.
"""

from __future__ import annotations

from tests.test_orchestrator import (  # noqa: F401 — helper reuse
    FakeConsensusEngine,
    _cand,
    _self_consistency_config,
)


class _CountingEngine(FakeConsensusEngine):
    """Serves one candidate then counts any further draws."""

    def __init__(self, candidates):
        super().__init__(candidates)
        self._queue = list(candidates)
        self.draws = 0

    def propose_with_consensus(self, unit, context, *, failures=None,
                               prev_candidate=None, n_samples=None,
                               attempt=0):
        self.draws += 1
        if self._queue:
            self._candidates = [self._queue.pop(0)]
        return super().propose_with_consensus(
            unit, context, failures=failures,
            prev_candidate=prev_candidate, n_samples=n_samples,
            attempt=attempt)


def _orch(repo, engine, *, injection=True):
    from capybase.orchestrator import Orchestrator
    cfg = _self_consistency_config(repo)
    cfg.future.enable_empty_fast_fail = False
    cfg.future.enable_unit_variant_injection = injection
    cfg.policy.max_retries_per_unit = 3
    cfg.validation.enable_per_unit_syntax_check = True
    return Orchestrator(cfg, repo=str(repo), resolution_engine=engine,
                        out=lambda *_a, **_k: None)


def test_injection_repairs_before_the_next_draw(conflicted_repo):
    """The string family: one broken model draw, then the deterministic
    variant resolves the unit — the engine draws ONCE."""
    repo = conflicted_repo["repo"]
    # the candidate is a plausible function BODY (the unit's region
    # replaces the marker block INSIDE the function) — the fixture from
    # the first cut wasn't, and the close-variant correctly couldn't
    # parse a module-level statement under `def greet():`.
    engine = _CountingEngine([
        _cand("    return 'unterminated", cid="broken-1"),
        _cand("    return 'should-not-draw'\n", cid="should-not-draw"),
    ])
    orch = _orch(repo, engine)
    result = orch.run()
    assert engine.draws == 1, "the variant must replace the second draw"
    assert not result.escalated, result.reason
    evs = [(e.event_type, e.payload) for e in orch.journal.read_events()]
    injected = [p for t, p in evs if t == "unit_variant_injected"]
    assert injected and injected[0]["provenance"] == (
        "deterministic_string_close")
    accepted = [p for t, p in evs if t == "candidate_accepted"]
    assert accepted and accepted[0].get("via") in (
        None, "unit_loop") or accepted  # the accepted candidate exists
    # the accepted candidate IS the deterministic variant
    acc_ids = [p.get("candidate_id") for t, p in evs
               if t == "candidate_accepted"]
    assert any(i and i.endswith(":detvar") for i in acc_ids), acc_ids


def test_injection_flag_off_keeps_the_model_loop(conflicted_repo):
    """With the injection pinned off (the band-test precedent's flag),
    the loop redraws from the model as before."""
    repo = conflicted_repo["repo"]
    engine = _CountingEngine([
        _cand("    return 'unterminated", cid="broken-1"),
        _cand("    return 42\n", cid="model-fix"),
    ])
    orch = _orch(repo, engine, injection=False)
    result = orch.run()
    assert engine.draws == 2, "no injection — the model redraws"
    assert not result.escalated, result.reason
    assert not [e for e in orch.journal.read_events()
                if e.event_type == "unit_variant_injected"]


def test_freeze_declines_out_of_region_repairs():
    """THE FREEZE (M12-1's law, first live use): a variant whose changed
    line falls OUTSIDE the unit's region (in the surrounding original)
    declines whole — journaled with the changed lines and the region."""
    import subprocess
    import tempfile
    from pathlib import Path
    from types import SimpleNamespace

    from capybase.conflict_model import CandidateResolution, ConflictSide, ConflictUnit
    from capybase.orchestrator import Orchestrator
    from capybase.config import Config
    from tests.conftest import git

    td = tempfile.mkdtemp()
    repo = Path(td) / "r"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "k.txt").write_text("x\n")
    git(repo, "add", "-A")
    git(repo, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "b")
    cfg = Config()
    cfg.model.model = "fake"
    orch = Orchestrator(cfg, repo=str(repo), resolution_engine=None)

    # The mismatch must SURVIVE the splice OUTSIDE the region: the
    # region replaces line 2 only (plain text — _blank_markers only
    # blanks COMPLETE marker blocks, so orphaned separators would stay
    # literal and break the parse); the ')' closing while '[' pends sits
    # on line 3 (the original's own text). The scan finds it there; the
    # flip variant PARSES (the multi-line list closes) but its changed
    # line falls outside the unit's span -> the freeze declines whole.
    original = ("def f():\n"          # line 0
                "    y = [g(1),\n"    # line 1 — '[' opens
                "    MID,\n"          # line 2 — THE REGION (span (2,2))
                "    h(2))\n")        # line 3 — ')' vs pending '['
    unit = ConflictUnit(
        session_id="s", step_index=1, path="a.py", language="python",
        unit_id="a.py:2-2", unit_kind="text_marker_block",
        marker_span=(2, 2),
        base=ConflictSide(label="BASE", text=""),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text="    ok\n"),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text="    ok\n"),
        original_worktree_text=original)
    cand = CandidateResolution(
        candidate_id="c", unit_id=unit.unit_id, model_name="m",
        prompt_version="v", resolved_text="    ok,\n")
    validation = SimpleNamespace(
        passed=False, hard_failures=[SimpleNamespace(
            validator="syntax", severity="error",
            message=("SyntaxError: closing parenthesis ')' does not "
                     "match opening parenthesis '[' (at line 4)"),
            detail={})])
    got = orch._try_unit_deterministic_variant(unit, cand, validation)
    assert got is None
    declines = [e.payload for e in orch.journal.read_events()
                if e.event_type == "unit_variant_freeze_declined"]
    assert declines, "the out-of-region repair must be journaled"
    # the candidate's trailing newline contributes an empty line to the
    # region ([2, 3]); the mismatch line (idx 4) falls OUTSIDE it.
    assert declines[0]["region"] == [2, 3]
    assert declines[0]["changed_lines"] == [4]


def test_stale_pending_slot_does_not_block_later_units(conflicted_repo):
    """S30-16b: a pending variant left stale (its unit's loop broke
    between set and consume) must not block every LATER unit's
    injection — the slot is per-current-unit; an entry for a DIFFERENT
    unit is overwritten, an entry for THIS unit means the one-per-unit
    injection already fired."""
    repo = conflicted_repo["repo"]
    engine = _CountingEngine([
        _cand("    return 'unterminated", cid="broken-1"),
        _cand("    return 'should-not-draw'", cid="second"),
    ])
    orch = _orch(repo, engine)
    # simulate the stale slot: a prior unit's injection never consumed
    from capybase.conflict_model import CandidateResolution
    orch._pending_unit_variant = {
        "unit_id": "other/file.py:9:9",
        "candidate": CandidateResolution(
            candidate_id="stale", unit_id="other/file.py:9:9",
            model_name="deterministic",
            prompt_version="deterministic_unit_variant",
            resolved_text="x\n",
            provenance="deterministic_string_close")}
    result = orch.run()
    assert not result.escalated, result.reason
    assert engine.draws == 1, "the stale slot must not force a model draw"
    injected = [e for e in orch.journal.read_events()
                if e.event_type == "unit_variant_injected"]
    assert injected, "the injection must fire despite the stale slot"
