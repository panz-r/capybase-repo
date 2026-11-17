"""REVIEW-REPORT-16 / RR28-14 — the s27-71 missing-evidence mirror
extended to the marker oracle, and the whole-file leak key reaches the
STOP channel."""


def test_rr28_14_marker_oracle_mirror_and_the_whole_file_key():
    """RR28-14 (fails pre-fix): features with NO marker key read as
    clean (pass-by-absence) and the whole-file leak wrote a key the
    acceptance never read. Both legs now: missing degrades to B
    (never AUTO_APPLY), the whole-file key drives the STOP."""
    from unittest.mock import Mock
    from capybase.acceptance import decide

    def mk(features, prov="exact_history_reuse", unit="u1"):
        o = Mock()
        o.superseded = False
        o.accepted = Mock(provenance=prov,
                          suspected_validator_error=False)
        o.validation = Mock(features=features, warnings=[])
        o.unit = Mock(unit_id=unit)
        return o

    # leg 1: no marker oracle ever ran -> degrade to B, never AUTO_APPLY
    d = decide([mk({"syntax_passed": True})], tests_passed=True)
    assert d.decision == "PROPOSE_FOR_REVIEW", d
    assert any("marker oracle missing" in r for r in d.reasons)
    # control: the key present-and-clean keeps Tier A
    d2 = decide([mk({"syntax_passed": True,
                     "markers_remaining": False})], tests_passed=True)
    assert d2.decision == "AUTO_APPLY"
    # leg 2: the whole-file leak key reaches the STOP channel
    d3 = decide([mk({"syntax_passed": True,
                     "markers_remaining": False,
                     "whole_file_markers_remaining": 1})],
                tests_passed=True)
    assert (d3.tier, d3.decision) == ("C", "STOP"), d3
