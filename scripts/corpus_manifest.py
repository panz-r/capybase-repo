"""S30-126: THE CORPUS MANIFEST (S30-9's measurement contract —
the stable-ID corpus manifest with CONTENT FINGERPRINTS, built
ahead of the harvest): one case per realworld json, keyed by the
stable id (the file stem), fingerprinted by content. This closes
the S30-125b trust boundary — the paired-intersection join
trusted id-stability with no way to verify; with the manifest,
the eventual s30 results carry the STAMP (v2@<manifest sha>) and
the join verifies case identity by fingerprint.

Usage:
  python scripts/corpus_manifest.py <corpus_dir> [--version v2]
                                     [--verify <manifest.json>]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

_CASE_STEM = re.compile(
    r"[A-Za-z0-9][A-Za-z0-9_.-]*-\d+")


def build_corpus_manifest(corpus_dir, version: str = "v2") -> dict:
    """The manifest: every case-shaped stem with its content
    fingerprint (sha256 of the case file, first 16 hex). The
    manifest_sha fingerprints the canonical cases array — the
    STAMP the results rows carry is <version>@<manifest_sha>.
    Non-case files (index/manifest strays) are EXCLUDED by the
    stem shape, matching the paired mode's denominator guard."""
    cases = []
    for p in sorted(Path(corpus_dir).glob("*.json")):
        if not _CASE_STEM.fullmatch(p.stem):
            continue
        try:
            row = json.loads(p.read_text(encoding="utf-8"))
        except (ValueError, OSError) as exc:
            # S30-126b: a corrupt case file is CORPUS CORRUPTION —
            # the named refusal naming the file, never a raw
            # traceback and never a silent skip (the freeze's
            # drift doctrine: refuse loudly)
            raise ValueError(
                f"corpus case not valid JSON: {p.name} "
                f"({type(exc).__name__})") from exc
        if not isinstance(row, dict):
            raise ValueError(
                f"corpus case is not a JSON object: {p.name}")
        cases.append({
            "id": p.stem,
            "dataset": row.get("dataset")
            or p.stem.rsplit("-", 1)[0],
            "language": row.get("language", ""),
            "fingerprint": hashlib.sha256(
                p.read_bytes()).hexdigest()[:16],
        })
    canonical = json.dumps(cases, sort_keys=True,
                           separators=(",", ":"))
    return {
        "version": version,
        "total": len(cases),
        "cases": cases,
        "manifest_sha": hashlib.sha256(
            canonical.encode()).hexdigest()[:16],
    }


def manifest_stamp(manifest: dict) -> str:
    """The stamp the results rows carry (the contract's field)."""
    return (f"{manifest.get('version', '?')}@"
            f"{manifest.get('manifest_sha', '')[:12]}")


def verify_corpus_manifest(manifest: dict, corpus_dir
                           ) -> list[str]:
    """The drift check (the freeze's verify doctrine): every
    manifest case must exist with the SAME fingerprint, and the
    corpus must hold no case-shaped file the manifest lacks.
    Returns the drift list (empty = clean)."""
    drift = []
    current = {
        c["id"]: c["fingerprint"]
        for c in build_corpus_manifest(corpus_dir)["cases"]}
    for c in manifest.get("cases", ()):
        cid, fp = c["id"], c["fingerprint"]
        if cid not in current:
            drift.append(f"missing: {cid}")
        elif current[cid] != fp:
            drift.append(f"changed: {cid}")
    for cid in current:
        if not any(c["id"] == cid
                   for c in manifest.get("cases", ())):
            drift.append(f"added: {cid}")
    return drift


def main() -> int:
    ap = argparse.ArgumentParser(
        description="the stable-ID corpus manifest (S30-9)")
    ap.add_argument("corpus_dir", type=Path)
    ap.add_argument("--version", default="v2")
    ap.add_argument("--verify", type=Path, default=None,
                    help="verify a saved manifest against the "
                         "corpus (the drift refusal)")
    ap.add_argument("--json", type=Path, default=None)
    args = ap.parse_args()
    if args.verify is not None:
        saved = json.loads(args.verify.read_text())
        drift = verify_corpus_manifest(saved, args.corpus_dir)
        if drift:
            sys.stdout.write(
                f"DRIFT ({len(drift)}):\n  "
                + "\n  ".join(drift[:20]) + "\n")
            return 1
        sys.stdout.write(
            f"clean: {saved.get('total')} cases, stamp "
            f"{manifest_stamp(saved)}\n")
        return 0
    m = build_corpus_manifest(args.corpus_dir, args.version)
    if args.json:
        args.json.write_text(json.dumps(
            m, sort_keys=True, separators=(",", ":")) + "\n")
    sys.stdout.write(
        f"{m['version']}: {m['total']} cases, "
        f"stamp {manifest_stamp(m)}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
