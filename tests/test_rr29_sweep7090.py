"""REVIEW-REPORT-17 / Round 29 remainder sweep — RR29-70..90 (21
findings): the interactive invariants (70/78/80), the era-cache and
watchdog scoping (71/75), lint/zealous/deletion attribution
(72/74/76/77/86), the plan-oracle creation fidelity (73), the dead
table entries (79), calibration serialization (81), provenance bases
(82), the review bundle's honesty (83/87), the replay-plan verifier
and signature (84/88), co_await (85), and the fixed-width vector and
family ValueError (89/90)."""

import pytest
from pathlib import Path
from types import SimpleNamespace as NS

REPO = Path(__file__).resolve().parent.parent
ORCH = REPO / "src/capybase/orchestrator.py"


# ------------------------------------------------------------- behavioral

def test_rr29_72_lint_detection_demands_the_base_span():
    """RR29-72 (fails pre-fix): matching the replacement alone let a
    single unrelated edit (flag = 1 -> flag = true) fabricate
    ("TRUE","true") and rewrite every whole-word TRUE in the file."""
    from capybase.structural_resolver import (
        _detect_lint_transforms_from_ops)
    # a real int-to-bool edit: replacement matches, base does NOT
    assert _detect_lint_transforms_from_ops(
        [(0, 1, ["true"])], ["1"]) == []
    # a genuine TRUE->true lint edit: both sides match the pair
    assert _detect_lint_transforms_from_ops(
        [(0, 1, ["true"])], ["TRUE"]) == [("TRUE", "true")]


def test_rr29_74_interior_deletion_under_shrinkage_declines():
    """RR29-74 (fails pre-fix): the deletion branch's offset
    arithmetic conceded interior deletions whenever ANY content
    shrank — the tail-consistency law (r_end == span_end) now
    separates them. RR31-02 tightened the tail arm further:
    coverage additionally demands the emitted block EQUAL the
    unchanged base prefix (content-verified tail deletion)."""
    from capybase.structural_resolver import _region_covered
    _base = ["A", "B", "C", "D", "E"]
    assert _region_covered(
        emitted=["X"], span_start=1, span_end=4,
        r_start=2, r_end=3, r_replacement=[],
        base_lines=_base) is False
    assert _region_covered(
        emitted=["B"], span_start=1, span_end=4,
        r_start=2, r_end=4, r_replacement=[],
        base_lines=_base) is True


def test_rr29_75_flickering_position_never_resets_the_watchdog():
    """RR29-75 (fails pre-fix): an alternating None/(2,5) read at
    frozen HEAD counted the recovery step as progress forever; the
    anchor is the LAST KNOWN position now."""
    from capybase.orchestrator import _continue_made_progress
    # the glitch itself: tolerated once (the existing s27-67 law)
    assert _continue_made_progress(
        "aaa", "aaa", None, (2, 5), True, last_known_pos=(2, 5))
    # the recovery: the position did NOT move from the anchor
    assert _continue_made_progress(
        "aaa", "aaa", (2, 5), None, True, last_known_pos=(2, 5)) is False
    # the follow-up None (a None RUN): no grant twice in a row
    assert _continue_made_progress(
        "aaa", "aaa", None, None, True, last_known_pos=(2, 5)) is False
    # a real move from the anchor is still progress
    assert _continue_made_progress(
        "aaa", "aaa", (3, 5), None, True, last_known_pos=(2, 5))


def test_rr29_81_isotonic_replay_is_byte_identical():
    """RR29-81 (fails pre-fix): the persisted block-END pairs dropped
    the block START and the replay linearly interpolated where the
    live fit is a step (the report's exact trace: live f(0.33)=0.5,
    old replay 0.3)."""
    from capybase.stats import isotonic_fit
    from capybase.embeddings_calibration import _apply_isotonic
    xs = [0.30, 0.31, 0.35, 0.90]
    ys = [0, 1, 0, 1]
    f = isotonic_fit(xs, ys)
    pts = list(f.isotonic_points)
    assert abs(f(0.33) - _apply_isotonic(pts, 0.33)) < 1e-12
    for x in (0.1, 0.30, 0.31, 0.32, 0.33, 0.34, 0.35, 0.5,
              0.89, 0.90, 0.95, 1.5):
        assert abs(f(x) - _apply_isotonic(pts, x)) < 1e-12, x


def test_rr29_82_decorated_provenance_is_llm_work():
    """RR29-82 (fails pre-fix): exact membership classified
    plain_llm+intent_coverage as deterministic — the drift advisory
    silently lost for every decorated model provenance."""
    from capybase.provenance import (base_provenance, is_valid,
                                     provenance_label)
    assert base_provenance("plain_llm+intent_coverage") == "plain_llm"
    assert base_provenance("plain_llm") == "plain_llm"
    assert base_provenance("") == ""
    assert is_valid("plain_llm+intent_coverage")
    assert provenance_label("plain_llm+intent_coverage") == "LLM"
    # MOVED LAW (RR42-01 / RF-869): the drift gate's classification left
    # orchestrator._step_mechanism for provenance.step_mechanism — the
    # source-text check on the old inline `base_provenance(p) in
    # llm_markers` is carried to the behavior it guarded.
    from capybase.provenance import step_mechanism
    assert step_mechanism(["plain_llm+intent_coverage"]) == "llm"
    assert step_mechanism(["plain_llm+intent_coverage",
                           "deterministic_structural"]) == "mixed"
    src = ORCH.read_text()
    assert "stale inline copy is GONE" in src


def test_rr29_83_bundle_failure_signals_and_none_metadata():
    """RR29-83 (fails pre-fix): _metadata_dict raised on a None
    structural_metadata and the swallowed failure returned the SAME
    path callers print (a missing artifact indistinguishable from a
    complete one)."""
    from capybase.escalation import _metadata_dict, write_review_bundle
    unit = NS(structural_metadata=None)
    assert _metadata_dict(unit, "provenance") == {}
    # the wrapper returns None on failure (never raises, s27-74)
    class _BoomPaths:
        final = Path("/nonexistent-dir-xyz/final")

    class _ImplBoom:
        pass

    import capybase.escalation as _esc
    orig = _esc._write_review_bundle_impl
    _esc._write_review_bundle_impl = \
        lambda *a, **k: (_ for _ in ()).throw(OSError("disk full"))
    try:
        assert write_review_bundle(
            _BoomPaths(), reason="x") is None
    finally:
        _esc._write_review_bundle_impl = orig


def test_rr29_84_operations_bind_to_accounted_states():
    """RR29-84 (fails pre-fix): an operation for a no-edit state (or
    an oid absent from the accounting) executed with zero accounting
    lines."""
    from capybase.replay_plan import (ReplayObligationState,
                                      ReplayOperation, ReplayPlan,
                                      verify_replay_plan)
    hand = ReplayPlan(source_commit="c", target_tree="t")
    hand.obligation_states["O1"] = \
        ReplayObligationState.ALREADY_SATISFIED
    hand.obligation_states["O2"] = \
        ReplayObligationState.DIRECT_TRANSPORT
    hand.operations = [
        ReplayOperation(obligation_id="rogue", file="a.py",
                        span=(0, 1), content=("x",), via="direct"),
        ReplayOperation(obligation_id="O1", file="a.py",
                        span=(1, 2), content=("y",), via="direct"),
        ReplayOperation(obligation_id="O2", file="a.py",
                        span=(2, 3), content=("z",), via="direct"),
    ]
    reasons = verify_replay_plan(hand, [])
    assert any("rogue: operation on a missing state" in r
               for r in reasons), reasons
    assert any("O1: operation on a already_satisfied state" in r
               for r in reasons), reasons


def test_rr29_85_co_await_is_a_usage_not_a_declaration():
    """RR29-85 (fails pre-fix): 'co_await foo;' classified as a
    declaration of foo (its coroutine siblings were present; the
    one that appears as 'keyword identifier;' was omitted)."""
    from capybase.signature_repair import find_declaration_lines
    assert find_declaration_lines(["co_await foo;"], "foo") == []


def test_rr29_88_signature_fields_are_delimiter_framed():
    """RR29-88 (fails pre-fix): oid "b:c" + file "d" and oid "b" +
    file "c:d" rendered the SAME ':'-joined signature — identical
    plan_ids, the store's dedup dropping the second distinct plan."""
    from capybase.replay_plan import ReplayOperation, ReplayPlan

    def _plan(oid, file):
        p = ReplayPlan(source_commit="c", target_tree="t")
        p.operations = [ReplayOperation(
            obligation_id=oid, file=file, span=(0, 1),
            content=("x",), via="direct")]
        return p

    assert _plan("b:c", "d").plan_id != _plan("b", "c:d").plan_id


def test_rr29_90_null_costs_raise_the_family_valueerror():
    """RR29-90 (fails pre-fix): tuple(None) raised TypeError before
    the narrated ValueError guard could speak."""
    import json
    from capybase.ladder import LadderPlan, RiskFactor, SemanticLadder
    lad = SemanticLadder()
    plan = lad.level_for([RiskFactor.CPP_API_EVOLUTION], 64)
    for bad in (None, 5, "abc"):
        d = plan.to_dict()
        d["costs"] = bad
        with pytest.raises(ValueError, match="costs"):
            LadderPlan.from_dict(d)
    # the round trip itself still holds
    rt = LadderPlan.from_dict(json.loads(json.dumps(plan.to_dict())))
    assert rt == plan


# --------------------------------------------------------- source census

def test_rr29_70_71_76_77_78_79_80_86_87_89_source_laws():
    # RF-811 moved-law carry: the class source spans the concern
    # mixins; the sweep reads all four.
    orch = ORCH.read_text() + "".join(
        (REPO / f"src/capybase/{_m}.py").read_text()
        for _m in ("test_execution", "reporting", "interactive"))
    # 70: the re-offer edit success consumes the file's units
    assert "file_consumed = False" in orch
    assert "if aborted or file_consumed:" in orch
    # 71: the era caches join the step reset sweep
    i = orch.index("_ra_refuted")
    sweep = orch[i:i + 2500]
    assert "self._step_file_era = {}" in sweep
    assert "self._step_file_sides = {}" in sweep
    # 75: the loop maintains the anchor
    assert "last_known_pos=_last_known_pos" in orch
    assert "_last_known_pos = _pos_now" in orch
    # 76: the basename map prunes like the stem map
    assert "_basename_counts" in orch
    assert "del _merged_by_basename[_bn]" in orch
    # 77: the build tree is consulted first
    assert "for root in (test_cwd" in orch
    # 78: both docstrings state the no-inline-gate posture
    assert "no inline whole-file + test re-gate" in orch
    assert "deliberately staged" in orch
    # 80: the P2 outcome rides the whole-file carrier, gated
    assert "_outcome_p2 = _UO_p2(unit=_wf_unit)" in orch
    assert "if unit.marker_span is not None:" in orch
    # 83: the bundle prints are failure-aware
    assert "review bundle NOT written" in orch
    # 86: the micro-patch anchor filters on the diagnostic's file
    assert "_P_mp(m.group(1)).name != _P_mp(path).name" in orch


def test_rr29_73_79_87_89_module_laws():
    po = (REPO / "src/capybase/plan_oracle.py").read_text()
    assert "ls-tree" in po and "120000" in po and "100755" in po
    assert "never a fabricated verdict" in po
    sr = (REPO / "src/capybase/structural_resolver.py").read_text()
    # 79: the dead entries are gone, the residual documented
    assert '"std::size_t": "size_t"' not in sr
    assert "dead\n    # from birth" in sr or "dead" in sr
    esc = (REPO / "src/capybase/escalation.py").read_text()
    # 87: alternates ride the blockquote
    assert "RR29-87" in esc and "- explanation:" in esc
    # 83: atomic replace + None-on-failure
    assert "os_atomic.replace" in esc or "_os_atomic.replace" in esc
    assert "return None" in esc
    rf = (REPO / "src/capybase/routing_features.py").read_text()
    # 89: the vector is fixed-width
    assert rf.count('name="lineage_strength"') >= 3
    assert 'value=None' in rf
