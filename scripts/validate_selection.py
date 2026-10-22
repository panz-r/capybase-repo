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
    _NoConflictError, _materialize_case, load_cases,
)


def probe(case, crate_source=None) -> tuple[str, str]:
    """('ok' | 'no_conflict' | 'error', detail)."""
    with tempfile.TemporaryDirectory(prefix="selval-") as td:
        repo = Path(td) / "r"
        repo.mkdir()
        try:
            _materialize_case(case, repo, crate_source=crate_source)
            return "ok", ""
        except _NoConflictError as exc:
            return "no_conflict", str(exc)[:120]
        except Exception as exc:  # noqa: BLE001 — the probe's own class
            return "error", f"{type(exc).__name__}: {exc}"[:120]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("selection", help="selection file, one case id per line")
    ap.add_argument("--rewrite", default=None,
                    help="write the validated (refusers-dropped) selection "
                         "to this path")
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
        verdict, detail = probe(cases[i])
        dt = time.monotonic() - t0
        mark = {"ok": "OK ", "no_conflict": "DROP",
                "error": "DROP"}[verdict]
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
