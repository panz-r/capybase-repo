"""The patch-map layer's shared types (P1's vocabulary).

Spans are 1-based inclusive line numbers; an EMPTY span (a pure
insertion has no source lines, a pure deletion no target lines) has
``end == start - 1`` — the convention git's hunk headers use
(``@@ -3,0 +4,2 @@`` means "insert after source line 3").
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class ChangeOp(Enum):
    """The primitive operations a hunk decomposes into (a replacement is
    a delete-run immediately followed by an insert-run in the same
    hunk, per the mpatch decomposition)."""

    DELETE = "delete"
    INSERT = "insert"
    REPLACE = "replace"


@dataclass(frozen=True)
class Span:
    """A 1-based inclusive line span; ``end == start - 1`` is empty."""

    start: int
    end: int

    @property
    def is_empty(self) -> bool:
        return self.end < self.start

    @property
    def line_count(self) -> int:
        return max(0, self.end - self.start + 1)


def span_bounds(start: int, end: int) -> "tuple[int, int]":
    """The half-open bounds ``[lo, hi)`` a 1-based inclusive ``start..end``
    span covers, clamped at the file's first line.

    An empty span (``end == start - 1``) covers nothing. A span that starts
    at 0 — a hand-built one; the anchors build ``start >= 1`` — is clamped:
    unclamped, ``start - 1`` is -1 and Python reads the bound from the END
    of the file. A start-0 span so sliced ``lines[-1:hi]``, an
    empty-preimage insertion passed the byte gate as a false APPLY
    (RR20-14), and in the transport's forward walk the same wrap
    duplicated the whole file (RR18-60).

    Every seat that reads a change's target region reads it through this
    or through :func:`span_lines`; the clamp is not a seat's own to
    remember."""
    lo = max(0, start - 1)
    return lo, max(lo, end)


def spans_collide(a1: int, b1: int, a2: int, b2: int) -> bool:
    """Do two 1-based inclusive spans collide — the one collision law
    the transport's planner, the partial constructor and the accounting
    verifier read, each in the span's own coordinates.

    Two non-empty spans collide when their regions overlap. Two empty
    spans are insertion points and collide at one boundary (RR15-48).
    An empty span collides with a non-empty one only when it sits
    strictly inside it: a point ``k`` in a region ``a..b`` collides when
    ``a < k <= b`` (RR-F-23 — inside, it drives the materializing walk's
    cursor backward). An insertion immediately before a region (``k ==
    a``) or immediately after it (``k == b + 1``) touches the region
    without entering it and does not collide (RR-N-33).

    A span collides with itself. A seat that walks a list against itself
    skips the self-pair; an exact duplicate it answers by its own
    record of the spans seen."""
    empty1, empty2 = b1 < a1, b2 < a2
    if empty1 and empty2:
        return a1 == a2
    if empty1 or empty2:
        k, na, nb = (a1, a2, b2) if empty1 else (a2, a1, b1)
        return na < k <= nb
    return not (b1 < a2 or b2 < a1)


def span_lines(lines, start: int, end: int):
    """The lines a 1-based inclusive ``start..end`` span covers: the slice
    of ``lines`` between :func:`span_bounds`' bounds (a list in, a list
    out; a tuple in, a tuple out)."""
    lo, hi = span_bounds(start, end)
    return lines[lo:hi]


@dataclass(frozen=True)
class HunkChange:
    """One primitive change: a delete-run, an insert-run, or a
    replacement (both runs, adjacent in the hunk)."""

    op: ChangeOp
    source_span: Span
    target_span: Span
    deleted_lines: tuple[str, ...]
    inserted_lines: tuple[str, ...]
    #: The change adds or removes the file's final newline: one side's
    #: last line stands under git's "No newline at end of file" marker
    #: and the other side's does not. The transport lands lines under
    #: the target's own terminator, so for this change it would land
    #: nothing and call it a transport.
    flips_final_newline: bool = False


@dataclass(frozen=True)
class ChangeGroup:
    """All primitive changes for ONE file in a commit's patch.

    ``old_path``/``new_path`` are repo-relative; ``old_path is None``
    means the file was created, ``new_path is None`` means it was
    deleted. Binary files carry no changes. Rename headers (which
    `diff-tree` plumbing does not emit — verified live, S29-176/C4)
    would parse as two groups: deleted + created.
    """

    old_path: str | None
    new_path: str | None
    binary: bool = False
    created: bool = False
    deleted: bool = False
    changes: tuple[HunkChange, ...] = ()

    @property
    def changed_paths(self) -> tuple[str, ...]:
        """The paths this group touches in source/target coordinates."""
        paths = []
        if self.old_path:
            paths.append(self.old_path)
        if self.new_path and self.new_path != self.old_path:
            paths.append(self.new_path)
        return tuple(paths)


class MappingKind(Enum):
    """How confidently a change's location transferred to the target
    (the deterministic evidence — never collapsed to one number)."""

    EXACT = "exact"                        # deleted lines survive unchanged in T
    TWO_SIDED_ANCHOR = "two_sided_anchor"  # both neighbors map, strong, in order
    ONE_SIDED_ANCHOR = "one_sided_anchor"  # one neighbor maps strongly
    AMBIGUOUS = "ambiguous"                # candidates exist but a side is weak/out of order
    UNMAPPED = "unmapped"                  # no surviving neighbor maps


@dataclass(frozen=True)
class AnchorEvidence:
    """One anchor of a mapped interval, with its provenance (S29-176/C3:
    the provenance chain rides the evidence, not a side channel)."""

    side: str                    # "before" | "after" | "boundary"
    source_line: int             # 1-based; 0 = the file boundary
    source_text: str             # the anchor line's content in S
    target_line: int | None      # 1-based; None = unmapped
    match_kind: str              # "myers_lcs" (v0)
    duplicate_count: int = 1     # same-content target lines within the window


@dataclass(frozen=True)
class MappedChange:
    """The first-class mapped change (the arc's central type): where one
    primitive edit of S→S' belongs in T, or why it cannot be said."""

    change_id: str
    source_path: str
    source_span: Span
    target_path: str | None
    target_span: Span | None
    operation: ChangeOp
    anchors: tuple[AnchorEvidence, ...]
    mapping_kind: MappingKind
    reject_reason: str | None = None


@dataclass(frozen=True)
class FileMapping:
    """One file's source→target correspondence (the provider seam: v0 is
    exact-path + Myers LCS; rename/content/symbol providers return the
    same shape later)."""

    source_path: str
    target_path: str
    line_pairs: tuple[tuple[int, int], ...]   # 0-based, monotonic, injective
    evidence: str = "exact_path+myers_lcs"
    skip_reason: str | None = None            # e.g. file too large / absent
    #: P2b: the subset of pairs located by the whitespace-normalized
    #: refill (the anchors' match_kind carries the kind; the transport
    #: still compares BYTES). Empty unless the flag is on and refills
    #: fired for this file.
    ws_pairs: tuple[tuple[int, int], ...] = ()


@dataclass(frozen=True)
class MapReport:
    """The full read-only evidence for one commit's patch against one
    target: the audit output the shadow mode exists to produce."""

    source_tree: str
    target_tree: str
    file_mappings: tuple[FileMapping, ...]
    mapped_changes: tuple[MappedChange, ...]

    def counts_by_kind(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for mc in self.mapped_changes:
            counts[mc.mapping_kind.value] = counts.get(mc.mapping_kind.value, 0) + 1
        return counts
