"""Round 41 batch 4 pins (REVIEW-REPORT-29 §14.1-14.8 — the scripts
tier: RR41-19..26). Each pin is RED at HEAD 11f61cda (stash-verified)
and green after. Scripts load via importlib (they are not a package).
"""

from __future__ import annotations

import ast
import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace as NS

REPO = Path(__file__).resolve().parent.parent


def _load(name: str, rel: str):
    spec = importlib.util.spec_from_file_location(
        name, REPO / rel)
    m = importlib.util.module_from_spec(spec)
    sys.modules[name] = m
    spec.loader.exec_module(m)
    return m


# ---------------------------------------------------------------------------
# RR41-19 — the dead orchestrator stage
# ---------------------------------------------------------------------------

def test_rr41_19_orchestrator_stage_is_explicitly_unwired():
    """S30-139 (2aa43668) deleted the four rejected mechanisms INCLUDING
    the Orchestrator construction and both _seed_paths computations,
    leaving `step = orch.run()` over `orch = None` and an unbound
    `_seed_paths` — every conflicted scenario died at the
    AttributeError and the harness catch wrote it as an ESCALATE case
    verdict: the whole tier measured infra death as model escalation
    for three weeks. RF-868's rule: a mechanism deletion leaves no
    dangling references, and its failure mode is a NAMED infra outcome
    (never an ESCALATE row)."""
    src = (REPO / "scripts/live_eval_scenarios.py").read_text()
    tree = ast.parse(src)
    run_fn = next(
        n for n in ast.walk(tree)
        if isinstance(n, ast.FunctionDef) and n.name == "run_scenario")
    body_src = ast.get_source_segment(src, run_fn)
    # no dangling references (the AST, not the prose: the comment
    # names the deleted code): nothing calls .run() on a None
    # orchestrator, no unbound _seed_paths
    names = {n.id for n in ast.walk(run_fn)
             if isinstance(n, ast.Name)}
    assert "orch" not in names
    assert "_seed_paths" not in names
    # the construction is either restored or the stage is EXPLICITLY
    # gone with its named infra terminal
    assert "Orchestrator(" not in body_src
    assert "HARNESS_UNWIRED" in body_src and \
        'row["terminal_reason"] = "HARNESS_UNWIRED"' in body_src
    # the module no longer imports the orchestrator it never builds
    assert "from capybase.orchestrator import Orchestrator" not in src


def test_rr41_19_and_21_infra_rows_project_and_never_enter_denominators():
    """RR41-21: the batch manifest read only verdict/elapsed/files_ok —
    a SETUP_FAILED row (the harness catch's honest shape) entered the
    operator's artifacts as plain ESCALATE with infra=False and an
    empty reason. terminal_reason rides and infra derives; RR41-19's
    HARNESS_UNWIRED rows are infra by name."""
    B = _load("rsb_rr41", "scripts/run_scenario_batch.py")
    out = Path("/tmp/out.json")
    row = {"verdict": "ESCALATE", "terminal_reason": "SETUP_FAILED",
           "reason": "harness error: AttributeError: 'NoneType' "
                     "object has no attribute 'run'",
           "elapsed": 1.2, "files_ok": 0, "session_id": "s1"}
    e = B._entry_from_result("tikv-0001", out, "ESCALATE", 1, row)
    assert e["infra_hangs"] is True
    assert e["terminal_reason"] == "SETUP_FAILED"
    assert "harness error" in e["reason"]
    # the named unwired terminal is infra even dressed as a verdict
    e2 = B._entry_from_result("tikv-0002", out, "HARNESS_UNWIRED", 1,
                              {"terminal_reason": "HARNESS_UNWIRED",
                               "reason": "the orchestrator stage is "
                                         "unwired since S30-139"})
    assert e2["infra_hangs"] is True
    # a real case verdict stays a case verdict (control)
    e3 = B._entry_from_result("tikv-0003", out, "PASS", 1,
                              {"elapsed": 9.9, "files_ok": 4,
                               "session_id": "s3"})
    assert e3["infra_hangs"] is False and \
        e3["terminal_reason"] == "" and e3["files_ok"] == 4


# ---------------------------------------------------------------------------
# RR41-20 — the fused TrueNone token
# ---------------------------------------------------------------------------

def test_rr41_20_embeddings_arm_sets_rag_true(monkeypatch):
    """`cfg.features.rag = TrueNone` — one fused True+None identifier
    from the WP2 schema migration: parses fine, NameErrors at run.
    Under CAPYBASE_EMBED=1 every scenario's _config_for died, main's
    catch recorded escalated rows, and the exit fold counted escalated
    as not-wrong — a totally dead arm exiting 0."""
    monkeypatch.setenv("CAPYBASE_EMBED", "1")
    L = _load("live_eval_rr41", "scripts/live_eval.py")
    monkeypatch.setattr(L, "_require_provider", lambda: None)
    monkeypatch.setattr(
        L, "apply_to_config", lambda cfg, r: (cfg, {}, None))
    sc = L.Scenario(name="c1", language="python", repo=Path("."),
                    path="x.py", expect_substrings=[])
    cfg = L._config_for(sc)
    assert cfg.features.rag is True
    assert cfg.memory.retriever == "hybrid"


# ---------------------------------------------------------------------------
# RR41-22 — the disk gate fails closed
# ---------------------------------------------------------------------------

def test_rr41_22_failed_df_probe_reports_unmeasurable(monkeypatch):
    """tmp_free_gb returned inf when the probe itself failed (df rc=1,
    empty stdout) — which passed the >= 10G gate: a batch launched
    against a full /tmp burned scenario spend on the Disk-quota-
    exceeded SETUP_FAILED rows the preflight exists to prevent. A
    probe that cannot measure reports unmeasurable (-1.0), never
    inf."""
    B = _load("rsb_rr41b", "scripts/run_scenario_batch.py")
    assert B.tmp_free_gb() > 0          # the real probe measures
    import subprocess as sp
    monkeypatch.setattr(
        sp, "run", lambda *a, **k: sp.CompletedProcess(
            ["df"], 1, stdout=""))
    assert B.tmp_free_gb() == -1.0
    src = (REPO / "scripts/run_scenario_batch.py").read_text()
    assert "UNMEASURABLE" in src      # the preflight names the refusal


# ---------------------------------------------------------------------------
# RR41-23 — absence never folds into an affirmative verdict
# ---------------------------------------------------------------------------

def test_rr41_23_lost_journal_is_unknown_not_model_free():
    """_llm_involved folded a case ABSENT from the flights index into a
    definitive False ('no model involved') while the tree was non-empty
    — an affirmative measurement verdict minted from absence, in
    exactly the column headline numbers rest on (disk-full drops
    journals; the harness prints 'journal lost with the worktree')."""
    M = _load("mrr_rr41", "scripts/make_results_round.py")
    assert M._llm_involved(
        {"id": "case_a"}, {"other": ["/nonexistent/j.jsonl"]}) is None
    assert M._llm_involved({"id": "case_a"}, {}) is None  # no --flights
    import tempfile
    j = Path(tempfile.mkdtemp()) / "j.jsonl"
    j.write_text(json.dumps({"event_type": "candidate_generated",
                             "payload": {}}) + "\n")
    assert M._llm_involved(
        {"id": "a"}, {"a": [str(j)]}) is True


# ---------------------------------------------------------------------------
# RR41-24 / RR41-25 — named refusals for absent controls
# ---------------------------------------------------------------------------

def _drive(script: str, *args: str):
    return subprocess.run(
        [sys.executable, str(REPO / "scripts" / script), *args],
        capture_output=True, text=True)


def test_rr41_24_era_sweep_refuses_a_missing_control_input(tmp_path):
    """A missing or corrupt baseline loaded as empty and the invariant
    passed VACUOUSLY ('0 of 0', exit 0) — the tool whose charter is
    'era-adjusted numbers are blocked until investigated' affirming the
    invariant it never checked. A named refusal, exit nonzero."""
    res = tmp_path / "results.json"
    res.write_text(json.dumps(
        [{"id": "a", "verdict": "PASS", "toolchain_dead": False}]))
    r = _drive("era_sweep.py", "--results", str(res),
               "--baseline", str(tmp_path / "absent.json"))
    assert r.returncode != 0
    assert "refusing" in (r.stderr + r.stdout)
    # a corrupt baseline refuses too
    bad = tmp_path / "bad.json"
    bad.write_text("{not json")
    r2 = _drive("era_sweep.py", "--results", str(res),
                "--baseline", str(bad))
    assert r2.returncode != 0 and "refusing" in (r2.stderr + r2.stdout)


def test_rr41_25_bug_watch_refuses_an_absent_baseline(tmp_path):
    """The baseline was read from a cwd-relative default with no
    existence check — a wrong cwd or typo'd flag read as 'no resolver
    regressions' ('flips: 0', exit 0) during exactly the window the
    tool watches. The dir resolves relative to the REPO and must exist
    and match >= 1 row."""
    res = tmp_path / "results.json"
    res.write_text(json.dumps(
        [{"id": "caseA", "verdict": "ESCALATE"}]))
    r = _drive("harvest_bug_watch.py", "--results", str(res),
               "--baseline-dir", str(tmp_path / "absent"))
    assert r.returncode != 0
    assert "absence is not" in (r.stderr + r.stdout)
    # a matching-but-empty baseline refuses too
    empty = tmp_path / "empty"
    empty.mkdir()
    r2 = _drive("harvest_bug_watch.py", "--results", str(res),
                "--baseline-dir", str(empty))
    assert r2.returncode != 0
    # control: a baseline with one old PASS row still FLIPs
    bd = tmp_path / "base"
    bd.mkdir()
    (bd / "r2-x.jsonl").write_text(
        json.dumps({"id": "caseA", "verdict": "PASS"}) + "\n")
    r3 = _drive("harvest_bug_watch.py", "--results", str(res),
                "--baseline-dir", str(bd))
    assert r3.returncode == 0 and "FLIP caseA" in r3.stdout


# ---------------------------------------------------------------------------
# RR41-26 — per-line journal tolerance with the counter
# ---------------------------------------------------------------------------

def test_rr41_26_one_corrupt_line_keeps_the_flights_events():
    """The census's journal read was all-or-nothing — ONE corrupt line
    silently discarded the whole flight (observed live on the real
    corpus: a single unparseable line in duckdb-history-0114 skipped
    that entire flight in every run, no marker). Per-line tolerance
    with the law-5 counter, mirroring the file's own results-reader."""
    S = _load("scc_rr41", "scripts/stall_coherence_census.py")
    import tempfile
    j = Path(tempfile.mkdtemp()) / "journal.jsonl"
    good = {"event_type": "micro_cegis_started", "step_index": 1,
            "payload": {"errors": ["e1"]}}
    j.write_text(json.dumps(good) + "\nCORRUPT-not-json{\n"
                 + json.dumps(good) + "\n")
    evs = S._read_events(j)
    assert len(evs) == 2                    # both good lines survive
    # RR47-19: the marker names the REAL line number (the corrupt line
    # is line 2 of this fixture — the old hardcoded ":1" was the
    # finding's disease, every unreadable line read as line one)
    assert S._UNREADABLE == ["journal.jsonl:2"]
    # both journal legs ride the tolerant reader (source-level)
    src = (REPO / "scripts/stall_coherence_census.py").read_text()
    assert "evs = [json.loads(l) for l in open(" not in src
    assert src.count("evs = _read_events(f)") == 2
