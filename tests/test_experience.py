"""P73 (S29-253's M6-F): the repair EXPERIENCE store — every
successful repair yields problem + plan + evidence + outcome with
provenance; today's model repair becomes tomorrow's deterministic
mechanism (P74's raw material)."""

from __future__ import annotations

import json

import pytest

from capybase.experience import (
    PROVENANCES,
    PROVENANCE_DETERMINISTIC_PROVEN,
    PROVENANCE_HUMAN_ACCEPTED,
    PROVENANCE_MODEL_PLAN_CAUSALLY_VERIFIED,
    ExperienceStore,
    RepairExperience,
)


def test_provenance_ladder_is_the_drafts_four():
    assert PROVENANCES == (
        "DETERMINISTIC_PROVEN",
        "MODEL_PLAN_CAUSALLY_VERIFIED",
        "HUMAN_ACCEPTED",
        "POST_MERGE_CI_CONFIRMED",
    )


def test_store_round_trip(tmp_path):
    store = ExperienceStore(tmp_path / "sessions" / "s1"
                            / "experience.jsonl")
    exp = RepairExperience(
        provenance=PROVENANCE_DETERMINISTIC_PROVEN,
        problem_keys=("D0:caller.py:old", "D1:caller2.py:old"),
        problem_evidence=("same evolved symbol 'old'",),
        plan_id="deterministic-abc123",
        plan_origin="deterministic",
        mechanisms=("edit_rename_propagation",),
        files=("caller.py", "caller2.py"),
        rewrites=(("old", "new"),),
        rounds=1, candidate_fingerprint="fp123",
        obligations=("PC-1",))
    store.append(exp)
    loaded = store.load()
    assert len(loaded) == 1
    got = loaded[0]
    assert got.provenance == exp.provenance
    assert got.problem_keys == exp.problem_keys
    assert got.rewrites == exp.rewrites
    assert got.obligations == ("PC-1",)
    assert got.schema_version == 1
    assert got.created_at                 # auto-stamped


def test_load_tolerates_corruption(tmp_path):
    """A corrupt line skips, never fails — experience must never be
    worth breaking a run over."""
    store = ExperienceStore(tmp_path / "exp.jsonl")
    store.append(RepairExperience(
        provenance=PROVENANCE_MODEL_PLAN_CAUSALLY_VERIFIED,
        problem_keys=("D0:a.py:x",), problem_evidence=(),
        plan_id="m-1", plan_origin="model",
        mechanisms=("typed_REPLACE_REGION",), files=("a.py",),
        rewrites=(("a", "b"),), rounds=2))
    with store.path.open("a") as fh:
        fh.write("{not json at all\n")
        fh.write(json.dumps({"provenance": "junk"}) + "\n")  # no plan
    store.append(RepairExperience(
        provenance=PROVENANCE_DETERMINISTIC_PROVEN,
        problem_keys=("D1:b.py:y",), problem_evidence=(),
        plan_id="d-2", plan_origin="deterministic",
        mechanisms=("declaration_injection",), files=("b.py",),
        rewrites=(), rounds=1))
    loaded = store.load()
    assert len(loaded) == 2
    assert [e.plan_id for e in loaded] == ["m-1", "d-2"]


def test_load_missing_file_is_empty(tmp_path):
    assert ExperienceStore(tmp_path / "nope.jsonl").load() == []


def test_shapes_not_contents():
    """The record carries the transformation SHAPES (rewrites pairs),
    never file contents — P74's raw material without the bulk."""
    exp = RepairExperience(
        provenance=PROVENANCE_MODEL_PLAN_CAUSALLY_VERIFIED,
        problem_keys=("D0:a.py:f",), problem_evidence=(),
        plan_id="m-1", plan_origin="model",
        mechanisms=("typed_REPLACE_REGION",), files=("a.py",),
        rewrites=(("connect('h')", "connect('h', 8080)"),),
        rounds=1)
    d = exp.to_dict()
    blob = json.dumps(d)
    assert "connect('h', 8080)" in blob          # the SHAPE rides
    assert d["plan"]["evidence_obligations"] == []


# --- the orchestrator integration -------------------------------------------


@pytest.fixture(autouse=True)
def _no_side_picker(monkeypatch):
    """The integration tests must route through the causal repair (the
    side-picker would accept main's side verbatim and never reach
    it) — and the provenance assertions need the store written."""
    monkeypatch.setenv("CAPYBASE_DISABLE_TEST_GATED_SIDE", "1")


def test_golden_repair_writes_deterministic_proven(tmp_path):
    """The end-to-end pin: the golden deterministic repair's session
    carries an experience record with DETERMINISTIC_PROVEN, the
    problem keys, the plan's mechanisms, and the journal event."""
    from pathlib import Path
    from tests.test_causal_repair_loop import (
        ConflictThenRepairClient, _config, _golden_repo, _journal,
        GATE)
    from capybase.candidate_ref import run_candidate_rebase
    from capybase.resolution_engine import ResolutionEngine
    repo = _golden_repo(tmp_path, "exp-golden")
    report = run_candidate_rebase(
        _config(repo, GATE), repo, "main",
        resolution_engine=ResolutionEngine(
            _config(repo, GATE).model, client=ConflictThenRepairClient()))
    assert report.would_succeed, report.summary()
    # the store rides the SESSION root (journal.paths.root)
    store = ExperienceStore(Path(report.state_path).parent
                            / "session" / "experience.jsonl")
    records = store.load()
    assert records, "the successful repair must leave experience"
    rec = records[0]
    assert rec.provenance == PROVENANCE_DETERMINISTIC_PROVEN
    assert rec.plan_origin == "deterministic"
    assert rec.problem_keys
    assert rec.rewrites
    events = _journal(report)
    kinds = [e["event_type"] for e in events]
    assert "causal_repair_experience" in kinds


def test_model_repair_writes_causally_verified(tmp_path):
    """The model-path provenance: the model's plan, causally verified
    by the re-gate, lands as MODEL_PLAN_CAUSALLY_VERIFIED."""
    from pathlib import Path
    from tests.test_causal_repair_loop import (
        ConflictThenRepairClient, _config, _golden_repo, GATE)
    from capybase.candidate_ref import run_candidate_rebase
    from capybase.resolution_engine import ResolutionEngine

    from capybase.adapters.llm_openai import LLMResponse

    class TwoTokenClient(ConflictThenRepairClient):
        def complete(self, messages, *, model, temperature,
                     max_tokens, json_mode):
            prompt = messages[-1]["content"] if messages else ""
            if "NOT a re-merge" in prompt:
                return LLMResponse(text=json.dumps({
                    "kind": "UPDATE_CALL", "file": "caller.py",
                    "old_call": "m.CurrentDefaultDatabase()",
                    "new_call": "m.dflt()",
                    "rationale": "the renamed API"}))
            self.calls += 1
            return LLMResponse(text=json.dumps({
                "resolved_text": ("    def dflt(self):\n"
                                  "        return 'x'"),
                "explanation": "merge",
                "self_reported_confidence": 0.9}))

    repo = _golden_repo(tmp_path, "exp-model")
    report = run_candidate_rebase(
        _config(repo, GATE), repo, "main",
        resolution_engine=ResolutionEngine(
            _config(repo, GATE).model, client=TwoTokenClient()))
    assert report.would_succeed, report.summary()
    store = ExperienceStore(Path(report.state_path).parent
                            / "session" / "experience.jsonl")
    records = store.load()
    assert records
    rec = records[0]
    assert rec.provenance == PROVENANCE_MODEL_PLAN_CAUSALLY_VERIFIED
    assert rec.plan_origin == "model"
    assert "typed_UPDATE_CALL" in rec.mechanisms


def test_unknown_provenance_is_not_an_experience(tmp_path):
    """The ladder is CLOSED: an unknown provenance is junk, not a
    forward-compatibility hole."""
    store = ExperienceStore(tmp_path / "exp.jsonl")
    with store.path.open("w") as fh:
        fh.write(json.dumps({
            "provenance": "MADE_UP",
            "plan": {"plan_id": "x"},
            "problem": {}, "outcome": {}}) + "\n")
        fh.write(json.dumps({
            "provenance": PROVENANCE_HUMAN_ACCEPTED,
            "plan": {"plan_id": "h-1"}, "problem": {},
            "outcome": {}}) + "\n")
    loaded = store.load()
    assert [e.plan_id for e in loaded] == ["h-1"]


def test_a_store_failure_is_observable_not_silent(tmp_path, monkeypatch):
    """Fail-open, but OBSERVABLE: a store append failure journals
    causal_repair_experience_failed while the success stands."""
    from tests.test_causal_repair_loop import (
        ConflictThenRepairClient, _config, _golden_repo, _journal, GATE)
    from capybase.candidate_ref import run_candidate_rebase
    from capybase.resolution_engine import ResolutionEngine
    from capybase.experience import ExperienceStore as RealStore

    def broken_append(self, experience):
        raise OSError("disk full")

    monkeypatch.setattr(RealStore, "append", broken_append)
    repo = _golden_repo(tmp_path, "exp-fail")
    report = run_candidate_rebase(
        _config(repo, GATE), repo, "main",
        resolution_engine=ResolutionEngine(
            _config(repo, GATE).model,
            client=ConflictThenRepairClient()))
    assert report.would_succeed, report.summary()   # the success stands
    kinds = [e["event_type"] for e in _journal(report)]
    assert "causal_repair_experience_failed" in kinds
    assert "causal_repair_succeeded" in kinds


def test_gate_b_instrumentation_rides_the_golden_run(tmp_path):
    """P75 Gate B's inline events on the golden deterministic repair:
    regressions_detected, diagnostic_families, repair_clusters,
    root_lineage (eliminated), obligations_accounting, and
    repair_authority (the full evidence ledger of the winning plan)."""
    from tests.test_causal_repair_loop import (
        ConflictThenRepairClient, _config, _golden_repo, _journal, GATE)
    from capybase.candidate_ref import run_candidate_rebase
    from capybase.resolution_engine import ResolutionEngine
    repo = _golden_repo(tmp_path, "gateb")
    report = run_candidate_rebase(
        _config(repo, GATE), repo, "main",
        resolution_engine=ResolutionEngine(
            _config(repo, GATE).model,
            client=ConflictThenRepairClient()))
    assert report.would_succeed, report.summary()
    events = {e["event_type"]: e["payload"]
              for e in _journal(report)}
    assert "regressions_detected" in events
    assert events["regressions_detected"]["roots"] == 1
    assert "diagnostic_families" in events
    assert events["diagnostic_families"]["count"] >= 1
    assert "repair_clusters" in events
    assert events["repair_clusters"]["files"] >= 1
    lineage = events["root_lineage"]
    assert lineage["eliminated"] == 1 and lineage["persistent"] == 0
    assert events["obligations_accounting"]["preserved"] >= 0
    authority = events["repair_authority"]
    assert authority["origin"] == "deterministic"
    assert authority["operations"][0]["evidence"]


def test_repair_authority_survives_a_store_failure(tmp_path, monkeypatch):
    """The S29-297 lesson applied to the new event: the authority
    record emits BEFORE the experience try — a broken store must
    never eat it (the S29-303 review's probe)."""
    from tests.test_causal_repair_loop import (
        ConflictThenRepairClient, _config, _golden_repo, _journal, GATE)
    from capybase.candidate_ref import run_candidate_rebase
    from capybase.resolution_engine import ResolutionEngine
    from capybase.experience import ExperienceStore as RealStore

    def broken_append(self, experience):
        raise OSError("disk full")

    monkeypatch.setattr(RealStore, "append", broken_append)
    repo = _golden_repo(tmp_path, "authority-fail")
    report = run_candidate_rebase(
        _config(repo, GATE), repo, "main",
        resolution_engine=ResolutionEngine(
            _config(repo, GATE).model,
            client=ConflictThenRepairClient()))
    assert report.would_succeed, report.summary()
    events = {e["event_type"]: e["payload"]
              for e in _journal(report)}
    assert "repair_authority" in events          # the record stands
    assert "causal_repair_experience_failed" in events  # the store's
    # failure is observable (S29-297) AND did not eat the authority
    assert events["repair_authority"]["operations"][0]["evidence"]


def test_rr22_38_non_dict_lines_skip_and_the_read_never_raises(tmp_path,
                                                               monkeypatch):
    """RR22-38 (fails pre-fix — the WHOLE load crashed): a valid-JSON
    NON-DICT line (42, "corrupt", [1,2]) reached d.get() and raised
    AttributeError straight through the narrow (KeyError, TypeError,
    ValueError) guard — one stray debug line killed the cross-session
    knowledge base; and read_text sat outside any OSError guard (the
    exists()-then-read rotation race)."""
    import json

    from capybase.experience import (
        PROVENANCES, ExperienceStore, RepairExperience,
    )
    good = RepairExperience(
        provenance=PROVENANCES[0], problem_keys=("k",), problem_evidence=("e",),
        plan_id="p1", plan_origin="o", mechanisms=("m",),
        files=("f",), rewrites=(("a", "b"),), rounds=1)
    p = tmp_path / "experience.jsonl"
    p.write_text("\n".join([
        json.dumps(good.to_dict()),
        "42",
        '"corrupt"',
        "[1, 2]",
        "true",
        "not json",
    ]) + "\n")
    out = ExperienceStore(p).load()
    assert len(out) == 1
    assert out[0].plan_id == "p1"
    # the rotation race: the file vanishes between exists() and read
    def gone(*a, **k):
        raise FileNotFoundError("rotated")
    monkeypatch.setattr("pathlib.Path.read_text", gone)
    assert ExperienceStore(p).load() == []
