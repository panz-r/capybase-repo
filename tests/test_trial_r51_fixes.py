"""TRIAL-R51 fix pins — R51-IC4: the harness owns build parallelism.

THE PROBED DRIVER (sqlite-history-0126, journal 3239b79ab90c): the
pre-continue gate ran ``make -j12`` — minted from the HOST's cpu_count,
not from any case fact. Twelve concurrent compilers against a
memory-pressured box is the OOM class (the R51 backfill screen died to
it mid-duckdb), and a parallel make swallows the per-file gcc
diagnostics D0 re-runs serially to recover (sprint-23's blind gate).

THE LAW: every build command the harness mints or relays carries
``-j<harness_jobs()>`` — launch-time ``CAPYBASE_BUILD_JOBS`` (int >= 1)
when set, else 1. The clamp overrides the parallelism ONLY; the
era-verified CC/CFLAGS stacks ride verbatim.
"""

from __future__ import annotations

import ast
import json
import stat as stat_mod
from pathlib import Path

import pytest

from corpus._realworld_build import (
    C_BUILD_COMMANDS,
    C_PREPARE_COMMANDS,
    _c_build_pair,
    clamp_build_jobs,
    harness_jobs,
    resolve_c_build,
)

REPO = Path(__file__).resolve().parent.parent


# --- the resolver ---------------------------------------------------------

def test_harness_jobs_default_is_serial(monkeypatch):
    """No launch override → 1 (never the host's cpu_count)."""
    monkeypatch.delenv("CAPYBASE_BUILD_JOBS", raising=False)
    assert harness_jobs() == 1


def test_harness_jobs_launch_override(monkeypatch):
    """``CAPYBASE_BUILD_JOBS`` at launch is the eval's own parallelism."""
    monkeypatch.setenv("CAPYBASE_BUILD_JOBS", "6")
    assert harness_jobs() == 6


@pytest.mark.parametrize("raw", ["0", "-4", "abc", ""])
def test_harness_jobs_rejects_non_positive(monkeypatch, raw):
    """0/negative/garbage are not parallelism — the serial default wins."""
    monkeypatch.setenv("CAPYBASE_BUILD_JOBS", raw)
    assert harness_jobs() == 1


# --- the clamp ------------------------------------------------------------

def test_clamp_overrides_every_jobs_token(monkeypatch):
    monkeypatch.delenv("CAPYBASE_BUILD_JOBS", raising=False)
    cases = [
        ("make -j12", "make -j1"),
        ("make -j 12", "make -j1"),
        # bare -j is make's UNLIMITED — worse than any -jN
        ("make -j", "make -j1"),
        ("cmake --build build -j4", "cmake --build build -j1"),
        ("make --jobs=12", "make -j1"),
        ("make --jobs 12", "make -j1"),
        # the R51 driver verbatim
        ("make -j12 CC='cc -std=gnu99' CFLAGS='-std=gnu99'",
         "make -j1 CC='cc -std=gnu99' CFLAGS='-std=gnu99'"),
    ]
    for cmd, want in cases:
        assert clamp_build_jobs(cmd) == want, cmd


def test_clamp_respects_launch_override(monkeypatch):
    monkeypatch.setenv("CAPYBASE_BUILD_JOBS", "4")
    assert clamp_build_jobs("make -j12") == "make -j4"


def test_clamp_noop_without_a_jobs_token(monkeypatch):
    """Serial commands (make defaults to one job) pass through byte-equal."""
    monkeypatch.delenv("CAPYBASE_BUILD_JOBS", raising=False)
    for cmd in ["cargo check", "make", "true", "",
                "./configure && make"]:
        assert clamp_build_jobs(cmd) == cmd, cmd


def test_clamp_never_eats_longer_tokens(monkeypatch):
    monkeypatch.delenv("CAPYBASE_BUILD_JOBS", raising=False)
    assert clamp_build_jobs("make -Dj12 --jobsfile=x") == \
        "make -Dj12 --jobsfile=x"


# --- the seats: _c_build_pair's every arm leaves through the clamp -------

def _make_tree(td: Path, *, configure: bool = False, cmake: bool = False,
               makefile: bool = False) -> Path:
    tree = td / "tree"
    tree.mkdir()
    if cmake:
        (tree / "CMakeLists.txt").write_text(
            "cmake_minimum_required(VERSION 3.5)\n")
    if configure:
        f = tree / "configure"
        f.write_text("#!/bin/sh\n")
        f.chmod(f.stat().st_mode | stat_mod.S_IXUSR)
    if makefile:
        (tree / "Makefile").write_text("all:\n\ttrue\n")
    return tree


def test_configure_arm_mints_harness_jobs(tmp_path, monkeypatch):
    """The sqlite-0126 arm: `make -j<cpu_count>` → `make -j1`."""
    monkeypatch.delenv("CAPYBASE_BUILD_JOBS", raising=False)
    tree = _make_tree(tmp_path, configure=True)
    prepare, build = resolve_c_build(tree, "sqlite-history", "")
    assert build == "make -j1", (prepare, build)


def test_configure_arm_respects_launch_override(tmp_path, monkeypatch):
    monkeypatch.setenv("CAPYBASE_BUILD_JOBS", "3")
    tree = _make_tree(tmp_path, configure=True)
    _, build = resolve_c_build(tree, "sqlite-history", "")
    assert build == "make -j3", build


def test_verified_map_flags_ride_parallelism_overridden(
        tmp_path, monkeypatch):
    """Redis's era-verified C18 stack stays verbatim — only its -j4 is
    overridden (the old family pin asserted the -j4 verbatim form; the
    R51-IC4 order supersedes: the harness owns parallelism, the era
    owns the flags)."""
    monkeypatch.delenv("CAPYBASE_BUILD_JOBS", raising=False)
    tree = _make_tree(tmp_path, makefile=True)
    _, build = resolve_c_build(tree, "redis-history",
                               C_PREPARE_COMMANDS["redis-history"])
    verified = C_BUILD_COMMANDS["redis-history"]
    assert build == clamp_build_jobs(verified)
    assert build.startswith("make -j1 ")
    for era_flag in ("gnu99", "MALLOC=libc"):
        assert era_flag in build, build


def test_clamp_is_placeholder_safe(monkeypatch):
    """RR46-03 (the negative-space pin law): a rewriting transform
    asserts the ABSENCE of the untouched residue — the old pin's
    substring asserts ('-j1' in / '-j12' not in) were BOTH TRUE on the
    mangled ``-j1{jobs}`` string, certifying a broken command as
    law-abiding. An unresolved template is the formatter's business:
    the clamp leaves it byte-identical."""
    monkeypatch.delenv("CAPYBASE_BUILD_JOBS", raising=False)
    for cmd in (
            "cmake -B build -S . && make -j{jobs} >/dev/null 2>&1",
            "make -j{jobs}", "./configure && make -j{jobs}"):
        assert clamp_build_jobs(cmd) == cmd, cmd


def test_cmake_prepare_jobs_template_clamped(tmp_path, monkeypatch):
    """A {jobs}-templated default prepare leaving the cmake arm is
    clamped too. PRODUCTION ORDER (the live driver formats the template
    at the {jobs} seat BEFORE resolve_c_build; the cmake arm returns
    default_prepare verbatim): the pin formats with harness_jobs() then
    resolves — no {jobs} residue (RR46-03's negative space), the
    resolved -j clamped to the harness's count."""
    monkeypatch.delenv("CAPYBASE_BUILD_JOBS", raising=False)
    tree = _make_tree(tmp_path, cmake=True)
    from corpus._realworld_build import harness_jobs
    templated = "cmake -B build -S . && make -j{jobs} >/dev/null 2>&1"
    prepare, build = resolve_c_build(
        tree, "x-history",
        templated.format(jobs=harness_jobs()))
    assert "{jobs}" not in prepare, (prepare, build)
    assert "-j1" in prepare and "-j12" not in prepare, (prepare, build)


# --- the live_eval consumption seats (AST law: no seat may unwrap) --------

def test_live_eval_seats_all_clamped():
    """Every C_BUILD_COMMANDS/C_TEST_COMMANDS consumption in the driver
    is wrapped in clamp_build_jobs, and the module mints no cpu_count
    parallelism (an unwrapped seat re-leaks -j4/-j12 verbatim)."""
    src = (REPO / "scripts" / "live_eval_realworld.py").read_text()
    tree = ast.parse(src)

    def _table_get(call: ast.Call) -> tuple[str, int] | None:
        if isinstance(call.func, ast.Attribute) and call.func.attr == "get" \
                and isinstance(call.func.value, ast.Name) \
                and call.func.value.id in ("C_BUILD_COMMANDS",
                                           "C_TEST_COMMANDS"):
            return (call.func.value.id, call.lineno)
        return None

    table_gets, clamped_gets = set(), set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        seat = _table_get(node)
        if seat:
            table_gets.add(seat)
        if isinstance(node.func, ast.Name) \
                and node.func.id == "clamp_build_jobs":
            for sub in ast.walk(node):
                sub_seat = _table_get(sub) if isinstance(sub, ast.Call) \
                    else None
                if sub_seat:
                    clamped_gets.add(sub_seat)
    assert table_gets, "the AST walk lost the table seats — fix the pin"
    leaked = table_gets - clamped_gets
    assert not leaked, f"unwrapped table consumption: {sorted(leaked)}"
    cpu_calls = [n for n in ast.walk(tree)
                 if isinstance(n, ast.Attribute) and n.attr == "cpu_count"]
    assert not cpu_calls, "a cpu_count parallelism mint returned to the driver"


# --- R51-IC3: the summary's verdict tallies --------------------------------

def _lerw():
    import importlib.util
    import sys
    name = "lerw_r51_fixes"
    spec = importlib.util.spec_from_file_location(
        name, REPO / "scripts" / "live_eval_realworld.py")
    m = importlib.util.module_from_spec(spec)
    sys.modules[name] = m
    try:
        spec.loader.exec_module(m)
    finally:
        sys.modules.pop(name, None)
    return m


def test_tally_bucket_unverified_and_timeout_are_not_divergence():
    """The R51 driver: sqlite-0126 printed 'ORACLE_DIVERGENT: 1 (sim <
    0.80 or marker/brace failure)' while its own row line said
    UNVERIFIED sim=1.00. The environment-could-not-judge verdicts get
    their OWN buckets — never the divergence count."""
    m = _lerw()
    assert m._tally_bucket("UNVERIFIED") == "unverified"
    assert m._tally_bucket("UNVERIFIED") != "wrong"
    assert m._tally_bucket("CASE_TIMEOUT") == "timeout"
    assert m._tally_bucket("CASE_TIMEOUT") != "wrong"
    # the rest of the vocabulary keeps its law (s27-72 folded in)
    assert m._tally_bucket("PASS") == "pass"
    assert m._tally_bucket("WORKING") == "working"
    assert m._tally_bucket("NEAR_MATCH") == "near"
    assert m._tally_bucket("ESCALATE") == "escalate"
    assert m._tally_bucket("ESCALATE_TOOLCHAIN") == "escalate"
    assert m._tally_bucket("GATE_UNAVAILABLE") == "gate"
    assert m._tally_bucket("ORACLE_DIVERGENT") == "wrong"
    assert m._tally_bucket("") == "wrong"  # the honest residual


def test_tally_seats_all_count_through_the_classifier():
    """No seat may grow its own elif chain back: BOTH loops (the
    isolated-child arm and the in-process arm) count via
    ``tally[_tally_bucket(verdict)] += 1``, and the headline prints
    read the dict — an unlisted verdict can no longer silently land in
    the divergence bucket at one seat but not the other."""
    import ast as _ast
    src = (REPO / "scripts" / "live_eval_realworld.py").read_text()
    tree = _ast.parse(src)
    classifier_calls = 0
    for node in _ast.walk(tree):
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Dict) \
                and any(isinstance(k, ast.Constant) and k.value == "unverified"
                        for k in node.value.keys if isinstance(k, ast.Constant)):
            assert isinstance(node.targets[0], ast.Name), \
                "the tally dict lost its name"
        if isinstance(node, ast.AugAssign) and isinstance(node.target, ast.Subscript):
            sl = node.target.slice
            if isinstance(sl, ast.Call) and isinstance(sl.func, ast.Name) \
                    and sl.func.id == "_tally_bucket":
                classifier_calls += 1
    assert classifier_calls == 2, \
        f"expected both loop seats, found {classifier_calls}"
    # the print lines exist and read the dict
    assert "UNVERIFIED:    {tally['unverified']}" in src
    assert "CASE_TIMEOUT:  {tally['timeout']}" in src
    # the old per-counter names are gone from CODE (comments may cite
    # the history; identifiers may not — no shadow chain to drift)
    names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
    for old in ("pass_ct", "working_ct", "near_ct", "escalate_ct",
                "gate_ct", "wrong_ct", "unverified_ct", "timeout_ct"):
        assert old not in names, old


def test_unverified_print_names_the_denominator_law():
    """The line tells the truth the old S28-161 comment lied about: the
    tooling has NO UNVERIFIED exclusion — the row rides the
    real-conflict denominator as unjudged."""
    src = (REPO / "scripts" / "live_eval_realworld.py").read_text()
    assert "rides the real-conflict" in src
    assert "no UNVERIFIED exclusion" in src


# --- R51-IC2: the stall-frame evidence door ---------------------------------

def test_lift_stall_frame_outcome():
    """The coherence verdict rides the row: LAST event wins, no event
    -> '' (the fork never ran)."""
    from types import SimpleNamespace as _NS
    m = _lerw()
    evs = [
        _NS(event_type="stall_frame_probe", payload={"side": "current"}),
        _NS(event_type="stall_coherence_decision",
            payload={"phase": "probe", "outcome": "neither_feasible",
                     "current": False, "replayed": False}),
    ]
    assert m._lift_stall_frame_outcome(evs) == "neither_feasible"
    assert m._lift_stall_frame_outcome([]) == ""
    assert m._lift_stall_frame_outcome(None) == ""
    assert m._lift_stall_frame_outcome(
        [_NS(event_type="tests_finished", payload={})]) == ""


def _r51_row(m, **over):
    """The TRIAL-R51 sqlite-0126 shape: escalated, marker-free,
    sim .9966, oracle probe None (IC-B's excused-sibling belt), the
    UNATTRIBUTED reason."""
    r = m.CaseResult(id="sqlite-history-0126", language="c",
                     dataset="sqlite-history")
    r.escalated = True
    r.marker_free = True
    r.compiles = True
    r.compiles_excused = "sibling_only"
    r.matches_oracle = 0.9966
    r.oracle_builds = None  # the probe read None through IC-B's belt
    # the real row's region divergence — ABOVE the identity bar, so the
    # S28-265 door declines and the stall-frame door is the one on trial
    r.region_divergence = 0.5897
    r.stall_frame_outcome = "neither_feasible"
    r.reason = ("pre-continue build failed with UNATTRIBUTED errors "
                "(no merged file blamed; the repair ladder declined)")
    for k, v in over.items():
        setattr(r, k, v)
    return r


def test_r51_shape_reads_gate_unavailable(monkeypatch):
    """THE R51 ROW through the chain: the session PROVED the gate
    uninformative (both pristine frames fail identically) and the
    runner's targeted build passed the conflict file — 'the
    environment's class' (GU), not 'could not judge' (UNVERIFIED)."""
    monkeypatch.setenv("CAPYBASE_UNVERIFIED_RELABEL", "1")
    m = _lerw()
    r = _r51_row(m)
    assert m._verdict_chain(r) == "GATE_UNAVAILABLE"
    assert "stall-frame both-infeasible" in r.reason
    assert "sibling-only" in r.reason


def test_stall_door_stays_tight(monkeypatch):
    """Every conjunct is load-bearing: without the stall evidence, or
    without the targeted-pass excuse, or below the S28-144 floor, or
    with markers left — the row keeps its UNVERIFIED/ESCALATE law
    (the door never launders a content failure)."""
    monkeypatch.setenv("CAPYBASE_UNVERIFIED_RELABEL", "1")
    m = _lerw()
    # no stall evidence -> S28-244 keeps it UNVERIFIED
    assert m._verdict_chain(_r51_row(m, stall_frame_outcome="")) == "UNVERIFIED"
    # the probes decided a frame WAS feasible -> not this class
    assert m._verdict_chain(
        _r51_row(m, stall_frame_outcome="current_feasible")) == "UNVERIFIED"
    # no targeted pass of the conflict file (the build failed, no
    # excuse) -> UNVERIFIED; (compiles_excused=None WITH compiles=True
    # is a genuinely passing build — the fresh-gate read's PASS there
    # is R43-IC1's own law, not this door's business)
    assert m._verdict_chain(
        _r51_row(m, compiles=False, compiles_excused=None)) == "UNVERIFIED"
    # below the near-match floor -> ESCALATE (no door catches it)
    assert m._verdict_chain(_r51_row(m, matches_oracle=0.5)) == "ESCALATE"
    # markers left -> the stall door declines (marker-free is a
    # conjunct); S28-244's own law (no marker conjunct) keeps the row
    # UNVERIFIED — the point is the STALL door did not fire for it
    r_mf = _r51_row(m, marker_free=False)
    assert m._verdict_chain(r_mf) == "UNVERIFIED"
    assert "stall-frame" not in r_mf.reason


def test_unverified_rows_ride_the_merge_denominator(tmp_path):
    """RR46-09: the behavioral witness the prose pin lacked — the
    R51-IC3 denominator law (UNVERIFIED rides as unjudged; the tooling
    has NO exclusion) driven through the REAL merge CLI: an
    UNVERIFIED-verdict row (terminal_reason OTHER) stays in the merged
    table AND the denominator; only the verdict-LESS row skips."""
    import importlib.util
    import subprocess
    import sys
    from types import SimpleNamespace
    m = _lerw()
    rows = [
        {"id": "pass-1", "language": "c", "dataset": "d1",
         "verdict": "PASS", "terminal_reason": ""},
        {"id": "unv-1", "language": "c", "dataset": "d1",
         "verdict": "UNVERIFIED", "terminal_reason": "OTHER"},
        {"id": "verdictless-1", "language": "c", "dataset": "d1",
         "verdict": "", "terminal_reason": ""},
    ]
    base = tmp_path / "base.json"
    layer = tmp_path / "layer.json"
    base.write_text(json.dumps(rows[:1]))
    layer.write_text(json.dumps(rows[1:]))
    out = tmp_path / "merged.json"
    r = subprocess.run(
        [sys.executable, str(REPO / "scripts" / "merge_harvest_tables.py"),
         "--base", str(base), "--layer", str(layer), "--out", str(out)],
        capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    merged = json.loads(out.read_text())
    ids = {row["id"] for row in merged}
    assert "unv-1" in ids          # UNVERIFIED stays — no exclusion
    assert "verdictless-1" not in ids   # the belt's skip
    assert "verdict-less layer rows skipped: 1" in r.stdout
    # the UNVERIFIED row RIDES the denominator: 1/2, not 1/1
    assert "real-conflict PASS: 1/2 = 50.0%" in r.stdout
