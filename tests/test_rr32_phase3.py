"""REVIEW-REPORT-20 Round 32 — Phase 3 pins (the fix-of-the-fix
wave, group A): RR32-18 (the cap boundary's proof-class gate),
RR32-27 (the skip-collector slot), RR32-19 (occurrence-labeled
order matching), RR32-24 (multi-line annotation balance),
RR32-31 (the exact fragment-count gate)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace as NS

from capybase.outcome_latch import OutcomeLatch

REPO = Path(__file__).resolve().parent.parent


def test_rr32_18_cap_boundary_consults_the_proof_class_gate():
    """RR32-18 (fails pre-fix): _cap_boundary_advisory gated on
    advisory NAMES alone — the third name-only accept (hatch, escape,
    cap boundary); the seats are budget-disjoint, so the common
    <=20-unit regime meets ONLY this ungated one."""
    from capybase.orchestrator import _cap_boundary_advisory as cap
    from capybase.verification import VerificationWarning
    w_bad = VerificationWarning(
        validator="preservation_heuristic", message="one-side copy",
        detail={"exclusive_proof_class": "DELETE_MODIFY"})
    w_ok = VerificationWarning(
        validator="preservation_heuristic", message="m", detail={})
    val = lambda ws: NS(passed=True, hard_failures=[], warnings=ws)
    cand = NS(resolved_text="int x;")
    assert cap(val([w_bad]), cand) is False
    # controls (green both sides)
    assert cap(val([w_ok]), cand) is True
    assert cap(val([]), cand) is True


def test_rr32_27_skip_collector_reads_the_lineage_slot():
    """RR32-27 (fails pre-fix): the skip tuples became
    (cause, lineage, op, lines) but the positional collector read
    slot 0 — the CAUSE string — so _skip_ids contained
    'region_cap'/'no_resolved_entry' and NO real lineage was ever
    excluded: cap-skipped mutations rendered BOTH as skips and as
    notable decisions taken (S31F-FU4 violated by the fix's own
    hunk)."""
    from capybase.comment_reconciler import (
        COMMENT_ACTION_MAX_LINES, CommentAction, CommentPlan,
        render_reconciliation_report)
    plan = CommentPlan(actions=[
        CommentAction(lineage_id="LC1", operation="keep"),
        CommentAction(lineage_id="LC5", operation="delete",
                      reason_code="STALE_NARRATION")])
    rep = render_reconciliation_report(
        plan=plan, succeeded=True, attempts=1,
        skipped_actions=[("region_cap", "LC5", "delete",
                          COMMENT_ACTION_MAX_LINES + 100)])
    assert "Notable decisions:" not in rep    # LC5 is ONLY a skip
    assert "LC5 delete SKIPPED" in rep
    # control (green both sides): an UNSKIPPED mutation stays notable
    plan2 = CommentPlan(actions=[
        CommentAction(lineage_id="LC7", operation="delete",
                      reason_code="STALE")])
    rep2 = render_reconciliation_report(
        plan=plan2, succeeded=True, attempts=1, skipped_actions=[])
    assert "Notable decisions:" in rep2 and "LC7 delete" in rep2


def test_rr32_19_occurrence_labeled_order_matching():
    """RR32-19 (fails pre-fix): the first-occurrence dedup erased
    duplicate-position drift — cur [X,Y,X] vs rep [X,X,Y] both
    reduced to [X,Y] and passed. The order test runs over
    OCCURRENCE-LABELED keys (k-th to k-th): the swap-before-duplicate
    and duplicate-boundary-reorder shapes both fail, the legitimate
    current duplicate insertion passes."""
    from capybase.oversized import one_sided_replayed_bytes as f
    x = "def xtra():\n    return 3\n"
    y = "def ytra():\n    return 4\n"
    a = "def alpha():\n    return 1\n"
    b = "def beta():\n    return 2\n"
    assert f(x + y + x, x + x + y, "python") > 0   # the new victim
    assert f(b + a + b, a + b, "python") > 0       # RR31-07 stays
    assert f(b + a + a, a + b, "python") > 0       # the mirror stays
    # controls (green both sides)
    assert f(a + b + b, a + b, "python") == 0      # legit dup insert
    assert f(x + a + y + b, a + b, "python") == 0  # legit insert
    assert f(a + b, a + b, "python") == 0


def test_rr32_24_multi_line_annotations_balance_across_lines():
    """RR32-24 (fails pre-fix): the annotation scrub's paren scan was
    per-line — a multi-line __attribute__((.., span never balanced
    on its first line and the aggregate stayed invisible to BOTH
    branches. The scrub runs over the whole masked text with the
    balance carried across lines (newlines inside a scrubbed span
    stay newlines: line numbers exact)."""
    from capybase.verification import _c_rawline_dupes
    two = ("struct __attribute__((\n"
           "    packed)) cfg_s { int a; };\n"
           "struct cfg_s { int b; };\n")
    assert _c_rawline_dupes(two) == [("struct", "cfg_s", [1, 3])]
    # controls (green both sides): single-line annotations, the
    # factory law, plain dupes
    ann = ("struct __attribute__((packed)) cfg_s { int a; };\n"
           "struct __attribute__((aligned(8))) cfg_s { int b; };\n")
    assert _c_rawline_dupes(ann) == [("struct", "cfg_s", [1, 2])]
    fact = ("struct Config *config_new(void)\n{\n    return 0;\n}\n"
            "struct Config *config_clone(void)\n{\n    return 0;\n}\n")
    assert _c_rawline_dupes(fact) is None
    assert _c_rawline_dupes(
        "struct A { int x; };\nstruct A { int y; };\n") == \
        [("struct", "A", [1, 2])]


def test_rr32_31_fragment_gate_is_exact_against_the_keep_mask():
    """RR32-31: the regroup gate demands the base's fragment count
    EXACTLY equal the keep-mask's length — _apply_keep enumerates
    keep only, so a SHORT base list IndexErrors and a LONG base list
    silently truncates the tail base fragments out of every sub-unit
    (the RR31-09 gate's `>= n_subs` missed len(keep) > n_subs after
    absorption). The harm, demonstrated at the guarded boundary:
    _apply_keep with a keep mask shorter than the fragment list
    DROPS the tail; the R29-F1 equal-count control keeps its
    regroup."""
    src = (REPO / "src/capybase/conflict_extractor.py").read_text()
    i = src.index("_base_frags = _fragment_at_points(_base_txt, _base_pts)")
    seg = src[i:i + 1000]
    assert "len(_base_frags) == len(keep)" in seg
    # the harm the gate declines: keep enumerates len(keep) legs only
    from capybase.conflict_extractor import _apply_keep
    cur = ["a", "b", "c", "d"]
    cur_kept, rep_kept = _apply_keep(cur, cur, [True, True, True])
    assert cur_kept == ["a", "b", "c"]      # 'd' silently truncated
    # control (green both sides): the R29-F1 regroup shape still works
    import tests.test_rr29_followups as T
    import capybase.conflict_extractor as CE

    def big(name, n):
        return (f"def {name}():\n"
                + "".join(f"    x{i} = {i}\n" for i in range(n))
                + "    return x\n")
    small = "def tiny():\n    return 2"
    base = "\n\n".join([big("alpha", 10), big("beta", 10), small,
                        big("gamma", 10)]) + "\n"
    cur_t = base.replace("x0 = 10", "x0 = 100")
    rep_t = base.replace("x5 = 10", "x5 = 200")
    subs = CE._split_unit_at_entities(
        T._unit(base, cur_t, rep_t), min_region_lines=1, min_sub_lines=8)
    assert len(subs) == 3
    for u in subs:
        assert (u.base.text or "").strip(), u.unit_id


# ---------------------------------------------------------------- 21

def test_rr32_21_membership_gate_carries_the_matchers_spellings():
    """RR32-21 (fails pre-fix): the masked membership gate demanded
    the literal '#include' prefix while the matcher it arms accepts
    '#  include' — a spaced-hash existing line fell out of `have`
    and apply_include_rows inserted a duplicate beside it. Calibrated
    gate: the full matcher cannot run on the masked line (the mask
    blanks the quotes), so the gate is the spelling-tolerant
    directive PREFIX — pure code, never masked."""
    from capybase.member_lookup import _included_paths, apply_include_rows
    spaced = '#  include "z.h"\nint f(void);\n'
    assert _included_paths(spaced) == {"z.h"}
    assert apply_include_rows(spaced, ["z.h"]) is None   # suppressed
    # controls (green both sides): comment ghosts excluded, plain works
    ghost = '/* old:\n   #include "z.h"\n */\nint f(void);\n'
    assert _included_paths(ghost) == set()
    assert apply_include_rows(ghost, ["z.h"]) is not None
    assert _included_paths('#include "z.h"\n') == {"z.h"}


# ---------------------------------------------------------------- 22

def test_rr32_22_planner_union_reads_masked_lines():
    """RR32-22 (fails pre-fix): cross_file_plan's included set
    matched _INCLUDE_LINE on RAW splitlines — a comment-interior
    '#include' classified the genuine include ACTION_ALREADY and the
    deterministic cross-file repair abstained."""
    from capybase.member_lookup import (
        ACTION_ALREADY, ACTION_INCLUDE, MemberLocation, MemberSite,
        ROLE_DEFINITION, cross_file_plan)
    loc = MemberLocation(
        symbol="helper", sites=[
            MemberSite(path="util/helper.h", role=ROLE_DEFINITION,
                       line="void helper(void);")])
    ghost = ('/* legacy:\n   #include "util/helper.h"\n */\n'
             'int f(void);\n')
    plan = cross_file_plan(loc, ghost)
    rows = [(r.path, r.action) for r in plan.rows]
    assert ("util/helper.h", ACTION_INCLUDE) in rows, rows
    # control (green both sides): a genuinely present include
    plan2 = cross_file_plan(loc, '#include "util/helper.h"\n')
    assert [("util/helper.h", ACTION_ALREADY)] == \
        [(r.path, r.action) for r in plan2.rows]


# ---------------------------------------------------------------- 23

def test_rr32_23_strip_covers_its_gates_spellings():
    """RR32-23 (fails pre-fix): the line-zero gate accepts
    \\s*-indented echoes; the per-line strip required the exact
    unindented 'N: ' prefix — an indented echo fired the gate but
    stripped NOTHING and the numbering shipped into the candidate.
    MOVED-LAW PIN (RR34-13): the strip is now DERIVED FROM THE GATE
    — the gate's own regex match is cut (leading whitespace kept),
    so every spelling the gate accepts strips identically by
    construction (the indent law carried; the tab spelling is
    RR34-13's). The helper is module level now (the micro-patch
    arm shares it) and spells the regex against the module's
    own `re`."""
    src = (REPO / "src/capybase/orchestrator.py").read_text()
    i = src.index("def _strip_expected(ln: str, num: int) -> str:")
    seg = src[i:i + 900]
    assert 're.match(rf"(\\s*){num}:\\s", ln)' in seg
    assert "_m.group(1) + ln[_m.end():]" in seg


# ---------------------------------------------------------------- 25

def test_rr32_25_all_subchains_are_candidates_and_heads_only():
    """RR32-25 (fails pre-fix): for ns::Foo::bar the candidate set
    carried only the full chain and the NAMESPACE — evidence failed
    for every three-segment shape (the class Foo, ns::Foo, Foo::bar
    all missed) and ns-qualified merges were falsely attributed on
    linker infra. All contiguous subchains ride now, and the chain
    regex matches def-line HEADS (a def line merely CONTAINING the
    call no longer counts)."""
    from capybase.verification import _linker_definition_evidence as ev
    assert ev("ns::Foo::bar", [   # the class inside the namespace
        "namespace ns {\nclass Foo {\npublic:\n    void bar();\n};\n}\n"
    ]) is True
    assert ev("ns::Foo::bar", [   # the out-of-line method
        "void ns::Foo::bar() { return; }\n"]) is True
    assert ev("ns::Foo::bar", [   # a CALL is not evidence
        "int run() { ns::Foo::bar(); return 0; }\n"]) is False
    assert ev("Foo::bar", ["void Foo::bar() { return 1; }\n"]) is True
    assert ev("Foo::bar", [
        "class Foo {\npublic:\n    void bar();\n};\n"]) is True
    assert ev("Foo::bar", ["class Foo;\n"]) is False   # declaration


# ---------------------------------------------------------------- 26

def test_rr32_26_stems_fold_like_the_directory_tails():
    """RR32-26 (fails pre-fix): the directory tails were case-folded
    (RR31-29) but both stem comparisons stayed byte-sensitive —
    src/Net.c vs src/net.c passed the folded directory check, failed
    the stem check, and read 'sibling': the conflict file's own
    error excused on the file-name axis."""
    from capybase.verification import _cc_attribution as at
    assert at("src/Net.c:1:1: error: bad", "src/net.c") == "conflict"
    # controls (green both sides)
    assert at("tools/net.c:1:1: error: bad", "src/net.c") == "sibling"
    assert at("src/net.c:1:1: error: bad", "src/net.c") == "conflict"


# ---------------------------------------------------------------- 20

def test_rr32_20_decline_exits_restore_the_pre_probe_content():
    """RR32-20 (fails pre-fix): RR31-24's restore wrapped the RAISE
    exit only — the all-declined exit (both sides verify-fail)
    returned None with the LAST PROBED side on disk, and the
    end-of-step sweep stages unresolved-path worktree content."""
    import tests.test_rr31_phase1 as P
    from types import SimpleNamespace as NS

    class FailVer:
        def verify_file(self, path, language, original, units, **kw):
            return NS(passed=False,
                      hard_failures=[NS(message="nope")],
                      resolved_text=None)
    orch = P._24_orch(FailVer())
    out = orch._try_true_side_portfolio(
        "Cargo.lock", "toml", P._CUR_LOCK, P._24_units(),
        per_unit_buffer=P._LOCK, phase1_fast_path=True)
    assert out is None
    assert orch._writes[-1] == P._LOCK, orch._writes[-1]


# ---------------------------------------------------------------- 28

def test_rr32_28_abstained_add_add_no_longer_blocks_the_consult():
    """RR32-28 (fails pre-fix): the disjointness decline keyed on
    the TRIED latch — written BEFORE the ask — so an add/add ABSTAIN
    or wire error permanently blocked the still-due intent consult.
    The decline keys on the DECIDED latch (abstains leave it
    empty)."""
    from capybase.composition_guard import intent_contradiction_consult
    import capybase.composition_guard as cg
    orch = NS(
        config=NS(features=NS(intent_contradiction_consult=True),
                  model=NS(model="m")),
        _step_file_era={"f.py": {"vote": "current"}},
        _add_add_consult_tried={"f.py"},    # TRIED (abstained) —
        _intent_consult_decided=set(),      # never DECIDED
        # MOVED-LAW PIN (RF-702): the consult's latch attribute is
        # the OutcomeLatch now; the ask-happened observable unchanged.
        _intent_consult_tried=OutcomeLatch(),
        _step_file_sides={})
    unit = NS(original_worktree_text="l\n" * 50)
    accepted = [(unit, NS(model_name="other", provenance="x"))]
    real_due = cg.intent_contradiction_due
    cg.intent_contradiction_due = (
        lambda *a, **k: {"high_side": "replayed", "low_side": "current",
                         "base_lines": 50, "union_share": 0.1,
                         "high_churn": 900.0, "low_churn": 100.0,
                         "vote": "current"})
    try:
        intent_contradiction_consult(orch, "f.py", accepted, "b")
    except Exception:
        pass          # the seatless fake; the latch is the observable
    finally:
        cg.intent_contradiction_due = real_due
    assert "f.py" in orch._intent_consult_tried   # the ask HAPPENED


# ---------------------------------------------------------------- 29

def test_rr32_29_producer_scan_uses_the_shared_key_law():
    """RR32-29 (fails pre-fix): the shared-key-parser law (RR31-34)
    landed at _derive only — _touched still skipped unparseable
    keys and kept counting, so a decision whose only producer
    record attached to a bad key lost redundant_support: false
    deprecation telemetry over a decision the same report marks
    unresolved."""
    from capybase.evidence_attribution import _derive
    src = (REPO / "src/capybase/evidence_attribution.py").read_text()
    i = src.index("def _touched")
    seg = src[i:i + 2600]
    # MOVED-LAW PIN (RR34-12): the twin now consumes the parser's
    # UNRESOLVED reason — the decision is skipped WHOLE and counted
    # into the report's census (the [0]-only discard is the bug).
    assert "pkeys, _unres = parse_claim_keys(dec)" in seg
    assert "unresolved_key_decisions.add(id(dec))" in seg
    assert "parse_claim_keys(dec)[0]" not in seg
    assert "except (ValueError, TypeError):\n                    continue" \
        not in seg


# ---------------------------------------------------------------- 30

def test_rr32_30_single_line_identity_uses_the_miners_law():
    """RR32-30 (fails pre-fix): the landed normalization split EVERY
    comma and kept empties; the multi-line form it claims to match
    uses string-masked top-level split_args and DROPS empties —
    foo(a, b,) still split the denominator and f('x,y') vs
    f('x, y') over-joined distinct sites."""
    from capybase.sibling_evidence import mine_call_families
    before = ("def a():\n    old_call(x, y)\n\n"
              "def b():\n    old_call(x, y,)\n\n"
              "def c():\n    old_call(x, y)\n")
    after = before.replace("old_call", "new_call")
    fams = mine_call_families("m.py", before, after, min_repeats=3)
    assert fams and fams[0].independent == 1, \
        [f.arguments for f in fams[0].sites]
    before2 = ("def a():\n    old_call(\"x,y\")\n\n"
               "def b():\n    old_call(\"x, y\")\n\n"
               "def c():\n    old_call(\"x,y\")\n")
    after2 = before2.replace("old_call", "new_call")
    fams2 = mine_call_families("m.py", before2, after2, min_repeats=3)
    assert fams2 and fams2[0].independent == 2, \
        [f.arguments for f in fams2[0].sites]
