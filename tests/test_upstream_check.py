"""M8 / RP6 (S29-313b, M8-G): already-upstream/subsumed detection —
the five-level proof chain, strongest-first; SATISFIED requires the
chain, never absence-of-difference; the P57 verifier re-checks every
claim from primitives; the whole-commit skip decision.
"""

from __future__ import annotations

from tests.candidate_transformation import CandidateTransformation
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

# RR57-93 LAW-MOVED: marker + evolution parse on the SAME line.
STRONG_PROOF = (
    "proven evolution: foo -> bar (attributed edit + 7 migrated "
    "sites); the new form subsumes the effect: bar(a) covers every "
    "call foo(a) served",)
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


def test_level2_exact_postimage_local_to_the_span():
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
    # upstream landed it at 3-4, one line off the obligation's mapped
    # span (4, 4) — inside the locality window: the obligation's own
    # site, match marked LOCAL (FU-PH15-5)
    assert v.where == ("net.py", 3, 4)
    assert "local match" in v.evidence[0]


def test_level2_distant_lookalike_never_satisfies():
    """FU-PH15-5, the sqlite-0117 shape: the postimage exists verbatim
    in the target — at a DIFFERENT handler ~130 lines from the
    obligation's mapped site. The retired anywhere-in-T containment
    proved it (and the five skipped operations were exactly the five
    buffer defects: the dropped `int iMeta; int iGen;` among them)."""
    decl = ("  int iMeta;", "  int iGen;")
    far = [f"line {i}" for i in range(1, 131)]
    texts = {"src/vdbe.c":
             "\n".join(["case OP_Transaction: {", "  Btree *pBt;"]
                       + far
                       + ["case OP_VerifyCookie: {"] + list(decl))}
    o = _ob("src/vdbe.c:insert:28", path="src/vdbe.c",
            postimage=decl, span=(2, 1))
    v = check_obligation_upstream(o, target_texts=texts)
    assert not v.satisfied, (
        "a lookalike block 130 lines from the obligation's site is "
        "not the obligation's effect — the op must transport")


def test_level2_single_line_needs_the_exact_site():
    """FU-PH15-5 round 2 (the R6 live read): both `res = 0;`
    obligations were proven 'local' by the SAME coincidental line a
    few lines inside the ±5 window, and the `}` likewise — a
    single-line block gets NO window: it satisfies only when it
    already sits at the insert position itself."""
    near = "\n".join(f"pad{i}" for i in range(1, 10))
    texts = {"src/vdbe.c":
             f"{near}\nres = 0;\nmore\nmore2\n"}   # the lookalike at 10
    # the obligation inserts at line 8 — the lookalike at 10 is two
    # lines inside the old ±5 window and MUST NOT satisfy
    o = _ob("src/vdbe.c:insert:35", path="src/vdbe.c",
            postimage=("res = 0;",), span=(8, 7))
    v = check_obligation_upstream(o, target_texts=texts)
    assert not v.satisfied
    # ...but when the line already sits AT the insert position, the
    # obligation is genuinely a no-op
    o2 = _ob("src/vdbe.c:insert:36", path="src/vdbe.c",
             postimage=("res = 0;",), span=(10, 9))
    v2 = check_obligation_upstream(o2, target_texts=texts)
    assert v2.satisfied and v2.where == ("src/vdbe.c", 10, 10)


def test_level2_multiline_keeps_anchor_fuzz():
    # a multi-line block within the ±5 window of its span is the same
    # code under anchor fuzz — still satisfied
    body = ("int f(void) {", "  return 1;", "}")
    pad = "\n".join(f"x{i}" for i in range(1, 7))
    texts = {"a.c": f"{pad}\n" + "\n".join(body) + "\n"}
    o = _ob("O1", path="a.c", postimage=body, span=(4, 3))
    v = check_obligation_upstream(o, target_texts=texts)
    assert v.satisfied and "local match" in v.evidence[0]


def test_level2_spanless_needs_unique_multiline():
    # no usable span: a UNIQUE multi-line block still proves presence
    # MOVED-LAW (RR38-29): the unique branch now requires the preimage
    # GONE (the single-line branch's own RR18-26 law, carried) — a
    # unique lookalike while the old form survives verbatim elsewhere
    # proves nothing. The old fixture's preimage ("x") happened to be
    # the text's first line; the honest shape is a REPLACED old form.
    o = _ob("O1", postimage=("def f():", "    return 1"), span=(0, 0),
            preimage=("def g():",))
    texts = {"net.py": "x\ndef f():\n    return 1\n"}
    v = check_obligation_upstream(o, target_texts=texts)
    assert v.satisfied and "unique match" in v.evidence[0]
    # the preimage-still-present shape declines (the lookalike class)
    o_old = _ob("O3", postimage=("def f():", "    return 1"),
                span=(0, 0), preimage=("x",))
    v_old = check_obligation_upstream(o_old, target_texts=texts)
    assert not v_old.satisfied
    # ...but a single-line block never does — the lookalike class
    # (`res = 0;`, `}`, declarations) that C idioms repeat everywhere
    o2 = _ob("O2", postimage=("res = 0;",), preimage=(),
             span=(0, 0))
    assert not check_obligation_upstream(
        o2, target_texts={"net.py": "res = 0;\n"}).satisfied
    # ...and a multi-hit block never does either
    o3 = _ob("O3", postimage=("a", "b"), span=(0, 0))
    assert not check_obligation_upstream(
        o3, target_texts={"net.py": "a\nb\nx\na\nb\n"}).satisfied


def test_level2_spanless_single_line_replace_with_preimage_gone():
    """FU-PH15-5 round 3 (the whole-commit-skip regression the gate
    caught): the satisfied replace's preimage anchor is often GONE
    (the effect already happened — why else would it satisfy), so the
    span is unusable; the unique postimage + the ABSENT old form
    still proves the change landed."""
    o = _ob("O1", path="f.py", preimage=("b",),
            postimage=("C2",), span=(0, 0))
    texts = {"f.py": "a\nC2\nd\ne\n"}
    v = check_obligation_upstream(o, target_texts=texts)
    assert v.satisfied and "unique match" in v.evidence[0]
    # ...but with the old form STILL present, the change has not
    # happened — one lookalike occurrence proves nothing
    texts_stale = {"f.py": "a\nC2\nb\nd\n"}
    assert not check_obligation_upstream(
        o, target_texts=texts_stale).satisfied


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
    o = _ob("O2", postimage=("    return foo(1)",), span=(2, 2))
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
    o = _ob("O1", postimage=("    return foo(1)",), span=(1, 1))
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
    o_sat = _ob("O1", postimage=("x = 2",), span=(1, 1))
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


def test_level3_an_operator_tailed_old_form_is_a_use():
    """The old form ends in an operator's punctuation, as a C++ overload
    does. The word-boundary pattern demanded a word character after it, so
    the postimage never "used" the old form: a rename that had satisfied
    the obligation upstream stayed unproven at this level."""
    o = _ob("O2", postimage=("    return a.operator+(b);",), span=(1, 1))
    texts = {"net.py": "    return a.add(b);\n"}
    v = check_obligation_upstream(
        o, target_texts=texts,
        transformations=[_t(old="operator+", new="add", oid="O2")])
    assert v.satisfied
    assert v.level is UpstreamEvidenceLevel.MAPPED_TRANSFORMATION
    assert v.symbols == ("operator+", "add")


def test_an_operator_tailed_old_form_still_stops_at_its_own_end():
    """The longer operators sharing the prefix are not the old form: the
    rewrite leaves them as they are, as plan adaptation's does."""
    from capybase.upstream_check import _rewrite, _uses_symbol
    assert _uses_symbol(["x = a.operator+(b);"], "operator+") is True
    assert _uses_symbol(["x = a.operator+=(b);"], "operator+") is False
    assert _uses_symbol(["x = a.operator++();"], "operator+") is False
    assert _rewrite(["x = a.operator+(b);"], "operator+", "add") == (
        "x = a.add(b);",)
    assert _rewrite(["x = a.operator+=(b);"], "operator+", "add") == (
        "x = a.operator+=(b);",)


def test_level3_bystander_does_not_shadow_the_applicable():
    # the climb skips inapplicable transformations (the word-
    # boundary applicability guard) — an earlier bystander in the
    # list cannot starve the applicable one behind it
    o = _ob("O2", postimage=("    return foo(1)",), span=(1, 1))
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
    o_sat = _ob("O1", postimage=("x = 2",), span=(1, 1))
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


def test_rr14_23_missing_file_is_no_lines():
    """RR14-23 (fails pre-fix): _lines(None) fabricated a phantom
    blank line (Python's "".split semantics) — a missing target file
    matched any empty postimage and certified the deletion SATISFIED
    at EXACT_POSTIMAGE in a file that does not exist in the target
    tree. A missing file is NO lines; the verdict declines."""
    from capybase.upstream_check import _lines, check_obligation_upstream
    from types import SimpleNamespace as NS
    assert _lines(None) == []
    ob = NS(obligation_id="o1", path="gone.rs", operation="DELETE",
            preimage=("fn old() {}\n",), postimage=("",), state=None)
    v = check_obligation_upstream(ob, target_texts={})
    assert v.satisfied is False
    # control: an EXISTING target still evaluates (empty text, no hit)
    ob2 = NS(obligation_id="o2", path="e.rs", operation="DELETE",
             preimage=("fn old() {}\n",), postimage=("",), state=None)
    assert check_obligation_upstream(
        ob2, target_texts={"e.rs": "\n"}).satisfied is False


def test_rr18_25_qualified_and_templated_symbols_parse():
    """RR18-25 (fails pre-fix): the evolution parse captured \\w+ —
    qualified paths (engine::v2::NewDriver, os.path.exists) and
    template parameters (std::vector<int>) halted the match, the
    parse returned ('', ''), and verdict.symbols degraded to None
    for exactly the modern-language shapes Level-4 subsumption
    exists to certify."""
    from capybase.upstream_check import _symbols_from
    assert _symbols_from(
        ["proven evolution: engine::OldDriver -> "
         "engine::v2::NewDriver"]) == \
        ("engine::OldDriver", "engine::v2::NewDriver")
    assert _symbols_from(
        ["proven evolution: os.path.exists -> "
         "pathlib.Path.exists"]) == \
        ("os.path.exists", "pathlib.Path.exists")
    assert _symbols_from(
        ["proven evolution: std::vector<int> -> std::span<int>"]) \
        == ("std::vector<int>", "std::span<int>")
    assert _symbols_from(
        ["proven evolution: old_sym -> new_sym"]) == \
        ("old_sym", "new_sym")            # plain shape unchanged
    assert _symbols_from([]) == ("", "")  # absent stays absent


def test_rr18_26_ambient_single_line_never_certifies_globally():
    """RR18-26 (fails pre-fix): the span-less single-line replace
    path certified ANY uniquely-occurring line whose preimage was
    absent — including ambient idiom (`return False`, `pass`,
    `res = 0;`) whose single occurrence in a distant, unrelated
    helper is happenstance, not proof the change landed upstream."""
    from capybase.upstream_check import _postimage_satisfies
    # The report's victim: the sole `return False` in a 5,000-line
    # file sits in an unrelated helper at ~line 3200.
    hay = [f"pad_{i}" for i in range(1, 5000)]
    hay[3199] = "def is_empty():"
    hay.insert(3200, "    return False")
    assert _postimage_satisfies(
        hay, ["    return False"], (0, 0),
        preimage=["    return None"]) == ("", None)
    # The same disease on the other ambient shapes (incl. the
    # trailing-; C-family form and the docstring's own `res = 0;`).
    assert _postimage_satisfies(
        ["x", "    pass", "y"], ["    pass"], (0, 0),
        preimage=["    old"]) == ("", None)
    assert _postimage_satisfies(
        ["x", "  res = 0;", "y"], ["  res = 0;"], (0, 0),
        preimage=["  res = 1;"]) == ("", None)
    assert _postimage_satisfies(
        ["x", "return False;", "y"], ["return False;"], (0, 0),
        preimage=["return None;"]) == ("", None)
    # Controls: a line specific enough to own its text still
    # certifies (the whole-commit-skip bread and butter — the
    # existing `C2` pin covers the short-identifier shape).
    assert _postimage_satisfies(
        ["a", "    self._cache.clear_all()", "b"],
        ["    self._cache.clear_all()"], (0, 0),
        preimage=["    self._cache.reset()"]) == ("unique", (2, 2))


def test_rr22_04_rewrite_substitutes_literally():
    """RR22-04 (fails pre-fix): the replacement rode re.sub's TEMPLATE
    grammar — a backslash-bearing symbol either CRASHED (re.error:
    invalid group reference / bad escape, aborting the whole upstream
    verification) or, for valid template escapes, SILENTLY CORRUPTED
    the text (C:\\test became C:<TAB>est). The callable replacement
    substitutes LITERALLY; the same law applied to the rx.sub(new,...)
    twins in cluster_repair._rewrite_identifier and
    repair_task._rewrite_scoped."""
    from capybase.upstream_check import _rewrite
    # the crash victim (probe pre-fix: PatternError bad escape \d)
    out = _rewrite(["use OLD;", "x = OLD"], "OLD", r"prefix_(\d+)_\1")
    assert out == ("use prefix_(\\d+)_\\1;", "x = prefix_(\\d+)_\\1")
    # the silent-corruption victim: a Windows path constant stays byte-exact
    assert _rewrite(["OLD"], "OLD", r"C:\test\new_fn") == \
        (r"C:\test\new_fn",)
    # the twins carry the same law
    from capybase.repair_task import _rewrite_scoped
    text = "int OLD = 1;\nint other = OLD + 2;\n"
    out_s, changed = _rewrite_scoped(
        text, "OLD", r"C:\new\path", (1,))
    assert out_s == "int C:\\new\\path = 1;\nint other = OLD + 2;\n"
    assert changed == [1]


def test_rr25_13_verifier_parity_and_iterator_materialization():
    """RR25-13 (probes verbatim: a verdict claiming b.py certified
    an a.py obligation — reasons []; a single-line postimage NINE
    lines from target_span verified clean; a generator
    transformations exhausted on the first obligation -> [True,
    False]; a generator obligations made the missing-verdicts
    check read [] for an EMPTY report). P57 parity: the verifier
    now re-derives _postimage_satisfies (the FU-PH15-5 law the
    constructor always enforced) and demands the claimed site BE
    the recomputed admissible hit — plus path equality."""
    from dataclasses import dataclass

    @dataclass
    class DummyTrans:
        obligation_id: str
        old_symbol: str
        new_symbol: str

    o1 = _ob("o1", path="a.py", postimage=("return False",),
             span=(10, 10))
    texts = {"a.py": "return False\n" + "pad\n" * 8 + "x\ny\n",
             "b.py": "return False"}
    # cross-file: the claim's file must be the obligation's file
    v_wrong = UpstreamVerdict(
        "o1", True, level=UpstreamEvidenceLevel.EXACT_POSTIMAGE,
        where=("b.py", 1, 1), evidence=("fake",))
    assert any("lives in a.py" in r for r in verify_upstream_report(
        UpstreamReport(verdicts=(v_wrong,)), [o1],
        target_texts=texts))
    # distant same-file lookalike: single-line, no window
    v_far = UpstreamVerdict(
        "o1", True, level=UpstreamEvidenceLevel.EXACT_POSTIMAGE,
        where=("a.py", 1, 1), evidence=("fake",))
    assert any("no admissible hit" in r
               for r in verify_upstream_report(
                   UpstreamReport(verdicts=(v_far,)), [o1],
                   target_texts=texts))
    # honest verdicts still verify clean (the recomputation IS
    # the constructor's own)
    obs = [_ob("O1", postimage=("new_foo(1)",), span=(1, 1)),
           _ob("O2", postimage=("new_bar(2)",), span=(2, 2))]
    good_texts = {"net.py": "new_foo(1)\nnew_bar(2)"}
    trans = (_t(old="foo", new="new_foo", oid="O1"),
             _t(old="bar", new="new_bar", oid="O2"))
    # L2 satisfaction at the exact spans (no transformations)
    rep = check_commit_upstream(obs, target_texts=good_texts)
    assert [v.satisfied for v in rep.verdicts] == [True, True]
    assert verify_upstream_report(
        rep, (o for o in obs), target_texts=good_texts) == []

    # generator inputs: transformations survive past obligation
    # one; obligations survive the verifier's second pass
    from tests.candidate_transformation import CandidateTransformation
    ct = [CandidateTransformation(
        obligation_id="O1", old_symbol="foo",
        new_symbol="new_foo", evidence=("e",)),
        CandidateTransformation(
            obligation_id="O2", old_symbol="bar",
            new_symbol="new_bar", evidence=("e",))]
    alt_texts = {"net.py": "new_foo(1)\nnew_bar(2)"}
    rep_gen = check_commit_upstream(
        obs, target_texts=alt_texts,
        transformations=(t for t in ct))
    assert [v.satisfied for v in rep_gen.verdicts] == [True, True]
    reasons = verify_upstream_report(
        UpstreamReport(verdicts=()),
        (o for o in obs))
    assert reasons == ["['O1', 'O2']: obligations without verdicts"]
