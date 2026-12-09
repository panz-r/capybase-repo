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
        # RR43-41: the stub accepts EVERYTHING (empty deletions
        # included) — spell it; `bool(...) or True` pinned nothing
        return SimpleNamespace(
            passed=True,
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


def test_keep_replay_retains_the_deletion_as_the_alternative():
    """S30-75: M13-9's retention law at the delete-rewrite seat,
    ASYMMETRIC by the law: a keep_replay pick retains the loser
    (keep_delete — the shape's designed legitimate resolution,
    valid by construction); the deletion verdict rides as evidence."""
    orch = _orch()
    orch.config.future.enable_series_choice_points = True
    orch.resolution_engine = _Engine(
        {"choice": "keep_replay", "confidence": 0.85, "reason": "r"})
    orch.verification = _Ver()
    cand = orch._try_delete_rewrite_adjudication(_unit(), None)
    assert cand is not None and cand.resolved_text == REP
    store = getattr(orch.journal, "series_choice_points", None)
    assert store is not None
    points = store.points()
    assert len(points) == 1
    p = points[0]
    assert p.replay_item == _unit().unit_id   # unit-scoped identity
    assert p.accepted_identity == "dw:keep_replay"
    assert [a.candidate_identity
            for a in p.alternatives] == ["dw:keep_delete"]
    evs = [e.payload for e in orch.journal.read_events()
           if e.event_type == "series_choice_point_retained"]
    assert evs and evs[0]["evidence"]["seat"] == \
        "delete_rewrite_adjudication"


def test_keep_delete_retains_nothing():
    """The asymmetry's other side: on a keep_delete pick the loser
    (keep_replay) was NEVER VERIFIED — weaker/unknown candidates
    are never retained (the law)."""
    orch = _orch()
    orch.config.future.enable_series_choice_points = True
    orch.resolution_engine = _Engine(
        {"choice": "keep_delete", "confidence": 0.9, "reason": "r"})
    orch.verification = _Ver()
    cand = orch._try_delete_rewrite_adjudication(_unit(), None)
    assert cand is not None and cand.resolved_text == ""
    assert getattr(orch.journal, "series_choice_points", None) is None


def test_the_flag_off_disables_the_dw_retention():
    orch = _orch()      # enable_series_choice_points defaults OFF
    orch.resolution_engine = _Engine(
        {"choice": "keep_replay", "confidence": 0.85, "reason": "r"})
    orch.verification = _Ver()
    orch._try_delete_rewrite_adjudication(_unit(), None)
    assert getattr(orch.journal, "series_choice_points", None) is None


def test_a_raising_retention_never_blocks_the_pick(monkeypatch):
    """THE TELEMETRY-NEVER-BLOCKS LAW at this seat: the helper
    re-raises genuine errors for its direct tests — the seat
    catches everything, so the keep_replay return survives even a
    retention that raises."""
    orch = _orch()
    orch.config.future.enable_series_choice_points = True
    orch.resolution_engine = _Engine(
        {"choice": "keep_replay", "confidence": 0.85, "reason": "r"})
    orch.verification = _Ver()

    def _poisoned(*a, **k):
        raise RuntimeError("retention exploded")

    monkeypatch.setattr(
        __import__("capybase.orchestrator",
                   fromlist=["_retain_series_choice_point"]),
        "_retain_series_choice_point", _poisoned)
    cand = orch._try_delete_rewrite_adjudication(_unit(), None)
    assert cand is not None and cand.resolved_text == REP  # the
    #                                             # pick survived


def test_the_evidence_carries_the_splice_verify_outcome():
    """The keep_replay branch returns regardless of its best-effort
    splice-verify (the file-level gate is the authority) — the
    retained point's evidence must carry the acceptance's strength
    (splice_verified), honestly."""
    orch = _orch()
    orch.config.future.enable_series_choice_points = True
    orch.resolution_engine = _Engine(
        {"choice": "keep_replay", "confidence": 0.85, "reason": "r"})
    orch.verification = _Ver()   # passes -> splice_verified True
    orch._try_delete_rewrite_adjudication(_unit(), None)
    evs = [e.payload for e in orch.journal.read_events()
           if e.event_type == "series_choice_point_retained"]
    assert evs[0]["evidence"]["splice_verified"] is True


def test_the_adjudication_parses_a_think_wrapped_reply():
    """One contract, one parser: the sibling seats read the same
    {choice, confidence, reason} reply through the tolerant micro
    parser (think blocks, fences, prose); this seat's fence regex +
    bare loads read the think-wrapped shape as unparseable and the
    round fell to the caller's fallback instead of the model's
    answer."""
    orch = _orch()
    orch.resolution_engine = SimpleNamespace(
        config=SimpleNamespace(max_tokens=512),
        raw_complete=lambda prompt, **kw: SimpleNamespace(
            text="<think>the deletion is deliberate upstream work"
                 "</think>\n"
                 '{"choice": "Keep_Delete", "confidence": 0.8, '
                 '"reason": "superseded"}'))
    adj = orch._adjudicate_raw("decide")
    assert adj == {"choice": "keep_delete", "confidence": 0.8,
                   "reason": "superseded"}


def test_the_seats_confidence_bar_is_the_named_floor():
    """The delete-rewrite adjudication's confidence bar is the named
    adjudication floor, as at every other seat that reads it. This seat
    spelled the value, so a floor moved at the constant would have left
    it behind."""
    import inspect

    from capybase.adjudication_prompts import ADJUDICATION_CONFIDENCE_FLOOR

    src = inspect.getsource(
        Orchestrator._try_delete_rewrite_adjudication)
    assert "< ADJUDICATION_CONFIDENCE_FLOOR)" in src
    assert "< 0.70" not in src
    assert ADJUDICATION_CONFIDENCE_FLOOR == 0.70
