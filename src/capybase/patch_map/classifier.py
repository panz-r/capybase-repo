"""The classifier (P3): ChangeGroup × line correspondence → MappedChanges.

The rules (S29-176/C3, made precise):
- Anchors: a change's surviving source neighbors — the line before and
  after its source span. File boundaries act as a side of their own.
- An anchor MAPS when the LCS correspondence contains it (only
  surviving lines are corresponded — an anchor that is itself deleted
  or rewritten upstream has no match).
- An anchor is WEAK when its content occurs more than once in the
  target within :data:`ANCHOR_AMBIGUITY_WINDOW` lines of its mapped
  position — LCS picks one placement by construction; weakness is
  about the EVIDENCE, not the algorithm.
- Classification: both sides mapped+strong+in order → TWO_SIDED_ANCHOR;
  exactly one side mapped+strong (or a file boundary) →
  ONE_SIDED_ANCHOR; mapped but weak/out-of-order → AMBIGUOUS; nothing
  maps → UNMAPPED. For DELETE ops, when every deleted line survives
  unchanged in T contiguously, the change is EXACT (the strongest
  evidence: the deletion lands on lines that still exist).
"""

from __future__ import annotations

from capybase.patch_map.types import (
    AnchorEvidence,
    ChangeGroup,
    ChangeOp,
    FileMapping,
    HunkChange,
    MappingKind,
    MappedChange,
    Span,
)

#: Same-content target lines within this many lines of an anchor's
#: mapped position make the anchor weak (duplicate anchors, repeated
#: blocks). Tunable; the corpus cases pin the behavior.
ANCHOR_AMBIGUITY_WINDOW = 10


def _pair_map(line_pairs: tuple[tuple[int, int], ...]) -> dict[int, int]:
    return {a: b for a, b in line_pairs}


def _neighbor_span(hc: HunkChange) -> tuple[int | None, int | None]:
    """The surviving source neighbors (1-based, None at the boundary):
    the line before and the line after the change's source span. Pure
    insertions carry the position as the empty span (start = after-line)."""
    if hc.op is ChangeOp.INSERT or hc.source_span.is_empty:
        before = hc.source_span.start - 1
        return before, before + 1
    return hc.source_span.start - 1, hc.source_span.end + 1


def _dup_block_enabled() -> bool:
    """P2c, promoted by the M3 draft (P13): block-disambiguated anchors
    are part of the mapper. Default ON; CAPYBASE_PATCH_MAP_DUP=0 is the
    DIAGNOSTIC kill switch (A/B and debugging), not an experimental
    opt-in — the same pattern as the transport flag. The evidence:
    locatable 26.1% -> 56.5%, ambiguous 38 -> 7, zero resolution-path
    or model-spend change, LCS owns the position, bytes stay
    authoritative."""
    import os

    return os.environ.get("CAPYBASE_PATCH_MAP_DUP", "1") != "0"


def _anchor_for(
    side: str,
    src_line: int | None,
    pair_map: dict[int, int],
    target_lines: list[str],
    ws_pairs: frozenset[tuple[int, int]] | None = None,
    source_lines: list[str] | None = None,
) -> AnchorEvidence | None:
    if src_line is None or src_line < 1:
        if side == "boundary":
            return AnchorEvidence(side=side, source_line=0,
                                  source_text="", target_line=None,
                                  match_kind="boundary")
        return None
    t = pair_map.get(src_line - 1)  # pairs are 0-based
    text = ""
    duplicates = 1
    if t is not None:
        tgt_text = target_lines[t]
        # RR28-16: source_text's field contract is "the anchor line's
        # content in S" (types.py) — the ws-refill pairs exist
        # precisely because T's bytes DIFFER (reindent/trailing churn),
        # and recording T's bytes under an S contract made every
        # ws-mapped anchor's shadow-audit evidence mislabelled. The
        # duplicate window below stays TARGET-local (its semantics
        # count T's duplicates), comparing T's bytes as before.
        text = (source_lines[src_line - 1]
                if source_lines is not None else tgt_text)
        lo, hi = max(0, t - ANCHOR_AMBIGUITY_WINDOW), \
            min(len(target_lines), t + ANCHOR_AMBIGUITY_WINDOW + 1)
        duplicates = sum(
            1 for line in target_lines[lo:hi] if line == tgt_text)
    # P2b evidence: the anchor's pair came from the whitespace-refill —
    # the kind rides the evidence; the transport still compares bytes.
    kind = ("myers_lcs_ws" if t is not None and ws_pairs
            and (src_line - 1, t) in ws_pairs else "myers_lcs")
    # P2c: the anchor LINE is byte-duplicated in the window, but its
    # ADJACENT source line (outside the change, byte-stable) may vouch
    # for it — count candidates by the (line, context-line) pair. The
    # disambiguation only fires when the LCS-chosen position is itself
    # the vouched one: LCS authority is never overridden, the block
    # evidence just confirms WHICH duplicate it sits on.
    if (duplicates > 1 and t is not None and source_lines is not None
            and _dup_block_enabled()):
        vouch = None
        if side == "before" and src_line >= 2:
            vouch = source_lines[src_line - 2]   # 0-based: line above
        elif side == "after" and src_line < len(source_lines):
            vouch = source_lines[src_line]       # 0-based: line below

        def _vouched_at(i: int) -> bool:
            j = i - 1 if side == "before" else i + 1
            return 0 <= j < len(target_lines) and target_lines[j] == vouch

        if vouch is not None and _vouched_at(t):
            vouched = sum(1 for i in range(lo, hi)
                          if target_lines[i] == tgt_text
                          and _vouched_at(i))
            if vouched == 1:
                duplicates = 1
                if kind == "myers_lcs":
                    kind = "myers_lcs_dup_block"
    return AnchorEvidence(
        side=side, source_line=src_line, source_text=text,
        target_line=(t + 1) if t is not None else None,
        match_kind=kind, duplicate_count=duplicates)


def _strong(a: AnchorEvidence | None) -> bool:
    return a is not None and a.target_line is not None \
        and a.duplicate_count == 1


def classify_change(
    hc: HunkChange,
    group: ChangeGroup,
    fm: FileMapping,
    source_lines: list[str],
    target_lines: list[str],
    seq: int,
) -> MappedChange:
    pair_map = _pair_map(fm.line_pairs)
    # P2b: which pairs were located by the whitespace refill — the
    # anchors' match_kind carries the kind.
    ws = frozenset(fm.ws_pairs) if fm.ws_pairs else None
    before_src, after_src = _neighbor_span(hc)
    before = _anchor_for("before", before_src, pair_map, target_lines,
                         ws, source_lines)
    after = _anchor_for("after", after_src, pair_map, target_lines,
                        ws, source_lines)
    anchors = tuple(a for a in (before, after) if a is not None)

    tgt_path: str | None = fm.target_path
    kind: MappingKind
    reject: str | None = None
    tspan: Span | None = None

    b_map = before is not None and before.target_line is not None
    a_map = after is not None and after.target_line is not None

    # EXACT (deletes only): every deleted line survives unchanged in T,
    # contiguously — the strongest evidence; the target span is real.
    if hc.op in (ChangeOp.DELETE, ChangeOp.REPLACE) and hc.deleted_lines:
        t0 = pair_map.get(hc.source_span.start - 1)
        contiguous = t0 is not None
        unique = contiguous
        if unique:
            for off, text in enumerate(hc.deleted_lines):
                ti = t0 + off
                if ti >= len(target_lines) or target_lines[ti] != text:
                    contiguous = False
                    unique = False
                    break
        if unique:
            # M2's delete rule: UNIQUE mapping — measured per BLOCK (the
            # run is M2's delete unit), not per line: three consecutive
            # identical "pass" lines are one uniquely-located block even
            # though each line duplicates its neighbor
            block = "\n".join(hc.deleted_lines)
            lo, hi = max(0, t0 - ANCHOR_AMBIGUITY_WINDOW), \
                min(len(target_lines),
                    t0 + len(hc.deleted_lines) + ANCHOR_AMBIGUITY_WINDOW)
            occurrences = sum(
                1 for i in range(lo, hi)
                if target_lines[i:i + len(hc.deleted_lines)] ==
                list(hc.deleted_lines))
            if occurrences > 1:
                unique = False
        if contiguous and unique and t0 is not None:
            # EXACT survives weak neighborhood anchors — the deleted
            # lines' own survival is the stronger evidence
            return MappedChange(
                change_id=f"{fm.source_path}:{hc.op.value}:{seq}",
                source_path=fm.source_path,
                source_span=hc.source_span,
                target_path=tgt_path,
                target_span=Span(t0 + 1, t0 + len(hc.deleted_lines)),
                operation=hc.op,
                anchors=anchors,
                mapping_kind=MappingKind.EXACT,
                reject_reason=None,
            )

    if b_map and a_map and before and after:
        if (before.duplicate_count == 1 and after.duplicate_count == 1
                and before.target_line < after.target_line):
            kind = MappingKind.TWO_SIDED_ANCHOR
            tspan = Span(before.target_line + 1, after.target_line - 1)
        else:
            kind = MappingKind.AMBIGUOUS
            weak = [a.side for a in (before, after)
                    if a.duplicate_count > 1] or ["order"]
            reject = f"weak anchor(s): {', '.join(weak)}"
    elif (b_map and _strong(before)) or (a_map and _strong(after)):
        kind = MappingKind.ONE_SIDED_ANCHOR
        side = before if b_map else after
        if side.target_line is not None:
            tspan = (Span(side.target_line + 1, side.target_line)
                     if side.side == "before"
                     else Span(side.target_line, side.target_line - 1))
    elif b_map or a_map:
        kind = MappingKind.AMBIGUOUS
        weak = [a.side for a in (before, after)
                if a is not None and a.duplicate_count > 1]
        reject = (f"weak anchor(s): {', '.join(weak)}"
                  if weak else "anchors out of order")
    elif not source_lines and hc.op is ChangeOp.INSERT \
            and target_lines is not None:
        # an empty source file present in T: the insertion point is the
        # file's single position — the boundary IS the anchor
        kind = MappingKind.ONE_SIDED_ANCHOR
        anchors = (AnchorEvidence(side="boundary", source_line=0,
                                  source_text="", target_line=1,
                                  match_kind="boundary"),)
        tspan = Span(1, 0)
    else:
        kind = MappingKind.UNMAPPED
        reject = "no surviving neighbor maps to the target"

    return MappedChange(
        change_id=f"{fm.source_path}:{hc.op.value}:{seq}",
        source_path=fm.source_path,
        source_span=hc.source_span,
        target_path=tgt_path,
        target_span=tspan,
        operation=hc.op,
        anchors=anchors,
        mapping_kind=kind,
        reject_reason=reject,
    )


def classify_group(
    group: ChangeGroup,
    fm: FileMapping | None,
    source_lines: list[str],
    target_lines: list[str],
) -> list[MappedChange]:
    if fm is None or fm.skip_reason or group.binary or not group.changes:
        out = []
        for i, hc in enumerate(group.changes or ()):
            out.append(MappedChange(
                change_id=f"{group.old_path or group.new_path}:{hc.op.value}:{i}",
                source_path=group.old_path or group.new_path or "",
                source_span=hc.source_span,
                target_path=None,
                target_span=None,
                operation=hc.op,
                anchors=(),
                mapping_kind=MappingKind.UNMAPPED,
                reject_reason=(fm.skip_reason if fm and fm.skip_reason
                               else "file absent on one side" if fm is None
                               else "binary file"),
            ))
        return out
    return [
        classify_change(hc, group, fm, source_lines, target_lines, i)
        for i, hc in enumerate(group.changes)
    ]
