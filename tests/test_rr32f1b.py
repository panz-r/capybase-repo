"""R32-F1(b) — RR32-08: merge_direction classified at the consumer's
grain. Marker units bind the whole-file base with block-region
sides; the stash now prefers the diff3-refined triple (the same
refinement the resolver's rules prefer), closing the gate-vs-rule
split brain."""

from __future__ import annotations

from pathlib import Path

from capybase.conflict_extractor import ConflictExtractor
from capybase.conflict_model import ConflictSide, ConflictUnit

REPO = Path(__file__).resolve().parent.parent

_BASE = "l1\nl2\nl3\nl4\nl5\nl6\nl7\nl8\n"
_VERBATIM = "l3\nl4\nl5\n"          # current's block: base content
_REPLAYED = "l3\nl4\nX5\n"          # replayed rewrites one line


def _unit(*, refined: dict | None, current: str = _VERBATIM,
          replayed: str = _REPLAYED, base: str = _BASE,
          metadata: dict | None = None) -> ConflictUnit:
    u = ConflictUnit(
        session_id="s", step_index=1, path="f.c", language="c",
        unit_id="f.c:0:0", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=base),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=current),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=replayed),
        original_worktree_text=_BASE, marker_span=(2, 5),
    )
    if refined is not None:
        u.structural_metadata["diff3_refined"] = refined
    if metadata:
        u.structural_metadata.update(metadata)
    return u


def test_rr32_08_the_stash_classifies_at_the_refined_grain():
    """RR32-08 (fails pre-fix): a marker unit whose current side is
    VERBATIM base content stashed merge_direction at the whole-file
    grain — direction(whole_base, block, block) read the block's
    missing base lines as deletions: modify_delete with
    deleting_side=current, while the resolver's delete_side rule on
    the same unit's refined hunk said no deletion at all. The stash
    now prefers the refined triple: same verdict as the rule."""
    u = _unit(refined={"current": _VERBATIM, "base": _VERBATIM,
                       "replayed": _REPLAYED})
    ConflictExtractor._enrich_merge_direction(None, [u])
    md = u.structural_metadata["merge_direction"]
    assert md["kind"] != "modify_delete"
    assert md["deleting_side"] is None        # pre-fix: "current" (junk)
    # the resolver's own grain agrees — one classification, both seats
    from capybase.merge_intent import direction
    _cur, _b, _rep = u.refined_sides
    assert md["kind"] == direction(_b, _cur, _rep).kind


def test_rr32_08_a_real_deletion_survives_the_refined_grain():
    """Control (green both sides): a genuine one-sided deletion at
    hunk grain — the stash still says modify_delete with the right
    deleting_side, so the fix narrows the grain, not the verdicts."""
    cur_del = "l3\nl4\n"                      # current deleted l5
    u = _unit(refined={"current": cur_del, "base": _VERBATIM,
                       "replayed": _REPLAYED})
    ConflictExtractor._enrich_merge_direction(None, [u])
    md = u.structural_metadata["merge_direction"]
    assert md["kind"] == "modify_delete"
    assert md["deleting_side"] == "current"


def test_rr32_08_no_refinement_keeps_the_raw_grain():
    """Whole-file units (and refinement disabled): no refined triple,
    the raw texts classify — today's behavior, the correct grain for
    whole-file units (control, green both sides)."""
    u = _unit(refined=None)
    ConflictExtractor._enrich_merge_direction(None, [u])
    assert "merge_direction" in u.structural_metadata


def test_a_block_one_side_kept_is_not_deleted_by_both():
    """A top-level marker unit with no matched refinement carries the
    whole stage file as its base. Measured against a file, an arm whose
    one line stands somewhere in that file reads deleted — it lacks the
    other lines — so a block one side blanked and the other kept was
    stashed as delete_delete: "both sides deleted this block (no
    ambiguity)", in the prompt and in the escalation bundle, beside the
    visible side. The kept side did not delete the block; the shape is
    the modify/delete it is."""
    from capybase.resolution_engine import _side_intent_block
    u = _unit(refined=None, current="", replayed="l5\n")
    ConflictExtractor._enrich_merge_direction(None, [u])
    md = u.structural_metadata["merge_direction"]
    assert md["kind"] == "modify_delete"
    assert md["deleting_side"] == "current"
    assert md["current"] == "deleted"
    assert "both sides deleted" not in md["summary"]
    assert "kept/changed it" in md["summary"]
    # whether the kept side kept, trimmed or reordered the block is not
    # known at this grain: its own label is left out, not guessed
    assert "replayed" not in md
    block = _side_intent_block(u)
    assert "modify/delete" in block
    assert "both sides deleted" not in block


def test_a_block_one_side_kept_names_the_side_that_blanked_it():
    """The same shape with the arms exchanged: the replayed commit
    blanked the block, the current side kept a line of it."""
    u = _unit(refined=None, current="l5\n", replayed="")
    ConflictExtractor._enrich_merge_direction(None, [u])
    md = u.structural_metadata["merge_direction"]
    assert md["kind"] == "modify_delete"
    assert md["deleting_side"] == "replayed"
    assert md["replayed"] == "deleted"
    assert "current" not in md


def test_two_blank_arms_are_still_both_sides_deleted():
    """Both arms blank: whichever base the block had, each side removed
    all of it, and the verdict stands as direction gives it."""
    u = _unit(refined=None, current="", replayed="")
    ConflictExtractor._enrich_merge_direction(None, [u])
    assert u.structural_metadata["merge_direction"]["kind"] == "delete_delete"


def test_a_trimming_keeper_at_its_own_grain_is_left_as_direction_rules():
    """A split sub-unit carries a base of its own. There an arm that
    dropped one of two lines is a deletion direction can see, and the
    shape it rules — both sides removed base content — is not touched."""
    for u in (
        _unit(refined=None, current="", replayed="l5\n", base="l4\nl5\n",
              metadata={"parent_unit_id": "f.c:0:0"}),
        _unit(refined={"current": "", "base": "l4\nl5\n", "replayed": "l5\n"}),
    ):
        ConflictExtractor._enrich_merge_direction(None, [u])
        assert u.structural_metadata["merge_direction"]["kind"] == "delete_delete"


def test_the_cold_cache_reads_the_same_shape():
    """The classifier's feature reads the stash when it is warm and
    classifies live when it is not: the live path says what the stash
    says."""
    from capybase.conflict_extractor import _merge_kind_of
    u = _unit(refined=None, current="", replayed="l5\n")
    assert _merge_kind_of(u) == "modify_delete"
