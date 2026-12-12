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
    candidate tail. The bounded guard returns the candidate unchanged.
    (The review pass fixed the fixture: the window parse is FENCE-
    scoped (RR-F-06-REVIEW), so the numbered lines must ride inside a
    ``` fence for the seat to be reached at all.)"""
    from capybase.resolution_engine import _apply_shattered_window

    class _SpliceCand(SimpleNamespace):
        def model_copy(self, update):
            c = SimpleNamespace(**dict(self.__dict__))
            for k, v in update.items():
                setattr(c, k, v)
            return c

    prev_cand = _SpliceCand(resolved_text="l0\nl1\nl2\nl3\n")
    prompt = "The failing region:\n```\n  0| l0\n  1| l1\n```\n"
    cand = _SpliceCand(
        resolved_text="replacement\n",
        failure_kind=None, needs_human=False, provenance="plain_llm")
    out = _apply_shattered_window(cand, prev_cand, prompt)
    assert out.resolved_text == "replacement\n", (
        "the mutilating splice is refused (pre-fix: prev_lines[:-1] "
        "duplicated the tail and stuck the replacement mid-file)")
    # control: a well-formed window still splices
    ok_prompt = "The failing region:\n```\n  1| l1\n  2| l2\n```\n"
    out2 = _apply_shattered_window(cand, prev_cand, ok_prompt)
    assert out2.resolved_text == "replacement\nl2\nl3\n", (
        "the healthy window splices exactly its [lo, hi) range")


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
    # 30 page breaks against 33 printable chars: \f counts NON-
    # printable pre-fix, dragging the ratio to ~0.83 < 0.85 — the
    # legacy tree classified as binary. Post-fix \f is whitespace:
    # ratio 1.0.
    src_bytes = (b"head\x0c" * 30) + b"int main(void) { return 0; }\n"
    assert looks_like_text(src_bytes), (
        "GNU page-break headers are not binary (pre-fix the \f-heavy "
        "ratio crossed the 0.85 binary threshold)")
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
    """RR39-65, behavioral since the adjudication ask parses its reply
    through the shared micro JSON parser (the source-grep pin — RF-977's
    family — died with the local fence regex): a fenced reply parses
    like a bare one (pre-fix: local backends' fenced payloads failed
    to None) and an unparseable reply still declines."""
    from types import SimpleNamespace as NS
    from capybase.orchestrator import Orchestrator

    def adjudicate(reply):
        o = Orchestrator.__new__(Orchestrator)
        o.resolution_engine = NS(
            raw_complete=lambda *a, **k: NS(
                text=reply, finish_reason="stop"),
            config=NS(max_tokens=2048))
        return o._adjudicate_raw("decide")

    fenced = ('```json\n{"choice": "current", "confidence": 0.9,\n'
              ' "reason": "replayed drops the check"}\n```\n')
    assert adjudicate(fenced) == {
        "choice": "current", "confidence": 0.9,
        "reason": "replayed drops the check"}
    assert adjudicate('{"choice": "replayed", "confidence": 0.8,'
                      ' "reason": "ok"}') == {
        "choice": "replayed", "confidence": 0.8, "reason": "ok"}
    assert adjudicate("I cannot decide.") is None


def test_rr39_66_fence_tag_trailing_space_matches():
    """RR39-66, behavioral since RR58-20 adopted the shared fence
    iterator (the old source-grep pin — RF-977's family — died with
    the literal): a trailing space after the language tag
    (```python ) still extracts the merge body."""
    from types import SimpleNamespace as NS
    from capybase.orchestrator import Orchestrator
    cur = "def a():\n    return 1\n# cur tail\n"
    rep = "def a():\n    return 10\n"
    merged = "def a():\n    return 10\n# cur tail\n"
    o = Orchestrator.__new__(Orchestrator)
    o.resolution_engine = NS(
        raw_complete=lambda *a, **k: NS(
            text="```python \n" + merged + "\n```\n",
            finish_reason="stop"),
        config=NS(max_tokens=2048))
    out = o._component_merge_ask(
        NS(language="python", path="m.py", unit_id="m.py:1:0",
           current=NS(text=cur), replayed=NS(text=rep)),
        "k", cur, rep)
    assert out == merged.strip("\n")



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
    """The physical axis: gcc's reported_line numbers split("\n") cells
    — a \f INSIDE a cell ("}\x0c    helper();") is one physical line
    but TWO splitlines lines. The direct arm must aim at the PHYSICAL
    line (pre-fix the splitlines grid aimed one line early and the
    fallback re-aimed past the closer, landing the declaration on the
    far side of the "}" with the mis-gridded indent)."""
    from capybase.signature_repair import inject_declaration
    buf = "fn a() {\n}\x0c    helper();\nfn b() {\n    other();\n}\n"
    out = inject_declaration(buf, "helper", 2, "fn helper();")
    if out is None:
        raise AssertionError("the injection must fire")
    # the declaration lands BEFORE the physical line 2 ("}\x0c..."),
    # at that line's own (zero) indent — pre-fix it landed AFTER the
    # "}" with the splitlines line's 4-space indent.
    assert out.index("fn helper();") < out.index("}\x0c"), (
        "the declaration aims at the PHYSICAL usage line")
    assert "\nfn helper();\n}\x0c" in out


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
    the attribute guard WALKS UP through the non-blank lines for the
    #[ opener — pre-fix pub(super)/pub(in ...) imports skipped dedup
    entirely, and a multi-line #[cfg(...))] attribute's last line
    ('))]') left the conditional import dedup-ELIGIBLE, so the
    cfg-gated use was deleted while its plain twin survived
    (conditional compilation broke)."""
    from capybase.file_linker import deduplicate_imports
    out, n = deduplicate_imports(
        "pub(super) use a;\nuse other;\npub(super) use a;\n", "rust")
    assert n == 1 and out.count("use a;") == 1, (
        "the scoped-visibility import dedups (pre-fix: invisible to "
        "the three hardcoded prefixes, count 0)")
    # the cfg'd import sits BELOW its plain twin: the duplicate to
    # remove is the CONDITIONAL one (source order keeps the first) —
    # the walk-up must protect it instead.
    text = ("use mac_only;\n"
            "#[cfg(all(\n    target_os = \"macos\",\n"
            "    feature = \"extra\",\n))]\n"
            "use mac_only;\n")
    out2, n2 = deduplicate_imports(text, "rust")
    assert n2 == 0 and out2.count("use mac_only;") == 2, (
        "the multi-line-cfg import is NOT dedup-eligible (pre-fix: "
        "'))]' read as non-attribute and the cfg'd use was deleted)")
    # mirror control: a SINGLE-LINE #[cfg(...)] was always protected
    out3, n3 = deduplicate_imports(
        "use mac_only;\n#[cfg(target_os = \"macos\")]\n"
        "use mac_only;\n", "rust")
    assert n3 == 0
    # the walk has NO intermediate-line bound (the second review: an
    # 8-line bound re-deleted the conditional import under a 10+-line
    # #[cfg(all(...))] — the exact victim again)
    deep = ("use mac_only;\n#[cfg(all(\n"
            + "".join(f'    feature = "f{i}",\n' for i in range(10))
            + "))]\nuse mac_only;\n")
    out4, n4 = deduplicate_imports(deep, "rust")
    assert n4 == 0 and out4.count("use mac_only;") == 2, (
        "a deep attribute stack still protects the conditional import")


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
