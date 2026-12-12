"""A journal FILE as the scan root. The harvest-report scan's own law
is that roots are journal files or directories; the three folds beside
it spelled only the directory prologue, so the same file argument
answered each fold empty with no signal — a report whose waste block
is silently empty beside populated resolution-universe blocks. The
journals here are synthetic, of the events' shape."""
from __future__ import annotations

import json


def _journal(dir_) -> object:
    dir_.mkdir(parents=True)
    (dir_ / "journal.jsonl").write_text(
        json.dumps({"session_id": "s-file-root", "seq": 1,
                    "event_type": "session_started",
                    "payload": {"repo": "synthetic"}}) + "\n"
        + json.dumps({"session_id": "s-file-root", "seq": 2,
                      "event_type": "mechanism_attempt",
                      "payload": {"mechanism": "synthetic_arm",
                                  "outcome": "declined"}}) + "\n",
        encoding="utf-8")
    return dir_ / "journal.jsonl"


def test_the_routing_fold_reads_a_journal_file_root(tmp_path):
    from capybase.routing_dataset import fold_routing_dataset
    out = fold_routing_dataset([_journal(tmp_path / "sess")])
    assert out["rows"], "the file root's attempt must be a row"
    assert out["sessions"] == 1


def test_the_contribution_fold_reads_a_journal_file_root(tmp_path):
    from capybase.contribution_labels import fold_contributions
    out = fold_contributions([_journal(tmp_path / "sess")])
    assert out["rows"], "the file root's attempt must be labeled"


def test_the_plan_funnel_reads_a_journal_file_root(tmp_path):
    from capybase.plan_funnel import aggregate_roots
    stats = aggregate_roots([_journal(tmp_path / "sess")])
    assert stats.sessions_scanned == 1
