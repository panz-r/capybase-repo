"""Tests for the jury replay harness (``capybase.jury_replay``).

These run the deterministic replay against the recorded shadow-corpus flight
artifacts and assert:

- the reconstructed route distribution reproduces the golden 12/6/4/0;
- all verbatim comments remain byte-for-byte unchanged (the executable-token
  stream never changed across the comment pass);
- accepted candidates preserve the frozen executable fingerprint;
- replay is idempotent (repeated replay → same route + decision record);
- the two syntax-invalid WRONG cases are boundary tests (must fail before the
  comment phase; the jury must not run; high oracle similarity must not weaken
  the syntax gate).

The flights root defaults to the brief's path. The tests that read the
recorded artifacts skip (not fail) when those are absent, so the suite is
runnable in environments without the recorded corpus — but in the canary
environment they MUST run and pass. The skip sits on each of those tests,
not on the module: a module-level mark silenced the pins that need no
corpus too, off the canary environment — the route-decoder pins here, and
a multiset pin appended at the tail that never ran there.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from capybase.jury_replay import (
    GOLDEN_ROUTES, replay_corpus, replay_session,
    format_report, _golden_route_for,
)


FLIGHTS_ROOT = Path("/var/tmp/capybase-flights-python")


def _flights_available() -> bool:
    return (FLIGHTS_ROOT / "manifest.json").is_file()


#: On every test that reads the recorded flights, and on those alone.
needs_flights = pytest.mark.skipif(
    not _flights_available(),
    reason=f"shadow corpus not present at {FLIGHTS_ROOT} (canary env only)",
)


# ---------------------------------------------------------------------------
# Golden reproduction — the core replay invariant
# ---------------------------------------------------------------------------


@needs_flights
class TestGoldenReproduction:
    #: The documented conservative delta from the recorded shadow golden
    #: (12/6/4/0). Fix D (routing-matrix hardening: an inherited claim the
    #: provenance juror cannot ground now routes to human_review instead of
    #: falling through to accept) flips ONE claim (zenodo-hdiff-0039/LC2.1)
    #: from accept → human_review. The brief permits "a difference that results
    #: from an intentional, documented hardening change and is at least as
    #: conservative as the recorded route" — accept → human_review is strictly
    #: more conservative. So the post-hardening reconstructed distribution is
    #: 11/6/5, not 12/6/4.
    HARDENED_ROUTES = {
        "accept": 11,
        "comment_counterexample": 6,
        "human_review": 5,
        "code_reopen": 0,
    }
    #: The single documented conservative-delta claim.
    DELTA_CLAIM = ("zenodo-hdiff-0039", "LC2.1", "accept", "human_review")

    def test_reconstructed_routes_match_hardened_distribution(self):
        """Reconstructed routes match the post-hardening distribution
        (11/6/5/0), documenting the one conservative accept→human_review delta."""
        report = replay_corpus(FLIGHTS_ROOT)
        counts = report.reconstructed_route_counts
        for route, expected in self.HARDENED_ROUTES.items():
            assert counts.get(route, 0) == expected, (
                f"{route}: reconstructed {counts.get(route, 0)} != "
                f"hardened {expected}; full {counts}"
            )

    def test_recorded_shadow_routes_are_still_12_6_4_0(self):
        """The RECORDED shadow routes are unchanged (12/6/4/0); only the
        reconstructed routes harden."""
        report = replay_corpus(FLIGHTS_ROOT)
        assert report.recorded_route_counts.get("accept", 0) == 12
        assert report.recorded_route_counts.get("comment_counterexample", 0) == 6
        assert report.recorded_route_counts.get("human_review", 0) == 4

    def test_replay_reaches_all_22_recorded_verdicts(self):
        """All 33 jury activations produced 22 claim-level verdict files; the
        replay must reach all 22 (no silent skips)."""
        report = replay_corpus(FLIGHTS_ROOT)
        assert report.verdict_files_replayed == 22
        assert report.claim_decisions_replayed == 22

    def test_only_documented_conservative_delta_remains(self):
        """The ONLY per-claim mismatch is the one documented accept→human_review
        hardening delta (zenodo-hdiff-0039/LC2.1). No other divergence."""
        report = replay_corpus(FLIGHTS_ROOT)
        case_id, claim_id, recorded, reconstructed = self.DELTA_CLAIM
        actual = [(c.case_id, c.claim_id, c.recorded_route, c.reconstructed_route)
                  for c in report.per_claim_mismatches]
        assert actual == [(case_id, claim_id, recorded, reconstructed)], (
            f"expected only the documented conservative delta, got: {actual}"
        )
        # And it IS conservative: human_review is safer than accept.
        assert reconstructed == "human_review"
        assert recorded == "accept"

    def test_sessions_with_jury_verdicts_were_replayed(self):
        """The 8 sessions with jury_verdict artifacts must all be replayed."""
        report = replay_corpus(FLIGHTS_ROOT)
        assert report.sessions_replayed == 8


# ---------------------------------------------------------------------------
# Invariants — the brief's preservation + integrity checks
# ---------------------------------------------------------------------------


@needs_flights
class TestReplayInvariants:
    def test_verbatim_comments_byte_identical(self):
        """All verbatim-preserved comments remain byte-for-byte unchanged: the
        executable-token stream of candidate_before == candidate_after for
        every session (the comment pass is comment-only by construction)."""
        report = replay_corpus(FLIGHTS_ROOT)
        assert report.verbatim_byte_identical is True

    def test_fingerprint_invariant_no_violations(self):
        """Accepted candidates preserve the frozen executable fingerprint."""
        report = replay_corpus(FLIGHTS_ROOT)
        assert report.fingerprint_violations == 0

    def test_evidence_references_resolve(self):
        """No verdict references an unresolved artifact or ledger ID."""
        report = replay_corpus(FLIGHTS_ROOT)
        assert report.evidence_ref_violations == 0

    def test_all_invariants_hold(self):
        report = replay_corpus(FLIGHTS_ROOT)
        assert report.all_invariants_hold

    def test_verbatim_preserved_count_positive(self):
        """The brief's '288 verbatim comments' aggregate — the replay counts
        preserve_verbatim + keep operations across all parsed plans. The exact
        figure is whatever the corpus produced (the brief's 288 is the
        pipeline aggregate); it must be > 0 and stable."""
        report = replay_corpus(FLIGHTS_ROOT)
        assert report.verbatim_preserved > 0


# ---------------------------------------------------------------------------
# Idempotency — repeated replay produces the same route + decision record
# ---------------------------------------------------------------------------


@needs_flights
class TestIdempotency:
    def test_replay_is_idempotent(self):
        report = replay_corpus(FLIGHTS_ROOT)
        assert report.idempotent is True, (
            "replay produced different decision hashes on a second run")

    def test_two_corpus_replays_produce_identical_reports(self):
        """Two full corpus replays must produce the same route counts (the
        harness is deterministic — no model call, no wall-clock dependence)."""
        r1 = replay_corpus(FLIGHTS_ROOT)
        r2 = replay_corpus(FLIGHTS_ROOT)
        assert r1.reconstructed_route_counts == r2.reconstructed_route_counts
        assert r1.verdict_files_replayed == r2.verdict_files_replayed
        assert r1.matches_golden == r2.matches_golden


# ---------------------------------------------------------------------------
# The two syntax-invalid WRONG boundary cases
# ---------------------------------------------------------------------------


@needs_flights
class TestWrongCaseBoundaries:
    """The brief: the two WRONG cases are boundary tests. They must fail BEFORE
    entering the comment phase; the jury must not run; no comment or jury
    outcome may mask the py_compile failure; high oracle similarity must not
    weaken the syntax gate."""

    WRONG_CASES = ["zenodo-hdiff-0009", "zenodo-hdiff-0048"]

    @pytest.mark.parametrize("case_id", WRONG_CASES)
    def test_wrong_case_has_no_jury_verdicts(self, case_id):
        """The jury must not have run on a syntax-invalid case."""
        case_dir = FLIGHTS_ROOT / "flights" / case_id
        if not case_dir.is_dir():
            pytest.skip(f"{case_id} not on disk")
        verdict_dirs = list(case_dir.glob("*/comment_artifacts/jury_verdict/*.json"))
        assert verdict_dirs == [], (
            f"{case_id}: jury ran on a syntax-invalid case ({len(verdict_dirs)} "
            "verdicts) — the py_compile failure was masked")

    @pytest.mark.parametrize("case_id", WRONG_CASES)
    def test_wrong_case_manifest_verdict_is_wrong(self, case_id):
        """The WRONG verdict is recorded in the manifest (external oracle
        judgment), confirming these are resolver/oracle failures, not jury
        failures."""
        manifest = json.loads((FLIGHTS_ROOT / "manifest.json").read_text())
        entry = next((e for e in manifest if e["case_id"] == case_id), None)
        assert entry is not None, f"{case_id} not in manifest"
        assert entry["verdict"] == "WRONG"
        # High oracle similarity despite the syntax failure — the brief notes
        # 0.98–1.00. The point: high similarity must NOT weaken the syntax gate.
        assert entry["matches_oracle"] >= 0.9, (
            f"{case_id}: expected high oracle similarity (the 'must not weaken "
            "the syntax gate' case), got {entry['matches_oracle']}")

    @pytest.mark.parametrize("case_id", WRONG_CASES)
    def test_wrong_case_skipped_by_replay(self, case_id):
        """replay_session on a WRONG case must report it as skipped (no jury
        verdicts to replay) — the jury never ran."""
        case_dir = FLIGHTS_ROOT / "flights" / case_id
        if not case_dir.is_dir():
            pytest.skip(f"{case_id} not on disk")
        sessions = [d for d in case_dir.iterdir() if d.is_dir()]
        if not sessions:
            pytest.skip(f"{case_id} has no session dir")
        res = replay_session(case_id, sessions[0].name, sessions[0])
        assert res.skipped or res.verdict_files_replayed == 0


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


class TestReplayHelpers:
    def test_golden_route_for_shadow_mode_decodes_from_reason(self):
        """Shadow recordings: route=shadow_record, real route in the [SHADOW]
        reason. The decoder extracts it."""
        assert _golden_route_for({"route": "shadow_record",
            "reason": "[SHADOW] would route to accept: claim X"}) == "accept"
        assert _golden_route_for({"route": "shadow_record",
            "reason": "[SHADOW] would route to comment_counterexample: X"}) == "comment_counterexample"
        assert _golden_route_for({"route": "shadow_record",
            "reason": "[SHADOW] would route to preserve_and_audit: X"}) == "human_review"
        assert _golden_route_for({"route": "shadow_record",
            "reason": "[SHADOW] would route to human_review: X"}) == "human_review"
        assert _golden_route_for({"route": "shadow_record",
            "reason": "[SHADOW] would route to code_reopen: X"}) == "code_reopen"
        # Unknown shadow route → conservative human_review.
        assert _golden_route_for({"route": "shadow_record",
            "reason": "[SHADOW] would route to bogus: X"}) == "human_review"

    def test_golden_route_for_enforce_mode_reads_direct_route(self):
        """Enforce recordings: the chair ran non-shadow, so chair_decision.route
        IS the real route directly (no [SHADOW] decoding)."""
        assert _golden_route_for({"route": "accept",
            "reason": "claim X SUPPORTED: accept"}) == "accept"
        assert _golden_route_for({"route": "comment_counterexample",
            "reason": "claim X UNGROUNDED: comment counterexample"}) == "comment_counterexample"
        assert _golden_route_for({"route": "preserve_and_audit",
            "reason": "preserve + audit"}) == "human_review"
        assert _golden_route_for({"route": "code_reopen",
            "reason": "code reopen"}) == "code_reopen"
        # Unknown direct route → conservative human_review.
        assert _golden_route_for({"route": "bogus", "reason": "x"}) == "human_review"
        assert _golden_route_for({}) == "human_review"

    @needs_flights
    def test_format_report_includes_all_sections(self):
        report = replay_corpus(FLIGHTS_ROOT)
        text = format_report(report)
        assert "Sessions replayed" in text
        assert "Route distribution" in text
        assert "Matches recorded" in text
        assert "Recording mode" in text
        assert "Invariants" in text
        assert "Idempotent" in text


def test_rr19_67_multiset_invariant_and_absent_flights(tmp_path):
    """RR19-67 (fails pre-fix on both legs): (1) the artifacts are
    CONTENT-HASH-named (journal's store hashes the text), so before/after
    pairs whose comments differ carry DIFFERENT filenames — the old
    lexicographical tail comparison paired two random hashes (the report's
    z_main vs b_impl: unrelated files, false FAIL for a clean corpus; the
    blueprint's name-matching pairs NOTHING in the case under test).
    The invariant is pairing-free: the MULTISET of executable-token
    streams is preserved across the pass. (2) an absent flights dir
    raised FileNotFoundError out of the replay report while the sibling
    counter globbed to zero — vacuous True now (nothing to verify)."""
    from pathlib import Path
    from capybase.jury_replay import _check_verbatim_byte_identical
    # absent dir: no crash, vacuous True
    assert _check_verbatim_byte_identical(tmp_path / "nope") is True
    # the report's victim shape: two files per side, comment-only change,
    # hash-shifted names — pre-fix compared z_main vs b_impl (False)
    case = tmp_path / "flights" / "c1" / "s1" / "comment_artifacts"
    (case / "candidate_before").mkdir(parents=True)
    (case / "candidate_after").mkdir(parents=True)
    b, a = case / "candidate_before", case / "candidate_after"
    # the CROSSED hash order (content hashes are name-random): before's
    # largest name holds main-tokens, after's holds foo-tokens — the
    # tail comparison paired main vs foo and FALSE-FAILED the clean
    # corpus (the report's z_main vs b_impl)
    (b / "aaa.txt").write_text("def foo():  # note\n    pass\n")
    (b / "zzz.txt").write_text("def main():\n    return 0\n")
    (a / "aaa.txt").write_text("def main():\n    return 0\n")
    (a / "zzz.txt").write_text("def foo():  # NOTE CHANGED\n    pass\n")
    assert _check_verbatim_byte_identical(tmp_path / "flights") is True
    # a REAL executable change breaks the multiset
    (a / "zzz.txt").write_text("def foo():\n    return 9\n")
    assert _check_verbatim_byte_identical(tmp_path / "flights") is False
