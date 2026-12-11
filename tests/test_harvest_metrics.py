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


def test_rr23_14_a_vanishing_or_refused_journal_never_crashes_the_scan(
        tmp_path):
    """RR23-14 (fails pre-fix): _scan_events read journals bare —
    a file the OS refuses (permissions) or takes away between the
    is_file() check and the read raised an unhandled OSError,
    crashing the whole harvest; the module's own doctrine is the
    per-line unreadable counter. The refused journal now counts
    unreadable and the healthy ones still fold."""
    import os

    from capybase.harvest_metrics import _scan_events

    _session(tmp_path / "s_ok" / "journal.jsonl", "s1", [
        _attempt("model", "solved", 50)])
    bad_dir = tmp_path / "s_bad"
    bad_dir.mkdir()
    bad = bad_dir / "journal.jsonl"
    bad.write_text('{"seq": 1, "session_id": "s2"}\n')
    os.chmod(bad, 0o000)
    try:
        events, unreadable = _scan_events([tmp_path])  # pre-fix: raises
        assert unreadable == 1
        assert {e["session_id"] for e in events} == {"s1"}
    finally:
        os.chmod(bad, 0o644)
    # the same refusal through the FULL report path (the fold
    # drives routing_dataset + contribution_labels, each with the
    # same bare read pre-fix — a _scan_events-only fix would still
    # crash here)
    os.chmod(bad, 0o000)
    try:
        report = fold_harvest_report([tmp_path])  # pre-fix: raises
        assert "waste" in render_report(report)
    finally:
        os.chmod(bad, 0o644)


def test_rr23_14_the_sort_key_survives_a_vanished_candidate(
        tmp_path, monkeypatch):
    """RR23-14's twin site (fails pre-fix): the recency sort ran
    `p.stat().st_mtime` on the glob's candidates — a journal
    deleted between the glob and the sort crashed the fold BEFORE
    any is_file() check could skip it (probe pre-fix:
    FileNotFoundError from the sort key). safe_mtime reads a
    vanished candidate as 0.0; the is_file() guard then skips it."""
    from unittest.mock import patch

    from capybase.routing_dataset import fold_routing_dataset

    _session(tmp_path / "s_ok" / "journal.jsonl", "s1", [
        _attempt("model", "solved", 50)])
    vanished = tmp_path / "s_gone" / "journal.jsonl"  # never exists

    def _glob(self, pattern):
        if pattern.endswith("journal.jsonl"):
            return iter([vanished,
                         tmp_path / "s_ok" / "journal.jsonl"])
        return iter([])

    with patch.object(Path, "glob", _glob):
        out = fold_routing_dataset([tmp_path])  # pre-fix: raises
    assert out["sessions"] == 1
    assert [r["session_id"] for r in out["rows"]] == ["s1"]


def test_rr23_15_non_finite_walls_never_reach_the_render(tmp_path):
    """RR23-15 (fails pre-fix): NaN and ±inf wall_ms PASS the
    isinstance filter (json parses NaN literals and 1e400 straight
    to float), poison every sum — bool(nan) is True, so the ratio
    branch fired with nan/nan — and render_report's allow_nan=False
    contract crashed the CLI on one bad telemetry row (probe
    pre-fix: 'Out of range float values are not JSON compliant:
    nan' from a single NaN wall). Non-finite and negative walls
    refuse their row; the honest walls still aggregate."""
    import math

    bad = tmp_path / "s1" / "journal.jsonl"
    bad.parent.mkdir()
    bad.write_text(
        '{"seq": 1, "session_id": "s1", "timestamp": "t",'
        ' "event_type": "session_started", "payload": {}}\n'
        '{"seq": 2, "session_id": "s1", "timestamp": "t",'
        ' "event_type": "mechanism_attempt", "path": "f.py",'
        ' "unit_id": "u1", "payload": {"mechanism": "model",'
        ' "fingerprint": "fp1", "outcome": "solved",'
        ' "residuals_before": 2, "residuals_after": 0,'
        ' "wall_ms": NaN}}\n'
        '{"seq": 3, "session_id": "s1", "timestamp": "t",'
        ' "event_type": "mechanism_attempt", "path": "f.py",'
        ' "unit_id": "u1", "payload": {"mechanism": "gate",'
        ' "fingerprint": "fp2", "outcome": "solved",'
        ' "residuals_before": 2, "residuals_after": 0,'
        ' "wall_ms": 100}}\n'
        '{"seq": 4, "session_id": "s1", "timestamp": "t",'
        ' "event_type": "mechanism_attempt", "path": "f.py",'
        ' "unit_id": "u1", "payload": {"mechanism": "probe",'
        ' "fingerprint": "fp3", "outcome": "solved",'
        ' "residuals_before": 2, "residuals_after": 0,'
        ' "wall_ms": 1e400}}\n'
        '{"seq": 5, "session_id": "s1", "timestamp": "t",'
        ' "event_type": "mechanism_attempt", "path": "f.py",'
        ' "unit_id": "u1", "payload": {"mechanism": "odd",'
        ' "fingerprint": "fp4", "outcome": "solved",'
        ' "residuals_before": 2, "residuals_after": 0,'
        ' "wall_ms": -5}}\n'
        '{"seq": 6, "session_id": "s1", "timestamp": "t",'
        ' "event_type": "session_completed",'
        ' "payload": {"head_after": "abc"}}\n')
    report = fold_harvest_report([tmp_path])
    w = report["waste"]
    # only the honest wall aggregates (NaN, inf, negative refused)
    assert w["total_mechanism_cost_wall_ms"] == 100.0  # pre-fix: nan
    assert math.isfinite(w["waste_ratio"])            # pre-fix: nan
    out = render_report(report)                   # pre-fix: raises
    assert "NaN" not in out                    # json's literal spelling


def test_rr23_15_absurd_finite_walls_cannot_overflow_the_sums(
        tmp_path):
    """RR23-15's accumulation leg: the row filter admits any
    FINITE wall, but two ~1.8e308 rows overflow the SUM to inf —
    and the report carries the sums themselves (not just the
    ratio), so the render's no-NaN law needs the guard at the
    accumulator (probe pre-shape: total inf, waste_ratio nan).
    A row whose addition would break the sums' finiteness refuses
    itself; the finite part stands."""
    huge = 1.7e308
    bad = tmp_path / "s1" / "journal.jsonl"
    bad.parent.mkdir()
    rows = ['{"seq": 1, "session_id": "s1", "timestamp": "t",'
            ' "event_type": "session_started", "payload": {}}']
    for i, wall in enumerate((huge, huge), start=2):
        rows.append(
            '{"seq": %d, "session_id": "s1", "timestamp": "t",'
            ' "event_type": "mechanism_attempt", "path": "f.py",'
            ' "unit_id": "u1", "payload": {"mechanism": "m%d",'
            ' "fingerprint": "fp%d", "outcome": "solved",'
            ' "residuals_before": 2, "residuals_after": 0,'
            ' "wall_ms": %r}}' % (i, i - 1, i - 1, wall))
    rows.append('{"seq": 4, "session_id": "s1", "timestamp": "t",'
                ' "event_type": "session_completed",'
                ' "payload": {"head_after": "abc"}}')
    bad.write_text("\n".join(rows) + "\n")
    report = fold_harvest_report([tmp_path])
    w = report["waste"]
    assert w["total_mechanism_cost_wall_ms"] == huge  # second refused
    out = render_report(report)               # the verifier
    assert "Infinity" not in out and "NaN" not in out


def test_the_harvest_scan_falls_back_to_the_journal_directory_for_id_less_events(
        tmp_path):
    """The id-less journal's fallback identity (the routing-dataset
    fold's spelling): the canonical reader answers "" for an event
    that carries no session_id, and this scan took that "" raw — its
    dedup keys are global across journals and its per-journal anon
    counter restarts at every journal, so two session directories'
    id-less, seq-less events both took the first counter value (the
    second journal's event vanishing as a copy of the first) and
    every id-less event of every journal folded into one session
    bucket. The journal's directory name stands in for the missing
    id, at the dedup and at the per-session grouping."""
    # two id-less, seq-less, step-less attempts: same "" sid, same
    # restart-at-one anon counter — one dedup key between them
    for name in ("s1", "s2"):
        d = tmp_path / name
        d.mkdir()
        (d / "journal.jsonl").write_text(
            '{"event_type": "mechanism_attempt", '
            '"payload": {"mechanism": "docs_union"}}\n',
            encoding="utf-8")

    from capybase.harvest_metrics import _scan_events

    events, _unr = _scan_events([tmp_path])
    assert len(events) == 2          # the second journal's event is
    #                                  not a copy of the first's
    rep = fold_harvest_report([tmp_path])
    assert rep["sessions"] == 2      # one bucket per journal, not one
    assert rep["cascade"]["mechanism_attempts"] == 2
