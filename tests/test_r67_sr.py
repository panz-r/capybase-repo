"""Pins for the structural_resolver batch — synthetic shapes only.

Each pin fails on the tree before its fix, for the reason the fix
addresses, and stays green after it:

- the additive text union's retraction counters must key the SAME line
  grid the merge walk walks (splitlines() splits at a form feed, a
  vertical tab, a stray carriage return or NEL; split("\n") does not —
  a base line carrying one of them is two cells to the counters and one
  to the walk, so its key is absent from both counts and a line current
  deleted ships as replayed's addition);
- the lint-transform application table must carry every C++ alternative
  token the two comparison tables beside it carry, or a lint pass on
  the missing tokens detects nothing and an accepted merge drops the
  migration;
- the insertion-within-deletion salvage's reference leg must read the
  inserted text blanked like its binding legs (strings and comments
  mint neither bindings nor references);
- the rename engagement probe's decline stage must name which of the
  two post-parse declines fired (they point opposite ways for the
  decision the probe feeds).
"""

from __future__ import annotations

from types import SimpleNamespace

from capybase.structural_resolver import (
    _identifier_only_pair_count,
    _rename_engagement_probe,
    _try_lint_transform,
    _try_insertion_within_deletion,
    _try_text_additive_union,
)


def _tadd_unit(path, base_f, cur_f, rep_f):
    """A whole-file prose unit: the whole-file sides ride the metadata
    (the orchestrator's stash), the hunks are the files themselves."""
    return SimpleNamespace(
        path=path,
        base=SimpleNamespace(text=base_f),
        current=SimpleNamespace(text=cur_f),
        replayed=SimpleNamespace(text=rep_f),
        structural_metadata={"whole_file_sides": {
            "base": base_f, "current": cur_f, "replayed": rep_f}},
    )


# ---------------------------------------------------------------------------
# The additive text union's counters must key the walk's grid
# ---------------------------------------------------------------------------

def test_additive_union_retraction_grid_splits_where_the_walk_does():
    """A base line holding a form feed is one cell to the merge walk.
    Pre-fix the retraction counters keyed a splitlines() grid, which
    splits that line at the form feed: the walk's key is absent from
    both counts, the retraction test reads 0 > 0, and a line current
    DELETED ships as replayed's addition — the resurrection the
    counters exist to stop."""
    base_f = "h\np1\np2\nsec\x0ction\nt\n"
    cur_f = ("h\np1\np2\n"
             + "".join(f"- new{i}\n" for i in range(16)) + "t\n")
    rep_f = "h\np1\np2\nsec\x0ction\nt\n- repnote\n"
    out = _try_text_additive_union(
        _tadd_unit("CHANGELOG.md", base_f, cur_f, rep_f), cur_f, rep_f)
    assert out is not None, "the additive merge itself must still fire"
    assert "sec\x0ction" not in out, (
        "a base line current deleted is never replayed's addition "
        "(pre-fix: the counters' grid split the line at the form feed, "
        "so the walk's key was absent from both counts)")
    assert "- new0" in out and "- new15" in out and "- repnote" in out, (
        "both sides' additions must still be unioned")


def test_additive_union_retraction_control_plain_line():
    """Control (green both sides): with a plain line in the form-feed
    line's place the counter sees the walk's key and the retraction
    stays deleted."""
    base_f = "h\np1\np2\nsection note\nt\n"
    cur_f = ("h\np1\np2\n"
             + "".join(f"- new{i}\n" for i in range(16)) + "t\n")
    rep_f = "h\np1\np2\nsection note\nt\n- repnote\n"
    out = _try_text_additive_union(
        _tadd_unit("CHANGELOG.md", base_f, cur_f, rep_f), cur_f, rep_f)
    assert out is not None
    assert "section note" not in out, (
        "the plain retraction was already guarded — this shape must "
        "not regress")


# ---------------------------------------------------------------------------
# The lint-transform application table must carry every comparison pair
# ---------------------------------------------------------------------------

def test_lint_frequency_detection_covers_the_eq_family():
    """A `not_eq` → `!=` lint pass must be detected by the frequency
    path and re-applied to the refactor side. The comparison side of
    the family folds all eleven C++ alternative tokens, so the pass is
    classified as lint; the application table carried seven — the four
    ``_eq`` rows were missing — so nothing was detected, the dispatch
    fell back to verbatim, and an accepted merge dropped the
    project-wide conversion on those lines."""
    base = "\n".join(
        f"    if (a{i} not_eq b{i}) result{i}++;" for i in range(6))
    # current is the refactor (a comment churn, keeps `not_eq`)
    current = "\n".join(
        f"    if (a{i} not_eq b{i}) result{i}++;  // reviewed"
        for i in range(6))
    # replayed is the lint pass
    replayed = "\n".join(
        f"    if (a{i} != b{i}) result{i}++;" for i in range(6))
    result = _try_lint_transform(base, current, replayed)
    assert result is not None, (
        "the not_eq → != pass must be re-applied to the refactor side "
        "(pre-fix: the application table had no row for it)")
    assert "not_eq" not in result, "the migration must land on the refactor"
    assert "!=" in result


# ---------------------------------------------------------------------------
# The deletion salvage's reference leg must read the blanked insertion
# ---------------------------------------------------------------------------

def test_salvage_reference_leg_reads_the_blanked_insertion():
    """A pure C++ insertion whose only mention of a deleted binding is
    inside a string literal must NOT decline the salvage. The family's
    law is that strings and comments mint neither bindings nor
    references — the insertion's own-binding leg reads the blanked
    text, and the deleted side's two legs do too; the reference leg
    read the inserted text raw, so a name that lived only in a string
    of the insertion declined a salvage that depends on nothing
    deleted (the over-decline goes to the model)."""
    base = (
        "void f() {\n"
        "    dropped = compute();\n"
        "    dropped += 1;\n"
        "    dropped += 2;\n"
        "    dropped += 3;\n"
        "    dropped += 4;\n"
        "}\n"
    )
    deleter = "void f() {\n}\n"
    # the inserter side did NOT delete: its text keeps the block's lines
    # and adds the printf line inside the block's span (a pure insert
    # opcode, anchored in the deletion block)
    inserter = (
        "void f() {\n"
        '    printf("dropped metrics retired\\n");\n'
        "    dropped = compute();\n"
        "    dropped += 1;\n"
        "    dropped += 2;\n"
        "    dropped += 3;\n"
        "    dropped += 4;\n"
        "}\n"
    )
    out = _try_insertion_within_deletion(
        base, deleter, inserter, lang="cpp")
    assert out is not None, (
        "the mention lives only in the insertion's string literal — no "
        "reference to deleted content (pre-fix: the reference leg read "
        "the raw text and declined the salvage)")
    assert "printf" in out, "the insertion must land at the deletion site"
    assert "dropped = compute" not in out, "the deletion must be honored"


# ---------------------------------------------------------------------------
# The rename probe's decline stage must name which decline fired
# ---------------------------------------------------------------------------

def test_probe_decline_stage_names_which_decline_fired():
    """A rename-shaped unit the entity family declines on DUPLICATE
    identities must report that decline, not a generic
    precondition-failed stage: past a successful parse only two
    declines remain — the duplicate-identity law and the
    statement-block law — and they point opposite ways for the
    fuzzy-rename extension decision the probe exists to feed."""
    from capybase.conflict_model import ConflictSide, ConflictUnit
    base = "\n\n".join(
        f"def fn_{i}(a, b):\n    return a + b - {i}" for i in range(4))
    # current keeps fn_0 and renames the other three headers; fn_1's new
    # header lands on fn_0's existing identity (a duplicate), so the
    # family's duplicate-identity law declines the unit; the three
    # header swaps are identifier-only pairs, so the probe still
    # classifies the unit rename-shaped
    cur = "\n\n".join(
        (f"def fn_0(a, b):\n    return a + b - 1" if i == 1
         else f"def fn_{i}(a, b):\n    return a + b - {i}"
         if i == 0 else f"def aux_{i}(a, b):\n    return a + b - {i}")
        for i in range(4))
    assert _identifier_only_pair_count(base, cur) >= 3
    u = ConflictUnit(
        session_id="s", step_index=1, path="mod.py", language="python",
        unit_id="mod.py:1:0", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=base),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=cur),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=base),
        original_worktree_text=base, marker_span=(0, 1),
    )
    out = _rename_engagement_probe(u)
    assert out is not None, "the unit is rename-shaped — the probe reports"
    assert out["stage"] == "duplicate_identity_decline", (
        "the duplicate-identity decline must be named (pre-fix: the "
        "generic enumeration_precondition_failed stage lumped both "
        "declines together)")
