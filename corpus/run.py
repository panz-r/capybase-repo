#!/usr/bin/env python
"""The corpus suite's own runner (NO pytest — user directive).

Drives the corpus checks (marker parse, marker-free oracle, per-language
verifier verdicts) as a plain Python program with its own loop, its own
reporting, and its own exit contract. pytest is for unit tests that need
nothing external; the corpus suite fetches gigabytes and runs real
toolchains — it gets its own execution model, as intended.

Usage:
    .venv/bin/python corpus/run.py            # everything present
    .venv/bin/python corpus/run.py python     # only the Python subset
    .venv/bin/python corpus/run.py rust       # only the cargo-worktree subset
"""
from __future__ import annotations

import sys
import tempfile
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from corpus.realworld_loader import load_realworld_cases  # noqa: E402

#: Where the checks that need a root for their scratch take it. /tmp is RAM on
#: the machine this runs on; every default a script takes lives on disk.
CHECKS_SCRATCH = Path("/var/tmp")


def _run_check(fn, case, *args) -> tuple[str, str]:
    """-> ("pass"|"skip"|"fail", message)."""
    from corpus.checks import _Skip
    try:
        r = fn(case, *args)
        if isinstance(r, _Skip):
            return ("skip", r.reason)
        return ("pass", "")
    except AssertionError as exc:
        return "fail", str(exc)[:200]
    except Exception:  # noqa: BLE001 — corpus checks report, never crash the loop
        return "fail", traceback.format_exc(limit=2)[-300:]


def _run_build_pool(items, max_workers: int = 2):
    """Run (name, fn, case) toolchain checks in a bounded thread pool.

    DEF-2: real builds (worktree + configure + make / cargo, 600s timeouts)
    must not run unbounded — concurrent full builds risk OOM (the pytest-era
    serial_build cap existed for exactly this). Two workers balance wall
    time against memory; the checks' own Python is trivial under the GIL —
    the concurrency is in the compiler/cargo subprocesses. Concurrent
    ``git worktree add`` on one clone is safe (unique mkdtemp names, 8/8
    race-test on sqlite-history).
    """
    from concurrent.futures import ThreadPoolExecutor, as_completed

    from corpus.checks import _Skip
    results = []
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        futures = {pool.submit(fn, case, CHECKS_SCRATCH): name
                   for name, fn, case in items}
        for fut in as_completed(futures):
            name = futures[fut]
            try:
                r = fut.result()
                if isinstance(r, _Skip):
                    results.append((name, ("skip", r.reason)))
                else:
                    results.append((name, ("pass", "")))
            except AssertionError as exc:
                results.append((name, ("fail", str(exc)[:200])))
            except Exception:  # noqa: BLE001
                results.append((name, ("fail",
                                       traceback.format_exc(limit=2)[-300:])))
    return results


def _prune_orphan_worktrees() -> int:
    """RR47-03: RR46-27's wiring called ``cleanup_orphan_worktrees()``
    with ZERO args — TypeError on every session start, laundered by
    the bare ``except: pass``: the promised pruning was exactly as
    dead as before the "wiring", now invisibly (the except that was
    supposed to keep pruning from blocking a run also erased the
    evidence that it never ran). The fix walks the CORPUS registry's
    EXISTING clones (the same three roots _clone_for consults,
    registry order) and prunes each, best-effort; the except NAMES
    itself now — a silent pass is how the dead call survived a review.
    """
    removed = 0
    _scripts = str(Path(__file__).resolve().parent.parent / "scripts")
    _inserted = _scripts not in sys.path
    try:
        if _inserted:
            sys.path.insert(0, _scripts)
        from live_eval_scenarios import CLONES_NEW
        from corpus._realworld_cargo import cleanup_orphan_worktrees
        from corpus.rebase_scenario_loader import (
            EXTERNAL_DIR, _GIT_HISTORY_CLONE_SUBDIR)
        roots = (EXTERNAL_DIR,
                 Path(__file__).resolve().parent.parent
                 / "external-datasets",
                 CLONES_NEW)
        for subdir in _GIT_HISTORY_CLONE_SUBDIR.values():
            for root in roots:
                clone = root / subdir
                if clone.exists():
                    removed += cleanup_orphan_worktrees(clone)
                    break
    except Exception as exc:  # noqa: BLE001 — pruning never blocks a run
        print(f"[prune] skipped: {type(exc).__name__}: {str(exc)[:120]}")
    finally:
        if _inserted:
            # RR48-13: the insert is restored — sys.path[0] pollution
            # across the corpus run
            sys.path.remove(_scripts)
    return removed


def main() -> int:
    # RR46-27: the promised session-start pruning — Ctrl-C during the
    # 2-worker build pool accumulated orphan worktrees under /tmp (the
    # docstring promised cleanup_orphan_worktrees "at the next session
    # start"; no caller existed). Best-effort, rc-ignored.
    _removed = _prune_orphan_worktrees()
    if _removed:
        print(f"[prune] removed {_removed} orphan worktree(s)")
    subset = sys.argv[1] if len(sys.argv) > 1 else "all"
    if subset == "scenarios":
        # scenario-only run: skip the realworld-case dispatch entirely
        cases = []
    else:
        cases = load_realworld_cases()
        if subset != "all":
            cases = [c for c in cases if c.language == subset]
    print(f"corpus: {len(cases)} cases ({subset})")
    # RR46-23: the early return must respect the SUBSET's own data
    # sources — `sessions` never populates `cases` (no realworld case
    # has language "sessions"), so the old gate fired first and the
    # natural invocation was a green no-op pointing at the WRONG
    # fetcher. Each subset's emptiness is judged against its own
    # loader, with its own fetcher named.
    if subset in ("sessions", "python", "all"):
        from corpus.session_loader import load_session_cases
        _sess = load_session_cases()
    else:
        _sess = []
    if not cases and subset not in ("scenarios", "sessions"):
        if subset in ("python", "all") and _sess:
            pass  # sessions are present — not "no data"
        else:
            print("no data present — fetch via "
                  "scripts/fetch_mergeconflict_datasets.py (corpus/README.md)")
            return 0
    if subset == "sessions" and not _sess:
        print("no session data present — export via "
              "scripts/export-session-testdata.py (corpus/README.md)")
        return 0
    # RR48-26: the scenarios subset's own no-data posture — the other
    # seats NAME their fetch-first refusal; this one was a bare green
    # no-op ("corpus: 0 cases (scenarios)", exit 0, silent)
    if subset == "scenarios":
        from corpus.rebase_scenario_loader import SCENARIO_DIR
        if not any(SCENARIO_DIR.glob("*.json")):
            print("no scenario data present — mine via "
                  "scripts/mine_rebase_scenarios.py (the clones must "
                  "exist under the registry's roots)")
            return 0

    from corpus import checks
    failures: list[tuple[str, str]] = []
    ran = skipped = 0

    # DEF-2: toolchain checks (real builds in worktrees) are collected and
    # run at the end in a bounded pool; everything else runs inline (fast,
    # no subprocesses). Names must match checks.py's checks_for /
    # scenario_checks_for yields.
    build_names = {"build_verdict", "cargo_verdict", "tip_build", "tip_cargo"}
    build_items: list[tuple[str, object, object]] = []
    # S28-94: skips carry reasons — the census prints at the end so false
    # skips (the axum toolchain class) are auditable instead of invisible.
    from collections import Counter as _Counter
    skip_reasons: "_Counter[str]" = _Counter()

    def record(status_msg: tuple[str, str], name: str):
        nonlocal ran, skipped
        status, msg = status_msg
        if status == "skip":
            skipped += 1
            skip_reasons[msg or "unspecified"] += 1
            return
        ran += 1
        if status == "fail":
            failures.append((name, msg))

    # Session cases (extracted-testdata/sessions — no clones needed)
    from corpus.session_loader import load_session_cases
    session_cases = _sess if subset in ("sessions", "python", "all") \
        else load_session_cases()
    if subset in ("all", "python", "sessions"):
        sess_fns = [
            ("marker_parses", checks.check_session_marker_parses),
            ("sides_round_trip", checks.check_session_sides_round_trip),
            ("merge_marker_free", checks.check_session_resolution_marker_free),
            ("floor_engages", checks.check_session_python_floor_engages),
            ("placeholder_honest", checks.check_session_placeholder_flag_honest),
        ]
        print(f"corpus: {len(session_cases)} session cases")
        with tempfile.TemporaryDirectory(prefix="corpus-run-") as td:
            for case in session_cases:
                for name, fn in sess_fns:
                    record(_run_check(fn, case, Path(td)), f"{case.id}:{name}")

    # Rebase scenarios (mined multi-commit history; clones needed)
    scenarios: list = []   # RR47-28: the zero-coverage guard reads it
    if subset in ("all", "scenarios", "rust", "c"):
        # RR46-24: the blanket except is GONE — the loader itself now
        # counts-and-names malformed files (fail-closed like its
        # siblings; the swallow made a loader regression read as "no
        # mined data" — silent green with zero scenario coverage)
        from corpus.rebase_scenario_loader import load_rebase_scenarios
        scenarios = load_rebase_scenarios()
        if scenarios:
            print(f"corpus: {len(scenarios)} rebase scenarios")
            for scenario in scenarios:
                for name, fn in checks.scenario_checks_for(scenario):
                    if name in build_names:
                        build_items.append((f"{scenario.id}:{name}", fn, scenario))
                    else:
                        record(_run_check(fn, scenario, CHECKS_SCRATCH),
                               f"{scenario.id}:{name}")

    with tempfile.TemporaryDirectory(prefix="corpus-run-") as td:
        for i, case in enumerate(cases, 1):
            for name, fn in checks.checks_for(case):
                if name in build_names:
                    build_items.append((f"{case.id}:{name}", fn, case))
                    continue
                record(_run_check(fn, case, Path(td)), f"{case.id}:{name}")
            if i % 200 == 0:
                print(f"  ... {i}/{len(cases)} ({len(failures)} failures so far)")

    if build_items:
        print(f"  build pool: {len(build_items)} toolchain checks (2 workers)")
        for name, (status, msg) in _run_build_pool(build_items):
            record((status, msg), name)

    print(f"\ncorpus: {ran} checks ran, {skipped} skipped, "
          f"{len(failures)} failures")
    # RR47-28 (RR46-56's law at the corpus seat): a subset whose every
    # check skipped measured NOTHING — the skips are named below, but
    # the zero-coverage run still read GREEN (exit 0)
    if ran == 0 and skipped:
        print("corpus: every check skipped — nothing measured, exiting 1")
        return 1
    # RR47-28's scenarios shape (caught in the review pass): every
    # scenario FILE malformed — the loader names its skips but the
    # run still exited green with zero coverage
    if (ran == 0 and subset in ("all", "scenarios", "rust", "c")
            and not scenarios):
        from corpus.rebase_scenario_loader import SCENARIO_DIR
        if any(SCENARIO_DIR.glob("*.json")):
            print("corpus: every scenario file skipped by the loader "
                  "(malformed — names above) — nothing measured, "
                  "exiting 1")
            return 1
    if skip_reasons:
        print("skip census (reason -> count):")
        for reason, n in skip_reasons.most_common():
            print(f"  {n:5d}  {reason}")
    for name, msg in failures[:20]:
        print(f"  FAIL {name}: {msg}")
    if len(failures) > 20:
        print(f"  ... and {len(failures) - 20} more")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
