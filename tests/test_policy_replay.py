"""M10-17 (S29-355's registration): the OFFLINE POLICY REPLAY —
v0/v1 decisions replayed from historical routing-state events
with zero git/models/compilers/tests; agreement/disagreement
with each policy's choice, the alternative's KNOWN outcome
(actual or shadow), the estimated cost difference; fixture
sessions -> EXACT disagreement counts; byte-identical rerun.
"""

from __future__ import annotations

import json
import socket
import subprocess
import sys
from pathlib import Path

import pytest

from capybase.mechanism_attempt import attempt_fingerprint
from capybase.policy_replay import (
    KNOWN_ACTUAL,
    KNOWN_SHADOW,
    replay_policy,
    render_report,
)


def _session(path: Path, sid: str, events: list[dict],
             extra_lines=()):
    """A retained-session journal: the envelope plus the
    caller's events (each {event_type, payload, step?})."""
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [json.dumps({
        "seq": 1, "session_id": sid,
        "timestamp": "2026-10-10T00:00:00+00:00",
        "event_type": "session_started", "payload": {}})]
    seq = 1
    for ev in events:
        seq += 1
        row = {"seq": seq, "session_id": sid,
               "timestamp": "2026-10-10T00:00:00+00:00",
               "event_type": ev["event_type"],
               "payload": ev["payload"]}
        if "step" in ev:
            row["step_index"] = ev["step"]
        lines.append(json.dumps(row))
    seq += 1
    lines.append(json.dumps({
        "seq": seq, "session_id": sid,
        "timestamp": "2026-10-10T00:00:59+00:00",
        "event_type": "session_completed",
        "payload": {"head_after": "abc"}}))
    lines.extend(extra_lines)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _v1_row(state_key, running, eligible, recorded, agree):
    return {"event_type": "routing_v1_shadow", "payload": {
        "running_choice": running, "v1_choice": recorded,
        "agree": agree, "v1_reason": "solve_rate=0.500 n=50",
        "eligible": eligible, "state_key": state_key}}


def _v0_row(state_key, legacy, v0, agree):
    return {"event_type": "routing_shadow", "payload": {
        "legacy_choice": legacy, "v0_choice": v0,
        "agree": agree, "disagree": not agree,
        "v0_reason": "why", "state_key": state_key}}


def _attempt_row(mech, state_key, outcome, wall=5):
    return {"event_type": "mechanism_attempt", "payload": {
        "mechanism": mech,
        "fingerprint": attempt_fingerprint(state_key, mech),
        "outcome": outcome, "residuals_before": 2,
        "residuals_after": 0, "obligations_before": 0,
        "obligations_after": 0, "wall_ms": wall,
        "model_calls": 0, "validation_calls": 1}}


def _cf_row(state_key, alts):
    return {"event_type": "counterfactual_shadow", "payload": {
        "via": "docs_union",
        "alternatives": [{"mechanism": m, "proposal_outcome": o}
                         for m, o in alts],
        "not_shadowed": [],
        "selection": {"policy": "uncertainty_v1", "ranked": []},
        "state_key": state_key}}


def _snap(entries: dict, glob=None):
    return {"mechanisms": entries,
            "global": glob if glob is not None else {
                "n": 0, "solve_rate": 0.5, "p90_wall_ms": 0}}


def _mech(rate, n, med, p90=None):
    return {"n": n, "solve_rate": rate, "median_wall_ms": med,
            "p90_wall_ms": p90 if p90 is not None else med}


def _base_snap():
    return _snap({
        "docs_union": _mech(0.5, 50, 20),
        "list_union": _mech(0.9, 50, 10),
    })


def _disagree_fixture(tmp_path):
    """One session, two v1 selection points: the replay's
    choice (list_union, the stronger snapshot entry) differs
    from what ran both times."""
    _session(
        tmp_path / "s1" / "journal.jsonl", "sess-1", [
            _v1_row("st-a", "docs_union",
                    ["docs_union", "list_union"],
                    "docs_union", True),
            _v1_row("st-b", "llm",
                    ["docs_union", "list_union"],
                    "list_union", False),
        ])
    return _base_snap()


def test_exact_disagreement_counts(tmp_path):
    # THE REGISTRATION'S FIRST TEST: fixture sessions ->
    # exact expected disagreement counts
    snap = _disagree_fixture(tmp_path)
    rep = replay_policy([tmp_path], snapshot=snap)
    v1 = rep["v1"]
    assert v1["selection_points"] == 2
    assert v1["replay_agree"] == 0
    assert v1["replay_disagree"] == 2
    assert v1["no_choice"] == 0
    assert v1["recorded_agree"] == 1
    # the determinism audit: the replay re-derived the
    # recorded choice exactly once (the second event's)
    assert v1["matches_recorded"] == 1
    assert [d["replay_v1_choice"]
            for d in rep["disagreements"]] == \
        ["list_union", "list_union"]
    assert v1["snapshot_source"] == "provided"
    assert "trained_snapshot" not in rep


def test_outcome_known_actual(tmp_path):
    # the alternative REALLY RAN against this very state —
    # its fingerprint is recomputable from the event's
    # state_key + the alternative (zero repository access)
    _session(
        tmp_path / "s2" / "journal.jsonl", "sess-2", [
            _v1_row("st-a", "docs_union",
                    ["docs_union", "list_union"],
                    "docs_union", True),
            _attempt_row("list_union", "st-a", "solved", 7),
        ])
    rep = replay_policy([tmp_path], snapshot=_base_snap())
    assert len(rep["disagreements"]) == 1
    d = rep["disagreements"][0]
    assert d["outcome_known"] == KNOWN_ACTUAL
    assert d["actual_outcome"] == "solved"
    assert d["shadow_outcome"] is None
    assert rep["outcome_known"] == {"actual": 1, "shadow": 0,
                                    "unknown": 0}


def test_outcome_known_shadow_and_last_wins(tmp_path):
    # no actual attempt — but M10-13's counterfactual row for
    # the SAME state knows the proposal outcome; a LATER cf
    # event supersedes an earlier one (the S29-368b doctrine)
    _session(
        tmp_path / "s3" / "journal.jsonl", "sess-3", [
            _v1_row("st-b", "llm",
                    ["docs_union", "list_union"],
                    "list_union", False),
            _cf_row("st-b", [("list_union",
                              "would_have_solved")]),
            _cf_row("st-b", [("list_union", "differs")]),
        ])
    rep = replay_policy([tmp_path], snapshot=_base_snap())
    d = rep["disagreements"][0]
    assert d["outcome_known"] == KNOWN_SHADOW
    assert d["shadow_outcome"] == "differs"
    assert d["actual_outcome"] is None


def test_outcome_unknown_named_not_guessed(tmp_path):
    snap = _disagree_fixture(tmp_path)
    rep = replay_policy([tmp_path], snapshot=snap)
    for d in rep["disagreements"]:
        assert d["outcome_known"] is None
        assert d["actual_outcome"] is None
        assert d["shadow_outcome"] is None
    assert rep["outcome_known"]["unknown"] == 2


def test_cost_delta_known_and_unknown(tmp_path):
    # medians 10 vs 20 -> the alternative is 10ms CHEAPER;
    # 'llm' is unmeasured in the snapshot -> None (never a
    # guess, never the global fallback)
    snap = _disagree_fixture(tmp_path)
    rep = replay_policy([tmp_path], snapshot=snap)
    deltas = {d["running_choice"]:
              d["cost_delta_median_ms"]
              for d in rep["disagreements"]}
    assert deltas == {"docs_union": -10, "llm": None}


def test_cost_weight_flip(tmp_path):
    # THE HEADLINE: the same history, two cost preferences —
    # at weight 0 the replay prefers the STRONG-EXPENSIVE
    # mechanism; the cost tweak pulls it to the cheap
    # near-equivalent, and the disagreement set moves with
    # it, in seconds
    _session(
        tmp_path / "s" / "journal.jsonl", "sess", [
            _v1_row("st-1", "list_union",
                    ["docs_union", "list_union"],
                    "list_union", True),
        ])
    snap = _snap({
        "docs_union": _mech(0.9, 50, 3000),
        "list_union": _mech(0.8, 50, 100),
    })
    strong = replay_policy([tmp_path], snapshot=snap,
                           cost_weight=0.0)
    assert strong["v1"]["replay_disagree"] == 1
    d = strong["disagreements"][0]
    assert d["replay_v1_choice"] == "docs_union"
    assert d["running_choice"] == "list_union"
    assert d["cost_delta_median_ms"] == 2900
    cheap = replay_policy([tmp_path], snapshot=snap,
                          cost_weight=1.0)
    assert cheap["v1"]["replay_agree"] == 1
    assert cheap["v1"]["replay_disagree"] == 0
    # the two knobs ride the report (the tweak is auditable)
    assert strong["v1"]["cost_weight"] == 0.0
    assert cheap["v1"]["cost_weight"] == 1.0


def test_v0_pairs_counted_exactly(tmp_path):
    # v0's fold: the recorded routing_shadow decisions —
    # agree/disagree counts and the (legacy, v0) pairs
    _session(
        tmp_path / "s" / "journal.jsonl", "sess", [
            _v0_row("st-1", "docs_union", "docs_union", True),
            _v0_row("st-2", "source_portfolio", "docs_union",
                    False),
            _v0_row("st-3", "llm", "source_portfolio", False),
            _v0_row("st-4", "llm", "source_portfolio", False),
        ])
    rep = replay_policy([tmp_path],
                        snapshot=_snap({}))
    assert rep["v0"] == {
        "selection_points": 4, "agree": 1, "disagree": 3,
        "pairs": [
            {"legacy_choice": "docs_union",
             "v0_choice": "docs_union", "count": 1},
            {"legacy_choice": "llm",
             "v0_choice": "source_portfolio", "count": 2},
            {"legacy_choice": "source_portfolio",
             "v0_choice": "docs_union", "count": 1},
        ]}


def test_v0_choice_joins_the_disagreement_row(tmp_path):
    _session(
        tmp_path / "s" / "journal.jsonl", "sess", [
            _v0_row("st-a", "docs_union", "source_portfolio",
                    False),
            _v1_row("st-a", "docs_union",
                    ["docs_union", "list_union"],
                    "docs_union", True),
        ])
    snap = _snap({"docs_union": _mech(0.1, 50, 5),
                  "list_union": _mech(0.9, 50, 5)})
    rep = replay_policy([tmp_path], snapshot=snap)
    d = rep["disagreements"][0]
    assert d["v0_choice"] == "source_portfolio"


def test_byte_identical_rerun_and_ingest_twice(tmp_path):
    # THE REGISTRATION'S THIRD TEST: the same snapshot/session
    # set -> a byte-identical report; the journal-copies law —
    # ingest the same sessions twice, get the same report
    snap = _disagree_fixture(tmp_path)
    copy = tmp_path / "copy-of-s1"
    copy.mkdir()
    (copy / "journal.jsonl").write_text(
        (tmp_path / "s1" / "journal.jsonl").read_text(),
        encoding="utf-8")
    once = render_report(
        replay_policy([tmp_path], snapshot=snap))
    again = render_report(
        replay_policy([tmp_path], snapshot=snap))
    assert once == again
    thrice = render_report(replay_policy(
        [tmp_path, tmp_path, copy], snapshot=snap))
    assert thrice == once


def test_zero_subprocess_and_no_engine_load(tmp_path):
    # THE REGISTRATION'S SECOND TEST: zero external
    # subprocess/model calls — the fold runs under a poisoned
    # subprocess AND socket surface (a model call is a network
    # call), and importing the module pulls in no
    # orchestrator/engine machinery at all
    snap = _disagree_fixture(tmp_path)

    def _boom(*a, **k):
        raise AssertionError(
            "the replay made an external call")

    saved = {name: getattr(subprocess, name) for name in
             ("run", "Popen", "check_call", "check_output")}
    saved_socket = socket.socket
    for name in saved:
        setattr(subprocess, name, _boom)
    socket.socket = _boom
    try:
        rep = replay_policy([tmp_path], snapshot=snap)
        assert rep["v1"]["selection_points"] == 2
    finally:
        for name, fn in saved.items():
            setattr(subprocess, name, fn)
        socket.socket = saved_socket
    probe = subprocess.run(
        [sys.executable, "-c",
         "import capybase.policy_replay, sys; "
         "assert 'capybase.orchestrator' not in sys.modules"],
        capture_output=True, text=True)
    assert probe.returncode == 0, probe.stderr


def test_nonfinite_cost_weight_refused(tmp_path):
    # THE REVIEW'S P1/P1b (probed live): NaN made every score
    # NaN — the sort degraded and the report SILENTLY claimed
    # agreement; inf degenerated the ranking to cost-only and
    # both serialize as bare JSON tokens. Both refused at
    # construction now; the CLI refuses cleanly (rc 2, the
    # house error line — never a traceback)
    snap = _disagree_fixture(tmp_path)
    for bad in (float("nan"), float("inf"), float("-inf"),
                -0.5, True):
        with pytest.raises(ValueError):
            replay_policy([tmp_path], snapshot=snap,
                          cost_weight=bad)


def test_provided_snapshot_nonfinite_refused(tmp_path):
    # THE REVIEW'S P2/P3 (probed live): a NaN entry did NOT
    # crash rank — it LIED (the poisoned snapshot silently
    # flipped the replay's answer from disagreement to
    # agreement). Every numeric field the fold or rank reads
    # must be a real FINITE number; rank's two direct reads
    # are required outright
    _session(
        tmp_path / "s" / "journal.jsonl", "sess", [
            _v1_row("st-1", "docs_union",
                    ["docs_union", "list_union"],
                    "docs_union", True),
        ])
    base = {"mechanisms": {
        "docs_union": _mech(0.5, 50, 20),
        "list_union": _mech(0.9, 50, 10),
    }, "global": {"n": 100, "solve_rate": 0.5,
                  "p90_wall_ms": 10}}
    # the truthful snapshot: list_union (0.9) -> disagreement
    rep = replay_policy([tmp_path],
                        snapshot=json.loads(json.dumps(base)))
    assert rep["v1"]["replay_disagree"] == 1
    # every poisoned shape refuses (never silently agrees)
    for field, value in (
            ("median_wall_ms", float("nan")),
            ("median_wall_ms", float("inf")),
            ("solve_rate", float("nan")),
            ("p90_wall_ms", float("nan")),
    ):
        bad = json.loads(json.dumps(base))
        bad["mechanisms"]["list_union"][field] = value
        with pytest.raises(ValueError, match="finite"):
            replay_policy([tmp_path], snapshot=bad)
    bad_glob = json.loads(json.dumps(base))
    bad_glob["global"]["p90_wall_ms"] = float("nan")
    with pytest.raises(ValueError, match="global"):
        replay_policy([tmp_path], snapshot=bad_glob)
    missing = json.loads(json.dumps(base))
    del missing["mechanisms"]["docs_union"]["solve_rate"]
    with pytest.raises(ValueError, match="solve_rate"):
        replay_policy([tmp_path], snapshot=missing)


def test_journal_nan_wall_degrades_to_unknown(tmp_path):
    # THE REVIEW'S P4 (probed live): a tampered journal wall
    # (json accepts NaN literals) rode the float walls into
    # the trained snapshot's medians and the "canonical"
    # render carried a bare NaN token — invalid strict JSON.
    # Now: the delta is None (unknown, never a guess), the
    # render is strict-clean, the count is NAMED in the
    # report, and a cost preference over poisoned costs
    # REFUSES
    _session(
        tmp_path / "s2" / "journal.jsonl", "sess-2", [
            {"event_type": "mechanism_attempt", "payload": {
                "mechanism": "docs_union",
                "fingerprint": "fp-x",
                "outcome": "declined", "residuals_before": 2,
                "residuals_after": 2,
                "obligations_before": 0,
                "obligations_after": 0,
                "wall_ms": float("nan"),
                "model_calls": 0, "validation_calls": 1}},
            _v1_row("st-c", "docs_union",
                    ["docs_union", "list_union"],
                    "docs_union", True),
        ])
    _session(
        tmp_path / "s3" / "journal.jsonl", "sess-3", [
            {"event_type": "mechanism_attempt", "payload": {
                "mechanism": "list_union",
                "fingerprint": "fp-y",
                "outcome": "solved", "residuals_before": 2,
                "residuals_after": 0,
                "obligations_before": 0,
                "obligations_after": 0, "wall_ms": 7,
                "model_calls": 0, "validation_calls": 1}},
        ])
    rep = replay_policy([tmp_path])  # trained, weight 0
    # MOVED-LAW PIN (RR34-37, the residual closed at the source):
    # learn() DROPS the poisoned row before the fold — the snapshot
    # is born CLEAN (docs_union, whose only row carried the NaN
    # wall, has no entry: rank falls to its honest backoff, never a
    # poisoned median, never a fake-zero p90), the count is the
    # PRODUCER'S audit number, and the render is strict-clean. The
    # old pin asserted the replay-side mitigation (delta degraded to
    # None + the cost-weight refusal) — superseded by the producer's
    # fix, exactly as the recorded residual intended.
    ts = rep["trained_snapshot"]
    # RR47-42: exact count — the fixture holds exactly ONE poisoned
    # row; >= 1 admitted an over-counting counter
    assert ts["nonfinite_costs"] == 1
    # the born-clean artifact: train_snapshot directly (the report
    # nests the audit only) — docs_union (its only row carried the
    # NaN wall) has no entry; the healthy mechanism's p90 is honest
    from capybase.policy_v1 import train_snapshot as _ts
    snap, _audit = _ts([tmp_path])
    assert "docs_union" not in snap["mechanisms"]
    assert snap["mechanisms"]["list_union"]["p90_wall_ms"] == 7
    assert _audit["trained_nonfinite_costs"] == 1  # RR47-42
    rendered = render_report(rep)
    assert "NaN" not in rendered and "Infinity" not in rendered
    json.loads(rendered, parse_constant=lambda s: (_ for _ in
                                                   ()).throw(
        ValueError(s)))  # strict-parse clean


def test_render_is_the_verifier(tmp_path):
    # the house law's other half: construction validates, the
    # render JUDGES — a NaN that ever slipped past would
    # refuse here rather than serialize as a bare token
    with pytest.raises(ValueError):
        render_report({"v1": {"cost_weight": float("nan")}})
    with pytest.raises(ValueError):
        render_report({"x": float("inf")})


def test_seqless_events_named_not_collapsed(tmp_path):
    # THE REVIEW'S P5 (probed live): a seq-less event keyed
    # (sid, None) and every later event of that session
    # SILENTLY VANISHED (2 written, 1 counted, 0 named). A row
    # that cannot be keyed cannot be lawfully deduped: name it
    # unreadable, skip it
    (tmp_path / "noseq").mkdir()
    lines = [json.dumps({
        "session_id": "sn",
        "event_type": "routing_v1_shadow",
        "payload": {"running_choice": f"m{i}",
                    "v1_choice": f"m{i}", "agree": True,
                    "eligible": [f"m{i}"],
                    "state_key": f"k{i}"}})
        for i in (1, 2)]
    (tmp_path / "noseq" / "journal.jsonl").write_text(
        "\n".join(lines) + "\n", encoding="utf-8")
    rep = replay_policy([tmp_path / "noseq"],
                        snapshot=_snap({}))
    assert rep["v1"]["selection_points"] == 0
    assert rep["unreadable"] == 2  # named, both


def test_id_less_journals_are_one_session_each(tmp_path):
    """A journal with no session id is one session by its directory,
    as the cost fold counts it. Keyed on the empty id, the second of
    two such journals was the first: its events deduped away against
    the first's sequence numbers and the replay counted one session."""
    event = _v1_row("st-a", "list_union", ["docs_union", "list_union"],
                    "list_union", True)
    for name in ("session_01", "session_02"):
        _session(tmp_path / name / "journal.jsonl", "", [event])
    rep = replay_policy([tmp_path], snapshot=_base_snap())
    assert rep["sessions"] == 2
    assert rep["v1"]["selection_points"] == 2


def test_cli_error_convention(tmp_path, capsys):
    # THE REVIEW'S P6: a missing --snapshot file (and a
    # non-finite weight) escape as raw tracebacks — now the
    # house line `capybase: error:` + rc 2
    from capybase.cli import main

    _disagree_fixture(tmp_path)
    rc = main(["policy-replay", str(tmp_path), "--snapshot",
               str(tmp_path / "missing.json")])
    assert rc == 2
    assert "capybase: error:" in capsys.readouterr().err
    rc2 = main(["policy-replay", str(tmp_path),
                "--cost-weight", "nan"])
    assert rc2 == 2
    assert "capybase: error:" in capsys.readouterr().err


def test_trained_snapshot_default_deterministic(tmp_path):
    # no provided snapshot -> v1 trained from the SAME roots
    # (the current policy over history — evaluation data, the
    # hindsight note lives in the module) -> deterministic
    _session(
        tmp_path / "s" / "journal.jsonl", "sess-1", [
            _attempt_row("docs_union", "st-x", "declined", 30),
            _attempt_row("list_union", "st-x", "solved", 5),
            _v1_row("st-y", "docs_union",
                    ["docs_union", "list_union"],
                    "docs_union", True),
        ])
    a = replay_policy([tmp_path])
    b = replay_policy([tmp_path])
    assert a["v1"]["snapshot_source"] == "trained"
    assert render_report(a) == render_report(b)
    assert a["trained_snapshot"]["rows"] == 2
    assert a["trained_snapshot"]["sessions"] == 1
    # trained on attempts with one solve: list_union ranks
    # first — the replay disagrees with the docs_union run
    assert a["v1"]["replay_disagree"] == 1
    assert a["disagreements"][0]["replay_v1_choice"] == \
        "list_union"


def test_garbled_lines_counted_and_named(tmp_path):
    snap = _disagree_fixture(tmp_path)
    _session(
        tmp_path / "s9" / "journal.jsonl", "sess-9", [],
        extra_lines=["{not json", "[1, 2, 3]"])
    rep = replay_policy([tmp_path], snapshot=snap)
    assert rep["unreadable"] == 2
    assert rep["v1"]["selection_points"] == 2  # unaffected


def test_empty_history_is_all_zeros(tmp_path):
    rep = replay_policy([tmp_path], snapshot=_snap({}))
    assert rep["v0"]["selection_points"] == 0
    assert rep["v1"]["selection_points"] == 0
    assert rep["disagreements"] == []
    assert rep["sessions"] == 0
    assert render_report(rep)


def test_strict_caller_arguments(tmp_path):
    _disagree_fixture(tmp_path)
    with pytest.raises(ValueError):
        replay_policy([tmp_path], snapshot=["not", "a",
                                            "dict"])
    with pytest.raises(ValueError):
        replay_policy([tmp_path], snapshot={"global": {}})
    with pytest.raises(ValueError):
        replay_policy([tmp_path],
                      snapshot=_snap({"docs_union": 7}))
    with pytest.raises(ValueError):
        replay_policy([tmp_path], cost_weight=-0.1)
    with pytest.raises(ValueError):
        replay_policy([tmp_path], cost_weight=True)


def test_the_cli_dispatch(tmp_path, capsys):
    from capybase.cli import main

    _disagree_fixture(tmp_path)
    snap_path = tmp_path / "snap.json"
    snap_path.write_text(json.dumps(_snap({
        "docs_union": _mech(0.5, 50, 20),
        "list_union": _mech(0.9, 50, 10),
    })), encoding="utf-8")
    rc = main(["policy-replay", str(tmp_path),
               "--snapshot", str(snap_path),
               "--cost-weight", "0.25"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "POLICY REPLAY:" in out
    assert "v1 2/2 selection points disagree" in out
    assert "snapshot provided" in out
    assert "cost_weight 0.25" in out
    # the trained default through the CLI too
    rc2 = main(["policy-replay", str(tmp_path)])
    assert rc2 == 0
    assert "snapshot trained" in capsys.readouterr().out


def test_rr20_55_disagreement_rows_carry_their_v0_choice(tmp_path):
    """RR20-55 (fails pre-fix: v0_by_join was keyed by the v0 event's
    legacy_choice and looked up by the v1 event's running_choice —
    any row where the names differ read v0_choice=None, exactly the
    DISAGREEMENT rows this table exists to explain): the join is
    (session, state_key) — both fields name the same fact (what the
    seam ran)."""
    # the disagreement fixture's own shape (running docs_union, the
    # replay picks list_union) PLUS a v0 shadow for the same state
    # whose legacy_choice NAME differs from the v1 row's
    # running_choice — the exact join-bug shape.
    _session(
        tmp_path / "s1" / "journal.jsonl", "sess-1", [
            _v0_row("st-b", "legacy_docs_union", "docs_union", False),
            _v1_row("st-b", "docs_union",
                    ["docs_union", "list_union"], "list_union", False),
        ])
    rep = replay_policy([tmp_path / "s1"], snapshot=_base_snap())
    dis = rep.get("disagreements", [])
    assert dis, "fixture must produce a disagreement row"
    for d in dis:
        assert d["v0_choice"] == "docs_union", d   # pre-fix: None


def test_rr24_78_bucket_uses_the_filename_and_replay_ranks_in_context(tmp_path):
    """RR24-78 (fails pre-fix on both legs): (1) _context_bucket
    rsplit the WHOLE path — a dot in a DIRECTORY name made
    '.github/workflows/Makefile' bucket as
    'github/workflows/Makefile' (per-path fragmentation of
    extensionless files); (2) the replay called rank WITHOUT the
    context while the online shadow ranked WITH it — replaying the
    exact same snapshot at the same cost diverged from the
    recorded v1_choice on every context-differentiated snapshot,
    inflating flips with phantom switches; and the snapshot
    validation stopped at the mechanism level, letting a NaN
    context rate lie inside rank."""
    import json
    from capybase.policy_v1 import _context_bucket, rank
    from capybase.policy_replay import V1_EVENT, replay_policy

    # leg 1: the bucket reads the FILENAME's extension only
    assert _context_bucket({"path": ".github/workflows/Makefile"}) == "none"
    assert _context_bucket({"path": "v1.2/Dockerfile"}) == "none"
    assert _context_bucket({"path": "src/app.py"}) == "py"

    # leg 2: replay reproduces the recorded context-tier choice
    snapshot = {
        "schema": "capybase.policy_v1.v1",
        "mechanisms": {
            "m_global": {"observations": 10, "solve_rate": 0.8,
                         "p90_wall_ms": 100.0,
                         "contexts": {"py": {"observations": 10,
                                             "solve_rate": 0.2}}},
            "m_py": {"observations": 10, "solve_rate": 0.6,
                     "p90_wall_ms": 100.0,
                     "contexts": {"py": {"observations": 10,
                                         "solve_rate": 0.95}}},
        },
        "global": {"observations": 20, "solve_rate": 0.5,
                   "p90_wall_ms": 100.0},
    }
    online = rank(["m_global", "m_py"], snapshot, context="py")[0]
    assert online == "m_py"          # the context tier flips the order
    j = tmp_path / "journal.jsonl"
    j.write_text(json.dumps({
        "event_type": V1_EVENT, "session_id": "s", "seq": 1,
        "path": "src/app.py",
        "payload": {"state_key": "k", "running_choice": "m_global",
                    "v1_choice": online, "agree": False,
                    "eligible": ["m_global", "m_py"]}}) + "\n")
    rep = replay_policy([tmp_path], snapshot=snapshot)
    # the replay's choice MATCHES the recorded v1 choice (pre-fix,
    # the context-blind rank picked m_global — matches_recorded 0)
    assert rep["v1"]["matches_recorded"] == 1
    assert rep["v1"]["replay_disagree"] == 1      # vs the RUNNING v0
