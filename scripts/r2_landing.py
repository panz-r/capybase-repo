#!/usr/bin/env python3
"""Reround landing pipeline: extracts, flip audits, totals, safety cross-tabs.

Runs against whatever r2-<lang>.json files exist (partial-safe): completes
incrementally as shards land, and produces the final round-summary inputs
when all four exist. Read-only over results/flights; writes only the
docs/results/s22r2/ extracts. No model requests.

    .venv/bin/python scripts/r2_landing.py [--skip-extracts]
"""
from __future__ import annotations

import argparse
import glob
import json
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
R2 = Path("/var/tmp/capybase-live/s22")
OUT = REPO / "docs/results/s22r2"
KEEP = ("id", "language", "dataset", "verdict", "terminal_reason",
        "matches_oracle", "escalated", "elapsed", "repeat_verdicts", "reason")
SHARDS = (("python", "shard1-python"), ("c", "shard2-c"),
          ("rust", "shard3-rust"), ("cpp", "shard4-cpp"))


def extract(lang: str) -> int:
    src = R2 / f"r2-{lang}.json"
    if not src.exists():
        return 0
    OUT.mkdir(parents=True, exist_ok=True)
    cases = json.loads(src.read_text())
    with open(OUT / f"r2-{lang}.jsonl", "w") as f:
        for c in sorted(cases, key=lambda c: c["id"]):
            f.write(json.dumps({k: c.get(k) for k in KEEP},
                               separators=(",", ":")) + "\n")
    return len(cases)


def flip_audit(lang: str) -> None:
    src = OUT / f"r2-{lang}.jsonl"
    base = REPO / f"docs/results/s22/shard{'1234'[['python','c','rust','cpp'].index(lang)]}-{'python' if lang=='python' else lang}.jsonl"
    if not src.exists() or not base.exists():
        return
    print(f"\n=== flip audit: r2-{lang} vs {base.name} ===")
    subprocess.run([str(REPO / ".venv/bin/python"),
                    str(REPO / "scripts/verdict_diff.py"),
                    "--new", str(src), "--old", str(base)])


def totals() -> None:
    rows = []
    for lang, _ in SHARDS:
        p = OUT / f"r2-{lang}.jsonl"
        if not p.exists():
            continue
        cs = [json.loads(l) for l in open(p) if l.strip()]
        import collections
        # RR46-02 (RF-922): the verdict-less belt — RR45-14's disease
        # one consumer over. A shard export's infra-crashed row carries
        # verdict "" (CaseResult's default; the KEY always exists), and
        # an unmeasured row must leave the adjusted denominator the same
        # way an infra terminal_reason does (probed at HEAD: a 5-row
        # extract with one "" verdict read adj=50.0% where the law
        # scores 100.0%).
        verdictless = sum(1 for c in cs if not (c.get("verdict") or ""))
        v = collections.Counter(c.get("verdict") or "" for c in cs)
        if verdictless:
            print(f"[{lang}] verdict-less rows skipped: {verdictless}")
        era = v["ESCALATE_TOOLCHAIN"]
        # RR45-04 (RF-917): the whole infra vocabulary via the shared
        # predicate — the SAFE_SKIP-only cut let SETUP_FAILED and
        # INFRA_LOST rows deflate the adjusted rate (probed: 1/3 = 33%
        # where the law scores 1/1 = 100%).
        # RR49-09: the scripts/ insert is RESTORED in finally (the
        # corpus/run.py twin of this disease was fixed by RR48-13 —
        # this seat polluted sys.path[0] for the whole process, and
        # the campaign's own RR47-22 pin triggers it per run)
        import sys as _sys
        from pathlib import Path as _P
        _sp = _P(__file__).resolve().parent
        _inserted = str(_sp) not in _sys.path
        try:
            if _inserted:
                _sys.path.insert(0, str(_sp))
            from harvest_infra import is_infra_row
        finally:
            if _inserted:
                _sys.path.remove(str(_sp))
        safe = sum(1 for c in cs if is_infra_row(c))
        p_ = v["PASS"]
        # RR47-22: the two exclusions are NOT disjoint — a verdict-less
        # row ALSO carrying an infra terminal_reason was subtracted
        # twice (once from n, once from safe), inflating adj (probed by
        # the round: 1 PASS + 1 ESCALATE + 1 verdict-less/SETUP_FAILED
        # -> adj=100.0% where the law scores 1/2 = 50%). ONE membership
        # set owns the adjusted denominator (era folded in too — the
        # same overlap argument).
        _excluded = sum(
            1 for c in cs
            if (not (c.get("verdict") or ""))
            or is_infra_row(c)
            or c.get("verdict") == "ESCALATE_TOOLCHAIN")
        rows.append((lang, len(cs), verdictless, p_, era, safe,
                     _excluded))
    if not rows:
        return
    # RR45-04 review pass: the label matches the formula — the
    # denominator now excludes the whole INFRA vocabulary
    print("\n=== uniform-formula totals (PASS/(cases-era-INFRA)) ===")
    # RR47-22: raw rides the verdict-less-adjusted n (the display's
    # old semantics); adj's denominator is ONE membership set — the
    # union of verdict-less, infra, and era — never a per-class sum
    # (the classes overlap).
    T = [0, 0, 0, 0, 0, 0]
    for lang, ncs, verdictless, p_, era, safe, excl in rows:
        for i, x in enumerate((ncs, verdictless, p_, era, safe, excl)):
            T[i] += x
        n = ncs - verdictless
        print(f"{lang:8s} {n:4d} PASS={p_:4d} era={era:3d} skip={safe:2d} "
              f"raw={p_/max(1, n):6.1%} "
              f"adj={p_/max(1, ncs - excl):6.1%}")
    ncs, verdictless, p_, era, safe, excl = T[:6]
    if rows:
        n = ncs - verdictless
        print(f"{'TOTAL':8s} {n:4d} PASS={p_:4d} era={era:3d} skip={safe:2d} "
              f"raw={p_/max(1, n):6.1%} "
              f"adj={p_/max(1, ncs - excl):6.1%}")


def cross_tabs() -> None:
    dg = si = 0
    for f in glob.glob(str(R2 / "flights-r2-*/flights/*/*/journal.jsonl")):
        for line in open(f, errors="replace"):
            if '"resurrection_downgrade"' in line:
                dg += 1
            elif '"symbol_inject"' in line and '"micro_cegis_patch"' in line:
                si += 1
    print(f"\n=== safety cross-tabs (all r2 flights) ===\n"
          f"resurrection_downgrade events: {dg}\nsymbol_inject patches: {si}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--skip-extracts", action="store_true")
    args = ap.parse_args()
    if not args.skip_extracts:
        for lang, _ in SHARDS:
            n = extract(lang)
            if n:
                print(f"extracted r2-{lang}: {n} cases", flush=True)
    for lang, _ in SHARDS:
        flip_audit(lang)
    totals()
    cross_tabs()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
