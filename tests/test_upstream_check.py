"""M8 / RP6 (S29-313b, M8-G): already-upstream/subsumed detection —
the five-level proof chain, strongest-first; SATISFIED requires the
chain, never absence-of-difference; the P57 verifier re-checks every
claim from primitives; the whole-commit skip decision.
"""

from __future__ import annotations

from capybase.intent_graph import CandidateTransformation
from capybase.patch_map.partial import (
    ObligationState,
    PatchObligation,
)
from capybase.replay_plan import (
    ReplayObligationState,
    build_replay_plan,
)
from capybase.upstream_check import (
    UpstreamEvidenceLevel,
    UpstreamReport,
    UpstreamVerdict,
    check_commit_upstream,
    check_obligation_upstream,
    meets_validation_bar,
    verify_upstream_report,
)

STRONG_PROOF = (
    "proven evolution: foo -> bar "
    "(attributed edit + 7 migrated sites)",
    "the new form subsumes the effect: bar(a) covers every call "
    "foo(a) served")
WEAK_PROOF = ("failed to locate the old form anywhere in the "
              "target",)


def _ob(oid, path="net.py", preimage=("x",), postimage=None,
        span=(4, 4)):
    post = tuple(postimage if postimage is not None else preimage)
    return PatchObligation(
        obligation_id=oid, path=path, operation="MODIFY",
        source_span=span, target_span=span,
        preimage=tuple(preimage), postimage=post,
        state=ObligationState.RESOLVED_RESIDUAL,
        replacement=post)


def _t(old="foo", new="bar", oid="O2"):
    return CandidateTransformation(
        obligation_id=oid, old_symbol=old, new_symbol=new,
        evidence=("attributed edit renames 'foo' -> 'bar'",))


def test_level2_exact_postimage_anywhere_in_the_file():
    o = _ob("O1", postimage=("def use():", "    return bar(1)"))
    texts = {"net.py": ("import core\n"
                        "\n"
                        "def use():\n"
                        "    return bar(1)\n"
                        "\n"
                        "def other():\n"
                        "    pass\n")}
    v = check_obligation_upstream(o, target_texts=texts)
    assert v.satisfied
    assert v.level is UpstreamEvidenceLevel.EXACT_POSTIMAGE
    # upstream landed it at 3-4, NOT at the obligation's mapped
    # span — containment is anywhere, and the claim is structural
    assert v.where == ("net.py", 3, 4)
    assert "holds the postimage verbatim" in v.evidence[0]


def test_absence_of_difference_is_not_a_level():
    # T's region is IDENTICAL to the preimage — "nothing to
    # resolve" — yet the postimage (the commit's effect) is
    # nowhere: that proves NOTHING, and no level fires
    o = _ob("O1", preimage=("x = 1",), postimage=("x = 2",))
    texts = {"net.py": "x = 1\n"}
    v = check_obligation_upstream(o, target_texts=texts)
    assert not v.satisfied
    assert v.level is None
    assert v.via == ""


def test_level3_mapped_transformation():
    o = _ob("O2", postimage=("    return foo(1)",))
    texts = {"net.py": ("def u():\n"
                        "    return bar(1)\n")}
    v = check_obligation_upstream(
        o, target_texts=texts, transformations=[_t()])
    assert v.satisfied
    assert v.level is UpstreamEvidenceLevel.MAPPED_TRANSFORMATION
    assert v.symbols == ("foo", "bar")
    assert v.where == ("net.py", 2, 2)


def test_level3_word_boundary_guard():
    # 'foobar' is not a stale 'foo' call: a substring rewriter
    # would fabricate 'barbar' and "prove" it — the boundary guard
    # declines instead
    o = _ob("O2", postimage=("    return foobar(1)",))
    texts = {"net.py": "    return barbar(1)\n"}
    v = check_obligation_upstream(
        o, target_texts=texts, transformations=[_t()])
    assert not v.satisfied


def test_level4_subsumption_strong_bar():
    o = _ob("O3", postimage=("    return foo(1)",))
    texts = {"net.py": "    unrelated\n"}
    strong = check_obligation_upstream(
        o, target_texts=texts, subsumption_proof=STRONG_PROOF)
    assert strong.satisfied
    assert strong.level is \
        UpstreamEvidenceLevel.REPOSITORY_EVOLUTION
    assert strong.symbols == ("foo", "bar")
    # the weak proof ("failed to locate") NEVER satisfies — the
    # OBSOLETE_WITH_PROOF bar, reused verbatim
    weak = check_obligation_upstream(
        o, target_texts=texts, subsumption_proof=WEAK_PROOF)
    assert not weak.satisfied


def test_level5_validation_markers():
    o = _ob("O4")
    ok = ("target validation passed (compile + tests)",
          "the effect is present: the API is exercised")
    assert meets_validation_bar(ok)
    v = check_obligation_upstream(
        o, target_texts={"net.py": ""}, validation_evidence=ok)
    assert v.satisfied
    assert v.level is UpstreamEvidenceLevel.VALIDATION_EVIDENCE
    # one marker alone is a decline
    half = ("target validation passed (compile + tests)",)
    v2 = check_obligation_upstream(
        o, target_texts={"net.py": ""}, validation_evidence=half)
    assert not v2.satisfied


def test_the_climb_is_strongest_first():
    # provable at L2 AND carrying a subsumption proof: the byte
    # level wins — the chain climbs strongest-first, so a claim
    # never rests on semantics when bytes suffice
    o = _ob("O1", postimage=("    return foo(1)",))
    texts = {"net.py": "    return foo(1)\n"}
    v = check_obligation_upstream(
        o, target_texts=texts, subsumption_proof=STRONG_PROOF)
    assert v.level is UpstreamEvidenceLevel.EXACT_POSTIMAGE


def test_level1_patch_id_proves_every_obligation_and_skips():
    obligations = [_ob("O1"), _ob("O2"), _ob("O3")]
    report = check_commit_upstream(
        obligations, patch_id="pid99",
        upstream_patch_ids={"pid00", "pid99"},
        target_texts={"net.py": "totally different\n"})
    assert all(v.satisfied for v in report.verdicts)
    assert all(v.level is
               UpstreamEvidenceLevel.PATCH_ID_EQUIVALENCE
               for v in report.verdicts)
    assert report.skip_commit
    assert report.summary == ("3/3 ALREADY_SATISFIED -> "
                              "EMPTY COMMIT/SKIP")
    assert verify_upstream_report(report, obligations) == []


def test_partial_satisfaction_never_skips():
    o_sat = _ob("O1", postimage=("x = 2",))
    o_un = _ob("O2", path="other.py", postimage=("y = 9",))
    report = check_commit_upstream(
        [o_sat, o_un],
        target_texts={"net.py": "x = 2\n", "other.py": "y = 1\n"})
    assert report.satisfied_oids == ["O1"]
    assert not report.skip_commit
    assert report.summary == "1/2 ALREADY_SATISFIED"
    assert verify_upstream_report(
        report, [o_sat, o_un],
        target_texts={"net.py": "x = 2\n", "other.py": "y = 1\n"}) \
        == []


def test_empty_ledger_skips_nothing():
    report = check_commit_upstream([], target_texts={})
    assert not report.skip_commit
    assert report.summary == "0/0 ALREADY_SATISFIED"


def test_verifier_rejects_the_tamper_classes():
    o = _ob("O1", postimage=("x = 2",))
    texts = {"net.py": "x = 2\n"}
    honest = check_commit_upstream([o], target_texts=texts)
    assert verify_upstream_report(honest, [o],
                                  target_texts=texts) == []

    def _v(**kw):
        base = dict(obligation_id="O1", satisfied=True,
                    level=UpstreamEvidenceLevel.EXACT_POSTIMAGE,
                    via="postimage verbatim",
                    where=("net.py", 1, 1),
                    evidence=("target net.py holds the postimage "
                              "verbatim (lines 1-1)",))
        base.update(kw)
        return UpstreamVerdict(**base)

    # (a) the claimed lines do NOT hold the postimage
    r1 = honest.__class__(
        verdicts=(_v(where=("net.py", 1, 1)),),
        patch_id=honest.patch_id,
        upstream_patch_ids=honest.upstream_patch_ids)
    bad_texts = {"net.py": "x = 1\n"}       # the block differs
    assert any("not verbatim" in r for r in verify_upstream_report(
        r1, [o], target_texts=bad_texts))
    # (b) satisfied on absence-of-difference prose alone
    r2 = honest.__class__(
        verdicts=(UpstreamVerdict(
            "O1", True,
            evidence=("target shows no difference after the "
                      "change",)),),
        patch_id=honest.patch_id,
        upstream_patch_ids=honest.upstream_patch_ids)
    assert any("absence-of-difference" in r
               for r in verify_upstream_report(r2, [o]))
    # (c) L4 below the bar
    r3 = honest.__class__(
        verdicts=(UpstreamVerdict(
            "O1", True,
            level=UpstreamEvidenceLevel.REPOSITORY_EVOLUTION,
            via="evolution", evidence=WEAK_PROOF),),
        patch_id=honest.patch_id,
        upstream_patch_ids=honest.upstream_patch_ids)
    assert any("strong-evidence bar" in r
               for r in verify_upstream_report(r3, [o]))
    # (d) L1 with an id outside the upstream set
    r4 = honest.__class__(
        verdicts=(UpstreamVerdict(
            "O1", True,
            level=UpstreamEvidenceLevel.PATCH_ID_EQUIVALENCE,
            via="patch-id", patch_id="pidXX",
            evidence=("commit patch-id equals upstream pidXX",)),),
        patch_id=honest.patch_id,
        upstream_patch_ids=frozenset({"pid99"}))
    assert any("not in the upstream set" in r
               for r in verify_upstream_report(r4, [o]))
    # (e) a declined verdict carrying proof-shaped residue
    r5 = honest.__class__(
        verdicts=(UpstreamVerdict(
            "O1", False, level=UpstreamEvidenceLevel.EXACT_POSTIMAGE,
            via="residue"),),
        patch_id=honest.patch_id,
        upstream_patch_ids=honest.upstream_patch_ids)
    assert any("residue" in r for r in verify_upstream_report(
        r5, [o]))
    # (f) duplicate verdicts
    dup = _v()
    r6 = honest.__class__(
        verdicts=(dup, dup), patch_id=honest.patch_id,
        upstream_patch_ids=honest.upstream_patch_ids)
    assert any("duplicate" in r for r in verify_upstream_report(
        r6, [o]))


def test_mapped_claim_recheck_recomputes_the_rewrite():
    # the verifier recomputes the ADAPTED block, not the raw
    # postimage: a hand-built mapped verdict whose claimed lines
    # hold only the un-adapted form is rejected
    o = _ob("O2", postimage=("    return foo(1)",))
    texts = {"net.py": "    return foo(1)\n"}
    forged = UpstreamReport(
        verdicts=(UpstreamVerdict(
            "O2", True,
            level=UpstreamEvidenceLevel.MAPPED_TRANSFORMATION,
            via="mapped foo->bar", symbols=("foo", "bar"),
            where=("net.py", 1, 1),
            evidence=("target net.py holds the mapped "
                      "transformation foo->bar",)),))
    assert any("mapped foo->bar not verbatim" in r
               for r in verify_upstream_report(
                   forged, [o], target_texts=texts))


def test_forged_noop_mapped_pair_rejected():
    # the review's probe, pinned: 'zzz' appears nowhere in the
    # postimage, so the rewrite is a NO-OP and the block's
    # presence is a plain L2 fact — a relabeled claim is not a
    # mapped transformation, and the verifier re-checks
    # applicability instead of trusting the symbols field
    o = _ob("O2", postimage=("    return foo(1)",))
    texts = {"net.py": "    return foo(1)\n"}
    forged = UpstreamReport(
        verdicts=(UpstreamVerdict(
            "O2", True,
            level=UpstreamEvidenceLevel.MAPPED_TRANSFORMATION,
            via="mapped zzz->yyy", symbols=("zzz", "yyy"),
            where=("net.py", 1, 1),
            evidence=("target net.py holds the mapped "
                      "transformation zzz->yyy (lines 1-1)",)),))
    reasons = verify_upstream_report(forged, [o],
                                     target_texts=texts)
    assert any("no-op mapping" in r for r in reasons)


def test_level3_bystander_does_not_shadow_the_applicable():
    # the climb skips inapplicable transformations (the word-
    # boundary applicability guard) — an earlier bystander in the
    # list cannot starve the applicable one behind it
    o = _ob("O2", postimage=("    return foo(1)",))
    texts = {"net.py": "    return bar(1)\n"}
    v = check_obligation_upstream(
        o, target_texts=texts,
        transformations=[_t(old="zzz", new="yyy", oid="O2"),
                         _t(old="foo", new="bar", oid="O2")])
    assert v.satisfied
    assert v.symbols == ("foo", "bar")


def test_the_report_feeds_rp2_satisfied_oids():
    # the seam: the report's evidence-backed satisfied_oids drive
    # RP2's ALREADY_SATISFIED classification; the unproven
    # obligation falls through to the honest RESIDUAL
    o_sat = _ob("O1", postimage=("x = 2",))
    o_un = _ob("O2", path="other.py", postimage=("y = 9",))
    report = check_commit_upstream(
        [o_sat, o_un],
        target_texts={"net.py": "x = 2\n", "other.py": "y = 1\n"})
    plan = build_replay_plan(
        [o_sat, o_un], source_commit="cafe", target_tree="tree1",
        satisfied_oids=report.satisfied_oids)
    assert plan is not None
    assert plan.obligation_states["O1"] is \
        ReplayObligationState.ALREADY_SATISFIED
    assert plan.obligation_states["O2"] is \
        ReplayObligationState.RESIDUAL
