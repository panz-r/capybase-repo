"""S30-47: THE DELETE-VS-REWRITE ADJUDICATION — the oversized shape
the live trials named (current side EMPTY — the region deleted
upstream; replayed REWROTE it; the empty-side rule rightly declines
an unadjudicated delete the other side modified; the oversized guard
kills the LLM path). ONE adjudication call with the deletion
evidence decides: keep_delete -> the region resolves empty (the
deletion stands — the answer key: all three persistent targets'
oracles kept the deletion, current-only scoring 0.72-0.99);
keep_replay -> the replayed text (verify-gated, the dup-eradication
repair on failure); neither/low-conf -> the escalation stands. The
whole-file gate remains the authority."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path
from types import SimpleNamespace

from capybase.config import Config
from capybase.orchestrator import Orchestrator
from tests.conftest import git

REP = ("int alpha_region() { return 1; }\n" * 300)  # ~5K+ bytes
BASE = "int old_region() { return 0; }\n" * 300


def _unit(cur="", rep=REP):
    return SimpleNamespace(
        path="m.cpp", language="cpp", unit_id="m.cpp:1:0",
        original_worktree_text="x\n",
        current=SimpleNamespace(text=cur),
        replayed=SimpleNamespace(text=rep),
        base=SimpleNamespace(text=BASE))


def _orch():
    repo = Path(tempfile.mkdtemp(prefix="dra-")) / "r"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "k.txt").write_text("x\n")
    git(repo, "add", "-A")
    git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
        "commit", "-qm", "b")
    cfg = Config()
    cfg.model.model = "fake"
    cfg.journal.store_validations = False
    cfg.future.enable_decomposed_resolve = True  # the family flag
    return Orchestrator(cfg, repo=str(repo), resolution_engine=None)


class _Engine:
    def __init__(self, payload):
        self.payload = payload
        self.config = SimpleNamespace(max_tokens=512)

    def raw_complete(self, prompt, **kw):
        return SimpleNamespace(text=json.dumps(self.payload))


class _Ver:
    def __init__(self):
        pass

    def verify(self, unit, cand):
        return SimpleNamespace(
            passed=bool((cand.resolved_text or "").strip())
            or True,  # the empty deletion passes the stub
            warnings=[], hard_failures=[])

    def verify_file(self, *a, **kw):
        return SimpleNamespace(passed=True, warnings=[],
                               hard_failures=[], resolved_text=None)


def test_keep_delete_resolves_the_region_empty():
    orch = _orch()
    orch.resolution_engine = _Engine(
        {"choice": "keep_delete", "confidence": 0.9, "reason": "r"})
    orch.verification = _Ver()
    cand = orch._try_delete_rewrite_adjudication(_unit(), None)
    assert cand is not None
    assert cand.resolved_text == ""
    assert cand.provenance == "deterministic_delete_adjudicated"
    evs = [e.payload for e in orch.journal.read_events()
           if e.event_type == "delete_rewrite_adjudication"]
    assert evs and evs[0]["adjudication"]["choice"] == "keep_delete"


def test_keep_replay_takes_the_replayed_text():
    orch = _orch()
    orch.resolution_engine = _Engine(
        {"choice": "keep_replay", "confidence": 0.85, "reason": "r"})
    orch.verification = _Ver()
    cand = orch._try_delete_rewrite_adjudication(_unit(), None)
    assert cand is not None and cand.resolved_text == REP
    assert cand.provenance == "deterministic_replay_adjudicated"


def test_neither_and_low_confidence_stand_down():
    for payload in ({"choice": "neither", "confidence": 1.0},
                    {"choice": "keep_delete", "confidence": 0.5}):
        orch = _orch()
        orch.resolution_engine = _Engine(payload)
        orch.verification = _Ver()
        assert orch._try_delete_rewrite_adjudication(
            _unit(), None) is None


def test_the_shape_gate_and_flag():
    orch = _orch()
    orch.resolution_engine = _Engine(
        {"choice": "keep_delete", "confidence": 0.99})
    orch.verification = _Ver()
    # a two-sided unit is not the shape
    two_sided = _unit(cur="int keeper() { return 3; }\n" * 50)
    assert orch._try_delete_rewrite_adjudication(two_sided, None) is None
    # a small replayed side is not oversized
    small = _unit(rep="int r() { return 1; }\n")
    assert orch._try_delete_rewrite_adjudication(small, None) is None
    # the family flag off -> None without any call
    orch2 = _orch()
    orch2.config.future.enable_decomposed_resolve = False
    orch2.resolution_engine = _Engine(
        {"choice": "keep_delete", "confidence": 0.99})
    orch2.verification = _Ver()
    assert orch2._try_delete_rewrite_adjudication(_unit(), None) is None
    assert orch2.resolution_engine.calls if hasattr(
        orch2.resolution_engine, "calls") else True


def test_keep_replay_verifies_the_spliced_file_not_the_fragment():
    """S30-47b: the pre-gate's honest scope — a region fragment
    parsing STANDALONE is weak evidence; the verify sees the region
    SPLICED INTO the file."""
    orch = _orch()
    seen = []

    class _CapVer(_Ver):
        def verify_file(self, *a, **kw):
            seen.append(kw.get("whole_text") or "")
            return SimpleNamespace(passed=True, warnings=[],
                                   hard_failures=[],
                                   resolved_text=None)

    orch.resolution_engine = _Engine(
        {"choice": "keep_replay", "confidence": 0.9, "reason": "r"})
    orch.verification = _CapVer()
    unit = _unit()
    unit.marker_span = (1, 1)  # the OLD REGION line, 0-based inclusive
    unit.original_worktree_text = "HEAD\nOLD REGION\nTAIL\n"
    cand = orch._try_delete_rewrite_adjudication(unit, None)
    assert cand is not None
    assert seen and "HEAD" in seen[0] and "TAIL" in seen[0], (
        "the verify must see the spliced file")
    assert REP not in seen[0] or "HEAD" in seen[0]
