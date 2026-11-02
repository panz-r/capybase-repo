"""Canonical 3-way conflict markers via ``git merge-file --diff3``.

Git's own merge algorithm sometimes resolves adjacent non-conflicting lines
that the worktree's raw ``<<<<<<<`` markers still show as part of the conflict
block. Running ``git merge-file --diff3`` on the three stage blobs produces the
*tightest* text boundaries git itself would use, with the ``|||||||`` base
section inline. This gives the model the minimal conflict region — less
distraction for a 3B model prone to "lost in the middle."

The module is a thin subprocess wrapper: it writes the three blobs to temp
files, runs ``git merge-file --diff3 -p``, and parses the result into
``Diff3Block`` objects (each a minimal conflict with base/ours/theirs sections).
Falls back to ``None`` on any error so the extractor keeps using the worktree
markers.

Diff algorithm: ``git merge-file`` honors the ``diff.algorithm``
config, which selects the xdiff backend used to align base↔ours and base↔theirs
before the 3-way merge. **Histogram** is the default here — it anchors on rare
(low-frequency) lines, producing more stable, tighter conflict regions than
Myers on noisy code (prior findings a conflict-size reduction in ~10% of
merges that had conflicts). Patience/minimal/myers are selectable fallbacks.
"""

from __future__ import annotations

import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from capybase.lookahead import plumbing_env

# The four xdiff backends git accepts for ``diff.algorithm``. Histogram is the
# recommended default; the others are selectable fallbacks for
# pathological cases or minimal-edit-script diagnostics. Validated before use so
# an unknown value from config never reaches the subprocess.
DIFF_ALGORITHMS = ("myers", "patience", "histogram", "minimal")
DEFAULT_DIFF_ALGORITHM = "histogram"


def _validated_algorithm(algorithm: str | None) -> str:
    """Return a git-accepted ``diff.algorithm`` value, else the default.

    Rejects anything outside the allowlist (including the empty string) so a
    malformed config value can't inject flags into the subprocess. Falls back to
    the histogram default rather than erroring — marker refinement is advisory.
    """
    if algorithm in DIFF_ALGORITHMS:
        return algorithm
    return DEFAULT_DIFF_ALGORITHM


@dataclass(frozen=True)
class Diff3Block:
    """One minimal conflict block from ``git merge-file --diff3``.

    ``base`` is the common-ancestor section (between ``|||||||`` and ``=======``);
    ``ours`` is the CURRENT/upstream side; ``theirs`` is the REPLAYED side.
    """

    ours: str
    base: str
    theirs: str


def merge_file_diff3(
    base_text: str,
    ours_text: str,
    theirs_text: str,
    *,
    diff_algorithm: str | None = None,
) -> list[Diff3Block] | None:
    """Run ``git merge-file --diff3`` and parse the conflict blocks.

    Returns the list of minimal conflict blocks, or ``None`` if git is
    unavailable or the command fails. An empty list means git successfully
    merged the blobs with no conflicts (the sides are compatible) — in that
    case the caller should use the merged result directly.

    ``diff_algorithm`` selects the xdiff backend: one of
    ``DIFF_ALGORITHMS`` (default histogram). It is passed via ``-c
    diff.algorithm=<alg>`` rather than a positional flag because
    ``merge-file`` predates the ``--diff-algorithm`` plumbing option on older
    gits; the ``-c`` form works on every version and is exactly how git's own
    config-driven selection behaves. An unknown value silently falls back to
    histogram — refinement is advisory and must never hard-fail the merge.
    """
    algorithm = _validated_algorithm(diff_algorithm)
    try:
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            base_p = tdp / "base"
            ours_p = tdp / "ours"
            theirs_p = tdp / "theirs"
            # RR17-46: the house convention decodes git content with
            # surrogateescape; writing it back must ESCAPE THE SAME
            # WAY or non-UTF-8 bytes crash write_text (strict) with
            # UnicodeEncodeError — a ValueError the belt below never
            # caught. surrogateescape round-trips the original bytes.
            base_p.write_text(base_text, encoding="utf-8",
                              errors="surrogateescape")
            ours_p.write_text(ours_text, encoding="utf-8",
                              errors="surrogateescape")
            theirs_p.write_text(theirs_text, encoding="utf-8",
                                errors="surrogateescape")
            # -p prints to stdout; --diff3 includes the base section; -q suppresses
            # the "CONFLICT" stderr message. Exit 0 = no conflict, 1 = conflict,
            # >1 = error. ``-c diff.algorithm=<alg>`` selects the xdiff backend
            # used for the base↔ours/base↔theirs alignment. Note ``-c`` and its
            # value are separate argv elements (no shell) — combining them into
            # one arg makes git reject it as an "unknown option".
            proc = subprocess.run(
                [
                    "git",
                    "-c", f"diff.algorithm={algorithm}",
                    "merge-file", "--diff3", "-p", "-q",
                    str(ours_p), str(base_p), str(theirs_p),
                ],
                capture_output=True,
                timeout=30,
                # RR22-33: the house law — every git invocation in this
                # codebase runs under plumbing_env() (GIT_DIR and
                # friends scrubbed); this was the sole exception.
                # CALIBRATED: merge-file is repo-independent and
                # tolerated ambient GIT_DIR=.git at cwd=/tmp in the
                # live probe (rc 1, a normal conflict) — the report's
                # 'fatal: not a git repository' did not reproduce;
                # this is env hygiene, not a reachable-crash fix.
                env=plumbing_env(),
            )
            # RR17-46: text=True strict-decodes git's stdout — the
            # echoed non-UTF-8 file bytes crash subprocess.run with
            # UnicodeDecodeError (uncatched); decode with the house
            # surrogateescape instead
            stdout_text = proc.stdout.decode(
                "utf-8", "surrogateescape")
            # git merge-file exit codes: 0 = clean merge, 1-127 = number of
            # conflicts found, negative = signal death, 255 = error (e.g.
            # permission denied, I/O failure). Only 0-127 are valid conflict
            # counts; anything else is an error → return None so callers fall
            # back to raw sides instead of treating error output as a clean
            # merge (empty stdout → [] → "clean merge" false positive).
            if proc.returncode < 0 or proc.returncode > 127:
                return None
            if proc.returncode == 0:
                # No conflict — the sides merge cleanly.
                return []
            return _parse_diff3(stdout_text)
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError,
            UnicodeError):
        return None


def merge_file_diff3_with_skeleton(
    base_text: str,
    ours_text: str,
    theirs_text: str,
    *,
    diff_algorithm: str | None = None,
) -> tuple[list[Diff3Block], str] | None:
    """Like :func:`merge_file_diff3` but also returns the merged skeleton.

    The skeleton is ``git merge-file --diff3 -p``'s full output — the clean
    merge with conflict blocks still in marker form. Filling a block's
    marker region with a resolution and keeping everything else yields a
    splice-compatible full-region text (the SBCR refined search's
    reconstruction path). Same return contract otherwise: ``None`` on git
    failure; ``([], merged)`` when the sides merge cleanly.
    """
    algorithm = _validated_algorithm(diff_algorithm)
    try:
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            base_p = tdp / "base"
            ours_p = tdp / "ours"
            theirs_p = tdp / "theirs"
            # RR17-46: the house convention decodes git content with
            # surrogateescape; writing it back must ESCAPE THE SAME
            # WAY or non-UTF-8 bytes crash write_text (strict) with
            # UnicodeEncodeError — a ValueError the belt below never
            # caught. surrogateescape round-trips the original bytes.
            base_p.write_text(base_text, encoding="utf-8",
                              errors="surrogateescape")
            ours_p.write_text(ours_text, encoding="utf-8",
                              errors="surrogateescape")
            theirs_p.write_text(theirs_text, encoding="utf-8",
                                errors="surrogateescape")
            proc = subprocess.run(
                [
                    "git",
                    "-c", f"diff.algorithm={algorithm}",
                    "merge-file", "--diff3", "-p", "-q",
                    str(ours_p), str(base_p), str(theirs_p),
                ],
                capture_output=True, timeout=30,
            )
            stdout_text = proc.stdout.decode(
                "utf-8", "surrogateescape")
            if proc.returncode < 0 or proc.returncode > 127:
                return None
            # RR24-11: a truncated stream parses to None — the
            # contract is None-for-failure, never (None, text): the
            # SBCR consumer's `if result is None` guard missed the
            # 2-tuple, `not blocks` on the None read CLEAN, and the
            # CORRUPT skeleton (unclosed markers) shipped as a 1.0
            # -fitness clean merge into the working tree.
            parsed = _parse_diff3(stdout_text)
            if parsed is None:
                return None
            return parsed, stdout_text
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError,
            UnicodeError):
        return None


def _parse_diff3(merged: str) -> list[Diff3Block]:
    """Parse ``git merge-file --diff3`` output into conflict blocks.

    The format is::

        <<<<<<< file
        ours lines
        ||||||| file
        base lines
        =======
        theirs lines
        >>>>>>> file
    """
    blocks: list[Diff3Block] = []
    from capybase.adapters.parsers import is_marker_line
    lines = merged.split("\n")
    i = 0
    while i < len(lines):
        line = lines[i]
        if is_marker_line(line) == "<<<<<<<":
            # Collect until >>>>>>>
            ours_buf: list[str] = []
            base_buf: list[str] = []
            theirs_buf: list[str] = []
            i += 1
            section = "ours"
            closed = False
            while i < len(lines):
                l = lines[i]
                _mk = is_marker_line(l)
                if _mk == "|||||||":
                    section = "base"
                elif _mk == "=======":
                    section = "theirs"
                elif _mk == ">>>>>>>":
                    i += 1
                    closed = True
                    break
                else:
                    if section == "ours":
                        ours_buf.append(l)
                    elif section == "base":
                        base_buf.append(l)
                    elif section == "theirs":
                        theirs_buf.append(l)
                i += 1
            if not closed:
                # RR20-21: an unterminated block is TRUNCATED OUTPUT
                # (pipe limits, signal death mid-write) — the loop
                # above ate the file's remaining suffix into theirs.
                # Refuse with the module's ERROR signal (None — the
                # callers' fall-back-to-raw-sides convention), never
                # []: an empty block list is the CLEAN-MERGE verdict
                # in every caller's contract, and a truncated merge
                # reading as conflict-free would skip resolution
                # entirely (the exact false-clean the returncode
                # guard already fights above).
                return None
            blocks.append(
                Diff3Block(
                    ours="\n".join(ours_buf),
                    base="\n".join(base_buf),
                    theirs="\n".join(theirs_buf),
                )
            )
        else:
            i += 1
    return blocks


def is_available() -> bool:
    """True if the ``git`` binary is runnable (``merge-file`` ships with it)."""
    try:
        proc = subprocess.run(
            ["git", "--version"], capture_output=True, text=True, timeout=5
        )
        return proc.returncode == 0
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return False
