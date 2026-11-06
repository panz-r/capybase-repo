

def test_rr27_07_failing_tests_stop_and_dropped_obligations_block_a():
    """RR27-07 (fails pre-fix on all legs): (A) the step-level test
    gate's EXPLICIT failure was never checked — a D0/D1 resolution
    that breaks the independent test suite AUTO-APPLIED as Tier A
    (probe pre-fix: A/AUTO_APPLY under tests_passed=False), and a
    model-assisted one read 'no test-gate evidence
    (tests_passed=False)' and merely proposed review — False is
    EVIDENCE, None is absence. The module's own axiom decides: hard
    evidence of defects on accepted units is a stop. obligations_
    dropped was computed but never consulted — an accepted unit with
    surviving obligation warnings auto-applied; it now blocks Tier A
    (the resolution is incomplete, review decides). (B) the bare
    'exact_reuse' provenance spelling was absent from the safety map
    — it read None and DECLASSIFIED algebraic D0 reuse to
    model-assisted; and a non-finite syntax_duration_ms crashed
    int() and took the whole evidence envelope down."""
    from unittest.mock import Mock
    from capybase.acceptance import decide, evidence_envelope
    from capybase.langs import safety_class_for

    def mk(prov="deterministic_exact", warnings=None, unit="u1",
           feats=None):
        o = Mock()
        o.superseded = False
        o.accepted = Mock(provenance=prov,
                          suspected_validator_error=False)
        o.validation = Mock(
            features=feats or {"syntax_passed": True,
                               "markers_remaining": False},
            warnings=warnings or [])
        o.unit = Mock(unit_id=unit)
        return o

    # the failing test gate STOPS every tier (pre-fix: A/AUTO_APPLY
    # for D0, B for model-assisted)
    for prov in ("deterministic_exact", "llm"):
        d = decide([mk(prov)], tests_passed=False)
        assert (d.tier, d.decision) == ("C", "STOP"), (prov, d.tier)

    # controls: passing and absent gates keep today's tiers
    assert decide([mk()], tests_passed=True).decision == "AUTO_APPLY"
    assert decide([mk()], tests_passed=None).decision == "AUTO_APPLY"

    # dropped obligations block Tier A — review decides (pre-fix: A).
    # RR33-03 moved the law UP: the fabric adapter has observed
    # obligations_dropped PROOF-CONTRADICT since RR24-23 while this
    # policy held B — two contradictory decision events in one
    # journal; one verdict per evidence kind, the defect axiom stops.
    # RR37-55 moved the formula to producer identity + features (the
    # prose-only Mock shape below modeled the old substring)
    d2 = decide([mk(warnings=[Mock(validator="obligation",
                                   message="resolved text drops a side "
                                           "obligation")],
                    feats={"syntax_passed": True,
                           "markers_remaining": False,
                           "dropped_obligation": True})],
                tests_passed=True)
    assert d2.tier == "C" and d2.decision == "STOP"
    # clean warnings do not block (control)
    assert decide([mk(warnings=[Mock(message="unrelated note")])],
                  tests_passed=True).decision == "AUTO_APPLY"

    # the bare exact_reuse spelling is D0 (pre-fix: None)
    assert safety_class_for("exact_reuse") is not None
    o_reuse = mk(prov="exact_reuse")
    assert decide([o_reuse], tests_passed=None).decision == "AUTO_APPLY"

    # a non-finite duration reads as no measurement (pre-fix:
    # ValueError from int(nan))
    o_nan = Mock()
    o_nan.validation = Mock(features={
        "syntax_passed": True, "syntax_duration_ms": float("nan")})
    assert [e.duration_ms for e in evidence_envelope(o_nan)] == [0]
    o_inf = Mock()
    o_inf.validation = Mock(features={
        "syntax_passed": True, "syntax_duration_ms": float("inf")})
    assert [e.duration_ms for e in evidence_envelope(o_inf)] == [0]
    o_ok = Mock()
    o_ok.validation = Mock(features={
        "syntax_passed": True, "syntax_duration_ms": 12.0})
    assert [e.duration_ms for e in evidence_envelope(o_ok)] == [12]
    # review nit (fails pre-residual-fix): a NUMERIC-STRING duration
    # parsed under the old int(...) and must not silently read 0
    for v, want in (("12", 12), ("12.9", 12), ("nan", 0), ("x", 0)):
        o_s = Mock()
        o_s.validation = Mock(features={
            "syntax_passed": True, "syntax_duration_ms": v})
        assert [e.duration_ms
                for e in evidence_envelope(o_s)] == [want], v
