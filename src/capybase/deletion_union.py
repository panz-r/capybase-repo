"""Deterministic deletion-application editor.

Symmetric to :mod:`import_union`: when change-accounting detects the model
copied a side that KEPT lines the other side intended to DELETE (a
``DROPPED_DELETION`` obligation), this module removes those lines
mechanically — no second model call.

The convergence pattern: one side deleted an import / unused variable /
dead code block; the model copied the other side (which kept it). The
preservation heuristic flags the dropped deletion; the deletion editor
applies it.

Design contract (same as import_union):
  - **deterministic, idempotent, transactional, conservative.**
  - Tier-A primitive: lossless mechanical operation (line removal).
  - Pure of I/O; the existing cargo/rustc gauntlet remains authoritative
    after the edit.
  - Result vocabulary: ``APPLIED`` / ``NOT_APPLICABLE`` / ``BLOCKED`` /
    ``AMBIGUOUS`` (reuses import_union's constants for consistency).
"""

from __future__ import annotations

import hashlib

from capybase.brace_utils import edit_preserves_balance
from capybase.import_union import (
    ImportUnionResult,
    STATUS_APPLIED, STATUS_NOT_APPLICABLE, STATUS_BLOCKED, STATUS_AMBIGUOUS,
    RISK_TIER_A,
)


# ---------------------------------------------------------------------------
# Local validity (reuse import_union's brace-balance check)
# ---------------------------------------------------------------------------



# ---------------------------------------------------------------------------
# The deletion proposer
# ---------------------------------------------------------------------------


def propose_deletion_application(
    resolved_text: str, missing_obligations: list,
    language: str = "",
) -> ImportUnionResult:
    """Propose a deterministic deletion of dropped-deletion lines.

    Args:
        resolved_text: the candidate's current resolved_text.
        missing_obligations: ``BranchObligation`` records. Only those with
            ``status == "DROPPED_DELETION"`` are acted on; everything else
            is ignored (additions are handled by import_union / the model).
        language: the file's language ("rust"/"c"/"python"/...). Selects
            the comment style for the brace-balance fallback — RR18-31:
            without it a ``// comment {`` in a rust/c file was counted as
            CODE by the python-defaulted lexer and every deletion in the
            file falsely BLOCKED as "brace imbalance".

    Returns an :class:`ImportUnionResult`. Never raises — internal errors
    map to BLOCKED (transactional rollback).
    """
    # RR26-21: the hash initializes BEFORE the try so the rollback
    # certificate carries the REAL before-state — the old empty-string
    # placeholder broke the certificate's own audit contract (a hash
    # field that sometimes isn't a hash) whenever an internal error
    # fired mid-edit. The computation itself stays guarded: a non-str
    # resolved_text would raise OUTSIDE every handler and escape the
    # never-raises contract (the review's catch — the body's own
    # splitlines then declines through the main try as BLOCKED).
    try:
        # The hash carries the carriers (surrogateescape), as block
        # insertion's do: a strict encode raised on a lone surrogate, and
        # the audit field fell to "" for exactly the texts that ride it.
        before_hash = hashlib.sha256(
            (resolved_text or "").encode("utf-8", "surrogateescape")
        ).hexdigest()[:16]
    except Exception:  # noqa: BLE001 — unhashable input: placeholder
        before_hash = ""
    try:
        # --- Filter to DROPPED_DELETION obligations only. ---
        to_delete: list[str] = []
        for ob in missing_obligations or []:
            if getattr(ob, "status", "") != "DROPPED_DELETION":
                continue
            # RR26-21: only a STRING line is actionable — a malformed
            # record (an int line number read as line text, a list) is
            # SKIPPED, never str-coerced: a coerced 999 matching a
            # literal '999' line would delete on a guess, and this
            # primitive's law is exact-match-or-nothing. (Blank/
            # whitespace-only lines stay skipped: the producer's own
            # channel filter never emits them, and a blank target is
            # unanchorable — every blank line normalizes equal.)
            raw_line = getattr(ob, "line", "")
            if not isinstance(raw_line, str) or not raw_line.strip():
                continue
            to_delete.append(raw_line.strip())

        if not to_delete:
            return ImportUnionResult(
                status=STATUS_NOT_APPLICABLE, text=resolved_text,
                certificate={"reason": "no dropped-deletion obligations",
                             "before_hash": before_hash,
                             "after_hash": before_hash},
            )

        # --- Match each deletion line to candidate lines (exact + normalized). ---
        # A deletion line must match a candidate line EXACTLY (whitespace-
        # normalized) before we remove it. We never remove a line that
        # doesn't match — that would be guessing.
        candidate_lines = (resolved_text or "").splitlines(keepends=True)
        delete_norms = {_normalize(line) for line in to_delete}

        # RR-F-33: anchor to UNIQUE occurrences. The obligation carries
        # only the line text — a recurring statement ('break;',
        # 'return None;', 'let _ = ...;') matched EVERY site in the file
        # and the purge deleted code the deletion never touched (the
        # brace gate cannot catch it: removing such lines is
        # brace-neutral, so the mutilation shipped as APPLIED). A line
        # occurring once deletes; a line occurring multiple times is
        # AMBIGUOUS — the model has the surrounding context to choose
        # the site; this primitive never guesses. (BranchObligation
        # carries no context lines, so there is nothing to anchor a
        # multi-site disambiguation on.)
        norm_counts: dict[str, int] = {}
        for cl in candidate_lines:
            _n = _normalize(cl)
            if _n in delete_norms:
                norm_counts[_n] = norm_counts.get(_n, 0) + 1
        # RR22-32: frequency-MATCHED deletions are not ambiguous — a
        # dead block carrying repeated lines (two pass statements,
        # repeated dividers) deletes ALL of them 1:1; the ambiguity
        # law is about SITE SELECTION, and there is no site to choose
        # when every occurrence is targeted.
        # No producer carries that multiplicity: each one dedupes its
        # obligations by normalized text before they reach this union
        # (the obligation extractor's seen_norm is the rule), so a
        # repeated line arrives once, delete_counts is always 1 here,
        # and a line that occurs more than once in the candidate is
        # AMBIGUOUS. The match holds the law for a producer that emits
        # one obligation per removed occurrence; until one does, no
        # obligation reaches it.
        delete_counts: dict[str, int] = {}
        for dl in to_delete:
            _n = _normalize(dl)
            delete_counts[_n] = delete_counts.get(_n, 0) + 1
        ambiguous = sorted({
            ln for ln in to_delete
            if norm_counts.get(_normalize(ln), 0) > 1
            and norm_counts.get(_normalize(ln), 0)
            != delete_counts.get(_normalize(ln), 0)})
        if ambiguous:
            return ImportUnionResult(
                status=STATUS_AMBIGUOUS, text=resolved_text,
                certificate={
                    "reason": "deletion line occurs multiple times in "
                              "the candidate (unanchored — the site "
                              "cannot be chosen mechanically)",
                    "ambiguous_lines": ambiguous[:5],
                    "before_hash": before_hash,
                    "after_hash": before_hash,
                },
            )

        # Track which candidate lines to remove (by index).
        remove_indices: set[int] = set()
        for i, cl in enumerate(candidate_lines):
            if _normalize(cl) in delete_norms:
                remove_indices.add(i)

        if not remove_indices:
            # None of the deletion lines are present in the candidate.
            return ImportUnionResult(
                status=STATUS_NOT_APPLICABLE, text=resolved_text,
                certificate={"reason": "deletion lines not found in candidate",
                             "before_hash": before_hash,
                             "after_hash": before_hash},
            )

        # --- Safety gate: don't remove a line if it would orphan a delimiter. ---
        # We check brace balance AFTER removal. If removing the lines would
        # unbalance braces, refuse (BLOCKED) — the deletion might be removing
        # a line that's structurally load-bearing in this context.
        surviving = [
            cl for i, cl in enumerate(candidate_lines) if i not in remove_indices
        ]
        edited_text = "".join(surviving)

        # RR18-31: one chunk per CONTIGUOUS RUN of removed lines (the
        # edit_preserves_balance contract: "one per CONTIGUOUS window the
        # edit touches"). Per-line chunks starved the fast path forever
        # (a multi-line statement's lines are individually unbalanced);
        # a single all-lines join is UNSOUND for scattered deletions
        # (distant windows interleaving as ``} {`` pass a joined-chunk
        # check they must fail).
        rem_chunks: list[str] = []
        run: list[str] = []
        last: int | None = None
        for i in sorted(remove_indices):
            if last is not None and i == last + 1:
                run.append(candidate_lines[i])
            else:
                if run:
                    rem_chunks.append("".join(run))
                run = [candidate_lines[i]]
            last = i
        if run:
            rem_chunks.append("".join(run))

        if not edit_preserves_balance(
                rem_chunks, "", edited_text,
                language=language or None):
            return ImportUnionResult(
                status=STATUS_BLOCKED, text=resolved_text,
                certificate={"reason": "brace imbalance after deletion",
                             "before_hash": before_hash,
                             "after_hash": before_hash},
            )

        # --- Idempotency: if the edit didn't change anything, NOT_APPLICABLE. ---
        after_hash = hashlib.sha256(
            edited_text.encode("utf-8", "surrogateescape")
        ).hexdigest()[:16]
        if before_hash == after_hash:
            return ImportUnionResult(
                status=STATUS_NOT_APPLICABLE, text=resolved_text,
                certificate={"reason": "no change (idempotent)",
                             "before_hash": before_hash,
                             "after_hash": after_hash},
            )

        closed = [_normalize(line) for line in to_delete
                  if any(_normalize(cl) == _normalize(line)
                         for i, cl in enumerate(candidate_lines)
                         if i in remove_indices)]
        # RR26-21 stance, pinned: a PARTIAL application (an obligation
        # whose line is already absent from the candidate) stays
        # APPLIED — every removal taken above is exact-matched and
        # brace-checked on its own, and the orchestrator's claim
        # protocol consumes closed_obligations per-obligation (the
        # residue rides _remaining to the next rung). Downgrading to
        # BLOCKED here would DISCARD the sound partial edit wholesale —
        # the worse outcome — while remaining_obligations stays the
        # honest channel (RR14-11).
        return ImportUnionResult(
            status=STATUS_APPLIED, text=edited_text,
            certificate={
                "primitive": "rust.deletion_application/v1",
                "closed_obligations": closed,
                # RR14-11: the honest count — an obligation whose line
                # is absent from the candidate is NOT closed, and the
                # hardcoded 0 told the orchestrator the deletion phase
                # was complete with dropped deletions outstanding.
                "remaining_obligations": max(
                    0, len(to_delete) - len(closed)),
                "edits": [f"removed {len(remove_indices)} line(s)"],
                "preconditions": {
                    "exact_match": True,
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
                         # RR26-21: the REAL pre-state hash — the
                         # rollback certificate once carried an empty
                         # placeholder, breaking the audit contract
                         "before_hash": before_hash},
        )


def _normalize(line: str) -> str:
    """Whitespace-normalized form for matching (re-indented lines match)."""
    return " ".join(line.split())


__all__ = ["propose_deletion_application"]
