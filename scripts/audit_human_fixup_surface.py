#!/usr/bin/env python
"""S30-233 — the PROVENANCE AUDIT: the human-fixup surface per case.

The flattened materialization extracts the merge commit's TREE as the
baseline (live_eval_realworld._materialize_conflict), so every file the
human merge changed relative to BOTH parents — excluding the conflict
path — is visible in the resolver's worktree: an evaluation-oracle leak
into every worktree scan (the semantic investigator's candidate
surfacing included). This audit measures that surface per case, offline,
against the external-datasets clones:

    fixup_surface(case) = files changed in M vs M^1  ∩  files changed
                          in M vs M^2, excluding the conflict path

An UPPER bound by construction: a non-conflicting auto-merge (target and
topic touching different hunks of one file) also lands in the
intersection. True human fixups are a subset; for the arm/disarm
decision an upper bound is the honest instrument.

Usage:
    .venv/bin/python scripts/audit_human_fixup_surface.py \
        [--selection FILE] [--case ID ...] [--root REPO_ROOT]

Default selection: /var/tmp/m15abc-selection.txt (the trial cohort) if
present, else every case in extracted-testdata/realworld with a clone.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[1]
TESTDATA = _REPO_ROOT / "extracted-testdata" / "realworld"
CLONES = _REPO_ROOT / "external-datasets"

#: dataset id -> clone subdir (mirrors corpus.rebase_scenario_loader's
#: registry + the historical divergent-layout overrides)
_CLONE_OVERRIDES = {"php-history": "php-src", "zenodo-hdiff": None}


def clone_dir(dataset: str) -> Path | None:
    """The dataset's clone dir, or None when it has no git clone."""
    name = _CLONE_OVERRIDES.get(dataset, ...)
    if name is None:
        return None
    if name is ...:
        try:
            from corpus.rebase_scenario_loader import (
                _GIT_HISTORY_CLONE_SUBDIR as REG,
            )
            name = REG.get(dataset) or dataset.replace("-history", "")
        except Exception:  # noqa: BLE001 — standalone use
            name = dataset.replace("-history", "")
    p = CLONES / name
    return p if p.is_dir() else None


class AuditGitError(RuntimeError):
    """RR42-12: a `git diff` the audit could not run — a corrupt clone,
    a missing sha. NEVER the "clean" verdict: absence folded into the
    affirmative would narrow the measured leak exactly when
    infrastructure fails (the S30-233 arm/disarm decision this audit
    exists to inform)."""


def fixup_surface(clone: Path, merge_sha: str,
                  conflict_path: str) -> tuple[set[str], set[str], set[str]]:
    """(vs_p1, vs_p2, surface) file sets — see the module docstring.

    RR42-12: rc != 0 raises AuditGitError (named per case by audit()),
    never the empty set — a failed diff read "clean" and the case
    counted into the denominator as clean."""
    def changed(parent: str) -> set[str]:
        r = subprocess.run(
            ["git", "-C", str(clone), "diff", "--name-only", "-z",
             parent, merge_sha, "--", ".", f":(exclude){conflict_path}"],
            capture_output=True)
        if r.returncode != 0:
            raise AuditGitError(
                f"git diff {parent[:16]}..{merge_sha[:12]} failed "
                f"(rc {r.returncode}): "
                f"{os.fsdecode(r.stderr).strip()[:160]}")
        # RR44-13 (RF-881's round-trip form, the RR44-10 pair): the
        # path-valued output is fsdecoded on BYTES, never
        # errors="replace"-mangled — replace maps a\xff and a\xfe to
        # the SAME a\ufffd, so two DISTINCT files collapsed into a
        # false fixup surface feeding the S30-233 arm/disarm audit
        # (probed: both sides read {'a\ufffd'}, surface {'a\ufffd'},
        # the true intersection empty).
        return {os.fsdecode(p) for p in r.stdout.split(b"\0") if p}
    vs1, vs2 = changed(f"{merge_sha}^1"), changed(f"{merge_sha}^2")
    return vs1, vs2, vs1 & vs2


def audit(cases: list[str], *, out_json: Path | None = None) -> list[dict]:
    rows: list[dict] = []
    for cid in cases:
        meta = json.loads((TESTDATA / f"{cid}.json").read_text())
        clone = clone_dir(meta["dataset"])
        if clone is None:
            # RR42-12: a missing clone is its own verdict, never clean
            rows.append({"case": cid, "clone": None, "surface": [],
                         "verdict": "no_clone"})
            print(f"{cid:<28} NO CLONE (dataset has no clone)")
            continue
        try:
            _v1, _v2, surface = fixup_surface(
                clone, meta["merge_sha"], meta["conflict_path"])
        except AuditGitError as exc:
            # RR42-12 (RF-863's count-and-name, scripts tier): named,
            # excluded from the denominator — never "clean"
            rows.append({"case": cid, "clone": str(clone), "surface": [],
                         "verdict": "error", "error": str(exc)})
            print(f"{cid:<28} ERROR — {exc}")
            continue
        rows.append({"case": cid, "clone": str(clone),
                     "surface": sorted(surface),
                     "verdict": ("material" if surface else "clean")})
        files = "\n".join(f"    {f}" for f in sorted(surface)[:8])
        print(f"{cid:<28} surface={len(surface):>3}  {('MATERIAL' if surface else 'clean')}")
        if files:
            print(files)
    if out_json is not None:
        out_json.write_text(json.dumps(rows, indent=1))
    audited = [r for r in rows if r.get("verdict") in ("material", "clean")]
    n = sum(1 for r in audited if r["surface"])
    excluded = len(rows) - len(audited)
    print(f"\ncases with a non-empty fixup surface: {n}/{len(audited)}"
          + (f" ({excluded} excluded: no clone / git error)" if excluded else ""))
    return rows


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--selection", default="/var/tmp/m15abc-selection.txt",
                    help="file with one case id per line (default: the "
                         "trial cohort when present)")
    ap.add_argument("--case", action="append", default=None,
                    help="audit just these case ids (repeatable)")
    ap.add_argument("--out", default=None, help="write rows as JSON here")
    args = ap.parse_args()
    if args.case:
        cases = args.case
    elif Path(args.selection).is_file():
        cases = [l.strip() for l in
                 Path(args.selection).read_text().splitlines() if l.strip()]
    else:
        cases = sorted(p.stem for p in TESTDATA.glob("*.json"))
    audit(cases, out_json=Path(args.out) if args.out else None)
    return 0


if __name__ == "__main__":
    sys.exit(main())
