"""Tests for per-mechanism quality metrics (#9 step 9).

Aggregates the experience corpus (now carrying provenance from step 8) into
per-mechanism acceptance + later-failure counts. Covers the pure aggregator, the
text-table rendering, and the legacy/unknown-provenance handling.
"""

from __future__ import annotations

from capybase.conflict_model import HistoricalExample
from capybase.memory.store import Experience, ExperienceStore
from capybase.metrics import (
    MechanismStats,
    MetricsReport,
    compute_metrics,
)


def _exp(outcome, provenance, *, validator_features=None):
    return Experience(
        example=HistoricalExample(
            summary="cfg.py:u", base="a", current="b",
            replayed="c", resolved="d", source="s",
        ),
        outcome=outcome, language="python", path="cfg.py",
        provenance=provenance, validator_features=validator_features or {},
    )


def _store(tmp_path, exps):
    store = ExperienceStore(tmp_path / "exp.jsonl")
    for e in exps:
        store.append(e)
    return store


# ---------------------------------------------------------------------------
# aggregation
# ---------------------------------------------------------------------------


def test_none_store_yields_empty_report():
    assert compute_metrics(None).by_mechanism == {}


def test_empty_store_yields_empty_report(tmp_path):
    store = ExperienceStore(tmp_path / "empty.jsonl")
    report = compute_metrics(store)
    assert report.by_mechanism == {}


def test_accepted_counted_per_mechanism(tmp_path):
    store = _store(tmp_path, [
        _exp("accepted", "deterministic_structural"),
        _exp("accepted", "deterministic_structural"),
        _exp("accepted", "plain_llm"),
    ])
    report = compute_metrics(store)
    assert report.get("deterministic_structural").accepted == 2
    assert report.get("plain_llm").accepted == 1


def test_escalated_counted_per_mechanism(tmp_path):
    store = _store(tmp_path, [
        _exp("accepted", "plain_llm"),
        _exp("escalated", "plain_llm"),
        _exp("escalated", "plain_llm"),
    ])
    report = compute_metrics(store)
    stats = report.get("plain_llm")
    assert stats.accepted == 1
    assert stats.escalated == 2
    assert stats.accept_rate == 1 / 3


def test_later_probe_failure_counted(tmp_path):
    """An accepted experience whose future-apply probe later failed."""
    store = _store(tmp_path, [
        _exp("accepted", "history_augmented_llm",
             validator_features={
                 "future_apply_probe_probed": True,
                 "future_apply_probe_applies": False,
             }),
        _exp("accepted", "history_augmented_llm",
             validator_features={
                 "future_apply_probe_probed": True,
                 "future_apply_probe_applies": True,
             }),
    ])
    report = compute_metrics(store)
    stats = report.get("history_augmented_llm")
    assert stats.accepted == 2
    assert stats.later_probe_failures == 1


def test_later_test_failure_counted(tmp_path):
    """An accepted experience whose step tests later failed."""
    store = _store(tmp_path, [
        _exp("accepted", "exact_history_reuse",
             validator_features={"tests_passed": False}),
    ])
    report = compute_metrics(store)
    assert report.get("exact_history_reuse").later_test_failures == 1


def test_legacy_provenance_counted_separately(tmp_path):
    """Experiences with no provenance (pre-step-8) are tallied as legacy, not
    bucketed under a fake mechanism."""
    store = _store(tmp_path, [
        _exp("accepted", ""),  # legacy
        _exp("accepted", ""),  # legacy
    ])
    report = compute_metrics(store)
    assert report.legacy_count == 2
    # No mechanism buckets get the legacy experiences.
    assert report.by_mechanism == {}


def test_mechanism_with_no_data_omitted_from_table(tmp_path):
    """Mechanisms with zero resolutions don't appear in the rendered table."""
    store = _store(tmp_path, [_exp("accepted", "plain_llm")])
    report = compute_metrics(store)
    table = report.render_table()
    # RR49-13: the old first leg ("plain_llm" in table) was dead — the
    # render emits the human label "LLM" only; pinned exactly, with
    # the raw provenance's absence the two-sided control
    assert "LLM" in table
    assert "plain_llm" not in table.lower()
    assert "deterministic" not in table.lower()  # no data → omitted


# ---------------------------------------------------------------------------
# #idea 11: manual_corrections + reuse_hits
# ---------------------------------------------------------------------------


def test_manual_corrections_counted(tmp_path):
    """Accepted manual resolutions count as manual_corrections (#idea 11)."""
    store = _store(tmp_path, [
        _exp("accepted", "manual"),
        _exp("accepted", "manual"),
        _exp("accepted", "plain_llm"),
    ])
    report = compute_metrics(store)
    assert report.get("manual").manual_corrections == 2
    assert report.get("plain_llm").manual_corrections == 0


def test_reuse_hits_counted(tmp_path):
    """Accepted exact-reuse resolutions count as reuse_hits (#idea 11)."""
    store = _store(tmp_path, [
        _exp("accepted", "exact_history_reuse"),
        _exp("accepted", "exact_history_reuse"),
        _exp("accepted", "exact_history_reuse"),
        _exp("accepted", "plain_llm"),
    ])
    report = compute_metrics(store)
    assert report.get("exact_history_reuse").reuse_hits == 3
    assert report.get("plain_llm").reuse_hits == 0


def test_table_shows_new_columns(tmp_path):
    """The rendered table includes the manual + reuse columns."""
    store = _store(tmp_path, [
        _exp("accepted", "manual"),
        _exp("accepted", "exact_history_reuse"),
    ])
    report = compute_metrics(store)
    table = report.render_table()
    assert "man" in table  # the manual column header
    assert "reuse" in table  # the reuse column header


def test_escalated_manual_not_counted_as_correction(tmp_path):
    """An escalated (not accepted) manual outcome isn't a correction."""
    store = _store(tmp_path, [
        _exp("escalated", "manual"),
    ])
    report = compute_metrics(store)
    assert report.get("manual").manual_corrections == 0
    assert report.get("manual").escalated == 1


def test_empty_report_table_has_placeholder(tmp_path):
    store = ExperienceStore(tmp_path / "empty.jsonl")
    report = compute_metrics(store)
    table = report.render_table()
    assert "no recorded resolutions" in table


def test_unknown_future_value_bucketed_and_visible(tmp_path):
    """A future provenance value (not in the known set) is still bucketed so it's
    visible in the table rather than silently dropped."""
    store = _store(tmp_path, [_exp("accepted", "some_future_mechanism")])
    report = compute_metrics(store)
    # It's bucketed under its raw name (not legacy).
    assert "some_future_mechanism" in report.by_mechanism
    assert report.get("some_future_mechanism").accepted == 1


# ---------------------------------------------------------------------------
# CLI integration
# ---------------------------------------------------------------------------


def test_metrics_cli_command_prints_table(repo, monkeypatch):
    """`capybase metrics` prints the per-mechanism table from the store."""
    import io
    from capybase.config import Config
    from capybase.cli import _run_metrics
    from capybase.git_backend import GitBackend
    from capybase.memory.store import ExperienceStore

    cfg = Config()
    git = GitBackend(str(repo))
    store = ExperienceStore.for_repo(str(git.repo), cfg.memory.store_path)
    store.append(_exp("accepted", "deterministic_structural"))
    store.append(_exp("escalated", "plain_llm"))

    buf = io.StringIO()
    rc = _run_metrics(cfg, repo=str(repo), out=buf)
    assert rc == 0
    out = buf.getvalue()
    assert "Per-mechanism" in out
    assert "deterministic" in out.lower()


def test_metrics_cli_runs_unconditionally(repo):
    """THE ZERO-FLAGS PURGE (2026-11-22): rag graduated — the flag is
    gone, `capybase metrics` always constructs the store (retrieval
    stays inert until it holds examples) and never prints the old
    'not configured' refusal."""
    import io
    from capybase.config import Config
    from capybase.cli import _run_metrics

    cfg = Config()
    buf = io.StringIO()
    rc = _run_metrics(cfg, repo=str(repo), out=buf)
    assert rc == 0
    assert "not configured" not in buf.getvalue()


def test_rr15_05_rejected_outcomes_counted():
    """RR15-05 (fails pre-fix): compute_metrics knew only accepted and
    escalated — REJECTED resolutions (validator-refused ASTs, syntax
    errors) were silently dropped from every bucket, and
    total=accepted+escalated made a 90%-rejected mechanism report a
    100% acceptance rate (probe pre-fix: 1 accepted + 9 rejected ->
    rate 1.0). rejected is a first-class counter and part of total."""
    from types import SimpleNamespace as NS
    from capybase.metrics import compute_metrics

    class FS:
        def __init__(self, e):
            self._e = e
        def __iter__(self):
            return iter(self._e)

    exps = [NS(provenance="plain_llm", outcome="accepted",
               validator_features={})] + \
           [NS(provenance="plain_llm", outcome="rejected",
               validator_features={}) for _ in range(9)]
    m = compute_metrics(FS(exps)).by_mechanism["plain_llm"]
    assert m.rejected == 9
    assert m.total == 10
    assert abs(m.accept_rate - 0.1) < 1e-9
    # control: accepted/escalated-only shape unchanged
    exps2 = [NS(provenance="plain_llm", outcome="accepted",
                validator_features={}),
             NS(provenance="plain_llm", outcome="escalated",
                validator_features={})]
    m2 = compute_metrics(FS(exps2)).by_mechanism["plain_llm"]
    assert m2.total == 2 and abs(m2.accept_rate - 0.5) < 1e-9


def test_rf20_reject_rate_mirror():
    """RF-20: the rejection rate beside the acceptance rate — same
    honest total (RR15-05's accepted+rejected+escalated)."""
    from capybase.metrics import MechanismStats
    s = MechanismStats(provenance="p", accepted=2, rejected=6, escalated=2)
    assert s.accept_rate == 0.2
    assert s.reject_rate == 0.6
    # (RR49-13: the old `accept_rate + reject_rate <= 1.0` line was
    # algebraically always true — accepted/total + rejected/total with
    # total = accepted+rejected+escalated can never exceed 1; the
    # exact pins above carry the seat)
    z = MechanismStats(provenance="p")
    assert z.reject_rate == 0.0


def test_rr20_30_rejection_ledger_rides_the_table():
    """RR20-30 (fails pre-fix: neither `rejected` nor `reject_rate`
    appeared in render_table): RR15-05 added the rejection ledger to
    the data model as 'the mirror display' — the table now carries
    both columns, separating direct validator rejections (the
    repair-loop cost) from escalations inside one accept rate."""
    from capybase.metrics import MechanismStats, MetricsReport
    st = MechanismStats(provenance="plain_llm",
                        accepted=50, rejected=40, escalated=10)
    # total is a derived property (accepted+rejected+escalated = 100)
    rep = MetricsReport(by_mechanism={"plain_llm": st})
    table = rep.render_table()
    assert "rej" in table and "rej%" in table          # the columns
    line = next(l for l in table.splitlines()
                if l.startswith("  LLM"))   # plain_llm's human label
    # accept 50, rej 40, esc 10, rate 50%, rej% 40% — aligned fields
    assert " 50 " in line and " 40 " in line and " 10 " in line
    assert "50%" in line and "40%" in line


def test_rr26_35_unknown_buckets_render_and_failures_track():
    """RR26-35 (fails pre-fix on both legs): (A) compute_metrics
    deliberately buckets future/unknown provenances ("so it's
    visible" — its own comment), but render_table iterated the CLOSED
    enumeration only: a custom mechanism was invisible, and a corpus
    of ONLY unknown provenances rendered '(no recorded resolutions
    yet)' with hundreds bucketed. The table walks standard order
    first, then every extra bucket sorted. (B) the unknown bucket
    skipped later probe/test failure tracking — a custom mechanism's
    regression rate (exactly the number an evaluation needs) never
    counted. And _bump's KeyError on a bad counter name fell into
    compute_metrics' advisory blanket and wiped the WHOLE report to
    empty; the unit now refuses loudly by name (the blueprint's
    silent skip rejected: a typo'd counter no-opping is data loss
    without signal)."""
    import pytest
    from capybase.metrics import (
        MechanismStats, MetricsReport, _bump, compute_metrics,
    )

    # Leg A: the unknown bucket RENDERS (pre-fix: invisible + the
    # phantom '(no recorded resolutions yet)')
    r = MetricsReport(by_mechanism={
        "zz_custom": MechanismStats(provenance="zz_custom",
                                    accepted=10),
        "aa_custom": MechanismStats(provenance="aa_custom",
                                    accepted=3)})
    t = r.render_table()
    assert "zz_custom" in t and "aa_custom" in t
    assert "(no recorded resolutions yet)" not in t

    # a standard-only report renders as before (control)
    from capybase.provenance import PROVENANCE_VALUES
    std = next(p for p in PROVENANCE_VALUES if p)
    t2 = MetricsReport(by_mechanism={
        std: MechanismStats(provenance=std, accepted=1)}).render_table()
    assert "(no recorded resolutions yet)" not in t2

    # Leg B: unknown-provenance accepted experiences track later
    # failures (pre-fix: the counts stayed 0)
    class _Exp:
        provenance = "custom_engine"
        outcome = "accepted"
        validator_features = {"future_apply_probe_applies": False,
                              "future_apply_probe_probed": True,
                              "tests_passed": False}

    class _Store:
        def __iter__(self):
            return iter([_Exp()])

    rep = compute_metrics(_Store())
    stats = rep.by_mechanism["custom_engine"]
    assert stats.accepted == 1
    assert stats.later_probe_failures == 1
    assert stats.later_test_failures == 1

    # _bump refuses a bad counter name loudly (pre-fix: KeyError into
    # the advisory blanket = the whole report wiped empty)
    with pytest.raises(ValueError, match="not a MechanismStats"):
        _bump(MechanismStats(provenance="x"), "nonsense")
    assert _bump(MechanismStats(provenance="x"),
                 "accepted").accepted == 1


def test_orchestrator_writes_and_backfills_probe_and_test_features(tmp_path):
    """_merge_resolution_features and ExperienceStore.patch_step_features
    populate tests_passed, future_apply_probe_probed, and
    future_apply_probe_applies from typed fields so compute_metrics and
    exact_reuse._validation_evidence see real verdicts in production."""
    from types import SimpleNamespace as NS
    from capybase.conflict_model import (
        CandidateResolution,
        ConflictSide,
        ConflictUnit,
    )
    from capybase.exact_reuse import _validation_evidence
    from capybase.memory.store import ExperienceStore
    from capybase.orchestrator import Orchestrator
    from capybase.unit_outcomes import StepResult, UnitOutcome

    unit = ConflictUnit(
        session_id="s-feat",
        step_index=1,
        path="a.py",
        language="python",
        conflict_type="UU",
        unit_id="a.py:1:0",
        unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text="x = 1\n"),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text="x = 2\n"),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text="x = 3\n"),
        original_worktree_text="x = 1\n",
    )
    cand = CandidateResolution(
        candidate_id="c1",
        unit_id=unit.unit_id,
        model_name="m",
        prompt_version="v1",
        resolved_text="x = 4\n",
        provenance="model",
    )
    outcome = UnitOutcome(unit=unit, accepted=cand)
    step_res = StepResult(step_index=1, outcomes=[outcome], tests_passed=None)

    store = ExperienceStore(tmp_path / "experiences.jsonl")
    orch = Orchestrator.__new__(Orchestrator)
    orch.session_id = "s-feat"
    orch.step = 1
    orch.memory_store = store
    orch._history_features_for = lambda u: {}
    orch._record_conflict_observation = lambda u, esc: None
    orch._region_kind_for = lambda u: "function"
    orch._conflict_shape_for = lambda u: "s1"

    # Initial record before step tests and future-apply probe run
    orch._record_outcomes_to_memory(step_res)
    assert len(list(store)) == 1

    # Step tests fail and future-apply probe fails -> backfill updates stored features
    step_res.tests_passed = False
    outcome.future_apply_probe_probed = True
    outcome.future_apply_probe_applies = False
    assert store.patch_step_features("s-feat", step_res) == 1

    rep = compute_metrics(store)
    assert rep.by_mechanism["model"].later_test_failures == 1
    assert rep.by_mechanism["model"].later_probe_failures == 1

    # Direct merge with typed fields set also writes all three keys
    outcome.tests_passed = True
    outcome.future_apply_probe_applies = True
    merged = orch._merge_resolution_features({}, outcome, cand)
    assert merged["tests_passed"] is True
    assert merged["future_apply_probe_probed"] is True
    assert merged["future_apply_probe_applies"] is True
    exp = NS(validator_features=merged)
    assert _validation_evidence(exp) is True

