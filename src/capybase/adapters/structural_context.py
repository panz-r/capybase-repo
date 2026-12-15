"""Structural context annotation for the LLM prompt.

Separated from :mod:`capybase.adapters.abstract_parser` (consolidation #3) so
the parser/diff computation and the prompt-rendering presentation have distinct
homes. This module is a pure consumer of :class:`StructuralDiff3Way` — it
produces a compact text annotation describing what each side changed, whether
there are structural conflicts, and which units must appear in the merge.

``render_structural_context`` is re-exported through ``abstract_parser`` so
existing ``ap.render_structural_context`` call sites keep working.
"""

from __future__ import annotations

# KIND_MODULE_STMT is a parser constant (lives in abstract_parser). The diff
# types (StructuralDiff3Way, _CHANGE_KIND_*) live in structural_diff. Both
# imports are one-directional; abstract_parser re-exports
# render_structural_context from its bottom (after its own symbols are defined),
# so there is no import-time cycle.
from capybase.adapters.abstract_parser import KIND_MODULE_STMT
from capybase.adapters.structural_diff import (
    StructuralDiff3Way,
    _ALL_CHANGE_KINDS,
    _CHANGE_KIND_ADDED_BOTH,
    _CHANGE_KIND_ADDED_BOTH_CONFLICT,
    _CHANGE_KIND_ADDED_LEFT,
    _CHANGE_KIND_ADDED_RIGHT,
    _CHANGE_KIND_DELETED_BOTH,
    _CHANGE_KIND_DELETED_LEFT,
    _CHANGE_KIND_DELETED_LEFT_CLEAN,
    _CHANGE_KIND_DELETED_RIGHT,
    _CHANGE_KIND_DELETED_RIGHT_CLEAN,
    _CHANGE_KIND_MODIFIED_BOTH,
    _CHANGE_KIND_MODIFIED_LEFT,
    _CHANGE_KIND_MODIFIED_RIGHT,
    _CHANGE_KIND_RENAMED,
    _CHANGE_KIND_UNCHANGED,
)

#: Human-readable labels for change kinds, for the prompt annotation.
_CHANGE_LABELS = {
    _CHANGE_KIND_UNCHANGED: "unchanged",
    _CHANGE_KIND_MODIFIED_LEFT: "MODIFIED by current/upstream",
    _CHANGE_KIND_MODIFIED_RIGHT: "MODIFIED by replayed",
    _CHANGE_KIND_MODIFIED_BOTH: "MODIFIED BY BOTH SIDES",
    _CHANGE_KIND_ADDED_LEFT: "ADDED by current/upstream",
    _CHANGE_KIND_ADDED_RIGHT: "ADDED by replayed",
    _CHANGE_KIND_ADDED_BOTH: "ADDED BY BOTH SIDES",
    _CHANGE_KIND_ADDED_BOTH_CONFLICT: "ADDED BY BOTH SIDES (different bodies)",
    _CHANGE_KIND_DELETED_LEFT: (
        "deleted by current/upstream, MODIFIED by replayed "
        "(delete/modify conflict)"),
    _CHANGE_KIND_DELETED_RIGHT: (
        "deleted by replayed, MODIFIED by current/upstream "
        "(delete/modify conflict)"),
    _CHANGE_KIND_DELETED_LEFT_CLEAN: (
        "CLEANLY deleted by current/upstream (replayed untouched — stays "
        "deleted; do NOT resurrect)"),
    _CHANGE_KIND_DELETED_RIGHT_CLEAN: (
        "CLEANLY deleted by replayed (current/upstream untouched — stays "
        "deleted; do NOT resurrect)"),
    _CHANGE_KIND_DELETED_BOTH: "deleted by both",
    _CHANGE_KIND_RENAMED: "RENAMED",
}
# Enforce that every change kind has a label — adding a kind to
# ``_ALL_CHANGE_KINDS`` without a label here fails loudly at import (the
# parallel-list smell is now an enforced invariant, not a silent drift risk).
assert set(_CHANGE_LABELS) == _ALL_CHANGE_KINDS, (
    f"_CHANGE_LABELS keys {set(_CHANGE_LABELS)!r} != _ALL_CHANGE_KINDS "
    f"{set(_ALL_CHANGE_KINDS)!r} — every change kind needs a label"
)


def _render_import_surface(diff: StructuralDiff3Way, *,
                           shared_introductions: bool = False) -> str:
    """Render the import-surface change block, or "" when no import changed.

    Surveys of structured-merge tools find import handling is the single
    highest-value structural operation: an imports-only merger outperformed
    complex structured tools. The correct merge of imports is almost always the
    UNION of both sides' additions (each side's imports are independently
    needed) minus only genuine removes. This block makes that explicit instead
    of leaving the model to infer it from generic per-unit lines.

    Output shape (only the populated lines appear)::

        Import surface: CURRENT adds json; REPLAYED adds sys — union them
        → merged imports must include: os, json, sys

    A remove by one side is called out separately so the model knows the union
    is NOT always the whole set. Returns "" when no import unit changed (the
    common no-import-conflict case) so the annotation is unchanged there.
    """
    cur_adds: list[str] = []
    rep_adds: list[str] = []
    cur_drops: list[str] = []
    rep_drops: list[str] = []
    # The full set of imports that must survive in the merge: every import
    # present in base, left, or right, minus those a side deliberately removed.
    survivors: list[str] = []
    seen: set[str] = set()

    def remember(name: str) -> None:
        if name and name not in seen and name != "<import>":
            seen.add(name)
            survivors.append(name)

    for a in diff.aligned:
        if a.kind != KIND_MODULE_STMT:
            continue
        ck = a.change_kind
        # RR19-28: an anonymous import's placeholder name never reaches the
        # prompt verbatim — "<import>" reads like broken template output; the
        # label keeps the surface change visible without the leak.
        label = (a.name if a.name and a.name != "<import>"
                 else "unnamed import")
        if ck == _CHANGE_KIND_ADDED_LEFT:
            cur_adds.append(label)
        elif ck == _CHANGE_KIND_ADDED_RIGHT:
            rep_adds.append(label)
        elif ck == _CHANGE_KIND_ADDED_BOTH:
            cur_adds.append(label)
            rep_adds.append(label)
        elif ck == _CHANGE_KIND_ADDED_BOTH_CONFLICT:
            # Both sides added this import with divergent bodies — a conflict,
            # NOT a simple union. Surface it in both lists with a conflict note.
            cur_adds.append(f"{label} (CONFLICT — divergent)")
            rep_adds.append(f"{label} (CONFLICT — divergent)")
        elif ck in (_CHANGE_KIND_DELETED_LEFT,
                    _CHANGE_KIND_DELETED_LEFT_CLEAN):
            # RR-N-18: left IS current (the production call passes
            # (base, current, replayed)) — the old code appended to
            # rep_drops, inverting the branch attribution against the
            # adds mapping in this same loop; and the CLEAN variant (the
            # other side kept the import unchanged — RR-F-38's class)
            # matched no branch at all, fell through to the survivor
            # union below, and resurrected the deleted import as one the
            # merge MUST include.
            cur_drops.append(label)
        elif ck in (_CHANGE_KIND_DELETED_RIGHT,
                    _CHANGE_KIND_DELETED_RIGHT_CLEAN):
            rep_drops.append(label)
        elif ck == _CHANGE_KIND_DELETED_BOTH:
            pass  # removed by both — not a survivor
        elif ck == _CHANGE_KIND_RENAMED:
            # Bug #9b: a renamed import (rare — requires a content fingerprint on
            # the import) is old-name-dropped + new-name-added. Surface it in the
            # change lists so the LLM sees the rename, and remember ONLY the
            # NEW name as a survivor (the old name was renamed away).
            # RR19-28: attribute the rename to the side(s) that MADE it —
            # the one-sided rename (RR-N-74 built the shape: the other
            # side kept the unit under the ORIGINAL name) used to be told
            # to the model as BOTH branches renaming.
            new_name = (a.left.name if a.left else None) or (a.right.name if a.right else None)
            old_name = a.base.name if a.base else a.name
            if new_name and new_name != "<import>":
                if a.left is not None and a.left.name == new_name:
                    cur_adds.append(new_name)
                if a.right is not None and a.right.name == new_name:
                    rep_adds.append(new_name)
            if old_name and old_name != "<import>" and old_name != new_name:
                if a.left is None or a.left.name != old_name:
                    cur_drops.append(old_name)
                if a.right is None or a.right.name != old_name:
                    rep_drops.append(old_name)
            if new_name:
                remember(new_name)
            # RR41-14: the KEEPER's old-name import is a survivor too —
            # present in base and still carried (possibly modified) by
            # a side that did NOT take the rename: remembering only the
            # new name told the model the merge needs the old-name
            # import DROPPED, silently losing the keeper's additions
            # (the union contract: every import present in base, left,
            # or right, minus those a side deliberately removed)
            if old_name and old_name != "<import>" and old_name != new_name \
                    and ((a.left is not None and a.left.name == old_name)
                         or (a.right is not None
                             and a.right.name == old_name)):
                remember(old_name)
            continue  # already handled survivors above; skip the generic remember
        # Track survivors (union of all sides' present imports). A
        # ``deleted_both`` import (present in base, absent from BOTH
        # sides) is NOT a survivor — both sides deliberately removed it.
        # Remembering it would tell the model the merge "must include"
        # it, resurrecting a deliberately-deleted import. RR-N-18: the
        # CLEAN one-sided deletions join it — deleted cleanly means git
        # applies the deletion and the unit must NOT survive (the
        # keeping-side-survives doctrine belongs to the NON-clean
        # modify/delete shape, which keeps its base-presence remember).
        if ck in (_CHANGE_KIND_DELETED_BOTH,
                  _CHANGE_KIND_DELETED_LEFT_CLEAN,
                  _CHANGE_KIND_DELETED_RIGHT_CLEAN):
            continue
        if any(side is not None for side in (a.base, a.left, a.right)):
            remember(a.name)

    if not cur_adds and not rep_adds and not cur_drops and not rep_drops:
        return ""  # no import-surface change — leave the annotation unchanged

    parts: list[str] = []
    if cur_adds:
        parts.append(f"CURRENT adds {', '.join(cur_adds)}")
    if rep_adds:
        parts.append(f"REPLAYED adds {', '.join(rep_adds)}")
    if cur_drops:
        parts.append(f"CURRENT removes {', '.join(cur_drops)}")
    if rep_drops:
        parts.append(f"REPLAYED removes {', '.join(rep_drops)}")
    head = "Import surface: " + "; ".join(parts)
    # When both sides only ADD imports (no conflicts), the merge rule is
    # unambiguous: union. But if any import is a divergent conflict, don't
    # emit the "union them" suffix — it contradicts the conflict annotation.
    has_conflict = any(
        "(CONFLICT" in s for s in cur_adds + rep_adds
    )
    if not cur_drops and not rep_drops and (cur_adds or rep_adds) and not has_conflict:
        # The additions are additive only where they introduce nothing in
        # common. Two defines that chose the same number are not: say what
        # to keep, and let the shared-introductions fact say the rest.
        head += (" — keep every side's adds (they introduce a token in "
                 "common: see SHARED INTRODUCTIONS)" if shared_introductions
                 else " — union them (imports are additive; keep every side's adds)")
    out = [head]
    if survivors:
        out.append(f"→ merged imports must include: {', '.join(survivors)}")
    return "\n".join(out)



def render_structural_context(
    diff: StructuralDiff3Way,
    conflict_span: tuple[int, int] | None = None,
    enclosing_symbol: str | None = None,
    *,
    shared_introductions: bool = False,
) -> str:
    """Render a structural context annotation block for the LLM prompt.

    Produces a compact summary of the 3-way structural alignment: which units
    exist, what each side changed, whether there are structural conflicts (both
    sides modified the same unit), and which units must appear in the merge.
    Omitted (returns "") when the diff has no useful signal (e.g. single-unit
    files with no changes). ``conflict_span`` optionally annotates which unit
    the conflict markers fall inside.

    This directly addresses the "dropped replayed side" failure mode: the model
    sees unit boundaries and required outputs explicitly before generating.
    Returns ``""`` on a ``None`` diff (the structural analysis declined).
    """
    if diff is None:
        return ""
    lines: list[str] = []
    # Only show units that changed (not unchanged) — the model doesn't need to
    # see a list of everything that stayed the same.
    changed = [a for a in diff.aligned if a.change_kind != _CHANGE_KIND_UNCHANGED]
    if not changed:
        return ""  # no structural signal — nothing changed at the entity level

    lang_label = diff.language or diff.family
    lines.append(f"STRUCTURAL CONTEXT (language-family: {lang_label}/{diff.family}):")

    # Base structure overview (compact) — imports are summarized in their own
    # dedicated block below, so exclude them here to avoid double-listing.
    base_summary = ", ".join(
        f"[{u.kind.upper()}] {u.name} lines {u.span[0]+1}-{u.span[1]+1}"
        for u in diff.base_units
        if u.name and not u.is_container_scope and u.kind != KIND_MODULE_STMT
    )
    if base_summary:
        lines.append(f"Base structure: {base_summary}")

    # Import-surface block "imports-only tool outperformed complex
    # structured tools — import conflict handling is the single highest-value
    # structural operation"). Imports are the one unit kind where the correct
    # merge is almost always the UNION of both sides' adds minus genuine removes;
    # make that instruction explicit instead of leaving the model to infer it
    # from a generic "[MODULE_STMT] json: ADDED" line. Emits only when at least
    # one import unit changed.
    import_block = _render_import_surface(
        diff, shared_introductions=shared_introductions)
    if import_block:
        lines.append(import_block)

    # Per-unit change summary — skip imports (already handled above) so the
    # entity changes read as the code changes they are, not import noise.
    for a in changed:
        if a.kind == KIND_MODULE_STMT:
            continue
        label = _CHANGE_LABELS.get(a.change_kind, a.change_kind)
        # For added_both_conflict, show both sides' names (a divergent rename
        # conflict has two distinct names the LLM must reconcile).
        if a.change_kind == _CHANGE_KIND_ADDED_BOTH_CONFLICT and a.left and a.right and a.left.name != a.right.name:
            lines.append(f"  {a.kind.upper()} {a.left.name} / {a.right.name}: {label}")
        else:
            lines.append(f"  {a.kind.upper()} {a.name}: {label}")

    # Structural conflicts: units both sides modified OR both added with divergent
    # bodies. The summary counts each kind by name: ADDED_BOTH_CONFLICT is
    # "added by both sides (different bodies)", MODIFIED_BOTH is "modified by
    # both sides", a one-sided rename of a unit the other side modified is
    # "renamed by one side, modified by the other", named old->new. Collapsing a MIXED set to one of the two labels (the prior
    # code's all-added test) brought back the lumping this block was written
    # to stop — one modified unit in the set described an addition conflict as
    # a modification, one line below the per-unit lines that said "added".
    conflicts = diff.structural_conflicts
    if conflicts:
        names = ", ".join(
            f"{c.left.name}/{c.right.name}"
            if c.change_kind == _CHANGE_KIND_ADDED_BOTH_CONFLICT and c.left and c.right and c.left.name != c.right.name
            else (f"{c.base.name}->{c.name}"
                  if c.change_kind == _CHANGE_KIND_RENAMED
                  and c.base is not None
                  else c.name)
            for c in conflicts
        )
        _added = sum(
            1 for c in conflicts
            if c.change_kind == _CHANGE_KIND_ADDED_BOTH_CONFLICT)
        _renamed = sum(
            1 for c in conflicts
            if c.change_kind == _CHANGE_KIND_RENAMED)
        _modified = len(conflicts) - _added - _renamed
        kind_parts = []
        if _modified:
            kind_parts.append(f"{_modified} modified by both sides")
        if _added:
            kind_parts.append(
                f"{_added} added by both sides (different bodies)")
        if _renamed:
            # Its own label: the two sides touched one unit, but neither
            # modified the other's name — the new name carries the rename,
            # the old one the other side's edit.
            kind_parts.append(
                f"{_renamed} renamed by one side, modified by the other")
        lines.append(
            f"Structural conflicts: {', '.join(kind_parts)} ({names}) — "
            "synthesize both changes."
        )
    elif not diff.delete_modify_conflicts:
        # No unit is modified by both — but the outline cannot see two
        # additions that chose the same token, and "independently" is the
        # one word that is wrong for them.
        lines.append(
            "Structural conflicts: NONE in the outline (modifications are in "
            "separate units) — preserve each side's changes, consistently "
            "where they introduce a token in common (see SHARED INTRODUCTIONS)."
            if shared_introductions else
            "Structural conflicts: NONE (modifications are in separate units) — "
            "preserve each side's changes independently."
        )
    # TRIAL-R41 fix 7: modify/delete units are conflicts with two possible
    # outcomes — named here, never under "Required" (tikv-0015's prompt
    # ordered the functions upstream had MOVED to another module kept).
    dm = diff.delete_modify_conflicts
    if dm:
        names = ", ".join(a.name for a in dm if a.name)
        lines.append(
            f"Delete/modify conflicts: {len(dm)} unit(s) ({names}) — one "
            "side deleted each, the other modified it. Keep the modified "
            "version unless the deletion supersedes it (the deleting side "
            "moved, replaced, or retired that code).")

    # Required units.
    required = diff.required_units
    if required:
        lines.append(f"Required: preserve these units in the merged output: {', '.join(required)}")

    # Span annotation: which unit does the conflict fall inside?
    # RR24-21: the COORDINATE search is a fallback, not the primary
    # path — conflict_span is WORKTREE coordinates while every
    # unit's span is in its own side's file coordinates (base_units
    # in the FULL base file, aligned sides in their fragments), so
    # any shift above the conflict made the anchor name the WRONG
    # unit (probe pre-fix: a conflict inside authenticate, 6 pad
    # lines up, annotated process_request — actively misleading
    # orientation). The extractor's enclosing_symbol is computed IN
    # the worktree (ground-truth coordinates); when the caller
    # supplies it, the annotation resolves the KIND by NAME across
    # the diff's units and never consults the mismatched spans.
    if enclosing_symbol:
        kind = None
        pools = [diff.base_units]
        pools += [u for a in diff.aligned
                  for u in (a.left, a.right, a.base) if u is not None]
        for pool in pools:
            for u in pool:
                if u.name == enclosing_symbol:
                    kind = u.kind
                    break
            if kind:
                break
        lines.append(
            f"This conflict is inside: "
            f"{(kind or 'symbol').upper()} {enclosing_symbol}")
    elif conflict_span is not None:
        # The legacy coordinate search — valid only when the sides'
        # coordinate spaces align with the worktree (no shift above
        # the conflict); kept for callers without a symbol.
        anchor = conflict_span[0]
        enclosing = None
        for u in diff.base_units:
            if u.span[0] <= anchor <= u.span[1]:
                if enclosing is None or (u.span[0] >= enclosing.span[0] and u.span[1] <= enclosing.span[1]):
                    enclosing = u
        if enclosing and enclosing.name:
            lines.append(f"This conflict is inside: {enclosing.kind.upper()} {enclosing.name}")

    return "\n".join(lines)
