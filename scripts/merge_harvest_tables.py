#!/usr/bin/env python3
"""Merge correction layers onto a harvest results set (S29-124).

The s29 correction layers (delta re-runs, targeted slices) replace
their base rows by id — the t42-era targeted-rerun pattern, now a tool.
Later layers win. Prints the corrected verdict census and the pending
reclass count (rows whose census class changed but whose verdict has
not been re-measured).

    python scripts/merge_harvest_tables.py \
        --base /var/tmp/capybase-harvest/results.json \
        --layer /var/tmp/s29-pilot/delta2.json \
        --layer /var/tmp/s29-pilot/tikv.json ... \
        --out /var/tmp/s29-pilot/merged-table.json
"""
from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path

ORDER = ["ORACLE_DIVERGENT", "ESCALATE_TOOLCHAIN", "ESCALATE",
         "GATE_UNAVAILABLE", "NEAR_MATCH", "WORKING", "PASS"]


def _load(path: str) -> list[dict]:
    return json.loads(Path(path).read_text())


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", required=True)
    ap.add_argument("--layer", action="append", default=[])
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    rows = {r["id"]: r for r in _load(args.base)}
    replaced: Counter = Counter()
    for layer_path in args.layer:
        layer = _load(layer_path)
        for r in layer:
            if r.get("verdict") and r["id"] in rows:
                replaced[rows[r["id"]].get("verdict", "?")] += 1
            rows[r["id"]] = r
    merged = list(rows.values())
    Path(args.out).write_text(json.dumps(merged, indent=2))

    counts = Counter(r.get("verdict", "?") for r in merged)
    total = len(merged)
    real = total - counts.get("SAFE_SKIP", 0)
    pw = sum(counts.get(v, 0) for v in ("PASS", "WORKING"))
    print(f"merged rows: {total} (replaced per layer: {dict(replaced)})")
    for v in ORDER:
        if counts.get(v):
            print(f"  {v:18s} {counts[v]:5d}")
    for v, n in sorted(counts.items()):
        if v not in ORDER:
            print(f"  {v:18s} {n:5d}")
    if real:
        print(f"real-conflict PASS: {counts.get('PASS', 0)}/{real} "
              f"= {counts.get('PASS', 0) / real:.1%}")
        print(f"real-conflict PASS+WORKING: {pw}/{real} = {pw / real:.1%}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
