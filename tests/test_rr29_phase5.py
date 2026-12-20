"""REVIEW-REPORT-17 / Round 29 Phase 5 — the LOW/MEDIUM tier.

Every pin is behavioral where the fix is: the empty-resolved-enumeration
mass delete (RR29-13, three legs), record-counted mining support (14),
edition comments (15), blank-line deletion gating (16), divergent
directive anchors (17), amalgamation pop matching (18), the honest
intent-coverage docstring (20), the via last-arrow split (23), the
skipped-action channel (24), no dead flag guards (27), the bare
"no changes" skip (28), and rescued outcome stamping (29)."""

from pathlib import Path
from types import SimpleNamespace as NS

REPO = Path(__file__).resolve().parent.parent

RUST_BASE = (
    'pub fn alpha() -> i32 {\n    // doc a\n    1\n}\n\n'
    'pub fn beta() -> i32 {\n    // doc b\n    2\n}\n')
RUST_WRAPPED = (
    'pub mod wrapper {\n    pub fn alpha() -> i32 {\n        // doc a\n'
    '        1\n    }\n\n    pub fn beta() -> i32 {\n        // doc b\n'
    '        2\n    }\n}\n')


def _production_entities():
    """Mirror the jury wiring: flat pass + recursive merge for resolved."""
    from capybase.adapters.structural import enumerate_entities
    from capybase.jury_pipeline import _merge_container_children
    base_ents = enumerate_entities(RUST_BASE, "rust")
    resolved_ents = _merge_container_children(
        enumerate_entities(RUST_WRAPPED, "rust"),
        enumerate_entities(RUST_WRAPPED, "rust", recursive=True))
    return base_ents, resolved_ents


def test_rr29_13_wrapped_resolution_does_not_mass_delete_docstrings():
    """RR29-13 victim (fails pre-fix): the resolved buffer wraps the
    free functions in one mod — the flat enumeration is [] and fast
    path 1 read every source anchor as deleted, mass-deleting the
    docstrings it was invoked to restore."""
    from capybase.comment_reconciler import (
        build_comment_ledger, select_comment_frontier_with_fast_paths)
    base_ents, resolved_ents = _production_entities()
    ledger = build_comment_ledger(
        RUST_BASE, RUST_BASE, RUST_BASE, RUST_WRAPPED, "rust",
        base_entities=base_ents, current_entities=base_ents,
        replayed_entities=base_ents, resolved_entities=resolved_ents)
    out = select_comment_frontier_with_fast_paths(
        ledger, resolved_entities=resolved_ents)
    assert [a for a in out.fast_path_actions
            if a.reason_code == "ATTACHED_CODE_REMOVED"] == []


def test_rr29_13_rescope_family_compares_across_function_method():
    """RR29-13 frontier leg in isolation (fails pre-fix): with the
    container children SEEN (method anchors), the exact-string compare
    still read function:name as deleted — the parser's function/method
    split is containment-derived, so presence compares the name within
    the family."""
    from capybase.adapters.structural import enumerate_entities
    from capybase.comment_reconciler import (
        build_comment_ledger, select_comment_frontier_with_fast_paths)
    base_ents = enumerate_entities(RUST_BASE, "rust")
    rec_ents = enumerate_entities(RUST_WRAPPED, "rust", recursive=True)
    ledger = build_comment_ledger(
        RUST_BASE, RUST_BASE, RUST_BASE, RUST_WRAPPED, "rust",
        base_entities=base_ents, current_entities=base_ents,
        replayed_entities=base_ents, resolved_entities=rec_ents)
    out = select_comment_frontier_with_fast_paths(
        ledger, resolved_entities=rec_ents)
    assert [a for a in out.fast_path_actions
            if a.reason_code == "ATTACHED_CODE_REMOVED"] == []
    # the family does not leak across scopes: a function whose name
    # matches NO resolved entity still deletes (control)
    gone = RUST_BASE.replace(
        'pub fn beta() -> i32 {\n    // doc b\n    2\n}\n', "")
    gone_ents = enumerate_entities(gone, "rust")
    ledger2 = build_comment_ledger(
        RUST_BASE, RUST_BASE, RUST_BASE, gone, "rust",
        base_entities=base_ents, current_entities=base_ents,
        replayed_entities=base_ents, resolved_entities=gone_ents)
    out2 = select_comment_frontier_with_fast_paths(
        ledger2, resolved_entities=gone_ents)
    assert any(a.reason_code == "ATTACHED_CODE_REMOVED"
               for a in out2.fast_path_actions)


def test_rr29_13_empty_enumeration_degrades_to_comment_derived():
    """RR29-13 wiring-leg (fails pre-fix): [] threaded while the
    ledger's own resolved entry carries the anchor in another lineage
    — the comment-derived set must stand, not the empty one."""
    from capybase.comment_reconciler import (
        CommentClass, LedgerEntry, select_comment_frontier_with_fast_paths)

    def e(lid, version, anchor):
        return LedgerEntry(
            lineage_id=lid, version=version, text="t",
            cls=CommentClass.DEFERRED,
            start=0, end=1, anchor_symbol=anchor)
    ledger = [
        e("LC1", "base", "function:alpha"),
        e("LC1", "current", "function:alpha"),
        e("LC1", "replayed", "function:alpha"),
        # survived into resolved, re-anchored to its own lineage
        e("LC9", "resolved", "function:alpha"),
    ]
    out = select_comment_frontier_with_fast_paths(
        ledger, resolved_entities=[])
    assert [a for a in out.fast_path_actions
            if a.reason_code == "ATTACHED_CODE_REMOVED"] == []


def test_rr29_13_merge_container_children_dedupes_by_identity():
    from capybase.jury_pipeline import _merge_container_children
    flat = [NS(kind="class", name="W")]
    rec = [NS(kind="class", name="W"), NS(kind="method", name="alpha")]
    merged = _merge_container_children(flat, rec)
    assert [(x.kind, x.name) for x in merged] == \
        [("class", "W"), ("method", "alpha")]
    assert _merge_container_children([], []) == []
    assert _merge_container_children(None, None) == []


def test_rr29_14_support_counts_records_not_sites():
    """RR29-14 (fails pre-fix): one repair applying the same transform
    at 3 sites read as support 3 with consistency 1.0 — clearing
    DEFAULT_MIN_SUPPORT from a SINGLE session."""
    from capybase.mining import mine_patterns
    one = NS(mechanisms=["transform:foo->bar"] * 3,
             rewrites=[("foo", "bar")] * 3, problem_keys=("k",))
    assert mine_patterns([one], min_support=3) == []
    # three DISTINCT records still clear the bar (control)
    recs = [NS(mechanisms=["transform:foo->bar"],
               rewrites=[("foo", "bar")], problem_keys=(f"k{i}",))
            for i in range(3)]
    rules = mine_patterns(recs, min_support=3)
    assert rules and rules[0].support == 3, rules


def test_rr29_15_edition_inline_comment_parses(tmp_path):
    from capybase.verification import _infer_rust_edition
    (tmp_path / "Cargo.toml").write_text(
        '[package]\nname = "x"\nedition = "2018" # pinned by workspace\n')
    src = tmp_path / "src"
    src.mkdir()
    (src / "m.rs").write_text("fn f() {}\n")
    assert _infer_rust_edition(str(tmp_path), "src/m.rs") == "2018"


def test_rr29_16_blank_line_deletions_do_not_gate():
    """RR29-16 (fails pre-fix): a reformat dropping blank base lines
    set parent_has_deletions — the contract says NON-BLANK lines.

    The unit is a marker block as the parser cuts one: ``base`` is the
    whole file's, with ten lines after the block that neither side carries,
    and the block's own interior rides ``marker_base_text``. Read at the
    file's grain those ten are deletions too."""
    from capybase.conflict_extractor import _compute_parent_deletion_meta
    from capybase.conflict_model import ConflictSide, ConflictUnit

    outside = "".join(f"def out{i}(): return {i}\n" for i in range(10))

    def unit(base, cur, rep):
        return ConflictUnit(
            session_id="s", step_index=1, path="m.py", language="python",
            unit_id="m.py:1:0", unit_kind="text_marker_block",
            base=ConflictSide(label="BASE", text=base + outside),
            current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=cur),
            replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=rep),
            marker_base_text=base,
            original_worktree_text=(
                "<<<<<<< HEAD\n" + cur + "=======\n" + rep + ">>>>>>> b\n"
                + outside),
            marker_span=(0, cur.count("\n") + rep.count("\n") + 2))
    blanky = unit("a\n" + "\n" * 8 + "b\n", "a\nb\n",
                  "a\n" + "\n" * 8 + "b\n")
    meta = _compute_parent_deletion_meta(blanky)
    assert meta["parent_current_deleted_count"] == 0, meta
    assert meta["parent_has_deletions"] is False, meta
    # a REAL deletion of non-blank lines still gates (control)
    real = unit("a\n" + "".join(f"l{i}\n" for i in range(8)) + "b\n",
                "a\nb\n",
                "a\n" + "".join(f"l{i}\n" for i in range(8)) + "b\n")
    assert _compute_parent_deletion_meta(real)["parent_has_deletions"] \
        is True


def test_rr29_17_divergent_directive_anchors_decline():
    """RR29-17 (fails pre-fix): both sides add the SAME include at
    DIFFERENT anchors — the shared-dedupe emitted the block at the
    min anchor, relocating a side's include ahead of the declarations
    it depends on. Divergent anchor sets decline."""
    from capybase.conflict_model import ConflictSide, ConflictUnit
    from capybase.structural_resolver import _try_directive_union
    base = ("#include <common.h>\nint a;\nint b;\nint c;\nint d;\n"
            "struct T { int x; };\n")
    top = ("#include <common.h>\n#include <zlib.h>\nint a;\nint b;\n"
           "int c;\nint d;\nstruct T { int x; };\n")
    bottom = ("#include <common.h>\nint a;\nint b;\nint c;\nint d;\n"
              "#include <zlib.h>\nstruct T { int x; };\n")

    def unit(cur, rep):
        return ConflictUnit(
            session_id="s", step_index=1, path="m.c", language="c",
            unit_id="m.c:1:0",
            base=ConflictSide(label="BASE", text=base),
            current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=cur),
            replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=rep),
            original_worktree_text=base)
    assert _try_directive_union(unit(top, bottom)) is None
    # the common case still dedupes: same anchor, exactly ONE copy
    out = _try_directive_union(unit(top, top))
    assert out is not None and out.count("#include <zlib.h>") == 1


def test_rr29_18_amalgamation_pop_matches_the_stack_top(tmp_path):
    """RR29-18 (fails pre-fix): a prose '/* End of test */' inside an
    inlined body popped the section stack, re-parenting every later
    diagnostic to the wrong source."""
    from capybase.verification import (amalgamation_sections,
                                       amalgamation_section_stem)
    body = (
        "/************** Begin file vdbe.c *******/\n"
        "int vdbe_code() {\n"
        "    /* End of test */\n"
        "    return 1;\n"
        "}\n"
        "/************** End of vdbe.c *******/\n")
    f = tmp_path / "sqlite3.c"
    f.write_text(body)
    sections = amalgamation_sections(f)
    assert amalgamation_section_stem(sections, 4) == "vdbe"


def test_rr29_20_docstring_states_both_phases():
    """The method's own statement of what it does: both phases of the
    helper, and the law that the restored text is a validated candidate
    — never an edit of a validated answer (the claim it used to make)."""
    src = (REPO / "src/capybase/orchestrator.py").read_text()
    i = src.index("def _try_intent_coverage_repair")
    ds = src[i:i + 2400]
    assert "ONE-SIDE additions" in ds
    assert "never an edit of a" in ds and "POST-ACCEPT MUTATION" not in ds


def test_rr29_23_via_roundtrip_splits_at_the_last_arrow():
    """RR29-23 (fails pre-fix): the lazy first-arrow split tore
    C++/Rust call forms containing arrows — three sessions mined a
    bogus rule one rail from rewriting 'ptr' everywhere."""
    from capybase.experience import RepairExperience
    plan = NS(
        plan_id="p1", obligation_states=set(), residuals=[],
        operations=[NS(via="transform:ptr->get()->ptr.get()", file="a.rs")])
    exp = RepairExperience.from_replay_plan(plan)
    assert exp.rewrites == (("ptr->get()", "ptr.get()"),), exp.rewrites
    assert exp.mechanisms == ("transform:ptr->get()->ptr.get()",)


def test_rr29_24_unapplicable_actions_ride_the_skipped_channel():
    """RR29-24 (fails pre-fix): an action on a lineage with NO resolved
    entry no-oped silently while the tallies counted it performed."""
    from capybase.comment_reconciler import apply_comment_plan
    resolved = "def f():\n    pass\n"
    plan = NS(actions=[NS(lineage_id="L9", operation="delete")])
    out, skipped = apply_comment_plan(resolved, [], plan, "python")
    assert out == resolved                       # buffer unchanged
    # RR31-12: the skip tuple carries its CAUSE first
    assert skipped == [("no_resolved_entry", "L9", "delete", 0)], skipped


def test_rr29_27_no_dead_flag_guards_anywhere():
    import re
    bad = []
    for f in (REPO / "src/capybase").rglob("*.py"):
        txt = f.read_text(errors="replace")
        for m in re.finditer(r"^[ \t]*if (?:not True|False):[ \t]*$",
                             txt, re.M):
            ln = txt[:m.start()].count("\n") + 1
            bad.append(f"{f.relative_to(REPO)}:{ln}")
    assert bad == [], bad


def test_rr29_28_bare_no_changes_does_not_skip():
    from capybase.orchestrator import _rebase_continue_empty
    # a CONFLICT-shaped failure carrying the phrase: no skip (victim)
    cont = NS(stdout="", stderr=(
        "CONFLICT (content): Merge conflict in src/net.c\n"
        "error: could not apply... no changes were found in some "
        "files\n"))
    assert _rebase_continue_empty(cont) is False
    # the bare phrase alone is not empty-pick evidence either
    assert _rebase_continue_empty(NS(stdout="no changes were made",
                                     stderr="")) is False
    # git's real empty-pick phrasings still skip (controls)
    assert _rebase_continue_empty(
        NS(stdout="", stderr="nothing to commit, working tree clean"))
    assert _rebase_continue_empty(
        NS(stdout="", stderr="The previous cherry pick is now empty"))
    assert _rebase_continue_empty(
        NS(stdout="", stderr="no changes were made to the working tree"))


def test_rr29_29_rescued_outcome_rows_carry_what_shipped():
    """RR29-29 (fails pre-fix): the rows appended at escalation time
    kept accepted=None after a rescue shipped a candidate — every
    reader disagreed with what shipped."""
    from capybase.orchestrator import Orchestrator
    unit_a, unit_b = NS(unit_id="a"), NS(unit_id="b")
    cand = NS(candidate_id="rescued")
    result = NS(outcomes=[NS(unit=unit_a, accepted=None),
                          NS(unit=unit_b, accepted=NS(candidate_id="k"))])
    Orchestrator._stamp_rescued_outcomes(
        # RR32-13: the stamp is a method now (self first) and clears
        # the per-step convergence ledgers for every rescued uid.
        NS(_step_convergence_hashes={}, _step_failure_sigs={}),
        result, [(unit_a, cand), (unit_b, NS(candidate_id="other"))])
    assert result.outcomes[0].accepted is cand
    # an existing accept is never overwritten (first-wins)
    assert result.outcomes[1].accepted.candidate_id == "k"
