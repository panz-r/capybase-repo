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


@dataclass(frozen=True)
class HunkChange:
    """One primitive change: a delete-run, an insert-run, or a
    replacement (both runs, adjacent in the hunk)."""

    op: ChangeOp
    source_span: Span
    target_span: Span
    deleted_lines: tuple[str, ...]
    inserted_lines: tuple[str, ...]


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
