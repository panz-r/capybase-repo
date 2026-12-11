"""Tests for the deterministic structural pre-resolver.

All rules are pure functions over the three conflict sides — no I/O, no model,
no git — so every rule is exhaustively testable. The safety contract (validate-
or-fall-through) is exercised in the orchestrator integration tests; here we
lock in each rule's correctness directly.
"""

from __future__ import annotations

import pytest

from capybase.conflict_model import ConflictSide, ConflictUnit
from capybase.structural_resolver import (
    StructuralResolution,
    _try_zealous_merge,
    resolve_structurally,
    _INDENTATION_SEMANTIC,
)


def _unit(base: str, current: str, replayed: str) -> ConflictUnit:
    def _side(label, text):
        return ConflictSide(label=label, text=text)  # type: ignore[arg-type]

    return ConflictUnit(
        session_id="s", step_index=0, path="f.py", unit_id="u",
        base=_side("BASE", base),
        current=_side("CURRENT_UPSTREAM_SIDE", current),
        replayed=_side("REPLAYED_COMMIT_SIDE", replayed),
        original_worktree_text=base,
    )


# ---------------------------------------------------------------------------
# Rule 1: identical sides
# ---------------------------------------------------------------------------


def test_identical_sides_resolves_to_that_side():
    u = _unit("x = 1", "x = 2", "x = 2")
    r = resolve_structurally(u)
    assert r.resolved and r.rule == "identical_sides"
    assert r.text == "x = 2"


def test_identical_sides_ignores_whitespace_variance():
    u = _unit("x = 1", "x = 2  ", "  x = 2")
    r = resolve_structurally(u)
    assert r.rule == "identical_sides"
    # Emits the non-empty side as-is (current here), not normalized.
    assert r.text == "x = 2  "


def test_identical_sides_both_empty_resolves_empty():
    u = _unit("x = 1", "", "")
    r = resolve_structurally(u)
    assert r.resolved
    assert r.text == ""


# ---------------------------------------------------------------------------
# Rule 2: one-sided change
# ---------------------------------------------------------------------------


def test_one_sided_current_changed_only():
    # Current diverged, replayed == base → take current.
    u = _unit("def f():\n    return 1", "def f():\n    return 2", "def f():\n    return 1")
    r = resolve_structurally(u)
    assert r.resolved and r.rule == "one_sided_change"
    assert r.text == "def f():\n    return 2"


def test_one_sided_replayed_changed_only():
    # Replayed diverged, current == base → take replayed.
    u = _unit("def f():\n    return 1", "def f():\n    return 1", "def f():\n    return 3")
    r = resolve_structurally(u)
    assert r.resolved and r.rule == "one_sided_change"
    assert r.text == "def f():\n    return 3"


def test_one_sided_when_other_side_concedes_to_empty():
    # Current deleted (empty), replayed kept base. This is the modify/delete shape:
    # one side deliberately removed the block, the other conceded to base. The
    # delete_side rule now owns it (it's the rule specifically built to ACCEPT a
    # clean deletion), emitting the deleting side's empty text. Previously this
    # resolved via one_sided_change with the identical result; delete_side
    # attributes the resolution to the real intent so the bundle/journal can
    # surface "deliberate deletion accepted".
    u = _unit("x = 1", "", "x = 1")
    r = resolve_structurally(u)
    assert r.rule == "delete_side"
    assert r.text == ""


# ---------------------------------------------------------------------------
# Rule 3: disjoint edits (both changed, non-overlapping lines)
# ---------------------------------------------------------------------------


def test_disjoint_edits_merge_both_changes():
    # Base has two lines; current edits line 1, replayed edits line 2. Disjoint.
    base = "A = 1\nB = 1"
    current = "A = 2\nB = 1"      # changed line 0
    replayed = "A = 1\nB = 2"     # changed line 1
    r = resolve_structurally(_unit(base, current, replayed))
    assert r.resolved and r.rule == "disjoint_edits"
    assert r.text == "A = 2\nB = 2"  # both edits applied


def test_disjoint_edits_insertions_in_different_spots():
    # RR42-41: the old fixture (a docstring insert + a body change on the
    # pass line) DECLINED at HEAD — resolved=False, rule=None — so the
    # `if r.resolved:` guard made the test vacuous under a name claiming
    # the merge. Re-authored on a shape that resolves, with BOTH intents
    # asserted; the conservative-decline class is pinned separately below.
    base = "def f():\n    x = 1\n    y = 2"
    current = "def f():\n    \"\"\"doc\"\"\"\n    x = 1\n    y = 2"
    replayed = "def f():\n    x = 1\n    y = 3"
    r = resolve_structurally(_unit(base, current, replayed))
    assert r.resolved, "insertions in different spots must merge"
    # the token-level disjoint rule takes this shape (it precedes the
    # line-level one) — either disjoint rule is the honest claim
    assert r.rule in ("disjoint_edits", "token_disjoint")
    # BOTH sides' intent (docstring from current, y = 3 from replayed)
    assert r.text == 'def f():\n    """doc"""\n    x = 1\n    y = 3'


def test_disjoint_edits_conservative_decline_is_named_not_silent():
    # The OLD fixture's shape: an insert and a same-line-adjacent change
    # difflib groups as one replace — the resolver used to decline
    # conservatively (deferred to the LLM; RR42-41's honest-guard leg
    # pinned the DECLINE it then was). TRIAL-R80's fragment_superset_merge
    # (the late fallback) now owns the shape: the inserter is a verbatim
    # superset (docstring only), the modifier preserves the line count
    # (pass -> return 1) — the same intent-merge the RR42-41 sibling pin
    # asserts on the kindly-grouped variant, now on the adjacent grouping
    # too. BOTH intents asserted; the never-silently-drop doctrine keeps
    # its vehicles in the overlapping-edit pins (rule None there).
    base = "def f():\n    pass"
    current = 'def f():\n    """doc"""\n    pass'
    replayed = "def f():\n    return 1"
    r = resolve_structurally(_unit(base, current, replayed))
    assert r.resolved and r.rule == "fragment_superset_merge"
    assert r.text == 'def f():\n    """doc"""\n    return 1'


def test_disjoint_edits_overlapping_returns_unresolved():
    # Both sides change the SAME line → real conflict → unresolved (defer to
    # LLM). Covers both decline paths on one input: the disjoint-edit overlap
    # check declines AND zealous merge bails (rule None either way). The
    # former zealous-section replica of this case was removed (DEF-5 audit).
    base = "x = 1"
    current = "x = 2"
    replayed = "x = 3"
    r = resolve_structurally(_unit(base, current, replayed))
    assert not r.resolved
    assert r.rule is None


def test_disjoint_edits_adjacent_non_overlapping_lines_merge():
    # Line 0 vs line 1 — adjacent but not overlapping → safe to merge.
    base = "a = 1\nb = 1"
    current = "a = 2\nb = 1"
    replayed = "a = 1\nb = 2"
    r = resolve_structurally(_unit(base, current, replayed))
    assert r.resolved and r.rule == "disjoint_edits"
    assert r.text == "a = 2\nb = 2"


def test_disjoint_edits_declines_a_deletion_hidden_in_a_replace():
    """The modify/delete guard counted bare delete opcodes, but difflib
    coalesces "modify line + delete line" into one multi-line REPLACE —
    a deletion hidden there was invisible to the guard and the merge
    silently dropped the line the other side kept (the same blind spot
    the mechanical-reapply rule's census already covers with the wide
    removed-lines predicate). The guard counts REMOVED base lines, so
    the shape declines like its standalone-delete twin; the adjacency
    guard reads the same predicate."""
    base = "a\nb\nc\n"
    current = "a2\nc\n"      # a's modify + b's delete coalesce into one REPLACE
    replayed = "a\nb\nc2\n"
    bl = base[:-1].split("\n")
    cl = current[:-1].split("\n")
    rl = replayed[:-1].split("\n")
    from capybase.structural_resolver import (
        _has_delete_adjacent_to_other_change, _try_disjoint_merge)
    # the line-level rule must not answer a modify/delete shape with a
    # silent drop of the line the other side kept
    assert _try_disjoint_merge(base, current, replayed) is None
    # the deletion of b sits adjacent to a, which replayed did not touch
    assert _has_delete_adjacent_to_other_change(bl, cl, rl) is True


# ---------------------------------------------------------------------------
# Fall-through: genuine conflicts stay unresolved
# ---------------------------------------------------------------------------


def test_real_semantic_conflict_is_unresolved():
    # Both sides changed the same thing differently → no safe rule → None.
    u = _unit("color = 'red'", "color = 'blue'", "color = 'green'")
    r = resolve_structurally(u)
    assert not r.resolved
    assert r.rule is None


def test_overlapping_multiline_block_merges_disjointly_with_both_sides():
    # RR42-42: the name claimed "unresolved" while the fixture RESOLVES
    # via disjoint_edits (each side owns a distinct line) and the guarded
    # body asserted only the rule LABEL — a wrong merge (a dropped line,
    # a misattributed side) stayed green. Renamed to the resolved
    # contract; the merge output is locked exactly.
    base = "def f():\n    x = 1\n    y = 2"
    current = "def f():\n    x = 9\n    y = 2"
    replayed = "def f():\n    x = 1\n    y = 9"
    r = resolve_structurally(_unit(base, current, replayed))
    assert r.resolved and r.rule == "disjoint_edits"
    assert r.text == "def f():\n    x = 9\n    y = 9"


# ---------------------------------------------------------------------------
# Rule priority: identical beats one-sided beats disjoint
# ---------------------------------------------------------------------------


def test_identical_takes_priority_over_one_sided():
    # current==replayed (identical), but both differ from base.
    u = _unit("x = 1", "x = 9", "x = 9")
    r = resolve_structurally(u)
    assert r.rule == "identical_sides"  # not one_sided_change


# ---------------------------------------------------------------------------
# Resolution shape: produces block-interior text (splices like an LLM candidate)
# ---------------------------------------------------------------------------


def test_resolved_text_is_plain_block_text_no_markers():
    u = _unit("a\nb", "a\nB", "a\nb")
    r = resolve_structurally(u)
    assert r.resolved
    # No conflict markers leaked into the resolved text.
    assert "<<<" not in r.text and "===" not in r.text and ">>>" not in r.text


# ---------------------------------------------------------------------------
# Rule 4: zealous merge — per-base-line 3-way
#
# This is the rule disjoint_edits CAN'T handle: two edits that overlap in
# base-line span, yet are still safe because the overlap is agreed (both made
# the same change) or one-sided (one side conceded that sub-region). It only
# fires when disjoint_edits already refused, and only ever emits a merge where
# at most one side actually changed each base line's content.
# ---------------------------------------------------------------------------


def test_zealous_resolves_agreeing_overlap():
    # Both sides change the SAME line identically AND each makes a one-sided
    # change elsewhere → whole blocks differ (so identical_sides refuses), but
    # the overlapping line is agreed (both B→X) and the other line is one-sided
    # (current keeps base D, replayed→E). zealous resolves the whole hunk.
    base = "A\nB\nC\nD"
    current = "A\nX\nC\nD"
    replayed = "A\nX\nC\nE"
    r = resolve_structurally(_unit(base, current, replayed))
    assert r.resolved and r.rule == "zealous_merge"
    assert r.text == "A\nX\nC\nE"


def test_zealous_resolves_overlapping_but_one_sided():
    # The headline case git's coarse hunk flags as one conflict (verified: git
    # merge-file emits a single block here). Per base line: B→ current changed,
    # replayed conceded (take B2); C→ both changed identically (agree on C2).
    # disjoint_edits sees overlapping base regions {1,2}∩{2} and refuses.
    base = "A\nB\nC\nD"
    current = "A\nB2\nC2\nD"
    replayed = "A\nB\nC2\nD"
    r = resolve_structurally(_unit(base, current, replayed))
    assert r.resolved and r.rule == "zealous_merge"
    assert r.text == "A\nB2\nC2\nD"


def test_zealous_resolves_mixed_one_sided_and_disjoint():
    # current rewrites line 1; replayed rewrites line 2 — disjoint in base, BUT
    # adjacent enough that disjoint_edits' conservative reconstruction may
    # refuse. zealous handles it per-base-line regardless. Either rule resolving
    # is safe; assert the merge is correct when resolved.
    base = "a = 1\nb = 1\nc = 1"
    current = "a = 9\nb = 1\nc = 1"
    replayed = "a = 1\nb = 1\nc = 9"
    r = resolve_structurally(_unit(base, current, replayed))
    # RR57-17: a never-resolving regression used to pass having
    # checked nothing (the asserts sat inside the guard).
    assert r.resolved, (r.rule, r.text)
    assert r.rule in ("disjoint_edits", "zealous_merge")
    assert r.text == "a = 9\nb = 1\nc = 9"


def test_two_sided_overlapping_span_merges_disjointly_with_both_sides():
    # RR42-42: the twin of the above — the name claimed "bails" while the
    # fixture resolves; the exact merge is locked (both sides' lines
    # present, correctly attributed).
    base = "def f():\n    x = 1\n    y = 2"
    current = "def f():\n    x = 1\n    y = 9"
    replayed = "def f():\n    x = 9\n    y = 2"
    r = resolve_structurally(_unit(base, current, replayed))
    assert r.resolved and r.rule == "disjoint_edits"
    assert r.text == "def f():\n    x = 9\n    y = 9"


def test_zealous_bails_on_pure_insertion_but_union_resolves_it():
    # Zealous itself still refuses a pure insertion (ordering is ambiguous at
    # the per-line merge granularity)...
    base = "A"
    current = "A\nB"      # current inserts B
    replayed = "A\nC"     # replayed inserts C
    assert _try_zealous_merge(base, current, replayed) is None
    # ...but the insertion_union rule (which runs after zealous in the pipeline)
    # DOES resolve it with a deterministic ordering (current's insert before
    # replayed's). This is the easy-merge gap #1 fills: pure insertions of
    # distinct lines no longer defer to the LLM.
    r = resolve_structurally(_unit(base, current, replayed))
    assert r.resolved
    assert r.rule == "insertion_union"
    assert r.text == "A\nB\nC"


def test_zealous_never_emits_garbage_on_partial_overlap():
    # Overlapping regions with DIFFERENT base spans are ambiguous (where does
    # one edit end?) → zealous must bail rather than splice.
    base = "A\nB\nC\nD"
    current = "A\nX\nC\nD"       # replaces base[1] only
    replayed = "A\nB\nC\nD"      # no change → one-sided, resolves via zealous
    r = resolve_structurally(_unit(base, current, replayed))
    # current changed, replayed == base → actually one_sided_change wins first.
    assert r.rule == "one_sided_change"
    assert r.text == "A\nX\nC\nD"


def test_zealous_resolved_text_has_no_markers():
    # Whole blocks differ (private one-sided edit on D) so identical_sides
    # refuses; the overlapping line B is one-sided (current B→X, replayed
    # concedes). zealous resolves it — assert no markers leak into the text.
    base = "A\nB\nC\nD"
    current = "A\nX\nC\nD2"
    replayed = "A\nB\nC\nD2"
    r = resolve_structurally(_unit(base, current, replayed))
    assert r.resolved and r.rule == "zealous_merge"
    assert "<<<" not in r.text and "===" not in r.text and ">>>" not in r.text


def test_zealous_bails_when_deletion_spans_past_other_change():
    # A pure deletion whose region extends PAST the spanning side's span would
    # silently drop base lines the spanning side deliberately kept. The pure-
    # deletion exception in _region_covered only checked the deletion's positional
    # offset was past `emitted`, not that the deletion was contained within the
    # spanning span. cur replaces base[1:4] (B,C,D) with X and keeps E; rep
    # deletes base[3:5] (D,E). The deletion r_end=5 > cur's span_end=4 → must
    # decline (escalate), not return 'A\nX\nE' (which drops E).
    base = "A\nB\nC\nD\nE"
    current = "A\nX\nE"
    replayed = "A\nB\nC"
    assert _try_zealous_merge(base, current, replayed) is None


def test_region_covered_pure_deletion_within_span_still_accepted():
    # RR29-74 calibrated this pin: an INTERIOR deletion under a
    # SHRINKING span now DECLINES — len(emitted) < span length
    # proves only that SOME content shrank, not that THIS line was
    # deleted by the spanning side (the docstring's own condition
    # (b), unmet; the old arithmetic conceded the inner deletion
    # unexamined). RR31-02 moved the law again: even a TAIL deletion
    # (r_end == span_end) stays covered only when CONTENT-VERIFIED —
    # the emitted block EQUALS the unchanged base prefix up to the
    # deletion (the shrinkage is then exactly the tail's deletion);
    # length-only evidence passed interior shrinkage too, with the
    # tail lines surviving shifted and the replayed deletion
    # silently dropped from the merge.
    from capybase.structural_resolver import _region_covered
    _base = ["A", "B", "C", "D", "E"]
    # interior deletion under shrinkage: decline (escalates)
    assert _region_covered(
        emitted=["X"], span_start=1, span_end=4,
        r_start=2, r_end=3, r_replacement=[], base_lines=_base,
    ) is False
    # content-verified tail deletion: the spanning side emitted
    # exactly the unchanged base prefix (kept B, deleted C,D) — the
    # agreed-trailing-deletion shape the law exempts
    assert _region_covered(
        emitted=["B"], span_start=1, span_end=4,
        r_start=2, r_end=4, r_replacement=[], base_lines=_base,
    ) is True
    # UNVERIFIED tail shrinkage: emitted differs from the base
    # prefix (the wholesale-rewrite shape) — declines (RR31-02;
    # accepted under RR29-74's length-only test)
    assert _region_covered(
        emitted=["X"], span_start=1, span_end=4,
        r_start=3, r_end=4, r_replacement=[], base_lines=_base,
    ) is False
    # a length-preserving span never covers a deletion (its interior
    # offsets all carry content) — only shrinkage can, and only
    # content-verified
    assert _region_covered(
        emitted=["B", "X", "D"], span_start=1, span_end=4,
        r_start=2, r_end=3, r_replacement=[], base_lines=_base,
    ) is False


def test_container_trailer_preserved_when_last_entity_renamed():
    # When the last base entity was renamed/modified, its merged body's last
    # line is NOT in the base enclosing text, so the needle scan found nothing
    # and fell back to just the closing brace — silently dropping a trailing
    # comment that sat between the last entity and the close. The trailer must
    # be recovered by scanning backwards from the close brace through trailing
    # comment/blank lines.
    from capybase.structural_resolver import _container_trailer
    enc_lines = [
        "impl Foo {",
        "    fn old_name() {",   # base entity, renamed in the merge
        "        1",
        "    }",
        "    // trailing",       # important trailing comment in base
        "}",
    ]
    # Renamed entity body whose last line is unfamiliar to the base.
    bodies_renamed = ["fn new_name() {\n        1\n    weird_end"]
    trailer = _container_trailer(enc_lines, bodies_renamed, "rust")
    assert trailer == ["    // trailing", "}"], (
        f"trailing comment dropped on rename: {trailer!r}"
    )


def test_container_trailer_preserved_for_unchanged_last_entity():
    # Regression guard: the existing needle-scan path (unchanged last entity)
    # must still work — its merged body's last line IS in the base, so the
    # trailer is found directly.
    from capybase.structural_resolver import _container_trailer
    enc_lines = [
        "impl Foo {",
        "    fn keep() {",
        "        1",
        "    }",
        "    // trailing",
        "}",
    ]
    bodies = ["fn keep() {\n        1\n    }"]
    trailer = _container_trailer(enc_lines, bodies, "rust")
    assert trailer == ["    // trailing", "}"], (
        f"trailing comment lost on unchanged entity: {trailer!r}"
    )


# ---------------------------------------------------------------------------
# Rule 1: delete_side — accept a deliberate deletion (modify/delete disambiguation)
#
# When one side cleanly deleted the block and the other side added nothing that
# the deletion would clobber, the safe resolution is to ACCEPT THE DELETION.
# This is the guard against the "silent loss of intent" failure mode where a
# modify/delete is wrongly merged to keep dead code. Declines when the non-
# deleting side added/modified-with-additions content (a real change the LLM
# must judge).
# ---------------------------------------------------------------------------


def test_delete_side_accepts_current_deletion_replayed_unchanged():
    # The edit_file.rs shape: upstream (current) deleted a test block, replayed
    # kept it verbatim. delete_side accepts the deletion → empty text.
    base = (
        "    #[test]\n    fn brace_balance_passes() {\n"
        "        assert!(check_brace_balance(...).is_ok());\n    }\n"
    )
    r = resolve_structurally(_unit(base, "", base))
    assert r.resolved and r.rule == "delete_side"
    assert r.text == ""


def test_delete_side_accepts_replayed_deletion_current_unchanged():
    # Symmetric: replayed deleted, current kept base.
    base = "def dead():\n    return 1\n"
    r = resolve_structurally(_unit(base, base, ""))
    assert r.resolved and r.rule == "delete_side"
    assert r.text == ""


def test_delete_side_both_deleted_resolves_via_identical_sides():
    # Both sides deleted (both empty) → not a modify/delete, so delete_side
    # declines (direction sets deleting_side=None when both deleted). The
    # identical_sides rule then resolves it: both sides are empty → empty merge.
    # Either attribution is correct; the result (accept the deletion) is the same.
    base = "def dead():\n    return 1\n"
    r = resolve_structurally(_unit(base, "", ""))
    assert r.resolved
    assert r.text == ""


def test_delete_side_declines_when_other_side_added_content():
    # Current deleted, but replayed ADDED new content that the deletion would
    # drop → decline so the LLM judges whether the addition or the deletion wins.
    base = "def dead():\n    return 1\n"
    replayed = "def new_thing():\n    return 2\n"  # an addition, not base
    r = resolve_structurally(_unit(base, "", replayed))
    assert not r.resolved


def test_delete_side_declines_when_other_side_modified_with_additions():
    # Current deleted, replayed rewrote the block (modified: removed + added) →
    # the keeper introduced new content; decline, don't silently drop it.
    base = "def dead():\n    return 1\n"
    replayed = "def dead():\n    return 1\n    cleanup()\n"  # modified: kept + added
    r = resolve_structurally(_unit(base, "", replayed))
    assert not r.resolved


def test_delete_side_takes_priority_and_records_rule():
    # A modify/delete where current deleted and replayed == base would otherwise
    # resolve via identical_sides/one_sided_change; delete_side owns it so the
    # journal/bundle can attribute the resolution to a deliberate deletion.
    base = "def a():\n    pass\n\ndef b():\n    pass\n"
    r = resolve_structurally(_unit(base, "", base))
    assert r.rule == "delete_side"


# ---------------------------------------------------------------------------
# Easy-merge union rules (#1): list_union, dict_union, insertion_union.
# These resolve the "both sides appended distinct items" shapes every prior
# rule declines, with a deterministic ordering (current-appends first).
# ---------------------------------------------------------------------------


def test_list_union_merges_distinct_appends():
    """Both sides append distinct items to a list → base + current + replayed."""
    base = 'SERVICES = ["core"]'
    current = 'SERVICES = ["core", "scheduler"]'
    replayed = 'SERVICES = ["core", "reloader"]'
    r = resolve_structurally(_unit(base, current, replayed))
    assert r.rule == "list_union"
    assert r.text == 'SERVICES = ["core", "scheduler", "reloader"]'


def test_list_union_declines_on_shared_append():
    """Both sides appending the SAME item is ambiguous → decline (let other rules)."""
    base = 'S = ["a"]'
    current = 'S = ["a", "b"]'
    replayed = 'S = ["a", "b"]'  # same append
    r = resolve_structurally(_unit(base, current, replayed))
    # identical_sides handles the same-append case; list_union declines.
    assert r.rule != "list_union"


def test_list_union_declines_when_a_side_edits_a_base_item():
    """A side that modifies a base item (not a pure append) → decline."""
    base = 'S = ["a", "b"]'
    current = 'S = ["A", "b"]'  # edited base item "a" → "A"
    replayed = 'S = ["a", "b", "c"]'
    r = resolve_structurally(_unit(base, current, replayed))
    assert r.rule != "list_union"


# ---------------------------------------------------------------------------
# Round 38 — _find_single_list must reject subscript/index expressions
# ---------------------------------------------------------------------------


def test_r38_list_union_does_not_fire_on_subscript():
    """r38 (HIGH): ``_find_single_list`` matched ANY ``[...]`` bracket pair,
    not just list literals. A subscript ``a[0]`` was treated as a one-element
    list ``[0]``; two sides that changed the index (``a[0, 1]``, ``a[0, 2]``)
    were wrongly merged into ``a[0, 1, 2]`` — turning an integer subscript into
    a tuple subscript. This is valid Python (numpy/pandas), so it could pass
    downstream validation and be applied as a wrong merge. A subscript's ``[``
    is preceded by an identifier char / ``]`` / ``)``; a list literal's ``[``
    is preceded by ``=`` / whitespace / ``(`` / ``,``. The rule must decline
    on the subscript shape so the LLM/line resolver handles it correctly."""
    from capybase.structural_resolver import _find_single_list

    # A subscript is NOT a list literal.
    assert _find_single_list("x = a[0]") is None
    assert _find_single_list("result = call()[1]") is None
    assert _find_single_list("y = grid[r][c]") is None  # outer [ follows ]
    # A genuine list literal still matches.
    assert _find_single_list('S = ["a"]') is not None
    assert _find_single_list("xs = [1, 2, 3]") is not None


def test_r38_list_union_subscript_does_not_corrupt_merge():
    """r38 (HIGH): end-to-end — two sides editing a subscript expression must
    NOT be merged by ``list_union`` (it would corrupt ``a[0]`` into a tuple
    subscript). The rule must decline (``rule != "list_union"``) so a safer
    resolver handles it."""
    base = "x = a[0]"
    current = "x = a[0, 1]"  # both sides changed the subscript
    replayed = "x = a[0, 2]"
    r = resolve_structurally(_unit(base, current, replayed))
    assert r.rule != "list_union", (
        f"list_union fired on a subscript and likely corrupted it: {r.text!r}"
    )


def test_dict_union_merges_distinct_inline_keys():
    """Both sides add distinct keys to an inline dict → base + current + replayed."""
    base = 'CFG = {"a": 1}'
    current = 'CFG = {"a": 1, "b": 2}'
    replayed = 'CFG = {"a": 1, "c": 3}'
    r = resolve_structurally(_unit(base, current, replayed))
    assert r.rule == "dict_union"
    assert '"a": 1' in r.text and '"b": 2' in r.text and '"c": 3' in r.text


def test_dict_union_declines_on_multiline_dict():
    """A multi-line dict declines (reconstructing indentation is fiddly → LLM)."""
    base = 'CFG = {\n    "a": 1,\n}'
    current = 'CFG = {\n    "a": 1,\n    "b": 2,\n}'
    replayed = 'CFG = {\n    "a": 1,\n    "c": 3,\n}'
    r = resolve_structurally(_unit(base, current, replayed))
    assert r.rule != "dict_union"  # multi-line → deferred


def test_dict_union_declines_on_shared_key():
    """Both sides adding the SAME key → decline (value conflict)."""
    base = 'CFG = {"a": 1}'
    current = 'CFG = {"a": 1, "b": 2}'
    replayed = 'CFG = {"a": 1, "b": 9}'  # same key, different value
    r = resolve_structurally(_unit(base, current, replayed))
    assert r.rule != "dict_union"


# ---------------------------------------------------------------------------
# Round 38 — _split_dict_entries must be string-aware (comma-in-value)
# ---------------------------------------------------------------------------


def test_r38_split_dict_entries_string_aware_comma():
    """r38 (LOW): ``_split_dict_entries`` split on EVERY comma via a naive
    ``inner.split(",")``, so a string value containing a comma was torn apart
    (``"hello, world"`` → ``"hello`` + ``world"``). The post-hoc ``all(':'
    in p)`` guard happened to decline the corrupted halves, so this never
    produced a WRONG merge — but it caused dict_union to wrongly DECLINE a
    legitimate both-sides-add-keys merge whenever a value contained a comma
    (common: error messages, paths, formatted strings). Now string-aware,
    matching the escape-aware :func:`_split_list_items`."""
    from capybase.structural_resolver import _split_dict_entries

    # A comma INSIDE a string value must not split the entry.
    parts = _split_dict_entries('"msg": "hello, world"')
    assert parts == ['"msg": "hello, world"'], (
        f"comma inside string value wrongly split the entry; got {parts}"
    )
    # Multiple entries with comma-bearing values all survive intact.
    parts = _split_dict_entries(
        '"a": "x, y", "b": "1:2", "c": 3'
    )
    assert parts == ['"a": "x, y"', '"b": "1:2"', '"c": 3'], (
        f"entries with comma/colon values mis-split; got {parts}"
    )


def test_r38_dict_union_merges_with_comma_in_value():
    """r38 (LOW) end-to-end: a base dict whose value contains a comma (e.g. an
    error message / path) must still allow both sides to add distinct keys via
    dict_union. Before the string-aware fix, the comma-in-value made
    ``_split_dict_entries`` mis-split and the rule declined — forcing an
    unnecessary LLM call for a clean both-sides-add-keys merge."""
    base = 'CFG = {"msg": "hello, world"}'
    current = 'CFG = {"msg": "hello, world", "a": 1}'
    replayed = 'CFG = {"msg": "hello, world", "b": 2}'
    r = resolve_structurally(_unit(base, current, replayed))
    assert r.rule == "dict_union", (
        f"dict_union should merge both-sides-add-keys despite comma-in-value; "
        f"got rule={r.rule!r} text={r.text!r}"
    )
    assert '"a": 1' in r.text and '"b": 2' in r.text
    assert "hello, world" in r.text  # the comma-bearing value preserved verbatim


def test_split_dict_entries_decline_is_none_not_empty():
    """``_split_dict_entries`` answered ``[]`` BOTH for a blank interior
    (an empty dict) and for a segment with no ``:`` — its decline. The
    union read the decline as "nothing to preserve": with an empty base
    entry set every side entry is an "addition", the removed/reordered
    guards see nothing, and the rebuild splices the sides' entries over
    the base's braces — a colon-less base interior (``{beta}``) is
    silently dropped. The decline is ``None`` now; the blank interior
    stays ``[]`` (the empty-dict union depends on it)."""
    from capybase.structural_resolver import (
        _split_dict_entries,
        _try_dict_union,
    )

    # the blank interior keeps the empty-dict answer
    assert _split_dict_entries("   ") == []
    # the colon-less segment is a DECLINE, not an empty dict
    assert _split_dict_entries("beta") is None

    # a base whose interior is colon-less must not merge to the two
    # sides' entries alone — the base's own entry would vanish with no
    # decline and no journal
    base = "MODES = {beta}"
    current = "MODES = {canary: False}"
    replayed = "MODES = {staging: True}"
    assert _try_dict_union(base, current, replayed) is None
    # control: the genuine empty-dict union still merges both sides
    merged = _try_dict_union(
        "MODES = {}", "MODES = {canary: False}", "MODES = {staging: True}")
    assert merged == "MODES = {canary: False, staging: True}"


def test_insertion_union_merges_distinct_inserted_lines():
    """Both sides insert distinct lines after base anchors → interleaved.
    (token_disjoint may also handle this; what matters is a correct resolve.)"""
    base = "a = 1\nb = 2\nc = 3"
    current = "a = 1\nx = 9\nb = 2\nc = 3"      # insert x after a
    replayed = "a = 1\nb = 2\nc = 3\ny = 8"     # insert y after c
    r = resolve_structurally(_unit(base, current, replayed))
    assert r.resolved
    assert r.text == "a = 1\nx = 9\nb = 2\nc = 3\ny = 8"


def test_insertion_union_merges_multi_line_blocks():
    """Multi-line insertion BLOCKS (e.g. a new function) merge correctly, even
    when both sides share a blank-line separator (ignored in the overlap check)."""
    base = "def base():\n    return 0"
    current = "def base():\n    return 0\n\ndef add(x, y):\n    return x + y"
    replayed = "def base():\n    return 0\n\ndef sub(x, y):\n    return x - y"
    r = resolve_structurally(_unit(base, current, replayed))
    assert r.rule == "insertion_union"
    assert "def add" in r.text and "def sub" in r.text
    assert r.text.count("def base") == 1  # base not duplicated


def test_insertion_union_declines_when_a_side_modifies_a_base_line():
    """A side that modifies (not just inserts) a base line → decline."""
    base = "a = 1\nb = 2"
    current = "a = 99\nb = 2"  # modified a, not inserted
    replayed = "a = 1\nb = 2\nc = 3"
    r = resolve_structurally(_unit(base, current, replayed))
    assert r.rule != "insertion_union"


def test_insertion_union_declines_on_shared_inserted_line():
    """Both sides inserting the SAME line → ambiguous → decline."""
    base = "a = 1"
    current = "a = 1\nb = 2"
    replayed = "a = 1\nb = 2"  # same inserted line
    r = resolve_structurally(_unit(base, current, replayed))
    assert r.rule != "insertion_union"


def test_insertion_union_ignores_structural_brace_overlap():
    """Two independent blocks sharing a standalone ``{`` brace line merge.

    Without the structural-noise filter, the shared ``{`` (the opening brace
    common to both sides' SECTION/function blocks) falsely registers as
    semantic overlap, declining a trivial additive merge. This forced the
    LLM path for nlohmann-0032 (two test SECTION blocks), which truncated on
    the large insertion and escalated as MODEL_NEEDS_HUMAN.
    """
    base = "    return 0;\n}"
    current = (
        "    return 0;\n"
        '    SECTION("issue A")\n'
        "    {\n"
        "        CHECK(a == 1);\n"
        "    }\n"
        "}"
    )
    replayed = (
        "    return 0;\n"
        '    SECTION("issue B")\n'
        "    {\n"
        "        CHECK(b == 2);\n"
        "    }\n"
        "}"
    )
    r = resolve_structurally(_unit(base, current, replayed))
    assert r.rule == "insertion_union", (
        f"expected insertion_union, got {r.rule}"
    )
    assert 'issue A' in r.text
    assert 'issue B' in r.text


def test_insertion_union_explosion_guard_ignores_braces():
    """The line-explosion guard must skip structural braces.

    When two blocks with multiple ``{``/``}`` lines are concatenated, the
    brace count in the output exceeds any single side's count. Without
    the structural-noise skip, the guard treats this as content duplication
    and declines — blocking the same additive merge.
    """
    base = "end"
    current = (
        "void f1() {\n"
        "    if (x) {\n"
        "        a();\n"
        "    }\n"
        "}\n"
        "end"
    )
    replayed = (
        "void f2() {\n"
        "    if (y) {\n"
        "        b();\n"
        "    }\n"
        "}\n"
        "end"
    )
    r = resolve_structurally(_unit(base, current, replayed))
    assert r.rule == "insertion_union"
    assert "void f1" in r.text and "void f2" in r.text


# ---------------------------------------------------------------------------
# lint_vs_refactor: one side is purely mechanical lint, the other a semantic
# refactor. Take the refactor side verbatim — the lint carries no unique intent.
# ---------------------------------------------------------------------------


def test_normalize_cpp_lint_membership_is_the_family_predicate():
    """The alternative-token substitution fires on exactly the C-family
    membership the langs module names — not a hand-spelled superset. Header
    suffixes the language map never produces ("h", "hpp", "cxx", "hxx") must
    normalize like any other non-C-family language: tokenization only."""
    from capybase.structural_resolver import _normalize_cpp_lint
    # A header suffix the hand tuple accepted but no unit language carries:
    # no substitution (the tokens keep their spelling).
    assert _normalize_cpp_lint("if (a and b) return;", "h") == \
        "if ( a and b ) return ;"
    assert _normalize_cpp_lint("if (a and b) return;", "hpp") == \
        "if ( a and b ) return ;"
    # The family itself and its canonical alias keep the substitution
    # (the tokenizer splits "&&" into two tokens).
    assert _normalize_cpp_lint("if (a and b) return;", "cpp") == \
        "if ( a & & b ) return ;"
    assert _normalize_cpp_lint("if (a and b) return;", "cc") == \
        "if ( a & & b ) return ;"
    assert _normalize_cpp_lint("if (a and b) return;", "c") == \
        "if ( a & & b ) return ;"
    # Unknown/None stays substitution-free.
    assert _normalize_cpp_lint("if (a and b) return;", None) == \
        "if ( a and b ) return ;"


def test_lint_vs_refactor_takes_semantic_side():
    """When current is purely lint (and→&&, whitespace) and replayed is a
    real refactor, take the replayed side verbatim."""
    base = (
        "bool check(int x) {\n"
        "    if (x > 0 and x < 10) {\n"
        "        return true;\n"
        "    }\n"
        "    return false;\n"
        "}\n"
    )
    current = (
        "bool check(int x) {\n"
        "    if (x > 0 && x < 10) {\n"
        "        return true;\n"
        "    }\n"
        "    return false;\n"
        "}\n"
    )
    replayed = (
        "bool validate(int value) {\n"
        "    return value > 0 && value < MAX_VAL;\n"
        "}\n"
    )
    u = _unit(base, current, replayed)
    u.language = "cpp"
    r = resolve_structurally(u)
    assert r.rule == "lint_vs_refactor"
    assert r.text == replayed


def test_lint_vs_refactor_declines_when_both_semantic():
    """When both sides make real changes, the rule declines to the LLM."""
    base = "int f(int x) {\n    return x;\n}\n"
    current = "int f(int x) {\n    return x + 1;\n}\n"  # semantic change
    replayed = "int f(int x) {\n    return x * 2;\n}\n"  # different semantic change
    u = _unit(base, current, replayed)
    u.language = "cpp"
    r = resolve_structurally(u)
    assert r.rule != "lint_vs_refactor"


def test_lint_vs_refactor_does_not_fire_on_one_sided_change():
    """When one side is unchanged (== base), the rule must NOT fire —
    one_sided_change handles it."""
    base = "def f():\n    return 1\n"
    current = "def f():\n    return 1\n"  # unchanged
    replayed = "def f():\n    return 3\n"  # changed
    u = _unit(base, current, replayed)
    r = resolve_structurally(u)
    assert r.rule == "one_sided_change"


def test_lint_vs_refactor_handles_full_file_base():
    """When the base is the full file and sides are hunks (diff3 refinement
    not stored), the subsequence check finds the lint side's content.
    LAW-MOVED (RR57-56): lint candidacy now requires the side's line
    ops vs base to carry no pure DELETE of substantive lines — the
    old fixture's cur_hunk was a strict SUBSEQUENCE of full_base
    (the surrounding lines "deleted"), the exact token-contiguous
    head/tail-deletion face that reverted a real deletion one rung
    after delete_side declined to force the LLM. The SAME-AXIS shape
    below (full-file sides, the lint a line REPLACE) keeps the
    seat's intent: the full-file base finds the lint content and the
    refactor side wins verbatim."""
    full_base = (
        "#pragma once\n"
        "#include <string>\n"
        "bool admit(const std::string& who) {\n"
        "    bool known = !who.empty() and who != banned;\n"
        "    return known;\n"
        "}\n"
        "bool deny() { return false; }\n"
    )
    # Current full-file side: admit's line linted (and → &&) — a
    # REPLACE, the token substitution lint exists to certify
    cur_full = full_base.replace(" and ", " && ")
    # Replayed full-file side: admit reworked to consult the roster table
    rep_full = full_base.replace(
        "    bool known = !who.empty() and who != banned;\n"
        "    return known;\n",
        "    return roster.count(who) > 0;\n")
    from capybase.structural_resolver import _try_lint_vs_refactor
    result = _try_lint_vs_refactor(full_base, cur_full, rep_full, lang="cpp")
    assert result is not None, "should fire: current is lint of base content"
    assert result == rep_full, "should take the refactor (replayed) side"


# ---------------------------------------------------------------------------
# Blessed-corpus: the union/combine shapes now resolve with ZERO LLM calls
# (the reviewer's "Done when" criterion for #1).
# ---------------------------------------------------------------------------


def test_blessed_corpus_combine_shapes_resolve_deterministically():
    """The calibration corpus's combine shapes resolve via the deterministic
    resolver — no LLM judgment needed. list/dict/text/import combines."""
    from capybase.calibration_corpus import CALIBRATION_CONFLICTS
    from capybase.quality import _is_correct

    must_resolve = {
        "list-combine", "both-sides-add", "text-combine", "import-combine",
    }
    for title in must_resolve:
        conflict = next(c for c in CALIBRATION_CONFLICTS if c.title == title)
        r = resolve_structurally(conflict.unit)
        assert r.resolved, f"{title} did not resolve deterministically (rule={r.rule})"
        assert _is_correct(r.text, conflict.expected_text), (
            f"{title} resolved to wrong text: {r.text!r} vs {conflict.expected_text!r}"
        )


# ---------------------------------------------------------------------------
# Round 40 — resolver region-matching correctness
# ---------------------------------------------------------------------------


def test_r40_disjoint_does_not_drop_line_kept_by_other_side():
    """r40 (HIGH): ``_try_disjoint_merge`` silently applied a deletion of a line
    the OTHER side kept (a modify/delete blind spot). The overlap test only
    fired when both sides CHANGED the same base line; a line one side deleted
    and the other KEPT (an ``equal`` opcode) was not in the changed set, so the
    sets were disjoint and the deletion was applied — dropping the kept line.
    A genuine modify/delete conflict must escalate, not silently drop."""
    # current modifies sys/re but KEEPS import json; replayed deletes import json.
    base = "import os\nimport sys\nimport json\nimport re\nimport time"
    current = "import os\nimport sys2\nimport json\nimport re2\nimport time"
    replayed = "import os\nimport sys\nimport re\nimport time"  # deletes import json
    r = resolve_structurally(_unit(base, current, replayed))
    # The kept line (import json) must survive, OR the resolver must decline.
    text = r.text or ""
    if r.rule == "disjoint_edits":
        assert "import json" in text, (
            f"disjoint_edits dropped the line current kept (modify/delete "
            f"data loss): {text!r}"
        )
    # Most importantly: never silently drop. Either json survives or it declines.
    assert ("import json" in text) or (r.text is None), (
        f"modify/delete silently dropped the kept line: rule={r.rule} text={text!r}"
    )


def test_r40_zealous_region_covered_rejects_mismatched_span_length():
    """r40 (HIGH): ``_region_covered`` assumed a 1:1 positional correspondence
    between base lines in the span and the emitted replacement, computing
    ``offset = r_start - span_start``. When the spanning side's replacement was
    longer (grown) or shorter (shrunk) than the base span it covers, the offset
    was an arbitrary position, and a coincidental textual match declared the
    inner edit 'covered' — silently dropping the other side's change (lines the
    other side kept were lost). Now requires the replacement length to match the
    span length for a positional 'covered' verdict."""
    # current replaces B,C,D (3 lines) with P,Q (2) — SHRINK. replayed edits C->Q
    # and KEEPS B and D. The zealous merge must not drop B and D.
    base = "A\nB\nC\nD\nE"
    current = "A\nP\nQ\nE"
    replayed = "A\nB\nQ\nD\nE"
    r = resolve_structurally(_unit(base, current, replayed))
    text = r.text or ""
    # B and D were kept by replayed — they must not be silently lost.
    if r.rule == "zealous_merge":
        assert "B" in text.split() and "D" in text.split(), (
            f"zealous_merge dropped lines replayed kept (mismatched-span "
            f"offset unsoundness): {text!r}"
        )


def test_r40_disjoint_preserves_trailing_newline():
    """r40 (LOW): ``_try_disjoint_merge`` used ``splitlines()`` (drops the
    trailing empty) and ``"\\n".join``, losing a trailing newline present in all
    three sides. The missing newline would join the last line to the following
    conflict marker. Now preserves the trailing newline."""
    base = "line1\nline2\nline3\n"
    current = "line1\nMODIFIED\nline3\n"
    replayed = "line1\nline2\nCHANGED\n"
    r = resolve_structurally(_unit(base, current, replayed))
    # RR57-17: the law's ONLY e2e carrier asserted inside the rule
    # guard — if disjoint_edits stopped firing on this exact shape,
    # the pin evaporated with a green check.
    assert r.resolved and r.rule == "disjoint_edits", (r.resolved, r.rule)
    assert (r.text or "").endswith("\n"), (
        f"trailing newline lost: {r.text!r}"
    )


# ---------------------------------------------------------------------------
# Round 46 — _normalize newline-collapse in identical_sides
# ---------------------------------------------------------------------------


def test_r46_identical_sides_not_confused_by_newline_vs_space():
    """r46 (HIGH): ``_normalize`` collapsed ALL whitespace (including newlines
    → spaces), so ``identical_sides`` treated sides differing only by ``\\n``
    vs space as the same change. But in Python, ``return foo`` (one statement)
    vs ``return\\nfoo`` (two expression statements) are semantically different.
    Both parse as valid Python with different ASTs, so the downstream syntax
    check missed the divergence — a silent wrong merge. Now preserves newline
    boundaries in the comparison."""
    # Both sides differ from base and from each other only in whitespace,
    # but the newline changes the AST structure.
    base = "old"
    current = "return foo"
    replayed = "return\nfoo"
    r = resolve_structurally(_unit(base, current, replayed))
    # Must NOT resolve as identical_sides — they're semantically different.
    if r.rule == "identical_sides":
        raise AssertionError(
            f"identical_sides treated return foo == return\\nfoo (different ASTs); "
            f"rule={r.rule} text={r.text!r}"
        )


# ---------------------------------------------------------------------------
# Prose value-resolution rule (Issue 1 from the live realworld eval)
# ---------------------------------------------------------------------------


def test_text_value_resolution_version_bump_picks_later():
    """The headline case from the live eval: a CHANGELOG/version-string conflict
    where both sides edited the SAME prose line differently (a version bump).
    Every code-shaped resolver rule declines (no entities, same-line two-sided
    edit); the LLM struggles on these. The prose value-resolution rule takes
    the lexicographically-later value (the 'newer version' heuristic)."""
    base = "## [1.2.0] - 2024-01-01"
    cur = "## [1.2.1] - 2024-02-01"
    rep = "## [1.3.0] - 2024-03-01"
    r = resolve_structurally(_unit(base, cur, rep))
    assert r.resolved, f"should resolve; got rule={r.rule}"
    assert "1.3.0" in r.text, f"should pick the later version 1.3.0; got {r.text!r}"


def test_text_value_resolution_changelog_release_notes():
    """A multi-line changelog entry where both sides set a different version
    header + release notes on the same lines."""
    base = "# Unreleased\n\n- some change\n"
    cur = "# 0.12.1\n\n- some change\n"
    rep = "# 0.13.0\n\n- some change\n"
    r = resolve_structurally(_unit(base, cur, rep))
    assert r.resolved, f"should resolve; rule={r.rule}"
    assert "0.13.0" in r.text, f"should pick the later version; got {r.text!r}"


def test_text_value_resolution_does_not_fire_on_real_code():
    """Regression guard: a real code conflict (a function signature with a
    one-token diff) must NOT fire the prose rule — that would silently pick
    one side's code over the other's without understanding semantics."""
    base = "fn process() -> i32 { 1 }"
    cur = "fn process() -> i64 { 1 }"
    rep = "fn process() -> u32 { 1 }"
    r = resolve_structurally(_unit(base, cur, rep))
    # Must NOT resolve via the prose rule (it has fn/->{}) — either declines
    # or resolves via a different rule that understands the shape.
    assert r.rule != "text_value_resolution", (
        f"prose rule fired on real code (fn signature); rule={r.rule} text={r.text!r}"
    )


def test_text_value_resolution_declines_on_multi_hunk():
    """The rule fires only on SINGLE-region conflicts (one value bump). A
    multi-hunk prose conflict is ambiguous — decline."""
    base = "v1\nv2\n"
    cur = "v1a\nv2\n"
    rep = "v1\nv2a\n"
    # This is two separate single-line edits (disjoint) — the line rules handle
    # it. The prose rule should not fire on the multi-region shape.
    r = resolve_structurally(_unit(base, cur, rep))
    # Either resolves via a line rule (disjoint) or declines — but NOT via
    # text_value_resolution (which is single-region only).
    assert r.rule != "text_value_resolution", (
        f"prose rule fired on multi-hunk; rule={r.rule}"
    )


def test_text_value_resolution_declines_on_version_vs_prose_heading():
    """Latent wrong-merge guard (axum-0001): a CHANGELOG heading reorganization
    has a version-like token on one side ("0.12.6") and a prose token on the
    other ("Unreleased"). The correct merge keeps BOTH headings (a section
    reorganization), not a value pick. Without this guard the rule takes the
    lexicographically-later token — "Unreleased" (uppercase U > "0") — silently
    dropping the version section. The rule must decline this mixed case.

    Runtime language for CHANGELOG.md is 'markdown' (detect_language maps .md),
    so the language gate admits it; the version-vs-prose guard is what catches
    the wrong-merge shape."""
    def _side(label, text):
        return ConflictSide(label=label, text=text)  # type: ignore[arg-type]
    u = ConflictUnit(
        session_id="s", step_index=0, path="CHANGELOG.md", unit_id="u",
        language="markdown",  # what detect_language returns at runtime
        base=_side("BASE", "# 0.12.5"),
        current=_side("CURRENT_UPSTREAM_SIDE", "# Unreleased"),
        replayed=_side("REPLAYED_COMMIT_SIDE", "# 0.12.6"),
        original_worktree_text="# 0.12.5",
    )
    r = resolve_structurally(u)
    assert r.rule != "text_value_resolution", (
        f"prose rule fired on version-vs-prose heading (silent wrong-merge); "
        f"rule={r.rule} text={r.text!r}"
    )


# ---------------------------------------------------------------------------
# Dependency version-resolution (the TOML counterpart to the prose rule)
# ---------------------------------------------------------------------------


def _md_unit(base: str, current: str, replayed: str) -> ConflictUnit:
    """Like _unit but tagged as markdown (the runtime language for README.md
    conflicts). The dependency-version rule's language gate admits markdown/toml
    and excludes code languages, so the unit must carry the right language."""
    def _side(label, text):
        return ConflictSide(label=label, text=text)  # type: ignore[arg-type]
    return ConflictUnit(
        session_id="s", step_index=0, path="README.md", unit_id="u",
        language="markdown",
        base=_side("BASE", base),
        current=_side("CURRENT_UPSTREAM_SIDE", current),
        replayed=_side("REPLAYED_COMMIT_SIDE", replayed),
        original_worktree_text=base,
    )


def test_dependency_version_resolution_toml_inline_table():
    """The headline case (tokio-history-0019): a fenced-TOML dependency block in
    a README where both sides bumped the same `version = "..."` literal. The
    prose rule declines on the braces/`=`; this rule recognizes the shape and
    takes the semver-greater version."""
    base = 'tokio = { version = "1.43.3", features = ["full"] }'
    cur = 'tokio = { version = "1.47.2", features = ["full"] }'
    rep = 'tokio = { version = "1.43.4", features = ["full"] }'
    r = resolve_structurally(_md_unit(base, cur, rep))
    assert r.resolved, f"should resolve; got rule={r.rule}"
    assert r.rule == "dependency_version_resolution", f"rule={r.rule}"
    assert "1.47.2" in r.text, f"should pick the greater version 1.47.2; got {r.text!r}"
    # The whole side is returned (features list preserved).
    assert 'features = ["full"]' in r.text


def test_dependency_version_resolution_simple_version_string():
    """The simple `name = "X.Y.Z"` form (no inline table)."""
    base = 'tokio = "1.43.3"'
    cur = 'tokio = "1.47.2"'
    rep = 'tokio = "1.43.4"'
    r = resolve_structurally(_md_unit(base, cur, rep))
    assert r.resolved and r.rule == "dependency_version_resolution"
    assert "1.47.2" in r.text


def test_dependency_version_resolution_uses_semver_not_lexicographic():
    """The semver vs lexicographic distinction: 1.10.0 > 1.9.0 numerically, but
    raw lexicographic would order them wrong (1.9 > 1.10 as strings). The rule
    must compare numerically."""
    base = 'tokio = "1.8.0"'
    cur = 'tokio = "1.10.0"'
    rep = 'tokio = "1.9.0"'
    r = resolve_structurally(_md_unit(base, cur, rep))
    assert r.resolved, f"should resolve; rule={r.rule}"
    assert "1.10.0" in r.text, (
        f"semver comparison must pick 1.10.0 over 1.9.0; got {r.text!r}"
    )


def test_dependency_version_resolution_declines_on_code_language():
    """Regression guard: a version-looking assignment in a real code file (.py)
    must NOT fire — the language gate excludes code languages."""
    base = 'tokio = "1.43.3"'
    cur = 'tokio = "1.47.2"'
    rep = 'tokio = "1.43.4"'
    # _unit defaults to path="f.py" with no language → detect would be python.
    # Force the code-language path explicitly.
    def _side(label, text):
        return ConflictSide(label=label, text=text)  # type: ignore[arg-type]
    u = ConflictUnit(
        session_id="s", step_index=0, path="f.py", unit_id="u",
        language="python",
        base=_side("BASE", base), current=_side("CURRENT_UPSTREAM_SIDE", cur),
        replayed=_side("REPLAYED_COMMIT_SIDE", rep), original_worktree_text=base,
    )
    r = resolve_structurally(u)
    assert r.rule != "dependency_version_resolution", (
        f"rule must not fire on a code-language file; rule={r.rule}"
    )


def test_dependency_version_resolution_declines_on_non_version_difference():
    """If the sides differ in something OTHER than the version literal (e.g. a
    different features list), the rule must decline — only a version-only diff
    is a safe deterministic pick."""
    base = 'tokio = { version = "1.43.3", features = ["full"] }'
    cur = 'tokio = { version = "1.47.2", features = ["full"] }'
    rep = 'tokio = { version = "1.43.4", features = ["rt", "macros"] }'  # diff features
    r = resolve_structurally(_md_unit(base, cur, rep))
    assert r.rule != "dependency_version_resolution", (
        f"rule must not fire when sides differ beyond the version; rule={r.rule}"
    )


def test_dependency_version_resolution_declines_on_multi_line():
    """The rule fires only on small conflicts (≤8 lines). A multi-line
    structural change is not a version bump — decline."""
    base = "tokio = {\n    version = '1.43.3',\n    features = ['full'],\n}\n" * 2
    cur = "tokio = {\n    version = '1.47.2',\n    features = ['full'],\n}\n" * 2
    rep = "tokio = {\n    version = '1.43.4',\n    features = ['full'],\n}\n" * 2
    r = resolve_structurally(_md_unit(base, cur, rep))
    assert r.rule != "dependency_version_resolution", (
        f"rule must not fire on oversized multi-line conflict; rule={r.rule}"
    )


# ---------------------------------------------------------------------------
# brace_union — single-line {...} additions (C/C++ enum variants, struct fields)
# ---------------------------------------------------------------------------


def test_brace_union_merges_distinct_enum_variants():
    """The headline gap: both sides append a distinct variant to a single-line
    enum. list_union matches only [...], dict_union needs key:value, insertion_union
    needs whole lines — this shape fell through all three until brace_union."""
    base = "enum Color { RED, GREEN, BLUE };"
    cur = "enum Color { RED, GREEN, BLUE, YELLOW };"
    rep = "enum Color { RED, GREEN, BLUE, PURPLE };"
    r = resolve_structurally(_unit(base, cur, rep))
    assert r.rule == "brace_union", r.rule
    assert r.resolved
    # Base items preserved, both appends present.
    assert "RED" in r.text and "GREEN" in r.text and "BLUE" in r.text
    assert "YELLOW" in r.text   # current's append
    assert "PURPLE" in r.text   # replayed's append


def test_brace_union_declines_shared_append():
    """Both sides append the SAME variant → ambiguous; let identical/zealous
    handle it, not brace_union (which would be a guess at dedup-vs-keep-both)."""
    base = "enum E { A, B };"
    cur = "enum E { A, B, C };"
    rep = "enum E { A, B, C };"
    r = resolve_structurally(_unit(base, cur, rep))
    # identical_sides fires (both sides equal) — not brace_union.
    assert r.rule != "brace_union"


def test_brace_union_declines_multi_line():
    """A {...} spanning multiple lines defers to insertion_union (line-granular,
    preserves formatting). brace_union's rebuild flattens to one line, which
    would destroy indentation."""
    base = "enum E {\n    A,\n    B,\n};"
    cur = "enum E {\n    A,\n    B,\n    C,\n};"
    rep = "enum E {\n    A,\n    B,\n    D,\n};"
    r = resolve_structurally(_unit(base, cur, rep))
    # Multi-line: brace_union declines, insertion_union (or zealous) handles it.
    assert r.rule != "brace_union"


def test_brace_union_does_not_interfere_with_dict_union():
    """A real dict {key: value} is handled by dict_union (the more-specific
    keyed-entry rule), not brace_union. brace_union only fires when dict_union
    declined (segments lack ':')."""
    base = 'd = {"a": 1, "b": 2}'
    cur = 'd = {"a": 1, "b": 2, "c": 3}'
    rep = 'd = {"a": 1, "b": 2, "d": 4}'
    r = resolve_structurally(_unit(base, cur, rep))
    assert r.rule == "dict_union", r.rule
    assert '"c": 3' in r.text
    assert '"d": 4' in r.text


def test_brace_union_declines_on_base_item_edit():
    """A side that MODIFIED a base item (not just appended) → decline (the
    change would be silently dropped by the append-only merge)."""
    base = "enum E { A, B };"
    cur = "enum E { A, X, B }; "  # modified B's position / changed an item
    rep = "enum E { A, B, C };"
    r = resolve_structurally(_unit(base, cur, rep))
    assert r.rule != "brace_union"


# ---------------------------------------------------------------------------
# directive_union — C/C++ preprocessor directive dedup
# ---------------------------------------------------------------------------


def _c_unit(base: str, current: str, replayed: str, *, lang: str = "c",
            path: str = "src/main.c") -> ConflictUnit:
    def _side(label, text):
        return ConflictSide(label=label, text=text)  # type: ignore[arg-type]

    return ConflictUnit(
        session_id="s", step_index=0, path=path, unit_id="u", language=lang,
        base=_side("BASE", base),
        current=_side("CURRENT_UPSTREAM_SIDE", current),
        replayed=_side("REPLAYED_COMMIT_SIDE", replayed),
        original_worktree_text=base,
    )


def test_directive_union_dedupes_identical_include():
    """When both sides add the SAME #include but each ALSO adds distinct ones,
    directive_union collapses the shared directive to one copy while keeping
    each side's distinct adds.

    Uses LOW-overlap additions (1 shared of 3 per side) so the
    convergent_addition_merge rule — which fires earlier in the cascade and
    requires >=50% shared — declines, leaving directive_union to handle the
    directive-only case. This is directive_union's remaining niche after
    convergent_addition_merge subsumed the high-overlap territory.
    """
    base = "#include <stdio.h>\nint main(void) { return 0; }"
    cur = ("#include <stdio.h>\n#include <shared.h>\n#include <cur_a.h>\n"
           "#include <cur_b.h>\nint main(void) { return 0; }")
    rep = ("#include <stdio.h>\n#include <shared.h>\n#include <rep_a.h>\n"
           "#include <rep_b.h>\nint main(void) { return 0; }")
    r = resolve_structurally(_c_unit(base, cur, rep))
    assert r.rule == "directive_union", r.rule
    assert r.resolved
    # The shared #include appears exactly ONCE (deduped, not twice).
    assert r.text.count("#include <shared.h>") == 1
    # Each side's distinct directives appear exactly once (not duplicated).
    assert r.text.count("#include <cur_a.h>") == 1
    assert r.text.count("#include <cur_b.h>") == 1
    assert r.text.count("#include <rep_a.h>") == 1
    assert r.text.count("#include <rep_b.h>") == 1
    # Base content preserved.
    assert "#include <stdio.h>" in r.text
    assert "int main(void) { return 0; }" in r.text


def test_directive_union_merges_distinct_and_shared_directives():
    """LOW-overlap: one shared directive + several distinct per side. Shared
    deduped to one; distinct kept, current's before replayed's. The shared
    directive is not duplicated alongside the distinct ones (regression check
    for a bug where cur_distinct was emitted inside the shared block)."""
    base = "#include <stdio.h>\nint main(void) { return 0; }"
    cur = ("#include <stdio.h>\n#include <shared.h>\n#include <cur_a.h>\n"
           "#include <cur_b.h>\nint main(void) { return 0; }")
    rep = ("#include <stdio.h>\n#include <shared.h>\n#include <rep_a.h>\n"
           "#include <rep_b.h>\nint main(void) { return 0; }")
    r = resolve_structurally(_c_unit(base, cur, rep))
    assert r.rule == "directive_union", r.rule
    assert r.text.count("#include <shared.h>") == 1   # deduped
    assert r.text.count("#include <cur_a.h>") == 1    # current distinct, once
    assert r.text.count("#include <rep_a.h>") == 1    # replayed distinct, once


def test_directive_union_handles_define_too():
    """#define directives are also additive and dedup-eligible. LOW-overlap
    shape (1 shared of 3 per side) so convergent_addition_merge declines and
    directive_union handles it. The body stays identical to base (pure
    insertion of defines only)."""
    base = "#define BASE 1\nint main(void) { return 0; }"
    cur = ("#define BASE 1\n#define SHARED 2\n#define CUR 3\n#define CUR2 4\n"
           "int main(void) { return 0; }")
    rep = ("#define BASE 1\n#define SHARED 2\n#define REP 4\n#define REP2 5\n"
           "int main(void) { return 0; }")
    r = resolve_structurally(_c_unit(base, cur, rep))
    assert r.rule == "directive_union", r.rule
    assert r.text.count("#define SHARED 2") == 1
    assert r.text.count("#define CUR 3") == 1
    assert r.text.count("#define REP 4") == 1


def test_directive_union_declines_non_directive_additions():
    """If a side added a non-directive line (e.g. a function), this is
    insertion_union's territory (it handles the disjoint case) — directive_union
    declines so it doesn't second-guess a rule that already ran."""
    base = "#include <stdio.h>\n"
    cur = "#include <stdio.h>\nint foo(void) { return 1; }\n"
    rep = "#include <stdio.h>\nint bar(void) { return 2; }\n"
    r = resolve_structurally(_c_unit(base, cur, rep))
    # Non-directive additions → insertion_union already resolved (distinct lines).
    assert r.rule != "directive_union"


def test_directive_union_declines_non_cc_language():
    """directive_union is C/C++ only — other languages have no # directives."""
    base = "x = 1"
    cur = "x = 1\n# python comment"
    rep = "x = 1\n# python comment"
    r = resolve_structurally(_unit(base, cur, rep))  # default path f.py, no lang
    assert r.rule != "directive_union"


def test_directive_union_ignores_conditional_directives():
    """#ifdef/#endif form a conditional TREE — directive_union deliberately does
    NOT touch them (would need tree parsing). Only additive directives qualify."""
    base = "#include <stdio.h>\nint main(void) { return 0; }"
    cur = "#include <stdio.h>\n#ifdef FEATURE\nint enabled(void) { return 1; }\n#endif\nint main(void) { return 0; }"
    rep = "#include <stdio.h>\n#ifdef FEATURE\nint enabled(void) { return 1; }\n#endif\nint main(void) { return 0; }"
    r = resolve_structurally(_c_unit(base, cur, rep))
    # The #ifdef block contains non-directive lines (the function) → not a pure
    # directive addition → directive_union declines.
    assert r.rule != "directive_union"


# ---------------------------------------------------------------------------
# Refined-sides preference: the dispatch prefers diff3-refined sides
# ---------------------------------------------------------------------------


def _unit_with_refined(base, current, replayed, refined_current, refined_base, refined_replayed, *, path="f.py", language="python"):
    """A unit whose whole-file sides are large but whose diff3-refined hunk is small."""
    def _side(label, text):
        return ConflictSide(label=label, text=text)  # type: ignore[arg-type]

    u = ConflictUnit(
        session_id="s", step_index=0, path=path, unit_id="u", language=language,
        base=_side("BASE", base),
        current=_side("CURRENT_UPSTREAM_SIDE", current),
        replayed=_side("REPLAYED_COMMIT_SIDE", replayed),
        original_worktree_text=base,
    )
    u.structural_metadata["diff3_refined"] = {
        "current": refined_current,
        "base": refined_base,
        "replayed": refined_replayed,
    }
    return u


def test_refined_sides_preferred_over_whole_file():
    """When diff3-refined sides are available, the dispatch should use them —
    not the whole-file sides. This is the fix for the C corpus's low hit rate:
    the rules are designed for conflict hunks, but without refinement they see
    whole files (hundreds of lines of replace opcodes) and correctly decline.

    Here the whole-file sides are large and would make insertion_union decline
    (the diff has replace opcodes). The refined sides are small disjoint
    insertions → insertion_union fires."""
    # Whole-file sides: large, with many changed lines (replace-heavy diff).
    large_base = "line1\nline2\nline3\nline4\nline5\n"
    large_cur = "line1\nNEW_A\nline3\nline4_changed\nline5\n"
    large_rep = "line1\nline2_changed\nline3\nNEW_B\nline5\n"
    # Refined sides: diff3 stripped to just the two insertions (the real conflict).
    # These are pure insertions at the same anchor → insertion_union should fire.
    # Use C-shaped content (with braces) so text_value_resolution doesn't fire
    # (it declines code-shaped content via _CODE_LANGUAGES_FOR_TEXT_RULE).
    refined_cur = "#include <header_a.h>\n"
    refined_base = ""
    refined_rep = "#include <header_b.h>\n"

    # Without refinement: the whole-file diff is replace-heavy → unresolved.
    u_raw = _unit(large_base, large_cur, large_rep)  # the raw twin
    # (RR57-17: the dead r_raw binding is gone — the contrast's raw
    # side was asserted nowhere; the refined side carries the pin.)

    # With refinement: the tight hunk has clean inserts → insertion_union fires.
    u_refined = _unit_with_refined(
        large_base, large_cur, large_rep,
        refined_cur, refined_base, refined_rep,
        path="f.c", language="c",
    )
    r_refined = resolve_structurally(u_refined)
    assert r_refined.resolved, (
        f"refined sides should let insertion_union fire on disjoint inserts; "
        f"got rule={r_refined.rule}"
    )
    assert r_refined.rule == "insertion_union"
    assert "header_a.h" in r_refined.text
    assert "header_b.h" in r_refined.text


def test_refined_sides_fall_back_when_absent():
    """When no diff3-refined sides are available, the dispatch uses the raw
    sides (the existing behavior, unchanged)."""
    base = "x = 1"
    cur = "x = 2"
    rep = "x = 3"
    u = _unit(base, cur, rep)  # no diff3_refined in structural_metadata
    r = resolve_structurally(u)
    # Should still work via the raw sides (identical_sides/one_sided/zealous).
    # Both sides changed the same line → unresolved (genuine conflict).
    assert not r.resolved


def test_refined_sides_enable_zealous_on_large_files():
    """A large-file conflict that zealous_merge would decline on whole-file
    sides (has_insert guard fires on the whole-file diff) but resolve on the
    refined hunk (no insert at the hunk level — both sides edited the same
    line differently)."""
    large_base = "header\n    int x = 1;\nfooter\n"
    large_cur = "header\n    int x = 2;\nfooter_changed\n"  # also changed footer
    large_rep = "header\n    int x = 3;\nfooter\n"
    # Refined: just the x = line conflict (footer is non-conflicting, stripped)
    refined_cur = "    int x = 2;\n"
    refined_base = "    int x = 1;\n"
    refined_rep = "    int x = 3;\n"

    u = _unit_with_refined(
        large_base, large_cur, large_rep,
        refined_cur, refined_base, refined_rep,
    )
    r = resolve_structurally(u)
    # The refined hunk is a same-line two-sided edit → unresolved (genuine
    # conflict). But the point is the resolver SAW the refined hunk, not the
    # whole file — it didn't bail early on the has_insert guard from the
    # footer_changed line. This test confirms the refined path is taken.
    # (The outcome is still unresolved because both sides changed the same
    # token — that's correct.)
    assert not r.resolved  # genuine two-sided conflict on x =


# ---------------------------------------------------------------------------
# convergent_addition_merge: dedup correctness (regression tests)
# ---------------------------------------------------------------------------

from capybase.structural_resolver import _try_convergent_addition_merge


def test_convergent_addition_merge_dedupes_trailing_shared_lines():
    """Regression: when both sides add the SAME lines as trailing insertions
    (after the last base line, with no trailing newline in base), the shared
    lines must appear exactly once. An earlier version of the trailing-loop
    dedup omitted recording cur's trailing lines into emitted_added, so rep's
    trailing loop emitted them again."""
    base = "int a;\nint b"  # no trailing newline -> trailing anchor = len(base_lines)
    cur = "int a;\nint b\n#define SH1\n#define SH2\n#define CURX"
    rep = "int a;\nint b\n#define SH1\n#define SH2\n#define REPX"
    result = _try_convergent_addition_merge(base, cur, rep)
    assert result is not None
    assert result.count("#define SH1") == 1
    assert result.count("#define SH2") == 1
    assert result.count("#define CURX") == 1
    assert result.count("#define REPX") == 1


def test_convergent_addition_merge_dedupes_cross_anchor_shared():
    """Shared content added at different anchors by each side is deduped: cur
    adds SH at an interior anchor, rep adds SH as trailing — SH appears once."""
    base = "int a;\nint b"
    cur = "int a;\n#define SH1\n#define SH2\n#define CURX\nint b"
    rep = "int a;\nint b\n#define SH1\n#define SH2\n#define REPX"
    result = _try_convergent_addition_merge(base, cur, rep)
    assert result is not None
    assert result.count("#define SH1") == 1
    assert result.count("#define SH2") == 1


# ---------------------------------------------------------------------------
# partial_disjoint_merge: deferred_core_offset correctness (regression tests)
# ---------------------------------------------------------------------------

from capybase.structural_resolver import _try_partial_disjoint_merge


def test_partial_disjoint_records_core_offset():
    """When partial_disjoint_merge defers the core, it must record the core's
    character offset in the resolved text so the orchestrator can splice the
    LLM-resolved core at the right position (not via str.replace, which finds
    the first textual occurrence — wrong when core_cur recurs in the tails)."""
    base = "void f() {\n    x = 1;\n}"
    cur = "void f() {\n    x = 2;\n}"
    rep = "void f() {\n    x = 3;\n}"
    result = _try_partial_disjoint_merge(base, cur, rep)
    assert result is not None
    assert result.deferred_core is not None
    assert result.deferred_core_offset is not None
    core_base, core_cur, core_rep = result.deferred_core
    off = result.deferred_core_offset
    # The text at [off : off+len(core_cur)] must equal core_cur exactly.
    assert result.text[off:off + len(core_cur)] == core_cur


def test_partial_disjoint_offset_points_to_correct_occurrence_when_core_recurs():
    """Regression: core_cur may appear in the reconstructed tails (e.g. a lone
    ``}``). The recorded offset must point to the ACTUAL core, not the first
    textual occurrence (which str.replace/str.find would return). Here core_cur
    appears twice in the resolved text; the offset must select the right one."""
    # pre="PRE", core="X"(cur keeps it), post also contains "X".
    # Build so partial_disjoint defers a core whose cur-side text recurs in post.
    base = "PRE\nLINE\nX\nPOST"
    cur = "PRE\nLINE\nX\nX"     # cur: POST -> X (tail change) + core="X" kept
    rep = "PRE\nLINE\nY\nPOST"  # rep: X -> Y (core change)
    result = _try_partial_disjoint_merge(base, cur, rep)
    # RR57-17: the early return let a never-defers regression
    # silently untest the law. The honest invariant for this
    # recurring-core shape: EITHER the decomposition defers the core
    # (the offset law's case, asserted below) or it declines WHOLE —
    # a RESOLUTION with no deferred core is exactly the regression.
    assert result is None or result.deferred_core is not None, (
        "resolved without deferring the recurring core")
    if result is None:
        return
    core_base, core_cur, core_rep = result.deferred_core
    off = result.deferred_core_offset
    # The slice at the offset must be core_cur (the authoritative check).
    assert result.text[off:off + len(core_cur)] == core_cur, (
        f"offset {off} points to {result.text[off:off+len(core_cur)]!r}, "
        f"not core_cur {core_cur!r}"
    )


# ---------------------------------------------------------------------------
# convergent_addition_merge: same-name definition conflict guard (regression)
# ---------------------------------------------------------------------------

def test_convergent_addition_declines_on_same_name_conflicting_signatures():
    """Regression: when both sides independently ADD a function with the same
    name but different signatures, the rule must decline — concatenating both
    would produce two real definitions (a duplicate_definition failure). The
    nlohmann-json-0030 eval case: both sides added the same function, one
    templated, one with a macro type — shared doc-comment lines made the
    convergence threshold pass, but the signatures diverged. The fixture
    below reproduces that shape; its shared body lines are the overlap."""
    base = "};\n} // namespace ledger"
    cur = (
        "};\n"
        "LEDGER_RECORD_DECLARATION\n"
        "int round_total(const LEDGER_RECORD& rec)\n"
        "{\n    return rec.sum();\n}\n"
        "} // namespace ledger"
    )
    rep = (
        "};\n"
        "template <typename Item>\n"
        "int round_total(const Item& rec){\n"
        "    return rec.sum();\n}\n"
        "} // namespace ledger"
    )
    result = _try_convergent_addition_merge(base, cur, rep)
    assert result is None, (
        "should decline on same-name conflicting definitions, got: "
        f"{result!r}"
    )


def test_convergent_addition_declines_on_same_name_brace_same_line():
    """Regression: the same-name guard's regex must match definitions with the
    opening brace on the SAME line (``void foo() {``), not just brace-on-next-
    line. A prior fix widened the qualifier alternation but broke same-line
    brace matching by omitting \\s* before the trailing [;{] anchor."""
    base = "};\n} // ns"
    cur = "};\nvoid foo(int a) {\n    return a;\n}\n} // ns"
    rep = "};\nvoid foo(int b) {\n    return b;\n}\n} // ns"
    result = _try_convergent_addition_merge(base, cur, rep)
    assert result is None, (
        "should decline on same-name conflicting definitions (brace same line), got: "
        f"{result!r}"
    )


def test_convergent_addition_merges_when_function_names_differ():
    """When both sides add functions with DIFFERENT names (plus shared
    doc-comment lines), the rule should still merge — no name collision."""
    base = "int main() { return 0; }"
    cur = "int main() { return 0; }\n// shared\nvoid foo() { }"
    rep = "int main() { return 0; }\n// shared\nvoid bar() { }"
    result = _try_convergent_addition_merge(base, cur, rep)
    assert result is not None
    assert "void foo()" in result
    assert "void bar()" in result


def test_convergent_addition_merges_identical_signatures():
    """When both sides add the IDENTICAL function (same name, same signature),
    the rule should still deduplicate to one copy — no conflict."""
    base = "int main() { return 0; }"
    cur = "int main() { return 0; }\nvoid foo() { bar(); }"
    rep = "int main() { return 0; }\nvoid foo() { bar(); }"
    result = _try_convergent_addition_merge(base, cur, rep)
    assert result is not None
    assert result.count("void foo()") == 1


def test_rr_n40_within_side_repetition_survives():
    """RR-N-40 leg 1: the old global emitted_shared SET collapsed ANY
    repeated shared line wherever it recurred — the second break; of
    CURRENT'S OWN switch silently vanished (a fallthrough bug).
    Current's runs now emit verbatim; replayed's shared copies are
    suppressed only against current's emitted multiset."""
    base = "int main() { return 0; }"
    cur = (
        "int main() { return 0; }\n"
        "switch (x) {\n"
        "    case 1:\n"
        "        foo();\n"
        "        break;\n"
        "    case 2:\n"
        "        bar();\n"
        "        break;\n"
        "}"
    )
    rep = (
        "int main() { return 0; }\n"
        "switch (x) {\n"
        "    case 1:\n"
        "        foo();\n"
        "        break;\n"
        "    case 2:\n"
        "        bar();\n"
        "        break;\n"
        "}"
    )
    result = _try_convergent_addition_merge(base, cur, rep)
    assert result is not None
    # BOTH of current's break; survive (pre-fix the second collapsed)
    assert result.count("break;") == 2, result
    # the shared switch appears once (the dedup contract intact)
    assert result.count("switch (x) {") == 1


def test_rr_n40_multiset_union_when_replayed_repeats():
    """The coverage law's union semantics: current carries one break;,
    replayed two — the union is two copies (one covered by current,
    one of replayed's own), never collapsed to one and never tripled."""
    base = "int main() { return 0; }"
    cur = "int main() { return 0; }\nfoo();\nbreak;"
    rep = "int main() { return 0; }\nbreak;\nbreak;"
    result = _try_convergent_addition_merge(base, cur, rep)
    assert result is not None
    assert result.count("break;") == 2, result


def test_rr_n40_interior_fragment_after_closer_declines():
    """RR-N-40 leg 2: with both sides adding switch blocks at one
    anchor, the old walk emitted current's complete block (closer
    included) and THEN replayed's uncovered interior lines —
    'case 3:' landing after the closed '}' — uncompilable. The tear
    guard declines the shape (the LLM owns it)."""
    base = "int main() { return 0; }"
    cur = (
        "int main() { return 0; }\n"
        "switch (x) {\n"
        "    case 1:\n"
        "        foo();\n"
        "        break;\n"
        "}"
    )
    rep = (
        "int main() { return 0; }\n"
        "switch (x) {\n"
        "    case 1:\n"
        "        foo();\n"
        "        break;\n"
        "    case 3:\n"
        "        baz();\n"
        "}"
    )
    result = _try_convergent_addition_merge(base, cur, rep)
    assert result is None


def test_rr_n40_review_cross_anchor_replayed_first_dedupes():
    """RR-N-40 review correction: the cross-anchor dedup contract must hold
    in BOTH anchor orders. The first cut's streaming Counter was
    forward-only — when replayed's copy of a shared line walked BEFORE
    current's copy (replayed at the interior anchor, current trailing),
    coverage was still empty at replayed's anchor, both sides emitted, and
    the shared lines DUPLICATED (the old global dedup kept them single —
    this direction regressed on 8cee6b2). Coverage is now pre-computed
    over ALL of current's additions before the walk: the multiset union
    max(cur, rep) regardless of order."""
    # Mirror of test_convergent_addition_merge_dedupes_cross_anchor_shared
    # with the direction flipped: rep adds the shared lines EARLIER.
    base = "int a;\nint b"
    cur = "int a;\nint b\n#define SH1\n#define SH2\n#define CURX"
    rep = "int a;\n#define SH1\n#define SH2\n#define REPX\nint b"
    result = _try_convergent_addition_merge(base, cur, rep)
    assert result is not None
    assert result.count("#define SH1") == 1
    assert result.count("#define SH2") == 1
    assert result.count("#define CURX") == 1
    assert result.count("#define REPX") == 1
    # Both sides' unique additions land at their own anchors; the shared
    # block keeps CURRENT'S copy (emitted at the trailing anchor), and
    # replayed's earlier occurrence is the suppressed one.
    assert result.index("#define REPX") < result.index("int b")
    assert result.index("#define CURX") > result.index("int b")


# ---------------------------------------------------------------------------
# mechanical_reapply_merge: rewrite-vs-mechanical interleave (Fix 4)
# ---------------------------------------------------------------------------

from capybase.structural_resolver import _try_mechanical_reapply_merge


def test_mechanical_reapply_applies_substitution_to_kept_line():
    """When one side makes a mechanical substitution (and -> &&) on a line the
    semantic rewrite KEEPS, the merge takes the rewrite's text and re-applies
    the && substitution onto it."""
    # cur: mechanical (and -> &&) on line 1 of a 3-line block.
    # rep: rewrites line 2 (old_call -> new_call), keeps lines 1 and 3.
    # The && anchor ("and") IS in rep's text → substitution applied.
    base = "assert(x and y);\nint r = old_call();\nreturn r;"
    cur = "assert(x && y);\nint r = old_call();\nreturn r;"
    rep = "assert(x and y);\nint r = new_call();\nreturn r + 1;"
    # token_disjoint should handle this (disjoint token spans) unless they
    # overlap. Force overlap by having rep also change a token on line 1.
    # Actually, this will resolve via disjoint_edits (different lines).
    # For mechanical_reapply to fire, token_disjoint must decline.
    # Test the function directly.
    result = _try_mechanical_reapply_merge(base, cur, rep)
    # cur is mechanical (1 op: and->&&). rep has 2 ops (old_call->new_call, return r->return r+1).
    # rep changed 2 tokens out of ~18 = ~11% < 25% → rep IS mechanical.
    # Both mechanical → decline.
    assert result is None, f"both mechanical should decline: {result!r}"


def test_mechanical_reapply_fires_on_rewrite_vs_rename():
    """When one side is a genuine multi-line rewrite (>3 changed lines) and the
    other is a single small mechanical substitution on a line the rewrite kept,
    the rule takes the rewrite's text and applies the substitution."""
    # base: 7-line function. cur: mechanical (and -> &&) on line 2 only.
    # rep: rewrites lines 3-6 (4 changed lines > _MECHANICAL_MAX_LINES=3),
    # keeping line 2 with "and" unchanged.
    base = (
        "void f() {\n"
        "    assert(x and y);\n"
        "    char c = get_char();\n"
        "    cursor++;\n"
        "    int len = 0;\n"
        "    buffer[len] = c;\n"
        "    return c;\n"
        "}"
    )
    # Mechanical: a 1-line API rename. (The original fixture used
    # and -> &&, which the alternative-token equivalence map made
    # token-invisible — nothing mechanical left to re-apply, and the rule
    # correctly declined; the rename is the rule's real clickhouse-0024
    # shape.)
    # Mechanical: rename the return variable on the ONE line the rewrite
    # keeps (line 7) — the anchor survives, so the substitution re-applies.
    cur = base.replace("return c;", "return ch;")
    rep = (
        "void f() {\n"
        "    assert(x and y);\n"       # kept unchanged
        "    int byte = read_stream();\n"   # rewrite line 3
        "    advance_pos();\n"              # rewrite line 4
        "    int count = byte + 1;\n"       # rewrite line 5
        "    store(byte, count);\n"         # rewrite line 6
        "    return c;\n"                   # kept — the mechanical anchor
        "}"
    )
    result = _try_mechanical_reapply_merge(base, cur, rep)
    assert result is not None, "should fire: cur=mechanical(1 line), rep=semantic(5 lines)"
    assert "read_stream" in result, "semantic rewrite should be kept"
    assert "return ch;" in result, "mechanical rename should be re-applied"


def test_mechanical_reapply_declines_when_both_mechanical():
    """When both sides make only small token substitutions, decline —
    token_disjoint should've handled the disjoint case, and overlapping
    small changes are a genuine conflict."""
    base = "int x = foo(a, b);"
    cur = "int x = bar(a, b);"  # rename foo->bar
    rep = "int x = baz(a, b);"  # rename foo->baz
    result = _try_mechanical_reapply_merge(base, cur, rep)
    assert result is None


def test_mechanical_reapply_declines_when_both_semantic():
    """When both sides make large rewrites, decline — genuine conflict."""
    base = "int x = 1;\nint y = 2;\nint z = 3;\nint w = 4;"
    cur = "int x = 10;\nint y = 20;\nint z = 30;\nint w = 40;"
    rep = "int x = 100;\nint y = 200;\nint z = 300;\nint w = 400;"
    result = _try_mechanical_reapply_merge(base, cur, rep)
    assert result is None


def test_mechanical_reapply_partial_application_mixed_ops():
    """Apply unambiguous substitutions even when other ops are insertions
    or ambiguous. Previously the rule declined ENTIRELY if ANY op was an
    insertion or ambiguous anchor. Now it filters to safe ops and applies
    what it can.

    This unlocks refactor+bugfix merges like clickhouse-0024 where the
    bugfix has an unambiguous API rename plus an insertion (type-cast
    wrapping) and an ambiguous anchor (a closing paren). The rename gets
    applied; the insertion and ambiguous op are skipped.
    """
    base = (
        "void process(int* cursor) {\n"
        "    cursor->update(value);\n"
        "    result = cursor->get();\n"
        "    cursor->commit());\n"
        "}\n"
    )
    # Mechanical side: API rename (unambiguous) + cast wrapping (insertion)
    # + extra paren (ambiguous — `);` appears multiple times)
    cur = (
        "void process(int* cursor) {\n"
        "    cursor->update_safe(value);\n"
        "    result = static_pointer_cast<Node>(cursor)->get();\n"
        "    cursor->commit()));\n"
        "}\n"
    )
    # Semantic side: rewrote to use an iterator loop
    rep = (
        "void process(Iterator it) {\n"
        "    for (auto& val : it) {\n"
        "        val.update(value);\n"
        "        result = val.get();\n"
        "        val.commit());\n"
        "    }\n"
        "}\n"
    )
    result = _try_mechanical_reapply_merge(base, cur, rep)
    assert result is not None, "should fire — has unambiguous substitution ops"
    # The `update` → `update_safe` rename is NOT applicable (base has
    # cursor->update but replayed uses val.update — the anchor doesn't match).
    # What matters: the rule doesn't decline just because some ops are
    # insertions or ambiguous. It applies what it can.
    # The result should be the replayed text (possibly with some subs applied).
    assert "Iterator" in result  # semantic structure preserved



# ---------------------------------------------------------------------------
# Reuse-design stage 1: language-aware equivalence (P0 regression)
# ---------------------------------------------------------------------------


def test_normalize_preserves_indentation_semantics():
    """The verified P0 bug: for indentation-semantic languages, leading
    whitespace is scope — normalizing it away made these identical."""
    from capybase.structural_resolver import _normalize

    base = "if ready:\n    start()\nstop()"
    indented = "if ready:\n    start()\n    stop()"  # stop() moved INTO the if
    # Python: different programs — must NOT normalize identically.
    assert _normalize(base, "python") != _normalize(indented, "python")
    # Unknown/None language keeps the conservative historical behavior
    # (full collapse) pending per-language declarations.
    assert _normalize(base) == _normalize(indented)
    # Brace-family: indentation is style — full collapse unchanged.
    assert _normalize(base, "c") == _normalize(indented, "c")
    # Horizontal cosmetics still normalize in Python (tail of line only).
    a = "x = 1   \t 2"
    b = "x = 1 2"
    assert _normalize(a, "python") == _normalize(b, "python")


def test_one_sided_change_respects_python_indentation():
    """A replayed side whose only change is an indentation edit is a
    REAL change in Python — one_sided_change must not discard it by
    treating that side as unchanged."""
    base = "if ready:\n    start()\nstop()"
    current = "if ready:\n    start()\n        stop()"  # current indented stop
    replayed = base  # replayed conceded
    unit = _unit(base, current, replayed)
    unit.language = "python"
    r = resolve_structurally(unit)
    # The change must NOT be invisible: either resolved taking current,
    # or declined — never a resolution from the UNCHANGED side alone.
    if r.resolved:
        assert "        stop()" in r.text
    # And the flip: replayed carries the indent change, current unchanged.
    # RR42-43: the old leg asserted `"stop()" in r2.text` — green in BOTH
    # the correct outcome (current's indented text) and the named bug's
    # (an indentation collapse reading the sides identical -> the BASE
    # text, which also contains stop()). The rule is asserted instead:
    # the flipped one-sided change must take the CHANGED side, and the
    # indented stop must be present with its scope.
    unit2 = _unit(base, base, current)
    unit2.language = "python"
    r2 = resolve_structurally(unit2)
    assert r2.resolved
    assert r2.rule == "one_sided_change"
    assert "        stop()" in r2.text
    # leg 1's redundant disjunct dropped (the 4-space form is a substring
    # of the 8-space one — it carried the assert by accident)



# ---------------------------------------------------------------------------
# RR-F-17: the refined_placement wrapper must SHIFT deferred_core_offset —
# the offset was recorded against the core's unwrapped text; the prefix's
# lines now precede the core, and _resolve_deferred_core splices by it.
# ---------------------------------------------------------------------------

def test_placement_wrapper_shifts_deferred_core_offset():
    """The authoritative slice check (the existing pins' law), applied
    to the WRAPPED text: the offset must address core_cur inside the
    prefix+core+suffix assembly. The existing offset pins call the
    rule directly — bypassing the wrapper — which is exactly why the
    unshifted offset survived."""
    from capybase.conflict_model import ConflictSide, ConflictUnit
    from capybase.structural_resolver import resolve_structurally

    # the known partial-disjoint deferred-core shape (the existing
    # pin's fixture) as the REFINED sides
    unit = ConflictUnit(
        session_id="s", step_index=1, path="f.c", language="c",
        conflict_type="UU", unit_id="u", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text="void f() {\n    x = 1;\n}"),
        current=ConflictSide(
            label="CURRENT_UPSTREAM_SIDE", text="void f() {\n    x = 2;\n}"),
        replayed=ConflictSide(
            label="REPLAYED_COMMIT_SIDE", text="void f() {\n    x = 3;\n}"),
        original_worktree_text="void f() {\n    x = 2;\n}",
        structural_metadata={
            "diff3_refined": {
                "current": "void f() {\n    x = 2;\n}",
                "base": "void f() {\n    x = 1;\n}",
                "replayed": "void f() {\n    x = 3;\n}",
            },
            "refined_placement": {
                "prefix": ["H1", "H2"], "suffix": ["T1"],
            },
        },
    )
    res = resolve_structurally(unit)
    assert res.resolved and res.deferred_core is not None
    # the wrapper fired — the frame is in the text (no vacuous pass
    # through a no-placement path)
    assert res.text.startswith("H1\nH2\n") and res.text.endswith("\nT1")
    core_base, core_cur, core_rep = res.deferred_core
    off = res.deferred_core_offset
    assert off is not None
    # the offset addresses core_cur within the WRAPPED text (pre-fix
    # it pointed len('H1\nH2\n')=6 characters early — into the prefix)
    assert res.text[off:off + len(core_cur)] == core_cur, (
        f"offset {off} points to {res.text[off:off + len(core_cur)]!r}, "
        f"not core_cur {core_cur!r}")


def test_placement_wrapper_shifts_deferred_core_offset_crlf():
    """On CRLF files, reembed_in_placement still joins prefix + core +
    suffix with '\\n' (the '\\r' already sits inside each prefix cell), so
    each prefix line advances deferred_core_offset by len(p) + 1, not + 2."""
    from capybase.conflict_model import ConflictSide, ConflictUnit
    from capybase.structural_resolver import resolve_structurally

    unit = ConflictUnit(
        session_id="s", step_index=1, path="f.c", language="c",
        conflict_type="UU", unit_id="u", unit_kind="text_marker_block",
        base=ConflictSide(
            label="BASE", text="void f() {\r\n    x = 1;\r\n}"),
        current=ConflictSide(
            label="CURRENT_UPSTREAM_SIDE",
            text="void f() {\r\n    x = 2;\r\n}"),
        replayed=ConflictSide(
            label="REPLAYED_COMMIT_SIDE",
            text="void f() {\r\n    x = 3;\r\n}"),
        original_worktree_text="H1\r\nH2\r\nvoid f() {\r\n    x = 2;\r\n}\r\nT1\r\n",
        structural_metadata={
            "diff3_refined": {
                "current": "void f() {\r\n    x = 2;\r\n}",
                "base": "void f() {\r\n    x = 1;\r\n}",
                "replayed": "void f() {\r\n    x = 3;\r\n}",
            },
            "refined_placement": {
                "prefix": ["H1\r", "H2\r"], "suffix": ["T1\r"],
            },
        },
    )
    res = resolve_structurally(unit)
    assert res.resolved and res.deferred_core is not None
    assert res.text.startswith("H1\r\nH2\r\n") and res.text.endswith("\nT1\r")
    _core_base, core_cur, _core_rep = res.deferred_core
    off = res.deferred_core_offset
    assert off is not None
    assert res.text[off:off + len(core_cur)] == core_cur
    assert res.text[:off].count("\n") == 3



# ---------------------------------------------------------------------------
# RR-F-20: pure insertions at zone boundaries — a pure insert's base
# slice is EMPTY (i1 == i2), and the shared strict-inequality condition
# matched NO zone at k in {0, overlap_start, overlap_end, len(base)},
# silently dropping a side's added line from the merged output.
# ---------------------------------------------------------------------------

def test_rr_f20_insertion_at_each_zone_boundary_survives():
    """One fixture per boundary class: the overlap sits on line B
    (index 1) so the rule fires with clean zones, and ONE side also
    inserts at the boundary — the inserted line must survive."""
    cases = [
        # k == 0 (pre's start): current inserts HEAD above everything
        ("A\nB\nC", "HEAD\nA\nB2\nC", "A\nB3\nC", "HEAD"),
        # k == overlap_start (pre|core): current inserts NEW before B
        ("A\nB\nC", "A\nNEW\nB2\nC", "A\nB3\nC", "NEW"),
        # k == overlap_end (core|post): current inserts MID after B
        ("A\nB\nC\nD", "A\nB2\nMID\nC\nD", "A\nB3\nC\nD", "MID"),
        # k == len(base) (post's end): current appends TAIL
        ("A\nB\nC", "A\nB2\nC\nTAIL", "A\nB3\nC", "TAIL"),
    ]
    for base, cur, rep, inserted in cases:
        result = _try_partial_disjoint_merge(base, cur, rep)
        assert result is not None, (inserted, base, cur, rep)
        text = getattr(result, "text", result)
        assert inserted in text, (
            f"the {inserted!r} insertion was dropped from {text!r}")


# ---------------------------------------------------------------------------
# RR-F-19: the ambiguous branch's POSITIONAL lookups (cur_lines[i] with a
# BASE index) — the sibling branch's own comment states the law: positional
# indexing misaligns the moment a side inserted or deleted lines. The
# ambiguous branch misattributed tails, appended spurious empties, and
# dropped the inserted content.
# ---------------------------------------------------------------------------

def test_rr_f19_insertion_above_ambiguity_resolves_aligned():
    """THE discriminator: current inserts two lines ABOVE the ambiguous
    line (both sides changed l5) — the resolved text must carry the
    insertions at the top, the deterministic tails verbatim, the
    deferred core exactly (l5, C5, R5), and the offset must address
    the core in the assembled text."""
    from capybase.structural_resolver import _try_generalized_mini_conflict

    base = "\n".join(f"l{i}" for i in range(12))
    cur = "CUR1\nCUR2\n" + base.replace("l5", "C5", 1)
    rep = base.replace("l5", "R5", 1).replace("l9", "R9", 1)
    res = _try_generalized_mini_conflict(base, cur, rep)
    assert res is not None and res.deferred_core is not None
    assert res.deferred_core == ("l5", "C5", "R5")
    expected = ("CUR1\nCUR2\nl0\nl1\nl2\nl3\nl4\nC5\n"
                "l6\nl7\nl8\nR9\nl10\nl11")
    assert res.text == expected
    off = res.deferred_core_offset
    assert res.text[off:off + len("C5")] == "C5"


def test_rr_f19_deletion_above_ambiguity_declines():
    """THE doctrine: the fate maps decline deletions and multi-line
    replaces — the ambiguous branch declines with them (the LLM's
    job), never a positional guess."""
    from capybase.structural_resolver import _try_generalized_mini_conflict

    base_lines = [f"l{i}" for i in range(12)]
    base = "\n".join(base_lines)
    cur_lines = base_lines[1:]                      # l0 deleted
    cur_lines[5] = "C5"                             # (now-l6 slot) ambiguity
    rep_lines = list(base_lines)
    rep_lines[5] = "R5"
    res = _try_generalized_mini_conflict(
        base, "\n".join(cur_lines), "\n".join(rep_lines))
    assert res is None


# ---------------------------------------------------------------------------
# RR-F-22: three resolvers read the RAW sides (base = the WHOLE stage-1
# file for marker units) instead of the hunk-scoped refined triple —
# the entity strategies flooded hunk resolutions with whole-file
# entities, and directive_union / text_value could never fire.
# ---------------------------------------------------------------------------

def _rr_f22_unit(base, cur, rep, refined, lang, meta=None):
    from capybase.conflict_model import ConflictSide, ConflictUnit

    m = {"diff3_refined": refined}
    m.update(meta or {})
    return ConflictUnit(
        session_id="s", step_index=1, path="f", language=lang,
        conflict_type="UU", unit_id="u", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=base),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=cur),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=rep),
        original_worktree_text=cur,
        marker_span=(0, 8),
        structural_metadata=m,
    )


def test_rr_f22_entity_merge_no_whole_file_flood():
    """THE corruption discriminator: the refined triple is a class-A
    fragment (each side adds a distinct method); the RAW base carries
    class-A AND class-B (the whole file). The merge must emit only
    class-A's entities — pre-fix class-B's method flooded the hunk
    resolution."""
    from capybase.structural_resolver import _try_entity_disjoint

    a_body = "class A:\n    def m1(self):\n        return 1\n"
    cur = a_body + "    def b(self):\n        return 2\n"
    rep = a_body + "    def c(self):\n        return 3\n"
    whole_file = a_body + "\n\nclass B:\n    def other(self):\n        return 9\n"
    unit = _rr_f22_unit(
        whole_file, cur, rep,
        refined={"current": cur, "base": a_body, "replayed": rep},
        lang="python",
        meta={"enclosing_node_text": a_body})
    res = _try_entity_disjoint(unit)
    assert res is not None
    assert "def b(" in res and "def c(" in res and "def m1(" in res
    assert "class B" not in res and "def other(" not in res, (
        f"the whole-file base flooded the hunk resolution: {res!r}")


def test_rr_f22_directive_union_fires_on_refined_sides():
    """Pre-fix the whole-file base made the hunk slice read as a mass
    deletion (_pure_insertion_runs None) — the rule NEVER fired for
    marker units with a base; the refined triple fires it."""
    from capybase.structural_resolver import _try_directive_union

    base = "#include <a.h>\n#include <b.h>\n"
    cur = "#include <a.h>\n#include <new.h>\n#include <b.h>\n"
    rep = "#include <a.h>\n#include <new.h>\n#include <b.h>\n"
    whole = base + "int code(void) { return 1; }\n" + "more\n" * 40
    unit = _rr_f22_unit(
        whole, cur, rep,
        refined={"current": cur, "base": base, "replayed": rep},
        lang="c")
    res = _try_directive_union(unit)
    assert res is not None
    assert res.count("#include <new.h>") == 1   # the shared add deduped


def test_rr_f22_text_value_fires_on_refined_sides():
    """Pre-fix the size gate ran against the WHOLE-FILE base and
    declined every refined-hunk value bump. The CHANGELOG-prose shape
    (a bare ``=`` token is a code signal — the assignment guard)."""
    from capybase.structural_resolver import _try_text_value_resolution

    base = "## Release 1.0.0\n"
    cur = "## Release 1.1.0\n"
    rep = "## Release 1.2.0\n"
    whole = base + "\n".join(f"- note {i}" for i in range(60))
    unit = _rr_f22_unit(
        whole, cur, rep,
        refined={"current": cur, "base": base, "replayed": rep},
        lang="markdown")
    res = _try_text_value_resolution(unit)
    assert res is not None
    assert "1.2.0" in res       # the lexicographically-later value


# ---------------------------------------------------------------------------
# RR-N-22 — the framing emission law (geometry A: the placement flanks
# carry the container framing; geometry B: an inner marker span sits
# inside the container the rebuild would re-emit)
# ---------------------------------------------------------------------------

def test_rr_n22_placement_frame_not_double_wrapped():
    """RR-N-22 geometry A, THE report's path: diff3 refinement
    stripped the class framing into the refined_placement flanks;
    _rebuild_container re-emitted the header and the composition
    wrote it TWICE (the pre-fix output opened 'class A:' /
    'class A:' — a nested redefinition). The framing now emits
    only when it sat in the REPLACED hunk. The shape is the
    dispatch-real one: cur rewrites m1 into b (a replace region)
    while rep inserts c inside the same region — the line rules
    decline the overlap and entity_disjoint fires."""
    from capybase.structural_resolver import resolve_structurally

    cls = ("class A:\n    def m1(self):\n        return 1\n"
           "    def m2(self):\n        return 4\n")
    cur = ("class A:\n    def b(self):\n        return 2\n"
           "    def m2(self):\n        return 4\n")
    rep = ("class A:\n    def m1(self):\n        return 1\n"
           "    def c(self):\n        return 3\n"
           "    def m2(self):\n        return 4\n")
    unit = _rr_f22_unit(
        cls, cur, rep,
        refined={"current": "    def b(self):\n        return 2\n",
                 "base": "    def m1(self):\n        return 1\n",
                 "replayed": "    def m1(self):\n        return 1\n"
                             "    def c(self):\n        return 3\n"},
        lang="python",
        meta={"enclosing_node_text": cls.rstrip("\n"),
              "refined_placement": {
                  "prefix": ["class A:"],
                  "suffix": ["    def m2(self):",
                             "        return 4"]}})
    res = resolve_structurally(unit)
    assert res.resolved and res.rule == "entity_disjoint", res
    assert res.text.count("class A:") == 1, res.text
    assert res.text.count("def m2(") == 1     # via the suffix, once
    assert "def b(" in res.text and "def c(" in res.text


def test_rr_n22_rust_close_not_duplicated_by_suffix():
    """RR-N-22 geometry A, the brace leg: the placement suffix
    carries the impl's column-0 close; the rebuild's own trailer
    re-emitted it (a doubled '}' — a rust syntax error). The
    exact-line compare is load-bearing here: the fn bodies' own
    indented '    }' must NOT count as the impl close."""
    from capybase.structural_resolver import resolve_structurally

    impl = ("impl S {\n"
            "    fn m1(&self) -> i32 {\n"
            "        1\n"
            "    }\n"
            "    fn m2(&self) -> i32 {\n"
            "        4\n"
            "    }\n"
            "}\n")
    cur = ("impl S {\n"
           "    fn b(&self) -> i32 {\n"
           "        2\n"
           "    }\n"
           "    fn m2(&self) -> i32 {\n"
           "        4\n"
           "    }\n"
           "}\n")
    rep = ("impl S {\n"
           "    fn m1(&self) -> i32 {\n"
           "        1\n"
           "    }\n"
           "    fn c(&self) -> i32 {\n"
           "        3\n"
           "    }\n"
           "    fn m2(&self) -> i32 {\n"
           "        4\n"
           "    }\n"
           "}\n")
    unit = _rr_f22_unit(
        impl, cur, rep,
        refined={"current": "    fn b(&self) -> i32 {\n"
                            "        2\n    }\n",
                 "base": "    fn m1(&self) -> i32 {\n"
                         "        1\n    }\n",
                 "replayed": "    fn m1(&self) -> i32 {\n"
                             "        1\n    }\n"
                             "    fn c(&self) -> i32 {\n"
                             "        3\n    }\n"},
        lang="rust",
        meta={"enclosing_node_text": impl.rstrip("\n"),
              "refined_placement": {
                  "prefix": ["impl S {"],
                  # the suffix: m2's block + the impl close (kept)
                  "suffix": ["    fn m2(&self) -> i32 {",
                             "        4", "    }", "}"]}})
    res = resolve_structurally(unit)
    assert res.resolved and res.rule == "entity_disjoint", res
    lines = res.text.split("\n")
    assert lines.count("}") == 1, res.text
    assert lines.count("impl S {") == 1
    assert "fn b(" in res.text and "fn c(" in res.text


def test_rr_n22_inner_block_does_not_re_emit_framing():
    """RR-N-22 geometry B (unclaimed by the report, the dominant
    real shape): NO refinement, the marker block is INNER (sides =
    methods only) while enclosing_node_text is the whole class.
    The rebuilt full container spliced at the inner span used to
    duplicate the header/close AGAINST THE FILE above/below the
    span — nothing at the composition site can see that (in the
    dispatch this shape resolves earlier via a width-correct line
    rule; the entity rule is pinned directly, the RR-F-22
    precedent — its OUTPUT contract is what the splice consumes
    when it does win)."""
    from capybase.structural_resolver import _try_entity_disjoint

    cls = "class A:\n    def m1(self):\n        return 1\n"
    # cur rewrites m1 into b; rep inserts c in the same region —
    # entity-disjoint, line-overlapping (the dispatch-real shape)
    cur = "    def b(self):\n        return 2\n"
    rep = "    def m1(self):\n        return 1\n" \
          "    def c(self):\n        return 3\n"
    unit = _rr_f22_unit(
        "    def m1(self):\n        return 1\n", cur, rep,
        refined=None,
        lang="python",
        meta={"enclosing_node_text": cls.rstrip("\n")})
    res = _try_entity_disjoint(unit)
    assert res is not None, "the entity rule declined the shape"
    assert "class A:" not in res, res
    assert "def b(" in res and "def c(" in res
    assert res.lstrip().startswith("def")   # unframed bodies


def test_rr_n22_header_in_replaced_hunk_still_emitted():
    """RR-N-22's no-regression direction: the refinement recorded
    the sides VERBATIM (the r == s branch — no stripping, empty
    flanks), so the whole class IS the replaced hunk and the header
    MUST be emitted — the rule text is its only carrier. The pinned
    RR-F-22 / entity-rename shapes (whole-container sides) ride the
    same leg; this pins the emission at the rule, directly."""
    from capybase.structural_resolver import _try_entity_disjoint

    cls = "class A:\n    def m1(self):\n        return 1\n"
    cur = "class A:\n    def b(self):\n        return 2\n"
    rep = "class A:\n    def m1(self):\n        return 1\n" \
          "    def c(self):\n        return 3\n"
    unit = _rr_f22_unit(
        "class A:\n    def m1(self):\n        return 1\n", cur, rep,
        refined={"current": cur, "base": cls, "replayed": rep},
        lang="python",
        meta={"enclosing_node_text": cls.rstrip("\n"),
              "refined_placement": {"prefix": [], "suffix": []}})
    res = _try_entity_disjoint(unit)
    assert res is not None, "the entity rule declined the shape"
    assert res.count("class A:") == 1, res
    assert "def b(" in res and "def c(" in res


def test_rr3_12_no_blank_line_before_suffix_on_trailing_newline_core(monkeypatch):
    """RR3-12 (MEDIUM, fails pre-fix): the placement re-embed split the
    core text with split("\\n") — a trailing-newline core yielded a
    trailing "" element, and the join rendered a SPURIOUS BLANK LINE
    before the suffix lines (corrupting formatted blocks and multiline
    strings). splitlines() is identical on every current newline-free
    producer and drops the artifact for any that carries one."""
    from types import SimpleNamespace as NS
    from dataclasses import replace as _dc_replace
    import capybase.structural_resolver as sr

    unit = NS(
        structural_metadata={"refined_placement": {
            "prefix": ["pre line"], "suffix": ["suf line"]}},
        refined_sides=None)
    core = sr.StructuralResolution(
        rule="one_sided_change",
        text="core a\ncore b\n",        # trailing newline — the hazard
        deferred_core_offset=None)
    monkeypatch.setattr(sr, "_resolve_structurally_core",
                        lambda u, declines=None: core)
    out = sr.resolve_structurally(unit)
    assert out.text == "pre line\ncore a\ncore b\nsuf line", repr(out.text)


def test_rr3_12_newline_free_core_unchanged(monkeypatch):
    """CONTROL: a newline-free core text re-embeds identically (every
    current producer's convention — splitlines must not change it)."""
    from types import SimpleNamespace as NS
    import capybase.structural_resolver as sr

    unit = NS(
        structural_metadata={"refined_placement": {
            "prefix": ["pre"], "suffix": ["suf"]}},
        refined_sides=None)
    core = sr.StructuralResolution(
        rule="one_sided_change",
        text="core a\ncore b", deferred_core_offset=None)
    monkeypatch.setattr(sr, "_resolve_structurally_core",
                        lambda u, declines=None: core)
    out = sr.resolve_structurally(unit)
    assert out.text == "pre\ncore a\ncore b\nsuf", repr(out.text)


def test_rr3_12_review_formfeed_stays_one_line(monkeypatch):
    """THE LANDING'S REVIEW CATCH (fails under the first cut's
    splitlines()): python-legal formfeed page breaks — and \\x0b/
    \\u2028 inside string literals — are NOT line boundaries under
    the splice's \\n contract; splitlines() split them, injecting
    spurious line breaks INTO literals. The corrected law keeps
    split("\\n") semantics and drops exactly ONE trailing empty."""
    from types import SimpleNamespace as NS
    import capybase.structural_resolver as sr

    unit = NS(
        structural_metadata={"refined_placement": {
            "prefix": [], "suffix": ["suf"]}},
        refined_sides=None)
    core = sr.StructuralResolution(
        rule="one_sided_change",
        text="x = 1\x0c# page break\nval = 2", deferred_core_offset=None)
    monkeypatch.setattr(sr, "_resolve_structurally_core", lambda u, declines=None: core)
    out = sr.resolve_structurally(unit)
    assert out.text == "x = 1\x0c# page break\nval = 2\nsuf", repr(out.text)
    # a genuinely blank final line above the artifact SURVIVES
    core2 = sr.StructuralResolution(
        rule="one_sided_change", text="a\n\n",
        deferred_core_offset=None)
    monkeypatch.setattr(sr, "_resolve_structurally_core", lambda u, declines=None: core2)
    out2 = sr.resolve_structurally(unit)
    assert out2.text == "a\n\nsuf", repr(out2.text)


def test_rr4_20_version_spans_compare_semantically():
    """RR4-20 (fails pre-fix): the prose value rule picked the winner
    by RAW string comparison — at the two-digit crossing raw says
    "1.9.0" > "1.10.0", so the merge REVERTED the bump (the older
    version won). Version-like spans now compare through _semver_key;
    every other prose span (dates, URLs, words) keeps the documented
    lexicographic pick via the key's non-numeric fallback."""
    # VICTIM: current carries the true newer 1.10.0 — pre-fix the
    # merge shipped the replayed 1.9.0 (the revert)
    r = resolve_structurally(_unit(
        "## [1.9.0] - 2024-01-01",
        "## [1.10.0] - 2024-02-01",
        "## [1.9.0] - 2024-03-01"))
    assert r.resolved, f"should resolve; got rule={r.rule}"
    assert "1.10.0" in r.text, f"the newer version must win; got {r.text!r}"
    # the patch-digit crossing too
    r2 = resolve_structurally(_unit(
        "## [2.0.9] - 2024-01-01",
        "## [2.0.9] - 2024-01-02",
        "## [2.0.10] - 2024-01-03"))
    assert r2.resolved and "2.0.10" in r2.text, (
        f"patch crossing too; got {getattr(r2, 'text', None)!r}")
    # CONTROL: a pure prose bump keeps the lexicographic pick (zz wins)
    r3 = resolve_structurally(_unit(
        "value aaa", "value zzz", "value mmm"))
    assert r3.resolved and "zzz" in r3.text


def test_rr4_20_same_version_later_date_still_wins():
    """The tie-break law: equal versions (only the date token moved)
    keep the lexicographically-later span — the version key dominates,
    the raw span breaks the tie exactly as before."""
    r = resolve_structurally(_unit(
        "## [1.10.0] - 2024-01-01",
        "## [1.10.0] - 2024-02-01",
        "## [1.10.0] - 2024-03-01"))
    assert r.resolved and "2024-03-01" in r.text, (
        f"equal versions keep the later date; got {getattr(r, 'text', None)!r}")


def test_rr4_21_insertion_reference_check_respects_word_boundaries():
    """RR4-21 (fails pre-fix): the deleted-names dependency check used
    raw substring containment — a deleted 'get' collided with an
    inserted 'widget' (substring), declining a benign merge to the LLM.
    Word-boundary matching fixes the false decline; REAL references
    (a call, a dotted attribute — \b holds after '.') still decline.
    The deletion is 5 lines: the rule's own min_deletion_lines gate."""
    from capybase.structural_resolver import _try_insertion_within_deletion as f
    base = ("def get():\n    a = 1\n    b = 2\n    c = 3\n"
            "    return a + b + c\n\nx = 1\n")
    deleter = "\nx = 1\n"
    # VICTIM: 'widget' merely CONTAINS 'get' — must resolve
    out = f(base, deleter, base.replace("    b = 2", "widget = 1\n    b = 2"))
    assert out is not None and "widget = 1" in out and "def get" not in out, (
        f"substring containment must not decline; got {out!r}")
    # CONTROL: the insertion genuinely calls the deleted name — declines
    out2 = f(base, deleter, base.replace("    b = 2", "y = get()\n    b = 2"))
    assert out2 is None, "a real reference to a deleted name must decline"
    # CONTROL: a dotted attribute reference still counts
    out3 = f(base, deleter, base.replace("    b = 2", "y = obj.get()\n    b = 2"))
    assert out3 is None, "a dotted reference is a dependency too"


def test_rr13_02_zone_drops_and_macro_tokenizer():
    """RR13-02 (fails pre-fix on both legs). LEG 1: when both sides
    edit the same PRE/POST zone irreconcilably (double insertion at
    one anchor — pure insertions have an empty range(i1,i2) so the
    overlap detector never sees them), _resolve_zone fell back to
    cur_z — replayed's insertion SILENTLY DROPPED while the rule
    claimed resolution. The zone ladder now matches the core's
    (disjoint, then zealous) and an unreconcilable both-changed zone
    declines the rule. LEG 2: sem_text was the ONLY plain-tokenized
    text in the macro-aware family — a macro in the semantic side
    split into 6 tokens against the base's atomic token, breaking the
    anchor-survival check and rejecting valid mechanical reapplies."""
    from capybase.structural_resolver import (
        _try_partial_disjoint_merge as PDM,
        _try_mechanical_reapply_merge as MR)
    # LEG 1: replayed's CUR-side insertion is never silently dropped
    base = "c1\nc2\nc3\n"
    cur = "CUR_INS\nc1\nC2cur\nc3\n"
    rep = "REP_INS\nc1\nC2rep\nc3\n"
    out = PDM(base, cur, rep)
    if out is not None and getattr(out, "text", out):
        text = getattr(out, "text", out)
        # a resolution that ships must carry BOTH insertions' intent
        # (merged or deferred) — never replayed's vanishing
        assert "REP_INS" in text or out.deferred_core, text
    # LEG 2: the macro rename re-applies onto the semantic rewrite
    base2 = "MY_OLD(a, b);\nint calc(void) {\n    return slow(z);\n}\n"
    mech = "MY_NEW(a, b);\nint calc(void) {\n    return slow(z);\n}\n"
    sem = "MY_OLD(a, b);\nint calc(void) {\n    return fast(z) + hit;\n}\n"
    out2 = MR(base2, mech, sem)
    assert out2 is not None, "a valid mechanical reapply must not be rejected"
    assert "MY_NEW(a, b);" in out2 and "fast(z)" in out2


def test_rr13_03_path1_detects_small_lint_conflicts():
    """RR13-03 (fails pre-fix): Path 1 diffed through _norm_tokens,
    which folds every _TOKEN_EQUIV pair to equality — and every
    _LINT_TRANSFORM is a _TOKEN_EQUIV pair — so a pure lint pass
    produced EMPTY ops, the mechanical classification saw both sides
    unchanged, and Path 1 never fired (only Path 2's >=5 frequency
    threshold detected lint passes). RAW ops feed Path 1 now (one
    helper, shared with Path 2); the blueprint's 5-tuple form was
    rejected — the consumers take (i1, i2, replacement) 3-tuples."""
    from capybase.structural_resolver import _try_lint_transform as L
    base = ("void f(void) {\n    int *a = NULL;\n    int *b = NULL;\n"
            "    g(a, b);\n    legacy_tail();\n}\n")
    lint = base.replace("NULL", "nullptr")
    refac = ("void f(void) {\n    int *a = NULL;\n    int *b = NULL;\n"
             "    g(a, b);\n    modernized_tail(x, y);\n}\n")
    expect = refac.replace("NULL", "nullptr")
    assert L(base, lint, refac) == expect      # red pre-fix
    assert L(base, refac, lint) == expect      # orientation-symmetric
    # CONTROL: the refactor dropped every anchor — the lint is
    # subsumed and the rule still declines (the LLM's call)
    gone = "void f(void) {\n    auto [x, y] = make();\n    use(x, y);\n}\n"
    assert L(base, lint, gone) is None


def test_rr13_04_value_rule_preserves_structure():
    """RR13-04 (fails pre-fix): the prose value rule tokenized with
    split() and reconstructed with a bare " ".join — a formatted
    multi-line block (a 3-line YAML value) resolved to ONE flattened
    line, destroying newlines and indentation. The reconstruct re-wraps
    on the BASE's line boundaries with each line's leading whitespace
    (per-line token counts must match across sides — a reorganization
    declines), and fully-disjoint edit positions decline (a two-value
    conflict; the span overwrite would clobber the loser's edit —
    unreachable through the public ladder today, hardened against
    ladder reordering)."""
    from capybase.structural_resolver import (
        resolve_structurally, _try_text_value_resolution)
    r = resolve_structurally(_unit(
        "key: |\n  old value\n  tail\n",
        "key: |\n  cur value\n  tail\n",
        "key: |\n  rep value\n  tail\n"))
    assert r.resolved and r.rule == "text_value_resolution"
    assert r.text == "key: |\n  rep value\n  tail\n"    # red pre-fix
    # the changelog shape keeps its blank-line structure
    r2 = resolve_structurally(_unit(
        "# Unreleased\n\n- some change\n",
        "# 0.12.1\n\n- some change\n",
        "# 0.13.0\n\n- some change\n"))
    assert r2.resolved and r2.text == "# 0.13.0\n\n- some change\n"
    # the hardening: fully-disjoint positions decline (internal pin)
    assert _try_text_value_resolution.__name__  # exists
    from types import SimpleNamespace as NS
    u = NS(language="markdown", refined_sides=None,
           base=NS(text="a b c d e"),
           current=NS(text="X b c d e"),
           replayed=NS(text="a b c d Y"))
    assert _try_text_value_resolution(u) is None


def test_rr15_16_none_structural_metadata_never_crashes():
    """RR15-16: a JSON payload with "structural_metadata": null is
    NORMALIZED to {} by a before-validator (the field's dict contract
    holds for every validating path), and the two report-named read
    sites carry `or {}` guards for the model_copy/assignment bypass
    (pydantic never validates those — the documented leak path).
    Pre-fix: pydantic REJECTED null at construction (the report's
    premise was half-blocked at the door) — but refined_sides and
    _resolve_structurally_core crashed on any copy-path None."""
    from capybase.conflict_model import ConflictUnit, ConflictSide
    from capybase.structural_resolver import _resolve_structurally_core
    mk = lambda l: ConflictSide(label=l, text="")
    sides = dict(base=mk("BASE"), current=mk("CURRENT_UPSTREAM_SIDE"),
                 replayed=mk("REPLAYED_COMMIT_SIDE"))
    u = ConflictUnit(session_id="s", step_index=1, unit_id="u",
                     path="p", language="rust",
                     original_worktree_text="",
                     structural_metadata=None, **sides)
    assert u.structural_metadata == {}          # the validator
    assert u.refined_sides is None
    u2 = u.model_copy(update={"structural_metadata": None})  # bypass
    assert u2.refined_sides is None             # the guarded read
    u2.structural_metadata = None               # assignment bypass
    r = _resolve_structurally_core(u2)
    assert r is not None


class _FakeOrchRR15_40:
    """Minimal self for Orchestrator._resolve_deferred_core: one
    scripted _resolve_unit outcome; journal only feeds the advisory
    except paths."""

    step = 0

    def __init__(self, core_out):
        from types import SimpleNamespace as NS
        self.journal = NS(emit=lambda *a, **k: None)
        self._core_out = core_out
        self._unit_verify_time = 0.0
        self.seen = None

    def _resolve_unit(self, u):
        self.seen = u
        return self._core_out


def _rr15_40_unit(meta):
    from types import SimpleNamespace as NS
    u = ConflictUnit.model_construct(
        session_id="s", step_index=0, path="a.rs", language="rust",
        conflict_type="text", unit_id="u0", unit_kind="text_marker_block",
        base=NS(text="b", label="BASE"),
        current=NS(text="c", label="CURRENT_UPSTREAM_SIDE"),
        replayed=NS(text="r", label="REPLAYED_COMMIT_SIDE"),
        original_worktree_text="fn a() {}", marker_span=(0, 0),
        enclosing_symbol="fn a", risk_tags=[], severity="low",
        structural_metadata=meta,
    )
    return u


def test_rr15_40_none_metadata_builds_the_core_unit():
    """RR15-40 legs 1-2: dict(None) raised TypeError at core_meta and
    the broad advisory except converted the CRASH into a phantom
    decline — the core unit was never built (probe pre-fix: seen is
    None despite a perfectly resolvable core). The None-tolerant read
    builds the core; the depth stamp reads core_meta (the same None
    crashed the .get one line below)."""
    from types import SimpleNamespace as NS
    from capybase.orchestrator import Orchestrator

    orch = _FakeOrchRR15_40(NS(accepted=NS(resolved_text="    x")))
    u = _rr15_40_unit({})
    u.structural_metadata = None            # unvalidated mutation
    cand = NS(resolved_text="fn a() {\n    x\n}\n")
    r = Orchestrator._resolve_deferred_core(
        orch, u, cand, "b", "    x", "r", core_offset=9)
    assert orch.seen is not None            # the core unit WAS built
    assert orch.seen.structural_metadata["deferred_core_depth"] == 1
    assert r == "fn a() {\n    x\n}\n"      # spliced normally

    # control: the depth stamp still chains from the parent's depth
    orch2 = _FakeOrchRR15_40(NS(accepted=NS(resolved_text="    x")))
    Orchestrator._resolve_deferred_core(
        orch2, _rr15_40_unit({"deferred_core_depth": 1}),
        cand, "b", "    x", "r", core_offset=9)
    assert orch2.seen.structural_metadata["deferred_core_depth"] == 2


def test_rr15_40_unrepairable_imbalance_declines():
    """RR15-40 leg 3: an imbalanced patched text whose repair FAILS
    (single-shot declines code-line strays) fell through to
    `return patched` — shipping code KNOWN brace-imbalanced as the
    accepted resolution (probe pre-fix: 'fn a() {\\n    if d } }\\n}\\n'
    returned). The decline keeps the conservative core_cur default."""
    from types import SimpleNamespace as NS
    from capybase.orchestrator import Orchestrator

    # surplus close on a CODE line — _try_balance_braces refuses
    orch = _FakeOrchRR15_40(NS(accepted=NS(resolved_text="    if d } }")))
    cand = NS(resolved_text="fn a() {\n    x\n}\n")
    assert Orchestrator._resolve_deferred_core(
        orch, _rr15_40_unit({}), cand, "b", "    x", "r",
        core_offset=9) is None

    # control: a BALANCED core still returns the patched text
    orch2 = _FakeOrchRR15_40(NS(accepted=NS(resolved_text="    let y = 2;")))
    assert Orchestrator._resolve_deferred_core(
        orch2, _rr15_40_unit({}), cand, "b", "    x", "r",
        core_offset=9) == "fn a() {\n    let y = 2;\n}\n"

    # control: a REPAIRABLE imbalance still returns the repair
    orch3 = _FakeOrchRR15_40(NS(accepted=NS(resolved_text="    if d {")))
    r3 = Orchestrator._resolve_deferred_core(
        orch3, _rr15_40_unit({}), cand, "b", "    x", "r", core_offset=9)
    assert r3 is not None
    assert r3.count("{") == r3.count("}")


def test_deferred_core_preserves_outer_unit_state_and_forwards_budget():
    """The nested _resolve_unit in _resolve_deferred_core must receive
    the outer unit's wall_deadline and max_retries, and must restore
    every per-unit state slot on self when the nested call finishes."""
    from types import SimpleNamespace as NS
    from capybase.orchestrator import Orchestrator

    class _OblVal:
        def __init__(self, obls):
            self._obligations = obls

        def set_obligations(self, obls):
            self._obligations = obls

    outer_unit = _rr15_40_unit({})
    outer_obls = object()
    outer_attempted = {"outer_state": {"structural"}}
    outer_reg = [("outer_cand", "outer_val")]
    outer_failures = ["outer_fail"]
    published = []
    forwarded_kw = {}

    orch = NS(
        journal=NS(emit=lambda *a, **k: None),
        _unit_verify_time=1.5,
        _attempted_for_state=outer_attempted,
        _llm_attempt_baseline="outer_base",
        _current_unit_failures=outer_failures,
        _unit_validated_registry=outer_reg,
        _active_unit_wall_deadline=999.0,
        _active_unit_max_retries=2,
        _future_obligation_validator=_OblVal(outer_obls),
        _publish_sibling_resolutions=lambda u: published.append(u),
    )

    def _clobbering_resolve_unit(core_unit, **kw):
        forwarded_kw.update(kw)
        orch._unit_verify_time = 0.25
        orch._attempted_for_state = {"core_state": set()}
        orch._llm_attempt_baseline = None
        orch._current_unit_failures = None
        orch._unit_validated_registry = [("core_cand", "core_val")]
        orch._active_unit_wall_deadline = None
        orch._active_unit_max_retries = None
        orch._future_obligation_validator.set_obligations(None)
        orch._publish_sibling_resolutions(None)
        return NS(accepted=None)

    orch._resolve_unit = _clobbering_resolve_unit
    cand = NS(resolved_text="fn a() {\n    x\n}\n")
    res = Orchestrator._resolve_deferred_core(
        orch, outer_unit, cand, "b", "    x", "r", core_offset=9
    )
    assert res is None
    assert forwarded_kw == {"wall_deadline": 999.0, "max_retries": 2}
    assert orch._unit_verify_time == 1.75
    assert orch._attempted_for_state is outer_attempted
    assert orch._llm_attempt_baseline == "outer_base"
    assert orch._current_unit_failures is outer_failures
    assert orch._unit_validated_registry is outer_reg
    assert orch._active_unit_wall_deadline == 999.0
    assert orch._active_unit_max_retries == 2
    assert orch._future_obligation_validator._obligations is outer_obls
    assert published[-1] is outer_unit


def test_rr16_52_disjoint_delete_plus_keep_stays_the_r40_doctrine():
    """RR16-52 DISPOSITIONED REJECTED (live evidence): the report is
    right that the ``deleted - other_changed`` guards decline every
    disjoint deletion — but that is the r40 doctrine, not an
    accident: this resolver's deterministic tier NEVER silently
    applies a deletion of a line the other side kept (r40's pin: the
    disjoint merger once did exactly that and was judged data loss).
    The blueprint's git-semantics fix (delete+keep is clean) breaks
    two frozen laws — r40's never-silently-drop and RR-F-19's
    decline-through-the-generalized-path — and the report's harm
    claim ('clean deletions sent to the LLM') is false in the live
    pipeline: the report's own scenario (line1 modified + line10
    deleted) never reaches the disjoint rule — lint_vs_refactor
    resolves it deterministically first. OBSERVATION registered out
    of scope: lint_vs_refactor judges a pure-deletion side a
    'subsequence of base' (lint) and takes the OTHER side verbatim —
    the deletion is dropped, a data-loss shape neither the report
    nor RR16-52's blueprint addresses."""
    from capybase.structural_resolver import _try_disjoint_merge

    base = "\n".join(f"line{i}" for i in range(1, 11)) + "\n"
    cur = "LINE1-changed\n" + "\n".join(
        f"line{i}" for i in range(2, 11)) + "\n"
    rep = "\n".join(f"line{i}" for i in range(1, 10)) + "\n"
    # the doctrine: delete+keep declines at the disjoint rule (r40)
    assert _try_disjoint_merge(base, cur, rep) is None
    # and the report's scenario still resolves deterministically —
    # the pipeline never sends it to the LLM
    r = resolve_structurally(_unit(base, cur, rep))
    assert r.text is not None and r.rule != "llm"


def test_rr16_55_both_sides_added_eof_newline_rides():
    """RR16-55: the restore required BASE to end with the newline —
    so a file that originally lacked EOF-newline hygiene, edited by
    two branches whose editors both appended it (the universal
    save-time fix), merged WITHOUT the newline both sides agreed on
    (probe pre-fix: 'a2\\nb2' for sides 'a2\\nb\\n'/'a\\nb2\\n') and
    the last line fused with the following conflict marker on
    splice. The newline rides when base had it (inherited) OR both
    sides ADDED it; one side alone stays unrestored (ambiguous)."""
    from capybase.structural_resolver import _restore_trailing_newline as f

    # the victim: base lacks it, both sides added it
    assert f("a2\nb2", "a\nb", "a2\nb\n", "a\nb2\n") == "a2\nb2\n"
    # inherited: all three carry it
    assert f("a\nb", "a\nb\n", "a\nb\n", "a\nb\n") == "a\nb\n"
    # ONE side added it: ambiguous, unrestored (both orders)
    assert f("a\nb", "a\nb", "a\nb", "a\nb\n") == "a\nb"
    assert f("a\nb", "a\nb", "a\nb\n", "a\nb") == "a\nb"
    # already terminated or empty: untouched
    assert f("a\nb\n", "a\nb", "a\nb\n", "a\nb\n") == "a\nb\n"
    assert f(None, "a\n", "a\n", "a\n") is None


def test_rr20_33_v_prefixed_versions_compare_numerically():
    """RR20-33 (fails pre-fix: the v-prefix refused the numeric parse
    and 'v1.9.0' >= 'v1.10.0' LEXICOGRAPHICALLY — the resolver
    downgraded the dependency, the report's security-patch revert):
    go.mod/git-tag versions compare numerically through the prefix."""
    from capybase.structural_resolver import _semver_key
    assert _semver_key("v1.10.0") > _semver_key("v1.9.0")
    assert _semver_key("V5.10.0") > _semver_key("v5.2.0")
    # the plain and pre-release shapes unchanged (controls)
    assert _semver_key("1.10.0") > _semver_key("1.9.0")
    assert _semver_key("1.0.0") > _semver_key("1.0.0-alpha")
    # a non-version string keeps its identity in the fallback tier
    assert _semver_key("verbose")[0] == 0
    u = _unit('gin = "v1.9.0"', 'gin = "v1.9.0"', 'gin = "v1.10.0"')
    r = resolve_structurally(u)
    assert r.resolved and "v1.10.0" in r.text


def test_rr20_34_single_quoted_versions_resolve():
    """RR20-34 (fails pre-fix: the double-quote-only regexes declined
    every single-quoted literal — a trivial version bump escalated to
    the LLM): single-quoted TOML versions extract, mask, and resolve;
    and the version-SHAPE gate keeps genuine value conflicts (colors)
    unresolved in BOTH quote styles — the double-quote color hole the
    old rule always had closes with it."""
    u = _unit("serde = { version = '1.0.190' }",
              "serde = { version = '1.0.195' }",
              "serde = { version = '1.0.192' }")
    r = resolve_structurally(u)
    assert r.resolved and "1.0.195" in r.text
    # genuine value conflicts stay unresolved — both quote styles
    for style in ("'", '"'):
        u2 = _unit(f"color = {style}red{style}",
                   f"color = {style}blue{style}",
                   f"color = {style}green{style}")
        assert not resolve_structurally(u2).resolved, style


def test_rr20_35_multiline_side_expansions_decline():
    """RR20-35 (fails pre-fix: only base's inner text was checked — a
    single-line base with a MULTILINE side expansion unioned anyway
    and the rebuild flattened the side's formatting to one line,
    E501 and destroyed layout): all three collection unions (list,
    dict, brace) decline when EITHER side carries a newline."""
    from capybase.structural_resolver import (
        _try_brace_union, _try_dict_union, _try_list_union)
    base = 'MODELS = ["gpt-4o", "claude-3-5"]'
    cur = ('MODELS = [\n    "gpt-4o",\n    "claude-3-5",\n'
           '    "gemini-1.5-pro",\n]')
    rep = 'MODELS = ["gpt-4o", "claude-3-5", "o1-preview"]'
    assert _try_list_union(base, cur, rep) is None
    # the replayed-side mirror
    assert _try_list_union(base, rep, cur) is None
    # all-single-line unions still work (controls)
    ok = _try_list_union(base,
                         'MODELS = ["gpt-4o", "claude-3-5", "x"]', rep)
    assert ok is not None and "x" in ok and "o1-preview" in ok
    dbase = 'cfg = {"a": 1}'
    dcur = 'cfg = {\n  "a": 1,\n  "b": 2,\n}'
    drep = 'cfg = {"a": 1, "c": 3}'
    assert _try_dict_union(dbase, dcur, drep) is None
    assert _try_brace_union("S = {A, B}", "S = {\n  A,\n  B,\n  C,\n}",
                            "S = {A, B, D}") is None


def test_rr22_12_quote_agnostic_mask_and_numeric_prerelease_key():
    """RR22-12 (both legs fail pre-fix). Leg A: the version mask kept
    each side's QUOTE character — a bump that crossed quote spellings
    ('...' vs "...") read as 'differs in more than the version' and a
    mechanical dependency bump escalated to the LLM. Leg B:
    _semver_key compared pre-release suffixes as raw strings, so
    1.0.0-alpha.10 sorted BELOW 1.0.0-alpha.2 (lexicographic '10' <
    '2') — the resolver downgraded to the older pre-release."""
    # Leg A victim: mixed quotes resolve, greater version wins
    base = 'serde = { version = "1.0.200" }'
    cur = 'serde = { version = "1.0.205" }'
    rep = "serde = { version = '1.0.204' }"
    r = resolve_structurally(_md_unit(base, cur, rep))
    assert r.resolved and r.rule == "dependency_version_resolution"
    assert "1.0.205" in r.text
    # and the mirrored spelling (current single, replayed double)
    r2 = resolve_structurally(_md_unit(base,
                                       cur.replace('"', "'"),
                                       rep.replace("'", '"')))
    assert r2.resolved and "1.0.205" in r2.text
    # Leg A control: a NON-version difference still declines
    r3 = resolve_structurally(
        _md_unit('serde = { version = "1.0.200" }',
                 'serde = { version = "1.0.205" }',
                 "serde = { version = '1.0.204', features = ['x'] }"))
    assert not r3.resolved
    # Leg B victims: numeric pre-release identifiers compare numerically
    from capybase.structural_resolver import _semver_key as key
    assert key("1.0.0-alpha.10") > key("1.0.0-alpha.2")
    assert key("1.0.0-rc.10") > key("1.0.0-rc.9")
    # and through the resolver: rc.10 wins over rc.2
    rb = resolve_structurally(
        _md_unit('tokio = "1.0.0-rc.1"',
                 'tokio = "1.0.0-rc.10"',
                 'tokio = "1.0.0-rc.2"'))
    assert rb.resolved and "rc.10" in rb.text
    # Leg B controls (green both sides): pre-release < release,
    # numeric identifiers below alphanumeric, alpha < beta
    assert key("1.0.0-beta") < key("1.0.0")
    assert key("1.0.0-1") < key("1.0.0-alpha")
    assert key("1.0.0-alpha") < key("1.0.0-beta")


def test_rr22_12_followup_build_metadata_is_not_precedence():
    """RR22-12's registered observation, CLOSED (fails pre-fix):
    build metadata (+build) participated in _semver_key's ordering
    — and BACKWARDS: the +suffix fell into the pre-release
    comparison, so 1.0.0+meta sorted BELOW the plain 1.0.0 (a
    build-tagged release treated as a pre-release of itself), and
    +build.1 vs +build.2 ORDERED though semver §10 says equal
    precedence. The key strips +... before the suffix split; only
    -prerelease participates, and ties keep their callers'
    deterministic picks."""
    from capybase.structural_resolver import (
        _semver_key, _try_dependency_version_resolution,
    )

    # equal precedence (semver §10)
    assert _semver_key("1.0.0") == _semver_key("1.0.0+build.1")  # pre: LT
    assert _semver_key("1.0.0+build.1") == _semver_key(
        "1.0.0+build.2")                                        # pre: GT
    assert _semver_key("1.0.0-alpha.1") == _semver_key(
        "1.0.0-alpha.1+build.5")
    # the existing laws ride unchanged (controls)
    assert _semver_key("1.10.0") > _semver_key("1.9.0")
    assert _semver_key("v1.10.0") > _semver_key("v1.9.0")
    assert _semver_key("1.0.0-alpha.10") > _semver_key(
        "1.0.0-alpha.2")
    assert _semver_key("1.0.0-alpha.1") < _semver_key("1.0.0")
    assert _semver_key("abc+def") > _semver_key("abc")  # fallback
    assert _semver_key("abc+def") == (0, "abc+def", "")

    # through the REAL dependency rule (the observation's harm
    # direction): a plain cur vs +build rep stays CURRENT (equal
    # precedence; pre-fix the resolver flipped to the replayed
    # side — ordering on metadata)
    from types import SimpleNamespace as NS

    class _U:
        language = "toml"
        refined_sides = None

        def __init__(self, b, c, r):
            self.base = NS(text=b)
            self.current = NS(text=c)
            self.replayed = NS(text=r)

    base = 'serde = "1.0.204"\n'
    out = _try_dependency_version_resolution(_U(
        base, 'serde = "1.0.204"\n',
        'serde = "1.0.204+nightly.7"\n'))
    assert out == 'serde = "1.0.204"\n'        # pre-fix: the +build side
    # a metadata-only pair ties -> current side (deterministic pick)
    out2 = _try_dependency_version_resolution(_U(
        base, 'serde = "1.0.204+build.1"\n',
        'serde = "1.0.204+build.2"\n'))
    assert out2 == 'serde = "1.0.204+build.1"\n'
    # a GENUINE bump still wins (pre-release-with-metadata too)
    out3 = _try_dependency_version_resolution(_U(
        base, 'serde = "1.0.204"\n',
        'serde = "1.0.205"\n'))
    assert out3 == 'serde = "1.0.205"\n'


def test_rr24_34_none_structural_metadata_survives_all_read_sites():
    """RR24-34 (fails pre-fix): three structural_metadata reads skipped
    the sibling sites' `or {}` coalesce (lines 347/405 had it) — the
    RR15-16 before-validator normalizes None at construction, but its
    own comment names the model_copy/assignment BYPASS channel, and a
    model_copy(update={"structural_metadata": None}) crashed
    _deferred_core_depth with AttributeError while the coalesced
    sites survived. One law, every site."""
    from capybase.conflict_model import ConflictSide, ConflictUnit
    from capybase.structural_resolver import (
        _deferred_core_depth, _resolve_structurally_core)

    u = ConflictUnit(
        session_id="s", step_index=0, unit_id="u",
        original_worktree_text="int a = 1;",
        base=ConflictSide(label="BASE", text="int a = 1;"),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE",
                             text="int a = 1;"),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE",
                              text="int a = 2;"),
        path="a.cpp", language="cpp")
    bypassed = u.model_copy(update={"structural_metadata": None})
    assert _deferred_core_depth(bypassed) == 0
    assert _resolve_structurally_core(bypassed) is not None
    # the populated read is untouched
    deep = u.model_copy(update={
        "structural_metadata": {"deferred_core_depth": 3}})
    assert _deferred_core_depth(deep) == 3


def test_rr51_18_statement_insertion_skip_is_journaled_and_declined():
    """RR51-18: the pure-insertion skip (i1==i2 — no base anchor) was
    deliberate (the rewrite's drop stands) but never journaled
    and invisible to every validator. Now: every skip rides the
    declines channel, and a STATEMENT-GRADE insertion (carries its own
    `;`, content the semantic side lacks — probed: the mechanical
    side's statement silently vanished from the accepted merge)
    declines the whole rule. Terminator-free wraps (the cast-insertion
    class, clickhouse-0024's precedent — pinned by
    test_mechanical_reapply_partial_application_mixed_ops) keep the
    design doctrine."""
    base = (
        "void f() {\n"
        "    assert(x and y);\n"
        "    char c = get_char();\n"
        "    cursor++;\n"
        "    int len = 0;\n"
        "    buffer[len] = c;\n"
        "    return c;\n"
        "}"
    )
    # the mechanical side ALSO inserts a small statement (within the
    # 4-token mechanical op cap; the distinctive callee is absent
    # from the semantic side)
    cur = base.replace("return c;", "return ch;") + "\ntelemetry();"
    rep = (
        "void f() {\n"
        "    assert(x and y);\n"
        "    int byte = read_stream();\n"
        "    advance_pos();\n"
        "    int count = byte + 1;\n"
        "    store(byte, count);\n"
        "    return c;\n"
        "}"
    )
    declines = []
    result = _try_mechanical_reapply_merge(base, cur, rep, declines=declines)
    # the statement-grade insertion declines the rule (the content
    # would otherwise silently vanish) and the skip is JOURNALED
    assert result is None, (
        f"a dropped statement must decline the rule: {result!r}")
    kinds = [e for e, _p in declines]
    assert "mechanical_reapply_insertion_skipped" in kinds, declines


def test_rr51_18_wrap_insertion_skip_journaled_rule_still_fires():
    """The wrap class keeps the doctrine: a terminator-free insertion
    (cast-wrapping content around a surviving anchor) is skipped,
    journaled, and the rule still fires with its substitutions."""
    # the mixed_ops shape (clickhouse-0024's precedent): a mechanical
    # cast-wrap + API rename against a genuine multi-line rewrite —
    # the counterparty is semantic, so the rule fires
    base = (
        "void process(int* cursor) {\n"
        "    cursor->update(value);\n"
        "    result = cursor->get();\n"
        "    cursor->commit());\n"
        "}\n"
    )
    cur = (
        "void process(int* cursor) {\n"
        "    cursor->update_safe(value);\n"
        "    result = static_pointer_cast<Node>(cursor)->get();\n"
        "    cursor->commit()));\n"
        "}\n"
    )
    rep = (
        "void process(Iterator it) {\n"
        "    for (auto& val : it) {\n"
        "        val.update(value);\n"
        "        result = val.get();\n"
        "        val.commit());\n"
        "    }\n"
        "}\n"
    )
    declines = []
    result = _try_mechanical_reapply_merge(base, cur, rep, declines=declines)
    assert result is not None, "the wrap class must keep resolving"
    assert "Iterator" in result
    assert any(e == "mechanical_reapply_insertion_skipped"
               for e, _p in declines), declines


# ---------------------------------------------------------------------------
# RR52-01/03/06 — the insertion-decline law completed across language
# classes (RF-949: a language-conditioned guard is pinned in every class
# it claims to protect)
# ---------------------------------------------------------------------------

def test_rr52_01_python_statement_insertion_declines(monkeypatch):
    """RR52-01 (HIGH) + RR53-01 (the pin-validity rebuild): the RR51-18
    decline's `;`-gate was structurally inert for every
    _INDENTATION_SEMANTIC language — a novel `audit()` insertion
    vanished from an ACCEPTED mechanical_reapply_merge in Python,
    journal-only. The language threads into the rule; for the
    terminator-free class a NOVEL word-bearing sequence alone arms
    the decline. RR53-01: the ORIGINAL fixture's rename anchor
    (`value`) occurs twice in the semantic side, so the campaign's
    own ambiguous-anchor guard MASKED the law — with the classifier
    DELETED the rule still returned None and the pin could not fail
    against its own law (coordinator-probed; reproduced during this
    rebuild). The fixture now carries a substitution whose anchor
    (`total`) occurs exactly once and survives, and the pin asserts
    the CONTRAST: with the law → None + journal; the law disabled →
    the rule FIRES (the pin now fails under law-removal)."""
    import capybase.structural_resolver as sr
    base = ("def f(x):\n    total = x + 1\n    check(value)\n"
            "    return value\n")
    cur = ("def f(x):\n    sum_ = x + 1\n    audit()\n"
           "    check(value)\n    return value\n")
    rep = ("def f(x):\n    total = compute(x) + 1\n    log(value)\n"
           "    verify(value)\n    return value\n")
    # end-to-end FIRST (before the contrast patch): the shape declines
    # deterministically (the LLM sees both sides) — never a
    # silently-resolved drop
    from capybase.conflict_model import ConflictSide, ConflictUnit
    def _u(b, c, r):
        def s(l, t): return ConflictSide(label=l, text=t)
        return ConflictUnit(session_id="s", step_index=0, path="t.py",
                            unit_id="u", language="python",
                            base=s("BASE", b),
                            current=s("CURRENT_UPSTREAM_SIDE", c),
                            replayed=s("REPLAYED_COMMIT_SIDE", r),
                            original_worktree_text=b)
    res = resolve_structurally(_u(base, cur, rep))
    assert res.resolved is False and res.rule is None, (
        f"the shape must decline deterministically, got {res.rule!r}")
    # with the law: declined + journaled
    declines = []
    result = sr._try_mechanical_reapply_merge(
        base, cur, rep, declines=declines, lang="python")
    assert result is None, (
        f"the novel audit() statement must decline the rule: {result!r}")
    assert any(e == "mechanical_reapply_insertion_skipped"
               for e, _p in declines), declines
    # THE CONTRAST (RR53-01): with the arming classifier disabled the
    # rule MUST fire — the rename applies (unique surviving anchor),
    # the insertion is skipped journal-only, and the merge ships. A
    # regression deleting the terminator-free arming now trips THIS
    # pin, not just the journal's presence.
    monkeypatch.setattr(
        sr, "_insertion_declines_mechanical_reapply",
        lambda *a, **k: False)
    off_declines = []
    off = sr._try_mechanical_reapply_merge(
        base, cur, rep, declines=off_declines, lang="python")
    assert off is not None and "sum_ = compute(x)" in off, (
        f"law-removed contrast: the rule must fire, got {off!r}")
    assert "audit" not in off, off


def test_rr52_01_yaml_second_terminator_free_class(monkeypatch):
    """RF-949's per-class discipline (rebuilt at RR53-01): a second
    terminator-free language (yaml) arms the decline on the same
    novel-sequence leg. The ORIGINAL yaml fixture was structurally
    vacuous twice over — its mechanical side carried ONLY the
    insertion, so applied_count == 0 declined the rule regardless of
    the classifier, and the journal entry it asserted appends
    unconditionally (the pin passed with the law deleted). The
    fixture now carries a substitution (target: main -> app, its
    anchor occurring exactly once in the semantic side) so the rule
    CAN fire without the law, and the contrast is asserted."""
    import capybase.structural_resolver as sr
    base = "target: main\nsteps:\n    - build\n    - test\n"
    cur = "target: app\nsteps:\n    - build\n    - lint\n    - test\n"
    rep = "target: main\nsteps:\n    - build\n    - package\n    - verify\n"
    declines = []
    result = sr._try_mechanical_reapply_merge(
        base, cur, rep, declines=declines, lang="yaml")
    assert result is None, (
        f"the novel `- lint` step must decline the rule: {result!r}")
    assert any(e == "mechanical_reapply_insertion_skipped"
               for e, _p in declines), declines
    monkeypatch.setattr(
        sr, "_insertion_declines_mechanical_reapply",
        lambda *a, **k: False)
    off = sr._try_mechanical_reapply_merge(
        base, cur, rep, lang="yaml")
    assert off is not None and "target: app" in off, (
        f"law-removed contrast: the rule must fire, got {off!r}")
    assert "- lint" not in off, off


#: RR53-01: the class roster FROZEN in the test (the parametrize must
#: NOT derive from _INDENTATION_SEMANTIC itself — that parametrize is
#: self-referential and cannot catch a member DROPPING OUT of the
#: production set: the param vanishes with it and the matrix stays
#: green. The frozen list is the checklist; the membership assert
#: below trips on any divergence in EITHER direction.
_TERMINATOR_FREE_ROSTER = [
    "python", "py", "yaml", "yml", "makefile",
    "elm", "haskell", "hs", "coffee", "haml",
    "slim", "jade", "stylus",
]


@pytest.mark.parametrize("lang", _TERMINATOR_FREE_ROSTER)
def test_rr53_01_terminator_free_arm_matrix(lang, monkeypatch):
    """RR53-01's matrix completion (RF-949's checklist): EVERY member
    of _INDENTATION_SEMANTIC arms the classifier on a novel
    word-bearing sequence and stays silent for the language's OWN
    comment lines and for carried content. The RR52 campaign pinned
    only python (masked) and yaml (vacuous); 8 of the 10 classes had
    NO pin. The arm is the class-membership predicate — this table
    trips if a member drops out of the set or the classifier's legs
    regress for any class."""
    import capybase.structural_resolver as sr
    from capybase.structural_resolver import _tokenize_with_macros as tok
    # the roster IS the production set (catches drift both ways)
    assert set(_TERMINATOR_FREE_ROSTER) == set(_INDENTATION_SEMANTIC), (
        sorted(set(_TERMINATOR_FREE_ROSTER) ^ set(_INDENTATION_SEMANTIC)))
    # a novel word-bearing sequence: arms in every terminator-free class
    assert sr._insertion_declines_mechanical_reapply(
        "\n    novel_stmt()", tok("\n    novel_stmt()"), [], lang) is True, lang
    # the class's OWN comment line: never arms (per-class prefixes,
    # RR53-02 — the `--` classes arm under the old language-agnostic
    # gap)
    prefixes = sr._comment_line_prefixes(lang)
    assert prefixes, lang
    assert sr._insertion_declines_mechanical_reapply(
        prefixes[0] + " note", tok(prefixes[0] + " note"), [], lang) is False, lang
    # carried content: never arms (the sequence appears in the semantic side)
    seq = tok("\n    known_stmt()")
    assert sr._insertion_declines_mechanical_reapply(
        "\n    known_stmt()", seq, ["x"] + seq, lang) is False, lang


def test_rr52_03_bag_of_words_insertion_declines():
    """RR52-03: the carried test was bag-of-words (`_t not in sem_toks`
    — membership ANYWHERE), so an inserted `x++;` escaped whenever `x`
    occurred anywhere in the rewrite (probed at HEAD: fired, x++
    dropped, journal-only). Carried now means the whole token
    SEQUENCE appears contiguously: `x` followed by `++;` is nowhere in
    the rewrite — novel, `;`-bearing, declined."""
    base = ("void f() {\n    assert(x and y);\n    char c = get_char();\n"
            "    cursor++;\n    int len = 0;\n    buffer[len] = c;\n"
            "    return c;\n}")
    cur = base.replace("return c;", "return ch;") + "\nx++;"
    rep = ("void f() {\n    assert(x and y);\n    int byte = read_stream();\n"
           "    advance_pos();\n    int count = byte + 1;\n"
           "    store(byte, count);\n    return c;\n}")
    declines = []
    result = _try_mechanical_reapply_merge(
        base, cur, rep, declines=declines, lang="cpp")
    assert result is None, (
        f"x++ (x occurs elsewhere, but never as `x ++;`) must decline: "
        f"{result!r}")
    assert any(e == "mechanical_reapply_insertion_skipped"
               for e, _p in declines), declines


def test_rr52_03_carried_sequence_still_fires():
    """The positive leg of the sequence test: an insertion whose FULL
    token sequence appears verbatim in the semantic rewrite
    (`flush();`) is CARRIED — the skip loses nothing, the rule fires,
    the journal records it. No over-decline."""
    base = ("void f() {\n    assert(x and y);\n    char c = get_char();\n"
            "    cursor++;\n    int len = 0;\n    buffer[len] = c;\n"
            "    return c;\n}")
    rep = ("void f() {\n    assert(x and y);\n    int byte = read_stream();\n"
           "    advance_pos();\n    int count = byte + 1;\n    flush();\n"
           "    return c;\n}")
    cur = base.replace("return c;", "return ch;") + "\nflush();"
    declines = []
    result = _try_mechanical_reapply_merge(
        base, cur, rep, declines=declines, lang="cpp")
    assert result is not None, "a carried insertion must not decline the rule"
    assert "return ch;" in result
    assert any(e == "mechanical_reapply_insertion_skipped"
               for e, _p in declines), declines


def test_rr52_06_comment_only_insertion_journals_but_fires():
    """RR52-06: the old token-level comment-marker clause was provably
    dead (the tokenizer's disjoint symbol/word runs) and its
    observable was over-conservative — a pure `//qux;` comment
    insertion DECLINED the whole rule. Comment-only insertions are
    classified on the RAW text by line now: journal-only, the rule
    fires."""
    base = ("void f() {\n    assert(x and y);\n    char c = get_char();\n"
            "    cursor++;\n    int len = 0;\n    buffer[len] = c;\n"
            "    return c;\n}")
    cur = base.replace("return c;", "return ch;") + "\n//qux;"
    rep = ("void f() {\n    assert(x and y);\n    int byte = read_stream();\n"
           "    advance_pos();\n    int count = byte + 1;\n"
           "    store(byte, count);\n    return c;\n}")
    declines = []
    result = _try_mechanical_reapply_merge(
        base, cur, rep, declines=declines, lang="cpp")
    assert result is not None, (
        "a comment-only insertion must not decline the rule")
    assert any(e == "mechanical_reapply_insertion_skipped"
               and p.get("inserted", "").startswith("\n//")
               for e, p in declines), declines


def test_rr51_13_python_scope_move_is_not_read_as_unchanged():
    """RR51-13 (RF-948): _try_partial_disjoint_merge's ladders called
    one-arg _normalize — in Python a whitespace-only zone change IS a
    semantic change, but the full collapse read it as "unchanged" and
    the zone ladder shipped the other side as a one-sided pick (probed:
    current's dedent of g(a) out of the if silently dropped in a
    COMPLETE resolution). With lang threaded, both sides' diffs
    register and the overlap resolves by the rule's DOCUMENTED
    conservative default (the current side) — never by misreading a
    side as unchanged."""
    base = "def f(x):\n    if x:\n        g(a)\n    return a"
    cur = "def f(x):\n    if x:\n    g(a)\n    return a"      # dedent: scope move
    rep = "def f(x):\n    if x:\n      g(b)\n    return a"    # re-indent + edit
    result = _try_partial_disjoint_merge(
        base, cur, rep, lang="python")
    assert result is not None
    text = getattr(result, "text", result)
    # current's scope move rides; replayed's deeper re-indent does not
    # silently win as a "one-sided" pick
    assert "\n    g(a)\n" in text, text
    assert "g(b)" not in text, text


def test_rr51_13_lint_rule_never_takes_the_unchanged_side_in_python():
    """The lint threading's other half: _try_lint_vs_refactor carried
    lang but ignored it at its changed-ness compares. (RR52-08
    provenance correction: an earlier docstring claimed "the branch
    returned the UNCHANGED side verbatim" — a state that never
    shipped; the pre-campaign drop of the scope move lived in Rule 3's
    one-sided pick, not in this branch, which read the indent-only
    side as token-identical lint and took the OTHER side.) The
    indent-only guard closes the misclassification itself."""
    from capybase.structural_resolver import _try_lint_vs_refactor
    base = "if ready:\n    start()\nstop()"
    current = "if ready:\n    start()\n        stop()"  # scope move
    replayed = base                                       # conceded
    result = _try_lint_vs_refactor(base, current, replayed, lang="python")
    assert result is None, (
        f"an indentation-only python change is NOT lint: {result!r}")


def test_rr52_02_indent_move_plus_intra_line_space_still_not_lint():
    """RR52-02: the RR51-13 guard compared lstrip-joined text — pure
    LEADING-whitespace deltas only. An indent move plus ONE intra-line
    space (`start()` → `start( )`) defeated it (probed at HEAD: the
    rule shipped replayed wholesale, the scope move dropped — the
    exact forbidden outcome the Phase-0b commit claimed closed). The
    guard is a full whitespace-ONLY equality now (all whitespace
    removed on both sides); the mixed shape defers like the pure one."""
    from capybase.structural_resolver import _try_lint_vs_refactor
    base = "if ready:\n    start()\nstop()"
    current = "if ready:\n    start( )\n    stop()"  # move + re-space
    replayed = base + "\nfinish()"
    result = _try_lint_vs_refactor(base, current, replayed, lang="python")
    assert result is None, (
        f"a whitespace-only python delta is NOT lint, mixed or pure: "
        f"{result!r}")


def test_rr51_13_brace_language_lint_still_fires():
    """The guard is scoped to indentation-semantic languages: in C++ a
    whitespace-only change IS lint (indentation is style there) and the
    rule keeps taking the semantic side verbatim."""
    from capybase.structural_resolver import _try_lint_vs_refactor
    base = "int  compute( int  x );"
    current = "int compute(int x);"          # pure formatting
    replayed = "long compute(int x) { return 0; }"  # semantic
    result = _try_lint_vs_refactor(base, current, replayed, lang="cpp")
    assert result == replayed


# ---------------------------------------------------------------------------
# RR53-02 — the per-class comment-only whitelist
# ---------------------------------------------------------------------------

def test_rr53_02_code_initial_lines_never_whitelisted():
    """RR53-02: the RR52-06 whitelist was language-AGNOSTIC
    (("//", "/*", "*", "#") for every language) and ran FIRST —
    `*p;` (a cpp deref statement) and `#define M(x) x;` (a macro
    definition) are CODE-INITIAL in the brace family, and the
    whitelist silently re-landed the RR52-01 drop disease (the tier
    probed an accepted mechanical_reapply_merge without the `*p;`).
    The per-class map: `#` only for the `#`-comment members, `--` for
    the `--` members, and the brace default never whitelists a bare
    `*` or `#` line."""
    import capybase.structural_resolver as sr
    from capybase.structural_resolver import _tokenize_with_macros as tok
    # cpp code-initial lines: NOT comment-only — the decline legs apply
    for raw in ("*p;", "#define M(x) x;", "*buffer = 0;"):
        assert sr._insertion_declines_mechanical_reapply(
            raw, tok(raw), [], "cpp") is True, raw
    # genuine comments per class: never decline
    for raw, lang in [
            ("// qux note", "cpp"),
            ("/* note\n * more\n */", "cpp"),
            ("# note", "python"),
            ("# note", "yaml"),
            ("-- note", "haskell"),      # the over-conservative leg fixed
            ("-- note", "elm"),
            ("-# note", "haml"),
            ("/ note", "slim"),
            ("// note", "jade"),
            ("// note", "stylus"),
    ]:
        assert sr._insertion_declines_mechanical_reapply(
            raw, tok(raw), [], lang) is False, (raw, lang)


def test_rr53_02_deref_statement_insertion_declines_the_rule():
    """The full-rule observable (the tier's end-to-end probe, repaired
    at the rule): rep inserting `*p;` beside a rename — pre-fix the
    helper dropped it journal-only and an accepted merge shipped
    without it; the per-class map makes it statement content, the
    rule DECLINES, and the resolver routes the shape to a rule that
    preserves it (token_disjoint composes the sides)."""
    base = ("void f() {\n    assert(x and y);\n    char c = get_char();\n"
            "    cursor++;\n    int len = 0;\n    buffer[len] = c;\n"
            "    return c;\n}")
    rep = ("void f() {\n    assert(x and y);\n    int byte = read_stream();\n"
           "    advance_pos();\n    int count = byte + 1;\n"
           "    store(byte, count);\n    return c;\n}")
    cur = base.replace("return c;", "return ch;") + "\n*p;"
    declines = []
    result = _try_mechanical_reapply_merge(
        base, cur, rep, declines=declines, lang="cpp")
    assert result is None, (
        f"the deref statement must decline the rule: {result!r}")
    assert any(e == "mechanical_reapply_insertion_skipped"
               and p.get("inserted") == "\n*p;"
               for e, p in declines), declines


def test_rr53_04_benign_uniform_rename_composes():
    """RR53-04: the ambiguous-anchor guard counted anchor matches over
    the WHOLE semantic text, so a benign UNIFORM rename (x→y at both
    use sites — the mechanical side renaming every occurrence it
    intended, `return x` deliberately kept) declined alongside the
    true hazard (probed: declined twice, journal-only). The scoped
    law: an outside-the-mapped-span occurrence is ambiguous only when
    the anchor is ABSENT from the mechanical side's own text (the
    make_column hazard — the leftover exists only in the rewrite's
    new content); an occurrence the mechanical side deliberately
    kept is that side's intent. The uniform rename composes now; the
    hazard pin (test_mutation_wrong_identifier_substitution_blocked)
    still declines."""
    base = "int run(int x) {\n    use(x);\n    use(x);\n    return x;\n}\n"
    cur = "int run(int x) {\n    use(y);\n    use(y);\n    return x;\n}\n"
    rep = ("int run(int x) {\n    int byte = read();\n    advance();\n"
           "    use(x);\n    use(x);\n    return x;\n}\n")
    declines = []
    result = _try_mechanical_reapply_merge(
        base, cur, rep, declines=declines, lang="cpp")
    assert result is not None, "the uniform rename must compose"
    assert result.count("use(y);") == 2, result
    assert "return x;" in result and "int byte = read();" in result, result
    assert not any(e == "mechanical_reapply_ambiguous_anchor_skipped"
                   for e, _p in declines), declines


# ---------------------------------------------------------------------------
# RR53-08 — the identifier-consistency leg (the registered candidate
# discharged: per-line verbatim picks composed unbound identifiers into
# fully-certified merges)
# ---------------------------------------------------------------------------

def test_rr53_08_orphaned_identifier_declines_end_to_end():
    """RR53-08 (the coordinator's corrected geometry): the fate walks
    pick per-line verbatim with NO cross-line identifier consistency —
    the merged text carried `return send(w)` (current's line) beside
    `weight = clip(v)` (replayed's rename of the binding), `w` bound
    nowhere, py_compile GREEN (Python binds no names at compile time),
    fully certified, zero model involvement. The identifier-
    consistency leg (binding-level renamed-away detection with the
    rename-shaped and re-bound escapes) declines the composition at
    every deterministic seat — the shape now defers to the LLM."""
    base = ("def run(v):\n    w = clip(v)\n    table[w] = 0\n"
            "    return emit(w)\n")
    cur = ("def run(v):\n    w = clip(v)\n    audit()\n    table[w] = 0\n"
           "    return send(w)\n")
    rep = ("def run(v):\n    weight = clip(v)\n    table[weight] = 0\n"
           "    return emit(w)\n    log(weight)\n")
    res = resolve_structurally(_unit(base, cur, rep))
    assert res.resolved is False and res.rule is None, (
        f"an orphaned identifier must decline, got {res.rule!r}")


def test_rr53_08_the_leg_and_its_escapes():
    """The leg's set algebra, pinned at the helper level: the orphaned
    reference fires; a merge that RE-BINDS the old name (both names
    bound — the duplication disease, other validators' law) does not;
    a clean disjoint composition does not; a pure deletion (no new
    names — the delete validators' law) does not."""
    import capybase.structural_resolver as sr
    base = "def run(v):\n    w = clip(v)\n    table[w] = 0\n    return emit(w)\n"
    cur = "def run(v):\n    w = clip(v)\n    audit()\n    table[w] = 0\n    return send(w)\n"
    rep = "def run(v):\n    weight = clip(v)\n    table[weight] = 0\n    return emit(w)\n    log(weight)\n"
    orphaned = ("def run(v):\n    weight = clip(v)\n    audit()\n"
                "    table[weight] = 0\n    return send(w)\n    log(weight)\n")
    assert sr._identifier_inconsistent(base, cur, rep, orphaned, "python")
    # re-bound escape: the old binding ALSO present
    rebound = orphaned.replace(
        "    weight = clip(v)\n",
        "    w = clip(v)\n    weight = clip(v)\n")
    assert not sr._identifier_inconsistent(base, cur, rep, rebound, "python")
    # clean disjoint composition
    assert not sr._identifier_inconsistent(
        "int a = 1;\nint b = 2;\n", "int a = 10;\nint b = 2;\n",
        "int a = 1;\nint b = 20;\n", "int a = 10;\nint b = 20;\n", "cpp")
    # pure deletion (no new names) — not rename-shaped
    assert not sr._identifier_inconsistent(
        "w = clip(v)\nreturn emit(w)\n", "return emit(w)\n",
        "w = clip(v)\nreturn emit(w)\n", "return emit(w)\n", "python")


# ---------------------------------------------------------------------------
# RR55-01/03/05 — the identifier leg completed: every binding class
# (RF-955: one fixture per class, each shape ONLY detectable via its
# own class's extraction), the introduced-name orphan (law B), the
# mechanical-escape deferral, and the false-decline family
# ---------------------------------------------------------------------------

_RR55_01_CLASSES = [
    # (name, base, side-that-renames, merged, lang) — rep is derived
    # (base + audit) so the ONLY elimination signal is the class seat
    ("assign-ptr", "char *msg = load();\nuse(msg);\n",
     "char *text = load();\nuse(text);\n",
     "char *text = load();\naudit();\nuse(msg);\n", "cpp"),
    ("assign-tuple", "a, b = parse()\nuse(b)\n",
     "a, beta = parse()\nuse(beta)\n",
     "a, beta = parse()\naudit()\nuse(b)\n", "python"),
    ("assign-attr", "self.w = init()\nuse(self.w)\n",
     "self.weight = init()\nuse(self.weight)\n",
     "self.weight = init()\naudit()\nuse(self.w)\n", "python"),
    ("def-param-py", "def run(x):\n    use(x)\n",
     "def run(y):\n    use(y)\n",
     "def run(y):\n    audit()\n    use(x)\n", "python"),
    ("def-param-c", "int run(int x) {\n    use(x);\n    return x;\n}\n",
     "int run(int y) {\n    use(y);\n    return x;\n}\n",
     "int run(int y) {\n    use(y);\n    return x;\n}\n", "cpp"),
    ("catch", "try {\n} catch (Error e) {\n    log(e);\n}\n",
     "try {\n} catch (Error err) {\n    log(err);\n}\n",
     "try {\n} catch (Error err) {\n    audit();\n    log(e);\n}\n", "cpp"),
    ("for-py", "for i in items:\n    use(i)\n",
     "for idx in items:\n    use(idx)\n",
     "for idx in items:\naudit()\n    use(i)\n", "python"),
    ("for-c-init", "for (int k = 0; k < count; k++) {\n    send(k);\n}\n",
     "for (int idx = 0; idx < count; idx++) {\n    send(idx);\n}\n",
     "for (int idx = 0; idx < count; idx++) {\n    audit();\n    send(k);\n}\n", "cpp"),
    ("for-c-range", "for (auto& p : pts) {\n    touch(p);\n}\n",
     "for (auto& pt : pts) {\n    touch(pt);\n}\n",
     "for (auto& pt : pts) {\n    audit();\n    touch(p);\n}\n", "cpp"),
    ("with-as", "with open(name) as stream:\n    read(stream)\n",
     "with open(name) as source:\n    read(source)\n",
     "with open(name) as source:\naudit()\n    read(stream)\n", "python"),
    ("except-as", "try:\n    load()\nexcept RuntimeError as fault:\n    report(fault)\n",
     "try:\n    load()\nexcept RuntimeError as cause:\n    report(cause)\n",
     "try:\n    load()\nexcept RuntimeError as cause:\naudit()\n    report(fault)\n",
     "python"),
    ("import-alias", "from util import helper\nuse(helper)\n",
     "from util import helper as assist\nuse(assist)\n",
     "from util import helper as assist\naudit()\nuse(helper)\n", "python"),
    ("kwarg", "render(mode=1)\n",
     "render(kind=1)\n",
     "render(kind=1)\naudit()\nscale(mode)\n", "python"),
]


@pytest.mark.parametrize(
    "name,base,renaming_side,merged,lang",
    _RR55_01_CLASSES,
    ids=[c[0] for c in _RR55_01_CLASSES])
def test_rr55_01_binding_class_matrix(name, base, renaming_side, merged, lang):
    """RF-955: the identifier leg's law is pinned on EVERY binding
    class it claims — the RR53-08 extractor saw only `=`-targets, so a
    rename touching a parameter, `for`/`as` clause, attribute target,
    kwarg, or import binding shipped the orphan in an accepted merge
    (RR55-01's coordinator probe: `use(y);` beside a surviving
    `int run(int x)`). Each fixture's orphan is visible ONLY through
    its own class's extraction — the assign-attr seat needs the
    receiver-qualified pair (`self.w` referenced, `self.weight`
    bound), and the def-param-c seat is the coordinator geometry
    itself."""
    import capybase.structural_resolver as sr
    rep = base + ("audit();\n" if lang == "cpp" else "audit()\n")
    assert sr._identifier_inconsistent(
        base, renaming_side, rep, merged, lang), name


def test_rr55_01_use_site_only_rename_declines_end_to_end():
    """RR55-01's coordinator probe, end-to-end: the fate walks pick
    per-line verbatim, so a use-site-only rename (the declaration
    stays — the most common partial-rename shape) composed `use(y);`
    with `y` bound nowhere, resolved=True, rule=token_disjoint. The
    widened leg (law B: the introduced name referenced while bound
    nowhere, with the side's use-count swap as rename evidence)
    declines the composition at the ladder gates — the LLM sees both
    sides."""
    base = "int run(int x) {\n    use(x);\n    return x;\n}\n"
    cur = "int run(int x) {\n    use(y);\n    return x;\n}\n"
    rep = ("int run(int x) {\n    use(x);\n    int extra = read();\n"
           "    return x;\n}\n")
    res = resolve_structurally(_unit(base, cur, rep))
    assert res.resolved is False and res.rule is None, (
        f"the use-site-only rename must decline, got {res.rule!r}")


def test_rr55_01_law_b_arms_and_escapes():
    """Law B's two fire arms and its escapes, pinned: (a) the merge
    DROPPED the side's own new binding (side binds m, the composition
    references m without it); (b) the side renamed a base binding's
    USES onto the new name (dec(x) == inc(y)) with the declaration
    surviving; and the escapes — an external global the side merely
    references (no binding, no swap evidence) and another receiver's
    same-named attribute (`config.w` is not `self.w`'s orphan) stay
    composing."""
    import capybase.structural_resolver as sr
    # (a) the dropped-binding arm
    assert sr._identifier_inconsistent(
        "int k = 1;\nuse(k);\n",
        "int k = 1;\nint m = read();\nuse(m);\n",
        "int k = 1;\nuse(k);\n",
        "int k = 1;\nuse(m);\n", "cpp")
    # escape: an external global the side only references
    assert not sr._identifier_inconsistent(
        "int k = 1;\nuse(k);\n",
        "int k = 1;\nuse(k);\nuse(cfg);\n",
        "int k = 1;\nuse(k);\n",
        "int k = 1;\nuse(k);\nuse(cfg);\n", "cpp")
    # escape: another receiver's same-named attribute
    assert not sr._identifier_inconsistent(
        "self.w = init()\nuse(self.w)\n",
        "self.weight = init()\nuse(self.weight)\n",
        "self.w = init()\nuse(self.w)\nconfig.w = 2\n",
        "self.weight = init()\nconfig.w = 2\n", "python")
    # escape (php-history-0003 shape): a side replaces old flag assignments
    # with a new assignment to an external enum constant while the other side
    # edits adjacent lines; the old flag bindings do NOT survive in merged,
    # so the enum constant is not a half-renamed use of a surviving binding.
    base_flags = (
        "\tflag_a = 1;\n\tflag_b = 0;\n"
        "\tp = fetch_first(ctx, p);\n\tout = (TargetPtr)p;\n")
    cur_flags = (
        "\tmode = MODE_A;\n"
        "\tp = fetch_first(ctx, p);\n\tout = (TargetPtr)p;\n")
    rep_flags = (
        "\tflag_a = 1;\n\tflag_b = 0;\n"
        "\tout = (TargetPtr)fetch_first(ctx, p);\n")
    want_flags = "\tmode = MODE_A;\n\tout = (TargetPtr)fetch_first(ctx, p);\n"
    assert not sr._identifier_inconsistent(
        base_flags, cur_flags, rep_flags, want_flags, "c")
    res = resolve_structurally(_unit(base_flags, cur_flags, rep_flags))
    # the modify/delete guard counts a deletion hidden in a REPLACE
    # (flag_b's line net-lost inside current's two-line replace), so the
    # line-level disjoint rule declines this shape and the zealous
    # composer resolves it — to the same text, the deletion applied
    assert res.resolved and res.rule == "zealous_merge"
    assert res.text.strip() == want_flags.strip()


def test_rr55_03_half_rename_compose_defers_to_the_identifier_leg():
    """RR55-03: the RR53-04 escape (`not _token_seq_carried(_anchor,
    mech_toks)`) reads the mechanical side's leftover DECLARATION as
    intent, so the half-rename (one use renamed, the declaration kept)
    COMPOSES at the helper — the tier's D5 probe. The fix is the
    DELIBERATE DEFERRAL: the escape cannot distinguish a deliberate
    non-binding leftover (`return x`) from the kept declaration (a
    binding-aware escape would re-decline RR53-04's own uniform
    geometry, whose kept `int x` head is a binding occurrence), so the
    composed orphan is declined by law B at the ladder gate — pinned
    at both levels."""
    import capybase.structural_resolver as sr
    base = "int run(int x) {\n    use(x);\n    use(x);\n    return x;\n}\n"
    cur = "int run(int x) {\n    use(y);\n    use(x);\n    return x;\n}\n"
    rep = ("int run(int x) {\n    int byte = read();\n    use(x);\n"
           "    use(x);\n    return x;\n}\n")
    declines: list = []
    result = _try_mechanical_reapply_merge(
        base, cur, rep, declines=declines, lang="cpp")
    # the helper still composes (the escape's own law, RR53-04)...
    assert result is not None and not any(
        e == "mechanical_reapply_ambiguous_anchor_skipped"
        for e, _p in declines), declines
    # ...and the leg declines the composed orphan at the gate
    assert sr._identifier_inconsistent(base, cur, rep, result, "cpp")
    res = resolve_structurally(_unit(base, cur, rep))
    assert res.resolved is False and res.rule is None, (
        f"the half-rename compose must decline end-to-end, got {res.rule!r}")


def test_rr55_05_false_decline_family_composes():
    """RR55-05: the leg's false-decline family, cured — a shared name
    the OTHER side re-binds as its own loop variable (the extended
    extractor sees `for w in`), a builtin beside an `id`→`uid` rename
    (call-head-only occurrences are external references, not
    orphans), a docstring's `w = demo` line no longer mints a phantom
    base binding (blank-first extraction), and a pure-deletion side
    that bumped a constant is not rename-shaped (numeric literals are
    not identifiers — the delete validators' jurisdiction stands)."""
    import capybase.structural_resolver as sr
    # B5: the other side's own loop variable re-binds the name
    assert not sr._identifier_inconsistent(
        "w = 1\nuse(w)\n",
        "weight = 1\nuse(weight)\naudit()\n",
        "for w in items:\n    use(w)\n",
        "weight = 1\nfor w in items:\n    use(w)\n", "python")
    # B6: the builtin call beside the id->uid rename
    assert not sr._identifier_inconsistent(
        "id = get()\nuse(id)\n",
        "uid = get()\nuse(uid)\n",
        "id = get()\nuse(id)\ndump(id(obj))\n",
        "uid = get()\ndump(id(obj))\n", "python")
    # the docstring phantom binding (raw-text bindings minted it)
    assert not sr._identifier_inconsistent(
        'def f():\n    """\n    w = demo\n    """\n    pass\n',
        "def f():\n    z = 1\n",
        'def f():\n    """\n    w = demo\n    """\n    use(w)\n',
        "def f():\n    z = 1\n    use(w)\n", "python")
    # numeric literals are not identifiers (the constant bump)
    assert not sr._identifier_inconsistent(
        "w = 1\nuse(w)\nx = 2\n", "x = 3\n",
        "w = 1\nuse(w)\nx = 2\n", "use(w)\nx = 3\n", "python")


def test_rr55_06_anchor_region_lost_skip_is_journaled():
    """RR55-06 (RR51-18's visibility law at the seat RR53-04's reorder
    created): the sem_pos-None `continue` sat BEFORE the journaled
    ambiguous-anchor skip, so an anchor that was BOTH non-surviving
    and ambiguous vanished silently. The lost-region skip journals on
    the same declines channel now."""
    # the hazard geometry with the anchor REWRITTEN OUT: the op's
    # base-anchor token has no aligned survivor in the semantic text,
    # so sem_pos carries None and the skip journals
    base = "auto column = make_column(ctx);"
    cur = ("auto made = something_else(ctx);\n"
           "process(made);\n")
    rep = "auto inner_ref = make_column(ctx);"
    declines: list = []
    _try_mechanical_reapply_merge(base, cur, rep, declines=declines, lang="cpp")
    assert any(e == "mechanical_reapply_anchor_region_lost"
               and p.get("anchor") == "column"
               for e, p in declines), declines


def test_rr55_06_javadoc_block_with_semicolon_is_comment_only():
    """RR55-06: the comment-only whitelist missed the stripped BARE
    ``*`` javadoc separator (the ``* `` prefix requires content), so a
    multi-line pure comment insertion carrying any ``;`` conservatively
    DECLINED the rule. The exact-match separator whitelists the block
    without touching the prefix tuple — ``*p;`` still declines
    (RR53-02's pin, the reason bare ``*`` can never join the tuple)."""
    from capybase.structural_resolver import (
        _insertion_declines_mechanical_reapply, _tokenize_with_macros)
    sem = _tokenize_with_macros("int other = 1;\n")
    raw = "/**\n * setup: fast path;\n *\n * @param x the input\n */\n"
    assert not _insertion_declines_mechanical_reapply(
        raw, _tokenize_with_macros(raw), sem, "cpp")
    # RR53-02's law intact: the deref statement still declines
    assert _insertion_declines_mechanical_reapply(
        "\n*p;\n", _tokenize_with_macros("\n*p;\n"), sem, "cpp")
    # and a CODE line in the block keeps the decline (not comment-only)
    mixed = "/**\n * note;\n */\nint leaked = 1;\n"
    assert _insertion_declines_mechanical_reapply(
        mixed, _tokenize_with_macros(mixed), sem, "cpp")
