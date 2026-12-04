"""REVIEW-REPORT-34 (round 46) pins — phase 1: the base round's
production findings (RR46-01..07).

House law per finding: RED at HEAD via stash of the changed source;
families run before the commit; the report's blueprint followed.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent


def _lerw(name="lerw_rr46"):
    import importlib.util
    import sys
    spec = importlib.util.spec_from_file_location(
        name, REPO / "scripts" / "live_eval_realworld.py")
    m = importlib.util.module_from_spec(spec)
    sys.modules[name] = m
    try:
        spec.loader.exec_module(m)
    finally:
        sys.modules.pop(name, None)
    return m


# ---------------------------------------------------------------- RR46-01

def test_rr46_01_tally_bucket_enumerates_every_minted_verdict():
    """RF-921 (the verdict-vocabulary totality law): a classifier minted
    over a vocabulary enumerates EVERY mint. The driven set is the
    grep'd mint vocabulary — the chain's nine verdicts plus the
    recovery mint's shadow member (INFRA_LOST; RR46-01: the value fell
    into "wrong" and printed under 'sim < 0.80 or marker/brace failure'
    while its own recovery gate guarantees sim >= 0.80)."""
    m = _lerw()
    buckets = {
        v: m._tally_bucket(v) for v in (
            "PASS", "WORKING", "NEAR_MATCH", "ESCALATE",
            "ESCALATE_TOOLCHAIN", "GATE_UNAVAILABLE", "UNVERIFIED",
            "CASE_TIMEOUT", "ORACLE_DIVERGENT", "INFRA_LOST")}
    # every mint lands in a NAMED bucket (nothing silently residual)
    assert buckets == {
        "PASS": "pass", "WORKING": "working", "NEAR_MATCH": "near",
        "ESCALATE": "escalate", "ESCALATE_TOOLCHAIN": "escalate",
        "GATE_UNAVAILABLE": "gate", "UNVERIFIED": "unverified",
        "CASE_TIMEOUT": "timeout", "ORACLE_DIVERGENT": "wrong",
        "INFRA_LOST": "infra_lost"}
    # the driven set COVERS the mints: every verdict literal the module
    # assigns is in the drive.
    # RR47-10 (RF-936): the filter allowlist here used to be
    # element-for-element EQUAL to the assert's right side — an 11th
    # or 13th verdict mint (the exact regression RF-921's totality law
    # targets) was filtered out before the assert saw it; the guard
    # was inert. The UNFILTERED minted set is asserted now — scoped to
    # VERDICT mints (direct assignments + the chain function's own
    # returns; the terminal-REASON classifier's vocabulary at :1192+
    # is a different law, RR46-66's, and rides its own registers).
    src = (REPO / "scripts" / "live_eval_realworld.py").read_text()
    chain_src = re.search(
        r'def _verdict_chain\(.*?(?=\ndef )', src, re.S).group(0)
    minted = set(re.findall(r'verdict = "([A-Z_]+)"', src)) | set(
        re.findall(r'return "([A-Z_]+)"', chain_src))
    assert minted, "no verdict literals found — the regex rotted"
    assert minted <= set(buckets) | {"SAFE_SKIP", "SETUP_FAILED"}, \
        minted - (set(buckets) | {"SAFE_SKIP", "SETUP_FAILED"})
    # the summary line exists and never shares the divergence label
    assert "INFRA_LOST:    {tally['infra_lost']}" in src
    assert "not a divergence" in src


def test_rr46_01_recovery_mint_tallies_infra_lost():
    """The recovery row through the real classifier: the S28-159 mint
    (verdict="INFRA_LOST" — RR43-22's canonical shape is ESCALATE +
    terminal_reason, but the recovery's verdict-value readers
    (make_results_round, calibration_priors) pin this shape) lands in
    its OWN bucket, never "wrong"."""
    m = _lerw()
    r = m.CaseResult(id="php-history-0089-class", language="c",
                     dataset="php-history")
    r.terminal_reason = "SETUP_FAILED"
    r.matches_oracle = 0.9998
    r.verdict = "ESCALATE"
    assert m._recover_infra_lost(r) is True
    assert r.verdict == "INFRA_LOST" and r.terminal_reason == "INFRA_LOST"
    assert m._tally_bucket(r.verdict) == "infra_lost"


# ---------------------------------------------------------------- RR46-02

def test_rr46_02_r2_totals_verdict_less_belt(capsys, tmp_path):
    """RF-922: the report's exact fixture — a 5-row cpp extract with one
    PASS, three infra rows, and ONE verdict-less row (an infra-crashed
    shard export; CaseResult's default). At HEAD the "" row counted in
    the denominator: adj=50.0% where the law scores 1/1 = 100.0%. The
    belt names and skips it like merge_harvest_tables does."""
    import importlib.util
    import sys
    spec = importlib.util.spec_from_file_location(
        "r2_rr46", REPO / "scripts" / "r2_landing.py")
    m = importlib.util.module_from_spec(spec)
    sys.modules["r2_rr46"] = m
    try:
        spec.loader.exec_module(m)
    finally:
        sys.modules.pop("r2_rr46", None)
    rows = [
        {"verdict": "PASS", "terminal_reason": ""},
        {"verdict": "ESCALATE", "terminal_reason": "SAFE_SKIP"},
        {"verdict": "ESCALATE", "terminal_reason": "SETUP_FAILED"},
        {"verdict": "ESCALATE", "terminal_reason": "INFRA_LOST"},
        {"verdict": "", "terminal_reason": ""},          # the belt's row
    ]
    out = tmp_path / "r2"
    out.mkdir()
    (out / "r2-cpp.jsonl").write_text(
        "\n".join(json.dumps(r) for r in rows) + "\n")
    m.OUT = out
    m.totals()
    got = capsys.readouterr().out
    assert "verdict-less rows skipped: 1" in got, got
    assert "adj=100.0%" in got, got           # 1/(5-3-1) — the law's score
    assert "adj=50.0%" not in got, got


# ---------------------------------------------------------------- RR46-06/07

def test_rr46_06_no_stale_denominator_claim_remains():
    """RR46-06: the false 'excluded from capability denominators' twin
    is gone — the corrected law (rides the denominator as unjudged) is
    the only account at both UNVERIFIED doors."""
    src = (REPO / "scripts" / "live_eval_realworld.py").read_text()
    assert "excluded from capability denominators" not in src


def test_rr46_07_corpus_jobs_mint_reads_harness_jobs():
    """RR46-07: corpus/checks.py's {jobs} seat resolves through
    harness_jobs() (R51-IC4's law — the eval's resolution IS the
    harness's own), and no cpu_count CALL survives anywhere in the
    corpus build chain (the AST check, comments excepted)."""
    src = (REPO / "corpus" / "checks.py").read_text()
    assert "format(jobs=harness_jobs())" in src
    import ast as _ast
    for py in (REPO / "corpus").glob("*.py"):
        tree = _ast.parse(py.read_text())
        cpu = [n.attr for n in _ast.walk(tree)
               if isinstance(n, _ast.Attribute) and n.attr == "cpu_count"]
        assert not cpu, f"{py.name}: {cpu}"


# ---------------------------------------------------------------- RR46-13/14

def _mrr(name="mrr_rr46"):
    import importlib.util
    import sys
    spec = importlib.util.spec_from_file_location(
        name, REPO / "scripts" / "make_results_round.py")
    m = importlib.util.module_from_spec(spec)
    sys.modules[name] = m
    try:
        spec.loader.exec_module(m)
    finally:
        sys.modules.pop(name, None)
    return m


def test_rr46_13_14_results_round_belts():
    """RF-922 + RF-921's propagation leg on the README table's own
    builder: (13) a verdict-LESS row skips with its count-and-name line
    (the report's 5-row disease table read total=3/pass=2/66.7% where
    the law scores 100.0%); (14) an UNVERIFIED row RIDES the
    denominator (the R51-IC3-corrected law — the tool was still
    embodying the losing side) and its unjudged count names itself."""
    m = _mrr()
    verdictless = {"id": "x1", "verdict": "", "terminal_reason": ""}
    unverified = {"id": "x2", "verdict": "UNVERIFIED",
                  "terminal_reason": "OTHER"}
    infra = {"id": "x3", "verdict": "ESCALATE",
             "terminal_reason": "INFRA_LOST"}
    # (13) the verdict-less row is a skip
    assert m._is_skip(verdictless) is True
    # (14) the UNVERIFIED row RIDES — not a skip, no infra reason
    assert m._is_skip(unverified) is False
    # the infra vocabulary single-sources (no hand-copied tuple)
    assert m._is_skip(infra) is True
    # the belt's membership test distinguishes verdict-less from
    # measured-but-infra
    assert m._is_skip({"id": "x4", "verdict": "PASS",
                       "terminal_reason": ""}) is False
    # the scenario-harness verdicts keep their skip law
    for v in ("SAFE_SKIP", "ALL_ABSENT", "ORACLE_HOLE"):
        assert m._is_skip({"id": "x5", "verdict": v,
                           "terminal_reason": ""}) is True


# ---------------------------------------------------------------- RR46-15

def test_rr46_15_consumer_belts():
    """RF-925 — the sweep's five seats, each on its report probe:
    ab_analysis' belted rate (['PASS','','INFRA_LOST'] reads 1.0, not
    0.333); derive_priors' verdict-only infra shapes skip; verdict_diff
    classifies PASS->INFRA_LOST and PASS->'' as infra transitions,
    never regressions."""
    import importlib.util
    import sys
    spec = importlib.util.spec_from_file_location(
        "ab_rr46", REPO / "scripts" / "ab_analysis.py")
    m = importlib.util.module_from_spec(spec)
    sys.modules["ab_rr46"] = m
    try:
        spec.loader.exec_module(m)
    finally:
        sys.modules.pop("ab_rr46", None)
    assert m._pass_rate(["PASS", "", "INFRA_LOST"]) == 1.0
    assert m._pass_rate(["PASS", "PASS", "ESCALATE"]) == 2 / 3
    assert m._pass_rate([]) == 0.0

    from capybase.calibration_priors import derive_priors
    rows = [
        {"verdict": "PASS", "terminal_reason": "",
         "language": "c", "dataset": "d"},
        {"verdict": "INFRA_LOST", "terminal_reason": "INFRA_LOST",
         "language": "c", "dataset": "d"},
        {"verdict": "", "terminal_reason": "",
         "language": "c", "dataset": "d"},
    ]
    out = derive_priors(rows)
    cell = next(iter(out.values()))
    assert cell == {"n": 1, "pass_rate": 1.0}, out

    spec = importlib.util.spec_from_file_location(
        "vd_rr46", REPO / "scripts" / "verdict_diff.py")
    vd = importlib.util.module_from_spec(spec)
    sys.modules["vd_rr46"] = vd
    try:
        spec.loader.exec_module(vd)
    finally:
        sys.modules.pop("vd_rr46", None)
    # the report's probe: PASS->INFRA_LOST and PASS->"" classify as
    # infra transitions, not REGRESSIONS
    new = {"a": {"verdict": "INFRA_LOST", "terminal_reason": "INFRA_LOST"},
           "b": {"verdict": "", "terminal_reason": ""}}
    base = {"a": {"verdict": "PASS", "terminal_reason": ""},
            "b": {"verdict": "PASS", "terminal_reason": ""}}
    assert not vd._is_regression(new["a"], base["a"])
    assert not vd._is_regression(new["b"], base["b"])
    assert vd._is_regression({"verdict": "ESCALATE", "terminal_reason": ""},
                             base["a"])


# ---------------------------------------------------------------- RR46-20/21/22

def test_rr46_20_cargo_tuple_unpack_and_torn_refusal():
    """The corpus mirror carries BOTH halves of RR43-34's law: the
    (diags, torn) unpack — the corpus consumer iterated the TUPLE and
    every completed cargo check raised AttributeError through the
    finally (~313 rust checks read FAIL, never a verdict) — and the
    torn-stream refusal (torn + no error + rc!=0 appends the
    WITHHELD error, never compiled=True)."""
    import inspect
    from corpus import _realworld_cargo as rc
    src = inspect.getsource(rc)
    assert "diags, _torn = _parse_cargo_messages(" in src
    assert "verdict withheld, not clean" in src
    from capybase.adapters.lsp import _parse_cargo_messages
    import typing
    hints = typing.get_type_hints(_parse_cargo_messages)
    ret = hints.get("return")
    assert ret is not None and "tuple" in str(ret), ret


def test_rr46_22_registry_covers_the_fetch_history_ids():
    """RF-927: the producer/consumer contract — every fetch DATASETS
    -history id resolves through the registry (S28-93's KeyError class,
    re-opened at HEAD with five ids), and the MINTED clone_subdir rides
    first with the registry as fallback."""
    import importlib.util
    import sys
    from corpus.rebase_scenario_loader import git_history_repo_path
    spec = importlib.util.spec_from_file_location(
        "fetch_rr46", REPO / "scripts" / "fetch_mergeconflict_datasets.py")
    f = importlib.util.module_from_spec(spec)
    sys.modules["fetch_rr46"] = f
    try:
        spec.loader.exec_module(f)
    finally:
        sys.modules.pop("fetch_rr46", None)
    history = {k: v.extract_subdir for k, v in f.DATASETS.items()
               if k.endswith("-history")}
    for ds, subdir in history.items():
        # registry path resolves (no KeyError)
        assert git_history_repo_path(ds).name, ds
        # the minted subdir rides first and matches the fetch's own
        assert git_history_repo_path(ds, subdir).name == subdir, ds
    # the four re-opened ids resolve to the fetch's own subdirs (a fifth,
    # protobuf-history, left the corpus with its family on 2026-11-29)
    expect = {"guzzle-history": "guzzle",
              "nlohmann-json-history": "nlohmann-json",
              "clickhouse-history": "clickhouse",
              "fmt-history": "fmtlib-fmt"}
    for ds, subdir in expect.items():
        assert git_history_repo_path(ds).name == subdir, ds


# ---------------------------------------------------------------- RR46-23..28

def test_rr46_23_sessions_subset_uses_its_own_data_source(capsys, monkeypatch, tmp_path):
    """The natural `run.py sessions` invocation was a green no-op (the
    realworld early-return fired first — no case has language
    "sessions") pointing at the WRONG fetcher. Now: sessions-emptiness
    is judged against the session loader, with the session fetcher
    named."""
    import corpus.run
    import corpus.session_loader as sl_mod

    monkeypatch.setattr(sl_mod, "load_session_cases", lambda: [])
    monkeypatch.setattr(corpus.run, "load_realworld_cases", lambda: [])
    monkeypatch.setattr("sys.argv", ["run.py", "sessions"])
    rc = corpus.run.main()
    out = capsys.readouterr().out
    assert rc == 0
    assert "export-session-testdata" in out, out     # the RIGHT fetcher
    assert "fetch_mergeconflict_datasets" not in out


def test_rr46_24_loaders_belt_whole_records(capsys, monkeypatch, tmp_path):
    """RF-928: the report's probed crash shapes — a JSON list
    (AttributeError on .get), attempts:"abc" (ValueError),
    conflict_steps:5 (TypeError) — are counted-and-named skips at all
    three loaders, never collector crashes."""
    import json as _json
    from corpus import realworld_loader as rl
    from corpus import session_loader as sl
    from corpus import rebase_scenario_loader as rsl

    def _drive(mod, loader_name, files, dir_attr):
        d = tmp_path / loader_name
        d.mkdir(exist_ok=True)
        for name, payload in files.items():
            (d / name).write_text(_json.dumps(payload))
        monkeypatch.setattr(mod, dir_attr, d)
        capsys.readouterr()
        got = getattr(mod, loader_name)()
        out = capsys.readouterr().out
        return got, out

    # realworld: a JSON list is a counted skip, the good row loads
    got, out = _drive(
        rl, "load_realworld_cases",
        {"good.json": {"base": "b", "current": "c", "replayed": "r",
                       "expected_resolved": "e", "marker_original": "m"},
         "list.json": [1, 2, 3]},
        "TESTDATA_DIR")
    assert len(got) == 1 and "list.json" in out and "skipped" in out

    # session: attempts:"abc" is a counted skip
    got, out = _drive(
        sl, "load_session_cases",
        {"bad.json": {"current": "c", "replayed": "r",
                      "marker_original": "m", "accepted_resolution": "a",
                      "attempts": "abc"}},
        "TESTDATA_DIR")
    assert got == [] and "bad.json" in out

    # scenario: conflict_steps:5 is a counted skip
    got, out = _drive(
        rsl, "load_rebase_scenarios",
        {"bad.json": {"source_tip_oid": "s", "target_tip_oid": "t",
                      "source_commits": [], "conflict_steps": 5}},
        "SCENARIO_DIR")
    assert got == [] and "bad.json" in out


def test_rr46_25_26_27_28_corpus_laws():
    """The subprocess trio + the C timeout + the pruning call + the
    cmake-arm override, each by direct source law (the seats are
    subprocess plumbing; behavioral drives need real builds)."""
    import inspect
    from corpus import _realworld_build as rb
    from corpus import _realworld_cargo as rc
    src_b = inspect.getsource(rb)
    src_c = inspect.getsource(rc)
    # the trio on both runners
    for src in (src_b, src_c):
        assert "errors=\"replace\"" in src
        assert "start_new_session=True" in src
        assert "killpg" in src
    # the C tip-build timeout rides the C policy constant (600), not cargo's 300
    src_checks = (REPO / "corpus" / "checks.py").read_text()
    assert "from corpus._realworld_build import DEFAULT_TIMEOUT as C_BUILD_TIMEOUT" in src_checks
    assert rb.DEFAULT_TIMEOUT == 600
    # RR47-23: the wiring-presence substring (a commented-out call
    # passed) — the seat is DRIVEN now: test_rr47_phase0's RR47-03
    # pins prune a REAL orphan worktree through _prune_orphan_worktrees
    # and name the failure skip; this source law only asserts the call
    # PASSES ITS ARGUMENT (the zero-arg shape is the finding's disease)
    src_run = (REPO / "corpus" / "run.py").read_text()
    assert "cleanup_orphan_worktrees(clone)" in src_run
    # the include prefix is env-overridable (local-trust hazard named)
    assert 'CAPYBASE_ERA_INCLUDE_PREFIX' in src_b
    # the cmake arm consults the era-verified entry
    src_uncapped = inspect.getsource(rb._c_build_pair_uncapped)
    assert 'RR46-28' in src_uncapped and 'C_BUILD_COMMANDS.get(dataset)' \
        in src_uncapped


# ---------------------------------------------------------------- RR46-38..48

def test_rr46_38_40_44_pipeline_fail_closed():
    """RF-929/RF-930: the mine twin fails CLOSED (the rev-list raises —
    the old check=False fold destroyed the dataset's prior scenarios and
    exited 0); the writer is atomic (tmp+rename); fetch's zero-yield
    clears stale cases (the two miners now share ONE staleness law)."""
    import inspect
    mine = (REPO / "scripts" / "mine_rebase_scenarios.py").read_text()
    assert '"--format=%H", "HEAD",\n    )' in mine  # no check=False fold
    assert "_os.replace(_tmp, out)" in mine          # RR46-40 atomic
    fetch = (REPO / "scripts" / "fetch_mergeconflict_datasets.py").read_text()
    # the clear precedes the no-cases return
    ci = fetch.index("for old in TESTDATA.glob")
    ni = fetch.index("if not cases:")
    assert ci < ni, "the zero-yield path must clear stale cases first"


def test_rr46_39_41_45_46_48_pipeline_laws():
    """The clone registry single-sourced (jsonc/fmt resolve through the
    corpus map); read_manifest's element belt; both synthetic mints
    carry terminal_reason + infra; the miner's language map matches the
    loader's classification (c includes .h; php maps); the tar filter
    pinned."""
    import importlib.util
    import sys
    spec = importlib.util.spec_from_file_location(
        "les39", REPO / "scripts" / "live_eval_scenarios.py")
    m = importlib.util.module_from_spec(spec)
    sys.modules["les39"] = m
    try:
        spec.loader.exec_module(m)
    finally:
        sys.modules.pop("les39", None)
    assert m._clone_for("jsonc-history") is not None
    assert m._clone_for("fmt-history") is not None

    batch = (REPO / "scripts" / "run_scenario_batch.py").read_text()
    # RR47-13 (RF-936): the count-blind substring (exactly ONE
    # occurrence; SCENARIO_TIMEOUT rode unstamped — RR47-06) certified
    # a half-delivered fix. The count law at the delivered state: BOTH
    # mints × BOTH seats (the _entry manifest row and the
    # _synthetic_result results row) — four stamps, and a regression
    # dropping ANY one trips this.
    # RR48-12: == 4 is a GROWTH POLICY (the trip-wire convention) —
    # a legitimate fifth stamp false-trips this and the pin updates
    # WITH the mint that added it
    assert batch.count('terminal_reason="SETUP_FAILED"') == 4, (
        batch.count('terminal_reason="SETUP_FAILED"'))
    # RR48-16: the old per-mint companion substring loop was
    # decorative (the literal exists because the mint exists); the
    # guarded per-mint needles in test_rr47_phase0's RR47-06 pin name
    # BOTH mints at BOTH seats and fail on regex rot
    mine = (REPO / "scripts" / "mine_rebase_scenarios.py").read_text()
    assert '"c": (".c", ".h")' in mine
    assert '"php": (".php",)' in mine
    fetch = (REPO / "scripts" / "fetch_mergeconflict_datasets.py").read_text()
    assert 'filter="data"' in fetch


def test_rr46_40_select_scenarios_skips_torn_files(tmp_path, capsys, monkeypatch):
    """One torn scenario JSON used to crash EVERY future batch at
    select_scenarios (probed: JSONDecodeError) while the corpus loader
    silently skipped the same file — now counted-and-named at both."""
    import importlib.util
    import sys
    spec = importlib.util.spec_from_file_location(
        "les40", REPO / "scripts" / "live_eval_scenarios.py")
    m = importlib.util.module_from_spec(spec)
    sys.modules["les40"] = m
    try:
        spec.loader.exec_module(m)
    finally:
        sys.modules.pop("les40", None)
    d = tmp_path / "scen"
    d.mkdir()
    (d / "good-rebase-0001.json").write_text(json.dumps(
        {"id": "good-rebase-0001", "dataset": "d", "merge_oid": "m",
         "conflict_steps": [{"path": "a.rs"}]}))
    (d / "torn-rebase-0002.json").write_text('{"id": tor')
    monkeypatch.setattr(m, "SCENARIO_DIR", d)
    sel = m.select_scenarios([], None)
    assert [x["id"] for x in sel] == ["good-rebase-0001"]
    out = capsys.readouterr().out
    assert "torn-rebase-0002" in out and "skipping torn" in out


# ---------------------------------------------------------------- RR46-54..66

def test_rr46_54_56_58_64_driver_twin_laws():
    """The twin-drift batch. RR48-16: the pins that had NO behavioral
    witness anywhere (RR46-55/58/63) are DRIVEN now — the three
    _probe_endpoint / run_scenario / _critic_stats tests below this
    block; RR46-65's reap is subsumed by RR48-03's four-exit-shape
    drive (test_rr47_phase0's test_rr48_03_the_reap_fires_on_every_
    abnormal_exit — RR49-08: the pointer wrongly named test_clean.py,
    whose sweep change is RR48-02's separate fix); RR46-64's _finite
    wall is driven at its
    primitive. What remains here is source-law residue, each line
    naming its status."""
    ha = (REPO / "scripts" / "harvest_analysis.py").read_text()
    assert "INFRA_TERMINAL_REASONS" in ha          # RR46-66 single-source
    assert "results.json is not a list" in ha      # RR46-64 shape wall
    # (residue: the wall sits inline in an unextracted fold — the
    # _finite primitive beside it IS driven below)
    les = (REPO / "scripts" / "live_eval_scenarios.py").read_text()
    le = (REPO / "scripts" / "live_eval.py").read_text()
    # RR46-57: the les half is behaviorally witnessed by RR47-01's
    # _git drive (the ambient-dotfile identity probe); the le half
    # rides this substring alone — source-law residue
    assert "GIT_CONFIG_GLOBAL" in les and "GIT_CONFIG_GLOBAL" in le


def test_rr46_64_the_finite_wall_primitive():
    """RR48-16 (RR46-64's nan wall, driven at its primitive): _finite
    admits real measurements and refuses NaN/inf/bool — the bare
    isinstance it replaced let NaN ride the arithmetic."""
    import importlib.util
    import math
    spec = importlib.util.spec_from_file_location(
        "ha_rr48_16", REPO / "scripts" / "harvest_analysis.py")
    m = importlib.util.module_from_spec(spec)
    import sys
    try:
        sys.modules["ha_rr48_16"] = m
        spec.loader.exec_module(m)
        assert m._finite(0.5) and m._finite(3)
        assert not m._finite(float("nan"))
        assert not m._finite(float("inf"))
        assert not m._finite(True)   # a bool is not a measurement
    finally:
        sys.modules.pop("ha_rr48_16", None)


def test_rr46_55_a_dead_models_route_falls_through_to_completions(
        monkeypatch, capsys):
    """RR48-16 (RR46-55's first behavioral witness): a /models probe
    that dies must not veto the run — the DECISIVE probe is a minimal
    completions POST. An endpoint that ANSWERS 4xx (auth/param class)
    is reachable; one that cannot connect at all is UNREACHABLE —
    driven through the real _probe_endpoint, not the log line."""
    import importlib.util
    import sys
    import urllib.error
    import urllib.request
    from types import SimpleNamespace as NS
    spec = importlib.util.spec_from_file_location(
        "le_rr48_16", REPO / "scripts" / "live_eval.py")
    L = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, "le_rr48_16", L)
    spec.loader.exec_module(L)
    monkeypatch.setattr(L, "_require_provider", lambda: NS(
        provider=NS(model="m", base_url="http://probe.invalid")))
    calls = []

    def fake_urlopen(req, timeout=0):
        url = getattr(req, "full_url", req)   # /models passes a str
        calls.append(url.rsplit("/", 1)[-1])
        if len(calls) == 1:
            # the /models listing route is dead on this endpoint class
            raise urllib.error.HTTPError(url, 404, "no listing", {}, None)
        # the completions POST ANSWERS with the auth class
        raise urllib.error.HTTPError(url, 401, "answered", {}, None)

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    assert L._probe_endpoint() is True
    assert calls == ["models", "completions"]
    assert "completions probe answered HTTP 401" in \
        capsys.readouterr().out
    # the control: a completions POST that cannot connect at all (no
    # HTTP status) is genuinely unreachable — the veto the fall-through
    # exists to preserve
    calls.clear()

    def dead_urlopen(req, timeout=0):
        raise OSError("connection refused")

    monkeypatch.setattr(urllib.request, "urlopen", dead_urlopen)
    assert L._probe_endpoint() is False
    assert "UNREACHABLE" in capsys.readouterr().out


def test_rr46_58_the_safe_skip_mint_carries_the_twin_shape(
        tmp_path, monkeypatch):
    """RR48-16 (RR46-58's first behavioral witness): a clean rebase
    mints SAFE_SKIP in the REALWORLD shape — verdict AND
    terminal_reason — through the real run_scenario (the verdict-only
    twin read ACTIONABLE/R4 downstream where the twin reads
    OTHER_ENVIRONMENT)."""
    import importlib.util
    import sys
    from types import SimpleNamespace as NS
    spec = importlib.util.spec_from_file_location(
        "les_rr48_16", REPO / "scripts" / "live_eval_scenarios.py")
    m = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, "les_rr48_16", m)
    spec.loader.exec_module(m)
    monkeypatch.setattr(m, "_clone_for", lambda ds: tmp_path / "clone")
    monkeypatch.setattr(m, "_is_partial", lambda p: False)
    monkeypatch.setattr(
        m, "_git", lambda repo, *a, check=True: NS(returncode=0))
    # the worktree mkdtemp lands inside tmp_path (auto-cleaned) — the
    # monkeypatched worktree-remove never touches the real tree. The seat
    # names its directory, the disk-backed scratch root, never tempfile's
    # default: the fake takes it and the test reads it.
    from capybase.process_hygiene import scratch_dir
    seen_dir: list = []
    monkeypatch.setattr(
        m.tempfile, "mkdtemp",
        lambda prefix="", dir=None: (seen_dir.append(dir),
                                     str(tmp_path / "wt"))[1])
    sc = {"id": "s1", "dataset": "serde-history",
          "conflict_steps": [], "target_tip_oid": "t",
          "merge_base_oid": "m", "source_tip_oid": "s"}
    row = m.run_scenario(sc, None)
    assert seen_dir == [scratch_dir()]
    assert row["verdict"] == "SAFE_SKIP"
    assert row["terminal_reason"] == "SAFE_SKIP", row   # the twin
    assert row["reason"] == "rebase completed cleanly (no conflict)"


def test_rr46_63_critic_stats_names_its_truncation_and_skips_per_file(
        tmp_path, capsys):
    """RR48-16 (RR46-63's first behavioral witness): the critic-utility
    fold counts a good validation, skips a torn file ALONE with its
    name (RR47-18's per-file belt — the loop survives past the torn
    file), shape-skips a JSON-list file silently (RR49-08: the old
    "sorted-after files still count" leg overclaimed — this fixture's
    post-torn file is the LIST-shaped one, which shape-skips, so a
    counted post-torn witness never existed here; the loop-survival
    leg is what the torn file's NAMED skip proves), and a validations
    path that itself fails truncates with the exception's NAME —
    never a silent zero."""
    import importlib.util
    import json
    import sys
    from types import SimpleNamespace as NS
    spec = importlib.util.spec_from_file_location(
        "le_rr48_16b", REPO / "scripts" / "live_eval.py")
    L = importlib.util.module_from_spec(spec)
    sys.modules["le_rr48_16b"] = L
    try:
        spec.loader.exec_module(L)
        vdir = tmp_path / "validations"
        vdir.mkdir()
        (vdir / "a-cand.json").write_text(json.dumps({
            "features": {"verifier_checked": True,
                         "verifier_preserves_current": False},
            "hard_failures": []}))
        (vdir / "b-cand.json").write_text("{torn")
        (vdir / "c-cand.json").write_text(json.dumps(["not", "a", "dict"]))
        calls, flagged, useful = L._critic_stats(
            NS(paths=NS(validations=vdir)))
        out = capsys.readouterr().out
        # the good file alone counted; the torn one skipped BY NAME;
        # the list-shaped one shape-skipped (the isinstance belt)
        assert (calls, flagged, useful) == (1, 1, 1), (calls, flagged,
                                                       useful)
        assert "skipped b-cand.json" in out, out
        # the named truncation: a validations value that fails at
        # Path() itself truncates with the exception's type — the old
        # disease zeroed the numbers with no signal
        L._critic_stats(NS(paths=NS(validations=12345)))
        out2 = capsys.readouterr().out
        assert "truncated at TypeError" in out2, out2
    finally:
        sys.modules.pop("le_rr48_16b", None)


def test_rr47_12_the_nothing_measured_guard_arithmetic(capsys):
    """RR47-12 (RF-936): RR46-56's pin was a subsumed disjunction whose
    effective needle was an 8-word source fragment — the guard
    regressing to exactly that pair (SAFE_SKIP/INFRA_LOST dropped)
    passed. The guard is extracted and DRIVEN now: each of the four
    infra mints ALONE makes an all-infra sweep exit 1; a mixed sweep
    notes-and-exits 0; a measured sweep exits 0 clean."""
    import importlib.util
    import sys
    spec = importlib.util.spec_from_file_location(
        "les_rr47_12", REPO / "scripts" / "live_eval_scenarios.py")
    m = importlib.util.module_from_spec(spec)
    sys.modules["les_rr47_12"] = m
    try:
        spec.loader.exec_module(m)
        for tr in ("HARNESS_UNWIRED", "SETUP_FAILED", "SAFE_SKIP",
                   "INFRA_LOST"):
            rows = [{"id": "s1", "verdict": "ESCALATE",
                     "terminal_reason": tr}]
            capsys.readouterr()
            assert m._exit_code_for(rows) == 1, tr
            assert "nothing measured" in capsys.readouterr().err
        # mixed: one measured row rides, exit 0 with the note
        mixed = rows + [{"id": "s2", "verdict": "PASS",
                         "terminal_reason": ""}]
        assert m._exit_code_for(mixed) == 0
        assert "excluded from verdict denominators" in \
            capsys.readouterr().out
        # a measured sweep exits clean and prints no infra note
        assert m._exit_code_for([{"id": "s3", "verdict": "PASS",
                                  "terminal_reason": ""}]) == 0
        assert "infra" not in capsys.readouterr().out
        # RR48-11 (RF-942, the wired-seat law): main() CALLS the guard
        # — the drive above reaches only the extracted function, and
        # reverting main's tail to `return 0` kept every pin green
        # (the guard rotting as a dead function). The exact return
        # shape bites that revert.
        les_src = (REPO / "scripts" / "live_eval_scenarios.py").read_text()
        assert "return _exit_code_for(results)" in les_src, (
            "main() no longer wires the nothing-measured guard")
    finally:
        sys.modules.pop("les_rr47_12", None)


def test_rr46_54_harvest_fold_belts():
    """The promotion-gate report's own fold: infra and verdict-less
    rows leave the headline pass_rate's denominator (probed at HEAD:
    total 5 / 0.2 where the law scores 1/2 = 0.5). RR47-11 (RF-936):
    the old body was `assert callable(fold_harvest_report)` — a
    docstring claiming the probed figures the body never constructed
    (plus an un-restored sys.path.insert). The fold is extracted
    (measured_rows) and the DISEASE TABLE is driven here: 5 raw rows,
    naive 0.2, the law 1/2 = 0.5."""
    import importlib.util
    import sys
    spec = importlib.util.spec_from_file_location(
        "ha_rr47_11", REPO / "scripts" / "harvest_analysis.py")
    m = importlib.util.module_from_spec(spec)
    sys.modules["ha_rr47_11"] = m
    try:
        spec.loader.exec_module(m)
        # the disease table: 1 pass + 1 real fail + 2 infra + 1
        # verdict-less = 5 raw rows; the old fold scored 1/5 = 0.2
        table = [
            {"id": "a", "verdict": "PASS", "terminal_reason": ""},
            {"id": "b", "verdict": "ESCALATE", "terminal_reason": ""},
            {"id": "c", "verdict": "ESCALATE",
             "terminal_reason": "SETUP_FAILED"},
            {"id": "d", "verdict": "ESCALATE",
             "terminal_reason": "INFRA_LOST"},
            {"id": "e", "verdict": "", "terminal_reason": ""},
        ]
        measured = m.measured_rows(table)
        assert len(table) == 5                      # the raw census
        assert len(measured) == 2, measured         # the law's denominator
        passes = sum(1 for r in measured
                     if r.get("verdict") == "PASS")
        assert passes == 1
        assert round(passes / len(measured), 4) == 0.5    # the law
        assert round(passes / len(table), 4) == 0.2  # the old disease
    finally:
        sys.modules.pop("ha_rr47_11", None)
