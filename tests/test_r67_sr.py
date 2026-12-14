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
