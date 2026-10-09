"""M9 / SA22 (S29-313h's registration): the GATED
enforcement-flip consideration — decide whether the semantic gate
enforces (reject on counterexample) ONLY at a measured
silent-wrong-merge rate over a real shadow corpus (SA17's rows);
the decision is RECORDED, not presumed. NOT NOW is a first-class
outcome; an ENFORCE names the rungs the catching evidence
exercised and enables nothing by itself; SHADOW-ONLY is the
honest answer when a real corpus shows zero catches.
"""

from __future__ import annotations

import json
from pathlib import Path

from capybase.semantic_enforcement import (
    ENFORCE,
    MIN_SHADOWED,
    NOT_NOW,
    RATE_BAR,
    SHADOW_ONLY,
    EnforcementDecision,
    consider_enforcement,
    consider_from_roots,
    load_enforcement_decision,
    record_enforcement_decision,
)
from capybase.semantic_shadow import ShadowVerdict, shadow_summary


def _row(subject: str, *, swm: bool, levels=(0, 1, 2)) \
        -> ShadowVerdict:
    """One consistent shadow row (the fields must hold among
    themselves: the counterfactual is one decision, the
    disagreement flag is its product)."""
    return ShadowVerdict(
        subject=subject,
        normal_accepted=True,
        would_accept=not swm,
        would_reject=swm,
        silent_wrong_merge=swm,
        counterexample_ids=("cx-1",) if swm else (),
        levels_run=tuple(levels),
        stop_reason="counterexample_found" if swm
        else "sufficiently_evidenced")


def test_nothing_shadowed_is_not_now():
    d = consider_enforcement([])
    assert d.decision == NOT_NOW
    assert d.swm_rate is None
    assert "has not measured any flow" in d.rationale[0]
    assert d.enforcement_levels == ()


def test_the_corpus_bar():
    # four agreeing rows are an anecdote, not a corpus
    d = consider_enforcement([_row(f"s{i}", swm=False)
                              for i in range(4)])
    assert d.decision == NOT_NOW
    assert "not a corpus yet" in d.rationale[0]
    assert d.min_shadowed == MIN_SHADOWED
    # the bar is parameterizable (a smoke corpus lowers it) and
    # the record carries the bar used
    ok = consider_enforcement([_row(f"s{i}", swm=False)
                               for i in range(4)],
                              min_shadowed=4)
    assert ok.decision == SHADOW_ONLY


def test_zero_catches_over_a_corpus_is_shadow_only():
    # a real corpus with zero disagreements: enforcement would
    # add blockage risk with no demonstrated catch
    d = consider_enforcement([_row(f"s{i}", swm=False)
                              for i in range(MIN_SHADOWED)])
    assert d.decision == SHADOW_ONLY
    assert d.swm_rate == 0.0
    assert "no demonstrated catch" in d.rationale[0]


def test_enforce_names_its_levels_and_enables_nothing():
    # 3 catches in 30: the rate is measurable and above the bar
    rows = [_row(f"s{i}", swm=(i % 10 == 0),
                 levels=(0, 1, 2) if i % 10 == 0 else (0, 1))
            for i in range(MIN_SHADOWED)]
    d = consider_enforcement(rows)
    assert d.decision == ENFORCE
    assert d.silent_wrong_merge == 3
    assert d.shadowed == MIN_SHADOWED
    assert abs(d.swm_rate - 0.1) < 1e-9
    # the rungs the CATCHING walks exercised — not the clean
    # walks' rungs, not rungs nobody ran
    assert d.enforcement_levels == (0, 1, 2)
    assert "enables nothing by itself" in d.rationale[0]
    # the strict-above semantics at the default bar: one catch
    # in a corpus crosses it; zero does not (the bar carries)
    one = consider_enforcement(
        [_row(f"s{i}", swm=(i == 0)) for i in range(MIN_SHADOWED)],
        rate_bar=0.0)
    assert one.decision == ENFORCE


def test_the_dedup_is_the_summarys_fold():
    """The journal-copies lesson (S29-315x's shape): the same
    corpus in two copies is ONE corpus — and the decision's
    counts can never disagree with shadow_summary's rate, because
    both consume the same fold."""
    rows = [_row(f"s{i}", swm=(i % 10 == 0))
            for i in range(MIN_SHADOWED)]
    d = consider_enforcement(rows + rows)
    assert d.shadowed == MIN_SHADOWED
    assert d.silent_wrong_merge == 3
    summary = shadow_summary(rows + rows)
    assert d.swm_rate == summary["silent_wrong_merge_rate"]
    assert d.would_reject == summary["would_reject"]


def test_the_record_round_trip(tmp_path):
    rows = [_row(f"s{i}", swm=(i % 10 == 0))
            for i in range(MIN_SHADOWED)]
    d = consider_enforcement(rows)
    path = tmp_path / "sub" / "enforcement_decision.json"
    record_enforcement_decision(d, path)
    back = load_enforcement_decision(path)
    assert back == d
    assert back.decision == ENFORCE
    assert back.rationale == d.rationale
    # a missing record is None (an unrecorded decision)
    assert load_enforcement_decision(
        tmp_path / "absent.json") is None
    # a malformed record is None, never a crash
    (tmp_path / "junk.json").write_text("{not json",
                                        encoding="utf-8")
    assert load_enforcement_decision(tmp_path / "junk.json") \
        is None
    assert EnforcementDecision.from_dict(
        {"decision": "maybe"}) is None
    # the record's load-bearing consistency: an ENFORCE names the
    # rungs it earned, and ONLY an enforce does
    bad = dict(d.to_dict())
    bad["decision"] = ENFORCE
    bad["enforcement_levels"] = []
    assert EnforcementDecision.from_dict(bad) is None
    bad2 = dict(consider_enforcement(
        [_row(f"s{i}", swm=False) for i in range(MIN_SHADOWED)]
    ).to_dict())
    bad2["enforcement_levels"] = [2]
    assert EnforcementDecision.from_dict(bad2) is None


def _write_shadow_journal(path: Path, rows: list[dict],
                          extra_lines=()):
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [json.dumps({
        "seq": i + 1, "session_id": "s",
        "timestamp": "2026-10-09T12:00:00+00:00",
        "event_type": "semantic_assurance_shadow",
        "payload": r})
        for i, r in enumerate(rows)]
    lines.extend(extra_lines)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _payload(subject: str, *, swm: bool, levels=(0, 1, 2)) -> dict:
    return _row(subject, swm=swm, levels=levels).to_dict()


def test_from_roots_over_shadow_journals(tmp_path):
    # 40 rows, 4 catches: over both bars -> ENFORCE
    rows = [_payload(f"a{i}", swm=(i % 10 == 0))
            for i in range(40)]
    _write_shadow_journal(tmp_path / "s1" / "journal.jsonl", rows)
    d = consider_from_roots([tmp_path], min_shadowed=30)
    assert d.decision == ENFORCE
    assert d.shadowed == 40
    assert d.unreadable == 0
    # the SAME rows in a second journal copy: still one corpus
    # (the journal-copies fold), plus a garbled payload and a
    # torn line — both NAMED, neither counted toward the corpus
    garbled = json.dumps({
        "event_type": "semantic_assurance_shadow",
        "payload": {"subject": "", "normal_accepted": "yes"}})
    _write_shadow_journal(tmp_path / "s2" / "journal.jsonl",
                          rows, extra_lines=[garbled,
                                             "{torn json"])
    d2 = consider_from_roots([tmp_path], min_shadowed=30)
    assert d2.shadowed == 40
    assert d2.unreadable == 2
    assert d2.decision == ENFORCE
    # nothing shadowed at all: the gate's own answer
    empty = tmp_path / "empty"
    empty.mkdir()
    d3 = consider_from_roots([empty])
    assert d3.decision == NOT_NOW
    assert d3.swm_rate is None


def test_the_cli_dispatch(tmp_path, capsys):
    from capybase.cli import main

    rows = [_payload(f"s{i}", swm=(i == 0), levels=(2,))
            for i in range(4)]
    _write_shadow_journal(tmp_path / "journal.jsonl", rows)
    out = tmp_path / "decision.json"
    rc = main(["semantic-enforcement", str(tmp_path),
               "--min-shadowed", "4", "--record", str(out)])
    assert rc == 0
    text = capsys.readouterr().out
    assert "SEMANTIC ENFORCEMENT: FLIP EARNED" in text
    assert "recorded:" in text
    back = load_enforcement_decision(out)
    assert back is not None and back.decision == ENFORCE
    assert back.min_shadowed == 4   # the bar used rides the record
    assert back.enforcement_levels == (2,)
    # zero catches over the same-size corpus: shadow-only
    clean = [_payload(f"c{i}", swm=False) for i in range(4)]
    _write_shadow_journal(tmp_path / "clean" / "journal.jsonl",
                          clean)
    rc2 = main(["semantic-enforcement", str(tmp_path / "clean"),
                "--min-shadowed", "4"])
    assert rc2 == 0
    assert "SEMANTIC ENFORCEMENT: SHADOW-ONLY" \
        in capsys.readouterr().out
