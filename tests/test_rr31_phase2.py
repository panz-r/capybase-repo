"""REVIEW-REPORT-19 Round 31 — Phase 2 pins (the uncloned-law family):
RR31-22 (timeout head binding in the test runner) and the phase's
remaining findings as they land."""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

REPO = Path(__file__).resolve().parent.parent


def test_rr31_22_pipes_open_timeout_keeps_the_captured_head():
    """RR31-22 (fails pre-fix): the runner's first communicate raising
    TimeoutExpired (the pipes-open child class) discarded the buffers
    capped_communicate had already drained INTO the exception — the
    post-kill drain recovers only OS-pipe residue, so the child's
    printed failure vanished and classify_test_output ran on
    near-zero diagnostics. The exception's head now seeds out/err
    before the drain appends (the _run_shell_tree twin's law)."""
    from capybase.adapters.tests import TestRunner
    runner = TestRunner(SimpleNamespace(repo=_ISOLATED_REPO), timeout_seconds=1.5)
    res = runner.run(
        f"{sys.executable} -u -c "
        f'"print(\'FAILED pipes-open marker\'); import time; '
        f'time.sleep(60)"')
    assert res.timed_out is True
    assert "FAILED pipes-open marker" in (res.stdout or ""), res.stdout
    # the verdict's timeout short-circuit is unchanged — the head
    # rides the DIAGNOSTICS (stdout), not the kind
    assert res.verdict.kind == "timed_out"


# ---------------------------------------------------------------- 03

def test_rr31_03_hoist_guard_counts_masked_braces():
    """RR31-03 (fails pre-fix): the scope-narrowing guard hand-rolled
    a brace-depth series on RAW lines — a string-literal brace
    ('char* s = "{";') inflated the series so a REAL scope dip
    between the hoist destination and a later use read open: the
    hoist narrowed scope, the later use went undeclared, and the
    repaired text failed compile on the rung's own watch."""
    from capybase.verification import hoist_local_declaration as hoist
    buf = ("void f(void) {\n"          # 0
           "    if (c) {\n"            # 1
           "        g(x);\n"           # 2  failing use (depth 2)
           "        char* s = \"{\";\n"    # 3  raw +1, masked 0
           "    }\n"                   # 4
           "    h(x);\n"               # 5  later use at depth 1
           "    int x = 0;\n"          # 6  out-of-order decl
           "}\n")
    assert hoist(buf, "x", use_idx_hint=2) is None
    # control (green both sides): the same dip WITHOUT the string
    # brace declines identically
    buf2 = buf.replace("        char* s = \"{\";\n", "")
    assert hoist(buf2, "x", use_idx_hint=1) is None


# ---------------------------------------------------------------- 05

def test_rr31_05_linker_attribution_demands_definition_evidence():
    """RR31-05 (fails pre-fix): the linker arm flagged
    merge-attribution on a bare \\b{sym}\\b OCCURRENCE in a pristine
    side — a side that merely CALLS the symbol (its definition lives
    in another file) rejected a merge on linker infra the arm was
    built to excuse. The evidence bar is now a DEFINITION (the
    rest-evidence law: declarations dropped), with the demangled
    chain and its outermost class as candidates."""
    from capybase.verification import _linker_definition_evidence as ev
    call_only = "int run(void) { Foo::bar(); return 0; }\n"
    assert ev("Foo", [call_only, "int other(void) { return 1; }\n"]) is False
    assert ev("Foo::bar", ["void Foo::bar() { return 1; }\n"]) is True
    assert ev("Foo::bar",
              ["class Foo {\npublic:\n    void bar();\n};\n"]) is True
    assert ev("parse_v1",
              ["int parse_v1(char* s) { return 0; }\n"]) is True
    # a forward DECLARATION is not evidence
    assert ev("parse_v1", ["int parse_v1(char* s);\n"]) is False


def test_rr31_05_arm_consults_the_evidence_law():
    """RR31-05 wiring (fails pre-fix): the arm calls the
    definition-evidence helper and keeps the demangled-chain
    capture."""
    src = (REPO / "src/capybase/verification.py").read_text()
    i = src.index("_re_link.finditer")
    seg = src[i - 900:i + 900]
    assert "_linker_definition_evidence(" in seg
    assert "(?:::\\w+)*" in seg


# ---------------------------------------------------------------- 06

def test_rr31_06_region_arm_strip_is_position_verified():
    """RR31-06 wiring (fails pre-fix): the region arm clones the
    RR29-50 position-verified strip — line k loses its prefix only
    when it starts with the EXPECTED win_start+k+1 number, so an
    interior '404: \"Not Found\"' content line survives."""
    src = (REPO / "src/capybase/orchestrator.py").read_text()
    form = "ln[len(_exp):] if ln.startswith(_exp) else ln"
    # RR32-23: the region arm moved to the shared _strip_expected
    # helper (lstrip-tolerant, cuts the consumed span) — only the
    # micro-patch site keeps the inline form.
    assert src.count(form) == 1, src.count(form)  # micro-patch only
    assert "def _strip_expected(ln: str, num: int) -> str:" in src
    # the unconditional sub is gone from the region arm
    i = src.index("Dual-shape handler")
    assert '_re_wf.sub(r"^\\s*\\d+:\\s?", "", ln)' not in src[i - 800:i]


# ---------------------------------------------------------------- 08

def test_rr31_08_type_arm_rest_evidence_demands_a_body():
    """RR31-08 (fails pre-fix): the type arm intersected on the BROAD
    extractor, which admits `class Peer;` forward declarations — a
    candidate's genuinely-new `class Peer {...}` was excised on the
    strength of a bare declaration and the repair declined. The rest
    side now demands BODY evidence (a brace on the matched line or
    the next non-blank line; one-line using-aliases stand)."""
    from capybase.orchestrator import (
        _extract_type_definition_names as broad,
        _rest_type_definition_evidence as ev)
    rest = ["class Peer;", "", "class Real {", "    int a;", "};",
            "struct Allman", "{", "    int b;", "};",
            "using Alias = int;"]
    assert "Peer" in broad(rest)          # the broad set admits it
    assert ev(rest) == {"Real", "Allman", "Alias"}


def test_rr31_08_arm_consults_the_rest_evidence_view():
    src = (REPO / "src/capybase/orchestrator.py").read_text()
    i = src.index("Type-level analog (prusaslicer-0008)")
    seg = src[i:i + 1400]
    assert "_rest_type_definition_evidence(" in seg


# ---------------------------------------------------------------- 13

def test_rr31_13_demoted_mode_materializes_absolutely(repo, git_backend):
    """RR31-13 (fails pre-fix): the oracle's chmod was promotion-only
    — a source commit that DEMOTED a file (755 -> 644) left the
    scratch worktree's executable bit intact (the oracle resets onto
    the TARGET, which still carried 755), so the plan tree recorded
    100755 against git's 100644 and a CORRECT plan mismatched."""
    import subprocess
    from corpus._gitshim import git
    from capybase.patch_map.partial import (
        ObligationState, PatchObligation)
    from capybase.plan_oracle import OracleVerdict, run_differential_oracle
    from capybase.replay_plan import build_replay_plan

    def oid(*args):
        return subprocess.run(
            ["git", *args], cwd=repo, capture_output=True, text=True,
            check=True).stdout.strip()

    (repo / "f.py").write_text(BASE)
    git(repo, "add", "-A")
    git(repo, "update-index", "--chmod=+x", "f.py")
    git(repo, "commit", "-q", "-m", "base (f.py executable)")
    git(repo, "checkout", "-q", "-b", "src")
    (repo / "f.py").write_text(BASE.replace("return 1", "return 10"))
    git(repo, "add", "-A")
    git(repo, "update-index", "--chmod=-x", "f.py")
    git(repo, "commit", "-q", "-m", "source: edit + demote f.py")
    git(repo, "checkout", "-q", "main")
    (repo / "g.py").write_text("G = 1\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "target: add g.py")
    git(repo, "checkout", "-q", "src")
    span = (2, 2)
    plan = build_replay_plan(
        [PatchObligation(
            obligation_id="O1", path="f.py", operation="MODIFY",
            source_span=span, target_span=span,
            preimage=("    return 1",),
            postimage=("    return 10",),
            state=ObligationState.RESOLVED_RESIDUAL,
            replacement=("    return 10",))],
        source_commit=oid("rev-parse", "src"),
        target_tree=oid("rev-parse", "main^{tree}"),
        transport_ops={"O1": {"file": "f.py", "span": span,
                              "content": ("    return 10",)}},
    )
    assert plan is not None
    res = run_differential_oracle(
        plan, git_backend,
        source_oid=oid("rev-parse", "src"),
        target_oid=oid("rev-parse", "main"), case="rr31-13")
    assert res.verdict is OracleVerdict.CORRECT, res.mismatch


BASE = ("def a():\n"
        "    return 1\n"
        "\n"
        "def b():\n"
        "    return 2\n")


# ---------------------------------------------------------------- 14

def test_rr31_14_residual_signatures_frame_both_fields():
    """RR31-14 (fails pre-fix): the residual signature ':'-joined the
    obligation id and the free-text reason — an id containing ':' (or
    a reason beginning ':') shifted the boundary and two distinct
    failure modes collided on one plan_id. Both fields are \\x1f
    framed, the proof-signature form directly below."""
    from capybase.replay_plan import ReplayPlan, ReplayResidual
    src = (REPO / "src/capybase/replay_plan.py").read_text()
    # RF-696 extracted the form: every identity-signature builder
    # rides the one _framed helper (no ':'-joined or inline join
    # remains in plan_id)
    assert 'def _framed(*fields) -> str:' in src
    assert '"res:" + _framed(r.obligation_id, r.reason)' in src
    assert 'f"proof:{oid}:' not in src
    # behavior: two residual sets whose ':' join collides but whose
    # (id, reason) pairs differ produce DISTINCT ids
    def _plan_with(residuals):
        return ReplayPlan(
            source_commit="s", target_tree="t",
            operations=[], residuals=residuals)
    p1 = _plan_with([ReplayResidual(obligation_id="a:b", reason="c")])
    p2 = _plan_with([ReplayResidual(obligation_id="a", reason="b:c")])
    assert p1.plan_id != p2.plan_id


# ---------------------------------------------------------------- 15

def test_rr31_15_validation_string_is_origin_aware():
    """RR31-15 (fails pre-fix): the counterexample's validation string
    ordered VERBATIM RESTORE for every UNVERIFIABLE_INHERITED_CLAIM —
    including SYNTHESIZED origins, whose disposition says remove — so
    the CEGIS re-loop's feedback head re-ordered the next proposal to
    preserve the updater's invention through the prompt channel."""
    from types import SimpleNamespace as NS
    from capybase.jury_enforce import EnforcementRouter

    def _outcome(origin):
        claim = NS(claim_id="C1", lineage_id="LC1", text="t",
                   origin=origin, kind="limitation", modality="code")
        from capybase.jury_enforce import EnforcementContext
        from capybase.shadow_jury import JurorVerdict
        verdict = JurorVerdict(
            claim_id="C1", verdict="NON_CHECKABLE", juror="test",
            evidence_ids=["E1"])
        ctx = EnforcementContext(
            session_id="s", frozen_fingerprint="f",
            candidate_fingerprint="f")
        return EnforcementRouter._comment_counterexample(
            NS(), claim, verdict, verdict, NS(), ctx,
            NS(route="comment_counterexample", reason="r",
               evidence_quorum_met=False),
            effective="UNVERIFIABLE_INHERITED_CLAIM")

    syn = _outcome("synthesized")
    assert "must remove the synthesized text" in \
        syn.counterexample.validation_failure
    inh = _outcome("inherited_paraphrase")
    assert "restore the original inherited text verbatim" in \
        inh.counterexample.validation_failure


# ---------------------------------------------------------------- 16

def test_rr31_16_truncation_accounted_defaults_fail_closed():
    """RR31-16 (fails pre-fix): the field defaulted to True — a
    hand-built EnforcementContext(context_truncated=True) that omitted
    it silently read ACCOUNTED (the fail-open default inside the
    fail-closed seat) and the denylist's unaccounted leg was
    structurally unreachable. The default is now False; only the
    RR30-05 handshake sets True."""
    from capybase.jury_enforce import EnforcementContext
    ctx = EnforcementContext(
        session_id="s", frozen_fingerprint="f",
        candidate_fingerprint="f", context_truncated=True)
    assert ctx.truncation_accounted is False
    src = (REPO / "src/capybase/jury_enforce.py").read_text()
    assert "truncation_accounted: bool = False" in src
    # the denylist leg stays armed on the unaccounted state
    i = src.index("context truncation unaccounted for")
    assert "ctx.context_truncated and not ctx.truncation_accounted" in \
        src[i - 200:i]


# ---------------------------------------------------------------- 17

def test_rr31_17_detector_declines_toward_truncated():
    """RR31-17 (fails pre-fix): the window detector guessed
    not-truncated on the ambiguous shapes — a BLANK boundary line
    (python) and a brace in a string literal (brace languages, raw
    count) — leaving real cuts UNSTATED to the jurors."""
    from types import SimpleNamespace as NS
    from capybase.comment_claims import Claim
    from capybase.jury_evidence import build_evidence_packet

    def _claim():
        return Claim(claim_id="LC1.1", lineage_id="LC1",
                     text="big must return 1", origin="inherited_exact",
                     kind="limitation", modality="code")

    led = [NS(lineage_id="LC1", version="base",
              text="big must return 1", cls=None, start=0, end=10,
              anchor_symbol="function:big", line=1,
              changed_with_code=False, placement="leading",
              referenced_identifiers=[])]
    body = "\n".join(f"    x{i} = {i}" for i in range(44))
    py_code = f"def big():\n{body}\n\n    return 1\n"
    pkt = build_evidence_packet(_claim(), py_code, led, lang="python")
    assert pkt.context_truncated is True
    c_code = ("int big(void) {\n"
              + '    printf("}}");\n' * 39
              + "    return 0;\n}\n")
    pkt2 = build_evidence_packet(_claim(), c_code, led, lang="c")
    assert pkt2.context_truncated is True
    # controls (green both sides): complete functions read not-truncated
    pkt3 = build_evidence_packet(
        _claim(), "def big():\n    return 1\n", led, lang="python")
    assert pkt3.context_truncated is False
    pkt4 = build_evidence_packet(
        _claim(), "int big(void) {\n    printf(\"}\");\n    return 0;\n}\n",
        led, lang="c")
    assert pkt4.context_truncated is False


def test_rr31_17_stated_cut_reaches_the_juror_prompts():
    """RR31-17 prompt leg (fails pre-fix): packet_to_dict never carried
    context_truncated and the jurors adjudicated the window as a
    complete view; both prompts now render a stated-cut line."""
    from types import SimpleNamespace as NS
    from capybase.jury_evidence import EvidencePacket, packet_to_dict
    from capybase.shadow_jury import (
        build_contradiction_prompt, build_provenance_prompt)
    claim = NS(claim_id="C1", lineage_id="LC1", text="f returns 1",
               origin="inherited_exact", kind="limitation",
               modality="code")
    pkt = EvidencePacket(claim=claim, evidence=(),
                         context_truncated=True)
    clean = EvidencePacket(claim=claim, evidence=(),
                           context_truncated=False)
    assert packet_to_dict(pkt)["context_truncated"] is True
    for fn in (build_contradiction_prompt, build_provenance_prompt):
        assert "TRUNCATED WINDOW" in fn(pkt)
        assert "TRUNCATED WINDOW" not in fn(clean)   # control


# ---------------------------------------------------------------- 19

def test_rr31_19_semicolon_splices_at_the_brace_position():
    """RR31-19 (fails pre-fix): the masked anchor bound the line but
    the insert appended at RAW end-of-line — on a brace-plus-comment
    line the semicolon landed INSIDE the comment and the struct
    stayed unterminated on an unchanged cause."""
    from capybase.verification import _try_repair_struct_semicolon as rep
    out = rep("struct S { int x; } // S\n",
              "f.c:2:1: error: expected ';' after struct definition")
    assert out == "struct S { int x; }; // S\n"
    # controls (green both sides): plain and walk-back shapes
    assert rep("struct S { int x; }\n",
               "f.c:2:1: error: expected ';' after struct definition") \
        == "struct S { int x; };\n"


# ---------------------------------------------------------------- 20

def test_rr31_20_commented_include_does_not_suppress_the_insert():
    """RR31-20 (fails pre-fix): the include-membership scan matched
    raw lines — a block comment's decorative '#include' put the
    header in `have` and the genuinely-missing insert never fired
    (the rung returned None citing a header that exists only in a
    comment)."""
    from capybase.member_lookup import apply_include_rows
    whole = ('#include "a.h"\n'
             '/* old:\n'
             '   #include "z.h"\n'
             ' */\n'
             'int f(void);\n')
    out = apply_include_rows(whole, ["z.h"])
    assert out is not None and '#include "z.h"\n' in out
    # controls (green both sides): genuinely present headers suppress
    assert apply_include_rows("#include <z.h>\nint f(void);\n",
                              ["z.h"]) is None
    assert apply_include_rows('#include "a/./b.h"\n', ["a/b.h"]) is None


# ---------------------------------------------------------------- 21

def test_rr31_21_def_keyword_set_is_derived_from_the_alias_table():
    """RR31-21 (fails pre-fix): the def-keyword set was a hand-rolled
    tuple of spellings — jsx/tsx fell through to the `name (`
    call-site fallback and the wrong-region evidence RR30-08
    eliminated reproduced there. The set is derived (any_of) from the
    canonical alias table with the spelling canonicalized first."""
    from capybase.jury_evidence import _is_def_line
    assert _is_def_line("render(widget())", "render", "tsx") is False
    assert _is_def_line("render(widget())", "render", "jsx") is False
    # controls (green both sides): brace languages keep the fallback
    assert _is_def_line("int render(void) {", "render", "c") is True
    assert _is_def_line("function render() {", "render", "tsx") is True


# ---------------------------------------------------------------- 25

def test_rr31_25_duplicate_suppression_counts_occurrences(monkeypatch):
    """RR31-25 (fails pre-fix): the duplicate seat suppressed by a
    (kind, name) key-SET — a baseline legally carrying TWO counted
    copies (the cited sqlite block-scoped pattern) suppressed a
    merge-ADDED third, the 'both sides concatenated' shape the check
    exists to catch."""
    from types import SimpleNamespace as NS
    from capybase.verification import VerificationEngine
    fake = NS(
        is_available=lambda lang: True,
        duplicate_definitions=lambda text, lang: (
            [("struct", "NetBuf", [1, 2, 3])] if "REPAIRED" in text
            else [("struct", "NetBuf", [1, 2])]),
    )
    # patch BOTH resolution surfaces — `from capybase.adapters
    # import structural` reads the package ATTRIBUTE once any prior
    # test imported the real submodule (sys.modules alone loses)
    import capybase.adapters as _adapters_pkg
    monkeypatch.setattr(_adapters_pkg, "structural", fake,
                        raising=False)
    monkeypatch.setitem(sys.modules, "capybase.adapters.structural",
                        fake)
    hard, feats = [], {}
    VerificationEngine._run_duplicate_definition_check(
        None, "f.c", "c", "REPAIRED x", hard, feats, original="b x")
    assert len(hard) == 1 and hard[0].severity == "error"
    # control (green both sides): equal counts stay suppressed
    hard2, _ = [], {}
    VerificationEngine._run_duplicate_definition_check(
        None, "f.c", "c", "b x", hard2, {}, original="b x")
    assert hard2 == []


# ---------------------------------------------------------------- 26

def test_rr31_26_occurrence_identity_is_the_finding_line():
    """RR31-26 (fails pre-fix): the suppression walk was positional —
    it suppressed the first baseline_count occurrences in FILE
    ORDER, so a merge-introduced stacked return PRECEDING the
    pre-existing dead line was suppressed while the untouched
    baseline line was flagged as the hard failure."""
    from capybase.verification import VerificationEngine
    orig = "def helper():\n    x = 1\n    return x\n    legacy = 1\n"
    whole = ("def helper():\n    return 'new'\n    return 'dead'\n\n"
             "def helper():\n    x = 1\n    return x\n    legacy = 1\n")
    hard, feats = [], {}
    VerificationEngine._run_unreachable_code_check(
        None, "m.py", "python", whole, hard, feats, original=orig)
    assert len(hard) == 1 and "line 3" in hard[0].message, \
        [h.message for h in hard]
    # control (green both sides): a pure line SHIFT suppresses
    hard2, _ = [], {}
    VerificationEngine._run_unreachable_code_check(
        None, "m.py", "python", "# shifted\n" + orig, hard2, {},
        original=orig)
    assert hard2 == []
    # regression guard: the RR30-45 stacked-return shape still flags
    w45 = ("def process(x):\n    out_a = x\n    return out_a\n"
           "    return out_b\n    print('legacy debug')\n")
    o45 = "def process(x):\n    out = x\n    return out\n    print('legacy debug')\n"
    hard3, _ = [], {}
    VerificationEngine._run_unreachable_code_check(
        None, "m.py", "python", w45, hard3, {}, original=o45)
    assert len(hard3) == 1 and "line 5" in hard3[0].message


# ---------------------------------------------------------------- 27

def test_rr31_27_annotated_aggregates_visible_to_the_raw_scan():
    """RR31-27 (fails pre-fix): RR30-46's '(' exclusion made annotated
    aggregate definitions invisible to BOTH raw-scan branches — the
    name group caught '__attribute__' and died on the following paren
    — so duplicated annotated aggregates sailed unflagged in exactly
    the degraded-whole era the fallback serves."""
    from capybase.verification import _c_rawline_dupes
    ann = ("struct __attribute__((packed)) cfg_s { int a; };\n"
           "struct __attribute__((aligned(8))) cfg_s { int b; };\n")
    assert _c_rawline_dupes(ann) == [("struct", "cfg_s", [1, 2])]
    # controls (green both sides): the factory law and plain dupes
    factories = ("struct Config *config_new(void)\n{\n    return 0;\n}\n"
                 "struct Config *config_clone(void)\n{\n    return 0;\n}\n")
    assert _c_rawline_dupes(factories) is None
    assert _c_rawline_dupes(
        "struct Config { int a; };\nstruct Config { int b; };\n") == \
        [("struct", "Config", [1, 2])]


# ---------------------------------------------------------------- 28

def test_rr31_28_preexisting_root_warning_does_not_defeat_the_arm():
    """RR31-28 (fails pre-fix): the outcome-aware arm required NO root
    fingerprints AT ALL — a PRE-EXISTING warning the baseline also
    carried (a head mints a warning ROLE_ROOT when the parser is asked
    for warnings) defeated it, and a broken candidate passed as
    NO_NEW_REGRESSION: evidence quantity inverting the outcome-first
    conclusion."""
    from capybase.causal_validation import (
        ValidationConclusion, ValidatorOutcome, classify_delta,
        parse_build_output)
    from capybase.causal_validation import ValidationEvidence

    def ev(diags, outcome):
        return ValidationEvidence(
            validator="pre_continue", command="cargo build",
            outcome=outcome, diagnostics=tuple(diags),
            toolchain="rustc-1.8")

    ROOTS = ("/repo",)
    # the premise needs the warning: the delta's own parse drops it now
    warn = parse_build_output(
        "warning: unused variable: x\n --> src/a.rs:1:1\n",
        driver_tool="cargo", roots=ROOTS, include_warnings=True)
    assert len(warn) == 1 and warn[0].severity == "warning"
    demoted = parse_build_output(
        "error: could not compile `x` due to 2 previous errors\n",
        driver_tool="cargo", roots=ROOTS)
    r = classify_delta(
        ev(warn, ValidatorOutcome.PASS),
        ev(warn + demoted, ValidatorOutcome.FAIL), ROOTS)
    assert r.conclusion is ValidationConclusion.CANDIDATE_REGRESSION
    # control (green both sides): a genuinely-improving candidate
    base = parse_build_output(
        "error[E1]: a\nerror[E1]: b\n"
        "error: could not compile `x` due to 2 previous errors\n",
        driver_tool="cargo", roots=ROOTS)
    cand = parse_build_output(
        "error[E1]: a\n"
        "error: could not compile `x` due to 1 previous error\n",
        driver_tool="cargo", roots=ROOTS)
    r2 = classify_delta(
        ev(base, ValidatorOutcome.FAIL), ev(cand, ValidatorOutcome.FAIL),
        ROOTS)
    assert r2.conclusion is ValidationConclusion.NO_NEW_REGRESSION


# ---------------------------------------------------------------- 29

def test_rr31_29_parent_suffix_law_folds_case_and_symlinks():
    """RR31-29 (fails pre-fix): the parent-suffix comparison was
    byte-equal on normpath tails — a case-differing spelling
    (Src/net.c vs src/net.c) or a symlinked build-tree parent read
    'sibling' and excused the merge's own error."""
    import os
    import tempfile
    from capybase.verification import _cc_attribution
    assert _cc_attribution(
        "Src/net.c:12:3: error: bad", "src/net.c") == "conflict"
    # controls (green both sides): genuine siblings and the RR30-44
    # spelling laws stay
    assert _cc_attribution(
        "tools/net.c:12:3: error: bad", "src/net.c") == "sibling"
    assert _cc_attribution(
        "src/net.c:12:3: error: bad", "src/net.c") == "conflict"
    assert _cc_attribution(
        "/repo/src/net.c:12:3: error: bad", "src/net.c") == "conflict"
    with tempfile.TemporaryDirectory() as td:
        real = os.path.join(td, "real-src")
        os.mkdir(real)
        link = os.path.join(td, "link-src")
        os.symlink(real, link)
        assert _cc_attribution(
            f"{real}/net.c:1:1: error: bad", f"{link}/net.c") == "conflict"


# NEVER pin repo=_ISOLATED_REPO: git operations then create /tmp/.git, which
# pollutes the host's SHARED tmp ancestry for unrelated tooling (the
# api-gateway credential-boundary incident). An isolated per-module
# temp dir serves the same purpose. Defined at the file tail — test
# functions resolve it at call time.
import tempfile as _tmpfile_mod
_ISOLATED_REPO = _tmpfile_mod.mkdtemp(prefix="capybase-test-")
