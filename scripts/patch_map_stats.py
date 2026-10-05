#!/usr/bin/env python
"""The patch-map shadow statistics (P7): fold retained sessions into
the arc's numbers.

Usage:
    python scripts/patch_map_stats.py <root> [<root> ...] [--json]

Roots are repo roots, candidates dirs, or direct session dirs —
anything containing retained `session/journal.jsonl` bundles. The
HEADLINE answers: of the commits git conflicts on, what percentage
had every edit mapped unambiguously BEFORE the conflict happened.
That number is the opportunity measurement — taken before any
transport implementation risk (Milestone 2 is gated on it).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from capybase.patch_map.stats import aggregate_roots


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("roots", nargs="+", type=Path,
                    help="repo roots / candidates dirs / session dirs")
    ap.add_argument("--json", action="store_true",
                    help="print the machine-readable form instead")
    args = ap.parse_args(argv)

    stats = aggregate_roots(args.roots)
    if args.json:
        print(json.dumps({
            "sessions_scanned": stats.sessions_scanned,
            "series_commits": stats.series_commits,
            "series_kinds": stats.series_kinds,
            "conflicts": stats.conflicts,
            "conflicts_unambiguous": stats.conflicts_unambiguous,
            "conflict_kinds": stats.conflict_kinds,
            "locatable_pct": stats.locatable_pct,
            "conflicts_fully_eligible": stats.conflicts_fully_eligible,
            "eligible_pct": stats.eligible_pct,
            "conflicts_eligibility_kinds": stats.conflicts_eligibility_kinds,
            "errors": stats.errors,
        }, indent=2))
    else:
        print(stats.summary())
    return 0


if __name__ == "__main__":
    sys.exit(main())
