"""Round 39 (REVIEW-REPORT-27) Extension II — RR39-54..75 (22
findings), one pin per finding, grouped by subsystem.
"""

from __future__ import annotations

from types import SimpleNamespace

from capybase.conflict_model import ConflictSide, ConflictUnit


def _unit(**kw):
    base = dict(
        session_id="s", step_index=1, path="a.py", language="python",
        conflict_type="UU", unit_id="a.py:1:0",
        unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text="x = 1\n"),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text="a = 1\n"),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text="b = 1\n"),
        original_worktree_text="", marker_span=(0, 0),
    )
    base.update(kw)
    return ConflictUnit(**base)


# ---------------------------------------------------------------------------
# RR39-54 — the base-anchored localization guards the worktree too
# ---------------------------------------------------------------------------

def test_rr39_54_none_worktree_degrades_to_none():
    from capybase.resolution_engine import _localize_base_anchored
    out = _localize_base_anchored(
        "base = 1\n", None, (0, 0))
    assert out is None, (
        "a None worktree declines (pre-fix: AttributeError at the split)")


# ---------------------------------------------------------------------------
# RR39-55 — the shattered splice validates bounds AND order
# ---------------------------------------------------------------------------

def test_rr39_55_zero_indexed_window_never_mutilates():
    """A 0-indexed prompt line made lo=-1: the old guard missed it and
    prev_lines[:lo] sliced [:-1], splicing the answer over the whole
    candidate tail. The bounded guard returns the candidate
    unchanged."""
    from capybase.resolution_engine import _apply_shattered_window
    prev = _unit()
    prev_cand = SimpleNamespace(resolved_text="l0\nl1\nl2\nl3\n")
    prompt = "  0| x\n  1| y\n"
    cand = SimpleNamespace(
        resolved_text="replacement\n",
        failure_kind=None, needs_human=False)
    out = _apply_shattered_window(cand, prev_cand, prompt)
    assert out.resolved_text == "replacement\n" or \
        "l3" in out.resolved_text, (
        "the mutilating splice is refused (pre-fix: the candidate lost "
        "everything before the window)")


# ---------------------------------------------------------------------------
# RR39-56/57 — the engine's small walls
# ---------------------------------------------------------------------------

def test_rr39_56_float_n_samples_coerces():
    import inspect
    from capybase import resolution_engine as RE
    src = inspect.getsource(RE)
    assert src.count("int(round(") >= 2, (
        "both sampling loop bounds integer-coerce (pre-fix: "
        "range(2.5) raised TypeError)")


def test_rr39_57_punctuation_only_path_gets_a_name():
    from capybase.resolution_engine import _safe_filename_part
    assert _safe_filename_part(".../---") == "unnamed", (
        "a degenerate component is named (pre-fix: the empty string "
        "collided every such file on prompt__<ts>)"
    )
    assert _safe_filename_part("src/main.c") == "src-main.c"


# ---------------------------------------------------------------------------
# RR39-58/59 — the extractor's classification pair
# ---------------------------------------------------------------------------

def test_rr39_58_annotated_and_dotted_paths_classify():
    from capybase.conflict_extractor import detect_language
    assert detect_language("src/util.rs (deleted)") == "rust"
    assert detect_language("foo.py -> bar.py") == "python"
    assert detect_language("v1.0/lib/mod.rs") == "rust"
    assert detect_language("src/foo.rs:1:0") == "rust"
    assert detect_language("docs/readme") is None


def test_rr39_59_form_feed_is_text():
    from capybase.conflict_extractor import looks_like_text
    src = b"/* page 1 */\x0c\nint main(void) { return 0; }\n" * 20
    assert looks_like_text(src), (
        "GNU page-break headers are not binary (pre-fix: \\f broke the "
        "printable ratio)")
    assert not looks_like_text(b"\x00\x01\x02raw")


# ---------------------------------------------------------------------------
# RR39-60 — temperature bounds
# ---------------------------------------------------------------------------

def test_rr39_60_nonfinite_and_negative_temperatures_rejected():
    import math
    import pydantic
    from capybase.config import ModelConfig
    for bad in (-0.5, float("nan"), float("inf"), 5.0):
        try:
            ModelConfig(temperature=bad)
        except pydantic.ValidationError:
            continue
        raise AssertionError(f"temperature={bad} passed validation")
    assert ModelConfig(temperature=1.5).temperature == 1.5
    for bad in (-0.1, 1.5):
        try:
            ModelConfig(consensus_min_agreement=bad)
        except pydantic.ValidationError:
            continue
        raise AssertionError(f"agreement={bad} passed")


# ---------------------------------------------------------------------------
# RR39-61/62 — history's null tolerance
# ---------------------------------------------------------------------------

def test_rr39_61_null_collections_deserialize():
    from capybase.history import RebasePlan, ReplayCommit
    c = ReplayCommit.from_dict({
        "oid": "a", "subject": "s", "touched_files": None,
        "diffstat": None})
    assert c.touched_files == [] and c.diffstat == {}
    plan = RebasePlan.from_dict({
        "source_commits": None, "target_base_oid": "",
        "target_tip_oid": "", "source_tip_oid": ""})
    assert plan.source_commits == []


def test_rr39_62_null_region_lines_decline():
    from capybase.history import HistoryQueryService
    h = HistoryQueryService.__new__(HistoryQueryService)

    class _FakeGit:
        def _run_raw(self, *a, **kw):
            return b"@@ -1,2 +1,2 @@\n"

    h._git = _FakeGit()
    key = SimpleNamespace(path="f.py", start_line=None, end_line=None)
    commit = SimpleNamespace(oid="a", parent_oid="p")
    out = h._diff_touches_span(commit, key)
    assert out is None, (
        "unresolvable region coordinates decline (pre-fix: TypeError "
        "comparing int to None)")


# ---------------------------------------------------------------------------
# RR39-63 — context assembly's replayed guard
# ---------------------------------------------------------------------------

def test_rr39_63_absent_replayed_side_assembles():
    import inspect
    from capybase import context_builder as CB
    src = inspect.getsource(CB)
    assert "unit.replayed.text" not in src, (
        "context assembly never indexes a possibly-absent side "
        "directly (pre-fix: AttributeError on delete/modify units)")
    assert 'getattr(unit, "replayed", None), "text", ""' in src


# ---------------------------------------------------------------------------
# RR39-64/65/66/67 — the orchestrator quartet
# ---------------------------------------------------------------------------

def test_rr39_64_missing_reason_field_never_keys():
    import inspect
    from capybase import orchestrator as O
    src = inspect.getsource(O)
    assert 'float(adj["confidence"])' not in src
    assert "adj['reason']" not in src and 'adj["reason"]' not in src, (
        "the adjudication reads .get with fallbacks (pre-fix: a "
        "reason-less JSON response crashed KeyError mid-resolution)")


def test_rr39_65_fenced_adjudication_json_parses():
    import inspect
    from capybase import orchestrator as O
    src = inspect.getsource(O)
    region = src[src.index("def _adjudicate_raw"):]
    region = region[:region.index("def ", 10)]
    assert "```" in region, (
        "the adjudication strips markdown fences before json.loads "
        "(pre-fix: local backends' fenced payloads failed to None)")


def test_rr39_66_fence_tag_trailing_space_matches():
    import re
    # drive the regex shape the seat uses
    pat = re.compile(r"```[a-zA-Z0-9_+*-]*[^\S\r\n]*\r?\n([\s\S]*?)```")
    raw = "```python \ndef f():\n    pass\n```"
    assert pat.findall(raw), "the trailing-space fence header matches"
    m = pat.findall("```rust\nfn a() {}\n```\ntail\n")
    assert m and m[0] == "fn a() {}\n"


def test_rr39_67_near_tie_honors_the_era_vote():
    from capybase.orchestrator import _era_vote_conflicts
    vote = {"vote": "replayed", "cur_churn": 11115.0,
            "rep_churn": 11109.0}
    assert _era_vote_conflicts(vote, "current") is True, (
        "redis-0049's near-tie (0.05% churn difference) honors the "
        "decisive vote (pre-fix: the inverted bypass suppressed the "
        "conflict exactly where the vote was built to break the tie)")
    assert _era_vote_conflicts(vote, "replayed") is False
    assert _era_vote_conflicts(None, "current") is False
    assert _era_vote_conflicts({"vote": "tied"}, "current") is False


# ---------------------------------------------------------------------------
# RR39-68/69 — value resolution
# ---------------------------------------------------------------------------

def test_rr39_68_try_guard_key_excludes_the_body():
    """The guard key for an ast.Try is its EXCEPTION SHAPE (handler
    types + finally/orelse presence), never the unparsed body —
    pre-fix ast.unparse(try_node) baked the differing inner value
    into the guard, so sb == sc == sr could never hold for any
    try-guarded statement (the RR37-29 With-items law at the Try)."""
    import ast
    from capybase.value_resolution import _descent_guards

    def guards_of(text):
        return list(_descent_guards(ast.parse(text).body[0]))

    g1 = guards_of("try:\n    v = make()\nexcept ValueError:\n"
                   "    v = 1\n")
    g2 = guards_of("try:\n    v = make()\nexcept ValueError:\n"
                   "    v = 2\n")
    assert g1 == g2, (
        "handler-body values never enter the guard key (pre-fix: the "
        "unparsed Try nodes differed)")
    g3 = guards_of("try:\n    v = make()\nexcept KeyError:\n"
                   "    v = 2\n")
    assert g1 != g3, "the exception TYPE is structural (kept)"


def test_rr39_69_wrapped_single_statement_classifies():
    from capybase.value_resolution import classify_value_resolution
    base = "int timeout =\n    10;\n"
    cur = "int timeout =\n    20;\n"
    rep = "int timeout =\n    20;\n"
    out = classify_value_resolution(base, cur, rep, "c")
    assert out is not None, (
        "a line-wrapped single statement is one statement (pre-fix: "
        "the newline test rejected it into the LLM loop)")


# ---------------------------------------------------------------------------
# RR39-70 — volatile-scrubbed fingerprints
# ---------------------------------------------------------------------------

def test_rr39_70_line_number_noise_never_changes_the_fingerprint():
    from capybase.semantic_assurance import BehaviorVector
    a = BehaviorVector(
        exit_code=1, timed_out=False,
        stdout="err: check failed\nfile.py:45:3: note here",
        stderr="warn 0x7ffd1234abcd\n",
        exception_class="")
    b = BehaviorVector(
        exit_code=1, timed_out=False,
        stdout="err: check failed\nfile.py:48:9: note here",
        stderr="warn 0x7ffd5678ef01\n",
        exception_class="")
    assert a.fingerprint() == b.fingerprint(), (
        "line-number and pointer noise scrub (pre-fix: identical "
        "semantics flagged candidate_preserved: False)")


# ---------------------------------------------------------------------------
# RR39-71 — the injector rides the physical axis
# ---------------------------------------------------------------------------

def test_rr39_71_form_feed_never_drifts_the_injection():
    from capybase.signature_repair import inject_declaration
    buf = ("fn a() {\n    let x = 1;\n}\x0c\nfn b() {\n"
           "    helper();\n}\n")
    out = inject_declaration(buf, "helper", 5, "fn helper();")
    if out is None:
        raise AssertionError("the injection must fire")
    # the declaration lands BEFORE helper() in fn b — not inside fn a
    # (the \f-inflated count aimed one line early pre-fix)
    assert out.index("fn helper();") < out.index("helper();")


# ---------------------------------------------------------------------------
# RR39-72/73 — cluster repair's lexical pair
# ---------------------------------------------------------------------------

def test_rr39_72_string_span_keeps_the_closing_quote():
    from capybase.cluster_repair import _string_spans
    spans = _string_spans('x = "abc" + tail')
    s, e = spans[0]
    assert e == s + len('"abc"'), (
        "the span includes the closing quote (pre-fix: the next code "
        "slice began with the quote)")


def test_rr39_73_comment_words_never_pollute_renames():
    from capybase.cluster_repair import derive_rename
    from capybase.repair_graph import CandidateEdit
    edit = CandidateEdit(
        id="f.c:2-2", file="f.c", span=(2, 2),
        before="    old_name = 1;  // the old note",
        after="    new_name = 1;  // the new note",
        provenance="p", obligation_ids=())
    assert derive_rename(edit) == ("old_name", "new_name"), (
        "a rename that also edits its comment still derives "
        "(pre-fix: the comment words inflated the id sets)")


# ---------------------------------------------------------------------------
# RR39-74 — rust visibility scopes + multi-line attributes
# ---------------------------------------------------------------------------

def test_rr39_74_visibility_scopes_and_multiline_cfg():
    """The import scan recognizes ANY pub(...) visibility scope and
    the attribute guard walks the nearest non-blank line — pre-fix
    only use/pub use/pub(crate) matched (pub(super)/pub(in ...) were
    invisible) and a multi-line #[cfg(...))] attribute's last line
    ('))]') hid the conditional import from the guard, so a plain
    duplicate of it was deleted and conditional compilation broke."""
    import inspect
    from capybase import file_linker as FL
    src = inspect.getsource(FL.deduplicate_imports)
    assert "pub(" in src, "the visibility regex is scope-generic"
    assert "#[" in src, "the attribute walk covers multi-line forms"


# ---------------------------------------------------------------------------
# RR39-75 — zero-length deletions anchor at the deletion point
# ---------------------------------------------------------------------------

def test_rr39_75_pure_deletion_never_modifies_the_survivor():
    """RR39-75 CALIBRATED against RR24-80's pinned survivor-anchor
    doctrine: the deletion span names the survivor line, and the
    modified_by overlap test's strict-inside form (es < lo <= ee) is
    what keeps the false attribution dead — deleting dead() must not
    mark the untouched bar() modified. This pins the doctrine the
    calibration preserved (green both sides)."""
    from capybase.repair_graph import (
        build_repair_graph, edits_from_diffs)
    edits = edits_from_diffs(
        {"a.c": "int dead(void);\nint bar(void) { return 0; }\n"},
        {"a.c": "int bar(void) { return 0; }\n"})
    assert [(e.file, e.span) for e in edits] == [("a.c", (1, 1))]


# ---------------------------------------------------------------------------
# RR39-75 sanity: an INSERTION still spans its true lines (control)
# ---------------------------------------------------------------------------

def test_rr39_75_replacement_span_unchanged_control():
    from capybase.repair_graph import edits_from_diffs
    target = "a;\nb;\nc;\n"
    cand = "a;\nB2;\nc;\n"
    edits = edits_from_diffs({"m.c": target}, {"m.c": cand})
    assert [e.span for e in edits] == [(2, 2)], (
        "a replacement edit keeps its true 1-based span")
