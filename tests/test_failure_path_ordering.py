"""Failure-path ordering test (sprint-23 cycle A; RR49-16 rebuilt).

RR49-16: the old module promised "a synthetic conflict driven through
the full failure path" but carried a placeholder (a constant asserted
against itself) and getattr tautologies. The walkthrough below is the
REAL drive now — both sides syntactically broken, every model
candidate invalid, the pipeline observed through its own journal. The
pinned order is the OBSERVED one (the old docstring's 1-10 chain was
stale narration — the deterministic portfolio precedes the LLM core
in the current pipeline):

  1. The portfolio's deterministic attempts (combination, exact
     reuse, raw splice) — all decline, BEFORE any model call
  2. Model resolution: candidates drawn and rejected
  3. The whole-file repair loop, with the four deterministic rungs in
     their fixed order (parameter coherence → hunk substitution →
     seam delimiter → dup eradication)
  4. F1 tier-1's trigger check, after the rungs
  5. The side-takeover rescue probe and decline, after tier-1
  6. Escalation — the run's outcome
"""
from __future__ import annotations

import subprocess

import pytest


def test_failure_path_walkthrough(tmp_path):
    """The promised walkthrough (RR49-16): a synthetic conflict — both
    sides syntactically broken so no takeover side can compile, every
    model candidate invalid — driven through the REAL pipeline; the
    journal's first-occurrence order pins each mechanism stage against
    its successor, and the run lands at escalation."""
    from capybase.orchestrator import Orchestrator
    from tests.test_orchestrator import (
        FakeConsensusEngine, _cand, _self_consistency_config)

    repo = tmp_path / "wf"
    repo.mkdir()

    def git(*a, check=True):
        return subprocess.run(
            ["git", "-C", str(repo)] + list(a),
            capture_output=True, text=True, check=check)

    git("init", "-q", "-b", "main")
    git("config", "user.email", "t@t")
    git("config", "user.name", "t")
    (repo / "app.py").write_text("def greet():\n    return 'hello'\n")
    git("add", "app.py"); git("commit", "-qm", "base")
    git("branch", "feat"); git("checkout", "-q", "feat")
    (repo / "app.py").write_text("def greet():\n    return 'howdy'(\n")
    git("add", "app.py"); git("commit", "-qm", "rep")
    git("checkout", "-q", "main")
    (repo / "app.py").write_text("def greet():\n    return 'hi'(\n")
    git("add", "app.py"); git("commit", "-qm", "up")
    git("checkout", "-q", "feat")
    assert git("rebase", "main", check=False).returncode != 0

    engine = FakeConsensusEngine([
        _cand("    return 'hi'(", cid="a-broken"),
        _cand("    return 'howdy'(", cid="b-broken"),
    ])
    orch = Orchestrator(
        _self_consistency_config(repo), repo=str(repo),
        resolution_engine=engine, out=lambda *_a, **_k: None)
    result = orch.run()
    assert result.escalated, (
        "the all-decline chain must land at escalation, got "
        f"{result.reason}")

    events = [e.event_type for e in orch.journal.read_events()]
    first = {}
    for i, e in enumerate(events):
        first.setdefault(e, i)

    def before(a, b):
        assert a in first and b in first, (
            f"stage event missing: {a!r}/{b!r} of {sorted(first)}")
        assert first[a] < first[b], (a, b, first[a], first[b])

    # 1. the portfolio's deterministic attempts precede the LLM core
    before("combination_declined", "candidate_generated")
    before("exact_reuse_skipped", "candidate_generated")
    before("raw_splice_collision", "candidate_generated")
    # 2. model resolution: drawn, then every candidate rejected
    before("candidate_generated", "candidate_rejected")
    # 3. the whole-file repair loop runs after the LLM core, and the
    #    four deterministic rungs fire inside it in their fixed order
    before("candidate_rejected", "whole_file_repair")
    before("whole_file_repair", "parameter_coherence_repair_skipped")
    before("parameter_coherence_repair_skipped",
           "hunk_substitution_declined")
    before("hunk_substitution_declined", "seam_delimiter_declined")
    before("seam_delimiter_declined", "dup_eradication_declined")
    # 4. F1 tier-1's trigger check, after the rungs
    before("dup_eradication_declined", "f1_tier1_trigger_check")
    # 5. the side-takeover rescue, after tier-1 (probe then decline —
    #    neither broken side can compile)
    before("f1_tier1_trigger_check", "side_takeover_rescue_probe")
    before("side_takeover_rescue_probe", "side_takeover_rescue_declined")
    # 6. escalation is the run's outcome (asserted above) — the last
    #    mechanism event the journal carries precedes it
    assert events, "the journal recorded no mechanism events"


def test_prompt_instrumentation_outside_branches():
    """The prompt_composition event must not reference undefined vars.

    The original bug: instrumentation was inside an if/elif branch
    where `prompt` might not be assigned. The fix places it after all
    branches. This test verifies the pattern by checking the code.
    """
    import inspect
    import capybase.orchestrator as orch_mod
    source = inspect.getsource(orch_mod)
    # Find the prompt_composition emit
    assert '"prompt_composition"' in source
    # The emit should be at the same indent level as the if/elif,
    # not nested inside one branch (a rough structural check)
    lines = source.split('\n')
    for i, ln in enumerate(lines):
        if '"prompt_composition"' in ln:
            # Check surrounding context isn't deeply nested inside a branch
            # (the emit should be at the loop level, not inside an elif)
            prev_nonblank = next(
                (lines[j] for j in range(i - 1, max(0, i - 10), -1)
                 if lines[j].strip()), "")
            assert "elif" not in prev_nonblank or "else:" in prev_nonblank, (
                f"prompt_composition may be inside a conditional branch "
                f"(line {i+1}, prev: {prev_nonblank.strip()[:60]})"
            )
            break


def test_with_variant_rejects_unknown_fields():
    """PromptProfile.with_variant() must reject unknown field names."""
    from capybase.prompt_profile import PromptProfile
    p = PromptProfile()
    with pytest.raises(ValueError, match="Unknown"):
        p.with_variant(nonexistent_field=42)


def test_with_variant_accepts_all_known_fields():
    """PromptProfile.with_variant() accepts every declared field."""
    import dataclasses
    from capybase.prompt_profile import PromptProfile
    p = PromptProfile()
    for f in dataclasses.fields(PromptProfile):
        # Each field should be accepted (with its current value)
        variant = p.with_variant(**{f.name: getattr(p, f.name)})
        assert variant is not p  # returns a new instance
        assert getattr(variant, f.name) == getattr(p, f.name)  # same value


def test_accept_r3_constructs_outcome_without_import_error():
    """s27-71 (fifth-pass B2): _accept_r3 imported UnitOutcome from
    conflict_model — where it does not exist (it is defined in
    orchestrator.py) — so the R3 accept path raised ImportError the first
    time a diverse-temperature candidate won. Drive the real method
    with stub state."""
    from types import SimpleNamespace

    from capybase.orchestrator import Orchestrator

    emitted = []

    class _Journal:
        def emit(self, *args, **kwargs):
            emitted.append(args)

    recorded = []
    # RR29-33: the seat now consults strictness BEFORE building the
    # outcome (strict=False ⇒ "" ⇒ accept) and records the attempt.
    from capybase.orchestrator import Orchestrator as _Orch
    stub = SimpleNamespace(
        journal=_Journal(), step=1,
        config=SimpleNamespace(
            routing=SimpleNamespace(enabled=False)),
        strictness=SimpleNamespace(strict=False, mode="off"),
        _record_resolution_attempt=lambda *a, **k: recorded.append((a, k)),
    )
    stub._strictness_blocks_pre_llm = \
        _Orch._strictness_blocks_pre_llm.__get__(stub)
    unit = SimpleNamespace(unit_id="src/a.rs:1:0", path="src/a.rs")
    cand = SimpleNamespace(candidate_id="src/a.rs:1:0:r3")
    validation = SimpleNamespace(passed=True)
    outcome = Orchestrator._accept_r3(stub, unit, cand, validation, None)
    assert outcome.accepted is cand
    assert outcome.mechanism == "r3_best_of_n"
    # RR29-33: the REAL validation rides (the old None erased the
    # audit funnel's record of what passed)
    assert outcome.validation is validation
    assert recorded, "the accept must ride the attribution funnel"
    assert emitted and emitted[0][0] == "candidate_accepted"
