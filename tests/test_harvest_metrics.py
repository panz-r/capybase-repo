"""S29-383: the resolution-universe partition + the harvest
metrics — the entry/participation split (never one exclusive
label), the waste ratio over the labeled attempts, the shadow
data-quality counters with the SA22-rate interpretation
stated, and the canonical render.
"""

from __future__ import annotations

import json
from pathlib import Path

from capybase.harvest_metrics import (
    CASCADE,
    POST_CANDIDATE,
    PRE_CASCADE,
    classify_session,
    fold_harvest_report,
    render_report,
)


def _session(path: Path, sid: str, events: list[dict]):
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [json.dumps({
        "seq": 1, "session_id": sid,
        "timestamp": "2026-10-11T00:00:00+00:00",
        "event_type": "session_started", "payload": {}})]
    seq = 1
    for ev in events:
        seq += 1
        # real journals carry path/unit_id at the EVENT top
        # level — the label fold keys final contributors on
        # them (the S29-364 find)
        lines.append(json.dumps({
            "seq": seq, "session_id": sid,
            "timestamp": "2026-10-11T00:00:00+00:00",
            "event_type": ev[0], "path": "f.py",
            "unit_id": "u1", "payload": ev[1]}))
    seq += 1
    lines.append(json.dumps({
        "seq": seq, "session_id": sid,
        "timestamp": "2026-10-11T00:00:59+00:00",
        "event_type": "session_completed",
        "payload": {"head_after": "abc"}}))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _attempt(mech, outcome, wall):
    return ("mechanism_attempt", {
        "mechanism": mech,
        "fingerprint": f"fp-{mech}-{wall}",
        "outcome": outcome,
        "residuals_before": 2,
        "residuals_after": 0 if outcome == "solved" else 2,
        "obligations_before": 0, "obligations_after": 0,
        "wall_ms": wall, "model_calls": 0,
        "validation_calls": 1})


def test_the_partition_entry_and_participation(tmp_path):
    # THE NON-EXCLUSIVE SPLIT: a rescued case participates in
    # pre-cascade only (entry pre-cascade); a case that ran
    # the cascade AND repaired past a rejected candidate
    # participates in both cascade and post-candidate (entry
    # cascade — the router entered); a rescue SHADOW alone is
    # a look, not a resolution
    _session(
        tmp_path / "s1" / "journal.jsonl", "rescued", [
            ("replay_plan_shadow", {}),
            ("replay_plan_rescued", {}),
        ])
    _session(
        tmp_path / "s2" / "journal.jsonl", "cascaded-repaired", [
            ("replay_plan_rescue_declined", {}),
            ("routing_shadow",
             {"legacy_choice": "m", "v0_choice": "m",
              "agree": True, "reason": "", "state_key": "k"}),
            _attempt("docs_union", "declined", 10),
            ("candidate_generated", {}),
            ("candidate_rejected", {}),
            ("cegis_family_signature", {}),
            ("candidate_accepted",
             {"candidate_id": "c", "via": "llm"}),
        ])
    _session(
        tmp_path / "s3" / "journal.jsonl", "shadow-only-look", [
            ("replay_plan_shadow", {}),
            _attempt("list_union", "solved", 5),
        ])
    rep = fold_harvest_report([tmp_path])
    ru = rep["resolution_universe"]
    assert ru["entry_pre_cascade"] == 1
    assert ru["entry_cascade"] == 2
    assert ru["participation_counts"] == {
        PRE_CASCADE: 1, CASCADE: 2, POST_CANDIDATE: 1}
    assert ru["pre_cascade_provenance"] == {
        "replay_plan_rescued": 1}


def test_the_shadow_counters_and_zero_effect(tmp_path):
    # the cf outcome distribution + authoritative_effect 0 BY
    # CONSTRUCTION (reported, never assumed) + the slot_decline
    _session(
        tmp_path / "s" / "journal.jsonl", "s", [
            _attempt("llm", "solved", 5),
            ("candidate_accepted",
             {"candidate_id": "c", "via": "llm"}),
            ("counterfactual_shadow", {
                "via": "llm",
                "alternatives": [
                    {"mechanism": "docs_union",
                     "proposal_outcome": "would_have_solved"},
                    {"mechanism": "list_union",
                     "proposal_outcome": "declined"}],
                "not_shadowed": [
                    {"mechanism": "x", "reason": "session_cap"}],
                "selection": {"policy": "uncertainty_v1",
                              "ranked": []},
                "state_key": "k"}),
        ])
    rep = fold_harvest_report([tmp_path])
    sq = rep["shadow_data_quality"]
    assert sq["shadow_rows"] == 2
    assert sq["shadow_solved"] == 1
    assert sq["shadow_declined"] == 1
    assert sq["not_shadowed_declines"] == 1
    assert sq["authoritative_effect"] == 0
    assert "SILENT-WRONG-MERGE" in sq["note"]


def test_the_waste_ratio_components(tmp_path):
    # wasted (no_effect + redundant) / total; useful (unique +
    # marginal); unknown in the total, conservatively in
    # neither bucket. The labels ride via the contribution
    # join — feed attempts whose outcomes make the labels
    # derivable: a final-acceptance solve labels unique; a
    # declined attempt labels no_effect
    _session(
        tmp_path / "s" / "journal.jsonl", "s", [
            _attempt("docs_union", "declined", 100),   # no_effect
            _attempt("list_union", "declined", 200),   # no_effect
            _attempt("llm", "solved", 700),            # unique
            ("candidate_accepted",
             {"candidate_id": "c", "via": "llm"}),
        ])
    rep = fold_harvest_report([tmp_path])
    w = rep["waste"]
    assert w["wasted_cost_wall_ms"] == 300.0
    assert w["useful_cost_wall_ms"] == 700.0
    assert w["total_mechanism_cost_wall_ms"] == 1000.0
    assert w["waste_ratio"] == 0.3


def test_determinism_and_ingest_twice(tmp_path):
    _session(
        tmp_path / "s" / "journal.jsonl", "s", [
            _attempt("llm", "solved", 5),
            ("candidate_accepted",
             {"candidate_id": "c", "via": "llm"}),
        ])
    copy = tmp_path / "copy"
    copy.mkdir()
    (copy / "journal.jsonl").write_text(
        (tmp_path / "s" / "journal.jsonl").read_text(),
        encoding="utf-8")
    a = render_report(fold_harvest_report([tmp_path]))
    b = render_report(fold_harvest_report([tmp_path]))
    c = render_report(fold_harvest_report(
        [tmp_path, tmp_path, copy]))
    assert a == b == c


def test_the_cli_dispatch(tmp_path, capsys):
    from capybase.cli import main

    _session(
        tmp_path / "s" / "journal.jsonl", "s", [
            _attempt("llm", "solved", 5),
            ("candidate_accepted",
             {"candidate_id": "c", "via": "llm"}),
        ])
    rc = main(["harvest-report", str(tmp_path)])
    assert rc == 0
    out = capsys.readouterr().out
    assert "HARVEST REPORT:" in out
    assert "authoritative_effect 0" in out


def test_rr17_06_generator_roots_do_not_fold_to_empty(tmp_path):
    """RR17-06: fold_harvest_report consumed the roots iterable
    THREE times (_scan_events, then list(roots) for the routing
    dataset and again for the labels) — a generator input drained
    on the first pass left the later folds with NOTHING: empty
    dataset rows, empty labels, waste_ratio silently None. Roots
    materialize once (the RR16-62 census class, next site)."""
    _session(
        tmp_path / "s1" / "journal.jsonl", "rescued", [
            ("replay_plan_shadow", {}),
            ("replay_plan_rescued", {}),
        ])
    # a SECOND session carrying a routing-dataset row: the LATER
    # folds key on mechanism_attempt and must see it too (an
    # attempt would re-classify the rescued session, so it rides
    # its own session)
    _session(
        tmp_path / "s2" / "journal.jsonl", "cascaded", [
            ("replay_plan_rescue_declined", {}),
            _attempt("llm", "solved", 5),
        ])
    list_rep = fold_harvest_report([tmp_path])
    gen_rep = fold_harvest_report(p for p in [tmp_path])
    # the generator fold sees the SAME universe the list fold does
    assert gen_rep["resolution_universe"]["entry_pre_cascade"] == \
        list_rep["resolution_universe"]["entry_pre_cascade"] == 1
    # and the downstream folds rode the same roots (not empty):
    # the routing dataset and labels folds see the identical rows
    assert gen_rep == list_rep
