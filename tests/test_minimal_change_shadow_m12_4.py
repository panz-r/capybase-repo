"""M12-4 step 2: THE MINIMAL-CHANGE SHADOW — the scorer and its
shadow journal, pinned. The scorer (capybase.merge_intent.
minimal_change_score, ONE implementation) turns the registered
signals into deterministic numbers: source_reuse (maximize exact
source-chunk reuse), unsupported (minimize edits outside the source
histories — a hallucinated rewrite scores ~1.0), token_grounding
(prefer expressions already present in either branch), and the lean
pair (the per-side shares — a take scores ~1.0 on one side, a weave
mixes). TIE-BREAKING ONLY by law: these numbers never beat
obligation-correctness and never rank at runtime — the shadow event
lands at the accept funnel for the OFFLINE evaluation only, and the
fold aggregates it beside the resolution-distance census."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

import capybase.orchestrator as orch_mod
from capybase.conflict_model import (
    CandidateResolution,
    ConflictSide,
    ConflictUnit,
)
from capybase.config import Config
from capybase.merge_intent import minimal_change_score
from capybase.orchestrator import Orchestrator, StepResult
from tests.conftest import git

CUR = "a\nb\nc\nkeep_cur\n"
REP = "a\nb2\nc\nkeep_rep\nextra\n"


def test_the_scorer_reads_the_registered_signals():
    take = minimal_change_score(CUR, CUR, REP)
    assert take["source_reuse"] == 1.0 and take["unsupported"] == 0.0
    assert take["reuse_current"] == 1.0 and take["reuse_replayed"] < 0.8
    weave = minimal_change_score("a\nb2\nc\nkeep_cur\nkeep_rep\nwove\n",
                                 CUR, REP)
    assert 0.5 < weave["source_reuse"] < 1.0
    assert 0.0 < weave["unsupported"] < 0.5
    assert weave["reuse_replayed"] > weave["reuse_current"]
    alien = minimal_change_score("x\ny\nz\n", CUR, REP)
    assert alien["source_reuse"] == 0.0 and alien["unsupported"] == 1.0
    assert minimal_change_score("", CUR, REP)["source_reuse"] is None


def _unit():
    return ConflictUnit(
        session_id="s", step_index=1, path="m.txt", language="python",
        unit_id="m.txt:1:0", unit_kind="whole_file", marker_span=None,
        base=ConflictSide(label="BASE", text="a\n"),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=CUR),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=REP),
        original_worktree_text="a\n<<<<<<<\n" + CUR + "=======\n" + REP
        + ">>>>>>>\n")


def _orch(flag=True):
    repo = Path(tempfile.mkdtemp(prefix="mcs-")) / "r"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "k.txt").write_text("x\n")
    git(repo, "add", "-A")
    git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
        "commit", "-qm", "b")
    cfg = Config()
    cfg.model.model = "fake"
    cfg.future.enable_minimal_change_shadow = flag
    cfg.journal.store_snapshots = False
    return Orchestrator(cfg, repo=str(repo), resolution_engine=None)


def test_the_shadow_lands_at_the_accept_funnel(monkeypatch):
    orch = _orch()
    monkeypatch.setattr(
        orch_mod, "_true_stage_sides",
        lambda git, path: ({"current": CUR, "replayed": REP}, "a\n"))
    result = StepResult(step_index=1)
    accepted = [(_unit(), CandidateResolution(
        candidate_id="c", unit_id="m.txt:1:0", model_name="m",
        prompt_version="v", resolved_text=CUR,
        provenance="deterministic_source_current_only"))]
    orch._write_and_stage("m.txt", CUR, result, accepted=accepted)
    evs = [e.payload for e in orch.journal.read_events()
           if e.event_type == "minimal_change_shadow"]
    assert len(evs) == 1
    assert evs[0]["source_reuse"] == 1.0
    assert evs[0]["reuse_current"] == 1.0
    # flag off: the shadow is silent (the accept itself unchanged)
    orch2 = _orch(flag=False)
    monkeypatch.setattr(
        orch_mod, "_true_stage_sides",
        lambda git, path: ({"current": CUR, "replayed": REP}, "a\n"))
    result2 = StepResult(step_index=1)
    orch2._write_and_stage("m.txt", CUR, result2, accepted=accepted)
    assert [e for e in orch2.journal.read_events()
            if e.event_type == "minimal_change_shadow"] == []
    assert (Path(orch2.git.repo) / "m.txt").read_text() == CUR


def test_the_fold_aggregates_the_shadow(tmp_path):
    import importlib.util
    import sys
    spec = importlib.util.spec_from_file_location(
        "harvest_analysis_mc",
        Path(__file__).resolve().parent.parent
        / "scripts" / "harvest_analysis.py")
    h = importlib.util.module_from_spec(spec)
    sys.modules["harvest_analysis_mc"] = h
    spec.loader.exec_module(h)
    root = tmp_path / "trial"
    sess = root / "flights" / "c1" / "s1"
    sess.mkdir(parents=True)
    (sess / "journal.jsonl").write_text(
        '{"seq": 0, "session_id": "s1", "event_type": '
        '"session_started", "payload": {}}\n'
        '{"seq": 1, "session_id": "s1", "event_type": '
        '"minimal_change_shadow", "payload": {"path": "m.txt", '
        '"source_reuse": 1.0, "unsupported": 0.0, '
        '"token_grounding": 1.0, "reuse_current": 1.0, '
        '"reuse_replayed": 0.5}}\n'
        '{"seq": 2, "session_id": "s1", "event_type": '
        '"minimal_change_shadow", "payload": {"path": "n.txt", '
        '"source_reuse": 0.6, "unsupported": 0.3, '
        '"token_grounding": 0.7, "reuse_current": 0.4, '
        '"reuse_replayed": 0.5}}\n')
    (root / "results.json").write_text(
        '[{"id": "c1", "session_id": "s1", "verdict": "PASS"}]')
    (root / "v2-snapshot.json").write_text(
        '{"global": {"solve_rate": 0.5, "p90_wall_ms": 10}, '
        '"mechanisms": {}}')
    a = h.fold_analysis(root)
    mc = a["minimal_change"]
    assert mc["events"] == 2
    assert mc["median_reuse"] == 1.0  # upper-middle of [0.6, 1.0]
    assert mc["unsupported_over_20pct"] == 1
    assert mc["lean"] == {"current": 1, "replayed": 0, "mixed": 1}
    assert mc["lean_by_verdict"] == {"PASS": {"current": 1,
                                              "replayed": 0,
                                              "mixed": 1}}
    rep = h.render_report(a)
    assert "MINIMAL-CHANGE SHADOW (M12-4)" in rep
