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

ORDER = ["ORACLE_DIVERGENT", "ESCALATE_TOOLCHAIN", "CASE_TIMEOUT",
         "ESCALATE", "GATE_UNAVAILABLE", "NEAR_MATCH", "WORKING", "PASS"]


def _load(path: str) -> list[dict]:
    return json.loads(Path(path).read_text())


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", required=True)
    ap.add_argument("--layer", action="append", default=[])
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    # RR45-14 (RF-919, the verdict-guard table-scope law): the
    # verdict-less belt covers EVERY input table — the base channel is
    # the same shape (a prior results export or a prior merged table:
    # CaseResult.verdict defaults to ""), and the base load's no-check
    # dict-build let a verdict-less base row enter the census and the
    # denominator unfiltered (probed: 1/2 = 50.0% where the law scores
    # 1/1; the blank verdict key fell out of ORDER into the stray-
    # verdict block, rc=0 — a silently poisoned rate riding the merged
    # table written to disk).
    base_verdictless = 0
    rows = {}
    for r in _load(args.base):
        if not bool(r.get("verdict")):
            base_verdictless += 1
            continue
        rows[r["id"]] = r
    changed: Counter = Counter()
    identical = 0
    verdictless = 0
    for layer_path in args.layer:
        layer = _load(layer_path)
        for r in layer:
            has_verdict = bool(r.get("verdict"))
            if not has_verdict:
                # RR41-32: a verdict-less layer row (a failed re-run is
                # a real shape) updates NOTHING measurable — the old
                # unconditional clobber wrote a null verdict over the
                # base row's measured one, wrote the poisoned table to
                # disk, and only THEN crashed the census sort
                verdictless += 1
                continue
            if r["id"] in rows:
                # count verdict CHANGES, not raw replacements — a re-run
                # that reproduces the base verdict is not a conversion
                if rows[r["id"]].get("verdict") != r.get("verdict"):
                    changed[f"{rows[r['id']].get('verdict', '?')}->"
                            f"{r.get('verdict', '?')}"] += 1
                else:
                    identical += 1
            rows[r["id"]] = r
    merged = list(rows.values())
    Path(args.out).write_text(json.dumps(merged, indent=2))

    counts = Counter(r.get("verdict", "?") for r in merged)
    total = len(merged)
    # S29-131: SAFE_SKIP is a terminal_reason, never a verdict (the
    # verdict chain reads ESCALATE for those rows) — the denominator
    # must exclude by terminal reason or the skipped rows stay counted.
    # RR45-04 (RF-917): the WHOLE infra vocabulary, via the shared
    # predicate — the SAFE_SKIP-only cut left SETUP_FAILED and
    # INFRA_LOST rows in the real-conflict denominator (probed: 1/3 =
    # 33.3% where the harness's own law scores 1/1 = 100%).
    import sys as _sys
    from pathlib import Path as _P
    _sp = _P(__file__).resolve().parent
    if str(_sp) not in _sys.path:
        _sys.path.insert(0, str(_sp))
    from harvest_infra import (
        INFRA_TERMINAL_REASONS, is_infra_row)
    infra_counts = Counter(
        r.get("terminal_reason") for r in merged if is_infra_row(r))
    real = total - sum(infra_counts.values())
    pw = sum(counts.get(v, 0) for v in ("PASS", "WORKING"))
    print(f"merged rows: {total} (identical re-runs: {identical})")
    if verdictless:
        print(f"  (verdict-less layer rows skipped: {verdictless})")
    if base_verdictless:
        print(f"  (verdict-less BASE rows skipped: {base_verdictless})")
    print("verdict changes:")
    for ch, n in sorted(changed.items(), key=lambda kv: -kv[1]):
        print(f"  {ch:34s} {n:4d}")
    for v in ORDER:
        if counts.get(v):
            print(f"  {v:18s} {counts[v]:5d}")
    # RR41-32: defensive sort keys — a stray None verdict never
    # crashes the census again
    for v, n in sorted(counts.items(), key=lambda kv: (str(kv[0]), kv[1])):
        if v not in ORDER:
            print(f"  {v:18s} {n:5d}")
    if sum(infra_counts.values()):
        # RR45-04: the exclusion names itself (law 5's count-and-name)
        print("  (infra rows excluded from the denominator: "
              + ", ".join(f"{k}={v}" for k, v in sorted(
                  infra_counts.items()) if v) + ")")
    if real:
        print(f"real-conflict PASS: {counts.get('PASS', 0)}/{real} "
              f"= {counts.get('PASS', 0) / real:.1%}")
        print(f"real-conflict PASS+WORKING: {pw}/{real} = {pw / real:.1%}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
