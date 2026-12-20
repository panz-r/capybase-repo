"""FU-RR45R-e — the prepare-phase soft wall + the loop verdict class.

The registered follow-up (the php configure re-exec class, era-wide n=5):
php-0014/0045/0094 all died CASE_TIMEOUT with `phase=prepare (2298s in
phase)` — the era's configure RE-EXEC loop consumed the whole case wall
PRE-SESSION, the model never consulted, and the rows read as generic
timeouts. The S30-240 doctrine (unbounded prepare — a hard cap at
180s/300s POISONED legit long chains) stays; the SOFT WALL sits 2.5-3x
above every recorded legit chain (clickhouse cmake >180s, php
buildconf+configure >300s) and far below the diseased class. On the
wall: the prepare is killed, the S30-240 gate fallback runs the session
with the per-unit syntax gate, and the row carries the loop_killed /
prepare_loop markers — the class becomes census-readable and the case
is TRIED instead of dying pre-session.
"""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path


def _load_module(env=None):
    import os
    if env:
        old = {k: os.environ.get(k) for k in env}
        os.environ.update(env)
    try:
        name = f"live_eval_prep_wall_{len(sys.modules)}"
        spec = importlib.util.spec_from_file_location(
            name,
            Path(__file__).resolve().parent.parent / "scripts"
            / "live_eval_realworld.py")
        mod = importlib.util.module_from_spec(spec)
        sys.modules[name] = mod
        spec.loader.exec_module(mod)
        return mod
    finally:
        if env:
            import os
            for k, v in old.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v


def test_soft_wall_default_and_env_override():
    """The budget: 900s by default (2.5-3x the slowest recorded legit
    chain, far under the 2298s diseased class), env-overridable via
    CAPYBASE_PREPARE_SOFT_WALL (the PASS_THRESHOLD precedent)."""
    mod = _load_module()
    assert mod._PREPARE_SOFT_WALL == 900
    mod2 = _load_module(env={"CAPYBASE_PREPARE_SOFT_WALL": "4321"})
    assert mod2._PREPARE_SOFT_WALL == 4321


def test_prepare_call_is_bounded_by_the_soft_wall():
    """WIRING (the F-01/F-24 getsource precedent): the S30-240 prepare
    call is bounded by the soft wall — never `timeout=None` again (the
    three php rows died with 2298 of 2300 wall-seconds in prepare)."""
    mod = _load_module()
    src = Path(mod.__file__).read_text()
    assert "timeout=_PREPARE_SOFT_WALL)" in src, (
        "the prepare run must pass the soft wall")
    # the S30-240 unbounded form is gone from the prepare site
    assert "proc = _run_shell_tree(prepare, cwd=str(repo),\n" \
           "                                       timeout=None)" not in src


def test_loop_killed_marker_and_row_stamp_wired():
    """WIRING: the TimeoutExpired path records loop_killed + the wall
    (the census class marker, distinguishable from a genuine configure
    ERROR — the S28-363 law), and the classify path stamps
    prepare_loop on EVERY row (the php shapes are non-C; the C-only
    prepare_failed consumption would leave them invisible)."""
    mod = _load_module()
    src = Path(mod.__file__).read_text()
    assert '"loop_killed": _loop_killed' in src
    assert '"soft_wall_s": _PREPARE_SOFT_WALL' in src
    assert 'rec["prepare_loop"] = True' in src


def test_the_wall_kill_is_reachable_through_the_module_runner():
    """The kill path is real: the module's own tree-runner raises
    TimeoutExpired at the wall (a 3s sleeper under a 1s wall)."""
    import tempfile
    mod = _load_module()
    with tempfile.TemporaryDirectory() as td:
        try:
            mod._run_shell_tree("sleep 3", cwd=td, timeout=1)
        except subprocess.TimeoutExpired:
            pass
        else:
            raise AssertionError("the soft-wall kill path is unreachable")


def test_prepare_loop_rides_the_trial_row_at_the_choke_point():
    """R-e-REVIEW + VALIDATION-RUN REVIEW (php-0014, live): the marker
    first rode _classify_case's rec (a DIFFERENT artifact than the
    CaseResult rows), then _stamp_row — but _stamp_row runs at
    CONSTRUCTION, when its facts are final, while loop_killed lands in
    _PREPARE_DIAG only DURING execution: the validation run fired the
    wall (the log printed it) with prepare_loop=False on the row. The
    field is now owned by _stamp_prepare_loop, called by the
    _execute_case wrapper AFTER the row exists — every exit (worker row,
    timeout row, no-result fallback, repeats) passes through it."""
    mod = _load_module()
    # construction CANNOT see the diag — even when it is already set
    # (the pre-fix law, live-disproved: the stamp raced the prepare)
    mod._PREPARE_DIAG["case-x"] = {"loop_killed": True, "timed_out": True}
    res = mod.CaseResult(id="case-x", language="c", dataset="php-history")
    out = mod._stamp_row(res)
    assert out.prepare_loop is False
    # the post-execution read is the honest one
    mod._stamp_prepare_loop(out)
    assert out.prepare_loop is True
    clean = mod._stamp_prepare_loop(mod.CaseResult(
        id="case-y", language="c", dataset="php-history"))
    assert clean.prepare_loop is False
    # WIRING: the choke point exists and every row passes through it. The
    # execution seat hands the stamp to the registration that reads the
    # cgroup's OOM counter around the case; the registration stamps
    # whatever row the case returned, before any return of it.
    src = Path(mod.__file__).read_text()
    assert "def _execute_case_once()" in src
    _exec = src.split("def _execute_case() -> CaseResult:", 1)[1].split(
        "def _verdict_for", 1)[0]
    assert "stamp=_stamp_prepare_loop" in _exec
    assert "_execute_case_once()" not in _exec, (
        "the case runs through the registration, and nowhere else")
    _reg = src.split("def _with_oom_registration(", 1)[1].split("\ndef ", 1)[0]
    assert _reg.index("row = run()") < _reg.index("stamp(row)") < _reg.index(
        "return row")
    _row_fn = src.split("def _stamp_row", 1)[1].split(
        "def _stamp_prepare_loop", 1)[0]
    assert "res.prepare_loop" not in _row_fn, (
        "no construction-site may read the diag (the timing race)")
    # the rehydration path: a prior row carrying the field loads back
    fields = mod.CaseResult.__dataclass_fields__
    assert "prepare_loop" in fields
    row = {"id": "case-x", "language": "c", "dataset": "php-history",
           "prepare_loop": True}
    back = mod.CaseResult(**{k: v for k, v in row.items()
                             if k in fields})
    assert back.prepare_loop is True
