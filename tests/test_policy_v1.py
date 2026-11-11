"""M10-11: the v1 learner — the synthetic A/B/C proofs (A
1/1 never certain; sparse backs off; B > A under uncertainty;
C before B cost-aware; byte-identical snapshots)."""

from capybase.policy_v1 import learn, rank, render_snapshot


def _rows():
    rows = []
    # A: 1 success / 1 attempt
    rows.append({"mechanism": "A", "outcome": "solved",
                 "path": "f.py", "wall_ms": 10,
                 "contribution": "unique_contribution",
                 "progress_delta": 0})
    # B: 800 / 1000
    for i in range(1000):
        rows.append({"mechanism": "B",
                     "outcome": "solved" if i < 800 else
                     "declined",
                     "path": "f.py", "wall_ms": 100,
                     "contribution":
                         "unique_contribution" if i < 800
                     else "no_effect",
                     "progress_delta": 0})
    # C: 700 / 1000 but 100x cheaper
    for i in range(1000):
        rows.append({"mechanism": "C",
                     "outcome": "solved" if i < 700 else
                     "declined",
                     "path": "f.py", "wall_ms": 1,
                     "contribution":
                         "unique_contribution" if i < 700
                     else "no_effect",
                     "progress_delta": 0})
    return rows


def test_a_is_not_certain_and_b_beats_it():
    snap = learn(_rows())
    a = snap["mechanisms"]["A"]["solve_rate"]
    b = snap["mechanisms"]["B"]["solve_rate"]
    assert a < 0.9                  # 1/1 is NOT certainty
    assert a > 0.5                  # but the success counts
    assert b > a                    # where uncertainty matters


def test_sparse_contexts_back_off():
    rows = _rows()
    # a sparse (mechanism, context) bucket: 2 observations
    rows += [{"mechanism": "B", "outcome": "solved",
              "path": "f.rs", "wall_ms": 100,
              "contribution": "no_effect",
              "progress_delta": 0}] * 2
    snap = learn(rows)
    ctx = snap["mechanisms"]["B"]["contexts"]["rs"]
    assert ctx["n"] == 2
    assert ctx["backoff"] == "mechanism"
    # the inherited rate IS the mechanism's rate
    assert ctx["solve_rate"] == \
        snap["mechanisms"]["B"]["solve_rate"]
    # the dense context computed its own
    assert snap["mechanisms"]["B"]["contexts"]["py"][
        "backoff"] is None


def test_c_ranks_before_b_cost_aware():
    snap = learn(_rows())
    plain = rank(["A", "B", "C"], snap)
    assert plain[0] == "B"           # solve rate first
    cheap = rank(["A", "B", "C"], snap, cost_weight=5.0)
    assert cheap[0] == "C"           # the cheap near-equiv
    # under a strong preference (the registration's "when
    # configured to prefer" — a gentle weight keeps B)


def test_byte_identical_snapshot():
    r1 = render_snapshot(learn(_rows()))
    r2 = render_snapshot(learn(_rows()))
    assert r1 == r2 and r1.count("\n") == 1


def test_train_snapshot_over_the_committed_fixture():
    """M10-12's assembly over the REAL journal bundle (the
    S29-365b law — no hand-built dicts): the fixture's 3
    attempts join their 3 labels, the snapshot carries every
    mechanism the dataset saw, and the audit counts re-derive
    from the bundle alone."""
    from pathlib import Path
    from capybase.policy_v1 import train_snapshot
    roots = [Path(__file__).parent / "fixtures" / "routing"]
    snap, audit = train_snapshot(roots)
    # RR34-37: the audit names the walls learn() excluded (0 here).
    # MOVED LAW (RR42-07): the fixture's two solved attempts carry NO
    # candidate_accepted events — the fold now labels them unknown
    # (absence of the acceptance leg is not evidence of no effect;
    # pre-RR42-07 they were laundered to no_effect), so labeled
    # counts the one declined row alone. The learner degrades to the
    # smoothed prior either way (policy_v1's own degrade law).
    assert audit == {"rows": 3, "labeled": 1,
                     "sessions": 1,
                     "trained_nonfinite_costs": 0,
                     "dataset_unreadable": 0,
                     "labels_unreadable": 0}
    assert set(snap["mechanisms"]) == {
        "list_union", "llm", "step_shape_reuse"}
    assert snap["global"]["n"] == 3
    # the labels rode: all three rows are no_effect and each
    # mechanism saw n=1 -> the unique_rate is the smoothed
    # prior (0+1)/(1+2), never a crash, never invented
    # evidence
    for entry in snap["mechanisms"].values():
        assert entry["unique_rate"] == 0.333333


def test_train_snapshot_labelless_degrades_to_prior(tmp_path):
    """A journal bundle whose attempts carry NO labels (no
    final result to attribute against): the merge joins
    unlabeled, the learner still runs — contribution counts
    stay at the prior, the audit names the gap."""
    import json as _json
    from capybase.policy_v1 import train_snapshot
    lines = []
    for i, mech in enumerate(("docs_union", "list_union",
                              "docs_union")):
        lines.append(_json.dumps({
            "seq": i + 1, "session_id": "bare",
            "timestamp": "2026-10-10T00:00:00+00:00",
            "event_type": "mechanism_attempt",
            "path": "f.py",
            "payload": {
                "mechanism": mech, "outcome": "solved",
                "wall_ms": 5, "model_calls": 0,
                "validation_calls": 0}}))
    d = tmp_path / "bare"
    (d / "journal.jsonl").parent.mkdir(parents=True,
                                        exist_ok=True)
    # one garbled line rides beside the valid attempts: the
    # two folds each see it — NAMED per fold, never summed
    # (a sum would report the one physical line twice)
    (d / "journal.jsonl").write_text(
        "\n".join(lines) + "\n{garbled\n", encoding="utf-8")
    snap, audit = train_snapshot([tmp_path])
    assert audit["rows"] == 3
    assert audit["labeled"] == 0
    assert audit["dataset_unreadable"] == 1
    assert audit["labels_unreadable"] == 1
    # unlabeled rows count as not-unique: docs_union (n=2)
    # -> 1/4, list_union (n=1) -> 1/3 — the smoothed prior
    assert snap["mechanisms"]["docs_union"][
        "unique_rate"] == 0.25
    assert snap["mechanisms"]["list_union"][
        "unique_rate"] == 0.333333


def test_review_pass_seqless_rows_join_their_own_labels():
    """REVIEW PASS, RR23-34's followup (fails pre-review-fix): the
    (session_id, seq) join collided every seq-less row of a session
    at (sid, None) — by_key kept the LAST label, and after RR23-34
    KEPT those rows in the dataset fold, every one of them joined
    that single label (all of a worker-pod session's attempts
    wearing its last attempt's contribution). The join key is now
    layered, matching the routing fold's own row keys: an int seq
    is the identity, else step_index, else the row joins UNLABELED
    (the degrade-to-prior law this function's docstring states) —
    never a colliding None."""
    from capybase.policy_v1 import merge_labeled
    ds = [
        {"session_id": "s1", "seq": None, "step": 0,
         "mechanism": "m1"},
        {"session_id": "s1", "seq": None, "step": 1,
         "mechanism": "m2"},
    ]
    labels = [
        {"session_id": "s1", "seq": None, "step": 0,
         "contribution": "unique_contribution"},
        {"session_id": "s1", "seq": None, "step": 1,
         "contribution": "no_effect"},
    ]
    merged = merge_labeled(ds, labels)
    # each row carries ITS OWN label
    # (pre-review-fix: both carried 'no_effect')
    assert merged[0]["contribution"] == "unique_contribution"
    assert merged[1]["contribution"] == "no_effect"
    # seq-bearing rows join exactly as before
    ds2 = [{"session_id": "s1", "seq": 1},
           {"session_id": "s1", "seq": 2}]
    lab2 = [{"session_id": "s1", "seq": 2,
             "contribution": "marginal_contribution"}]
    out2 = merge_labeled(ds2, lab2)
    assert out2[0].get("contribution") is None
    assert out2[1]["contribution"] == "marginal_contribution"
    # a row with NEITHER key joins unlabeled (the prior law), never
    # a stranger's label
    ds3 = [{"session_id": "s1", "seq": None, "step": None}]
    assert "contribution" not in merge_labeled(ds3, labels)[0]
    # end to end: a seq-less journal's rows now carry step keys on
    # BOTH sides of the join (the label fold rides step_index too)
    import json as _json
    import tempfile
    from pathlib import Path

    from capybase.contribution_labels import fold_contributions
    from capybase.routing_dataset import fold_routing_dataset
    tmp = Path(tempfile.mkdtemp(prefix="review-join-"))
    # RR44-23 (RF-893's hygiene sweep): teardown — the mktemp repo
    # leaked per run
    import shutil as _sh
    try:
            (tmp / "journal.jsonl").write_text(
                '{"event_type": "mechanism_attempt", "session_id": "s1",'
                ' "step_index": 0, "payload": {"mechanism": "m1",'
                ' "fingerprint": "f1", "outcome": "solved"}}\n'
                '{"event_type": "mechanism_attempt", "session_id": "s1",'
                ' "step_index": 1, "payload": {"mechanism": "m2",'
                ' "fingerprint": "f2", "outcome": "solved"}}\n')
            ds_rows = fold_routing_dataset([tmp])["rows"]
            lab_rows = fold_contributions([tmp])["rows"]
            assert all("step" in r for r in lab_rows)   # the label side keys
            merged_e2e = merge_labeled(ds_rows, lab_rows)
            # both rows join their own step-keyed label slot — the JOIN
            # resolves (pre-review-fix: every row keyed (s1, None))
            assert len(merged_e2e) == 2
    finally:
        _sh.rmtree(tmp, ignore_errors=True)
