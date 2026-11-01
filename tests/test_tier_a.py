"""RP15 (S29-313c's correction 1): the GATED Tier-A consideration —
decide 'the planner bypasses Git entirely' ONLY at
essentially-perfect plan correctness over the clean-Git oracle
corpus; the decision is RECORDED, not presumed. NOT NOW is a
first-class outcome (the honest answer while no corpus is
measured); nothing here enables anything.
"""

from __future__ import annotations

import json
from pathlib import Path

from capybase.tier_a import (
    MIN_JUDGED,
    NOT_NOW,
    RATE_BAR,
    READY,
    TierADecision,
    consider_from_roots,
    consider_tier_a,
    load_tier_a,
    record_tier_a,
)


def test_nothing_judged_is_not_now():
    d = consider_tier_a(None, 0)
    assert d.decision == NOT_NOW
    assert "has not been measured" in d.rationale[0]


def test_the_corpus_bar():
    # a perfect rate over three fixtures is not evidence
    d = consider_tier_a(1.0, 3)
    assert d.decision == NOT_NOW
    assert "not a corpus yet" in d.rationale[0]
    assert d.min_judged == MIN_JUDGED
    # the bar is parameterizable (a smoke corpus lowers it) and
    # the record carries the bar used
    ok = consider_tier_a(1.0, 3, min_judged=3)
    assert ok.decision == READY


def test_the_rate_bar():
    d = consider_tier_a(0.97, 1000)
    assert d.decision == NOT_NOW
    assert "regression machine" in d.rationale[0]
    # 0.97 under a lowered bar is a READY the record can re-derive
    ok = consider_tier_a(0.97, 1000, rate_bar=0.95)
    assert ok.decision == READY


def test_ready_names_that_it_enables_nothing():
    d = consider_tier_a(1.0, 500)
    assert d.decision == READY
    assert "enables nothing by itself" in d.rationale[0]
    assert d.rate_bar == RATE_BAR


def test_the_record_round_trip(tmp_path):
    d = consider_tier_a(None, 0)
    path = tmp_path / "sub" / "tier_a_decision.json"
    record_tier_a(d, path)
    back = load_tier_a(path)
    assert back is not None
    assert back.decision == NOT_NOW
    assert back.rationale == d.rationale
    # a missing record is None (an unrecorded decision)
    assert load_tier_a(tmp_path / "absent.json") is None
    # a malformed record is None, never a crash
    (tmp_path / "junk.json").write_text("{not json",
                                        encoding="utf-8")
    assert load_tier_a(tmp_path / "junk.json") is None
    assert TierADecision.from_dict({"decision": "maybe"}) is None


def _write_correctness_journal(path: Path, verdicts: list[str]):
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [json.dumps({
        "seq": i + 1, "session_id": "s",
        "timestamp": "2026-10-08T20:00:00+00:00",
        "event_type": "plan_correctness",
        "payload": {"verdict": v}})
        for i, v in enumerate(verdicts)]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_from_roots_over_measured_journals(tmp_path):
    # 40 correct over 40 judged: both bars met -> READY
    _write_correctness_journal(
        tmp_path / "s1" / "journal.jsonl", ["correct"] * 40)
    d = consider_from_roots([tmp_path], min_judged=30)
    assert d.decision == READY
    assert d.judged == 40
    # one mismatch among 40: NOT_NOW with the gap named
    _write_correctness_journal(
        tmp_path / "s2" / "journal.jsonl", ["mismatch"])
    d2 = consider_from_roots([tmp_path], min_judged=30)
    assert d2.decision == NOT_NOW
    assert d2.judged == 41
    assert abs(d2.correctness_rate - 40 / 41) < 1e-9
    # nothing measured at all: the gate's own answer
    empty = tmp_path / "empty"
    empty.mkdir()
    d3 = consider_from_roots([empty])
    assert d3.decision == NOT_NOW
    assert d3.correctness_rate is None


def test_the_cli_dispatch(tmp_path, capsys):
    from capybase.cli import main

    _write_correctness_journal(
        tmp_path / "s1" / "journal.jsonl", ["correct"] * 2)
    out = tmp_path / "decision.json"
    rc = main(["tier-a", str(tmp_path), "--min-judged", "2",
               "--record", str(out)])
    assert rc == 0
    text = capsys.readouterr().out
    assert "TIER-A: READY" in text
    assert "recorded:" in text
    back = load_tier_a(out)
    assert back is not None and back.decision == READY
    assert back.min_judged == 2      # the bar used rides the record


def test_rr18_54_unreadable_record_is_none_not_crash(tmp_path):
    """RR18-54 (fails pre-fix): load_tier_a's tolerance caught only
    json.JSONDecodeError — a record that exists at is_file() but is
    unreadable at read_text() (a concurrent clean unlinking it, a
    permission change) raised PermissionError/FileNotFoundError
    straight through the 'never a crash' contract (probe pre-fix:
    chmod 000 → PermissionError escapes)."""
    import os

    from capybase.tier_a import load_tier_a

    f = tmp_path / "tier_a.json"
    f.write_text("{}")
    os.chmod(f, 0o000)
    try:
        assert load_tier_a(f) is None
    finally:
        os.chmod(f, 0o644)
    # the vanish-between-check-and-read shape: same OSError family
    class _Vanishing(type(tmp_path / "x")):
        def is_file(self):
            return True
        def read_text(self, **kw):
            raise FileNotFoundError(str(self))
    assert load_tier_a(_Vanishing(str(tmp_path / "gone.json"))) is None
    # malformed JSON still tolerant; a good record still loads
    f.write_text("{not json")
    assert load_tier_a(f) is None


def test_rr22_01_record_is_atomic(tmp_path, monkeypatch):
    """RR22-01 (fails pre-fix): record_tier_a wrote the decision file
    directly (O_TRUNC) — a kill mid-write left torn JSON that
    load_tier_a's pinned tolerance then read as None, silently
    erasing an approved calibrated decision (the RR21-54 Fabric.save
    disease at the Tier-A store). Atomic tmp + rename: a save dying
    AT the rename leaves the previous record byte-intact."""
    import os

    d1 = consider_tier_a(None, 0)
    path = tmp_path / "tier_a_decision.json"
    record_tier_a(d1, path)
    old_text = path.read_text(encoding="utf-8")

    def boom(src, dst):
        raise OSError("replace failed")
    monkeypatch.setattr(os, "replace", boom)
    d2 = consider_tier_a(1.0, 500)  # a different, READY decision
    try:
        record_tier_a(d2, path)
        raise AssertionError("record must propagate the failed rename")
    except OSError:
        pass
    monkeypatch.undo()
    # the prior calibrated record survives the dead save byte-intact
    assert path.read_text(encoding="utf-8") == old_text
    # a clean record leaves no tmp litter and round-trips
    record_tier_a(d2, path)
    assert not list(tmp_path.glob("*.tmp"))
    back = load_tier_a(path)
    assert back is not None and back.decision == READY
