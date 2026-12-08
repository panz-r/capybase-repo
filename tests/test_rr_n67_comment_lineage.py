"""RR-N-67: same-version lineage collapse in build_comment_ledger.

The ledger's design contract groups a comment across versions ("try to match
against already-seen comments from OTHER versions at the same anchor"), but
the matcher never recorded WHICH version registered a lineage — so two
identical comments inside ONE version (same anchor; with no entities every
comment shares the "" anchor) matched each other at similarity 1.0 and
collapsed into a single lineage_id. The collapsed group made the EARLIER
occurrence invisible to every plan action: apply_comment_plan keys resolved
entries by lineage alone (the later entry overwrites the earlier one), and
the verifier's DUPLICATE_COMMENT check forbids disposing one lineage twice —
a delete the model ordered on the lineage blanked only the LAST occurrence
and the first survived, silently (probe pre-fix: TODO count 1 after a
delete-every-lineage plan).

The fix: the anchor registry carries the registering version and a lineage
is claimed at most once per version — distinct occurrences within one
version are distinct lineages; cross-version grouping is unchanged.
"""

from __future__ import annotations

from capybase.comment_reconciler import (
    build_comment_ledger, select_comment_frontier_with_fast_paths, CommentPlan,
    CommentAction, apply_comment_plan,
)


def _frontier(ledger, **kw):
    return select_comment_frontier_with_fast_paths(ledger, **kw).entries

# The victim fixture: base carries ONE comment; current/replayed/resolved
# carry TWO identical comments sharing the anchor (no entities → anchor ""),
# with the text drifted from base so the lineages enter the frontier.
_BASE = (
    "def f():\n"
    "    # TODO: fix the loader\n"
    "    x = 1\n"
    "    return x\n"
)
_DUP = (
    "def f():\n"
    "    # TODO: fix the parser\n"
    "    x = 1\n"
    "    # TODO: fix the parser\n"
    "    return x\n"
)


def test_rr_n67_same_version_duplicates_get_distinct_lineages():
    """Two identical comments in ONE version must hold DISTINCT lineage_ids
    (pre-fix: both collapsed into LC1 — the earlier occurrence became
    unreachable by any plan action)."""
    ledger = build_comment_ledger(_BASE, _DUP, _DUP, _DUP, "python")
    resolved_ids = {e.lineage_id for e in ledger if e.version == "resolved"}
    assert len(resolved_ids) == 2, (
        f"same-version duplicate comments collapsed into {sorted(resolved_ids)}")
    # The same law holds for every source version too.
    for vname in ("base", "current", "replayed"):
        ids = {e.lineage_id for e in ledger if e.version == vname}
        assert len(ids) == len([e for e in ledger if e.version == vname]), (
            f"version {vname} claims a lineage twice")


def test_rr_n67_delete_reaches_every_collapsed_occurrence():
    """THE harm pin: a plan deleting every frontier lineage blanks BOTH
    occurrences (pre-fix: the by-lineage overwrite kept only the last
    resolved entry and the FIRST comment survived the delete)."""
    ledger = build_comment_ledger(_BASE, _DUP, _DUP, _DUP, "python")
    frontier = _frontier(ledger)
    lids = sorted({e.lineage_id for e in frontier if e.version == "resolved"})
    assert len(lids) == 2, f"expected two resolved lineages, got {lids}"
    plan = CommentPlan(actions=[
        CommentAction(lineage_id=lid, operation="delete",
                      reason_code="STALE_NARRATION", confidence=0.9)
        for lid in lids
    ])
    result, skipped = apply_comment_plan(_DUP, frontier, plan, "python")
    assert skipped == []
    assert "TODO" not in result, (
        "a delete on the collapsed lineage left an occurrence alive:\n" + result)
    assert "x = 1" in result and "return x" in result  # code intact


def test_rr_n67_rewrite_addresses_each_occurrence():
    """The rewrite leg: each occurrence's own span is rewritten (pre-fix the
    earlier occurrence kept its stale text under a rewrite the model ordered
    on the shared lineage)."""
    ledger = build_comment_ledger(_BASE, _DUP, _DUP, _DUP, "python")
    frontier = _frontier(ledger)
    lids = sorted({e.lineage_id for e in frontier if e.version == "resolved"})
    plan = CommentPlan(actions=[
        CommentAction(lineage_id=lid, operation="rewrite",
                      text=f"done {i}", reason_code="BEHAVIOR_CHANGED")
        for i, lid in enumerate(lids)
    ])
    result, _sk = apply_comment_plan(_DUP, frontier, plan, "python")
    assert "TODO" not in result, result
    assert result.count("# done") == 2, result
    assert "x = 1" in result and "return x" in result


def test_rr_n67_one_entry_per_version_per_lineage():
    """The general law (two identical comments in EVERY version): exactly two
    lineages, each holding exactly one entry per version — the report's
    'a single lineage ID must map to at most one comment entry per version'."""
    same = (
        "def f():\n"
        "    # TODO: same\n"
        "    x = 1\n"
        "    # TODO: same\n"
        "    return x\n"
    )
    ledger = build_comment_ledger(same, same, same, same, "python")
    groups: dict[str, list[str]] = {}
    for e in ledger:
        groups.setdefault(e.lineage_id, []).append(e.version)
    assert len(groups) == 2, f"expected 2 lineages, got {sorted(groups)}"
    for lid, versions in groups.items():
        assert sorted(versions) == ["base", "current", "replayed", "resolved"], (
            f"{lid} holds more than one entry for some version: {versions}")


def test_rr_n67_cross_version_grouping_preserved():
    """CONTROL: the fix must not over-split — the SAME logical comment seen
    once in each of the four versions still bridges into ONE lineage (green
    both sides; this is the ledger's founding contract)."""
    one = "def f():\n    # TODO: fix the loader\n    x = 1\n    return x\n"
    ledger = build_comment_ledger(one, one, one, one, "python")
    ids = {e.lineage_id for e in ledger}
    assert len(ids) == 1, f"cross-version comment split into {sorted(ids)}"
    assert len(ledger) == 4


def test_rr_n67_unchanged_duplicates_stay_excluded():
    """CONTROL: two identical comments per version, all four versions
    identical — both lineages are complete and unchanged, so the frontier
    stays EMPTY (no flooding regression; green both sides)."""
    same = (
        "def f():\n"
        "    # TODO: same\n"
        "    x = 1\n"
        "    # TODO: same\n"
        "    return x\n"
    )
    ledger = build_comment_ledger(same, same, same, same, "python")
    assert _frontier(ledger) == []
