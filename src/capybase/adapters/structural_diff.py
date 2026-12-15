"""3-way structural diff (phase 3).

Separated from :mod:`capybase.adapters.abstract_parser` (consolidation #3) so
the parser/IR and the 3-way diff computation have distinct homes. This module
is a pure consumer of the parser's :class:`StructuralUnit` / :class:`FileIR` —
it aligns units across base/left/right by ``(kind, name)``, classifies each
alignment (``modified_both``, ``added_left``, etc.), and detects renames via
body-fingerprint matching.

The diff types (``AlignedUnit``, ``StructuralDiff3Way``, the ``_CHANGE_KIND_*``
constants) are re-exported through ``abstract_parser`` so existing
``ap.compute_structural_diff_3way`` / ``ap.StructuralDiff3Way`` / ``ap._CHANGE_KIND_*``
call sites keep working unchanged.
"""

from __future__ import annotations

from dataclasses import dataclass

from capybase.adapters.abstract_parser import (
    KIND_MODULE_STMT,
    KIND_UNKNOWN,
    StructuralUnit,
    _fingerprint_has_content,
    body_is_substantial,
    all_units_flat,
    has_duplicate_identities,
    parse_file,
)


# ---------------------------------------------------------------------------
# Aligned unit + change-kind vocabulary
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class AlignedUnit:
    """One unit aligned across the three versions (base/left/right).

    Each field is the :class:`StructuralUnit` from that version, or ``None``
    when absent. ``change_kind`` classifies the alignment for the LLM prompt.

    ``keeper`` (RR39-07): on an ``added_both_conflict`` that REPLACED a
    one-sided RENAMED entry, the other side's kept+modified unit under the
    ORIGINAL name — the modification survives the merge and must stay in
    every prompt signal (``required_units`` includes it).
    """
    base: StructuralUnit | None
    left: StructuralUnit | None
    right: StructuralUnit | None
    change_kind: str  # see _CHANGE_KIND_* constants below
    keeper: StructuralUnit | None = None

    @property
    def name(self) -> str:
        """The best available name for this aligned unit (for display)."""
        # RR-N-74: a RENAMED entry names the RENAMING side's unit — the
        # side whose name differs from base. The keeper side may carry the
        # base's OLD name (it kept and modified the unit under the original
        # name), and the left-first preference would shadow the new name
        # with it — demanding the stale symbol in required_units (the same
        # duplicate-symbol harm the leak fix removes, one mirror over).
        if self.change_kind == _CHANGE_KIND_RENAMED and self.base is not None:
            for u in (self.left, self.right):
                if u is not None and u.name and u.name != self.base.name:
                    return u.name
        for u in (self.left, self.right, self.base):
            if u is not None and u.name:
                return u.name
        return "<anon>"

    @property
    def kind(self) -> str:
        """The best available kind for this aligned unit."""
        for u in (self.left, self.right, self.base):
            if u is not None:
                return u.kind
        return KIND_UNKNOWN


_CHANGE_KIND_UNCHANGED = "unchanged"
_CHANGE_KIND_MODIFIED_LEFT = "modified_left"
_CHANGE_KIND_MODIFIED_RIGHT = "modified_right"
_CHANGE_KIND_MODIFIED_BOTH = "modified_both"
_CHANGE_KIND_ADDED_LEFT = "added_left"
_CHANGE_KIND_ADDED_RIGHT = "added_right"
_CHANGE_KIND_ADDED_BOTH = "added_both"
#: Both sides added a unit of the same name with DIFFERENT bodies — a genuine
#: conflict (each side's addition is incompatible). Distinct from
#: ``added_both`` (identical bodies, an agreed addition). Fix #7.
_CHANGE_KIND_ADDED_BOTH_CONFLICT = "added_both_conflict"
_CHANGE_KIND_DELETED_LEFT = "deleted_left"
_CHANGE_KIND_DELETED_RIGHT = "deleted_right"
#: RR-F-38: a CLEAN one-sided deletion — one side deleted the unit, the
#: other side kept it UNCHANGED (``_bodies_differ(base, keeper)`` false).
#: Git applies the deletion cleanly, so the unit does NOT survive the
#: merge and MUST NOT be required (the pre-fix UNCHANGED classification
#: hid the deletion from the change list while ``required_units`` — which
#: includes UNCHANGED — demanded the deleted unit appear, instructing the
#: LLM to resurrect deleted code). Distinct from plain ``deleted_*``
#: (the keeper MODIFIED it — a modify/delete CONFLICT, named by
#: ``delete_modify_conflicts`` for the model to decide; TRIAL-R41 fix 7
#: removed it from ``required_units``, where "required" claimed an
#: outcome git itself does not decide — RR42-31).
_CHANGE_KIND_DELETED_LEFT_CLEAN = "deleted_left_clean"
_CHANGE_KIND_DELETED_RIGHT_CLEAN = "deleted_right_clean"
_CHANGE_KIND_DELETED_BOTH = "deleted_both"
_CHANGE_KIND_RENAMED = "renamed"

#: All change kinds. The single source of truth — ``required_units`` and
#: ``structural_conflicts`` derive from this (and ``_CHANGE_LABELS`` in
#: structural_context asserts its keys match), so adding a new kind is a
#: one-line append here, not a parallel-list edit in three places.
_ALL_CHANGE_KINDS = frozenset({
    _CHANGE_KIND_UNCHANGED,
    _CHANGE_KIND_MODIFIED_LEFT,
    _CHANGE_KIND_MODIFIED_RIGHT,
    _CHANGE_KIND_MODIFIED_BOTH,
    _CHANGE_KIND_ADDED_LEFT,
    _CHANGE_KIND_ADDED_RIGHT,
    _CHANGE_KIND_ADDED_BOTH,
    _CHANGE_KIND_ADDED_BOTH_CONFLICT,
    _CHANGE_KIND_DELETED_LEFT,
    _CHANGE_KIND_DELETED_RIGHT,
    _CHANGE_KIND_DELETED_LEFT_CLEAN,
    _CHANGE_KIND_DELETED_RIGHT_CLEAN,
    _CHANGE_KIND_DELETED_BOTH,
    _CHANGE_KIND_RENAMED,
})
#: Change kinds whose unit SURVIVES in the merge. ``deleted_both`` (both
#: sides removed it) and the RR-F-38 CLEAN one-sided deletions (git
#: applies the deletion cleanly; the keeper never touched the unit) are
#: the cases where the unit is truly gone. Drives
#: ``StructuralDiff3Way.required_units``.
_SURVIVING_CHANGE_KINDS = _ALL_CHANGE_KINDS - {
    _CHANGE_KIND_DELETED_BOTH,
    _CHANGE_KIND_DELETED_LEFT_CLEAN,
    _CHANGE_KIND_DELETED_RIGHT_CLEAN,
}
#: TRIAL-R41 fix 7: modify/delete — one side deleted the unit, the other
#: MODIFIED it. Git reports these as conflicts, and either outcome can be
#: right: tikv-0015's upstream deleted the functions because it MOVED them
#: into a new module, and the human took the deletion. They are named as
#: conflicts for the model to decide, never listed as required.
_DELETE_MODIFY_KINDS = frozenset({_CHANGE_KIND_DELETED_LEFT,
                                  _CHANGE_KIND_DELETED_RIGHT})
#: Change kinds that count as a structural conflict (both sides touched the
#: same unit, or both added the same name with incompatible bodies). Drives
#: ``StructuralDiff3Way.structural_conflicts``. A RENAMED alignment counts
#: by its shape, not by its kind: :func:`_rename_modify_conflict`.
_CONFLICT_CHANGE_KINDS = frozenset({_CHANGE_KIND_MODIFIED_BOTH, _CHANGE_KIND_ADDED_BOTH_CONFLICT})


def _rename_modify_conflict(a: "AlignedUnit") -> bool:
    """A one-sided rename of a unit the other side MODIFIED: exactly one
    leg carries a name that differs from base, and the leg opposite it
    differs from base in its body. The two changes touch one unit, and
    git reports the shape as a conflict. A rename the other side left
    alone, and a rename both sides made, are not this shape."""
    if a.change_kind != _CHANGE_KIND_RENAMED or a.base is None:
        return False
    renaming = [u for u in (a.left, a.right)
                if u is not None and u.name != a.base.name]
    if len(renaming) != 1:
        return False
    other = a.right if renaming[0] is a.left else a.left
    return other is not None and _bodies_differ(a.base, other)


@dataclass(frozen=True)
class StructuralDiff3Way:
    """3-way alignment of a file's structural units across base/left/right.

    ``aligned`` is the list of :class:`AlignedUnit` entries, each carrying the
    base/left/right unit (or None) and a ``change_kind`` classification. This is
    the data structure the structural context annotation (Improvement #6) is
    built from — it tells the model "both sides modified the same function" or
    "left added a unit, right added a different unit" (no structural conflict).
    """
    base_units: list[StructuralUnit]
    left_units: list[StructuralUnit]
    right_units: list[StructuralUnit]
    aligned: list[AlignedUnit]
    family: str
    language: str | None = None

    @property
    def structural_conflicts(self) -> list[AlignedUnit]:
        """Alignments where BOTH sides modified the SAME unit, both sides
        added the same name with conflicting bodies, or one side renamed
        the unit the other side modified (potential conflict)."""
        return [
            a for a in self.aligned
            if a.change_kind in _CONFLICT_CHANGE_KINDS
            or _rename_modify_conflict(a)
        ]

    @property
    def delete_modify_conflicts(self) -> list["AlignedUnit"]:
        """Alignments where one side deleted the unit and the other
        modified it (TRIAL-R41 fix 7)."""
        return [a for a in self.aligned
                if a.change_kind in _DELETE_MODIFY_KINDS
                and a.kind != KIND_MODULE_STMT]

    @property
    def required_units(self) -> list[str]:
        """Names of units that must appear in the merged output (deduplicated).

        EXCLUDES ``deleted_left`` / ``deleted_right`` (TRIAL-R41 fix 7;
        RR42-31 corrected this docstring): one side deleted the unit and
        the OTHER modified it — a modify/delete CONFLICT, named by
        :attr:`delete_modify_conflicts` for the model to decide. Listing
        them as required claimed an outcome git itself does not decide
        and ordered tikv-0015's moved functions resurrected. Also absent:
        ``deleted_both`` (both sides removed it) and the RR-F-38 CLEAN
        one-sided deletions (``deleted_left_clean`` /
        ``deleted_right_clean``: the keeper never touched the unit, so git
        applies the deletion cleanly and the unit is gone).

        For ``added_both_conflict``, BOTH the left and right names are emitted
        (a divergent-name rename conflict has two distinct surviving names).
        Deduplicated to avoid listing the same name twice.
        """
        names: list[str] = []
        for a in self.aligned:
            if a.change_kind not in _SURVIVING_CHANGE_KINDS:
                continue
            if a.change_kind in _DELETE_MODIFY_KINDS:
                # TRIAL-R41 fix 7: a modify/delete is a CONFLICT, named by
                # delete_modify_conflicts — "required" claimed an outcome
                # (the keeper's version) git itself does not decide
                continue
            # Skip imports (MODULE_STMT) — they have their own Import-surface
            # block in the rendered context, not the Required-units list.
            if a.kind == KIND_MODULE_STMT:
                continue
            if a.change_kind == _CHANGE_KIND_ADDED_BOTH_CONFLICT:
                # Both sides' names survive (divergent rename targets) —
                # and the KEEPER's name too (RR39-07): the side that
                # kept+modified the unit under the original name; its
                # version survives the merge exactly as a deleted_left/
                # deleted_right keeper's does.
                for side in (a.left, a.right, a.keeper):
                    if side is not None and side.name and side.name != "<anon>":
                        names.append(side.name)
            elif a.name and a.name != "<anon>":
                names.append(a.name)
        return list(dict.fromkeys(names))


# ---------------------------------------------------------------------------
# Body comparison (change-detection, NOT rename-detection)
# ---------------------------------------------------------------------------


def _normalize_body_ws_only(text: str, *, lang: str | None = None) -> str:
    """Whitespace-collapse ONLY — nothing else is touched.

    Used by :func:`_bodies_differ` for change detection: a string-value change
    (``return 'hi'`` vs ``return 'bye'``) IS a real body change for merge
    purposes, so string content is preserved; and (RR24-07) comments are
    preserved VERBATIM too — an added ``# note`` or ``// note`` line is a real
    change: git's 3-way merge conflicts on a modify/delete even when the
    keeping side touched only comments, so classifying that CLEAN both
    mispredicted git and silently discarded the keeping side's edit. Only
    whitespace is normalized so reformatting doesn't register as a change.

    ``lang`` no longer affects the result — the per-language comment
    filtering it configured was the RR24-07 disease; the parameter is
    kept for call-site compatibility (and the round-7 attribute law it
    guarded is subsumed: NOTHING is filtered now, so no language's
    attribute/macro lines can be dropped).
    """
    if not text:
        return ""
    # RR24-07: collapse whitespace across lines; comment and string
    # content rides verbatim (change detection is comment-sensitive).
    return " ".join(text.split())


def _bodies_differ(a: StructuralUnit, b: StructuralUnit, *, lang: str | None = None) -> bool:
    """True if two units' bodies differ.

    Uses a whitespace-normalized comparison that preserves string-literal
    content (unlike the body fingerprint, which blanks strings for rename
    matching). This ensures a string-value edit registers as a real change.
    """
    return _normalize_body_ws_only(a.body, lang=lang) != _normalize_body_ws_only(b.body, lang=lang)


# ---------------------------------------------------------------------------
# Alignment + classification
# ---------------------------------------------------------------------------


def compute_structural_diff_3way(
    base: str, left: str, right: str, language: str | None = None,
) -> StructuralDiff3Way | None:
    """Compute a 3-way structural alignment across base/left/right source texts.

    Parses each version into a :class:`FileIR`, flattens to top-level units, and
    aligns by ``(kind, name)`` with fingerprint fallback for rename detection.
    Each alignment is classified (``modified_both``, ``added_left``, etc.) to
    drive the structural context annotation. Returns ``None`` when parsing fails
    or the language has no family mapping.
    """
    ir_base = parse_file(base, language=language)
    ir_left = parse_file(left, language=language)
    ir_right = parse_file(right, language=language)
    if ir_base is None or ir_left is None or ir_right is None:
        return None
    # A structural annotation built from a minified/garbage parse (confidence
    # 0.0) is worse than no annotation — it would feed the LLM empty/wrong
    # structure as authoritative. Decline when any side is untrustworthy.
    if ir_base.parse_confidence == 0.0 or ir_left.parse_confidence == 0.0 \
            or ir_right.parse_confidence == 0.0:
        return None
    family = ir_base.family
    # Flatten to include nested children (methods inside classes/impls) so the
    # alignment operates at the entity level the LLM merges at — not just
    # top-level containers. Container-scope units (impl/mod) are skipped but
    # their children are walked (mirrors all_units_flat).
    base_units = all_units_flat(ir_base)
    left_units = all_units_flat(ir_left)
    right_units = all_units_flat(ir_right)

    # Decline on duplicate identities: two units sharing an identity
    # (e.g. Java/C++/Python method overloads, re-definitions) would collide
    # silently in the identity-keyed dicts below, dropping all but one — a
    # missed-conflict data-loss bug. Decline so the caller escalates to the LLM.
    # MODULE_STMT is exempt: a repeated import is legal source (an
    # include-guarded header carries the same #include twice), and module
    # statements are not definition-typed entities — every other consumer of
    # the unit walk excludes them; only definitions lose data when an
    # identity collapses.
    if (
        has_duplicate_identities(
            [u for u in base_units if u.kind != KIND_MODULE_STMT])
        or has_duplicate_identities(
            [u for u in left_units if u.kind != KIND_MODULE_STMT])
        or has_duplicate_identities(
            [u for u in right_units if u.kind != KIND_MODULE_STMT])
    ):
        return None

    # Index by identity (kind, name) for O(1) lookup.
    base_by_id = {u.identity: u for u in base_units}
    left_by_id = {u.identity: u for u in left_units}
    right_by_id = {u.identity: u for u in right_units}

    # Collect all identities across the three versions, preserving source order
    # (base first, then left additions, then right additions).
    seen: set[tuple[str, str]] = set()
    ordered: list[tuple[str, str]] = []
    for u in base_units:
        if u.identity not in seen:
            seen.add(u.identity)
            ordered.append(u.identity)
    for u in left_units:
        if u.identity not in seen:
            seen.add(u.identity)
            ordered.append(u.identity)
    for u in right_units:
        if u.identity not in seen:
            seen.add(u.identity)
            ordered.append(u.identity)

    aligned: list[AlignedUnit] = []
    for ident in ordered:
        b = base_by_id.get(ident)
        l = left_by_id.get(ident)
        r = right_by_id.get(ident)
        kind = _classify_alignment(b, l, r, lang=language)
        aligned.append(AlignedUnit(base=b, left=l, right=r, change_kind=kind))

    # Rename detection: left or right units not matched by identity but with a
    # matching body fingerprint to a base unit. This is a secondary pass — the
    # identity-matched alignments are already done; here we pair unmatched units.
    _detect_renames(base_units, left_units, right_units, aligned, lang=language)

    return StructuralDiff3Way(
        base_units=base_units,
        left_units=left_units,
        right_units=right_units,
        aligned=aligned,
        family=family,
        language=language,
    )


def _classify_alignment(
    base: StructuralUnit | None,
    left: StructuralUnit | None,
    right: StructuralUnit | None,
    *,
    lang: str | None = None,
) -> str:
    """Classify a 3-way alignment into a change-kind label."""
    has_b = base is not None
    has_l = left is not None
    has_r = right is not None

    if has_b and has_l and has_r:
        l_changed = _bodies_differ(base, left, lang=lang)
        r_changed = _bodies_differ(base, right, lang=lang)
        if l_changed and r_changed:
            # True convergence: both sides made the IDENTICAL change to the same
            # body. That's an AGREED change, not a conflict (mirrors the
            # ADDED_BOTH vs ADDED_BOTH_CONFLICT distinction for adds). Without
            # this, a converged fix was flagged MODIFIED_BOTH — a structural
            # conflict — mis-leading the model to "synthesize" an already-agreed
            # change.
            if not _bodies_differ(left, right, lang=lang):
                return _CHANGE_KIND_MODIFIED_LEFT  # agreed change; take either side
            return _CHANGE_KIND_MODIFIED_BOTH
        if l_changed:
            return _CHANGE_KIND_MODIFIED_LEFT
        if r_changed:
            return _CHANGE_KIND_MODIFIED_RIGHT
        return _CHANGE_KIND_UNCHANGED
    if not has_b and has_l and has_r:
        # Both sides added a unit of this name. Sub-classify: identical bodies
        # = an agreed addition (not a conflict); differing bodies = a genuine
        # conflict (previously both were ``added_both`` and neither was flagged
        # as a structural conflict, silently missing the clash).
        if _bodies_differ(left, right, lang=lang):
            return _CHANGE_KIND_ADDED_BOTH_CONFLICT
        return _CHANGE_KIND_ADDED_BOTH
    if not has_b and has_l and not has_r:
        return _CHANGE_KIND_ADDED_LEFT
    if not has_b and not has_l and has_r:
        return _CHANGE_KIND_ADDED_RIGHT
    if has_b and not has_l and not has_r:
        return _CHANGE_KIND_DELETED_BOTH
    if has_b and not has_l and has_r:
        # Deleted by left, present in right (and base). Right MODIFIED it
        # → a modify/delete CONFLICT (DELETED_LEFT — named by
        # delete_modify_conflicts for the model to decide, never required:
        # TRIAL-R41 fix 7, comment corrected by RR42-31). Right kept it
        # UNCHANGED → a CLEAN one-sided deletion: git applies the deletion
        # cleanly, the unit does NOT survive, and requiring it resurrects
        # deleted code (the RR-F-38 class: the prompt demanded the deleted
        # unit appear).
        if _bodies_differ(base, right, lang=lang):
            return _CHANGE_KIND_DELETED_LEFT
        return _CHANGE_KIND_DELETED_LEFT_CLEAN
    if has_b and has_l and not has_r:
        # Mirror: deleted by right; left kept it unchanged → clean.
        if _bodies_differ(base, left, lang=lang):
            return _CHANGE_KIND_DELETED_RIGHT
        return _CHANGE_KIND_DELETED_RIGHT_CLEAN
    return _CHANGE_KIND_UNCHANGED


# ---------------------------------------------------------------------------
# 3-way rename detection (body-fingerprint keyed)
# ---------------------------------------------------------------------------


def _detect_renames(
    base_units: list[StructuralUnit],
    left_units: list[StructuralUnit],
    right_units: list[StructuralUnit],
    aligned: list[AlignedUnit],
    *,
    lang: str | None = None,
) -> None:
    """Detect renamed units via body-fingerprint matching and re-pair them.

    A unit classified as ``added_*`` (no base counterpart by identity) whose body
    fingerprint matches a ``deleted_*`` base unit is a rename — the identity pass
    saw the new name as a pure addition and the old name as a deletion, but the
    bodies match, so it's really a rename. This re-pairs those alignments into
    ``RENAMED`` entries (mutating ``aligned`` in place: the stale added/deleted
    entries are removed and the rename entry appended).

    Conservative — pairs only on exact body-fingerprint match (the header-stripped
    digest), so a rename + heavy body edit won't pair (stays added+removed, safe).

    The body fingerprint is the hash of :func:`entity_body_content` (the canonical
    rename signal, consolidation #2), so this 3-way pairing is consistent with the
    2-way :func:`detect_renames_2way` the resolver and ``semantic_diff`` share —
    fingerprint equality ⟺ body-content equality. This version keys on the
    precomputed digest (cheaper: fingerprints are baked into the units at parse
    time) and applies a 3-way-specific "deleted by BOTH sides" constraint that the
    2-way core doesn't have, so it is kept as a distinct 3-way entry point rather
    than forced through the 2-way signature.

    CONSISTENCY CONTRACT: the shared guards (identity_matched_side_ids,
    consumed_base_ids/consumed_side_ids, dup-bodied candidate iteration,
    substantial-body via _fingerprint_has_content) MIRROR the 2-way core's guards.
    A fix to one MUST be ported to the other; the test
    ``test_3way_and_2way_rename_cores_agree`` enforces this by running both on the
    same inputs and asserting the per-side rename pairings match.
    """
    # Index DELETED base units by body fingerprint. A base unit is a rename
    # candidate only when it's gone from the side in question (classified as a
    # deletion), NOT when it's identity-matched (present under its original name).
    # Skip content-less bodies: distinct empty bodies share ``l0``.
    base_by_fp: dict[str, list[StructuralUnit]] = {}
    for u in base_units:
        if _fingerprint_has_content(u.fingerprint):
            # Collect ALL base units sharing a fingerprint (duplicate bodies).
            # _try_pair_side iterates to find a deleted, unconsumed one, so a
            # rename of ANY dup-bodied base is found — not just the first.
            base_by_fp.setdefault(u.fingerprint, []).append(u)

    # Base identities deleted by EACH side (no side entry under the original
    # name on that side). A base unit is a rename candidate for a side when it's
    # gone from THAT side — NOT necessarily from both. A 1-way rename (left
    # renames foo->bar while right keeps+modifies foo) must pair on the left:
    # requiring deletion-by-both missed the rename entirely, reporting it as a
    # benign deleted_left + added_left with no conflict (and risking a duplicate
    # emission of the old name alongside the new).
    #
    # REFINEMENT: a base deleted from side X is a rename candidate for side X
    # only if the OTHER side did NOT keep it UNCHANGED. If the other side
    # identity-matched it with the same body (unchanged), the "rename" is really
    # an addition (a copy that happens to share the body) — pairing it would
    # wrongly consume the kept-original and drop the real addition. If the other
    # side MODIFIED or also deleted it, the rename-vs-edit / rename-vs-rename
    # conflict is genuine and must surface.
    deleted_left_ids = {
        a.base.identity for a in aligned
        if a.base is not None and a.left is None
        and a.change_kind not in (
            _CHANGE_KIND_UNCHANGED,
            _CHANGE_KIND_DELETED_LEFT_CLEAN,
            _CHANGE_KIND_DELETED_RIGHT_CLEAN,
        )
    }
    deleted_right_ids = {
        a.base.identity for a in aligned
        if a.base is not None and a.right is None
        and a.change_kind not in (
            _CHANGE_KIND_UNCHANGED,
            _CHANGE_KIND_DELETED_LEFT_CLEAN,
            _CHANGE_KIND_DELETED_RIGHT_CLEAN,
        )
    }

    # Rename candidates on each side: units classified as added (no base) whose
    # fingerprint matches a deleted base unit. Pair them and remove the stale
    # added/deleted alignments, replacing with a RENAMED entry.
    consumed_base_ids: set = set()
    consumed_side_ids: set = set()
    new_entries: list[AlignedUnit] = []
    indices_to_drop: set[int] = set()
    # Track which base each side renamed, and to what new identity — so a
    # both-sides rename to DIFFERENT names (left foo->bar, right foo->baz) can
    # be surfaced as a conflict rather than silently leaving the second as a
    # plain addition.
    rename_by_base: dict = {}  # base_id -> (new_identity, side_unit, side)

    def _try_pair_side(side_unit: StructuralUnit, side: str) -> None:
        nonlocal new_entries
        if side_unit.identity in consumed_side_ids:
            return
        # A side unit already identity-matched to a base (same name) is NOT a
        # rename candidate — it's a genuine modify/unchanged, even if its body
        # fingerprint coincidentally matches another base unit (duplicate bodies).
        if side_unit.identity in identity_matched_side_ids:
            return
        if not _fingerprint_has_content(side_unit.fingerprint):
            return
        # RR37-20: the mirror contract's own threshold — "any digest"
        # accepted stub bodies the 2-way core rejects, converting a
        # modify/delete into RENAMED at the boundary
        if not body_is_substantial(side_unit.body, lang):
            return
        base_match = base_by_fp.get(side_unit.fingerprint)
        if not base_match:
            return
        # Iterate the dup-bodied candidates to find a deleted, unconsumed one.
        # This finds a rename of ANY base sharing the fingerprint — not just the
        # first. When all candidates are consumed by the OTHER side, check for a
        # cross-side conflict (same base, different new name on each side).
        chosen: StructuralUnit | None = None
        conflict_base: StructuralUnit | None = None
        for cand in base_match:
            if cand.identity in consumed_base_ids:
                # Already consumed — remember it for the cross-side-conflict
                # check (below) if no fresh candidate is found.
                if conflict_base is None:
                    prior = rename_by_base.get(cand.identity)
                    if prior is not None and prior[0] != side_unit.identity:
                        conflict_base = cand
                continue
            if side == "left":
                if cand.identity not in deleted_left_ids:
                    continue
            else:
                if cand.identity not in deleted_right_ids:
                    continue
            chosen = cand
            break
        if chosen is None:
            # No fresh deleted candidate. If a consumed base was renamed by the
            # OTHER side to a different name, that's a cross-side conflict.
            if conflict_base is not None:
                prior = rename_by_base.get(conflict_base.identity)
                # Only a CROSS-side prior (different side) is a real conflict —
                # a same-side prior means two same-side units matched the same
                # base, which is just a duplicate (leave the 2nd as added_*).
                if prior is not None and prior[2] != side:
                    # Replace the prior RENAMED (or an existing conflict) entry
                    # for this base with a conflict. Also avoid emitting a SECOND
                    # conflict for the same base when multiple side units collide
                    # with the same prior (X collides with both Y and Z on the
                    # other side — only one conflict entry, not two).
                    already_conflict = any(
                        e.change_kind == _CHANGE_KIND_ADDED_BOTH_CONFLICT
                        and e.base is not None
                        and e.base.identity == conflict_base.identity
                        for e in new_entries
                    )
                    if already_conflict:
                        # The base is already in a conflict; this side unit just
                        # stays as a plain added_* (the conflict already captures
                        # the divergence).
                        return
                    # RR39-07: preserve the prior RENAMED entry's keeper
                    # leg (the other side's kept+modified unit under the
                    # ORIGINAL name, RR-N-74's ride-along) into the
                    # conflict — the replacement used to erase it and
                    # the drop pass below then removed the identity
                    # pass's honest classification, so the keeper's
                    # modification vanished from every prompt signal
                    # (required_units included): left renamed foo->bar,
                    # right kept+modified foo, and right's copy-add
                    # collided — `return 2` appeared nowhere.
                    _prior_entry = next(
                        (e for e in new_entries
                         if e.base is not None
                         and e.base.identity == conflict_base.identity
                         and e.change_kind == _CHANGE_KIND_RENAMED),
                        None)
                    _keeper = None
                    if _prior_entry is not None:
                        # the keeper sits on the leg OPPOSITE the
                        # renaming side (prior[2]): a left rename rides
                        # the keeper on .right, a right rename on .left
                        _keeper = (_prior_entry.right if prior[2] == "left"
                                   else _prior_entry.left)
                    new_entries = [
                        e for e in new_entries
                        if not (e.base is not None
                                and e.base.identity == conflict_base.identity
                                and e.change_kind in (_CHANGE_KIND_RENAMED, _CHANGE_KIND_ADDED_BOTH_CONFLICT))
                    ]
                    if side == "left":
                        conflict = AlignedUnit(
                            base=conflict_base, left=side_unit, right=prior[1],
                            change_kind=_CHANGE_KIND_ADDED_BOTH_CONFLICT,
                            keeper=_keeper,
                        )
                    else:
                        conflict = AlignedUnit(
                            base=conflict_base, left=prior[1], right=side_unit,
                            change_kind=_CHANGE_KIND_ADDED_BOTH_CONFLICT,
                            keeper=_keeper,
                        )
                    new_entries.append(conflict)
                    consumed_side_ids.add(side_unit.identity)
            return
        base_match = chosen
        # Find the other side's entry for this new name (agreed rename?).
        other = left_units if side == "right" else right_units
        other_match = next((u for u in other if u.identity == side_unit.identity), None)
        # When BOTH sides have the new name, sub-classify: an AGREED rename
        # (both sides renamed identically) is non-conflicting, but if the two
        # sides' bodies DIVERGE, it's a rename-conflict. Collapsing a divergent
        # pair into a single RENAMED entry would drop the conflict (RENAMED is
        # not in _CONFLICT_CHANGE_KINDS), telling the LLM there's nothing to
        # resolve. In that case, skip the pairing and leave the
        # added_both_conflict classification the identity pass already produced.
        if other_match is not None and _bodies_differ(side_unit, other_match, lang=lang):
            return
        # Build the RENAMED entry. RR-N-74: when the other side did NOT add
        # the new identity, attach its base counterpart (the unit kept under
        # the ORIGINAL name — typically the keeper's modification) — the
        # one-sided rename's other-side edits ride in the SAME alignment
        # instead of being stranded in a stale deletion entry that the drop
        # pass removes below.
        if side == "left":
            other_unit = other_match or next(
                (u for u in right_units
                 if u.identity == base_match.identity), None)
            new_entries.append(AlignedUnit(
                base=base_match, left=side_unit, right=other_unit,
                change_kind=_CHANGE_KIND_RENAMED,
            ))
        else:
            other_unit = other_match or next(
                (u for u in left_units
                 if u.identity == base_match.identity), None)
            new_entries.append(AlignedUnit(
                base=base_match, left=other_unit, right=side_unit,
                change_kind=_CHANGE_KIND_RENAMED,
            ))
        consumed_base_ids.add(base_match.identity)
        consumed_side_ids.add(side_unit.identity)
        rename_by_base[base_match.identity] = (side_unit.identity, side_unit, side)

    # Side identities already identity-matched to a base unit (same name) are
    # NOT rename candidates — they're genuine modifications/unchanged, not
    # renames. Without this guard, a side unit whose body happens to match a
    # DIFFERENT base unit's fingerprint (two base fns with identical bodies)
    # would be mis-paired as a rename of that other base.
    identity_matched_side_ids = {
        a.left.identity for a in aligned
        if a.left is not None and a.base is not None
    } | {
        a.right.identity for a in aligned
        if a.right is not None and a.base is not None
    }

    # Mark the stale added/deleted alignment indices for removal as we pair.
    # First, index alignments by their side identities for quick lookup.
    for lu in left_units:
        _try_pair_side(lu, "left")
    for ru in right_units:
        _try_pair_side(ru, "right")

    if not new_entries:
        return

    # Remove the stale added_left/added_right entries for consumed side units,
    # and the deleted_both entries for consumed base units.
    for idx, a in enumerate(aligned):
        # Drop added entries whose side unit was consumed as a rename target.
        if a.left is not None and a.base is None and a.left.identity in consumed_side_ids:
            indices_to_drop.add(idx)
        elif a.right is not None and a.base is None and a.right.identity in consumed_side_ids:
            indices_to_drop.add(idx)
        # Drop the stale deletion entry for a consumed base unit — ANY
        # deletion shape, not just deleted_both (RR-N-74): the old guard
        # required both sides absent, so a one-sided rename whose other
        # side KEPT+MODIFIED the base (deleted_left / deleted_right, the
        # keeper populated) leaked its stale entry — two alignments for one
        # base entity, and required_units demanded BOTH the old and the
        # new name (duplicate symbol generation). The RENAMED entry built
        # above carries the keeper, so nothing is lost.
        elif a.base is not None and a.base.identity in consumed_base_ids:
            indices_to_drop.add(idx)
    # Rebuild aligned without the stale entries, then append the renames.
    aligned[:] = [a for idx, a in enumerate(aligned) if idx not in indices_to_drop]
    aligned.extend(new_entries)
