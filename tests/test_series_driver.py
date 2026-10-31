"""RP17 (the integration arc): the series-lineage driver — the
rebase loop IS a series driver. ACCEPTANCE (the 15-scenario
battery's shapes, wired to the LIVE loop): a 3-commit stacked
series where C2/C3's PLANNING consumes C1's lineage (the
C2-edits-C1's-code scenario) and a stale-lineage rejection (the
C1-mapping-stale scenario) — one fixture yields both.
"""

from __future__ import annotations

import json
from pathlib import Path

from capybase.adapters.llm_openai import LLMResponse
from capybase.candidate_ref import run_candidate_rebase
from capybase.config import Config
from capybase.resolution_engine import ResolutionEngine
from capybase.series_lineage import (
    SeriesLineageStore,
    latest_lineages,
)

from tests.conftest import git


class Client:
    """Answers a plausible splice for the value conflicts."""

    def __init__(self):
        self.calls = 0

    def complete(self, messages, *, model, temperature, max_tokens,
                 json_mode):
        self.calls += 1
        # pull the resolved_text out of the prompt's conflict block
        text = "\n".join(str(m.get("content", "")) for m in messages)
        ours = theirs = ""
        lines = text.splitlines()
        for i, ln in enumerate(lines):
            if "<<<<<<<" in ln:
                ours = lines[i + 1] if i + 1 < len(lines) else ""
            elif "=======" in ln and ours:
                theirs = lines[i + 1] if i + 1 < len(lines) else ""
                break
        resolved = theirs or ours or "x = 99"
        return LLMResponse(text=json.dumps(
            {"resolved_text": resolved, "explanation": "splice",
             "self_reported_confidence": 0.8}))


def _config(repo: Path) -> Config:
    cfg = Config()
    cfg.model.model = "fake"
    cfg.tests.required = False
    cfg.tests.pre_continue = "true"
    cfg.tests.final = "true"
    cfg.future.enable_source_portfolio = False
    cfg.features.structural_resolution = False
    return cfg


def _stacked_repo(tmp_path: Path, name: str) -> Path:
    """base [a,b,c,d,e]; main DELETES b (the adjacent conflict);
    the stacked series edits c — C1: c->C1c (planner-rescuable),
    C2: C1c->C2c, C3: C2c->C3c (each carries b in its context, so
    each stop conflicts; C2/C3 are the resolver's — their SHADOW
    planning is the lineage consumer)."""
    repo = tmp_path / name
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "f.py").write_text("a\nb\nc\nd\ne\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "base")
    git(repo, "checkout", "-q", "-b", "feat")
    (repo / "f.py").write_text("a\nb\nC1c\nd\ne\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "C1: c -> C1c")
    (repo / "f.py").write_text("a\nb\nC2c\nd\ne\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "C2: C1c -> C2c")
    (repo / "f.py").write_text("a\nb\nC3c\nd\ne\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "C3: C2c -> C3c")
    git(repo, "checkout", "-q", "main")
    (repo / "f.py").write_text("a\nc\nd\ne\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "main: delete b")
    git(repo, "checkout", "-q", "feat")
    return repo


def _events(report) -> list[dict]:
    journal = Path(report.state_path).parent / "session" / "journal.jsonl"
    return [json.loads(line) for line in
            journal.read_text().splitlines()]


def test_the_stacked_series_consumes_c1_lineage(tmp_path,
                                                monkeypatch):
    monkeypatch.setenv("CAPYBASE_PATCH_MAP_TRANSPORT", "0")
    repo = _stacked_repo(tmp_path, "stacked")
    client = Client()
    report = run_candidate_rebase(
        _config(repo), repo, "main",
        resolution_engine=ResolutionEngine(_config(repo).model,
                                           client=client))
    events = _events(report)
    # C1 was PLANNER-RESCUED (the adjacent shape, zero model calls
    # for it) and the lineage store was written
    assert [e for e in events
            if e.get("event_type") == "replay_plan_rescued"]
    updated = [e for e in events
               if e.get("event_type") == "series_lineage_updated"]
    assert updated and updated[0]["payload"]["entries"] >= 1
    entries = SeriesLineageStore(
        repo / ".rebase-agent" / "series_lineage.jsonl").load()
    assert entries
    latest = latest_lineages(entries)
    assert any(e.current.path == "f.py" for e in latest)
    assert all("region sha256:" in "\n".join(e.evidence)
               for e in latest)
    # the discovered reality (BETTER than the fixture's first
    # draft assumed): every stacked stop is the same adjacent
    # shape, so ALL THREE are planner-rescued — the resolver never
    # runs, and C2/C3's PLANNING (the rescue's own views) consumes
    # C1's lineage exactly as the acceptance wants
    assert client.calls == 0
    used = [e for e in events
            if e.get("event_type") == "series_lineage_used"]
    assert used
    # C2's (and C3's) consult HIT C1's entry (the stacked source
    # span equals C1's original span — C2-edits-C1's-code)
    assert any(e["payload"]["hits"] >= 1 for e in used), \
        [(e["payload"]) for e in used]


def test_a_failed_continue_writes_no_lineage(tmp_path,
                                              monkeypatch):
    # the RP17 review's ordering catch, pinned: the lineage write
    # used to fire BEFORE the continue's outcome was known — a
    # continue_failed decline left a BOGUS entry for a commit that
    # never landed; the write now lives in the landed/advanced
    # branches only
    monkeypatch.setenv("CAPYBASE_PATCH_MAP_TRANSPORT", "0")
    from capybase.git_backend import GitBackend

    real_continue = GitBackend.continue_rebase

    def _failing_continue(self):
        from capybase.git_backend import GitResult
        return GitResult(ok=False, returncode=1, stdout="",
                         stderr="boom")

    repo = _stacked_repo(tmp_path, "failed-continue")
    monkeypatch.setattr(GitBackend, "continue_rebase",
                        _failing_continue)
    client = Client()
    report = run_candidate_rebase(
        _config(repo), repo, "main",
        resolution_engine=ResolutionEngine(_config(repo).model,
                                           client=client))
    monkeypatch.setattr(GitBackend, "continue_rebase",
                        real_continue)
    events = _events(report)
    assert [e for e in events
            if e.get("event_type")
            == "replay_plan_rescue_declined"]
    store = repo / ".rebase-agent" / "series_lineage.jsonl"
    assert not SeriesLineageStore(store).load(), \
        "a failed continue must leave no lineage"


def test_the_stale_lineage_is_rejected_never_trusted(tmp_path,
                                                     monkeypatch):
    # the series spans SESSIONS (a retry is the same series): run 1
    # rescues C1 and writes the entry; the target's region then
    # DRIFTS (main amended); run 2 — a fresh session, the SAME
    # repo-level store — consults at its stop and REJECTS the
    # entry (the content hash no longer matches): stale, never
    # trusted, journaled
    monkeypatch.setenv("CAPYBASE_PATCH_MAP_TRANSPORT", "0")
    repo = tmp_path / "stale"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "f.py").write_text("a\nb\nc\nd\ne\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "base")
    git(repo, "checkout", "-q", "-b", "feat1")
    (repo / "f.py").write_text("a\nb\nC1c\nd\ne\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "C1: c -> C1c")
    git(repo, "checkout", "-q", "main")
    (repo / "f.py").write_text("a\nc\nd\ne\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "main: delete b")
    git(repo, "checkout", "-q", "feat1")
    client = Client()
    report1 = run_candidate_rebase(
        _config(repo), repo, "main",
        resolution_engine=ResolutionEngine(_config(repo).model,
                                           client=client))
    assert report1.would_succeed, report1.summary()
    store = repo / ".rebase-agent" / "series_lineage.jsonl"
    assert SeriesLineageStore(store).load(), "run 1 wrote lineage"
    # the DRIFT: main's region 2 is rewritten under the entry
    git(repo, "checkout", "-q", "main")
    (repo / "f.py").write_text("a\nMAINC\nd\ne\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "main: drift region 2")
    # run 2: a fresh feat commit onto the drifted main — a NEW
    # session consulting the SAME store. The edit is a->AA: its
    # context carries b (deleted in main), so the stop CONFLICTS —
    # while the DRIFTED line (the entry's region) is untouched by
    # feat2, so the consult sees the hash mismatch, not a merge
    base = git(repo, "rev-list", "--max-parents=0", "main") \
        .stdout.strip()
    git(repo, "checkout", "-q", "-b", "feat2", base)
    (repo / "f.py").write_text("AA\nb\nc\nd\ne\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "feat2: a -> AA")
    report2 = run_candidate_rebase(
        _config(repo), repo, "main",
        resolution_engine=ResolutionEngine(_config(repo).model,
                                           client=Client()))
    used = [e for e in _events(report2)
            if e.get("event_type") == "series_lineage_used"]
    assert used, "run 2 consulted the store"
    # C1's entry: current (2,2) now holds MAINC — the hash check
    # rejects it (stale), never a phantom hit
    assert any(e["payload"]["stale"] >= 1 for e in used), \
        [(e["payload"]) for e in used]


def test_rr16_13_lineage_hits_are_path_scoped_and_spans_stay_valid(tmp_path):
    """RR16-13: (1) the consult matched lineage entries by BARE span —
    File A's obligation (10, 20) hit File B's lineage entry at the same
    lines (cross-file collision, false telemetry); the key is
    (path, span) now. (2) unmapped operations wrote (0, 0) source
    spans — EntityRegion.from_dict rejects span[0] < 1 on load and
    SILENTLY DISCARDS the record; the fallback is (1, 1), the minimal
    valid 1-based span."""
    import hashlib
    from types import SimpleNamespace as NS
    from capybase.orchestrator import Orchestrator
    from capybase.patch_map.partial import (
        ObligationState, PatchObligation,
    )
    from capybase.series_lineage import (
        EntityRegion, SeriesLineage, SeriesLineageStore,
    )

    # --- the consult: a lineage entry for FILE B whose ORIGINAL span
    # collides with FILE A's obligation span (10, 20) ---
    text_b = "\n".join(f"line {i}" for i in range(1, 41))
    digest = hashlib.sha256(
        "\n".join(text_b.split("\n")[9:20]).encode()).hexdigest()
    store_file = tmp_path / "lineage.jsonl"
    store = SeriesLineageStore(store_file)
    store.append(SeriesLineage(
        series_id="s",
        original=EntityRegion("", "other/file_b.py", (10, 20)),
        current=EntityRegion("", "file_b.py", (10, 20)),
        evidence=(f"region sha256:{digest}",)))

    emitted = {}

    class FakeOrch:
        step = 1

        def _series_store_path(self):
            return store_file

        def _shadow_emit(self, et, payload, step):
            emitted[et] = payload

    from capybase.patch_map.partial import PatchObligation as PO
    ob = PO(obligation_id="o1", path="file_a.py", operation="replace",
            source_span=(10, 20), target_span=(1, 2), preimage=(),
            postimage=(), state=ObligationState.TRANSPORTED)
    view = {"stopped": "abc", "target_texts": {"file_b.py": text_b},
            "obligations": [ob]}
    Orchestrator._consult_series_lineage(FakeOrch(), view)
    assert emitted["series_lineage_used"]["hits"] == 0  # no cross-file hit

    # control: the SAME path + span DOES hit
    ob2 = PO(obligation_id="o2", path="other/file_b.py", operation="x",
             source_span=(10, 20), target_span=(1, 2), preimage=(),
             postimage=(), state=ObligationState.TRANSPORTED)
    view2 = {"stopped": "abc", "target_texts": {"file_b.py": text_b},
             "obligations": [ob2]}
    Orchestrator._consult_series_lineage(FakeOrch(), view2)
    assert emitted["series_lineage_used"]["hits"] == 1

    # --- the (0,0) write: from_dict rejects span[0] < 1 (records
    # silently dropped on load); (1, 1) survives ---
    assert EntityRegion.from_dict(
        {"path": "f.py", "span": [0, 0]}) is None
    ok = EntityRegion.from_dict({"path": "f.py", "span": [1, 1]})
    assert ok is not None and ok.span == (1, 1)
