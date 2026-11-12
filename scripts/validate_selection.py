#!/usr/bin/env python3
"""S31-D3 — the selection pre-filter (S30-244's registration).

"selection could pre-filter corpus non-cases via
materializes_as_conflict": a selected case that the harness's own
materialization refuses (git resolves the replay cleanly — the
redis-0001 SAFE_SKIP class) burns a trial slot to discover what a
seconds-long probe knows. This validator runs THE harness's
materialization (a temp repo, three commits, one rebase — no build, no
model, no scoring) for each selected id and reports the refusers, so
selections exclude them BEFORE the run.

Usage:
    python scripts/validate_selection.py SELECTION.txt [--rewrite OUT]
"""

from __future__ import annotations

import argparse
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from live_eval_realworld import (  # noqa: E402
    _NoConflictError, _crate_source_for, _materialize_case, load_cases,
)


def oracle_builds_at_stop(repo: Path, case) -> tuple[str | None, str]:
    """TRIAL-R43 IC13: does the HUMAN merge compile at this stop?

    ("ok", ""), ("fail", first-error) or (None, why-not-checked). The
    cheap honest oracle only: the file's own compile_commands entry
    (the unity-host fallback included) under the project's real flags.
    A stop whose oracle cannot compile is UNJUDGEABLE there — TRIAL-R43's
    duckdb-0127/0130 pair (one human merge, two cases) lack the merge's
    own non-conflict fix-up (the GetTokenizer declaration the human put
    in compiled_grammar.hpp INSIDE the merge commit), so every candidate
    fails the same gate the oracle fails. Cheap by design: no full
    builds at selection time (a stop with no entry reads None —
    inconclusive, not a pass).
    """
    path = (getattr(case, "conflict_path", "")
            or getattr(case, "path", ""))
    lang = getattr(case, "language", "")
    if not path or lang not in ("c", "cpp", "c++"):
        return None, "no cheap oracle for this language"
    text = getattr(case, "expected_resolved", "") or ""
    try:
        from capybase import verification as _V
        _V._COMPILE_COMMANDS_CACHE.clear()
        _V._UNITY_MAP_CACHE.clear()
        ran = _V._try_compile_commands(
            str(repo), path, text, lang)
    except Exception as exc:  # noqa: BLE001 — the screen never crashes
        return None, f"check error: {type(exc).__name__}"
    if ran is None:
        return None, "no compile_commands entry (inconclusive)"
    ok, msg = ran
    return ("ok", "") if ok else ("fail", msg[:140])


def oracle_builds_full(repo: Path, case) -> tuple[str | None, str]:
    """TRIAL-R46 IC16: the FULL honest oracle for C-family stops the
    cheap compile_commands check cannot see.

    The R43/R46 screens read "inconclusive" on 14 of 15 and 71 of 75
    draws — only cmake-with-compile_commands datasets get the cheap
    check, while php/sqlite/redis (autotools/make) never emit the file.
    But the screen's own materialization ALREADY PREPARED the tree
    (_materialize_conflict's C-family branch: the adaptive prepare, the
    era patches, the soft wall), so this reuses the RUN's own oracle
    probe — _oracle_builds writes expected_resolved into the tree and
    runs the targeted build the resolver itself faced, with the
    FU-PH15-2 pristine-side legs separating content-caused failures
    from the tree's own era class. ("ok", ""), ("oracle_unbuildable",
    first-diag) or (None, why-undecidable) — the same honesty contract
    as the cheap check; a stop whose oracle cannot compile is
    UNJUDGEABLE there and drops like the refusers.
    """
    from live_eval_realworld import (
        _LAST_C_BUILD_DIAG, _crate_source_for, _oracle_builds,
    )
    try:
        r = _oracle_builds(repo, case, _crate_source_for(case))
    except Exception as exc:  # noqa: BLE001 — the screen never crashes
        return None, f"probe error: {type(exc).__name__}"
    if r is True:
        return "ok", "oracle builds at the stop (full probe)"
    if r is False:
        return "oracle_unbuildable", (
            (_LAST_C_BUILD_DIAG.get(getattr(case, "id", "")) or "")
            [:140] or "targeted build failed")
    return None, "probe undecidable"


def tree_builds_at_all(repo: Path, case, crate_source) -> tuple[str | None, str]:
    """R54-IC1: does the TREE build under ANY resolution text?

    TRIAL-R54's duckdb-history-0149: the screen's seats ask only "does
    the ORACLE TEXT compile (its own TU)?" — the cheap seat is decisive
    on compile_commands datasets and never even reaches the full seat,
    and BOTH seats are oracle-text-scoped. The runtime's three-text
    toolchain probe asks the tree question BEFORE the session (all three
    texts fail the full gate identically, first-party, in non-conflict
    TUs → tree_unbuildable → INFRA_LOST, the resolver never consulted),
    so the class costs 56s at runtime but a whole trial slot — the case
    screened "ok 7.4s" and burned 1/15 of R54. This seat reuses the
    RUN's own probe verbatim (single-sourced, the IC16 precedent): the
    drop fires only on the probe's POSITIVE tree_unbuildable; a None
    probe (no gate), a skipped probe (prepare loop), or walled legs
    (rc=None disarms the arm by construction) read INCONCLUSIVE and the
    case is kept — the screen's honesty contract, never a blind drop.
    C-family only: the runtime's oracle-dead arm is C-family by law
    (rust's era class rides toolchain_dead, a different verdict), so a
    rust tree probe could never drop here and is not run.

    THE COLD-TREE ENVELOPE (the live smokes' law — three runs, three
    lessons): the runtime's probe legs ride warm corpus worktrees
    (~16s/leg); the screen's temp tree is COLD, and a cold build of a
    big tree cannot finish inside the runtime's 600s/900s walls — the
    walled leg reads rc=None, the arm disarms BY LAW (undecidable is
    not dead), and the seat keeps a tree it could have convicted
    (duckdb-0149 armed: legs current=None oracle=2 replayed=2 serial;
    current=2 oracle=None replayed=None after only the run wall was
    raised — the PHASE wall swallowed the cold legs mid-build). The
    screen is a ONE-SHOT build verifier with no model session and no
    majority repeats to bound, so the seat carries its own envelope:
    CAPYBASE_SCREEN_TREE_RUN_WALL / CAPYBASE_SCREEN_TREE_PHASE_WALL
    (defaults 1800s/5400s) raise the probe's walls for THIS call only,
    restored after. An explicit CAPYBASE_TOOLCHAIN_PROBE_* env pin
    keeps absolute precedence (the operator pinned the runtime's walls;
    the screen respects the pin), and the parallel-build invitation
    stands: CAPYBASE_BUILD_JOBS for the screen's one-shot (the serial
    law is a model-session OOM law, not a build-correctness law).
    """
    import os
    import live_eval_realworld as _lerw
    from live_eval_realworld import _toolchain_era_probe

    def _screen_wall(env_pin: str, screen_env: str, default: int) -> int:
        if env_pin in os.environ:  # the operator's runtime pin wins
            return int(os.environ[env_pin])
        return max(default, int(os.environ.get(screen_env, str(default))))

    _walls = (
        _screen_wall("CAPYBASE_TOOLCHAIN_PROBE_RUN_WALL",
                     "CAPYBASE_SCREEN_TREE_RUN_WALL", 1800),
        _screen_wall("CAPYBASE_TOOLCHAIN_PROBE_PHASE_WALL",
                     "CAPYBASE_SCREEN_TREE_PHASE_WALL", 5400),
    )
    _saved_walls = (_lerw._TOOLCHAIN_PROBE_RUN_WALL,
                    _lerw._TOOLCHAIN_PROBE_PHASE_WALL)
    _lerw._TOOLCHAIN_PROBE_RUN_WALL, \
        _lerw._TOOLCHAIN_PROBE_PHASE_WALL = _walls
    try:
        probe = _toolchain_era_probe(
            repo, case, has_crate=crate_source is not None)
    except Exception as exc:  # noqa: BLE001 — the screen never crashes
        return None, f"probe error: {type(exc).__name__}"
    finally:
        _lerw._TOOLCHAIN_PROBE_RUN_WALL, \
            _lerw._TOOLCHAIN_PROBE_PHASE_WALL = _saved_walls
    if probe is None:
        return None, "no usable gate"
    if probe.get("skipped"):
        return None, f"probe skipped: {probe.get('skipped')}"
    if probe.get("tree_unbuildable"):
        keys = "; ".join(probe.get("unbuildable_keys") or [])[:100]
        return ("tree_unbuildable",
                keys or "all three texts fail the gate identically "
                        "(first-party, non-conflict TUs)")
    _legs = ", ".join(
        f"{k}={p.get('rc')}"
        + (f" [{' '.join((p.get('cc_keys') or [])[:2])}]"
           if p.get("cc_keys") else "")
        for k, p in sorted((probe.get("probes") or {}).items()))
    if _legs and all(
            p.get("rc") == 0
            for p in (probe.get("probes") or {}).values()):
        return "ok", "all three texts build"
    # the decline names its legs (rc None = walled — undecidable, kept;
    # mixed rcs = content-dependent failures, the case still runs)
    return "ok", (f"tree kept: probe declined the unbuildable class "
                  f"(legs {_legs})" if _legs else
                  "tree kept: probe declined the unbuildable class")


def probe(case, *, series: bool | None = None,
          oracle_build: bool = False,
          oracle_build_full: bool = False,
          tree_build: bool = False) -> tuple[str, str]:
    """('ok' | 'no_conflict' | 'error', detail).

    THE REVIEW CATCH: the probe must MIRROR the run's materialization —
    the external-datasets clone via _crate_source_for (the run's source)
    and the series arming the runs use. ``series=None`` inherits the
    current CAPYBASE_SERIES_MATERIALIZATION env (whatever arming the
    real run will use); True/False forces it for the probe's duration.
    """
    import os
    prev = os.environ.get("CAPYBASE_SERIES_MATERIALIZATION")
    if series is not None:
        os.environ["CAPYBASE_SERIES_MATERIALIZATION"] = (
            "1" if series else "")
    try:
        with tempfile.TemporaryDirectory(prefix="selval-") as td:
            repo = Path(td) / "r"
            repo.mkdir()
            _crate = _crate_source_for(case)
            try:
                _materialize_case(
                    case, repo,
                    crate_source=_crate)
            except _NoConflictError as exc:
                return "no_conflict", str(exc)[:120]
            except Exception as exc:  # noqa: BLE001 — the probe's class
                return "error", f"{type(exc).__name__}: {exc}"[:120]
            if not oracle_build:
                return "ok", ""
            b, detail = oracle_builds_at_stop(repo, case)
            # IC16: the cheap check's inconclusive is not the end — for
            # C-family stops the materialized tree is ALREADY PREPARED,
            # and the run's own oracle probe (the targeted build) sees
            # what compile_commands never will (autotools/make trees).
            if (b is None and oracle_build_full
                    and getattr(case, "language", "") in ("c", "cpp", "c++")):
                b, detail = oracle_builds_full(repo, case)
            if b is not None and b != "ok":
                return "oracle_unbuildable", detail
            # R54-IC1: the tree question — an oracle text that compiles
            # (or a skipped oracle check) still says NOTHING about the
            # full gate's tree health. Only a case the screen would
            # otherwise KEEP pays the three-probe cost (a dropping case
            # already dropped); C-family only (the runtime arm's law).
            _tree_detail = ""
            if (tree_build and b in (None, "ok")
                    and getattr(case, "language", "")
                    in ("c", "cpp", "c++")):
                t, tdetail = tree_builds_at_all(repo, case, _crate)
                if t == "tree_unbuildable":
                    return "tree_unbuildable", tdetail
                if t == "ok":
                    _tree_detail = tdetail
            if b is None:
                return "ok", f"oracle check skipped: {detail}"
            if _tree_detail:
                return "ok", f"oracle compiles at the stop; {_tree_detail}"
            return "ok", "oracle compiles at the stop"
    finally:
        if series is not None:
            if prev is None:
                os.environ.pop("CAPYBASE_SERIES_MATERIALIZATION", None)
            else:
                os.environ["CAPYBASE_SERIES_MATERIALIZATION"] = prev


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("selection", help="selection file, one case id per line")
    ap.add_argument("--rewrite", default=None,
                    help="write the validated (refusers-dropped) selection "
                         "to this path")
    ap.add_argument("--series", dest="series", default=None,
                    action="store_const", const=True,
                    help="arm CAPYBASE_SERIES_MATERIALIZATION for the probe "
                         "(mirror an armed run); default inherits the env")
    ap.add_argument("--no-series", dest="series",
                    action="store_const", const=False,
                    help="disarm the series path for the probe")
    ap.add_argument("--oracle-build", action="store_true",
                    help="also compile the HUMAN merge at each stop "
                         "(the cheap honest oracle: the file's own "
                         "compile_commands entry); a stop whose oracle "
                         "cannot compile is unjudgeable there "
                         "(TRIAL-R43's duckdb-0127/0130 class) and is "
                         "dropped like the refusers")
    ap.add_argument("--oracle-build-full", action="store_true",
                    help="when the cheap oracle reads inconclusive on a "
                         "C-family stop, run the RUN's own oracle probe "
                         "(the targeted tree build on expected_resolved "
                         "— the tree is already prepared by the screen's "
                         "materialization); widens the unjudgeable-stop "
                         "screen beyond compile_commands datasets "
                         "(TRIAL-R46 IC16: php/sqlite/redis-class trees)")
    ap.add_argument("--tree-build", action="store_true",
                    help="for C-family stops the screen would KEEP, run "
                         "the RUN's own three-text toolchain probe and "
                         "drop the oracle-dead tree class at selection "
                         "(TRIAL-R54 IC1: duckdb-0149 screened 'oracle "
                         "compiles' in 7.4s while the runtime's probe "
                         "read the tree unbuildable in 48.1s — both "
                         "oracle seats are text-scoped and never ask "
                         "whether the TREE builds; such a case burns a "
                         "trial slot to mint INFRA_LOST); implies "
                         "--oracle-build (the layered-seat contract). "
                         "The screen's tree is COLD: the seat carries "
                         "its own one-shot walls (CAPYBASE_SCREEN_TREE_"
                         "RUN_WALL/PHASE_WALL, 1800s/5400s — an "
                         "explicit CAPYBASE_TOOLCHAIN_PROBE_* pin wins); "
                         "arm CAPYBASE_BUILD_JOBS for the cold big-tree "
                         "first leg or it walls serially")
    args = ap.parse_args()
    if args.tree_build and not args.oracle_build:
        # the layered-seat contract: the tree seat asks its question
        # about stops the screen would KEEP — the keep/drop context
        # only exists under the oracle path, so the flag implies its
        # parent rather than running dark (the IC16 precedent's shape)
        args.oracle_build = True

    # R54-IC1 (the arming banner): every screen to date ran with the
    # series flag UNARMED while the trials ran ARMED — the screen's
    # trees carried the merge-tree baseline (the human's fixups
    # PRESENT) where the runs' armed fallback strips them (S30-233's
    # pre-merge baseline), so "oracle compiles at the stop" answered a
    # question the run never asks (TRIAL-R54's duckdb-0149: screen ok
    # on the unarmed tree, runtime INFRA_LOST on the armed one). The
    # screen still inherits the env by contract; it now SAYS which
    # arming it is mirroring so a mismatched invocation is visible.
    import os as _os
    _armed = bool(_os.environ.get("CAPYBASE_SERIES_MATERIALIZATION"))
    if args.series is None:
        print(f"[arming] series materialization: "
              f"{'ARMED (env)' if _armed else 'unarmed (env unset)'}"
              f" — pass --series to mirror an armed run")

    ids = [ln.strip() for ln
           in Path(args.selection).read_text().splitlines() if ln.strip()]
    cases = {c.id: c for c in load_cases(case_ids=ids)}
    missing = [i for i in ids if i not in cases]
    if missing:
        print(f"!! {len(missing)} ids not in corpus: {missing[:5]}",
              file=sys.stderr)
    ok: list[str] = []
    dropped: list[tuple[str, str, str]] = []
    for i in ids:
        if i not in cases:
            continue
        t0 = time.monotonic()
        verdict, detail = probe(
            cases[i], series=args.series,
            oracle_build=args.oracle_build,
            oracle_build_full=args.oracle_build_full,
            tree_build=args.tree_build)
        dt = time.monotonic() - t0
        mark = {"ok": "OK ", "no_conflict": "DROP",
                "error": "DROP",
                "oracle_unbuildable": "DROP",
                "tree_unbuildable": "DROP"}[verdict]
        print(f"  {mark} {i:42s} {dt:5.1f}s {verdict}"
              + (f" — {detail}" if detail else ""))
        if verdict == "ok":
            ok.append(i)
        else:
            dropped.append((i, verdict, detail))
    print(f"\n{len(ok)} ok, {len(dropped)} dropped "
          f"(no_conflict/error — the SAFE_SKIP class, pre-filtered; "
          f"oracle/tree_unbuildable — the unjudgeable-stop class)")
    if args.rewrite:
        Path(args.rewrite).write_text("\n".join(ok) + "\n")
        print(f"validated selection -> {args.rewrite}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
