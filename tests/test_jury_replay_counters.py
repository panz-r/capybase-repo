"""RR24-76's counter pin — kept OUTSIDE test_jury_replay.py whose
module-level skipif (no flights corpus on disk) would skip it: the
synthetic-session harness needs no corpus.
"""

from __future__ import annotations

import json


def _rr24_76_session(tmp_path, *, enforce_fp="deadbeefdeadbeef"):
    """A minimal synthetic session: one verdict citing an SRC id the
    full ledger cannot resolve, plus an enforce record whose frozen
    fingerprint mismatches the bundle's recomputed one."""
    sess = tmp_path / "case" / "s1"
    cd = sess / "comment_artifacts"
    for sub in ("jury_verdict", "frozen_code", "source_variants",
                "jury_enforce_decision"):
        (cd / sub).mkdir(parents=True)
    (cd / "frozen_code" / "code.txt").write_text("def f():\n    return 1\n")
    (cd / "source_variants" / "sv.json").write_text(json.dumps(
        {"LC1": {"base": "# a", "resolved": "# a"}}))
    verdict = {
        "claim_id": "LC1.1", "claim_text": "# a",
        "claim_origin": "inherited_exact", "claim_kind": "invariant",
        "contradiction_verdict": {
            "claim_id": "LC1.1", "verdict": "SUPPORTED",
            "evidence_ids": ["SRC:base:LC_MISSING"],
            "confidence_band": "high", "explanation": "x",
            "juror": "contradiction", "subtype": ""},
        "provenance_verdict": {
            "claim_id": "LC1.1", "verdict": "SUPPORTED",
            "evidence_ids": [], "confidence_band": "high",
            "explanation": "x", "juror": "provenance", "subtype": ""},
        "chair_decision": {"claim_id": "LC1.1", "route": "accept",
                           "reason": "s"},
    }
    (cd / "jury_verdict" / "v1.json").write_text(json.dumps(verdict))
    (cd / "jury_enforce_decision" / "LC1.1.json").write_text(json.dumps({
        "claim_id": "LC1.1", "route": "human_review",
        "frozen_fingerprint": enforce_fp}))
    return sess


def test_rr24_76_the_invariant_counters_actually_count(tmp_path):
    """RR24-76 (fails pre-fix): CorpusReplayReport's
    fingerprint_violations and evidence_ref_violations were checked
    by all_invariants_hold and rendered in the report but NEVER
    incremented — both invariant legs ran vacuously, and the
    session's unresolved-SRC set was computed (its own comment: 'a
    cited SRC ref still missing after the full rebuild IS a
    violation') then dropped on the floor. (The report's
    _reconstruct_packet leg is DOCUMENTED-DELIBERATE in the live
    tree — the full-ledger rebuild covers SRC and the tolerance
    branch exists precisely for the non-frozen SIG/CODE items.)"""
    from capybase.jury_replay import replay_session

    # both violations present: an unresolved SRC citation + a
    # recorded fingerprint that mismatches the bundle's code
    res = replay_session("case", "s1",
                         _rr24_76_session(tmp_path))
    assert res.evidence_ref_violations == 1
    assert res.evidence_refs_resolved is False
    assert res.fingerprint_violations == 1
    assert res.fingerprint_match is False

    # a matching fingerprint counts nothing on that leg
    from capybase.jury_replay import (_compute_fingerprint, _detect_lang,
                                      _find_one)
    cd = _rr24_76_session(tmp_path / "ok", enforce_fp=None) \
        if False else None
    sess2 = _rr24_76_session(tmp_path / "ok")
    fcp = _find_one("frozen_code/*.txt",
                    sess2 / "comment_artifacts")
    # RR38-06: _detect_lang dropped its unused case_id hint
    fp = _compute_fingerprint(fcp, _detect_lang(fcp.read_text()))
    res2 = replay_session("case", "s1",
                          _rr24_76_session(tmp_path / "ok2",
                                           enforce_fp=fp))
    assert res2.fingerprint_violations == 0
    assert res2.fingerprint_match is True
    # the unresolved SRC leg is independent and still counts
    assert res2.evidence_ref_violations == 1
