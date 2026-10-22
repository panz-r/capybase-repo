#!/usr/bin/env python3
"""S30-180's registered follow-up: THE BEYOND-MARKER CENSUS.

"the beyond-marker class (oracle edits outside all hunks) is measurable
across the corpus — count it before designing any mechanism for it."

Per case: the oracle's line edits BEYOND the hunks' vocabulary —
expected_resolved's nonblank lines that appear in NONE of the three
full-side line sets (base/current/replayed) are the oracle's own
additions; those sharing no identifier token with any hunk's sides are
BEYOND-MARKER edits (made outside the contested regions' content). The
census reports per-case counts and the corpus table. Pure text metrics,
no materialization, no model calls — a COUNT, by registration, to inform
any future mechanism design.
"""

from __future__ import annotations

import json
import re
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from capybase.adapters.parsers import parse_marker_blocks


def _tokens(line: str) -> set[str]:
    return set(re.findall(r"[A-Za-z_][A-Za-z0-9_]{2,}", line))


def census_case(case: dict) -> dict:
    exp = case.get("expected_resolved") or ""
    hunk_tokens: set[str] = set()
    for b in parse_marker_blocks(case.get("marker_original") or ""):
        for side in (b.current_text, b.replayed_text, b.base_text):
            for ln in (side or "").splitlines():
                hunk_tokens |= _tokens(ln)
    side_lines: set[str] = set()
    for k in ("base", "current", "replayed"):
        for ln in (case.get(k) or "").splitlines():
            side_lines.add(ln.strip())
    oracle_added = [ln.strip() for ln in exp.splitlines()
                    if ln.strip() and ln.strip() not in side_lines]
    beyond = [ln for ln in oracle_added
              if not (_tokens(ln) & hunk_tokens)]
    return {"oracle_added": len(oracle_added),
            "beyond_marker": len(beyond),
            "sample": beyond[:3]}


def main() -> None:
    root = (Path(__file__).resolve().parent.parent
            / "extracted-testdata" / "realworld")
    rows = []
    per_ds: Counter = Counter()
    per_ds_cases: Counter = Counter()
    for p in sorted(root.glob("*.json")):
        try:
            case = json.loads(p.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            continue
        r = census_case(case)
        r["id"] = case.get("id") or p.stem
        rows.append(r)
        ds = r["id"].rsplit("-history-", 1)[0].rsplit("-hdiff-", 1)[0]
        per_ds[ds] += r["beyond_marker"]
        per_ds_cases[ds] += 1
    rows.sort(key=lambda r: -r["beyond_marker"])
    total = sum(r["beyond_marker"] for r in rows)
    affected = sum(1 for r in rows if r["beyond_marker"] > 0)
    print(f"cases: {len(rows)} | beyond-marker lines total: {total} | "
          f"cases with >=1: {affected} ({100 * affected / max(1, len(rows)):.0f}%)")
    print("\nTop 15 cases:")
    for r in rows[:15]:
        print(f"  {r['id']:40s} beyond={r['beyond_marker']:4d} "
              f"oracle_added={r['oracle_added']:4d}")
    print("\nBy dataset (beyond-marker lines / cases):")
    for ds, n in per_ds.most_common(12):
        print(f"  {ds:24s} {n:6d} / {per_ds_cases[ds]}")


if __name__ == "__main__":
    main()
