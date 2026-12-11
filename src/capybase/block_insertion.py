"""Deterministic block-insertion editor.

When change-accounting detects the model copied one side and dropped a
contiguous ADDITIVE block of lines from the other side (not an import leaf
— those are handled by :mod:`import_union`), this module transplants the
block into the candidate at its correct position, determined by anchor
lines.

The convergence pattern: one side added a macro-gated block, a set of
``pub use`` re-exports, or a doc-comment block; the model copied the other
side. The block is genuinely additive content that should be integrated,
not synthesized.

The insertion position is determined by **anchor lines**: lines from the
dropped side that appear BOTH immediately before and after the missing
block AND survive in the candidate. When both anchors are found, the block
is inserted between them. When anchors can't be uniquely located, the
primitive returns AMBIGUOUS (conservative — never guesses a position).

Design contract (same as import_union / deletion_union):
  - **deterministic, idempotent, transactional, conservative.**
  - Tier-A primitive: verbatim transplant (no synthesis).
  - Pure of I/O; cargo/rustc remains authoritative after the edit.
"""

from __future__ import annotations

import hashlib

from capybase.brace_utils import edit_preserves_balance, masked_lines
from capybase.import_union import (
    ImportUnionResult,
    STATUS_APPLIED, STATUS_NOT_APPLICABLE, STATUS_BLOCKED, STATUS_AMBIGUOUS,
    RISK_TIER_A,
)
from capybase.union_text import file_eol, file_lines, line_cells


def _normalize(line: str) -> str:
    """Whitespace-normalized form for matching."""
    return " ".join(line.split())



def _is_import_line(line: str) -> bool:
    """True for ``use`` / ``pub use`` lines (handled by import_union, not us)."""
    s = line.strip()
    return s.startswith("use ") or s.startswith("pub use ") or s.startswith("pub(crate) use ")


def propose_block_insertion(
    resolved_text: str, missing_obligations: list,
    *, other_side_text: str = "",
    language: str = "rust",
) -> ImportUnionResult:
    """Propose a deterministic block transplant into a merge candidate.

    Args:
        resolved_text: the candidate's current resolved_text.
        missing_obligations: ``BranchObligation`` records. Only additive
            (non-exclusive, ``operation == "added"``, ``status == "MISSING"``)
            EXECUTABLE obligations that are NOT import lines are candidates.
            Import lines are left to import_union; exclusive choices are left
            to the model.
        other_side_text: the dropped side's full hunk text (for locating the
            block in context). When empty, anchors can't be computed →
            NOT_APPLICABLE.
        language: selects the brace-mask comment style (RR18-38: the
            default-less call masked with python '# ' rules, so a
            ``// format!('{}', x)`` comment's braces counted as code and
            pristine insertions BLOCKED as imbalanced). Defaults to
            "rust" — the primitive's own certificate identity.

    Returns an :class:`ImportUnionResult`. Never raises.
    """
    try:
        # RR60-04: the union hashes carry carriers (surrogateescape —
        # one idiom with the after-hash below; the strict seats
        # declined the whole import-union for carrier files)
        before_hash = hashlib.sha256(
            (resolved_text or "").encode("utf-8", "surrogateescape")
        ).hexdigest()[:16]

        # --- Filter to additive non-import executable obligations. ---
        candidate_lines: list[str] = []
        for ob in missing_obligations or []:
            if getattr(ob, "operation", "") != "added":
                continue
            if getattr(ob, "status", "") != "MISSING":
                continue
            if getattr(ob, "exclusive", False):
                continue
            line = getattr(ob, "line", "") or ""
            if not line.strip():
                continue
            # Skip import lines (handled by import_union).
            if _is_import_line(line):
                continue
            # Skip comment-only lines (handled by comment reconciliation).
            from capybase.change_accounting import classify_channel
            if classify_channel(line) in ("comment", "formatting"):
                continue
            candidate_lines.append(line)

        if not candidate_lines:
            return ImportUnionResult(
                status=STATUS_NOT_APPLICABLE, text=resolved_text,
                certificate={"reason": "no additive non-import obligations",
                             "before_hash": before_hash,
                             "after_hash": before_hash},
            )

        # --- Check if any candidate lines are already present (idempotency). ---
        # RR34-18: membership binds on the MASKED lines (the family
        # law, RR31-20/RR32-21/22) — a candidate line shadowed by a
        # doc comment or string ('/// let secret = 42;') classified
        # already-present and the transplant abstained over
        # comment-interior evidence, certifying misreported presence.
        resolved_norms = {_normalize(l) for l in
                          masked_lines(resolved_text, language or None)
                          if l.strip()}
        fresh_lines = [l for l in candidate_lines
                       if _normalize(l) not in resolved_norms]
        if not fresh_lines:
            return ImportUnionResult(
                status=STATUS_NOT_APPLICABLE, text=resolved_text,
                certificate={"reason": "all candidate lines already present (idempotent)",
                             "before_hash": before_hash,
                             "after_hash": before_hash},
            )

        # --- Locate anchor lines from the other side's context. ---
        # The block was inserted into the dropped side at a specific position.
        # The lines immediately before and after the block in the dropped side's
        # text are the anchors. If both survive in the candidate, we can insert
        # the block between them.
        if not other_side_text:
            return ImportUnionResult(
                status=STATUS_NOT_APPLICABLE, text=resolved_text,
                certificate={"reason": "no other-side context for anchor detection",
                             "before_hash": before_hash,
                             "after_hash": before_hash},
            )

        # Find the block's position in the other side's text. The raw
        # lines and the masked ones below are read on ONE axis, the
        # family's (union_text.file_lines, brace_utils.masked_lines):
        # only a newline ends a line there. A form feed or a line
        # separator inside a comment or a string ended a raw
        # ``splitlines()`` line and not a masked one, and the span found
        # on the raw axis selected a masked block one line off.
        other_lines = file_lines(other_side_text)
        fresh_norms = [_normalize(l) for l in fresh_lines]
        # Find the contiguous run of missing lines in the other side.
        block_start, block_end = _find_block_in_other(
            other_lines, fresh_norms)
        if block_start is None:
            return ImportUnionResult(
                status=STATUS_AMBIGUOUS, text=resolved_text,
                certificate={"reason": "block not found as contiguous run in other side",
                             "before_hash": before_hash,
                             "after_hash": before_hash},
            )
        # RR10-44 leg 2: the obligation channel drops formatting lines
        # (a bare '}'), so the span can END before the block's own
        # closing brace — absorb trailing closers so the verbatim slice
        # carries the complete construct (an interior formatting line
        # was already transparent in the finder). ONLY WHILE THE BLOCK
        # IS BRACE-DEFICIENT (net open): a balanced block's following
        # '}' is the ENCLOSING scope's closer — the candidate carries
        # its own — and absorbing it unbalanced the insertion (the
        # RR-F-31 statement-class batch regression, caught by the gate).
        from capybase.change_accounting import classify_channel as _cc2

        # RR21-24: MASKED counts — a brace inside a string or
        # comment ("State: {", // Note: {key}) made the raw count
        # brace-deficient and the absorption stole the ENCLOSING
        # scope's closer; the stolen pair then sneaks past the
        # validity gate whenever the block carries no other
        # brackets to poison the raw stack (probed: a bracket-
        # free C++ block APPLIED with a doubled closer — caught
        # before only by the call-parens accident).
        # RR39-92: the slice is masked as ONE buffer — per-line
        # masking loses the block-comment opener on an earlier
        # line, an interior ` * template: struct {` counted its
        # brace as CODE, a balanced block read brace-deficient,
        # and the absorption below stole the ENCLOSING scope's
        # closer into the transplant (the splice then failed the
        # imbalance gate — a valid insertion refused; where the
        # surrounding context happens to rebalance, APPLIED with
        # a doubled closer).
        # RR39-92 (the review pass closes the residual): the mask runs
        # over the WHOLE other side, then the block span is sliced —
        # a block STARTING on the continuation lines of a comment
        # opened BEFORE the span lost its opener under the slice-only
        # join, and the interior braces counted as code again.
        # masked_lines splits the masked text on the newline alone, the
        # axis other_lines are read on: index for index.
        _masked_span = masked_lines(
            other_side_text, language or None)[block_start:block_end + 1]
        _masked_block = "\n".join(_masked_span)
        _net = _masked_block.count("{") - _masked_block.count("}")
        while (_net > 0 and block_end + 1 < len(other_lines)
               and _cc2(other_lines[block_end + 1]) == "formatting"
               and other_lines[block_end + 1].lstrip().startswith("}")):
            block_end += 1
            _net -= 1

        # The anchor lines: the nearest NON-BLANK line before and after
        # the block in the other side (RR-N-58: a start-of-hunk block
        # or one preceded/followed by blank lines anchors on the
        # nearest surviving line, not on "").
        before_anchor = _nearest_nonblank(other_lines, block_start - 1, -1)
        after_anchor = _nearest_nonblank(other_lines, block_end + 1, +1)

        if not before_anchor and not after_anchor:
            return ImportUnionResult(
                status=STATUS_AMBIGUOUS, text=resolved_text,
                certificate={"reason": "no anchor lines around block",
                             "before_hash": before_hash,
                             "after_hash": before_hash},
            )

        # --- Find the insertion point in the candidate. ---
        # RR-N-58 — three cases:
        # - BOTH anchors: NEAREST-PAIR binding — the before-occurrence
        #   whose nearest following after-occurrence is closest wins.
        #   The old first-occurrence-plus-anywhere-after search bound a
        #   common ``}`` at the top of the file to an after-anchor far
        #   below, transplanting into the WRONG scope. (Not strict
        #   adjacency: the candidate may legitimately retain a subset
        #   of the block between the anchors — those lines were
        #   filtered idempotent.)
        # - before only: proceed on a UNIQUE occurrence — multiplicity
        #   with no after-anchor to disambiguate declines (the honest
        #   fix for the first-``}`` drift).
        # - after only: insert BEFORE the (unique) after-anchor — the
        #   old search had zero handling for an empty before_anchor
        #   (start-of-hunk blocks were systematically AMBIGUOUS).
        # The candidate reads on the family's cells grid (line_cells —
        # only a newline ends a line), the axis the other-side read
        # above states: splitlines(keepends=True) also broke at a form
        # feed, \x0b, \x85, \u2028 or \u2029, so a cell ending in one
        # matched an anchor and the splice appended its newline inside
        # what the family counts as one line.
        candidate_cells = line_cells(resolved_text)
        before_norm = _normalize(before_anchor)
        after_norm = _normalize(after_anchor)

        insert_after_idx = None
        if before_anchor and after_anchor:
            # RR18-37: collect every before-occurrence's nearest
            # after-occurrence FIRST. When BOTH anchors are
            # structurally trivial (bare braces/semicolons — the
            # rust/c ambient: every scope ends in one) and MULTIPLE
            # pairs exist, minimal distance is uninformative: a
            # nested ``}\n}`` adjacency (distance 1) beats the true
            # site everywhere, and the block spliced into an
            # unrelated function's body (probe: an impl-tail method
            # landed INSIDE an earlier fn's nested block, balanced
            # braces, wrong scope). A distinctive anchor (fn
            # signature, statement) keeps the nearest-pair law.
            pairs: list[tuple[int, int]] = []
            for i, cl in enumerate(candidate_cells):
                if _normalize(cl) != before_norm:
                    continue
                for j in range(i + 1, len(candidate_cells)):
                    if _normalize(candidate_cells[j]) == after_norm:
                        pairs.append((i, j))
                        break
            _TRIVIAL_ANCHORS = {"}", "};", "{", "()", "{}", ";"}
            if (before_norm in _TRIVIAL_ANCHORS
                    and after_norm in _TRIVIAL_ANCHORS
                    and len(pairs) > 1):
                return ImportUnionResult(
                    status=STATUS_AMBIGUOUS, text=resolved_text,
                    certificate={"reason": "trivial brace anchors "
                                 "matched multiple candidate scopes "
                                 "(structurally ambiguous)",
                                 "before_hash": before_hash,
                                 "after_hash": before_hash},
                )
            best = None
            for pair in pairs:
                if best is None or (pair[1] - pair[0]) < (best[1] - best[0]):
                    best = pair
            if best is None:
                return ImportUnionResult(
                    status=STATUS_AMBIGUOUS, text=resolved_text,
                    certificate={"reason": "anchor lines not found in "
                                 "candidate (position unclear)",
                                 "before_hash": before_hash,
                                 "after_hash": before_hash},
                )
            insert_after_idx = best[0]
        elif before_anchor:
            occ = [i for i, cl in enumerate(candidate_cells)
                   if _normalize(cl) == before_norm]
            if len(occ) != 1:
                return ImportUnionResult(
                    status=STATUS_AMBIGUOUS, text=resolved_text,
                    certificate={"reason": "before-anchor not unique and "
                                 "no after-anchor to disambiguate",
                                 "before_hash": before_hash,
                                 "after_hash": before_hash},
                )
            insert_after_idx = occ[0]
        else:  # after_anchor only
            occ = [j for j, cl in enumerate(candidate_cells)
                   if _normalize(cl) == after_norm]
            if len(occ) != 1:
                return ImportUnionResult(
                    status=STATUS_AMBIGUOUS, text=resolved_text,
                    certificate={"reason": "after-anchor not unique and "
                                 "no before-anchor to disambiguate",
                                 "before_hash": before_hash,
                                 "after_hash": before_hash},
                )
            # insert BEFORE the after-anchor; -1 means the very top
            insert_after_idx = occ[0] - 1

        # --- Build the edited text: insert the block after insert_after_idx. ---
        # (RR-N-58-REVIEW: block_text/anchor_line/ending were dead —
        # block_with_endings unconditionally newline-joins, and nothing
        # read the anchor-line ending; the whole block removed.)
        # RR10-44: the block is the VERBATIM contiguous slice of the
        # other side — reassembling from fresh_lines lost every line
        # the obligations channel drops or dedups: a bare '}' (the
        # formatting channel) vanished leaving an unbalanced block,
        # and DUPLICATE lines (repeated '}' / break; / statements,
        # deduped by seen_norm in change accounting) collapsed to one.
        # RR24-42: the block takes the CANDIDATE's line-ending
        # convention — other_lines split without endings, the bare
        # "\n" pad injected mixed endings into a CRLF file (4 CRLF
        # lines + 2 bare LF lines from one transplant; safecrlf
        # rejects the staged file).
        nl = file_eol(resolved_text)
        block_lines = other_lines[block_start:block_end + 1]
        block_with_endings = "".join(
            (line if line.endswith(nl) else line + nl)
            for line in block_lines
        )

        # RR16-14 (on the cells grid): a candidate without a trailing
        # newline leaves its final cell bare — splicing the block after
        # it FUSED the tokens ('let c = 3;let z = 9;') and the
        # round-trip presence check declined a purely mechanical
        # insertion. The head's last cell gains its terminator first
        # (RR24-42: in the candidate's own convention); the cells join
        # reattaches every other cell's own newline.
        head = candidate_cells[:insert_after_idx + 1]
        tail = candidate_cells[insert_after_idx + 1:]
        head_text = "\n".join(head)
        if head and insert_after_idx == len(candidate_cells) - 1:
            # the head's last cell is the candidate's bare final cell
            # (no trailing terminator): the candidate's own convention
            head_text += nl
        elif head:
            head_text += "\n"
        edited_text = head_text + block_with_endings + "\n".join(tail)

        # --- Local validity: brace balance. ---
        if not edit_preserves_balance(
                "", block_with_endings, edited_text,
                language=language or None):
            return ImportUnionResult(
                status=STATUS_BLOCKED, text=resolved_text,
                certificate={"reason": "brace imbalance after insertion",
                             "before_hash": before_hash,
                             "after_hash": before_hash},
            )

        # --- Verify: the fresh lines are now present. ---
        # the same family axis the candidate reads on (line_cells)
        edited_norms = {_normalize(l) for l in line_cells(edited_text)
                        if l.strip()}
        if not all(_normalize(l) in edited_norms for l in fresh_lines):
            return ImportUnionResult(
                status=STATUS_BLOCKED, text=resolved_text,
                certificate={"reason": "round-trip check failed (lines not present after edit)",
                             "before_hash": before_hash,
                             "after_hash": before_hash},
            )

        after_hash = hashlib.sha256(
            edited_text.encode("utf-8", "surrogateescape")
        ).hexdigest()[:16]
        return ImportUnionResult(
            status=STATUS_APPLIED, text=edited_text,
            certificate={
                "primitive": "rust.block_insertion/v1",
                "closed_obligations": [_normalize(l) for l in fresh_lines],
                "remaining_obligations": 0,
                "edits": [f"inserted {len(fresh_lines)} line(s) after anchor"],
                "preconditions": {
                    "before_anchor": before_anchor[:60] if before_anchor else "",
                    "after_anchor": after_anchor[:60] if after_anchor else "",
                    "brace_balanced": True,
                },
                "risk_tier": RISK_TIER_A,
                "before_hash": before_hash,
                "after_hash": after_hash,
            },
        )
    except Exception:  # noqa: BLE001 — transactional: never break the loop
        return ImportUnionResult(
            status=STATUS_BLOCKED, text=resolved_text,
            certificate={"reason": "internal error (transactional rollback)",
                         "before_hash": ""},
        )


def _find_block_in_other(
    other_lines: list[str], missing_norms: list[str],
) -> tuple[int | None, int | None]:
    """Find the contiguous run of missing lines in the other side's text.

    Returns ``(start_idx, end_idx)`` inclusive, or ``(None, None)`` when the
    missing lines don't form a single contiguous block in the other side.

    RR-N-58 — TRANSPARENT GAPS: the obligations filter out blank and
    comment lines, so an other-side block carrying idiomatic internal
    spacing or comments showed a ``[True, False, True]`` matching
    pattern and was falsely read as a SPLIT block. Between the first
    and last matching line, blank and comment/formatting-channel lines
    are now transparent; a gap carrying a CODE line still splits the
    block (the split-block law unchanged).
    """
    from capybase.change_accounting import classify_channel
    matching = [_normalize(ol) in missing_norms for ol in other_lines]
    idx = [i for i, m in enumerate(matching) if m]
    if not idx:
        return None, None
    # RR22-13: partition the matches into CONTIGUOUS RUNS (transparent
    # gaps only) and take the run that covers ALL the missing lines —
    # the old global first..last window let a LOOKALIKE common idiom
    # (return Ok(()); in an unrelated function, hundreds of lines
    # away) stretch the span across the file, and the gap walk then
    # read the intervening code as a SPLIT block, blocking insertion.
    missing_set = set(missing_norms)
    runs: list[tuple[int, int, set[str]]] = []
    run_start = prev = idx[0]
    covered = {_normalize(other_lines[prev])}
    for cur in idx[1:]:
        gap_clean = True
        for j in range(prev + 1, cur):
            line = other_lines[j]
            if line.strip() and classify_channel(line) not in (
                    "comment", "formatting"):
                gap_clean = False
                break
        if gap_clean:
            covered.add(_normalize(other_lines[cur]))
            prev = cur
        else:
            runs.append((run_start, prev, covered))
            run_start = prev = cur
            covered = {_normalize(other_lines[cur])}
    runs.append((run_start, prev, covered))
    for start, end, cov in runs:
        if missing_set.issubset(cov):
            return start, end
    return None, None


def _nearest_nonblank(lines: list[str], start: int, step: int) -> str:
    """The nearest non-blank line's text walking ``step`` from ``start``
    (RR-N-58: a block at the start of the hunk or preceded by a blank
    line must anchor on the nearest SURVIVING line, not abort)."""
    i = start
    while 0 <= i < len(lines):
        if lines[i].strip():
            return lines[i].strip()
        i += step
    return ""


__all__ = ["propose_block_insertion"]
