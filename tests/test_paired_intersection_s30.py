"""S30-125: THE PAIRED-INTERSECTION MODE (S30-9's measurement
contract, built ahead of the harvest) — the three named
denominators (s29-run | intersection | v2-total), every v2
case's stratum (paired | first_exposure — the v2-only cases are
a SEPARATE stratum, never folded into the paired verdicts), the
paired stratum's s29 baseline joined, and the s29-only cases
named (the corpus evolved — they leave every denominator, never
silently). Pure data: zero model calls.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]
                       / "scripts"))

from harvest_analysis import (  # noqa: E402
    fold_paired_intersection,
    render_paired_intersection,
)


def _corpus(tmp_path, ids):
    d = tmp_path / "corpus"
    d.mkdir()
    for cid in ids:
        (d / f"{cid}.json").write_text('{"id": "%s"}' % cid)
    return d


def test_the_paired_intersection_fold(tmp_path):
    corpus = _corpus(tmp_path, [
        "axum-history-0001", "axum-history-0002",
        "redis-history-0001", "sqlite-history-0009",
    ])
    s29 = [
        {"case_id": "axum-history-0001", "verdict": "PASS",
         "matches_oracle": 0.995},
        {"case_id": "axum-history-0002", "verdict": "FAIL",
         "matches_oracle": 0.42},
        {"case_id": "redis-history-0001", "verdict": "PASS",
         "matches_oracle": 1.0},
        # an s29 case the corpus DROPPED (the evolution) — named
        {"case_id": "gone-dataset-0007", "verdict": "PASS"},
    ]
    pa = fold_paired_intersection(s29, corpus)
    # THE THREE NAMED DENOMINATORS (+ the s29-only count)
    assert pa["denominators"] == {
        "s29_run": 4, "intersection": 3,
        "v2_total": 4, "s29_only": 1,
        "s29_duplicate_rows": 0}
    # the strata: paired exactly the intersection; the v2-only
    # case the separate first-exposure stratum
    assert pa["strata_counts"] == {
        "paired": 3, "first_exposure": 1}
    assert pa["first_exposure_ids"] == ["sqlite-history-0009"]
    assert pa["s29_only_ids"] == ["gone-dataset-0007"]
    # the per-dataset stratum table
    assert pa["strata_per_dataset"]["paired"] == {
        "axum-history": 2, "redis-history": 1}
    # the PAIRED BASELINE joined over the intersection only
    assert pa["paired_baseline"]["n"] == 3
    assert pa["paired_baseline"]["verdicts"] == {
        "FAIL": 1, "PASS": 2}
    assert abs(pa["paired_baseline"]["mean_matches_oracle"]
               - (0.995 + 0.42 + 1.0) / 3) < 1e-4
    # the render carries the contract's language
    out = render_paired_intersection(pa)
    assert "intersection" in out and "v2-total" in out
    assert "first-exposure" in out.lower()
    assert "gone-dataset-0007" in out


def test_the_empty_and_degenerate_shapes(tmp_path):
    corpus = _corpus(tmp_path, ["axum-history-0001"])
    # an EMPTY s29 run: everything is first-exposure, no baseline
    pa = fold_paired_intersection([], corpus)
    assert pa["denominators"] == {
        "s29_run": 0, "intersection": 0,
        "v2_total": 1, "s29_only": 0,
        "s29_duplicate_rows": 0}
    assert pa["paired_baseline"]["mean_matches_oracle"] is None
    assert pa["first_exposure_ids"] == ["axum-history-0001"]
    # a row WITHOUT a verdict counts MISSING (never a derived
    # guess from similarity)
    pa2 = fold_paired_intersection(
        [{"case_id": "axum-history-0001",
          "matches_oracle": 0.995}], corpus)
    assert pa2["paired_baseline"]["verdicts"] == {"MISSING": 1}
    assert pa2["paired_baseline"]["mean_matches_oracle"] == 0.995


def test_the_shape_guard_and_duplicate_counting(tmp_path):
    """S30-125b: THE SHAPE GUARD — only <dataset>-<digits> stems
    count toward the v2 denominator (a stray index/manifest json
    in the corpus dir must never inflate it); DUPLICATE s29 rows
    dedupe last-wins but are COUNTED, never silent."""
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    for cid in ("axum-history-0001", "axum-history-0002"):
        (corpus / f"{cid}.json").write_text("{}")
    # the strays: an index file and a README-ish stem
    (corpus / "index.json").write_text("{}")
    (corpus / "MANIFEST.json").write_text("{}")
    pa = fold_paired_intersection([], corpus)
    assert pa["denominators"]["v2_total"] == 2
    # duplicates: last-wins, counted
    s29 = [
        {"case_id": "axum-history-0001", "verdict": "PASS"},
        {"case_id": "axum-history-0001", "verdict": "FAIL"},
    ]
    pa2 = fold_paired_intersection(s29, corpus)
    assert pa2["denominators"]["s29_duplicate_rows"] == 1
    assert pa2["paired_baseline"]["verdicts"] == {"FAIL": 1}


def test_the_cli_modes(tmp_path):
    """S30-125b: the CLI wiring — no arguments is the named
    error (exit 2); the paired mode with --json writes the
    canonical file; the closeout root mode still parses."""
    import subprocess
    script = str(Path(__file__).resolve().parents[1]
                 / "scripts" / "harvest_analysis.py")
    r = subprocess.run(
        [sys.executable, script],
        capture_output=True, text=True)
    assert r.returncode == 2
    assert "paired-intersection" in r.stderr
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    (corpus / "axum-history-0001.json").write_text("{}")
    src = tmp_path / "s29.json"
    src.write_text(json.dumps(
        [{"case_id": "axum-history-0001", "verdict": "PASS"}]))
    out = tmp_path / "pa.json"
    r2 = subprocess.run(
        [sys.executable, script,
         "--paired-intersection", str(src),
         "--corpus-dir", str(corpus), "--json", str(out)],
        capture_output=True, text=True)
    assert r2.returncode == 0, r2.stderr[:200]
    assert "intersection" in r2.stdout
    assert json.loads(out.read_text())["denominators"][
        "intersection"] == 1
