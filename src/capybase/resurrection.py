"""Silent-resurrection detection: did a clean merge undo a deliberate deletion?

Git's 3-way merge can resolve *cleanly* (no conflict markers) while resurrecting
dead code the ``onto`` branch deliberately deleted — because the replayed branch
predates the cleanup. Git sees no conflict; capybase historically saw no conflict
either, and the cleanup was silently undone. This module finds that case.

The core logic (:func:`merge_intent.detect_resurrection`) is pure and git-free;
this module is the git layer that feeds it the right blobs:

- :func:`scan_resurrections` — the end-of-rebase scan. For every path the
  ``onto`` branch DELETED since the merge-base (the cleanup intent), fetch the
  base / onto / result blobs and check whether the result brought any of the
  deleted content back.

It returns :class:`ResurrectionFinding` records (path, the deleting commit's
subject, the resurrected blocks, similarity). It never raises — git errors are
swallowed and reported as an empty findings list, since resurrection detection
is advisory (it must never break a rebase that would otherwise succeed).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from capybase.materialization import blob_in_tree
from capybase.merge_intent import (
    ResurrectedBlock,
    classify_deletion_stability,
    detect_resurrection,
)
from capybase.merge_intent import _SIDE_CHURN_MULTISETH_LINES

#: The scan declines a path past this many lines (the histogram seam's
#: cross-product memory; see scan_resurrections). The same count the
#: other two callers of that seam decline at.
_SCAN_MAX_LINES = _SIDE_CHURN_MULTISETH_LINES

#: Lockfile suffixes AND NAMES exempt from resurrection scanning
#: (see scan_resurrections). RR20-42: npm/pnpm/yarn lockfiles carry no
#: lock-ish SUFFIX — package-lock.json and pnpm-lock.yaml end in
#: .json/.yaml — so the suffix guard missed them and a dependency
#: entry reappearing after a version bump SAFE_STOPped the whole
#: rebase on merge noise (the exact false positive the guard exists
#: to prevent).
_LOCKFILE_SUFFIXES = (".lock", ".sum")
_LOCKFILE_NAMES = frozenset({
    "package-lock.json", "npm-shrinkwrap.json", "pnpm-lock.yaml",
    "yarn.lock", "composer.lock", "poetry.lock", "Gemfile.lock",
    "pipfile.lock", "packages.lock.json",
})

if TYPE_CHECKING:
    from capybase.git_backend import GitBackend


@dataclass
class ResurrectionFinding:
    """One path where the merge result resurrected deliberately-deleted content.

    ``deleting_commit`` is the subject of the upstream commit that removed the
    content (the cleanup), for the bundle/journal to report. ``blocks`` are the
    specific resurrected regions, largest-first. ``path`` is the repo-relative
    path. Empty ``blocks`` (shouldn't happen post-filter) means a path was a
    candidate but no block cleared the thresholds.
    """

    path: str
    deleting_commit: str = ""
    blocks: list[ResurrectedBlock] = field(default_factory=list)

    @property
    def resurrected_line_count(self) -> int:
        """Total lines of deliberately-deleted content that came back."""
        return sum(b.block_line_count for b in self.blocks)


def scan_resurrections(
    git: "GitBackend",
    *,
    base_oid: str,
    onto_oid: str,
    result_oid: str,
    replayed_oid: str | None = None,
    min_block_lines: int = 3,
    min_coverage: float = 0.85,
    history_depth: int = 50,
    exclude_paths: set[str] | None = None,
    on_oversized=None,
) -> list[ResurrectionFinding]:
    """Find content either side deleted (vs ``base_oid``) that ``result`` resurrected.

    This is the end-of-rebase scan. ``base_oid`` is the merge-base of the
    original branch and ``onto`` (the common ancestor — before either side
    diverged). ``onto_oid`` is the upstream tip. ``result_oid`` is the
    post-rebase HEAD. ``replayed_oid`` (optional) is the original branch tip —
    when provided, BOTH sides' deletions are checked (the replayed branch may
    have its own cleanups the merge could undo).

    For each path a branch changed since the merge-base (deleted OR modified —
    a cleanup can delete a block *within* a file, not just a whole file), we
    fetch the base/side/result blobs and run the pure
    :func:`detect_resurrection` to find candidate resurrected blocks. Then,
    when ``history_depth > 0``, each candidate is verified against the deleting
    branch's bounded commit history via :func:`classify_deletion_stability`:
    **stable** deletions (removed and never re-added on that branch) are
    flagged, and so are the deletions whose stability could not be checked —
    depth 0, or the bounded walk failed — recorded ``unknown`` and flagged
    with the stable ones, never a pass a bundle reader trusts. Transient
    absences (deleted then re-added) are filtered out, reducing false
    positives.

    ``exclude_paths`` are paths the caller ALREADY reviewed and deliberately
    kept — typically a modify/delete conflict resolved via block-capture's
    ``keep_block``.

    Returns one :class:`ResurrectionFinding` per path with a hit, sorted by
    resurrected-line count (largest first). Empty when nothing was deleted, none
    of the deletions came back, or a side read failed while the tree still named
    the path (a failed read is declined, never mined as the side's empty value) —
    the common, safe case. Never raises.
    """
    excluded = exclude_paths or set()
    findings: list[ResurrectionFinding] = []
    _finding_by_path: dict[str, ResurrectionFinding] = {}

    # Check both sides: onto (upstream) and replayed (feature branch).
    sides: list[tuple[str, str]] = [(onto_oid, "onto")]
    if replayed_oid and replayed_oid != onto_oid:
        sides.append((replayed_oid, "replayed"))

    for side_oid, side_label in sides:
        candidate_paths = _changed_paths(git, base_oid, side_oid)
        for path in candidate_paths:
            if path in excluded:
                continue
            # Lockfiles (Cargo.lock, go.sum, ...): a "resurrection" here is a
            # dependency entry reappearing after a version bump — mechanical
            # merge noise, not silently-undone code deletion. The guard's
            # semantics don't apply, and stopping a whole rebase on version
            # pins is a false positive (axum-0017: a 103-marker Cargo.lock
            # conflict SAFE_STOPped on 143 lines of pins).
            if (path.lower().endswith(_LOCKFILE_SUFFIXES)
                    or path.rsplit("/", 1)[-1].lower() in _LOCKFILE_NAMES):
                continue
            base_blob = _blob_text(git, base_oid, path)
            side_blob = _blob_text(git, side_oid, path)
            result_blob = _blob_text(git, result_oid, path)
            if base_blob is None or result_blob is None:
                continue
            # A None side read means the path is absent (a deletion the
            # side expressed — the value the scan mines) or the read
            # FAILED. When the side tree still names the path the read
            # failed: mining it as the side's honest empty value would
            # fabricate a deletion nobody expressed (every base block
            # becomes a removed region), so decline the path.
            if side_blob is None and blob_in_tree(git.repo, side_oid, path):
                continue
            # The histogram seam's memory is the full cross-product of
            # matching line positions, unbounded on a generated file of
            # repeated lines (php-history-0042's end-of-rebase scan over the
            # whole 8.4->8.5 delta: ext/fileinfo/data_file.c, 438K lines,
            # 144 billion candidate pairs, killed the session at 7 GB after
            # the rebase had committed). The same line count side_churn and
            # the deletion-respect swap already decline at; a block-level
            # resurrection scan on such a file was never going to finish.
            if max(len(base_blob.splitlines()),
                   len((side_blob or "").splitlines()),
                   len(result_blob.splitlines())
                   ) > _SCAN_MAX_LINES:
                if on_oversized is not None:
                    try:
                        on_oversized(path)
                    except Exception:  # noqa: BLE001 - telemetry
                        pass
                continue
            candidates = detect_resurrection(
                base_blob,
                side_blob or "",
                result_blob,
                min_block_lines=min_block_lines,
                min_coverage=min_coverage,
            )
            if not candidates:
                continue
            # Convergent-add filter: if the OTHER side independently ADDED the
            # candidate block's content (relative to base), both branches
            # converged on the same addition — not a resurrection. Skip it.
            #
            # Crucially, we compare against the other side's ADDED lines, not
            # its full blob. A resurrection's block came from base, so it also
            # appears verbatim in any side that didn't touch it — checking the
            # full blob would wrongly classify every genuine resurrection as a
            # "convergent addition" (the original bug: onto deleted dead(),
            # replayed never touched it, so replayed's blob still contained it).
            other_oid = replayed_oid if side_label == "onto" else onto_oid
            other_blob = _blob_text(git, other_oid, path) if other_oid else None
            # History-walk stability verification: for each candidate block,
            # check whether the deletion was stable on this branch.
            blob_seq = None
            if history_depth > 0 and candidates:
                # RR25-20: never raise — the docstring's own
                # contract; a GitError from the history walk used
                # to abort the caller's rebase
                try:
                    blob_seq = git.blob_sequence(
                        base_oid, side_oid, path,
                        max_depth=history_depth,
                    )
                except Exception:  # noqa: BLE001 - advisory
                    blob_seq = None
            stable_blocks: list[ResurrectedBlock] = []
            for blk in candidates:
                block_lines = blk.text.splitlines()
                # Convergent-add check: if ALL of the block's non-blank lines
                # were independently ADDED by the other side (not just carried
                # forward from base), both sides converged on the same addition
                # — not a resurrection. Requires 100% match (not 80%) to avoid
                # suppressing genuine resurrections whose block is dominated by
                # generic boilerplate that the other side independently added
                # elsewhere (false negative on the resurrection guard).
                block_nonblank = [ln for ln in block_lines if ln.strip()]
                if block_nonblank and other_blob:
                    # RR22-05: a CONTIGUOUS window, not a line-set — the
                    # set form matched DISPERSED additions (one line here,
                    # another hundreds of lines away in an unrelated
                    # function) and ignored multiplicity (two `}` needs
                    # two added braces), silently waving genuine
                    # resurrections of common idioms through as
                    # "convergent". Convergence means the other side
                    # added the block AS A BLOCK: the nonblank sequence
                    # appears contiguously in the other side AND
                    # nowhere in base (not carried forward — the
                    # old _added_lines set discipline encoded, now structural).
                    other_seq = [ln for ln in other_blob.splitlines()
                                 if ln.strip()]
                    base_seq = [ln for ln in (base_blob or "").splitlines()
                                if ln.strip()]
                    n = len(block_nonblank)

                    def _has_window(seq: list[str]) -> bool:
                        return any(
                            seq[i:i + n] == block_nonblank
                            for i in range(len(seq) - n + 1))

                    if _has_window(other_seq) and not _has_window(base_seq):
                        continue  # convergent addition, not a resurrection
                if blob_seq:
                    stability = classify_deletion_stability(
                        block_lines, blob_seq, min_coverage=min_coverage,
                    )
                else:
                    # no history available (depth 0, or the bounded walk
                    # failed and its error swallowed into no sequence) —
                    # the check did not run, so record UNKNOWN, never a
                    # pass written as "stable" a bundle reader trusts
                    stability = "unknown"
                # flag on both: the conservative alarm is the direction
                # (default-flagged); "unknown" marks a check that could
                # not refine, not a verified-stable deletion
                if stability in ("stable", "unknown"):
                    # Enrich the block with stability info for the journal.
                    enriched = ResurrectedBlock(
                        text=blk.text,
                        base_span=blk.base_span,
                        coverage=blk.coverage,
                        result_line_count=blk.result_line_count,
                        block_line_count=blk.block_line_count,
                        extra={
                            **blk.extra,
                            "stability": stability,
                            "deleting_side": side_label,
                        },
                    )
                    stable_blocks.append(enriched)
            if stable_blocks:
                # RR16-47: attribute with a pickaxe needle — the
                # first distinctive line of the deleted content — so
                # a later cosmetic edit to the same file cannot
                # hijack the "removed by" attribution.
                # RR18-17: 'distinctive' is enforced, not assumed —
                # the old first-non-blank pick grabbed trivial
                # tokens ('}', 'pass', 'return None', 'import os'),
                # and git log -S<trivial> matches ANY commit that
                # changed that token's count in the file, so a
                # cosmetic reformat hijacked the attribution anyway.
                # A needle must be long enough to be rare and not a
                # structural delimiter; blocks with no such line
                # attribute no subject (honest None beats a wrong
                # name).
                _TRIVIAL_TOKENS = frozenset({
                    "}", "{", "pass", "return", "return None",
                    "break", "continue", "else:", "endif", "end",
                    ");", "]", "import os", "return 0",
                    # RR25-20: the ambient boolean/null returns —
                    # upstream_check's _AMBIENT_SINGLE_LINES class;
                    # 'return False' is 12 chars and pickaxed every
                    # unrelated commit that touched a boolean
                    "return false", "return true", "return null",
                    "return False", "return True", "return -1",
                    "return 1", "return 0;", "import sys",
                })
                _COMMENT_PREFIXES = ("#", "//", "/*", "*",
                                     "<!--", "--")
                needle = ""
                for blk in stable_blocks:
                    for ln in blk.text.splitlines():
                        candidate = ln.strip()
                        if candidate.startswith(_COMMENT_PREFIXES):
                            continue
                        if (len(candidate) >= 8
                                and candidate not in _TRIVIAL_TOKENS):
                            needle = candidate
                            break
                    if needle:
                        break
                subject = _deleting_commit_subject(
                    git, base_oid, side_oid, path, needle=needle)
                # RR17-08: ONE finding per path — both sides commonly
                # touch the same file, and per-side appends produced
                # duplicate path entries that dict-by-path consumers
                # silently collapsed (hiding one side's resurrected
                # blocks) while splitting the resurrected line count.
                # The sides' blocks merge into the path's one finding;
                # the first side's attribution stands.
                existing = _finding_by_path.get(path)
                if existing is not None:
                    # RR39-36: display-safe at the boundary (the
                    # needle for THIS side was already drawn faithful)
                    existing.blocks.extend(
                        _display_safe(b) for b in stable_blocks)
                    # RR25-20: the merge must keep BOTH invariants —
                    # largest-first (the docstring's law; extend left
                    # the blocks in side-append order) and a
                    # populated attribution (an EMPTY first-side
                    # subject was retained while the second side's
                    # was silently discarded; distinct non-empty
                    # subjects now both ride, joined)
                    existing.blocks.sort(
                        key=lambda b: b.block_line_count,
                        reverse=True)
                    if subject:
                        if not existing.deleting_commit:
                            existing.deleting_commit = subject
                        elif subject not in existing.deleting_commit:
                            existing.deleting_commit = (
                                existing.deleting_commit
                                + "; " + subject)
                else:
                    # RR39-36: the FINDING's stored text is
                    # display-safe (lone surrogates would crash the
                    # review bundle's UTF-8 write) — the needle pick
                    # and every comparison above rode the faithful
                    # bytes.
                    f = ResurrectionFinding(
                        path=path, deleting_commit=subject,
                        blocks=[_display_safe(b)
                                for b in stable_blocks])
                    _finding_by_path[path] = f
                    findings.append(f)
    findings.sort(key=lambda f: f.resurrected_line_count, reverse=True)
    return findings


# ---------------------------------------------------------------------------
# git helpers (never raise; advisory detection must not break a rebase)
# ---------------------------------------------------------------------------


def _changed_paths(git: "GitBackend", base_oid: str, onto_oid: str) -> list[str]:
    """Paths that differ between ``base_oid`` and ``onto_oid``.

    Uses ``git diff --name-only`` between the two revisions. We return ALL
    changed paths (not just deletions): a cleanup can delete a block *within* a
    still-existing file, and the pure :func:`detect_resurrection` finds those
    intra-file block deletions at block level. Pure additions (base absent) are
    filtered out upstream (``base_blob is None`` skip), since they can't be a
    resurrection of base content. Returns ``[]`` on any error.
    """
    try:
        return git.files_changed_between(base_oid, onto_oid)
    except Exception:  # noqa: BLE001 - RR25-20: never raise
        return []


def _blob_text(git: "GitBackend", rev: str, path: str) -> str | None:
    """Decoded content of ``path`` at ``rev``, or None if absent."""
    try:
        raw = git.blob_at(rev, path)
    except Exception:  # noqa: BLE001 - RR25-20: never raise
        return None
    if raw is None:
        return None
    # RR39-36: SURROGATEESCAPE, the seeds family's own fix —
    # errors="replace" collapsed byte-distinct contents (\xe9 vs
    # \xea both -> U+FFFD): the equality tests in detect_resurrection
    # then certified byte-distinct content as "resurrected", and a
    # U+FFFD-poisoned needle matched no raw bytes (the pickaxe fell
    # to --diff-filter=D and the attribution hijacked). The findings'
    # stored text is sanitized for display at the mint; the needle
    # pick and every comparison ride the faithful bytes.
    return raw.decode("utf-8", errors="surrogateescape")


def _display_safe(blk):
    """RR39-36: the finding's stored block text, display-safe.

    The scan rides surrogateescape-decoded blobs (byte-faithful
    comparisons and needles); lone surrogates would crash the review
    bundle's UTF-8 write, so the stored text re-encodes to the raw
    bytes and decodes with the display-safe replacement."""
    import dataclasses
    return dataclasses.replace(
        blk, text=blk.text.encode(
            "utf-8", "surrogateescape").decode("utf-8", "replace"))


def _deleting_commit_subject(
    git: "GitBackend", base_oid: str, onto_oid: str, path: str,
    needle: str = "",
) -> str:
    """The subject of the commit in ``base_oid..onto_oid`` that removed ``path``.

    For the bundle/journal attribution ("removed by <commit>"). Advisory: empty
    string on any failure.

    RR16-47: the last commit TOUCHING the path is not necessarily the
    one that DELETED the block — this detector's dominant class is
    INTRA-FILE block deletions (the module's own doc), where the file
    lives on and any later cosmetic edit to it hijacked the
    attribution (probe: 'B: fix typo' named as the deleter of A's
    cleanup). With a ``needle`` (a distinctive deleted line), git's
    pickaxe (-S) names the commit that changed that line's occurrence
    count — the deletion itself; whole-file deletions are confirmed
    by --diff-filter=D; the bare last-touch is the final fallback
    (the blueprint's filter alone would have EMPTIED the attribution
    for every intra-file finding, the common case)."""
    def _log(*extra):
        return git._run_ok(  # noqa: SLF001
            ["log", "-1", "--format=%s", *extra,
             f"{base_oid}..{onto_oid}", "--", path],
            what="git log (deleting commit)",
        ).strip()
    try:
        if needle:
            out = _log(f"-S{needle}")
            if out:
                return out
        out = _log("--diff-filter=D")
        if out:
            return out
        return _log()
    except Exception:  # noqa: BLE001 - advisory attribution
        return ""
