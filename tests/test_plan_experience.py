"""RP14 (M8-L): the flywheel feed — accepted planner replays append
to the P73 store with ReplayPlanner provenance; P74's miner
consumes unchanged (the aggregate loader's bar admits the shape).
"""

from __future__ import annotations

import json
from pathlib import Path

from capybase.adapters.llm_openai import LLMResponse
from capybase.candidate_ref import run_candidate_rebase
from capybase.config import Config
from capybase.experience import (
    PROVENANCE_DETERMINISTIC_PROVEN,
    ExperienceStore,
    RepairExperience,
)
from capybase.patch_map.partial import (
    ObligationState,
    PatchObligation,
)
from capybase.replay_plan import build_replay_plan
from capybase.resolution_engine import ResolutionEngine

from tests.conftest import git


def _ob(oid, post=("    return 10",), span=(2, 2), path="f.py"):
    return PatchObligation(
        obligation_id=oid, path=path, operation="MODIFY",
        source_span=span, target_span=span,
        preimage=("    return 1",), postimage=tuple(post),
        state=ObligationState.RESOLVED_RESIDUAL,
        replacement=tuple(post))


def test_from_replay_plan_shapes_the_example():
    obligations = [_ob("O1"), _ob("O2", post=("C2",))]
    plan = build_replay_plan(
        obligations, source_commit="cafe", target_tree="tree1",
        satisfied_oids=["O2"],
        transport_ops={"O1": {"file": "f.py", "span": (2, 2),
                              "content": ("    return 10",)}})
    assert plan is not None
    record = RepairExperience.from_replay_plan(
        plan, stopped_oid="c0", provider="provider-alpha")
    assert record.provenance == PROVENANCE_DETERMINISTIC_PROVEN
    assert record.plan_origin == "replay-planner"
    assert record.plan_id == plan.plan_id
    assert record.problem_keys == ("O1", "O2")
    assert record.obligations == ("O1", "O2")
    assert record.mechanisms == ("direct",)
    assert record.files == ("f.py",)
    assert record.rewrites == ()      # a transport: honestly empty
    assert record.rounds == 0         # discharged pre-resolver
    assert record.stopped_oid == "c0"
    assert record.candidate_fingerprint == ""   # no candidate: a transport
    assert record.problem_evidence[0] == "provider: provider-alpha"
    # the round trip through the store (P74's consumption bar)
    d = record.to_dict()
    back = RepairExperience.from_dict(d)
    assert back is not None and back.plan_id == record.plan_id
    assert back.stopped_oid == "c0"
    # a record stored before the stopped commit had its own key loads
    # with none (nothing read the old spelling as an identity)
    d["outcome"].pop("stopped_oid")
    older = RepairExperience.from_dict(d)
    assert older is not None and older.stopped_oid == ""
    assert back.provenance == PROVENANCE_DETERMINISTIC_PROVEN


def test_transformed_pairs_ride_as_rewrites():
    from tests.candidate_transformation import CandidateTransformation
    obligations = [_ob("O1", post=("    return bar(1)",))]
    # RR-N-21 fixture honesty: the transport content carries the
    # OLD form — the old branch emitted it verbatim (stale) while
    # via claimed a rewrite that never happened; the honest regime
    # rewrites word-boundary and attests the count
    plan = build_replay_plan(
        obligations, source_commit="cafe", target_tree="tree1",
        transformations={
            "O1": CandidateTransformation(
                obligation_id="O1", old_symbol="foo",
                new_symbol="bar", evidence=("renamed 'foo'",))},
        transport_ops={
            "O1": {"file": "f.py", "span": (2, 2),
                   "content": ("    return foo(1)",)}})
    assert plan is not None
    op = next(o for o in plan.operations
              if o.obligation_id == "O1")
    assert "\n".join(op.content) == "    return bar(1)"
    record = RepairExperience.from_replay_plan(plan,
                                               stopped_oid="c0")
    assert record.rewrites == (("foo", "bar"),)
    assert "transform:foo->bar" in record.mechanisms[0] \
        or record.mechanisms[0].startswith("transform")


class CountingClient:
    def __init__(self):
        self.calls = 0

    def complete(self, messages, *, model, temperature, max_tokens,
                 json_mode):
        self.calls += 1
        return LLMResponse(text=json.dumps(
            {"resolved_text": "the model was called",
             "explanation": "x", "self_reported_confidence": 0.8}))


def _config(repo: Path) -> Config:
    cfg = Config()
    cfg.model.model = "fake"
    cfg.tests.required = True
    cfg.tests.pre_continue = "true"
    cfg.tests.final = "true"
    cfg.future.enable_source_portfolio = False
    return cfg


def _adjacent_conflict_repo(tmp_path: Path, name: str) -> Path:
    repo = tmp_path / name
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "f.py").write_text("a\nb\nc\nd\ne\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "base")
    git(repo, "checkout", "-q", "-b", "feat")
    (repo / "f.py").write_text("a\nb\nC2\nd\ne\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "feat: c -> C2")
    git(repo, "checkout", "-q", "main")
    (repo / "f.py").write_text("a\nc\nd\ne\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "main: delete b")
    git(repo, "checkout", "-q", "feat")
    return repo


def _journal_events(report) -> list[dict]:
    journal = Path(report.state_path).parent / "session" / "journal.jsonl"
    return [json.loads(line) for line in
            journal.read_text().splitlines()]


def test_the_accepted_rescue_feeds_the_store(tmp_path, monkeypatch):
    monkeypatch.setenv("CAPYBASE_PATCH_MAP_TRANSPORT", "0")
    monkeypatch.setenv("CAPYBASE_REPLAY_PLANNER", "1")
    repo = _adjacent_conflict_repo(tmp_path, "flywheel")
    client = CountingClient()
    report = run_candidate_rebase(
        _config(repo), repo, "main",
        resolution_engine=ResolutionEngine(_config(repo).model,
                                           client=client))
    assert report.would_succeed, report.summary()
    assert client.calls == 0
    # the session's experience store holds the ACCEPTED example
    session = Path(report.state_path).parent / "session"
    records = ExperienceStore(session / "experience.jsonl").load()
    assert len(records) == 1
    r = records[0]
    assert r.provenance == PROVENANCE_DETERMINISTIC_PROVEN
    assert r.plan_origin == "replay-planner"
    assert r.plan_id.startswith("replay-")
    assert r.files == ("f.py",)
    assert r.obligations
    # the journal shows the append
    assert any(e.get("event_type") == "replay_plan_experience"
               for e in _journal_events(report))


def test_the_decline_feeds_nothing(tmp_path, monkeypatch):
    monkeypatch.setenv("CAPYBASE_PATCH_MAP_TRANSPORT", "0")
    monkeypatch.setenv("CAPYBASE_REPLAY_PLANNER", "1")
    repo = tmp_path / "declined"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "f.py").write_text("header\nt = 10\nfooter\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "S")
    git(repo, "checkout", "-q", "-b", "feat")
    (repo / "f.py").write_text("header\nt = 20\nfooter\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "feat")
    git(repo, "checkout", "-q", "main")
    (repo / "f.py").write_text("header\nt = 30\nfooter\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "main")
    git(repo, "checkout", "-q", "feat")
    client = CountingClient()
    report = run_candidate_rebase(
        _config(repo), repo, "main",
        resolution_engine=ResolutionEngine(_config(repo).model,
                                           client=client))
    session = Path(report.state_path).parent / "session"
    assert ExperienceStore(session / "experience.jsonl").load() == []


def test_the_tolerated_advisory_failure_is_an_acceptance(
        tmp_path, monkeypatch):
    # the review's probe, pinned: a failing ADVISORY gate
    # (required=False) that the step tolerates and continues past
    # IS an acceptance — the example must append (the first draft
    # keyed on the immediate test_ok and lost exactly these)
    monkeypatch.setenv("CAPYBASE_PATCH_MAP_TRANSPORT", "0")
    monkeypatch.setenv("CAPYBASE_REPLAY_PLANNER", "1")
    repo = _adjacent_conflict_repo(tmp_path, "advisory")
    client = CountingClient()
    cfg = _config(repo)
    cfg.tests.required = False
    cfg.tests.pre_continue = "false"      # fails, tolerated
    report = run_candidate_rebase(
        cfg, repo, "main",
        resolution_engine=ResolutionEngine(cfg.model, client=client))
    assert report.would_succeed, report.summary()
    session = Path(report.state_path).parent / "session"
    records = ExperienceStore(session / "experience.jsonl").load()
    assert len(records) == 1
    assert records[0].plan_origin == "replay-planner"


def test_the_skip_feeds_the_store_too(tmp_path, monkeypatch):
    monkeypatch.setenv("CAPYBASE_PATCH_MAP_TRANSPORT", "0")
    monkeypatch.setenv("CAPYBASE_REPLAY_PLANNER", "1")
    repo = tmp_path / "skipfeed"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "f.py").write_text("a\nb\nc\nd\ne\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "base")
    git(repo, "checkout", "-q", "-b", "feat")
    (repo / "f.py").write_text("a\nb\nC2\nd\ne\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "feat: c -> C2")
    git(repo, "checkout", "-q", "main")
    (repo / "f.py").write_text("a\nC2\nd\ne\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "main: b deleted, c already C2")
    git(repo, "checkout", "-q", "feat")
    client = CountingClient()
    report = run_candidate_rebase(
        _config(repo), repo, "main",
        resolution_engine=ResolutionEngine(_config(repo).model,
                                           client=client))
    assert report.would_succeed, report.summary()
    session = Path(report.state_path).parent / "session"
    records = ExperienceStore(session / "experience.jsonl").load()
    assert len(records) == 1
    # the skip's example: every obligation already_satisfied
    assert records[0].problem_keys
    events = _journal_events(report)
    assert any(e.get("event_type") == "replay_plan_skip"
               for e in events)
    assert any(e.get("event_type") == "replay_plan_experience"
               for e in events)


def test_the_aggregate_loads_planner_examples(tmp_path):
    # P74's consumption path UNCHANGED: load_aggregate over a
    # sessions root folds the planner example beside repair ones
    # and dedupes by (plan_id, rewrites)
    session = tmp_path / "s1"
    session.mkdir(parents=True)
    obligations = [_ob("O1")]
    plan = build_replay_plan(
        obligations, source_commit="cafe", target_tree="tree1",
        transport_ops={"O1": {"file": "f.py", "span": (2, 2),
                              "content": ("x",)}})
    store = ExperienceStore(session / "experience.jsonl")
    store.append(RepairExperience.from_replay_plan(
        plan, stopped_oid="c0"))
    store.append(RepairExperience.from_replay_plan(
        plan, stopped_oid="c0"))     # a session re-run: same key
    agg = ExperienceStore.load_aggregate(tmp_path)
    assert len(agg) == 1
    assert agg[0].plan_origin == "replay-planner"


def test_rr25_09_pair_mechanism_alignment_and_zero_rewrite_dedup(tmp_path):
    """RR25-09 (probe verbatim: a plan mixing direct_transport +
    transform yielded mechanisms ('direct_transport',
    'transform:old(x)->new(x)') against rewrites of length ONE —
    mine_patterns' zip paired the transform with
    'direct_transport'). ReplayOperation has no .rewrites (the
    causal twin's idiom walked PlannedEdit, which does), so the
    per-pair generator NEVER fired and the fallback census
    misaligned. And load_aggregate's (plan_id, rewrites) key
    collapsed every zero-rewrite record onto plan_id alone."""
    import types

    from capybase.experience import (
        ExperienceStore, RepairExperience)

    def _op(oid, via, file="a.py"):
        return types.SimpleNamespace(
            obligation_id=oid, file=file, via=via)

    plan = types.SimpleNamespace(
        plan_id="p1", commit_oid="c1",
        operations=(
            _op("o1", "direct_transport"),
            _op("o2", "transform:old(x)->new(x)")),
        obligations=(), residuals=(), obligation_states={})
    rec = RepairExperience.from_replay_plan(plan, stopped_oid="s1")
    # the pair's mechanism is the pair's OWN via — zip aligns
    assert rec.rewrites == (("old(x)", "new(x)"),)
    assert rec.mechanisms == ("transform:old(x)->new(x)",)
    assert list(zip(rec.mechanisms, rec.rewrites)) == [
        ("transform:old(x)->new(x)", ("old(x)", "new(x)"))]
    # multiple transform pairs keep per-pair alignment
    plan2 = types.SimpleNamespace(
        plan_id="p2", commit_oid="c1",
        operations=(
            _op("o1", "registry:A->B"), _op("o2", "transform:c->d")),
        obligations=(), residuals=(), obligation_states={})
    rec2 = RepairExperience.from_replay_plan(plan2, stopped_oid="s1")
    assert list(zip(rec2.mechanisms, rec2.rewrites)) == [
        ("registry:A->B", ("A", "B")),
        ("transform:c->d", ("c", "d"))]
    # pure transports keep the per-operation census form
    plan3 = types.SimpleNamespace(
        plan_id="p3", commit_oid="c1",
        operations=(_op("o1", "direct"), _op("o2", "already")),
        obligations=(), residuals=(), obligation_states={})
    rec3 = RepairExperience.from_replay_plan(plan3, stopped_oid="s1")
    assert rec3.mechanisms == ("direct", "already")
    assert rec3.rewrites == ()

    # zero-rewrite records sharing a plan_id but repairing
    # DIFFERENT files both survive the aggregate; a true re-run
    # (same files, same mechanisms) still dedupes
    def _zero(files, mechs, plan_id="shared"):
        return RepairExperience(
            provenance=PROVENANCE_DETERMINISTIC_PROVEN,
            problem_keys=("k",), problem_evidence=("e",),
            plan_id=plan_id, plan_origin="replay-planner",
            mechanisms=mechs, files=files, rewrites=(), rounds=0)

    for name, rec_x in (("s1", _zero(("a.py",), ("direct",))),
                        ("s2", _zero(("b.py",), ("direct",))),
                        ("s3", _zero(("a.py",), ("direct",)))):
        d = tmp_path / name
        d.mkdir()
        ExperienceStore(d / "experience.jsonl").append(rec_x)
    agg = ExperienceStore.load_aggregate(tmp_path)
    assert len(agg) == 2
    assert sorted(r.files[0] for r in agg) == ["a.py", "b.py"]
