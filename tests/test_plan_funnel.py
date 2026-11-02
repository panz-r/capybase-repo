"""RP13 (the M8 arc's evaluation task): the planner funnel — the
nine-stage funnel, the three headline metrics, and the four
secondary, as computed journal projections (Gate B's pattern).
"""

from __future__ import annotations

import json
from pathlib import Path

from capybase.plan_funnel import (
    FUNNEL_STAGES,
    PlanFunnelStats,
    aggregate_roots,
    aggregate_session,
)


def _write_journal(path: Path, events: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = []
    base = "2026-10-08T20:00:00+00:00"
    for i, (et, payload) in enumerate(events):
        lines.append(json.dumps({
            "seq": i + 1,
            "timestamp": f"2026-10-08T20:0{i}:00+00:00"
            if i < 10 else base,
            "session_id": "s1", "event_type": et,
            "payload": payload}))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_the_funnel_projection(tmp_path):
    d = tmp_path / "session"
    _write_journal(d / "journal.jsonl", [
        ("step_started", {"step": 1}),
        ("replay_plan_rescued", {
            "commit": "c1", "plan_id": "replay-a",
            "states": {"direct_transport": 2,
                       "already_satisfied": 1},
            "paths": ["f.py"]}),
        ("replay_plan_rescued", {          # the journal-copies dup
            "commit": "c1", "plan_id": "replay-a",
            "states": {"direct_transport": 2,
                       "already_satisfied": 1},
            "paths": ["f.py"]}),
        ("step_continued", {}),
        ("step_started", {"step": 2}),
        ("replay_plan_rescue_declined", {
            "commit": "c2", "reason": "not_fully_verified",
            "states": {"residual": 2, "direct_transport": 1}}),
        ("replay_plan_skip", {
            "commit": "c3", "plan_id": "replay-b",
            "states": {"already_satisfied": 4},
            "summary": "4/4 ALREADY_SATISFIED -> EMPTY "
                       "COMMIT/SKIP"}),
        ("candidate_generated", {"unit": "u1"}),
        ("candidate_generated", {"unit": "u2"}),
        ("tests_started", {"label": "pre_continue"}),
        ("replay_plan_error", {"stage": "rescue"}),
    ])
    stats = PlanFunnelStats()
    aggregate_session(d, stats)
    # THE NINE-STAGE FUNNEL: 3 commits examined (c1 rescued, c2
    # declined, c3 skipped — c1's duplicate folded once); 10
    # obligations extracted; 5 satisfied+transported discharged on
    # the rescued/skipped commits, 1 transported + 2 residual on
    # the declined one; the resolver took 1 commit (the decline)
    assert stats.commits_examined == 3
    assert stats.obligations_extracted == 10
    assert stats.satisfied == 5
    assert stats.transported == 3
    assert stats.residual == 2
    assert stats.resolver == 1
    assert stats.rescues == 1 and stats.skips == 1
    assert stats.declines == {"not_fully_verified": 1}
    assert stats.errors == 1
    # the secondary: 2 model calls recorded (the resolver's c2),
    # 2 avoided (the rescue + the skip), 1 validation run
    assert stats.model_calls == 2
    assert stats.model_calls_avoided == 2
    assert stats.validation_runs == 1
    # time per commit: step 1 opens at 20:00 and closes
    # (step_continued) at 20:03 -> 180s; the second step never
    # closes in this fixture -> ONE measured duration
    assert stats.step_seconds == [180.0]
    assert stats.mean_time_per_commit == 180.0
    # the headline: discharged = 5 satisfied + 3 transported = 8/10
    assert abs(stats.discharge_rate - 0.8) < 1e-9
    assert abs(stats.residual_reduction - 0.8) < 1e-9
    # jointly-planned and model-planned read 0 honestly (their
    # wirings do not exist yet)
    assert stats.jointly_planned == 0 and stats.model_planned == 0
    # the summary renders every stage and metric
    text = stats.summary()
    assert "3 commits examined" in text
    assert "10 obligations" in text
    assert "discharge 80.0%" in text
    assert "residual reduction 80.0%" in text
    assert "2 model calls avoided" in text
    assert "not_fully_verified=1" in text
    assert "shadow passes" in text


def test_shadow_then_rescued_counts_everything(tmp_path):
    # the RP16 review's probe, pinned: the REAL live journal shape
    # is shadow FIRST then the outcome events — the shadow's
    # seen-commit registration used to `continue` the rescue/skip
    # branches away, zeroing rescues, skips, and
    # model_calls_avoided; event families now dedup by their OWN
    # commit keys and the commit row counts exactly once
    d = tmp_path / "session"
    _write_journal(d / "journal.jsonl", [
        ("replay_plan_shadow", {
            "commit": "c1", "plan_id": "replay-a",
            "states": {"direct_transport": 1},
            "fully_verified": True}),
        ("replay_plan_rescued", {
            "commit": "c1", "plan_id": "replay-a",
            "states": {"direct_transport": 1},
            "paths": ["f.py"]}),
        ("replay_plan_rescued", {         # the journal-copies dup
            "commit": "c1", "plan_id": "replay-a",
            "states": {"direct_transport": 1},
            "paths": ["f.py"]}),
        ("replay_plan_shadow", {
            "commit": "c2",
            "states": {"already_satisfied": 4},
            "fully_verified": True}),
        ("replay_plan_skip", {
            "commit": "c2", "states": {"already_satisfied": 4},
            "summary": "4/4 ALREADY_SATISFIED -> EMPTY "
                       "COMMIT/SKIP"}),
    ])
    stats = PlanFunnelStats()
    aggregate_session(d, stats)
    assert stats.shadow_passes == 2
    assert stats.rescues == 1 and stats.skips == 1
    assert stats.model_calls_avoided == 2
    assert stats.commits_examined == 2     # one row per commit
    assert stats.obligations_extracted == 5


def test_correctness_tallies_dedup_by_case(tmp_path):
    # the RP15 review's probe, pinned: the same 30 oracle cases in
    # TWO journal copies counted 60 judged — crossing the Tier-A
    # corpus bar on DOUBLED evidence (a READY verdict on half the
    # proof); one case, one tally now
    import json as _json

    for session in ("s1", "s1-copy"):
        d = tmp_path / session
        d.mkdir(parents=True)
        d.joinpath("journal.jsonl").write_text(
            "\n".join(
                _json.dumps({
                    "seq": i + 1, "session_id": session,
                    "timestamp": "2026-10-08T20:00:00+00:00",
                    "event_type": "plan_correctness",
                    "payload": {"case": f"c{i}",
                                "verdict": "correct"}})
                for i in range(30)) + "\n")
    stats = aggregate_roots([tmp_path])
    assert stats.correctness == {"correct": 30}
    from capybase.tier_a import consider_from_roots
    d = consider_from_roots([tmp_path])
    assert d.judged == 30


def test_the_construction_decline_counts_examined(tmp_path):
    # the construction-level decline carries obligations=N (no
    # states): examined + extracted, unclassified => the resolver
    d = tmp_path / "session"
    _write_journal(d / "journal.jsonl", [
        ("replay_plan_rescue_declined", {
            "commit": "c4",
            "reason": "plan_construction_declined",
            "obligations": 3})])
    stats = PlanFunnelStats()
    aggregate_session(d, stats)
    assert stats.commits_examined == 1
    assert stats.obligations_extracted == 3
    assert stats.resolver == 1
    assert stats.satisfied == 0 and stats.transported == 0


def test_lineage_metric_requires_a_hit(tmp_path):
    # the RP17 review's metric catch, pinned: a consult with
    # hits=0 CONSUMED nothing — counting it inflated 'avoided
    # fresh mapping'; only hits-gated consults count (deduped by
    # commit)
    d = tmp_path / "session"
    _write_journal(d / "journal.jsonl", [
        ("series_lineage_used", {"commit": "c1", "hits": 0,
                                 "stale": 0}),
        ("series_lineage_used", {"commit": "c2", "hits": 2,
                                 "stale": 1}),
        ("series_lineage_used", {"commit": "c2", "hits": 2,
                                 "stale": 1}),   # the second view
    ])
    stats = PlanFunnelStats()
    aggregate_session(d, stats)
    assert stats.lineage_avoidances == 1


def test_the_duplicated_decline_folds_once(tmp_path):
    # the review's probe, pinned: a duplicated decline (the
    # journal-copies class) used to double-count obligations,
    # residual, and the histogram — poisoning the headline
    # metrics' denominators; only the resolver count was guarded
    d = tmp_path / "session"
    _write_journal(d / "journal.jsonl", [
        ("replay_plan_rescue_declined", {
            "commit": "c2", "reason": "not_fully_verified",
            "states": {"residual": 2,
                       "direct_transport": 1}}),
        ("replay_plan_rescue_declined", {
            "commit": "c2", "reason": "not_fully_verified",
            "states": {"residual": 2,
                       "direct_transport": 1}})])
    stats = PlanFunnelStats()
    aggregate_session(d, stats)
    assert stats.obligations_extracted == 3
    assert stats.residual == 2
    assert stats.declines == {"not_fully_verified": 1}
    assert stats.resolver == 1


def test_the_last_steps_duration_is_not_lost(tmp_path):
    # the review's second catch: reading only the NEXT step_started
    # dropped the run's FINAL commit duration — the brackets close
    # on step_continued/session_completed/escalated
    d = tmp_path / "session"
    _write_journal(d / "journal.jsonl", [
        ("step_started", {}),
        ("replay_plan_rescued", {
            "commit": "c1", "states": {"direct_transport": 1}}),
        ("step_continued", {}),
        ("step_started", {}),
        ("replay_plan_skip", {
            "commit": "c2", "states": {"already_satisfied": 1}}),
        ("session_completed", {}),
    ])
    stats = PlanFunnelStats()
    aggregate_session(d, stats)
    assert len(stats.step_seconds) == 2      # BOTH steps measured
    assert stats.step_seconds == [120.0, 120.0]   # 20:00->20:02,
    # 20:03->20:05
    assert stats.mean_time_per_commit == 120.0


def test_the_correctness_projection(tmp_path):
    d = tmp_path / "session"
    _write_journal(d / "journal.jsonl", [
        ("plan_correctness", {"verdict": "correct"}),
        ("plan_correctness", {"verdict": "correct"}),
        ("plan_correctness", {"verdict": "mismatch"}),
        # NOT_CLEAN never judged — the oracle's own law
        ("plan_correctness", {"verdict": "not_clean"}),
    ])
    stats = PlanFunnelStats()
    aggregate_session(d, stats)
    assert stats.correctness == {"correct": 2, "mismatch": 1,
                                 "not_clean": 1}
    assert abs(stats.correctness_rate - 2 / 3) < 1e-9


def test_empty_corpus_reads_are_honest(tmp_path):
    d = tmp_path / "session"
    _write_journal(d / "journal.jsonl", [("step_started", {})])
    stats = aggregate_roots([tmp_path])
    assert stats.sessions_scanned == 1
    assert stats.discharge_rate is None       # never a vacuous 0.0
    assert stats.residual_reduction is None
    assert stats.correctness_rate is None
    assert stats.mean_time_per_commit is None
    # the lineage driver is absent: the honest 0.0 RATE (commits
    # ran, none used lineage) — distinguishable from None (no
    # commits at all)
    assert stats.commits_examined == 0
    assert stats.lineage_avoidance_rate is None
    stats.commits_examined = 2
    assert stats.lineage_avoidance_rate == 0.0


def test_aggregate_roots_dedups_session_copies(tmp_path):
    # the same session dir reachable through two roots folds once
    d = tmp_path / "a" / "session"
    _write_journal(d / "journal.jsonl", [
        ("replay_plan_rescued", {
            "commit": "c1",
            "states": {"direct_transport": 1}})])
    stats = aggregate_roots([tmp_path / "a", tmp_path / "a"])
    assert stats.rescues == 1
    assert stats.obligations_extracted == 1


def test_corrupt_lines_are_errors_never_crashes(tmp_path):
    d = tmp_path / "session"
    d.mkdir(parents=True)
    (d / "journal.jsonl").write_text(
        "{not json\n"
        # a line that PARSES but is not an event object — the
        # S29-340b note (the semantic reader's contract, now
        # mirrored here): counted in the same tally, no crash
        + "[1, 2, 3]\n"
        + '"just a string"\n'
        # the SECOND review's find: a well-formed event with a
        # TRUTHY non-dict payload — the event-level guard stops
        # one level short; the payload guard catches these
        + json.dumps({"event_type": "replay_plan_rescued",
                      "payload": "a string payload",
                      "timestamp": "2026-10-09T12:00:00+00:00",
                      "session_id": "s"}) + "\n"
        + json.dumps({"event_type": "step_started",
                      "payload": ["a", "list"],
                      "timestamp": "2026-10-09T12:00:01+00:00",
                      "session_id": "s"}) + "\n"
        + json.dumps({"event_type": "replay_plan_rescued",
                      "payload": {"commit": "c9",
                                  "states": {"transformed": 1}},
                      "timestamp": "2026-10-08T20:00:00+00:00",
                      "session_id": "s"})
        + "\n", encoding="utf-8")
    stats = PlanFunnelStats()
    aggregate_session(d, stats)
    assert stats.errors == 5
    assert stats.transformed == 1
    assert stats.discharge_rate == 1.0


def test_the_stage_order_is_the_drafts_nine():
    assert FUNNEL_STAGES == (
        "commits_examined", "obligations_extracted", "satisfied",
        "transported", "transformed", "jointly_planned",
        "residual", "model_planned", "resolver")


def test_rr16_63_the_no_commit_key_is_content_not_address():
    """RR16-63: a commit-less payload keyed on id(payload) & 0xffff
    — CPython recycles a json.loads dict's memory address across
    loop iterations, so DISTINCT events aliased into one key and
    the funnel dropped them (probe pre-fix: 20 distinct skip
    events, 2 tallied — model_calls_avoided severely
    underreported). The key is the payload CONTENT now (the
    blueprint's len(seen) suffix rejected: it would make IDENTICAL
    journal copies count twice, defeating the dedup this function
    exists for)."""
    from capybase.plan_funnel import _first_tally

    seen = set()
    counted = sum(1 for i in range(20)
                  if _first_tally(seen, {"reason": f"skip-{i}",
                                         "n": i}))
    assert counted == 20                     # pre-fix: 2

    # identical content (the journal-copies class) still dedups
    seen2 = set()
    copies = sum(1 for _ in range(5)
                 if _first_tally(seen2, {"reason": "same", "n": 1}))
    assert copies == 1

    # commit-keyed dedup unchanged: one tally per commit
    seen3 = set()
    assert _first_tally(seen3, {"commit": "abc", "x": 1})
    assert not _first_tally(seen3, {"commit": "abc", "x": 2})


def test_rr18_46_construction_decline_obligations_are_residual(tmp_path):
    """RR18-46 (fails pre-fix): the construction-level decline
    branch counted examined + extracted but never residual — so a
    commit whose planning completely failed (25 obligations, all
    unclassified, all to the resolver) reported residual_reduction
    1.0 (a PERFECT reduction) while discharge_rate read 0.0 — the
    two headline metrics contradicting each other, the telemetry
    claiming 100% problem elimination for a 100% fall-through
    (probe pre-fix verbatim: discharge 0.0, residual_reduction
    1.0)."""
    d = tmp_path / "session"
    _write_journal(d / "journal.jsonl", [
        ("replay_plan_rescue_declined", {
            "commit": "c9", "reason": "plan_construction_declined",
            "obligations": 25})])
    stats = PlanFunnelStats()
    aggregate_session(d, stats)
    assert stats.residual == 25
    assert stats.residual_reduction == 0.0   # nothing was reduced
    assert stats.discharge_rate == 0.0       # nothing was discharged




def test_rr24_61_unsupported_states_tally_as_residual(tmp_path):
    """RR24-61 (fails pre-fix; the report's API was stale — the
    live funnel folds journal state dicts, the same disease at the
    live site): UNSUPPORTED obligations counted toward the
    extracted total but toward NO bucket, so an all-unsupported
    commit read residual 0 and residual_reduction 1.0 — a PERFECT
    reduction for a commit whose planning was abandoned (the
    operation kinds have no mechanism). UNSUPPORTED is terminal
    still-needs-work: it tallies as residual."""
    d = tmp_path / "session"
    _write_journal(d / "journal.jsonl", [
        ("step_started", {"step": 1}),
        ("replay_plan_rescued", {
            "commit": "c1", "plan_id": "replay-u",
            "states": {"unsupported": 5},
            "paths": ["f.py"]}),
        ("step_continued", {}),
    ])
    stats = aggregate_roots([tmp_path])
    assert stats.obligations_extracted == 5
    assert stats.residual == 5
    red = stats.residual_reduction
    assert red is not None and red < 0.05, red
