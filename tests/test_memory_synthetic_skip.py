"""FU-S31F.3 (S31F-REVIEW2's find): the memory seam never records
synthetic mechanism units as merge examples.

zenodo-hdiff-0057's chain: the true_side portfolio shipped the
deterministic side swap (PASS 1.0) while the stage unit's LLM repair
leg accepted a 17-line fragment into result.outcomes — and
_record_outcomes_to_memory recorded it as a POSITIVE example, teaching
exact_reuse/RAG to replay a mechanism-internal artifact as a merge
resolution. The superseded-skip precedent now extends to synthetic
units (the conflict observation still counts them — its
every-outcome contract).
"""

from __future__ import annotations

from pathlib import Path

from capybase.config import Config
from capybase.conflict_model import (
    CandidateResolution, ConflictSide, ConflictUnit,
)
from capybase.orchestrator import Orchestrator, StepResult, UnitOutcome


class _Journal:
    def __init__(self) -> None:
        self.events = []

    def emit(self, name, payload, **kw):
        self.events.append((name, payload))


class _Store:
    def __init__(self) -> None:
        self.records = []

    def append(self, experience, **kw):
        self.records.append(experience)


class _FakeOrch:
    step = 1
    session_id = "sess-test"

    def __init__(self) -> None:
        self.config = Config()
        self.journal = _Journal()
        self.memory_store = _Store()
        self.repo = Path(".")
        self._synthetic_unit_mechanism = (
            Orchestrator._synthetic_unit_mechanism.__get__(self))
        self.observations = []
        self.context_builder = type("CB", (), {})()  # no retriever

    def _record_conflict_observation(self, unit, escalated):
        self.observations.append((unit.unit_id, escalated))

    def _merge_resolution_features(self, features, outcome, accepted):
        return dict(features)

    def _history_features_for(self, unit):
        return {}

    def _region_kind_for(self, unit):
        return ""

    def _conflict_shape_for(self, unit):
        return ""


def _unit(unit_id="src/big.rs:1:0") -> ConflictUnit:
    return ConflictUnit(
        session_id="s", step_index=1, path="src/big.rs",
        language="rust", unit_id=unit_id,
        base=ConflictSide(label="BASE", text="b"),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text="c"),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text="r"),
        original_worktree_text="", marker_span=None,
        unit_kind="whole_file",
    )


def _cand(text, provenance="plain_llm") -> CandidateResolution:
    return CandidateResolution(
        candidate_id="x:1", unit_id="src/big.rs:1:0",
        model_name="test", prompt_version="t", resolved_text=text,
        provenance=provenance,
    )


def _result(pairs) -> StepResult:
    r = StepResult(step_index=1)
    for unit, cand in pairs:
        o = UnitOutcome(unit=unit)
        o.accepted = cand
        r.outcomes.append(o)
    return r


def test_synthetic_units_skip_memory_but_count_observations():
    fake = _FakeOrch()
    stage = _unit("src/big.rs:true_side_stage")
    plain = _unit("src/big.rs:1:0")
    res = _result([(stage, _cand("frag\nlines\n")),
                   (plain, _cand("full resolution\n"))])
    Orchestrator._record_outcomes_to_memory(fake, res)
    # the ordinary unit records; the synthetic one does not
    assert len(fake.memory_store.records) == 1
    assert fake.memory_store.records[0].unit_id == "src/big.rs:1:0"
    # the conflict observation counted BOTH (its every-outcome contract)
    assert fake.observations == [
        ("src/big.rs:true_side_stage", False),
        ("src/big.rs:1:0", False)]
    # the skip is journaled with the mechanism named
    skips = [p for n, p in fake.journal.events if n == "memory_skip"]
    assert len(skips) == 1
    assert skips[0]["mechanism"] == "true_side_portfolio"


def test_all_synthetic_family_skips_ordinary_records():
    fake = _FakeOrch()
    res = _result([
        (_unit("src/a.rs:true_side_stage"), _cand("x\n")),
        (_unit("src/a.rs:wholesale_winner_floor"), _cand("x\n")),
        (_unit("src/a.rs:core"), _cand("x\n")),
    ])
    Orchestrator._record_outcomes_to_memory(fake, res)
    assert fake.memory_store.records == []
    assert len(fake.observations) == 3  # observations still unconditional


def test_shared_stage_suffix_reports_the_candidates_mechanism():
    """Three rungs mint the SAME whole-file stage id (the true-side
    portfolio, the whole-side repair rung, the side-takeover rescue) —
    the memory skip must name the rung that actually built the unit
    (the candidate's model_name), not the portfolio's."""
    fake = _FakeOrch()
    unit = _unit("src/a.rs:true_side_stage")
    cand = CandidateResolution(
        candidate_id="src/a.rs:true_side_stage:current",
        unit_id=unit.unit_id, model_name="whole_side_repair",
        prompt_version="whole_side_repair.v1", resolved_text="x\n",
        provenance="deterministic_source_current_only_stage")
    Orchestrator._record_outcomes_to_memory(fake, _result([(unit, cand)]))
    assert fake.memory_store.records == []
    skips = [p for n, p in fake.journal.events if n == "memory_skip"]
    assert skips and skips[0]["mechanism"] == "whole_side_repair"


def test_synthetic_suffix_outside_the_id_map_still_skips_memory():
    """The deletion-respect arms mint whole-file stage ids the id map
    does not list; their accepted outcomes must still never ride the
    store as positive merge examples (region sides, file resolution)."""
    fake = _FakeOrch()
    unit = _unit("src/a.rs:deletion_respect_swap")
    cand = CandidateResolution(
        candidate_id="src/a.rs:deletion_respect_swap:current",
        unit_id=unit.unit_id, model_name="deletion_respect_swap",
        prompt_version="deletion_respect_swap.v1", resolved_text="x\n",
        provenance="deterministic_source_current_only")
    Orchestrator._record_outcomes_to_memory(fake, _result([(unit, cand)]))
    assert fake.memory_store.records == []


_SIDE_CUR = (
    "alpha();\nkeep_one();\ncur_two();\ncur_three();\ncur_four();\n"
    "cur_five();\n")
_SIDE_REP = (
    "alpha();\nkeep_one();\nrep_two();\nrep_three();\nrep_four();\n"
    "rep_five();\n")


def test_side_flip_landing_writes_no_experience_record():
    """The both-rewrite adjudication's flip lands a whole-file take on a
    unit copied from the MARKER unit. The landed tuple flows through the
    landing into the memory writer: the store must not gain a positive
    merge example whose sides describe a region and whose resolution is
    the entire side — a later same-shape region conflict on that path
    would be offered the whole file verbatim."""
    from types import SimpleNamespace as _NS

    fake = _FakeOrch()
    fake.git = _NS(repo=Path("."), read_stage_blob=lambda p, s: {
        2: _SIDE_CUR.encode(), 3: _SIDE_REP.encode()}[s])
    fake.verification = _NS(verify_file=lambda *a, **k: _NS(
        passed=True, hard_failures=[], resolved_text=None))
    fake._adjudicate_whole_side_pick = lambda *a, **k: {
        "choice": "replayed", "confidence": 0.95,
        "reason": "both sides rewrote the file; neither supersedes"}
    marker = ConflictUnit(
        session_id="s", step_index=1, path="src/both.py",
        language="python", unit_id="src/both.py:u1",
        conflict_type="UU", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text="alpha();\n"),
        current=ConflictSide(
            label="CURRENT_UPSTREAM_SIDE", text=_SIDE_CUR),
        replayed=ConflictSide(
            label="REPLAYED_COMMIT_SIDE", text=_SIDE_REP),
        original_worktree_text="", marker_span=(9, 60),
    )
    take_cand = CandidateResolution(
        candidate_id="src/both.py:u1:llm", unit_id=marker.unit_id,
        model_name="m", resolved_text=_SIDE_CUR, prompt_version="t")
    out = Orchestrator._both_rewrite_take_gate(
        fake, "src/both.py", "python", _SIDE_CUR, [(marker, take_cand)])
    assert out is not None and out[0] == "flip", out
    ((wf_unit, wf_cand),) = out[1]
    res = _result([(wf_unit, wf_cand)])
    Orchestrator._record_outcomes_to_memory(fake, res)
    assert fake.memory_store.records == []
    skips = [p for n, p in fake.journal.events if n == "memory_skip"]
    assert skips and skips[0]["mechanism"] == "side_collapse_gate"
