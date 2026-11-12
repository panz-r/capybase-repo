#!/usr/bin/env python3
"""Harvest bug-watch: flip audit against the sprint-22 reround baseline.

The bug signal during a harvest run is REGRESSION — cases that PASSed
(or WORKING) in the reround and now escalate. Honest-case failures were
already attributed; flips are either (a) resolver bugs in the new code,
(b) environment drift, or (c) sampling variance on borderline cases —
each needs eyes. Also surfaces infrastructure errors (timeouts, no-
result workers) that masquerade as case failures.

Usage:
    python scripts/harvest_bug_watch.py --results <harvest.json> \
        --baseline-dir docs/results/s22r2 [--verbose]
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

# Verdicts that carried real value in the reround — losing one is a flip.
_GOOD = {"PASS", "WORKING"}


def _load_baseline(baseline_dir: str) -> dict[str, dict]:
    """RR41-25: zero baseline rows is a NAMED refusal and the dir
    resolves relative to the REPO — the old cwd-relative default with
    no existence check read a wrong cwd or typo'd flag as 'no
    resolver regressions' ('flips: 0', exit 0) during exactly the
    window the tool watches."""
    d = Path(baseline_dir)
    if not d.is_absolute():
        d = Path(__file__).resolve().parent.parent / d
    if not d.is_dir():
        raise SystemExit(
            f"harvest_bug_watch: baseline dir not found: {d} "
            "(absence is not 'no regressions')")
    rows: dict[str, dict] = {}
    for f in sorted(d.glob("r2-*.jsonl")):
        for line in f.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            r = json.loads(line)
            rows[r["id"]] = r
    if not rows:
        raise SystemExit(
            f"harvest_bug_watch: baseline dir matched no r2-*.jsonl "
            f"rows: {d}")
    return rows


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--results", required=True)
    ap.add_argument("--baseline-dir", default="docs/results/s22r2")
    ap.add_argument("--verbose", action="store_true")
    args = ap.parse_args()

    harvest = json.loads(Path(args.results).read_text(encoding="utf-8"))
    cases = harvest if isinstance(harvest, list) else harvest.get("cases", [])
    baseline = _load_baseline(args.baseline_dir)

    flips: list[dict] = []
    unmeasured: list[str] = []
    infra_errors: list[dict] = []
    new_passes: list[dict] = []
    still_pending = 0

    h_ids = set()
    for c in cases:
        cid = c["id"]
        h_ids.add(cid)
        v = c.get("verdict", "")
        b = baseline.get(cid)
        bv = (b or {}).get("verdict", "?")
        # RR46-15 (RF-925): infra routing by the SHARED PREDICATE — the
        # terminal_reason is the harness's own closed vocabulary; the
        # old prose keywords ("timeout"/"setup failed" substrings)
        # missed every INFRA_LOST row and the tool's infrastructure
        # bucket read 0 while the flips list absorbed them.
        import sys as _sys
        from pathlib import Path as _P
        _sp = _P(__file__).resolve().parent
        if str(_sp) not in _sys.path:
            _sys.path.insert(0, str(_sp))
        from harvest_infra import is_infra_row
        if is_infra_row(c):
            infra_errors.append(
                {"id": cid, "verdict": v,
                 "reason": (c.get("terminal_reason") or "") + " (infrastructure)"})
            continue
        if not v:
            # RR46-15: verdict-less = unmeasured — never a flip target
            unmeasured.append(cid)
            continue
        if v in _GOOD:
            if bv not in _GOOD and b is not None:
                new_passes.append({"id": cid, "was": bv, "now": v})
            continue
        if "timeout" in (c.get("reason") or "") or \
                "worker produced no result" in (c.get("reason") or ""):
            infra_errors.append(
                {"id": cid, "verdict": v, "reason": (c.get("reason") or "")[:100]})
        if "setup failed" in (c.get("reason") or ""):
            # Infrastructure, not a resolver flip: the case never ran
            # (the harvest's 11 clickhouse setup-fails were a full tmpfs
            # during one stretch — git add got ENOSPC, reported by git as
            # "Disk quota exceeded"). Rerun targets, not triage targets.
            infra_errors.append(
                {"id": cid, "verdict": v,
                 "reason": "setup failed (infrastructure)"})
            continue
        if bv in _GOOD and b is not None:
            flips.append({
                "id": cid, "was": bv, "now": v,
                "reason": (c.get("reason") or "")[:160],
                "repeats": c.get("repeat_verdicts") or [],
            })

    done = len(cases)
    print(f"== harvest bug watch: {done} results vs "
          f"{len(baseline)} baseline rows ==")
    print(f"  flips (baseline PASS/WORKING → now not): {len(flips)}")
    if unmeasured:
        print(f"  verdict-less (unmeasured) rows skipped: {len(unmeasured)}")
    for f in flips:
        print(f"    FLIP {f['id']}: {f['was']} -> {f['now']} "
              f"repeats={f['repeats']}")
        if args.verbose:
            print(f"      reason: {f['reason']}")
    print(f"  new good verdicts (baseline not-good → now PASS/WORKING): "
          f"{len(new_passes)}")
    print(f"  infrastructure errors (timeout / no-result): "
          f"{len(infra_errors)}")
    for e in infra_errors[:10]:
        print(f"    INFRA {e['id']}: {e['reason']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
