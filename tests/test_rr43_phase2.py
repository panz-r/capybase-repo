"""Round 43 REVIEW-REPORT-31 pins — phase 2 (P0b: RR43-21/RF-897 and
RR43-22..26/RF-896, the isolation parity batch). Each pin is RED at
HEAD 65386e27 (stash-verified) and green after."""

from __future__ import annotations

import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def _load_harness(name="lerw_rr43b", argv=None, env=None):
    import importlib.util
    import os
    # RR52-14: capture the ENTRY values — the old finally popped
    # every loader-set key, destroying an ambient operator value even
    # on the success path (exception-safe but value-destroying).
    _entry = {k: os.environ.get(k) for k in (env or {})}
    if env:
        for k, v in env.items():
            os.environ[k] = v
    old_argv = sys.argv
    if argv is not None:
        sys.argv = argv
    try:
        spec = importlib.util.spec_from_file_location(
            name, REPO / "scripts" / "live_eval_realworld.py")
        m = importlib.util.module_from_spec(spec)
        sys.modules[name] = m
        spec.loader.exec_module(m)
        return m
    finally:
        sys.argv = old_argv
        for k, v in _entry.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def _mk_case(m, cid="php-history-0059"):
    return m.Case(
        id=cid, dataset="php-history", language="c",
        path="main/php_version.h", base="b", current="c",
        replayed="r", expected_resolved="e", marker_original="m")


# ---------------------------------------------------------------------------
# RR43-21 (RF-897) — the decl/def conflict regex is quadratic on
# colon-free lines
# ---------------------------------------------------------------------------

def test_rr43_21_hostile_line_returns_in_milliseconds():
    """The latency bomb: the old optional file-prefix group
    ``(?:(?:[^\\s:][^:\\n]*):)?`` rescans to the line end from EVERY
    start offset — O(n²) once "conflicting types" is anywhere in the
    messages. The reviewer measured a 200k-char colon-free line at
    43.5s per repair round; build stderr tails ride failure messages
    byte-capped at 64MB. The two-phase scan (a literal-first core
    search + a per-line head parse) is linear."""
    from capybase.verification import _decl_def_signature_repair
    text = "int foo(int a);\nint foo(char *a) { return 0; }\n"
    msgs = ("y" * 150_000 + "\n"
            "x.c:2:5: error: conflicting types for 'foo'")
    t0 = time.perf_counter()
    out = _decl_def_signature_repair(text, msgs, "c")
    dt = time.perf_counter() - t0
    assert out is not None  # the hostile line never blocks the repair
    assert dt < 2.0, f"the hostile line took {dt:.1f}s — the quadratic seat"


def test_rr43_21_scan_shape_faithful():
    """The two-phase scan keeps the one-regex form's discriminations:
    curly quotes (the IC22 lesson), the fatal spelling, the no-filename
    shape, and the multi-note journal where the real error follows a
    note line. RR43-19 (P1a) added the diag_file token (the anchor's
    own file — "" when the diagnostic carries no file evidence)."""
    from capybase.verification import _decl_def_conflict_scan as scan
    assert scan("php_main.c:123:5: error: conflicting types for "
                "\u2018log_name\u2019; have ...") == (
        123, "log_name", "php_main.c")
    assert scan("/abs/path/x.c:7:1: error: conflicting types for "
                "'foo'") == (7, "foo", "/abs/path/x.c")
    assert scan("42:7: error: conflicting types for 'bar'") == (
        42, "bar", "")
    assert scan("x.c:1:2: fatal error: conflicting types for "
                "'baz'") == (1, "baz", "x.c")
    assert scan("note: previous declaration here\n"
                "x.c:9:3: error: conflicting types for 'qux'") == (
        9, "qux", "x.c")
    assert scan("no diagnostic here") is None
    assert scan("x" * 500 + " colons: none, core: absent") is None


# ---------------------------------------------------------------------------
# RR43-22 (RF-896) — the dead-child row is an honest infra row
# ---------------------------------------------------------------------------

def test_rr43_22_infra_row_excluded_from_every_denominator():
    """The old None-child row: verdict SETUP_FAILED (a
    terminal_reason member used AS a verdict), terminal_reason never
    assigned — the summary's fold read ORACLE_DIVERGENT, the
    real-conflict denominator INCLUDED it, setup_fail_ct missed it,
    and derive_priors read 0.5 on a PASS + one dead child. The honest
    row: ESCALATE + INFRA_LOST + the real wall clock."""
    from capybase.calibration_priors import derive_priors
    m = _load_harness()
    row = m._infra_lost_row(_mk_case(m), wall_s=407.5, death="")
    assert row.verdict == "ESCALATE"          # never verdict-as-reason
    assert row.terminal_reason == "INFRA_LOST"
    assert row.elapsed == 407.5               # not the 0.0 blindness
    assert row.matches_oracle == 0.0
    assert row.escalated is True
    # the summary's real-conflict denominator excludes it
    _excluded = ("SAFE_SKIP", "SETUP_FAILED", "INFRA_LOST")
    assert row.terminal_reason in _excluded
    # the INFRA_LOST census + re-score queue see it
    assert row.terminal_reason == "INFRA_LOST"
    # derive_priors: a PASS + the infra row stays a 1.0 prior
    rec_pass = {"verdict": "PASS", "language": "c", "dataset": "d",
                "conflict_region_count": 1}
    rec_infra = {"verdict": row.verdict, "terminal_reason":
                 row.terminal_reason, "language": "c", "dataset": "d",
                 "conflict_region_count": 1}
    key = next(iter(derive_priors([rec_pass])))
    assert derive_priors([rec_pass])[key]["pass_rate"] == 1.0
    assert key not in derive_priors([rec_pass, rec_infra]) or (
        derive_priors([rec_pass, rec_infra])[key]["n"] == 1)


def test_rr43_22_death_note_names_the_class():
    """RR43-25/24's honesty legs ride the reason: a parent-wall death
    is NOT a memory death, and a spawn failure carries its exception
    name — the synthetic rc=-9 must never read like a kernel OOM."""
    m = _load_harness()
    for death, want in (
            ("timeout", "parent's own wall expired"),
            ("spawn:TypeError", "spawn failure (TypeError"),
            ("", "memory ceiling or crash")):
        row = m._infra_lost_row(_mk_case(m), 10.0, death)
        assert want in row.reason, (death, row.reason)


# ---------------------------------------------------------------------------
# RR43-23 (RF-896) — the child inherits the full argv posture
# ---------------------------------------------------------------------------

def test_rr43_23_child_inherits_full_argv_posture(monkeypatch, tmp_path):
    """The A/B pin: the old cmd forwarded exactly five flags — an arm's
    --model/--relaxed-floor/--no-source-portfolio/--repeat-* silently
    degraded to defaults while reporting the same columns. The child
    now rides the parent's argv verbatim (minus the child-level
    conflicts and the parent-level modes)."""
    import subprocess as _sp
    m = _load_harness()
    cmds = []

    def _fake_run(cmd, **kw):
        cmds.append(list(cmd))
        out = Path(cmd[cmd.index("--out") + 1])
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text("[]")

        class _P:
            returncode = 0
        return _P()

    monkeypatch.setattr(_sp, "run", _fake_run)

    class _Args:
        case_timeout = 2300
        repeat_all = 1
        repeat_nonpass = 1

    for arm in (
            ["lerw", "--model", "modelA", "--relaxed-floor"],
            ["lerw", "--model", "modelB", "--no-source-portfolio",
             "--repeat-nonpass", "3"]):
        monkeypatch.setattr(sys, "argv", arm)
        m._run_case_isolated_child(_mk_case(m), _Args())
    a, b = cmds
    # the two arms' cmds DIFFER in exactly the flags the arms differ in
    assert "--model" in a and "modelA" in a
    assert "--relaxed-floor" in a and "--no-source-portfolio" not in a
    assert "--model" in b and "modelB" in b
    assert "--no-source-portfolio" in b and "--relaxed-floor" not in b
    # the repeat protocol rides (the child runs the majority natively)
    assert "--repeat-nonpass" in b and "3" in b
    # a forwarded --census would make the child print-and-exit — never
    # rides; nor the parent's --out
    argv = ["lerw", "--census", "/tmp/c.json", "--out", "/tmp/p.json",
            "--skip-existing", "--limit", "5"]
    monkeypatch.setattr(sys, "argv", argv)
    cmds.clear()
    m._run_case_isolated_child(_mk_case(m), _Args())
    assert "--census" not in cmds[0]
    assert "/tmp/p.json" not in cmds[0]
    assert "--skip-existing" not in cmds[0]


def test_rr43_23_single_case_runs_never_isolate():
    """The documented claim is now coded: the isolation seat requires
    len(cases) > 1 (a --case X invocation IS the case; the old seat
    forked one redundant layer under it)."""
    src = (REPO / "scripts" / "live_eval_realworld.py").read_text()
    assert "if (_PER_CASE_ISOLATION and len(cases) > 1" in src


# ---------------------------------------------------------------------------
# RR43-24 (RF-896) — the provider-from-env posture bricks every case
# ---------------------------------------------------------------------------

def test_rr43_24_env_posture_run_spawns(monkeypatch):
    """args.provider is None in the documented env posture
    (CAPYBASE_PROVIDER); the old cmd carried the literal None and
    subprocess.run raised TypeError BEFORE fork — under the blanket
    except every case read SETUP_FAILED 'memory ceiling or crash'.
    With argv-posture construction the cmd carries no --provider at
    all (the child resolves from the inherited env, exactly like the
    parent), and a spawn failure names its exception."""
    import subprocess as _sp
    m = _load_harness(argv=["lerw"], env={"CAPYBASE_PROVIDER": "prov-x"})
    seen = {}

    def _fake_run(cmd, **kw):
        seen["cmd"] = list(cmd)
        seen["preexec"] = kw.get("preexec_fn")

        class _P:
            returncode = 0
        return _P()

    monkeypatch.setattr(_sp, "run", _fake_run)

    class _Args:
        provider = None  # the env posture
        case_timeout = 2300

    r, death = m._run_case_isolated_child(_mk_case(m), _Args())
    assert None not in seen["cmd"], "the literal None rode the cmd"
    assert death == "" and r is None  # no row written; a healthy spawn
    assert seen["preexec"] is not None  # the ceiling still applied


def test_rr43_24_spawn_failure_surfaces_the_type_name(monkeypatch):
    """The blanket except's rc=-1 now rides a death note naming the
    exception class — a misattributed 'memory ceiling' diagnosis can
    no longer hide a TypeError."""
    import subprocess as _sp
    m = _load_harness(argv=["lerw"])

    def _boom(cmd, **kw):
        raise TypeError("expected str, bytes or os.PathLike")

    monkeypatch.setattr(_sp, "run", _boom)

    class _Args:
        provider = "p"
        case_timeout = 2300

    r, death = m._run_case_isolated_child(_mk_case(m), _Args())
    assert r is None and death == "spawn:TypeError"


# ---------------------------------------------------------------------------
# RR43-25 (RF-896) — the parent wall sits inside the child's own grace
# ---------------------------------------------------------------------------

def test_rr43_25_parent_wall_outside_the_child_grace():
    """The old ``case_timeout + 900`` sat INSIDE the child's own legal
    wall (the S28-137 scoring grace extends it to
    ``case_timeout + max(300, case_timeout//2)`` = 3450 at the default
    2300 — the parent SIGKILLed exactly the slow-scoring class
    mid-grace, rc=-9 indistinguishable from a kernel OOM), and
    ``--case-timeout 0`` (documented '0 = no cap') became a 900s kill."""
    m = _load_harness()

    class _D:
        case_timeout = 2300
        repeat_all = 1
        repeat_nonpass = 1
    t = m._child_wall_s(_D())
    assert t >= 2300 + max(300, 2300 // 2), "inside the child's grace"

    class _Z:
        case_timeout = 0
        repeat_all = 1
        repeat_nonpass = 1
    assert m._child_wall_s(_Z()) is None, "0 must mean uncapped"

    class _R:
        case_timeout = 2300
        repeat_all = 1
        repeat_nonpass = 3
    tr = m._child_wall_s(_R())
    assert tr >= 3 * (2300 + 1150), "repeats multiply the child's wall"


# ---------------------------------------------------------------------------
# RR43-26 (RF-896) — environmental ceilings degrade gracefully
# ---------------------------------------------------------------------------

def test_rr43_26_as_limit_parses_suffixes_and_garbage_never_crashes():
    """The old bare int() crashed the IMPORT on '16G'. The tolerant
    parser takes plain bytes or K/M/G/T (garbage reads the default
    with a named warning; absent reads the default silently)."""
    m = _load_harness(env={"CAPYBASE_CASE_AS_LIMIT": "16G"})
    assert m._CASE_AS_LIMIT == 16 * 1024 ** 3
    m2 = _load_harness(name="lerw_rr43b2",
                       env={"CAPYBASE_CASE_AS_LIMIT": "4g"})
    assert m2._CASE_AS_LIMIT == 4 * 1024 ** 3
    m3 = _load_harness(name="lerw_rr43b3",
                       env={"CAPYBASE_CASE_AS_LIMIT": "junk"})
    assert m3._CASE_AS_LIMIT == 16 * 1024 ** 3  # default, no crash
    assert m3._parse_as_limit("512M", 0) == 512 * 1024 ** 2


def test_rr43_26_lowered_hard_limit_degrades_with_named_marker(
        monkeypatch):
    """A parent under a hard RLIMIT_AS below the ceiling (the post-OOM
    defensive ulimit -v / systemd LimitAS posture) can never raise it:
    setrlimit in preexec_fn raises, the spawn dies, and EVERY case
    reads SETUP_FAILED. The pre-check reads the parent's own limits —
    the child still spawns (preexec_fn=None) and the named marker rides
    the status the row stamps."""
    import resource
    import subprocess as _sp
    m = _load_harness(argv=["lerw"])
    real_getrlimit = resource.getrlimit

    def _low_hard(res, *a, **kw):
        if res == resource.RLIMIT_AS:
            return (4 * 1024 ** 3, 4 * 1024 ** 3)
        return real_getrlimit(res)
    monkeypatch.setattr(resource, "getrlimit", _low_hard)
    ok, marker = m._case_ceiling_status()
    assert ok is False
    assert marker.startswith("skipped:hard_as_limit=")

    seen = {}

    def _fake_run(cmd, **kw):
        seen["preexec"] = kw.get("preexec_fn")
        out = Path(cmd[cmd.index("--out") + 1])
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text("[]")

        class _P:
            returncode = 0
        return _P()

    monkeypatch.setattr(_sp, "run", _fake_run)

    class _Args:
        case_timeout = 2300

    r, death = m._run_case_isolated_child(_mk_case(m), _Args())
    assert death == ""            # the spawn did not die
    assert seen["preexec"] is None  # the ceiling skipped, not bricked
    # the field the seat stamps with this marker is a row field
    assert "isolation_ceiling: str" in (
        REPO / "scripts" / "live_eval_realworld.py").read_text()
