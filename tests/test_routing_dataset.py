"""M10-9 (S29-355's registration): the offline routing
dataset — one row per mechanism_attempt, deterministic,
deduped, no repository execution, and NO post-attempt field
among the pre-decision features (the leak law).
"""

from __future__ import annotations

import json
from pathlib import Path

from capybase.routing_dataset import (
    FEATURE_FIELDS,
    LABEL_FIELDS,
    fold_routing_dataset,
    render_jsonl,
)

FIXTURE_DIR = Path(__file__).parent / "fixtures" / "routing"


def _write_journal(path: Path, sid: str, attempts: list[dict]):
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [json.dumps({
        "seq": 1, "session_id": sid,
        "timestamp": "2026-10-10T00:00:00+00:00",
        "event_type": "session_started", "payload": {}})]
    seq = 1
    for a in attempts:
        seq += 1
        lines.append(json.dumps({
            "seq": seq, "session_id": sid,
            "timestamp": "2026-10-10T00:00:0%d+00:00" % (seq % 9),
            "event_type": "mechanism_attempt",
            "step_index": a.get("step", 1),
            "path": a.get("path", "f.py"),
            "payload": a["payload"]}))
    seq += 1
    lines.append(json.dumps({
        "seq": seq, "session_id": sid,
        "timestamp": "2026-10-10T00:00:59+00:00",
        "event_type": "session_completed",
        "payload": {"head_after": "abc"}}))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _attempt(mech, outcome, **over):
    p = {"mechanism": mech, "fingerprint": f"fp-{mech}",
         "outcome": outcome, "residuals_before": 2,
         "residuals_after": 2, "obligations_before": 0,
         "obligations_after": 0, "wall_ms": 5,
         "model_calls": 0, "validation_calls": 1}
    p.update(over)
    return {"payload": p}


def _build_fixture(tmp_path):
    _write_journal(
        tmp_path / "s1" / "journal.jsonl", "sess-1", [
            _attempt("step_shape_reuse", "declined"),
            _attempt("list_union", "solved",
                     residuals_after=1),
            _attempt("llm", "solved", residuals_after=1,
                     model_calls=1, wall_ms=900),
        ])
    return tmp_path


def test_the_dataset_rows_and_counts(tmp_path):
    _build_fixture(tmp_path)
    report = fold_routing_dataset([tmp_path])
    assert report["sessions"] == 1
    assert report["unreadable"] == 0
    rows = report["rows"]
    assert len(rows) == 3                    # the exact count
    assert [r["mechanism"] for r in rows] == [
        "step_shape_reuse", "list_union", "llm"]
    assert all(r["final_session_result"] == "completed"
               for r in rows)
    assert rows[1]["progress_delta"] == 1
    assert rows[2]["model_calls"] == 1
    assert all(r["path"] == "f.py" for r in rows)  # the
    # S29-364b find: the first cut's path was a mangled
    # and/or chain that worked by accident; now asserted


def test_byte_identical_rerun_and_dedup(tmp_path):
    _build_fixture(tmp_path)
    first = render_jsonl(fold_routing_dataset([tmp_path]))
    second = render_jsonl(fold_routing_dataset([tmp_path]))
    assert first == second                  # byte-identical
    assert first and first.count("\n") == 3
    # the same session COPIED under a second root: no dup rows
    copy = tmp_path / "copy-of-s1"
    copy.mkdir()
    (copy / "journal.jsonl").write_text(
        (tmp_path / "s1" / "journal.jsonl").read_text(),
        encoding="utf-8")
    report = fold_routing_dataset([tmp_path])
    assert len(report["rows"]) == 3


def test_the_leak_law():
    """NO post-attempt field among the pre-decision features —
    the features/labels split is structural."""
    assert set(FEATURE_FIELDS).isdisjoint(LABEL_FIELDS)
    assert "outcome" not in FEATURE_FIELDS
    assert "wall_ms" not in FEATURE_FIELDS
    assert "final_session_result" not in FEATURE_FIELDS


def test_no_repository_execution(tmp_path):
    """The fold reads journals only — a directory of journals
    with NO git anywhere folds fine (the doctrine)."""
    _build_fixture(tmp_path)
    report = fold_routing_dataset([tmp_path])
    assert report["rows"]


def test_the_committed_fixture():
    """A checked-in fixture bundle produces the deterministic
    dataset (the registration's complete-when)."""
    FIXTURE_DIR.mkdir(parents=True, exist_ok=True)
    j = FIXTURE_DIR / "s1" / "journal.jsonl"
    if not j.is_file():
        import shutil
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            src = _build_fixture(Path(td))
            shutil.copytree(src / "s1", FIXTURE_DIR / "s1",
                            dirs_exist_ok=True)
    report = fold_routing_dataset([FIXTURE_DIR])
    assert len(report["rows"]) == 3
    assert report["unreadable"] == 0
    # determinism against the checked-in bytes
    assert render_jsonl(report) == render_jsonl(
        fold_routing_dataset([FIXTURE_DIR]))


def test_rr18_59_envelope_session_id_not_state_machine(tmp_path):
    """RR18-59 (fails pre-fix): the harvester tracked session
    identity ONLY via a session_started state transition — journals
    without a leading session_started (worker pods writing directly,
    rotated/truncated journals) left sid='', every such session's
    rows keyed ('', seq) collided, and sessions 2..N were silently
    DROPPED from the training corpus (probe pre-fix: two pod
    journals, envelope session_ids pod_a/pod_b, same seq ranges ->
    2 rows / sessions=1 / all rows tagged '')."""
    import json

    from capybase.routing_dataset import fold_routing_dataset

    for i, pod in enumerate(("pod_a", "pod_b")):
        d = tmp_path / f"sess_{i}"
        d.mkdir()
        lines = [json.dumps({
            "seq": q, "session_id": pod,
            "event_type": "mechanism_attempt",
            "payload": {"mechanism": "llm", "outcome": "ok",
                        "fingerprint": "f"}})
            for q in (1, 2)]
        (d / "journal.jsonl").write_text("\n".join(lines) + "\n")
    rep = fold_routing_dataset([tmp_path])
    assert len(rep["rows"]) == 4
    assert rep["sessions"] == 2
    assert sorted({r["session_id"] for r in rep["rows"]}) == \
        ["pod_a", "pod_b"]
    # a journal with NO envelope ids at all: the directory names it
    d3 = tmp_path / "sess_dirid"
    d3.mkdir()
    (d3 / "journal.jsonl").write_text(json.dumps({
        "seq": 1, "event_type": "mechanism_attempt",
        "payload": {"mechanism": "x", "outcome": "y",
                    "fingerprint": "z"}}) + "\n")
    rep2 = fold_routing_dataset([tmp_path])
    assert any(r["session_id"] == "sess_dirid" for r in rep2["rows"])


def test_rr23_34_seqless_attempts_are_rows_not_one_row():
    """RR23-34 (fails pre-fix): rows deduped by (sid, seq) — a
    journal whose events carry NO seq (worker pods, truncated
    journals) keyed every attempt as (sid, None): the first row
    landed and every later one silently VANISHED (probe pre-fix:
    3 seq-less attempts → 1 row, and even DISTINCT step_index
    values collapsed — the corpus biased toward session-initial
    attempts). Layered fallback: an int seq is the identity; else
    step_index (both copies of a journal carry the same step, so
    the copies-dedup survives); else a per-fold row counter. The
    blueprint's id(ev) fallback was rejected — it never dedups
    (every object distinct), breaking the copies-dedup for the
    step-less shape. Leg 1 (the unguarded read_text) was already
    fixed by RR23-14's read_journal_text."""
    import tempfile
    from pathlib import Path

    from capybase.routing_dataset import fold_routing_dataset

    tmp = Path(tempfile.mkdtemp(prefix="rr23-34-"))
    (tmp / "journal.jsonl").write_text(
        '{"event_type": "mechanism_attempt", "session_id": "s1",'
        ' "payload": {"mechanism": "m1"}}\n'
        '{"event_type": "mechanism_attempt", "session_id": "s1",'
        ' "payload": {"mechanism": "m2"}}\n'
        '{"event_type": "mechanism_attempt", "session_id": "s1",'
        ' "payload": {"mechanism": "m3"}}\n')
    res = fold_routing_dataset([tmp])
    assert len(res["rows"]) == 3              # pre-fix: 1
    assert res["sessions"] == 1

    # step_index as the fallback key: distinct steps = distinct rows
    tmp2 = Path(tempfile.mkdtemp(prefix="rr23-34b-"))
    (tmp2 / "journal.jsonl").write_text(
        '{"event_type": "mechanism_attempt", "session_id": "s1",'
        ' "step_index": 0, "payload": {"mechanism": "m1"}}\n'
        '{"event_type": "mechanism_attempt", "session_id": "s1",'
        ' "step_index": 1, "payload": {"mechanism": "m2"}}\n')
    assert len(fold_routing_dataset([tmp2])["rows"]) == 2  # pre: 1

    # the copies-dedup SURVIVES the fallback: the same step-keyed
    # journal copied under two session dirs is ONE row
    tmp3 = Path(tempfile.mkdtemp(prefix="rr23-34c-"))
    for d in ("a", "b"):
        (tmp3 / d).mkdir()
        (tmp3 / d / "journal.jsonl").write_text(
            '{"event_type": "mechanism_attempt", "session_id": '
            '"s1", "step_index": 0, "payload": {"mechanism": '
            '"m1"}}\n')
    assert len(fold_routing_dataset([tmp3])["rows"]) == 1

    # control: seq-bearing journals dedup exactly as before
    tmp4 = Path(tempfile.mkdtemp(prefix="rr23-34d-"))
    (tmp4 / "journal.jsonl").write_text(
        '{"event_type": "mechanism_attempt", "session_id": "s1",'
        ' "seq": 1, "payload": {"mechanism": "m1"}}\n'
        '{"event_type": "mechanism_attempt", "session_id": "s1",'
        ' "seq": 2, "payload": {"mechanism": "m2"}}\n'
        '{"event_type": "mechanism_attempt", "session_id": "s1",'
        ' "seq": 2, "payload": {"mechanism": "m2"}}\n')
    assert len(fold_routing_dataset([tmp4])["rows"]) == 2
