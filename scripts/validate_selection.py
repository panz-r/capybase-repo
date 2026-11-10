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


def probe(case, *, series: bool | None = None,
          oracle_build: bool = False,
          oracle_build_full: bool = False) -> tuple[str, str]:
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
            try:
                _materialize_case(
                    case, repo,
                    crate_source=_crate_source_for(case))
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
            if b is None:
                return "ok", f"oracle check skipped: {detail}"
            if b == "ok":
                return "ok", "oracle compiles at the stop"
            return "oracle_unbuildable", detail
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
    args = ap.parse_args()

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
            oracle_build_full=args.oracle_build_full)
        dt = time.monotonic() - t0
        mark = {"ok": "OK ", "no_conflict": "DROP",
                "error": "DROP",
                "oracle_unbuildable": "DROP"}[verdict]
        print(f"  {mark} {i:42s} {dt:5.1f}s {verdict}"
              + (f" — {detail}" if detail else ""))
        if verdict == "ok":
            ok.append(i)
        else:
            dropped.append((i, verdict, detail))
    print(f"\n{len(ok)} ok, {len(dropped)} dropped "
          f"(no_conflict/error — the SAFE_SKIP class, pre-filtered)")
    if args.rewrite:
        Path(args.rewrite).write_text("\n".join(ok) + "\n")
        print(f"validated selection -> {args.rewrite}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
