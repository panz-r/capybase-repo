"""The patch-map layer (the ODB-arc's sibling: the read-only
source→target mapping primitive, S29-175/176).

Milestone 1 is read-only by construction: parse a commit's patch into
typed change groups (parser), compute the monotonic LCS line
correspondence between two file versions (lcs), and — in the P3/P4
rounds — classify where every primitive change would belong in the
target. Nothing here mutates a repository.
"""

from capybase.patch_map.types import (
    AnchorEvidence,
    ChangeGroup,
    ChangeOp,
    FileMapping,
    HunkChange,
    MapReport,
    MappingKind,
    MappedChange,
    Span,
)
from capybase.patch_map.parser import parse_patch
from capybase.patch_map.lcs import DiffBudgetExceeded, map_lines
from capybase.patch_map.mapper import map_patch, map_versions
from capybase.patch_map.residual import MappedConflict, extract_residuals
from capybase.patch_map.compose import (
    ComposeReason,
    ComposeVerdict,
    Composed,
    compose_triple,
)

__all__ = [
    "AnchorEvidence",
    "ChangeGroup",
    "ChangeOp",
    "FileMapping",
    "HunkChange",
    "MapReport",
    "MappingKind",
    "MappedChange",
    "MappedConflict",
    "Span",
    "parse_patch",
    "map_lines",
    "map_patch",
    "map_versions",
    "extract_residuals",
    "ComposeReason",
    "ComposeVerdict",
    "Composed",
    "compose_triple",
    "DiffBudgetExceeded",
]
