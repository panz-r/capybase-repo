"""The replay harness's surrogate-bearing frozen-code artifact.

Kept OUTSIDE test_jury_replay.py whose module-level skipif (no flights
corpus on disk) would skip it: the synthetic-corpus harness needs no
corpus.

Flight artifacts are written with ``surrogateescape`` precisely so
non-UTF-8 file content survives the round trip; a reader that decodes
them strictly raises on exactly the content the writer preserved. The
harness's doctrine: a corrupt or undecodable artifact makes the caller
NAME the skip, never crash the corpus replay.
"""

from __future__ import annotations

import json


def _surrogate_session(root):
    """A minimal synthetic session whose frozen_code artifact carries a
    raw non-UTF-8 byte — the on-disk shape the journal's surrogateescape
    writer produces for a lone surrogate."""
    sess = root / "flights" / "case" / "s1"
    cd = sess / "comment_artifacts"
    for sub in ("jury_verdict", "frozen_code", "source_variants",
                "jury_enforce_decision"):
        (cd / sub).mkdir(parents=True)
    # one lone surrogate's carrier byte inside a comment (b"\xff"): a
    # strict utf-8 decode raises on exactly this content
    (cd / "frozen_code" / "code.txt").write_bytes(
        "def f():\n    return 1  # note \n".encode("utf-8") + b"\xff")
    (cd / "source_variants" / "sv.json").write_text(json.dumps(
        {"LC1": {"base": "# a", "resolved": "# a"}}))
    verdict = {
        "claim_id": "LC1.1", "claim_text": "# a",
        "claim_origin": "inherited_exact", "claim_kind": "invariant",
        "contradiction_verdict": {
            "claim_id": "LC1.1", "verdict": "SUPPORTED",
            "evidence_ids": [], "confidence_band": "high",
            "explanation": "x", "juror": "contradiction", "subtype": ""},
        "provenance_verdict": {
            "claim_id": "LC1.1", "verdict": "SUPPORTED",
            "evidence_ids": [], "confidence_band": "high",
            "explanation": "x", "juror": "provenance", "subtype": ""},
        "chair_decision": {"claim_id": "LC1.1", "route": "accept",
                           "reason": "s"},
    }
    (cd / "jury_verdict" / "v1.json").write_text(json.dumps(verdict))
    (cd / "jury_enforce_decision" / "LC1.1.json").write_text(json.dumps({
        "claim_id": "LC1.1", "route": "accept",
        "frozen_fingerprint": ""}))
    (root / "manifest.json").write_text(json.dumps(
        [{"case_id": "case", "session_id": "s1"}]))
    return sess


def test_a_surrogate_bearing_artifact_never_crashes_the_corpus_replay(
        tmp_path):
    """(fails pre-fix): both frozen-code seats read the artifact with a
    STRICT decoder under ``except OSError`` — a lone surrogate (the very
    content the writer's surrogateescape preserved) raised
    UnicodeDecodeError, a ValueError the OSError guard does not catch,
    and one such artifact aborted ``replay_session``;
    ``replay_corpus`` calls it bare, so the whole corpus replay — and
    the verbatim-byte-identical canary — went down. The seats now decode
    the way the writer wrote."""
    import pytest

    from capybase.jury_replay import replay_corpus, replay_session

    root = tmp_path / "corpus"
    sess = _surrogate_session(root)

    # the artifact really is undecodable strictly — the pre-fix seat's
    # exact raising read
    fcp = sess / "comment_artifacts" / "frozen_code" / "code.txt"
    with pytest.raises(UnicodeDecodeError):
        fcp.read_text("utf-8")

    res = replay_session("case", "s1", sess)
    assert res.claim_replays, "the session lost its claim to the decode"
    assert not res.skipped

    report = replay_corpus(root)
    assert report.sessions_replayed == 1


def test_canary_compares_a_surrogate_bearing_candidate_buffer(tmp_path):
    """(fails pre-fix): the candidate-buffer read of the verbatim
    canary decoded strictly and its advisory catch silently dropped
    the buffer, so an executable change smuggled inside a
    surrogate-bearing buffer (return 2 -> return 3) was invisible:
    both multisets compared on the clean buffer alone and the canary
    passed. The buffer must be compared — the writer's decoder."""
    import pytest

    from capybase.jury_replay import _check_verbatim_byte_identical

    ca = tmp_path / "case" / "s1" / "comment_artifacts"
    before = ca / "candidate_before"
    after = ca / "candidate_after"
    before.mkdir(parents=True)
    after.mkdir()
    (before / "b_clean.txt").write_bytes(b"def f():\n    return 1\n")
    (after / "a_clean.txt").write_bytes(b"def f():\n    return 1\n")
    # the surrogate-bearing buffers really are undecodable strictly —
    # the read the pre-fix seat ran, so both fell out of their multiset
    dirty_before = b"def g():\n    return 2  # note \n" + b"\xff"
    dirty_after = b"def g():\n    return 3  # note \n" + b"\xff"
    (before / "b_dirty.txt").write_bytes(dirty_before)
    (after / "a_dirty.txt").write_bytes(dirty_after)
    with pytest.raises(UnicodeDecodeError):
        (before / "b_dirty.txt").read_text("utf-8")
    with pytest.raises(UnicodeDecodeError):
        (after / "a_dirty.txt").read_text("utf-8")
    # compared, the canary sees the executable change: False
    assert _check_verbatim_byte_identical(tmp_path) is False


def test_canary_unread_session_is_not_checked_never_identical(tmp_path):
    """(fails pre-fix): a session whose candidate artifacts ALL fail
    to read left both token multisets empty, the empties leg skipped
    the session, and the canary's answer stayed True — a check that
    could not run recorded as a pass, and the pass rides
    all_invariants_hold into the replay tool's exit code. A session
    with drops and nothing left to compare is not checked, never
    identical."""
    import os

    from capybase.jury_replay import _check_verbatim_byte_identical

    ca = tmp_path / "case" / "s1" / "comment_artifacts"
    before = ca / "candidate_before"
    after = ca / "candidate_after"
    before.mkdir(parents=True)
    after.mkdir()
    # every buffer unreadable: a dangling symlink per side (the glob
    # matches the name, the read raises OSError)
    os.symlink(tmp_path / "missing.bin", before / "b1.txt")
    os.symlink(tmp_path / "missing.bin", after / "a1.txt")
    assert _check_verbatim_byte_identical(tmp_path) is False
