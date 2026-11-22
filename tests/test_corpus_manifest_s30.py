"""S30-126: THE CORPUS MANIFEST (S30-9's contract — stable IDs
with CONTENT FINGERPRINTS, built ahead of the harvest): the
per-case fingerprints, the manifest stamp the results rows
carry, the stray-file exclusion (the paired mode's guard, one
law), and the drift refusal (the freeze's verify doctrine).
Pure data: zero model calls.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]
                       / "scripts"))

from corpus_manifest import (  # noqa: E402
    build_corpus_manifest,
    manifest_stamp,
    verify_corpus_manifest,
)


def _corpus(tmp_path):
    d = tmp_path / "corpus"
    d.mkdir()
    (d / "axum-history-0001.json").write_text(
        '{"dataset": "axum-history", "language": "rust"}')
    (d / "redis-history-0001.json").write_text(
        '{"dataset": "redis-history", "language": "c"}')
    # the strays (excluded by the stem shape)
    (d / "index.json").write_text("{}")
    (d / "MANIFEST.json").write_text("{}")
    return d


def test_the_manifest_and_stamp():
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        corpus = _corpus(Path(td))
        m = build_corpus_manifest(corpus, "v2")
        assert m["total"] == 2
        ids = [c["id"] for c in m["cases"]]
        assert ids == ["axum-history-0001", "redis-history-0001"]
        # the fingerprint is the case file's content sha (16 hex)
        import hashlib
        want = hashlib.sha256(
            (corpus / "axum-history-0001.json").read_bytes()
        ).hexdigest()[:16]
        assert m["cases"][0]["fingerprint"] == want
        # the stamp form the results rows carry
        assert manifest_stamp(m) == \
            f"v2@{m['manifest_sha'][:12]}"
        # determinism: same corpus, same manifest sha
        m2 = build_corpus_manifest(corpus, "v2")
        assert m2["manifest_sha"] == m["manifest_sha"]


def test_the_drift_refusal():
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        corpus = _corpus(Path(td))
        m = build_corpus_manifest(corpus, "v2")
        # clean
        assert verify_corpus_manifest(m, corpus) == []
        # a case CHANGED
        (corpus / "redis-history-0001.json").write_text("{}")
        drift = verify_corpus_manifest(m, corpus)
        assert any(d.startswith("changed:") for d in drift)
        # a case ADDED
        (corpus / "axum-history-0002.json").write_text("{}")
        drift2 = verify_corpus_manifest(m, corpus)
        assert any(d.startswith("added:") for d in drift2)
        assert any(d.startswith("changed:") for d in drift2)
        # a case MISSING (removed)
        (corpus / "axum-history-0002.json").unlink()
        (corpus / "redis-history-0001.json").unlink()
        drift3 = verify_corpus_manifest(m, corpus)
        assert sum(d.startswith("missing:") for d in drift3) == 1


def test_the_paired_mode_carries_the_stamp():
    """The --v2-manifest wiring: drift is the named refusal
    (exit 1); clean carries the stamp on the report."""
    import subprocess
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        corpus = _corpus(Path(td))
        script = str(Path(__file__).resolve().parents[1]
                     / "scripts" / "corpus_manifest.py")
        analysis = str(Path(__file__).resolve().parents[1]
                       / "scripts" / "harvest_analysis.py")
        mf = Path(td) / "manifest.json"
        r = subprocess.run(
            [sys.executable, script, str(corpus), "--json",
             str(mf)], capture_output=True, text=True)
        assert r.returncode == 0 and mf.exists()
        src = Path(td) / "s29.json"
        src.write_text(json.dumps(
            [{"case_id": "axum-history-0001",
              "verdict": "PASS"}]))
        r2 = subprocess.run(
            [sys.executable, analysis,
             "--paired-intersection", str(src),
             "--corpus-dir", str(corpus),
             "--v2-manifest", str(mf)],
            capture_output=True, text=True)
        assert r2.returncode == 0, r2.stderr[:200]
        assert "corpus manifest" in r2.stdout
        # drift: mutate a case, the mode refuses
        (corpus / "axum-history-0001.json").write_text("{}")
        r3 = subprocess.run(
            [sys.executable, analysis,
             "--paired-intersection", str(src),
             "--corpus-dir", str(corpus),
             "--v2-manifest", str(mf)],
            capture_output=True, text=True)
        assert r3.returncode == 1
        assert "DRIFT" in r3.stderr


def test_the_corrupt_case_refusal():
    """S30-126b: a corrupt case file is corpus corruption — the
    NAMED refusal naming the file (never a raw traceback, never
    a silent skip: a skipped case would silently shrink the
    denominator). A non-object case json refuses too."""
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        corpus = _corpus(Path(td))
        (corpus / "redis-history-0002.json").write_text(
            "{not json")
        try:
            build_corpus_manifest(corpus, "v2")
            raise AssertionError("must refuse")
        except ValueError as e:
            assert "redis-history-0002.json" in str(e)
        (corpus / "redis-history-0002.json").write_text("[1, 2]")
        try:
            build_corpus_manifest(corpus, "v2")
            raise AssertionError("must refuse")
        except ValueError as e:
            assert "not a JSON object" in str(e)


def test_the_results_row_stamping(tmp_path):
    """S30-127: THE RESULTS-ROW STAMPING (S30-9's contract at the
    harness) — CaseResult defaults the stamp fields to '' (rows
    from a pre-stamp resume carry none, visibly); the startup
    stamper builds the manifest (FAIL-FAST: a corrupt case is the
    named refusal, never a post-run discovery) and every row
    site stamps the manifest + the case's content fingerprint
    (the join's verification key)."""
    import live_eval_realworld as L
    # the pre-stamp defaults (old-row resume compat)
    r = L.CaseResult(id="x", language="rust", dataset="d")
    assert r.corpus_manifest == "" and r.case_fingerprint == ""
    # a clean corpus: the startup stamp + per-case fingerprints
    corpus = _corpus(tmp_path)
    stamp = L.init_corpus_stamping(corpus)
    assert stamp.startswith("v2@")
    assert set(L._CASE_FINGERPRINTS) == {
        "axum-history-0001", "redis-history-0001"}
    row = L._stamp_row(L.CaseResult(
        id="axum-history-0001", language="rust",
        dataset="axum-history"))
    assert row.corpus_manifest == stamp
    assert row.case_fingerprint == \
        L._CASE_FINGERPRINTS["axum-history-0001"]
    # an unknown id stamps an EMPTY fingerprint (visible, never
    # a guess) — the join refuses rather than mis-join
    row2 = L._stamp_row(L.CaseResult(
        id="not-in-corpus", language="rust", dataset="d"))
    assert row2.case_fingerprint == ""
    # FAIL-FAST: a corrupt case refuses at startup, naming it
    (corpus / "redis-history-0009.json").write_text("{bad")
    try:
        L.init_corpus_stamping(corpus)
        raise AssertionError("must refuse")
    except ValueError as e:
        assert "redis-history-0009.json" in str(e)


def test_the_stamp_survives_the_resume_roundtrip():
    """S30-127b: THE RESUME GUARANTEE — the resume path rebuilds
    rows through the live field allowlist (k in
    CaseResult.__dataclass_fields__), so the stamp fields survive
    a save-and-resume round-trip (verified by reading the actual
    filter's rule, not a copy); the shard merge passes raw dicts
    with no whitelist — stamps merge transparently."""
    import dataclasses
    import live_eval_realworld as L
    assert "corpus_manifest" in L.CaseResult.__dataclass_fields__
    assert "case_fingerprint" in L.CaseResult.__dataclass_fields__
    row = L._stamp_row(L.CaseResult(
        id="axum-history-0001", language="rust",
        dataset="axum-history"))
    row.corpus_manifest = "v2@abc123def456"
    row.case_fingerprint = "fp0123456789abcdef"
    # the incremental write's serialization + the resume filter's
    # exact rule
    saved = {k: v for k, v in row.__dict__.items()}
    rebuilt = L.CaseResult(**{
        k: v for k, v in saved.items()
        if k in L.CaseResult.__dataclass_fields__})
    assert rebuilt.corpus_manifest == "v2@abc123def456"
    assert rebuilt.case_fingerprint == "fp0123456789abcdef"
    # and the field ordering tolerance: dataclasses with defaults
    # construct from kwargs regardless of declaration order
    assert dataclasses.is_dataclass(rebuilt)


def test_rr51_31_the_no_result_fallback_is_stamped():
    """RR51-31's code half: the S31-A1 no-result fallback row rides
    _stamp_row like every in-process construction — the unstamped row
    rode the child->parent rehydrate with empty corpus_manifest/
    case_fingerprint, and the fingerprint-keyed harvest joins silently
    dropped those cases. The structural pin (RR40-06's window shape):
    the fallback's construction is wrapped."""
    from pathlib import Path
    src = (Path(__file__).resolve().parent.parent
           / "scripts" / "live_eval_realworld.py").read_text(errors="replace")
    i = src.index("worker produced no result")
    seg = src[i - 400:i]
    assert "_stamp_row(CaseResult(" in seg
