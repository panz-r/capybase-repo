"""P16 (the M3 arc): the bridge — the mapped (P, T, R) view as
ADDITIVE evidence beside git's textual-merge representation.

The canonical case: feat rewrites lines 1 and 3 of a region while main
rewrites line 2 — git's HUNKS overlap (a conflict stop), but the
commit-intent footprints are line-disjoint, so the composer answers
deterministically. Git's representation stays authoritative; the
triple rides structural_metadata and the journal.
"""

from __future__ import annotations

import json
from pathlib import Path

from capybase.adapters.llm_openai import LLMResponse
from capybase.candidate_ref import run_candidate_rebase
from capybase.config import Config
from capybase.resolution_engine import ResolutionEngine

from tests.conftest import git


class MergingClient:
    def __init__(self):
        self.calls = 0

    def complete(self, messages, *, model, temperature, max_tokens,
                 json_mode):
        self.calls += 1
        return LLMResponse(text=json.dumps(
            {"resolved_text": "header\ntimeout = 20\nfooter\n", "explanation": "m",
             "self_reported_confidence": 0.9}))


def _config(repo: Path) -> Config:
    cfg = Config()
    cfg.model.model = "fake"
    cfg.tests.required = True
    cfg.tests.pre_continue = "true"
    cfg.tests.final = "true"
    cfg.future.enable_source_portfolio = False
    cfg.features.structural_resolution = False
    return cfg


def _bridge_repo(repo: Path) -> Path:
    """The value-conflict shape: same-line differing replacement. Git
    conflicts; the transport rightly refuses (the region diverged from
    both preimage and postimage); the fall-through gathers units WITH
    the mapped evidence attached, and the composer's honest verdict
    (RESIDUAL/overlap) rides both the unit metadata and the journal.
    (A pipeline-level COMPOSED needs duplicate-line alignment — a
    single change's preimage is fully replay-changed by construction;
    the composed CONTRACT is pinned at the composer level.)"""
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "f.py").write_text("header\ntimeout = 10\nfooter\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "base")
    git(repo, "checkout", "-q", "-b", "feat")
    (repo / "f.py").write_text("header\ntimeout = 20\nfooter\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "feat: timeout 20")
    git(repo, "checkout", "-q", "main")
    (repo / "f.py").write_text("header\ntimeout = 30\nfooter\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "main: timeout 30")
    git(repo, "checkout", "-q", "feat")
    return repo


def test_bridge_attaches_residual_evidence_end_to_end(tmp_path):
    """THE bridge case end-to-end: git conflicts, the transport refuses
    (whole-commit strictness), the fall-through gathers units WITH the
    mapped (P, T, R) evidence attached, and the journal carries the
    triple + the composer's verdict for the funnel."""
    repo = _bridge_repo(tmp_path / "bridge")
    client = MergingClient()
    report = run_candidate_rebase(
        _config(repo), repo, "main",
        resolution_engine=ResolutionEngine(_config(repo).model,
                                           client=client))
    assert report.would_succeed, report.summary()
    events = _events(report)
    residuals = [e["payload"] for e in events
                 if e.get("event_type") == "patch_map_residual"]
    assert residuals, "the bridge never fired"
    assert residuals[0]["compose_verdict"] == "residual"
    assert residuals[0]["compose_reason"] == "overlap"
    assert residuals[0]["reason"] == "target_diverged"
    assert residuals[0]["path"] == "f.py"
    # the transport itself correctly refused (whole-commit strictness)
    skipped = [e["payload"] for e in events
               if e.get("event_type") == "patch_map_transport_skipped"]
    assert skipped and skipped[0]["reason"] == "target_diverged"
    # and the composed-candidate data exists for the funnel: the
    # evidence event is the funnel's future aggregate input
    assert residuals[0]["change_id"]


def _events(report) -> list[dict]:
    journal = Path(report.state_path).parent / "session" / "journal.jsonl"
    return [json.loads(ln) for ln in journal.read_text().splitlines()]


def test_kill_switch_disables_the_bridge(tmp_path, monkeypatch):
    """The coarse switch kills the whole active layer — evidence and
    events both (the documented P21 semantics)."""
    monkeypatch.setenv("CAPYBASE_PATCH_MAP", "0")
    repo = _bridge_repo(tmp_path / "off")
    client = MergingClient()
    report = run_candidate_rebase(
        _config(repo), repo, "main",
        resolution_engine=ResolutionEngine(_config(repo).model,
                                           client=client))
    assert report.would_succeed, report.summary()
    events = _events(report)
    assert not [e for e in events
                if e.get("event_type") == "patch_map_residual"]


def test_attach_is_additive_never_overwriting():
    """The pure attach: enriches units of matching paths, leaves others
    alone, and NEVER overwrites an existing patch_map entry."""
    from types import SimpleNamespace as NS

    from capybase.patch_map.compose import attach_mapped_evidence

    u1 = NS(path="f.py", structural_metadata={})
    u2 = NS(path="g.py", structural_metadata={})
    u3 = NS(path="f.py", structural_metadata={"patch_map": ["existing"]})
    n = attach_mapped_evidence(
        [u1, u2, u3], {"f.py": [{"change_id": "x"}]})
    assert n == 1
    assert u1.structural_metadata["patch_map"] == [{"change_id": "x"}]
    assert u2.structural_metadata == {}
    assert u3.structural_metadata["patch_map"] == ["existing"]


def test_rr24_12_each_unit_owns_its_patch_map():
    """RR24-12, leg 2 (fails pre-fix): attach bound every unit of a
    path to the SAME list instance — a downstream pop/filter on one
    unit's patch_map silently mutated its siblings' (probe pre-fix:
    u2's pop visible in u3's map). Each unit now receives its own
    shallow per-item copy. LEG 1 REJECTED AS OBSERVATION-FALSE: the
    report claimed ConflictUnit.structural_metadata defaults to
    None so fresh units were skipped — the live model defaults to
    default_factory=dict AND RR15-16's validator normalizes
    explicit nulls to {}; only hand-rolled fakes can carry None,
    and the docstring DOCUMENTS the None-skip (the duck-typed
    contract for such fakes). Frozen: a None-metadata fake still
    attaches nothing and the count stays honest."""
    from types import SimpleNamespace

    from capybase.patch_map.compose import attach_mapped_evidence

    u1 = SimpleNamespace(path="b.py", structural_metadata={})
    u2 = SimpleNamespace(path="b.py", structural_metadata={})
    ev = [{"triple": 1}, {"triple": 2}]
    assert attach_mapped_evidence(
        [u1, u2], {"b.py": ev}) == 2
    # a mutation on one unit's map is INVISIBLE to its sibling
    u1.structural_metadata["patch_map"].pop(0)
    u1.structural_metadata["patch_map"][0]["injected"] = True
    assert len(u2.structural_metadata["patch_map"]) == 2  # pre: 1
    assert u2.structural_metadata["patch_map"][0] == {"triple": 1}
    # the additive law: an existing patch_map is never overwritten
    assert attach_mapped_evidence(
        [u1], {"b.py": ev}) == 0
    # the frozen leg-1 contract: a None-metadata fake (fakes only —
    # the model cannot produce it) attaches nothing
    u3 = SimpleNamespace(path="b.py", structural_metadata=None)
    assert attach_mapped_evidence([u3], {"b.py": ev}) == 0
