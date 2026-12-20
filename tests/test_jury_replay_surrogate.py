"""The replay harness's surrogate-bearing frozen-code artifact.

Kept OUTSIDE test_jury_replay.py, whose module-level skipif (no flights
corpus on disk) used to skip it: the synthetic-corpus harness needs no
corpus. That skip now sits on the tests that read the recorded flights,
and the pin holding it there lives at this file's tail.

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


def test_the_corpus_replay_names_the_verdict_it_skipped_and_counts_the_rest(
        tmp_path):
    """The per-file load names a corrupt verdict file on the session's
    result and skips it — skip-and-name, the module's doctrine. The name
    died at the session: the corpus seat copied the numeric violations
    onto its report and left the names behind, and the session had
    counted every file before the loop. A corpus with one corrupt verdict
    per session answered ok and exited 0 with nothing named anywhere, and
    reported N files replayed where N-1 ran."""
    from capybase.jury_replay import replay_corpus

    root = tmp_path / "corpus"
    sess = _surrogate_session(root)
    (sess / "comment_artifacts" / "jury_verdict" / "b.json").write_text(
        '{"claim_id": "LC1.2", "claim_te')
    report = replay_corpus(root)
    assert report.sessions_replayed == 1
    assert report.corrupt_artifacts == ["b.json"]
    assert report.verdict_files_replayed == 1
    assert report.claim_decisions_replayed == 1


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


def _canary_session(root, case, *, before=None, after=None, dangling=None):
    """One session's comment artifacts under ``root/case/s1``: readable
    buffers by side, and/or a dangling link per side (the glob matches
    the name, the read raises)."""
    import os
    ca = root / case / "s1" / "comment_artifacts"
    (ca / "candidate_before").mkdir(parents=True)
    (ca / "candidate_after").mkdir()
    for side, bufs in (("candidate_before", before),
                       ("candidate_after", after)):
        for name, text in (bufs or {}).items():
            (ca / side / name).write_text(text)
    for name in (dangling or ()):
        os.symlink(root / "missing.bin", ca / "candidate_before" / name)
        os.symlink(root / "missing.bin", ca / "candidate_after" / name)
    return ca


def test_canary_names_every_dropping_session(tmp_path):
    """A drop answers False, and the walk does not end at it: the report's
    list of unread candidate buffers names every dropping session's, not
    the first session's alone. (Pre-fix the function returned inside the
    session loop, once the first session's names were collected.)"""
    from capybase.jury_replay import (
        _check_verbatim_byte_identical, format_report, replay_corpus)

    # replay_corpus's layout: the cases sit under <root>/flights
    flights = tmp_path / "flights"
    _canary_session(flights, "c1", dangling=["one.txt"])
    _canary_session(flights, "c2", dangling=["two.txt"])
    _canary_session(flights, "c3",
                    before={"b.txt": "def f():\n    return 1\n"},
                    after={"a.txt": "def f():\n    return 1\n"})
    drops: list[str] = []
    assert _check_verbatim_byte_identical(flights, drops) is False
    assert sorted(drops) == [
        "candidate_after:one.txt", "candidate_after:two.txt",
        "candidate_before:one.txt", "candidate_before:two.txt"]
    # the report carries the whole list
    report = replay_corpus(tmp_path)
    assert len(report.corrupt_artifacts) == 4
    assert report.verbatim_byte_identical is False
    line = next(ln for ln in format_report(report).splitlines()
                if "Unread candidate buffers" in ln)
    assert "candidate_before:one.txt" in line
    assert "candidate_after:two.txt" in line


def test_a_mismatch_does_not_end_the_walk_before_a_later_dropping_session(
        tmp_path):
    """The other False arm, the same law: an executable change in one
    session answers False without cutting off the sessions after it —
    their unread buffers are still named."""
    from capybase.jury_replay import _check_verbatim_byte_identical

    flights = tmp_path / "flights"
    _canary_session(flights, "c1",
                    before={"b.txt": "def f():\n    return 1\n"},
                    after={"a.txt": "def f():\n    return 2\n"})
    _canary_session(flights, "c2", dangling=["two.txt"])
    drops: list[str] = []
    assert _check_verbatim_byte_identical(flights, drops) is False
    assert sorted(drops) == ["candidate_after:two.txt",
                             "candidate_before:two.txt"]


def test_the_replay_module_does_not_skip_itself_whole():
    """The pins that read the recorded flights carry their own skip; none
    is left to a module-level mark. One silenced the whole file off the
    canary environment: the two route-decoder pins and the multiset pin
    at the tail need no corpus and never ran there."""
    import ast
    from pathlib import Path

    source = Path(__file__).with_name("test_jury_replay.py").read_text()
    whole_file_marks = [
        node for node in ast.parse(source).body
        if isinstance(node, ast.Assign)
        and any(isinstance(t, ast.Name) and t.id == "pytestmark"
                for t in node.targets)]
    assert whole_file_marks == [], (
        "a module-level pytestmark is back in test_jury_replay.py: it "
        "silences every pin in the file where the corpus is absent")
