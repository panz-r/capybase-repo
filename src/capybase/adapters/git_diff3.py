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


def _run_merge_file(
    base_text: str, ours_text: str, theirs_text: str, algorithm: str,
) -> tuple[int, str, tuple[str, str, str]] | None:
    """RR37-02: ONE runner for both merge-file twins — the temp files,
    RR17-46's surrogateescape both ways, RR22-33's plumbing_env, and the
    exit-code validation in a single seat (the skeleton twin had missed
    the env law and the clean-merge verdict). ``(rc, stdout_text,
    labels)``, or None on any failure the callers treat as
    git-unavailable. RR42-02: the (ours, base, theirs) marker labels
    carry a per-run nonce, so the parser recognizes git's own markers by
    exact label — content cannot forge them."""
    import secrets
    nonce = secrets.token_hex(8)
    labels = (f"capy-ours-{nonce}", f"capy-base-{nonce}",
              f"capy-theirs-{nonce}")
    try:
        from capybase.process_hygiene import scratch_dir
        with tempfile.TemporaryDirectory(dir=scratch_dir()) as td:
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
            # -p prints to stdout; --diff3 includes the base section; -q
            # suppresses the "CONFLICT" stderr message. Exit 0 = no
            # conflict, 1 = conflict, >1 = error. ``-c diff.algorithm=``
            # selects the xdiff backend used for the base↔ours/base↔theirs
            # alignment. Note ``-c`` and its value are separate argv
            # elements (no shell) — combining them into one arg makes git
            # reject it as an "unknown option".
            proc = subprocess.run(
                [
                    "git",
                    "-c", f"diff.algorithm={algorithm}",
                    "merge-file", "--diff3", "-p", "-q",
                    "-L", labels[0], "-L", labels[1], "-L", labels[2],
                    str(ours_p), str(base_p), str(theirs_p),
                ],
                capture_output=True, stdin=subprocess.DEVNULL, timeout=30,
                # RR22-33: the house law — every git invocation in this
                # codebase runs under plumbing_env() (GIT_DIR and friends
                # scrubbed). CALIBRATED: merge-file is repo-independent —
                # this is env hygiene, not a reachable-crash fix.
                env=plumbing_env(),
            )
            stdout_text = proc.stdout.decode("utf-8", "surrogateescape")
            # git merge-file exit codes: 0 = clean merge, 1-127 = number
            # of conflicts found, negative = signal death, 255 = error.
            # Only 0-127 are valid conflict counts; anything else is an
            # error → None so callers fall back to raw sides instead of
            # treating error output as a clean merge (empty stdout → []
            # → "clean merge" false positive).
            if proc.returncode < 0 or proc.returncode > 127:
                return None
            return proc.returncode, stdout_text, labels
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError,
            UnicodeError):
        return None


def merge_file_union(
    base_text: str,
    ours_text: str,
    theirs_text: str,
    *,
    timeout: int = 10,
) -> str | None:
    """Run ``git merge-file -p --union`` through the carrier-safe runner.

    Uses ``scratch_dir()``, ``surrogateescape`` both ways, ``stdin=DEVNULL``,
    and ``plumbing_env()`` so non-UTF-8 carrier bytes round-trip and no temp
    files leak on error. Returns merged text on rc 0 or 1, else None."""
    try:
        from capybase.process_hygiene import scratch_dir
        with tempfile.TemporaryDirectory(dir=scratch_dir()) as td:
            tdp = Path(td)
            base_p = tdp / "base"
            ours_p = tdp / "ours"
            theirs_p = tdp / "theirs"
            base_p.write_text(base_text, encoding="utf-8",
                              errors="surrogateescape")
            ours_p.write_text(ours_text, encoding="utf-8",
                              errors="surrogateescape")
            theirs_p.write_text(theirs_text, encoding="utf-8",
                                errors="surrogateescape")
            proc = subprocess.run(
                [
                    "git", "merge-file", "-p", "--union",
                    str(ours_p), str(base_p), str(theirs_p),
                ],
                capture_output=True, stdin=subprocess.DEVNULL,
                timeout=timeout, env=plumbing_env(),
            )
            if proc.returncode not in (0, 1):
                return None
            out = proc.stdout.decode("utf-8", "surrogateescape")
            return out if out else None
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError,
            UnicodeError):
        return None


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
    run = _run_merge_file(
        base_text, ours_text, theirs_text,
        _validated_algorithm(diff_algorithm))
    if run is None:
        return None
    rc, stdout_text, labels = run
    if rc == 0:
        # No conflict — the sides merge cleanly.
        return []
    return _counted(_parse_diff3(stdout_text, labels=labels,
                                 sides=(base_text, theirs_text)), rc)


def merge_file_diff3_with_skeleton(
    base_text: str,
    ours_text: str,
    theirs_text: str,
    *,
    diff_algorithm: str | None = None,
) -> tuple[list[Diff3Block], str, tuple[str, str, str]] | None:
    """Like :func:`merge_file_diff3` but also returns the merged skeleton.

    The skeleton is ``git merge-file --diff3 -p``'s full output — the clean
    merge with conflict blocks still in marker form. Filling a block's
    marker region with a resolution and keeping everything else yields a
    splice-compatible full-region text (the SBCR refined search's
    reconstruction path). Same return contract otherwise: ``None`` on git
    failure; ``([], merged, labels)`` when the sides merge cleanly. The
    run's nonce ``labels`` ride along so a consumer that re-walks the
    skeleton recognizes git's own markers by label, as the parser does —
    a marker-SHAPED content line in the clean merge is content.
    """
    algorithm = _validated_algorithm(diff_algorithm)
    run = _run_merge_file(base_text, ours_text, theirs_text, algorithm)
    if run is None:
        return None
    rc, stdout_text, labels = run
    if rc == 0:
        # RR37-02: git's OWN clean-merge verdict stands — a merge whose
        # CONTENT happens to carry a literal marker block is still clean;
        # re-parsing the clean output read the example as a phantom
        # add/add conflict and combination search shipped the merge with
        # the example's marker lines DELETED.
        return [], stdout_text, labels
    # RR24-11: a truncated stream parses to None — the contract is
    # None-for-failure, never (None, text): the SBCR consumer's
    # `if result is None` guard missed the 2-tuple, `not blocks` on the
    # None read CLEAN, and the CORRUPT skeleton (unclosed markers)
    # shipped as a 1.0-fitness clean merge into the working tree.
    parsed = _counted(_parse_diff3(stdout_text, labels=labels,
                                   sides=(base_text, theirs_text)), rc)
    if parsed is None:
        return None
    return parsed, stdout_text, labels


def _counted(parsed: list[Diff3Block] | None,
             rc: int) -> list[Diff3Block] | None:
    """RR42-02: git's exit code IS its conflict count (truncated at
    127) — a parse that found a different number of blocks read
    something other than git's markers, and is refused (never a clean
    ``[]`` on a run git says conflicted)."""
    if parsed is None:
        return None
    if (len(parsed) < 127 if rc >= 127 else len(parsed) != rc):
        return None
    return parsed


def _contiguous_in(part: list[str], text: str) -> bool:
    """True when ``part`` is a contiguous run of ``text``'s lines
    (terminator-blind: RR40-35's trailing-\\r law)."""
    if not part:
        return True
    hay = [ln.rstrip("\r") for ln in text.split("\n")]
    want = [ln.rstrip("\r") for ln in part]
    n = len(want)
    return any(hay[s:s + n] == want for s in range(len(hay) - n + 1))


def _parse_labeled_diff3(
    merged: str, labels: tuple[str, str, str],
    sides: tuple[str, str] | None,
) -> list[Diff3Block] | None:
    """RR42-02: the block grammar read from git's OWN markers.

    The open, base and close markers carry the run's nonce labels, so
    only an exact-label line transitions — a content line shaped like a
    marker (an RST underline, a quoted ``>>>>>>>``) is content. The
    divider is git's one unlabeled marker: the single ``=======`` after
    the base marker is it; when the base or theirs section itself
    carries a seven-``=`` line, the divider is the position whose base
    and theirs parts are each a contiguous run of their side's text,
    and an unresolvable tie refuses (None — the callers' fall back to
    the raw sides)."""
    lab_open = f"<<<<<<< {labels[0]}"
    lab_base = f"||||||| {labels[1]}"
    lab_close = f">>>>>>> {labels[2]}"
    lines = merged.split("\n")
    blocks: list[Diff3Block] = []
    i = 0
    while i < len(lines):
        if lines[i].rstrip("\r") != lab_open:
            i += 1
            continue
        j = i + 1
        while j < len(lines) and lines[j].rstrip("\r") != lab_close:
            j += 1
        if j >= len(lines):
            return None  # RR20-21: truncated output, never a clean verdict
        region = lines[i + 1:j]
        stripped = [ln.rstrip("\r") for ln in region]
        if stripped.count(lab_base) != 1:
            return None
        b = stripped.index(lab_base)
        after = region[b + 1:]
        cands = [k for k, ln in enumerate(after) if ln.rstrip("\r") == "======="]
        if len(cands) > 1 and sides is not None:
            cands = [k for k in cands
                     if _contiguous_in(after[:k], sides[0])
                     and _contiguous_in(after[k + 1:], sides[1])]
        if len(cands) != 1:
            return None
        k = cands[0]
        blocks.append(Diff3Block(
            ours="\n".join(region[:b]),
            base="\n".join(after[:k]),
            theirs="\n".join(after[k + 1:]),
        ))
        i = j + 1
    return blocks


def _parse_diff3(
    merged: str,
    labels: tuple[str, str, str] | None = None,
    sides: tuple[str, str] | None = None,
) -> list[Diff3Block] | None:
    """Parse ``git merge-file --diff3`` output into conflict blocks.

    The format is::

        <<<<<<< file
        ours lines
        ||||||| file
        base lines
        =======
        theirs lines
        >>>>>>> file

    With ``labels`` (the runner's nonce labels — every production
    caller) the grammar is read from git's own markers
    (:func:`_parse_labeled_diff3`, RR42-02). Without them (hand-built
    marker text) the shape-classified legacy walk below runs.
    """
    if labels is not None:
        return _parse_labeled_diff3(merged, labels, sides)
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
            ["git", "--version"], capture_output=True, text=True,
            stdin=subprocess.DEVNULL, timeout=5, env=plumbing_env(),
        )
        return proc.returncode == 0
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return False
