"""M12-3: RESOLUTION-DISTANCE CLASSIFICATION — two axes, never one
scalar; deterministic observables only (never oracle similarity); a
classification, deliberately not a metric. The registered examples
pinned: the last-mile shape = R1/ACTIONABLE; the axes orthogonal (a
non-actionable class is distance N/A, never 'farther')."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path


def _load():
    spec = importlib.util.spec_from_file_location(
        "harvest_analysis",
        Path(__file__).resolve().parent.parent
        / "scripts" / "harvest_analysis.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["harvest_analysis"] = mod
    spec.loader.exec_module(mod)  # type: ignore[arg-type]
    return mod


_h = _load()


def test_r1_the_registered_last_mile_shape():
    c = _h.classify_resolution_distance({
        "verdict": "ESCALATE",
        "reason": "could not resolve sklearn/preprocessing/data.py:1:2"
                  " (last failures: SyntaxError: closing paren)"})
    assert (c["distance"], c["status"]) == ("R1", "ACTIONABLE")


def test_r2_one_path_multiple_units():
    c = _h.classify_resolution_distance({
        "verdict": "ESCALATE",
        "reason": "could not resolve a.py:1:2 (x); "
                  "could not resolve a.py:5:6 (y)"})
    assert (c["distance"], c["status"]) == ("R2", "ACTIONABLE")
    assert "one path" in c["reasons"][0]


def test_r3_coupled_multi_file():
    c = _h.classify_resolution_distance({
        "verdict": "ESCALATE",
        "reason": "could not resolve a.py:1:2 (x); "
                  "could not resolve b.py:3:4 (y)"})
    assert (c["distance"], c["status"]) == ("R3", "ACTIONABLE")
    assert "2 paths" in c["reasons"][0]


def test_r4_no_bounded_unit():
    c = _h.classify_resolution_distance({
        "verdict": "ESCALATE",
        "reason": "file-level failure: the whole-file repair "
                  "exhausted"})
    assert (c["distance"], c["status"]) == ("R4", "ACTIONABLE")
    assert "no bounded unit" in c["reasons"][0]


def test_the_status_axis_is_orthogonal():
    """A non-actionable class is distance N/A — never 'farther'."""
    for row, cls, want in (
            ({"verdict": "GATE_UNAVAILABLE"}, None,
             "GATE_UNAVAILABLE"),
            ({"verdict": "ESCALATE", "reason": "x",
              "class": "era_dead"}, None, "ERA_DEAD"),
            ({"verdict": "SETUP_FAILED"}, None,
             "OTHER_ENVIRONMENT"),
            ({"verdict": "ESCALATE", "reason": "x",
              "class": "cargo_infra"}, None, "OTHER_ENVIRONMENT")):
        c = _h.classify_resolution_distance(row)
        assert c["status"] == want, (row, c)
        assert c["distance"] == "N/A", (row, c)


def test_resolved_needs_no_distance():
    """PASS/WORKING/NEAR_MATCH/ORACLE_DIVERGENT all RESOLVED — the
    distance axis is unresolved failure structure, not resolution
    quality (NEAR_MATCH resolved below the bar; the m11-6 trial's
    two NEAR rows classified UNKNOWN before this law)."""
    for v in ("PASS", "WORKING", "NEAR_MATCH",
              "ORACLE_DIVERGENT"):
        c = _h.classify_resolution_distance(
            {"verdict": v, "reason": ""})
        assert c["distance"] == "RESOLVED", v


def test_the_census_rides_the_fold(tmp_path):
    root = tmp_path / "trial"
    sess = root / "flights" / "c1" / "s1"
    sess.mkdir(parents=True)
    (sess / "journal.jsonl").write_text(
        '{"seq": 0, "session_id": "s1", "event_type": '
        '"session_started", "payload": {}}\n')
    (root / "results.json").write_text(
        '[{"case_id": "c1", "session_id": "s1", "verdict": '
        '"ESCALATE", "reason": "could not resolve a.py:1:2 (x)"}]')
    (root / "v2-snapshot.json").write_text(
        '{"global": {"solve_rate": 0.5, "p90_wall_ms": 10}, '
        '"mechanisms": {}}')
    a = _h.fold_analysis(root)
    census = a["resolution_distance"]["census"]
    assert census == {"R1/ACTIONABLE": 1}


# -- S30-36b (the review's finds): the real id grammar, the join,
#    and the row flags --


def test_kind_suffixed_unit_ids_parse():
    """The live m9 shapes: ``path:1:0:core`` (and the doubled
    ``:core:core``) are BOUNDED units — the kind tag is part of the
    id, not the end of it. The first grammar dropped the phrase
    entirely (the span could not cross the ':'), misreading these
    rows R4."""
    for uid in ("sklearn/svm/sparse/classes.py:1:0:core",
                "sklearn/cluster/tests/test_hierarchical.py:1:1:core:core"):
        c = _h.classify_resolution_distance({
            "verdict": "ESCALATE",
            "reason": f"could not resolve {uid} (last failures: x)"})
        assert (c["distance"], c["status"]) == ("R1", "ACTIONABLE"), uid
        assert uid in c["reasons"][0].replace("one unit ", "")


def test_named_file_level_id_is_r4_by_design():
    """``path:wholesale_winner_floor`` carries no line:col — the
    digit requirement of the span IS the bounded-ness test, so a
    named file-level unit classifies R4 (no bounded unit) by
    design."""
    c = _h.classify_resolution_distance({
        "verdict": "ESCALATE",
        "reason": "could not resolve setup.py:wholesale_winner_floor"
                  " (last failures: x)"})
    assert (c["distance"], c["status"]) == ("R4", "ACTIONABLE")


def test_semicolon_joined_phrases_count_every_unit():
    """The first grammar anchored the span only on '(' or end-of-
    string: a ';'-joined multi-phrase reason swallowed every unit
    but the last (the span ran long, the anchor never fired, the
    earlier starts died) — an R3 read as R1."""
    c = _h.classify_resolution_distance({
        "verdict": "ESCALATE",
        "reason": "could not resolve a.py:1:2; "
                  "could not resolve b.py:3:4"})
    assert (c["distance"], c["status"]) == ("R3", "ACTIONABLE")
    assert "2 paths" in c["reasons"][0]


def test_duplicate_units_dedup_to_one():
    c = _h.classify_resolution_distance({
        "verdict": "ESCALATE",
        "reason": "could not resolve a.py:1:2 (x); "
                  "could not resolve a.py:1:2 (y)"})
    assert (c["distance"], c["status"]) == ("R1", "ACTIONABLE")


def test_budget_stop_rescued_by_the_journal_join():
    """The wall-time budget stop names a bounded unit whose id never
    reaches the reason string — the stop_decision journal event
    carries it. The join feeds those ids through the SAME
    bounded-ness test, records the source, and a named file-level
    journal id still rescues nothing."""
    base = {"verdict": "ESCALATE",
            "reason": "unit exceeded wall-time budget (42s, excl. "
                      "3s verify) after 3 attempt(s)"}
    c = _h.classify_resolution_distance(
        dict(base), journal_units=["conflict_0001.py:1:11"])
    assert (c["distance"], c["status"]) == ("R1", "ACTIONABLE")
    assert "journal (stop_decision)" in c["reasons"][1]
    c2 = _h.classify_resolution_distance(
        dict(base), journal_units=["a.py:1:2", "a.py:5:6"])
    assert c2["distance"] == "R2"
    c3 = _h.classify_resolution_distance(
        dict(base), journal_units=["setup.py:wholesale_winner_floor"])
    assert c3["distance"] == "R4"


def test_status_reads_the_row_flags():
    """Real rows carry ``era_header_dead`` / ``toolchain_dead`` as
    FIELDS (never a 'class' field) — the flags are FINER than the
    verdicts the runner maps them to: an era-dead row presents as
    GATE_UNAVAILABLE, and the axis names the era gap itself."""
    c = _h.classify_resolution_distance(
        {"verdict": "GATE_UNAVAILABLE", "era_header_dead": True})
    assert (c["distance"], c["status"]) == ("N/A", "ERA_DEAD")
    c2 = _h.classify_resolution_distance(
        {"verdict": "ESCALATE_TOOLCHAIN", "toolchain_dead": True})
    assert (c2["distance"], c2["status"]) == ("N/A", "OTHER_ENVIRONMENT")


def test_rows_carry_case_identity():
    c = _h.classify_resolution_distance(
        {"id": "sklearn-0005", "dataset": "sklearn",
         "verdict": "PASS"})
    assert (c["id"], c["dataset"]) == ("sklearn-0005", "sklearn")
    assert _h.classify_resolution_distance(
        {"verdict": "PASS"})["id"] is None


def test_the_fold_joins_the_journal_units(tmp_path):
    """End-to-end: a budget-stop row whose session's stop_decision
    carries the unit id classifies R1 through the join; stop=False
    consults and other sessions' units never feed it."""
    root = tmp_path / "trial"
    sess = root / "flights" / "c1" / "s1"
    sess.mkdir(parents=True)
    (sess / "journal.jsonl").write_text(
        '{"seq": 0, "session_id": "s1", "event_type": '
        '"session_started", "payload": {}}\n'
        '{"seq": 1, "session_id": "s1", "event_type": '
        '"stop_decision", "path": "b.py", "unit_id": "b.py:7:3", '
        '"payload": {"stop": false, "reason": "", "detail": "x"}}\n'
        '{"seq": 2, "session_id": "s1", "event_type": '
        '"stop_decision", "path": "b.py", "unit_id": "b.py:7:3", '
        '"payload": {"stop": true, "reason": "budget_exhausted", '
        '"detail": "the wall dimension"}}\n'
        '{"seq": 3, "session_id": "s9", "event_type": '
        '"stop_decision", "path": "z.py", "unit_id": "z.py:9:9", '
        '"payload": {"stop": true, "reason": "cegis_cap", '
        '"detail": "x"}}\n')
    (root / "results.json").write_text(
        '[{"id": "c1", "dataset": "d1", "session_id": "s1", '
        '"verdict": "ESCALATE", "reason": "unit exceeded wall-time '
        'budget (9s, excl. 2s verify) after 4 attempt(s)"}]')
    (root / "v2-snapshot.json").write_text(
        '{"global": {"solve_rate": 0.5, "p90_wall_ms": 10}, '
        '"mechanisms": {}}')
    a = _h.fold_analysis(root)
    assert a["resolution_distance"]["census"] == {"R1/ACTIONABLE": 1}
    row = a["resolution_distance"]["rows"][0]
    assert (row["id"], row["dataset"]) == ("c1", "d1")
    assert row["reasons"][0] == "one unit b.py:7:3"
    assert "journal (stop_decision)" in row["reasons"][1]


def test_the_infrastructure_prefixes_are_not_actionable():
    """The runner's own infrastructure shapes sat in the ESCALATE
    column with capability-looking verdicts (its reason classifier
    exists for exactly this): the harness crash (the /tmp disk-
    exhaustion shape AGENTS.md warns 'reads like a case verdict but
    is infrastructure'), the git-lock/setup failure, and the
    no-conflict skip (a corpus non-case). None is resolver failure
    structure — distance N/A."""
    for reason in (
            "harness error: OSError: [Errno 28] No space left on "
            "device: '/tmp/capy-rw-md9y9o1y/r/.rebase-agent'",
            "orch raised: RuntimeError: materializer crashed",
            "setup failed: git lock write failure (clickhouse-0003)",
            "skipped (no conflict): git rebase resolved cleanly "
            "(no conflict) for redis-history-0001"):
        c = _h.classify_resolution_distance(
            {"verdict": "ESCALATE", "reason": reason})
        assert (c["distance"], c["status"]) == ("N/A",
                                                "OTHER_ENVIRONMENT"), c
