"""Classification & support policy for conflicted paths.

The orchestrator asks ``Policy`` whether a path/conflict type is supported.
Unsupported paths are collected and escalated without touching the model,
keeping the resolver focused on its supported vertical slice.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from capybase.conflict_extractor import SkippedPath, looks_like_text_via_stages
from capybase.git_backend import GitBackend, UnmergedPath

# The git unmerged modes capybase attempts — a fixed property of the
# resolver, NOT a config knob. All four ride: UU is the marker path; AA
# (add/add) rides the marker path with an empty base (s27-48's doctrine;
# the extractor degrades the missing stage-1 read) — omitting it
# re-creates the s27-67b regression where _synthesize_mode relabeled
# {2,3}-without-base from "UU" to "AA" and a mode gate dropped every
# genuine add/add the extractor was built to resolve (clap-0011 escalated
# at step 1 in 36s on .gitignore+README.md). AU/UA are the whole-file
# modify/delete shapes. The config key was removed for exactly the
# s27-68/71 reason: a stale narrower pin in a loaded capybase.toml
# silently disabled capabilities for CLI runs while eval harnesses
# (which bypass the file) kept passing.
SUPPORTED_CONFLICT_MODES = frozenset({"UU", "AA", "AU", "UA"})


@dataclass
class PolicyDecision:
    supported: list[UnmergedPath] = field(default_factory=list)
    skipped: list[SkippedPath] = field(default_factory=list)


class Policy:
    def __init__(
        self,
        git: GitBackend,
        *,
        supported_file_kinds: set[str],
    ) -> None:
        self.git = git
        self.supported_file_kinds = supported_file_kinds

    def classify(self, unmerged: list[UnmergedPath]) -> PolicyDecision:
        decision = PolicyDecision()
        for entry in unmerged:
            # RR26-36: the mode normalizes (strip + upper) — git emits
            # uppercase XY codes but a hand-built or parsed-elsewhere
            # UnmergedPath may carry "uu"; the skip reason still names
            # the ORIGINAL spelling (identity in telemetry)
            norm_mode = str(entry.mode).strip().upper()
            if norm_mode not in SUPPORTED_CONFLICT_MODES:
                decision.skipped.append(
                    SkippedPath(entry.path, f"unsupported conflict mode {entry.mode}")
                )
                continue
            # AU/UA are whole-file modify/delete conflicts: one side deleted the
            # path, the other modified it. Git leaves the modified version in the
            # worktree, so the text check still works — the absent (deleting) side
            # has no stage blob and is represented as empty text by the extractor.
            # RR26-36: the text gate is UNCONDITIONAL — it used to run
            # only when supported_file_kinds carried the literal
            # "text", so a config listing the knob's apparent meaning
            # ({"python"}) silently DISABLED the binary gate: .so/.png
            # conflicts rode into text merge algorithms (UTF-8 decode
            # crashes, binary corruption). Binary corruption is not a
            # legitimate configuration; the knob can no longer turn
            # the gate off.
            if not self._is_text(entry.path):
                decision.skipped.append(SkippedPath(entry.path, "non-text file"))
                continue
            decision.supported.append(entry)
        return decision

    def _is_text(self, path: str) -> bool:
        # RR20-68: this gate runs FIRST in the orchestrator pipeline,
        # so the absent-worktree AU/UA shape false-skipped here as
        # "non-text file" before the extractor's RR15-25 fallback ever
        # saw the path — one shared worktree-first/stage-blob law.
        return looks_like_text_via_stages(self.git, path)
