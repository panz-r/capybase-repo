"""Round 40 (REVIEW-REPORT-28) Phase 5 pins — RR40-29..38.

Every victim was live-probed through the real production entries
before the fix (probe transcripts in the session); all pins were
stash-verified RED pre-fix with the controls green both sides.
RR40-30's suggested '--' was CALIBRATED: for rev-parse the separator
starts PATHS and every ref came back unresolved ('--\\nmain', probed);
the dashed spelling is refused at the door instead (git's ref-format
law refuses a leading dash on branch names).
"""

from __future__ import annotations

from types import SimpleNamespace as NS

from tests.conftest import git


# ---------------------------------------------------------------------------
# RR40-29 — a string FRESH classification never crashes the rerun
# ---------------------------------------------------------------------------

def test_rr40_29_fresh_string_classification_is_judged():
    """RR27-03's harness: the real rerun_witness with the probe and the
    classifier stubbed. Pre-fix a STRING fresh classification (a
    string-typed classifier) crashed both WitnessCheck constructions on
    `.value` — the compare above them was already guarded."""
    import capybase.cegis as C
    from capybase.counterexample import ProbeRef
    from capybase.semantic_assurance import BehaviorClass, BehaviorVersion
    ref = ProbeRef(probe_id="p", command=["echo"], cwd_rel="",
                   input_fingerprint="", environment_fingerprint="")
    vers = {v: "oid" for v in BehaviorVersion
            if v != BehaviorVersion.CANDIDATE}
    cx = NS(counterexample_id="cx", probe=ref,
            minimal_input={"command": ["echo"]},
            classification=BehaviorClass.REPLAY_ONLY)
    _orig = (C.run_behavior_probe, C.classify_behavior)
    try:
        C.run_behavior_probe = lambda *a, **k: {
            v: object() for v in BehaviorVersion}
        C.classify_behavior = lambda *a: NS(
            classification="replay_only", candidate_preserved=True)
        wc = C.rerun_witness(None, cx, versions=vers, candidate_oid="c")
        assert wc.passed is True and wc.classification == "replay_only"
        C.classify_behavior = lambda *a: NS(
            classification="target_only", candidate_preserved=False)
        wc = C.rerun_witness(None, cx, versions=vers, candidate_oid="c")
        assert wc.passed is False and wc.classification == "target_only"
        assert "from replay_only to target_only" in wc.note
    finally:
        C.run_behavior_probe, C.classify_behavior = _orig


# ---------------------------------------------------------------------------
# RR40-30 — a dashed spelling is never a rev-parse flag
# ---------------------------------------------------------------------------

def test_rr40_30_dashed_spelling_is_not_a_flag(tmp_path):
    """Pre-fix `symbolic_ref("--all")` printed EVERY ref (rev-parse
    read the spelling as its --all flag) and the alias gate compared
    against a multi-line ref dump."""
    from capybase.git_backend import GitBackend
    git(tmp_path, "init", "-q", "-b", "main")
    git(tmp_path, "commit", "-q", "--allow-empty", "-m", "b")
    git(tmp_path, "branch", "other")
    g = GitBackend(tmp_path)
    assert g.symbolic_ref("--all") == ""
    assert g.symbolic_ref("--branches") == ""
    # controls: real spellings resolve exactly as before
    assert g.symbolic_ref("main") == "refs/heads/main"
    assert g.symbolic_ref("heads/main") == "refs/heads/main"
    assert g.symbolic_ref("HEAD") == "refs/heads/main"


# ---------------------------------------------------------------------------
# RR40-31 — receiver-first fns are methods, out of free-call scope
# ---------------------------------------------------------------------------

def test_rr40_31_methods_are_not_free_call_arity_sources():
    """The report's probe: pre-fix `fn update(&self, x: i32)` recorded
    ('update', 2, 1) — the receiver counted — and a free call
    update(42) elsewhere flagged a spurious cross-unit mismatch."""
    from capybase.cross_unit import _scan_fn_definitions
    assert _scan_fn_definitions(
        "impl Foo {\n    fn update(&self, x: i32) {}\n}") == []
    assert _scan_fn_definitions(
        "impl Foo {\n    pub fn a(&'a mut self) {}\n"
        "    fn b(mut self, y: u8) {}\n    fn c(self) {}\n}\n") == []
    # controls: free functions keep their arity — a parameter merely
    # NAMED like self is not a receiver
    assert _scan_fn_definitions(
        "fn update(x: i32) {}\nfn selfish(self_count: u8) {}") == [
        ("update", 1, 0), ("selfish", 1, 1)]


_WT31 = (
    "impl Foo {\n"
    "<<<<<<< A\n"
    "    fn update(&self, x: i32) {}\n"
    "=======\n"
    "    fn update(&self, x: i64) {}\n"
    ">>>>>>> B\n"
    "}\n"
    "fn run() {\n"
    "<<<<<<< A\n"
    "    update(42);\n"
    "=======\n"
    "    update(7);\n"
    ">>>>>>> B\n"
    "}\n"
    "fn update(v: i32) {}\n"
)


def test_rr40_31_no_spurious_mismatch_across_units():
    """The finding's harm chain through the real finder: a METHOD in
    one unit and a 1-arg free call (to the same-named FREE fn) in
    another. Pre-fix the receiver-counted arity 2 met the call's 1 and
    the finder flagged the call unit for a wrong-way swap (probed)."""
    from capybase.conflict_model import (
        CandidateResolution, ConflictSide, ConflictUnit)
    from capybase.cross_unit import _cross_unit_arity_mismatches
    from capybase.adapters.parsers import splice_all_resolutions

    def _unit(uid, span, text):
        return ConflictUnit(
            session_id="s", step_index=0, path="f.rs", language="rust",
            conflict_type="UU", unit_id=uid,
            unit_kind="text_marker_block",
            base=ConflictSide(label="BASE", text=""),
            current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=text),
            replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=text),
            original_worktree_text=_WT31, marker_span=span)

    method = "    fn update(&self, x: i32) {}\n"
    call = "    update(42);\n"
    accepted = [
        (_unit("u:0", (1, 5), method), CandidateResolution(
            candidate_id="c0", unit_id="u:0", model_name="m",
            prompt_version="v", resolved_text=method)),
        (_unit("u:1", (8, 12), call), CandidateResolution(
            candidate_id="c1", unit_id="u:1", model_name="m",
            prompt_version="v", resolved_text=call)),
    ]
    buffer = splice_all_resolutions(
        _WT31, [((1, 5), method), ((8, 12), call)])
    assert _cross_unit_arity_mismatches(_WT31, accepted, buffer) == []


# ---------------------------------------------------------------------------
# RR40-32 — markers are column-0
# ---------------------------------------------------------------------------

def test_rr40_32_indented_divider_is_content():
    """The report's probe: pre-fix the INDENTED `    =======` flipped
    the state mid-current and code_b() was read as replayed."""
    from capybase.whole_file_sides import _marker_section_states
    states = list(_marker_section_states(
        "<<<<<<< HEAD\ncode_a()\n    =======\ncode_b()\n=======\n"
        "rep_b()\n>>>>>>> branch"))
    assert states == [("code_a()", "current"), ("    =======", "current"),
                      ("code_b()", "current"), ("rep_b()", "replayed")]
    # control: CRLF column-0 markers still classify (is_marker_line
    # strips the terminator itself)
    crlf = list(_marker_section_states(
        "<<<<<<< HEAD\r\na\r\n=======\r\nb\r\n>>>>>>> x\r\nshared"))
    assert crlf == [("a\r", "current"), ("b\r", "replayed"),
                    ("shared", "shared")]


# ---------------------------------------------------------------------------
# RR40-33 — 'redefinition of' is a duplicate-definition diagnostic
# ---------------------------------------------------------------------------

def test_rr40_33_redefinition_engages_eradication_and_the_flip():
    """The report's probe: pre-fix gcc/clang's canonical body-collision
    diagnostic declined the eradication at the door, and the flip
    rescue never anchored on it."""
    from capybase.adjudication_prompts import _flip_dup_eradication
    from capybase.verification import _try_eradicate_duplicate_definitions
    dup = "int f() { return 1; }\nint f() { return 1; }\n"
    assert _try_eradicate_duplicate_definitions(
        dup, "error: redefinition of 'int f()'", "c") == (
        "int f() { return 1; }\n")
    assert _flip_dup_eradication("c", dup, [
        NS(message="x.c:1:5: note: previous definition"),
        NS(message="x.c:2:5: error: redefinition of 'int f()'"),
    ]) == "int f() { return 1; }\n"
    # control: an unrelated diagnostic still declines
    assert _try_eradicate_duplicate_definitions(
        dup, "error: expected ';' before '}' token", "c") is None


# ---------------------------------------------------------------------------
# RR40-34 — the excision pair walks masked braces
# ---------------------------------------------------------------------------

def test_rr40_34_string_brace_cannot_cut_a_function_short():
    """The report's probe: pre-fix the "}" literal closed the block at
    its own line and the excision left `return 42;\\n}` orphaned."""
    from capybase.dup_definition_evidence import (
        _remove_duplicate_function_blocks)
    code = ("int keep() { return 1; }\n"
            "int duplicate_fn() {\n    const char *s = \"}\";\n"
            "    return 42;\n}\nint after() { return 2; }\n")
    assert _remove_duplicate_function_blocks(code, {"duplicate_fn"}) == (
        "int keep() { return 1; }\nint after() { return 2; }\n")


def test_rr40_34_comment_brace_cannot_swallow_the_next_definition():
    """The type sibling: a `// {` comment held depth open past `};`
    and the removal swallowed the following function (pre-fix: '')."""
    from capybase.dup_definition_evidence import _remove_duplicate_type_blocks
    assert _remove_duplicate_type_blocks(
        "struct S {\n    // { note\n    int a;\n};\n"
        "int keeper(void) { return 0; }\n", {"S"}) == (
        "int keeper(void) { return 0; }\n")


# ---------------------------------------------------------------------------
# RR40-35 — side membership is terminator-blind
# ---------------------------------------------------------------------------

def _crlf_unit():
    from capybase.conflict_model import ConflictSide, ConflictUnit
    return ConflictUnit(
        session_id="s1", step_index=0, unit_id="u1", path="foo.c",
        language="c", original_worktree_text="foo",
        base=ConflictSide(label="BASE", text=(
            "int foo() {\r\n    int a = 1;\r\n    return a;\r\n}\r\n")),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=(
            "int foo() {\r\n    int a = 1;\r\n    int b = 2;\r\n"
            "    return a + b;\r\n}\r\n")),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=(
            "int foo() {\r\n    int a = 1;\r\n    int b = 2;\r\n"
            "    return a + b;\r\n}\r\n")),
        marker_span=None)


def test_rr40_35_crlf_sides_never_mark_shared_lines_novel():
    """The report's probe: pre-fix every CRLF side line missed the LF
    splice's membership test, and the novel-line delete removed the
    legitimate `int a = 1;` (shipping 'int foo() {\\n    int b = 2;...')."""
    from capybase.conflict_model import CandidateResolution, VerificationFailure
    from capybase.deterministic_rungs import _try_side_consistency_repair
    cand = CandidateResolution(
        candidate_id="c1", unit_id="u1", model_name="m", prompt_version="p",
        resolved_text=("int foo() {\n    int a = 1;\n    int b = 2;\n"
                       "    return a + b;\n}\n"))
    out = _try_side_consistency_repair(
        [VerificationFailure(validator="compiler", severity="error",
                             message="foo.c:2:10: error: parse error")],
        cand.resolved_text, [(_crlf_unit(), cand)], 0)
    assert out is None, "nothing in the splice is invented"


def test_rr40_35_a_genuinely_invented_line_still_goes():
    """The companion victim: the INVENTED line is the one deleted. Pre-
    fix every CRLF side line read as novel and the window's first
    deletable line went instead — `int a = 1;` was removed while the
    invented call shipped (probed)."""
    from capybase.conflict_model import CandidateResolution, VerificationFailure
    from capybase.deterministic_rungs import _try_side_consistency_repair
    text = ("int foo() {\n    int a = 1;\n    zzz_invented();\n"
            "    int b = 2;\n    return a + b;\n}\n")
    cand = CandidateResolution(
        candidate_id="c1", unit_id="u1", model_name="m", prompt_version="p",
        resolved_text=text)
    out = _try_side_consistency_repair(
        [VerificationFailure(validator="compiler", severity="error",
                             message="foo.c:3:5: error: parse error")],
        text, [(_crlf_unit(), cand)], 0)
    assert out is not None
    assert "zzz_invented" not in out[0][1].resolved_text
    assert "int a = 1;" in out[0][1].resolved_text


# ---------------------------------------------------------------------------
# RR40-36 — the consensus rung is whole-file-scoped
# ---------------------------------------------------------------------------

def test_rr40_36_marker_unit_consensus_never_edits_the_file_end():
    """Pre-fix a marker unit's balanced HUNK (both sides open the same
    two braces) was compared against the WHOLE file's delta: the file
    is short one closer inside f's body, and the rung appended a '}'
    at the FILE END — after g(), never where f lost it (probed)."""
    from capybase.conflict_model import (
        CandidateResolution, ConflictSide, ConflictUnit, VerificationFailure)
    from capybase.deterministic_rungs import _try_side_consensus_repair
    hunk = "void f(int x) {\n    if (x) {\n"
    wt = ("<<<<<<< HEAD\n" + hunk + "=======\n" + hunk + ">>>>>>> b\n"
          "        go();\n    }\nvoid g(void) {\n    run();\n}\n")
    u = ConflictUnit(
        session_id="s1", step_index=0, unit_id="u2", path="foo.c",
        language="c", original_worktree_text=wt,
        base=ConflictSide(label="BASE", text="void f(int x) {\n"),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=hunk),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=hunk),
        marker_span=(0, 6))
    c = CandidateResolution(candidate_id="c2", unit_id="u2", model_name="m",
                            prompt_version="p", resolved_text=hunk)
    assert _try_side_consensus_repair(
        [VerificationFailure(validator="compiler", severity="error",
                             message="foo.c:9:1: error: expected '}'")],
        wt, [(u, c)], 0) is None


def test_rr40_36_whole_file_consensus_still_repairs():
    """Control (identical output both sides): on a WHOLE-FILE unit the
    sides ARE the file — both carry `int a = 1;`, the candidate dropped
    the ';', and the semicolon consensus restores it."""
    from capybase.conflict_model import (
        CandidateResolution, ConflictSide, ConflictUnit, VerificationFailure)
    from capybase.deterministic_rungs import _try_side_consensus_repair
    side = "int f(void) {\n    int a = 1;\n    return a;\n}\n"
    cand_text = "int f(void) {\n    int a = 1\n    return a;\n}\n"
    u = ConflictUnit(
        session_id="s1", step_index=0, unit_id="u3", path="foo.c",
        language="c", original_worktree_text=cand_text,
        base=ConflictSide(label="BASE", text=side),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=side),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=side),
        marker_span=None)
    c = CandidateResolution(candidate_id="c3", unit_id="u3", model_name="m",
                            prompt_version="p", resolved_text=cand_text)
    out = _try_side_consensus_repair(
        [VerificationFailure(validator="compiler", severity="error",
                             message="foo.c:3:5: error: expected ';'")],
        cand_text, [(u, c)], 0)
    assert out is not None and out[0][1].resolved_text == side


# ---------------------------------------------------------------------------
# RR40-37 — micro brace extents are masked; raw failures never crash
# ---------------------------------------------------------------------------

def test_rr40_37_comment_brace_cannot_overrun_the_block():
    """The report's probe: pre-fix the `// {` comment held depth and the
    span ran to (0, 6), swallowing keeper()."""
    from capybase.micro_ops import _micro_extract_brace_block
    assert _micro_extract_brace_block(
        ["void test() {", "    // { extra open", "    return;", "}",
         "void keeper() {", "    return;", "}"], 1) == (0, 3)


def test_rr40_37_signature_injection_accepts_raw_failures():
    """Pre-fix a raw string failure crashed the pass on f.message."""
    from capybase.micro_ops import _try_signature_injection
    out, applied = _try_signature_injection(
        "void step() {\n\tconsume(cache);\n}\n",
        ["x.c:2:10: error: 'cache' was not declared in this scope"],
        ["\tint unrelated;\n"], target_path="x.c")
    assert out is None and applied == []


# ---------------------------------------------------------------------------
# RR40-38 — an empty side union is 0% side-sourced
# ---------------------------------------------------------------------------

def test_rr40_38_hallucination_on_empty_sides_scores_zero():
    """The report's probe: pre-fix (1.0, None) — a full hallucination
    against a both-deleted block passed the hatch as 100% side-sourced."""
    from capybase.takeover import _hatch_share_terms
    hall = "def hallucinated():\n    pass\n"
    assert _hatch_share_terms(hall, "", "", False) == (0.0, None)
    assert _hatch_share_terms(hall, "", "", True) == (0.0, 0.0)
    # controls: an empty candidate stays the safe-pass; ordinary terms
    # are unchanged
    assert _hatch_share_terms("", "", "", False) == (1.0, None)
    assert _hatch_share_terms("x = 1\n", "x = 1\n", "", True) == (1.0, 1.0)
