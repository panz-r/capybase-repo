"""Pins for the journal-fold round (batch r67-jf). Every journal
below is SYNTHETIC, of the events' shape — no real project's
text, no repository execution."""
from __future__ import annotations

import json
from pathlib import Path


def _journal(dir_: Path, lines: list) -> Path:
    dir_.mkdir(parents=True, exist_ok=True)
    j = dir_ / "journal.jsonl"
    j.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return j


def test_an_idless_journal_joins_its_labels(tmp_path):
    """The labels fold must key an id-less event the way the two
    folds beside it do (the journal's directory name stands in).
    Keyed raw, the label row's identity is None where the routing
    row's is the directory name, the merged join carries no
    contribution, and the attempt's wall lands in the waste
    report's unknown bucket."""
    from capybase.contribution_labels import fold_contributions
    from capybase.harvest_metrics import fold_harvest_report
    from capybase.policy_v1 import merge_labeled
    from capybase.routing_dataset import fold_routing_dataset

    _journal(tmp_path / "sess", [
        json.dumps({"seq": 1,
                    "event_type": "session_started",
                    "payload": {}}),
        json.dumps({"seq": 2,
                    "event_type": "mechanism_attempt",
                    "unit_id": "u1", "path": "f.py",
                    "payload": {"mechanism": "synth_arm",
                                "outcome": "solved",
                                "wall_ms": 5}}),
        json.dumps({"seq": 3,
                    "event_type": "candidate_accepted",
                    "unit_id": "u1",
                    "payload": {"via": "synth_arm"}}),
        json.dumps({"seq": 4,
                    "event_type": "session_completed",
                    "payload": {"head_after": "abc"}}),
    ])
    ds = fold_routing_dataset([tmp_path])
    labels = fold_contributions([tmp_path])
    assert ds["rows"] and labels["rows"], \
        "the id-less attempt must be a row and carry a label"
    assert labels["rows"][0]["session_id"] \
        == ds["rows"][0]["session_id"], \
        "the two halves of the join must carry one identity"
    merged = merge_labeled(ds["rows"], labels["rows"])
    assert merged[0]["contribution"] == "unique_contribution"

    report = fold_harvest_report([tmp_path])
    assert report["waste"]["unknown_cost_wall_ms"] == 0


def test_a_session_under_two_spellings_is_one_journal(tmp_path):
    """The journal scans' dedup key must be the RESOLVED session
    directory (the cost fold's law), not the raw spelling: a
    session reached through a symlink alias is ONE journal, and
    a garbled line in it counts ONCE — keyed raw, every fold
    beside the cost one read the journal twice and counted each
    unreadable line per spelling."""
    import os

    from capybase.contribution_labels import fold_contributions
    from capybase.harvest_metrics import _scan_events as _harvest
    from capybase.policy_replay import _scan_events as _replay
    from capybase.routing_dataset import fold_routing_dataset

    root = tmp_path / "ret"
    _journal(root / "s-a", [
        json.dumps({"seq": 1, "session_id": "sx",
                    "event_type": "session_started",
                    "payload": {}}),
        "{ torn",
    ])
    link = tmp_path / "alias"
    os.symlink(root, link)

    assert fold_routing_dataset([root, link])["unreadable"] == 1
    assert _replay([root, link])[1] == 1
    assert _harvest([root, link])[1] == 1
    assert fold_contributions([root, link])["unreadable"] == 1


def test_the_harvest_anon_counter_is_one_per_scan(tmp_path):
    """The harvest scan's unkeyable-row counter must be bound once
    for the whole scan, as the routing fold binds its own. Reset
    per journal, two same-named session directories under
    different roots — each holding an event with no session_id,
    no seq and no step_index — took the same fallback identity
    and the same first anon key, and the journal-copies dedup
    ate the second journal's event: the very loss the directory
    fallback exists to prevent."""
    from capybase.harvest_metrics import _scan_events

    line = json.dumps({"event_type": "mechanism_attempt",
                       "payload": {"mechanism": "synth_arm",
                                   "outcome": "declined"}})
    _journal(tmp_path / "r1" / "dup", [line])
    _journal(tmp_path / "r2" / "dup", [line])

    events, unreadable = _scan_events(
        [tmp_path / "r1", tmp_path / "r2"])
    assert unreadable == 0
    assert len(events) == 2, \
        "the second journal's unkeyable event must not read " \
        "as a copy of the first's"


def test_the_cost_fold_reads_a_journal_file_root(tmp_path):
    """A journal FILE is the scan roots' accepted shape — every
    sibling scan carries the arm. The cost fold lacked it: the
    file failed the directory prologue and globbing under a file
    finds nothing, so a journal passed to the costs fold answered
    a clean zero — no sessions, no wall, unreadable 0 — a check
    that did not run recorded as a clean result."""
    from capybase.cost_ledger import fold_costs

    j = _journal(tmp_path / "sess", [
        json.dumps({"seq": 1, "session_id": "sc",
                    "event_type": "cost_recorded",
                    "payload": {"mechanism": "synth_arm",
                                "wall_ms": 12}}),
    ])
    out = fold_costs([j])
    assert out["overall"]["sessions"] == 1
    assert out["overall"]["wall_ms"] == 12
    assert out["unreadable"] == 0


def test_two_same_named_idless_journals_are_two_sessions(tmp_path):
    """The id-less journal's fallback identity is the resolved directory
    in the cost and policy folds — one journal is one session. The
    routing, harvest and labels folds keyed the directory's BASENAME:
    two same-named session directories under different roots shared
    (sid, seq), the routing fold's journal-copies dedup ate the second
    session's rows while the labels fold kept both, and the merged join
    paired one session's rows with the other's labels."""
    from capybase.contribution_labels import fold_contributions
    from capybase.harvest_metrics import _scan_events
    from capybase.routing_dataset import fold_routing_dataset

    def session(root, mech):
        _journal(root / "sess1", [
            json.dumps({"seq": 1, "event_type": "mechanism_attempt",
                        "unit_id": "u1", "path": "f.py",
                        "payload": {"mechanism": mech, "outcome": "solved",
                                    "wall_ms": 5}}),
            json.dumps({"seq": 2, "event_type": "candidate_accepted",
                        "unit_id": "u1", "payload": {"via": mech}}),
        ])

    session(tmp_path / "a", "alpha")
    session(tmp_path / "b", "beta")
    roots = [tmp_path / "a", tmp_path / "b"]
    ds = fold_routing_dataset(roots)
    assert sorted(r["mechanism"] for r in ds["rows"]) == ["alpha", "beta"], ds["rows"]
    assert {r["session_id"] for r in ds["rows"]} == {
        str((tmp_path / "a" / "sess1").resolve()),
        str((tmp_path / "b" / "sess1").resolve())}
    labels = fold_contributions(roots)
    assert {r["session_id"] for r in labels["rows"]} == {
        r["session_id"] for r in ds["rows"]}
    events, unreadable = _scan_events(roots)
    assert unreadable == 0 and len({e["session_id"] for e in events}) == 2
