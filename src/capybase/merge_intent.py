"""Merge-intent analysis: what each side of a conflict *did*, and silent-
resurrection detection.

Two pure, git-free analyses that disambiguate the two hardest auto-rebase
failure modes:

1. **Modify/delete ambiguity.** A conflict unit's three sides (base / current
   / replayed) are shown as raw text, but never labelled by what each side
   *did*. When upstream deliberately deleted a block (``current`` empty, base
   non-empty) and the replayed branch kept it, the bundle presents the
   non-empty replayed side as if it were an *addition* — misleading both the
   model and the human. :func:`classify_side` / :func:`direction` label each
   side's intent (``added`` / ``deleted`` / ``modified`` / ``unchanged``) so
   the display and the ``delete_side`` structural rule can act on it.

2. **Silent resurrection.** Git's 3-way merge can resolve *cleanly* (no
   markers) while resurrecting dead code the ``onto`` branch deliberately
   deleted — because the replayed branch predates the cleanup. Git sees no
   conflict; capybase historically saw no conflict either, and the cleanup
   was silently undone. :func:`detect_resurrection` finds content blocks
   present in ``base``, removed by ``ours`` (the deletion intent), that
   reappear in the merge ``result``. The git layer
   (:mod:`capybase.resurrection`) feeds it the right blobs.

Everything here is a pure function of text — no git, no model, no I/O — so the
hard logic is exhaustively unit-testable without a repository. Line diffing
uses histogram diff (:mod:`capybase.diff`, no new dependencies), the same approach
:mod:`structural_resolver` and :mod:`conflict_extractor` already use.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Literal

from capybase.conflict_model import _side_label
from capybase.diff import line_matcher

SideKind = Literal["unchanged", "added", "deleted", "modified"]
DeletionStability = Literal["stable", "transient", "absent"]

# Direction summary kinds. ``modify_delete`` is the dangerous ambiguous case:
# one side deleted base content while the other kept/changed it — exactly the
# edit_file.rs situation where the bundle made a deletion look like an addition.
ConflictKind = Literal[
    "both_unchanged",
    "one_unchanged",
    "modify_delete",
    "delete_delete",
    "both_add",
    "both_modify",
    "add_modify",
]


@dataclass(frozen=True)
class SideDirections:
    """Per-side intent labels + a summary ``kind`` for the whole conflict.

    ``current`` is the upstream/``onto`` side; ``replayed`` is the replayed
    commit side; ``base`` is the common ancestor. ``kind`` classifies the
    conflict shape so callers (the bundle display, the structural resolver's
    ``delete_side`` rule) can branch on it without recomputing the diffs.
    """

    base: SideKind
    current: SideKind
    replayed: SideKind
    kind: ConflictKind
    # Human-readable summary, e.g. "modify/delete: CURRENT_UPSTREAM_SIDE deleted
    # this block". Ready to drop into a bundle / interactive view verbatim.
    summary: str
    # Which side (if any) deliberately deleted base content. None unless a side
    # is classified ``deleted``. Values: "current" | "replayed" | None. When both
    # sides deleted, this is None (delete_delete is not ambiguous).
    deleting_side: Literal["current", "replayed"] | None = None


@dataclass(frozen=True)
class ResurrectedBlock:
    """A block of base content that ``ours`` removed but ``result`` brought back.

    ``coverage`` ∈ [0, 1] is the fraction of the deleted block's lines that
    reappear (contiguously) in ``result`` — 1.0 means the block is back whole.
    ``base_span`` is the 0-based [start, end) line range within ``base``.
    """

    text: str
    base_span: tuple[int, int]
    coverage: float
    result_line_count: int = 0
    # The ``ours`` side's lines that were removed (length of the block), for
    # the caller's size filtering.
    block_line_count: int = 0
    extra: dict = field(default_factory=dict)


# ---------------------------------------------------------------------------
# Side classification
# ---------------------------------------------------------------------------


def _nonblank(lines: list[str]) -> int:
    """Count of non-blank lines — the size signal for classification."""
    return sum(1 for ln in lines if ln.strip())


def classify_side(base: str, side: str) -> SideKind:
    """What ``side`` did to ``base``: unchanged / added / deleted / modified.

    Pure line-diff classification. Definitions:

    - ``unchanged`` — ``side`` is textually identical to ``base`` (the side
      conceded; no edit).
    - ``deleted`` — ``side`` removed base lines and added ~nothing. The pure
      deletion case (includes ``side`` empty while ``base`` non-empty).
    - ``added`` — ``base`` was empty/near-empty and ``side`` grew it. The pure
      addition case.
    - ``modified`` — both insertions and deletions, or a same-size replace.

    The split between ``deleted`` and ``modified`` uses the diff opcodes: if
    the side has deletions but no insertions/replaces (nothing new added), it
    is a clean deletion; if it also adds content it is a modification. This is
    what distinguishes "upstream deleted the block" from "upstream rewrote it".
    """
    base_lines = base.splitlines()
    side_lines = side.splitlines()
    if base_lines == side_lines:
        return "unchanged"

    # An effectively-empty base (no nonblank lines) grown into real content is a
    # pure addition — regardless of stray blank lines, which a naive opcode walk
    # would miscount as a replace/deletion. Check this before the empty-side
    # branch so base="" / base="\n\n" both classify as additions, not modified.
    nb_base = _nonblank(base_lines)
    nb_side = _nonblank(side_lines)
    if nb_base == 0:
        return "added" if nb_side > 0 else "unchanged"

    # Pure deletion: side dropped base content and added nothing of substance.
    # The canonical modify/delete conflict has ``side`` empty with base full.
    if nb_side == 0:
        return "deleted"

    matcher = line_matcher(base_lines, side_lines)
    deleted = 0  # base lines removed
    added = 0  # side lines introduced (insert or replace's b-half)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        if tag == "insert":
            added += j2 - j1
        elif tag == "delete":
            deleted += i2 - i1
        elif tag == "replace":
            deleted += i2 - i1
            added += j2 - j1

    # Addition on a near-empty base (the docstring's "empty/near-empty"):
    # a couple of nonblank lines at most — stray residue, not block
    # identity. RR26-19 calibrated: the OLD unconditional "added" called
    # a 1-line append onto a 100-line base an ADDITION, so direction
    # said both_add ("no shared base in this block") and the resolver
    # routed a two-sided append on substantive code to the INSERTION
    # UNION rule — the house's own sbcr canonical (a 1-line import base,
    # both sides appending one import) stays an addition; a real base
    # keeps its identity and the append is a modification.
    if deleted == 0 and added > 0:
        return "added" if nb_base <= 2 else "modified"
    # Pure deletion: nothing new added; only base content removed.
    if added == 0 and deleted > 0:
        return "deleted"
    if deleted == 0 and added == 0:
        return "unchanged"
    return "modified"


def direction(base: str, current: str, replayed: str) -> SideDirections:
    """Classify both sides' intent and summarize the conflict shape.

    ``current`` is the upstream/``onto`` side, ``replayed`` the replayed commit.
    The returned :class:`SideDirections` carries per-side labels, a summary
    ``kind``, a ready-to-render ``summary`` string, and ``deleting_side``
    (which side, if any, made a clean deletion — the hook for the
    ``delete_side`` structural rule and the bundle annotation).
    """
    cur_kind = classify_side(base, current)
    rep_kind = classify_side(base, replayed)

    cur_deleted = cur_kind == "deleted"
    rep_deleted = rep_kind == "deleted"
    cur_added = cur_kind == "added"
    rep_added = rep_kind == "added"

    deleting_side: Literal["current", "replayed"] | None = None
    if cur_deleted and not rep_deleted:
        deleting_side = "current"
    elif rep_deleted and not cur_deleted:
        deleting_side = "replayed"

    # Determine the summary kind. The delete cases are checked before
    # one_unchanged because a delete vs unchanged is modify/delete (the
    # dangerous ambiguous case), NOT a one-sided concession.
    if cur_kind == "unchanged" and rep_kind == "unchanged":
        kind: ConflictKind = "both_unchanged"
        summary = "both sides identical to base (no real conflict)"
    elif cur_deleted and rep_deleted:
        kind = "delete_delete"
        summary = "both sides deleted this block (no ambiguity)"
    elif cur_deleted or rep_deleted:
        # modify/delete: the dangerous ambiguous case. This includes a delete
        # vs unchanged (one side removed base content, the other kept it), so
        # it must outrank the one_unchanged classification below.
        kind = "modify_delete"
        summary = modify_delete_summary(
            "current" if cur_deleted else "replayed",
            "replayed" if cur_deleted else "current")
    elif cur_kind == "unchanged" or rep_kind == "unchanged":
        kind = "one_unchanged"
        summary = "one-sided change (one side conceded to base)"
    elif cur_added and rep_added:
        kind = "both_add"
        summary = "both sides added content (no shared base in this block)"
    elif (cur_added or rep_added) and not (cur_deleted or rep_deleted):
        kind = "add_modify"
        summary = "one side added, the other modified"
    else:
        kind = "both_modify"
        summary = "both sides modified shared base content"

    return SideDirections(
        base="unchanged",  # base is the reference; it didn't "do" anything
        current=cur_kind,
        replayed=rep_kind,
        kind=kind,
        summary=summary,
        deleting_side=deleting_side,
    )


def modify_delete_summary(deleting: str, other: str) -> str:
    """The modify/delete summary sentence — the classifier's one spelling.

    The sentence reaches the prompts and the escalation bundles; it used to
    be built twice (here in :func:`direction` and re-spelled in
    conflict_extractor's delete_delete re-read), so a wording edit at one
    seat left the other stating the old sentence in the same run. Both
    seats call this; ``deleting``/``other`` are the raw side names.
    """
    return (f"modify/delete: {_side_label(deleting)} DELETED this block; "
            f"{_side_label(other)} kept/changed it")


# ---------------------------------------------------------------------------
# Silent-resurrection detection
# ---------------------------------------------------------------------------


def _removed_regions(base: str, ours: str) -> list[tuple[int, int, list[str]]]:
    """Maximal runs of ``base`` lines that ``ours`` removed.

    Returns ``(base_start, base_end, lines)`` tuples (0-based, end exclusive)
    for each clean deletion — base content that ``ours`` dropped without
    replacing it. ``replace`` opcodes are excluded: those are modifications
    (ours changed the content, so the original is not cleanly "gone"), and a
    rewritten block reappearing in result is a weaker, noisier signal than a
    pure deletion reappearing. Only adjacent ``delete`` runs (already maximal
    in a single opcode) are reported.
    """
    # RR57-31: keepends — the block's own terminators ride along
    # (re-inserted blocks carried LF into possibly-CRLF buffers).
    base_lines = base.splitlines(keepends=True)
    ours_lines = ours.splitlines(keepends=True)
    regions: list[tuple[int, int, list[str]]] = []
    for tag, i1, i2, _j1, _j2 in line_matcher(
        base_lines, ours_lines
    ).get_opcodes():
        if tag == "delete" and i2 > i1:
            regions.append((i1, i2, base_lines[i1:i2]))
    return regions


def _ws_norm(ln: str) -> str:
    # token-preserving: runs collapse to ONE space (RR16-15's calibrated
    # form) — a fused join would equate `return x` with `returnx`
    return " ".join(ln.split())


def _coverage_against(block_lines: list[str], result_lines: list[str]) -> float:
    """Fraction of ``block_lines`` that reappears contiguously in ``result``.

    Uses :meth:`SequenceMatcher.get_matching_blocks` to find how much of the
    deleted block survives in ``result``. A coverage near 1.0 means the block
    is back whole; near 0.0 means it stayed deleted. This is robust to the
    block appearing anywhere in ``result`` and to unrelated surrounding context.

    RR40-28: lines compare WHITESPACE-NORMALIZED — a deleted block
    resurrected RE-INDENTED (moved into a nested scope) matched zero
    lines exactly and slipped past the scanner. ONE equality serves all
    three legs (the result coverage, RR32-11's surviving-twin check, the
    history-stability walk): normalizing only the result leg read a
    re-indented MOVE on the deleting side, and a deletion whose
    re-indented twin survives, as resurrections of correct merges
    (probed — the review pass's split form flagged both). A deleted copy
    resurrected while a re-indented twin survives is RR32-11's own
    documented blind spot (the sum is position-blind: it cannot tell the
    resurrected copy from the twin) — skipped like an exact twin.
    """
    if not block_lines:
        return 0.0
    block_lines = [_ws_norm(ln) for ln in block_lines]
    result_lines = [_ws_norm(ln) for ln in result_lines]
    matcher = line_matcher(block_lines, result_lines)
    # RR16-15 DISPOSITION (reverted after the gate): the SUM semantics
    # is the metric's deliberate design — WOVEN resurrection (the
    # clickhouse-0013 shape, a corpus-calibrated pin: the rewrite
    # interleaves the deleted block's lines among new content) is
    # detected precisely BY the sum; the largest-contiguous-run form
    # made every interleaved resurrection invisible and broke the
    # deletion-respect prune arm. Precision downstream comes from the
    # audit path's convergent-add filter and the prune arm's exact
    # find_block_run gating, not from this metric.
    matched = sum(m.size for m in matcher.get_matching_blocks())
    return matched / len(block_lines)


def detect_resurrection(
    base: str,
    ours: str,
    result: str,
    *,
    min_block_lines: int = 3,
    min_coverage: float = 0.85,
) -> list[ResurrectedBlock]:
    """Find base content that ``ours`` deleted but ``result`` resurrected.

    ``ours`` is the side that expressed a *deletion intent* (typically the
    ``onto``/upstream branch that cleaned up dead code). ``result`` is the
    merged content (typically the post-rebase file). The function reports each
    maximal block of base content that ``ours`` removed — and that reappears
    (at ``>= min_coverage`` line coverage) in ``result``. Blocks smaller than
    ``min_block_lines`` non-blank lines are ignored, since tiny reappearances
    (a lone blank line, a one-line import) are usually coincidental, not a
    resurrection of deliberately-removed code.

    Returns findings sorted largest-first (by block size, then coverage). Empty
    when ``ours`` deleted nothing or none of the deletions came back — i.e. the
    common, safe case. Pure function; no git, no I/O.
    """
    # RR26-19: a non-finite threshold (NaN from telemetry math, inf from
    # a miscomputed config) fails EVERY `cov >= threshold` comparison in
    # IEEE-754 — the detector returned [] and resurrection went blind
    # with no error named. A non-finite value reads as "no configured
    # opinion": the documented default carries; finite values clamp to
    # the ratio's domain.
    cov_threshold = (min_coverage if math.isfinite(min_coverage)
                     else 0.85)
    cov_threshold = max(0.0, min(1.0, cov_threshold))
    result_lines = result.splitlines()
    findings: list[ResurrectedBlock] = []
    _ours_lines = ours.splitlines()
    for start, end, lines in _removed_regions(base, ours):
        if _nonblank(lines) < min_block_lines:
            continue
        # RR32-11: a deletion whose content SURVIVES elsewhere in
        # ours removed a COPY, not the content — a duplicated block's
        # surviving twin satisfied coverage against the deleted copy
        # and a current take (identical to ours, structurally
        # incapable of resurrecting) was declined on identical-twin
        # content, discarding the highest-similarity candidate.
        if _coverage_against(lines, _ours_lines) >= 0.999:
            continue
        cov = _coverage_against(lines, result_lines)
        if cov >= cov_threshold:
            findings.append(
                ResurrectedBlock(
                    text="".join(lines),  # RR57-31: keepends
                    base_span=(start, end),
                    coverage=round(cov, 4),
                    result_line_count=len(result_lines),
                    # RR33-10: the size gate's OWN measure — the raw
                    # len(lines) let 37 blank/separator lines inflate
                    # a 3-line dead function to "brought back 40
                    # line(s)" (~13x), ranked blank-padded blocks
                    # above code-dense ones in the largest-first
                    # sorts, and inflated count-keyed calibration
                    # features. The text keeps the raw lines; the
                    # COUNT reports substance.
                    block_line_count=_nonblank(lines),
                )
            )
    findings.sort(key=lambda b: (b.block_line_count, b.coverage), reverse=True)
    return findings


def find_block_run(result: str, block: str) -> tuple[int, int] | None:
    """Locate ``block`` as a contiguous run of lines inside ``result``.

    STRICT: every non-blank block line must appear, in order and contiguously,
    matching by whitespace-normalized equality (blank block lines are
    skipped over — the run may span blank lines in ``result``). Returns the
    0-based ``(start, end)`` line range in ``result`` (end exclusive,
    covering the block INCLUDING any blank lines inside the run), or None
    when the block is absent or only partially present — partial
    resurrections must not be pruned by exact-position machinery.

    Used by the deletion-respect PRUNE arm (EXTEND-95): a coverage-1.0
    resurrected block is pruned precisely, by position; anything less is
    left to the honest escalations.
    """
    _norm = _norm_key

    block_norm = [_norm(l) for l in block.splitlines() if _norm(l)]
    if not block_norm:
        return None
    result_norm = [_norm(l) for l in result.splitlines()]
    n, m = len(result_norm), len(block_norm)
    for start in range(n - m + 1):
        # candidate anchor: block's first line must match here
        if result_norm[start] != block_norm[0]:
            continue
        bi, ri, end = 1, start + 1, start + 1
        while bi < m and ri < n:
            if result_norm[ri] == block_norm[bi]:
                bi += 1
            elif result_norm[ri]:  # a non-matching non-blank line breaks the run
                break
            ri += 1
            end = ri
        if bi == m:
            return (start, end)
    return None


def beyond_upstream(
    buffer: str, upstream: str, findings: list[ResurrectedBlock],
) -> tuple[int, int]:
    """How far a buffer lies beyond ``upstream`` plus the detected blocks.

    The deletion-respect swap's whole warrant is that the buffer is the
    upstream side plus the detected resurrections, AND NOTHING ELSE — only
    then does replacing it with upstream undo the resurrection and no more.
    A share of shared lines over the whole file cannot state that: on a
    file of thousands of lines a replayed commit's entire change sits well
    inside any ratio's slack, and was discarded (php-history-0017: a
    five-line fix on a seven-thousand-line file, whose "resurrection" was
    upstream's own in-place refactor read as a deletion). So this states
    the warrant exactly, over whitespace-normalized non-blank line
    multisets (a line counts as often as it occurs: read as sets, a
    buffer holding a line twice and upstream holding it once would look
    equal):

    - ``foreign``: buffer occurrences beyond what upstream and the
      detected blocks hold — content the replayed side added or rewrote,
      which a swap would silently drop;
    - ``missing``: upstream occurrences the buffer lacks — a deletion the
      replayed side made, which a swap would silently undo.

    ``(0, 0)`` is the pure-resurrection shape, the only one the swap may
    act on. Pure function; no git, no I/O.
    """
    from collections import Counter

    detected: Counter[str] = Counter()
    for finding in findings:
        detected.update(
            _norm_key(ln) for ln in finding.text.splitlines() if ln.strip())
    buffer_counts = Counter(
        _norm_key(ln) for ln in buffer.splitlines() if ln.strip())
    upstream_counts = Counter(
        _norm_key(ln) for ln in upstream.splitlines() if ln.strip())
    return (
        sum((buffer_counts - upstream_counts - detected).values()),
        sum((upstream_counts - buffer_counts).values()),
    )


def _norm_key(ln: str) -> str:
    # The line key of every counter, alignment and anchor in this module:
    # _ws_norm's token-preserving form. The swap's warrant and the prune
    # arm trust exact identity under whitespace normalization, and the
    # fused join this was equated `return x` with `returnx`, and a
    # function-like macro with the object-like one of the same name.
    return _ws_norm(ln)


_GROUPING_HEADER = re.compile(
    r"^\s*(?:template\s*<.*>\s*)?(?:namespace|class|struct|union"
    r"|enum|extern)\b")
#: attribute forms a container declaration may carry between its keyword
#: and its name (their parens/brackets are not a declarator's)
_ATTR_CALL = re.compile(
    r"\b(?:__attribute__|__attribute|__declspec|alignas)\s*\(")
#: an access-specifier line — part of its container's SHAPE, never content
_ACCESS_SPEC = re.compile(
    r"^\s*(?:(?:public|private|protected)(?:\s+(?:slots|Q_SLOTS))?"
    r"|signals|slots|Q_SIGNALS|Q_SLOTS)\s*:(?!:)(.*)$")


def _container_header(line: str) -> bool:
    """A GROUPING container's DECLARATION — not merely a line that starts
    with the keyword (RR37-31): ``struct option longopts[] = {`` is an
    initialized DATA table and ``struct buffer *buffer_new(size_t n) {`` a
    function returning a struct; both read as containers and every
    non-added interior line was dropped (a getopt table lost its zero
    sentinel; a function kept only its added statement). A declarator,
    initializer or parameter list leaves ``( ) [ ] = ;`` after the keyword
    once attributes are stripped; a container header never does."""
    m = _GROUPING_HEADER.match(line)
    if not m:
        return False
    tail = re.sub(r"\[\[.*?\]\]", " ", line[m.end():].split("{", 1)[0])
    while (a := _ATTR_CALL.search(tail)) is not None:
        depth, j = 1, a.end()
        while j < len(tail) and depth:
            depth += {"(": 1, ")": -1}.get(tail[j], 0)
            j += 1
        tail = tail[:a.start()] + " " + tail[j:]
    return not any(c in tail for c in "()[]=;")


def deletion_respecting_union(base: str, survivor: str,
                              language: str | None,
                              region_survivor: str = "") -> str | None | bool:
    """The surviving side with the deleting side's deletion honored and its
    ADDITIONS kept — ``_accept_deletion``'s law at the empty-side seat
    (never drop what the keeper added). clickhouse-0013's region 1: the
    current side deleted ``namespace ErrorCodes { 3 dead codes }``, the
    replayed side kept it and ADDED ``BAD_ARGUMENTS`` the kept code uses;
    honoring the deletion wholesale lost the declaration.

    Additions are the survivor's INSERTED lines (a ``replace`` is an edit
    of the deleted content — contingent, the deletion wins: zenodo-0027's
    old_style->new_style). Returns None when the survivor added nothing
    (the plain deletion stands), the union text when every addition sits
    at top level or inside a GROUPING container (namespace / class /
    struct / union / enum / extern — kept around its new members), and
    False when an addition lives in a non-grouping body (a modify/delete:
    the model judges) or no balanced cut exists.

    ``survivor`` may be a split sub-unit's slice of the conflict region's
    surviving side; pass that side as ``region_survivor`` and ``base`` (the
    region's base) is first scoped to the slice's own aligned lines
    (:func:`union_base_slice`) — a fragment against the whole region's base
    aligns nowhere."""
    from capybase.verification import _braces_balanced

    if region_survivor:
        base = union_base_slice(base, region_survivor, survivor)
    b_keys = [_norm_key(l) for l in base.splitlines()]
    lines = survivor.split("\n")
    s_keys = [_norm_key(l) for l in lines]
    added = [False] * len(lines)
    for tag, _i1, _i2, j1, j2 in line_matcher(
            [k for k in b_keys if k],
            [k for k in s_keys if k]).get_opcodes():
        if tag == "insert":
            nb = [i for i, k in enumerate(s_keys) if k]
            for j in range(j1, j2):
                added[nb[j]] = True
    if not any(added) or language is None:
        return None  # non-brace files: no container model (unchanged)
    keep = list(added)
    stack: list[list] = []
    depth_at: list[int] = []
    deltas = _brace_deltas(lines, language)
    # RR39-14: the masked grid for the specifier keep walk (the same
    # masker _brace_deltas just ran, split once)
    from capybase.verification import _mask_strings_and_comments
    _masked_lines = _mask_strings_and_comments(
        "\n".join(lines), language).split("\n")
    for i, d in enumerate(deltas):
        depth_at.append(len(stack))
        if added[i]:
            for fr in stack:
                fr[2] = True
        for _ in range(max(d, 0)):
            hdr = i
            if not s_keys[i].strip("{"):
                hdr = next((h for h in range(i - 1, -1, -1) if s_keys[h]), i)
            stack.append([i, hdr, added[i]])
        for _ in range(max(-d, 0)):
            if not stack:
                return False
            opn, hdr, needed = stack.pop()
            if needed and not added[opn]:
                if not _container_header(lines[hdr]):
                    return False
                keep[opn] = keep[hdr] = keep[i] = True
                # RR37-31: the container's own access specifiers are its
                # shape — dropping `public:` silently re-locked a kept
                # member to private. One sharing its line with a member
                # cannot keep without that (deleted) member: decline.
                # RR39-14: the match runs on the MASKED line — a raw
                # string's content ("private:" inside R"(…)", legal
                # C++) resurrected as the container's shape on the raw
                # read, re-locking the kept addition under an INVENTED
                # specifier (the landed fix's own harm shape, from
                # string content). The masker is length- and
                # line-count-preserving (_brace_deltas' own helper).
                for j in range(opn + 1, i):
                    _mline = (_masked_lines[j]
                              if j < len(_masked_lines) else "")
                    am = (_ACCESS_SPEC.match(_mline)
                          if depth_at[j] == len(stack) + 1 else None)
                    if am is not None:
                        rest = am.group(1).strip()
                        if rest and not rest.startswith(("//", "/*")):
                            return False
                        keep[j] = True
            elif needed:
                keep[i] = True
    out = [l for i, l in enumerate(lines) if keep[i]
           or (not s_keys[i] and any(keep[:i]) and any(keep[i + 1:]))]
    text = "\n".join(out)
    return text if text.strip() and _braces_balanced(text, language) else False


def union_base_slice(region_base: str, region_survivor: str,
                     sub_survivor: str) -> str:
    """The region's base lines aligned with ``sub_survivor``, a strict
    contiguous slice of the region's surviving side — the base a split
    sub-unit's ``deletion_respecting_union`` must see.

    php-history-0049's block (134 base lines, a 20-line function inserted
    ahead of them) splits into three sub-units. The first carries the
    function and the region's first 8 base lines; aligned against the WHOLE
    region base those 29 lines match nothing in place — the insertion
    dissolves into replace opcodes, the union reports "nothing added", and
    honoring the deletion dropped a function two other files call. Aligned
    against its own 8 base lines the insertion is the one insertion it is.

    The slice follows the region-level alignment: an ``equal`` line's base
    counterpart bounds it; a ``replace`` keeps its base lines inside (they
    are edits of deleted content, never additions); an ``insert`` has none
    (every line of the sub-unit is new). The first exact occurrence of the
    slice is taken. ``region_base`` itself when the text is not a strict
    slice of the survivor (the whole region, or not found)."""

    surv = region_survivor.split("\n")
    sub = sub_survivor.split("\n")
    if not sub_survivor.strip() or len(sub) >= len(surv):
        return region_base
    a = next((i for i in range(len(surv) - len(sub) + 1)
              if surv[i:i + len(sub)] == sub), None)
    if a is None:
        return region_base
    b = a + len(sub)
    base = region_base.splitlines()
    b_at = [i for i, ln in enumerate(base) if _norm_key(ln)]
    s_at = [i for i, ln in enumerate(surv) if _norm_key(ln)]
    s_pos = {i: k for k, i in enumerate(s_at)}
    op_of: dict[int, tuple] = {}
    for tag, i1, i2, j1, j2 in line_matcher(
            [_norm_key(base[i]) for i in b_at],
            [_norm_key(surv[i]) for i in s_at]).get_opcodes():
        for j in range(j1, j2):
            op_of[s_at[j]] = (tag, i1, i2, j1)

    def _edge(x: int, upper: bool) -> int:
        end = len(surv) if upper else min(b, len(surv))
        i = next((k for k in range(x, end) if _norm_key(surv[k])), None)
        if i is None:
            return len(base) if upper else 0
        tag, i1, i2, j1 = op_of[i]
        if tag == "equal":
            return b_at[i1 + (s_pos[i] - j1)]
        if upper and tag == "replace":
            return b_at[i2 - 1] + 1
        return b_at[i1] if i1 < len(b_at) else len(base)

    lo, hi = _edge(a, False), _edge(b, True)
    return "\n".join(base[lo:max(hi, lo)])


def _brace_deltas(lines: list[str], language: str | None) -> list[int]:
    from capybase.verification import _mask_strings_and_comments

    masked = _mask_strings_and_comments("\n".join(lines), language)
    return [m.count("{") - m.count("}") for m in masked.split("\n")]


def prunable_block(base: str, finding: "ResurrectedBlock",
                   language: str | None = None) -> str | None:
    """The finding's block as it must be REMOVED, or None when unsafe.

    Two boundary artifacts make a deletion block's raw text wrong to cut:

    - the DIFF SLIDER: a deletion bounded by identical lines is ambiguous
      by one line, and the diff may pick the shifted placement —
      clickhouse-0013's 63-line block began with the PREVIOUS function's
      ``}`` and omitted ``transform``'s own closing ``}`` (base lines
      365/433, the same text). While the block's first and the following
      line are identical, sliding one line down is the same deletion; the
      slide is taken only when it turns an unbalanced block balanced
      (never past a balanced one);
    - SHARED boundary braces: a pure brace line whose partner survives
      outside the block (the same case's ``[codes..., }]``, the ``}``
      closing ``namespace ErrorCodes`` and the replayed side's new
      ``BAD_ARGUMENTS``) is trimmed while it closes below the block's own
      depth (leading) or leaves the block unbalanced (trailing, or a
      leading opener).

    A block still unbalanced after both — a non-brace line carrying a
    foreign partner — cannot be cut without breaking live code: None.
    ``language=None`` (a non-brace file) cuts the finding's text as-is.
    """
    if language is None:
        return finding.text if finding.text.strip() else None
    bl = base.splitlines()
    s, e = finding.base_span
    lines = finding.text.split("\n")
    if 0 <= s < e <= len(bl):
        lines = bl[s:e]
        if not _balanced(_brace_deltas(lines, language)):
            for step in (1, -1):
                a, b = s, e
                for _ in range(8):
                    if step == 1 and not (b < len(bl) and _norm_key(bl[a])
                                          == _norm_key(bl[b])):
                        break
                    if step == -1 and not (a > 0 and _norm_key(bl[a - 1])
                                           == _norm_key(bl[b - 1])):
                        break
                    a, b = a + step, b + step
                    if _balanced(_brace_deltas(bl[a:b], language)):
                        lines = bl[a:b]
                        break
                else:
                    continue
                break
    return _trim_boundary_braces(lines, language)


def _balanced(deltas: list[int]) -> bool:
    depth = 0
    for d in deltas:
        depth += d
        if depth < 0:
            return False
    return depth == 0


def _trim_boundary_braces(lines: list[str],
                          language: str | None) -> str | None:
    rows = [(r, d, _norm_key(r))
            for r, d in zip(lines, _brace_deltas(lines, language))]

    def _brace_only(key: str) -> bool:
        return bool(key) and not key.strip("{}();,")

    while rows and not rows[0][2]:
        rows.pop(0)
    while rows and not rows[-1][2]:
        rows.pop()
    while rows and rows[0][1] < 0 and _brace_only(rows[0][2]):
        rows.pop(0)
    total = sum(d for _r, d, _k in rows)
    while rows and total < 0 and rows[-1][1] < 0 and _brace_only(rows[-1][2]):
        total -= rows.pop()[1]
    while rows and total > 0 and rows[-1][1] > 0 and _brace_only(rows[-1][2]):
        total -= rows.pop()[1]
    while rows and total > 0 and rows[0][1] > 0 and _brace_only(rows[0][2]):
        total -= rows.pop(0)[1]
    if not _balanced([d for _r, d, _k in rows]) or not any(
            k for _r, _d, k in rows):
        return None
    return "\n".join(r for r, _d, _k in rows)


def place_block_lines(result_lines: list[str], block: str) -> list[int] | None:
    """Indexes of ``result_lines`` holding ``block``'s lines, by POSITION.

    The block may be split by the other side's insertions (the replayed
    rewrite added new methods INSIDE the span the current side deleted),
    so it is not one contiguous run. Lines unique in the result anchor at
    their one occurrence (order-free: a reordered distinctive line is
    still unambiguous); every other line attaches only CONTIGUOUSLY to an
    already-placed neighbor in block order (blank lines skipped). A
    generic line (``{``, ``}``, ``else``) is therefore removed beside the
    code it belongs to — never at its first occurrence in the file, the
    position-blind form that deleted 25 braces at clickhouse-0013's file
    top and was rejected by the brace gate. Block lines absent from the
    result are a partial resurrection (tolerated); a line present but
    unplaceable is ambiguous and declines the whole block (None).
    """
    from collections import Counter

    keys = [k for k in (_norm_key(l) for l in block.splitlines()) if k]
    nb = [i for i, l in enumerate(result_lines) if _norm_key(l)]
    rkeys = [_norm_key(result_lines[i]) for i in nb]
    if not keys or not rkeys:
        return None
    rcount, bcount = Counter(rkeys), Counter(keys)
    first_at: dict[str, int] = {}
    for j, k in enumerate(rkeys):
        first_at.setdefault(k, j)
    placed: dict[int, int] = {}
    for i, k in enumerate(keys):
        if rcount[k] == 1 and bcount[k] == 1:
            placed[i] = first_at[k]
    if not placed:
        return None
    taken = set(placed.values())
    # PRECEDING-neighbor attachment runs to a fixed point first: a closing
    # brace belongs to the body before it, and the other side's insertion
    # (ending in its own `}`) can sit between the block's `}` and the next
    # anchor — growing backward from that anchor first stole the inserted
    # method's `}` (clickhouse-0013: readJSON lost its close while
    # replaceChildren's survived, balanced yet wrong).
    changed = True
    while changed:
        changed = False
        for step in (1, -1):
            grown = True
            while grown:
                grown = False
                for i in sorted(placed):
                    ni, nj = i + step, placed[i] + step
                    if (0 <= ni < len(keys) and ni not in placed
                            and 0 <= nj < len(rkeys) and nj not in taken
                            and rkeys[nj] == keys[ni]):
                        placed[ni] = nj
                        taken.add(nj)
                        grown = changed = True
    if any(i not in placed and rcount[k] for i, k in enumerate(keys)):
        return None
    sel = sorted(taken)
    out: set[int] = set()
    for j in sel:
        out.add(nb[j])
        if j + 1 in taken:  # interior blanks of a contiguous piece go too
            out.update(range(nb[j] + 1, nb[j + 1]))
    return sorted(out)


# ---------------------------------------------------------------------------
# Deletion stability (bounded history-walk verification)
# ---------------------------------------------------------------------------


def classify_deletion_stability(
    block_lines: list[str],
    blob_sequence: list[str],
    *,
    min_coverage: float = 0.85,
) -> DeletionStability:
    """Classify whether a deleted block's removal was permanent on its branch.

    Takes the deleted block's lines and the **sequence of blob texts** along one
    branch (oldest→newest, from merge-base to tip), and determines whether the
    block's deletion was:

    - **``stable``** — the block was present in early blobs, removed in a later
      blob, and ABSENT in every subsequent blob up to the tip. This is a
      deliberate cleanup: the content was removed and never came back on this
      branch. A stable deletion reappearing in the merge result is a real
      resurrection.
    - **``transient``** — the block was removed at some point but REAPPEARS in
      a later blob on the same branch. The removal was not permanent — the
      content was re-added (a revert, a re-introduction, or a divergent edit).
      A transient removal reappearing in the merge result is NOT a resurrection.
    - **``absent``** — the block was never present in any blob in the sequence.
      This means the deletion predates the merge-base (the block was already
      gone at the branch point), so its absence in the branch tip is not a
      cleanup decision within the merged window.

    Uses :func:`_coverage_against` (the same line-coverage metric
    :func:`detect_resurrection` uses) to check block presence at each commit.
    Pure function; no git, no I/O.

    ``blob_sequence`` is the per-commit blob texts for the path along the
    branch, oldest first. An empty sequence returns ``"absent"``.
    """
    if not blob_sequence or not block_lines:
        return "absent"

    # Check block presence at each commit in the sequence.
    # present[i] = True if the block's lines appear in blob_sequence[i].
    # RR33-07: the RR26-19 sanitization this module's own caller
    # carries — a non-finite min_coverage fails every >= comparison
    # in IEEE-754, every blob reads "absent", stable_blocks empties,
    # and the resurrection guard goes blind with no error named.
    _mc = min_coverage if math.isfinite(min_coverage) else 0.85
    _mc = max(0.0, min(1.0, _mc))
    present = [
        _coverage_against(block_lines, blob.splitlines()) >= _mc
        for blob in blob_sequence
    ]

    # If the block was never present in the sequence, it's "absent" (the
    # deletion predates the merge-base window).
    if not any(present):
        return "absent"

    # If the block is present at the tip, it was never permanently deleted in
    # this window → not a resurrection scenario → "transient".
    if present[-1]:
        return "transient"

    # Walk oldest→newest looking for a present→absent→present transition.
    # If the block disappears and then reappears at ANY later point, the
    # deletion was transient (the content was re-introduced). This catches both
    # the simple "deleted then re-added" and the "deleted, re-added, deleted
    # again" patterns — in both, there's a present→absent→present transition.
    # RR58-41: the walk's state arms only AFTER the block's FIRST
    # presence — an absence BEFORE any presence (a block the branch
    # itself introduced mid-window, absent at merge-base) is not a
    # deletion event, so [absent, present, absent] (introduced, then
    # deliberately deleted, never re-added) classifies STABLE per
    # this function's own taxonomy. The parent counted the leading
    # absence as a deletion, classified transient, and the
    # resurrection guard went blind to a real resurrection.
    seen_present = False
    seen_absent = False
    for is_present in present:
        if is_present:
            if seen_absent:
                # Block reappeared after a genuine absence → transient.
                return "transient"
            seen_present = True
        elif seen_present:
            seen_absent = True

    # The block was present in early commits, then went absent and never
    # reappeared → stable (deliberate permanent deletion).
    return "stable"


# ---------------------------------------------------------------------------
# Full-file context — whole-file asymmetry signals for region-level decisions
# ---------------------------------------------------------------------------
#
# Region-level units (and their entity/statement sub-splits) carry FRAGMENT
# side texts; any decision computed from them about which side "deleted" is
# unreliable — the reverted parent_deletion_override rule (14681db) failed
# exactly there: full-file base diffed against region fragments inflated
# deletion counts for both sides, and fragment-size ratios cannot distinguish
# a true wholesale deletion (protobuf-0073) from a symmetric additive conflict
# (protobuf-0061). The functions below compute the authoritative whole-file
# signals from the pristine stage blobs, for stamping on every unit at
# extraction (``structural_metadata["full_file_context"]``) and for the
# whole-file-side takeover gates.

# Thresholds calibrated on the realworld corpus (74 cases). churn_ratio is
# |c-r|/max(c,r) of full-file changed-line counts vs base; >= 0.90 separates
# a clean category — in all 17 such cases the oracle is one side verbatim
# (winner token-Jaccard >= 0.973, and the oracle's stale-fraction vs the
# winner is <= 0.021), and below ~0.75 a whole-side takeover becomes unsafe.
# Dominance (winner churn >= 0.3 x base lines) excludes small-churn
# high-ratio files where both sides made minor edits. Stale fraction is the
# share of the merge's stripped non-blank line-set absent from the winner —
# the failing protobuf-0073 merge measures 0.364 (kept the stale side's
# conflict-region content on top of the winner's clean deletions, which git
# had already applied to the shared context — so only the region's ~70 lines
# are stale, not all 573 deleted lines; a deletion-count metric reads 0.15
# and misses it).
FULL_FILE_ASYMMETRY_RATIO = 0.90
FULL_FILE_DOMINANCE_FRACTION = 0.30
FULL_FILE_STALE_FRACTION = 0.15
# Absolute contamination floor: a fractional threshold alone mis-fires on
# tiny merges (winner reduced to 5 lines + 1 legitimate loser line = 17%
# stale). Require a meaningful amount of stale content too.
FULL_FILE_STALE_MIN_LINES = 3

# Mid-band subsumption gates (jsonc-0004 class): one side's churn dominates
# the other's by a large multiple while the normalized ratio sits BELOW the
# wholesale band — 0.55 <= ratio < 0.90 with winner/loser churn >= 2.5x.
# Corpus measurement (372 C cases, 116 in-band): 100/116 mid-band oracles
# equal the winner side (token-Jaccard >= 0.95), but the 16 counter-examples
# (jsonc-0015, clickhouse-0015/0021/0043, sqlite-0098/0099/0109, ...) are
# genuine both-sides merges whose numbers are indistinguishable from the
# safe cases on every shape metric — the discriminator is semantic, so the
# mid-band takeover fires only when the LLM subsumption adjudication
# agrees (orchestrator `_adjudicate_subsumption`), never on numbers alone.
FULL_FILE_MIDBAND_RATIO_MIN = 0.55
FULL_FILE_MIDBAND_DOMINANCE_MULT = 2.5


#: Side_churn's histogram matching is super-linear in input size and the C
#: seam OOMs on the corpus's monster generated files (php-0089/0122's
#: zend_vm_execute.h: 123K lines killed the whole orchestrator with a
#: MemoryError mid-take, S28-164). Past this many lines the churn falls
#: back to an O(n) multiset diff — semantically near-identical for
#: gating (a moved line cancels in both), and only ever consulted on
#: huge generated files where "which side changed more" is not subtle.
_SIDE_CHURN_MULTISETH_LINES = 30_000


def aligned_region_churn(
    base_text: str, keeper_text: str, deleter_text: str,
) -> tuple[int, int] | None:
    """S30-249: the churn pair measured on the CONFLICT REGION, not the file.

    Marker-block units carry a WHOLE-FILE base while their sides are region
    texts — ``side_churn(whole_file, region)`` produces garbage for both
    sides (the file's unmatched lines dwarf the region), which is why the
    S28-143 asymmetry gate never fired on scikit-learn-0002 (measured ~1.1x
    where the region truth was 7.2x). This realigns: when the base is
    region-scaled (within 1.5x of the larger side + 20 lines) it is used
    directly; otherwise the keeper's footprint in the base is located with
    ``line_matcher`` and the churns are measured against that base region.
    Returns None when the alignment is too weak to trust (fewer than half
    the keeper's lines matched) — the caller must treat that as "cannot
    measure", never as zero.
    """
    b = base_text.splitlines()
    k = keeper_text.splitlines()
    if not b or not k:
        return None
    bigger = max(len(k), len(deleter_text.splitlines()))
    if len(b) <= int(bigger * 1.5) + 20:
        return side_churn(base_text, keeper_text), side_churn(base_text, deleter_text)
    # Locate the keeper's base footprint as the DENSEST matching window,
    # not min/max of every matched index: on real files the keeper's
    # boilerplate (docstrings, `def fit(self, X):`) matches lines far
    # outside the region, and a min/max region degrades to the whole file
    # (the scikit-0002 render measured 2128-vs-1869 file churn under it).
    # Equal runs merge while the gap between them stays ≤ 40 base lines;
    # the merged run carrying the most keeper lines wins.
    runs: list[list[int]] = []  # [keeper_lines, base_start, base_end]
    cur_k = cur_start = cur_end = 0
    for tag, i1, i2, j1, j2 in line_matcher(k, b).get_opcodes():
        if tag != "equal":
            continue
        if cur_end and j1 - cur_end > 40:
            runs.append([cur_k, cur_start, cur_end])
            cur_k = cur_start = 0
        if not cur_end or j1 - cur_end > 40:
            cur_start = j1
        cur_k += i2 - i1
        cur_end = j2
    if cur_k:
        runs.append([cur_k, cur_start, cur_end])
    if not runs:
        return None
    keeper_lines, start, end = max(runs, key=lambda r: r[0])
    if keeper_lines < len(k) // 2:
        return None  # the keeper has no clear ancestor footprint in the base
    region = b[start:end]
    region_text = "\n".join(region)
    return side_churn(region_text, keeper_text), side_churn(region_text, deleter_text)


def side_churn(base_text: str, side_text: str) -> int:
    """Absolute changed-line count of one side vs the base (both directions).

    The full-file analogue of the fragment diffs in structural_resolver —
    same histogram-diff seam (``line_matcher``), applied to whole files.
    Files beyond ``_SIDE_CHURN_MULTISETH_LINES`` lines use an O(n) multiset
    diff instead: the histogram seam's memory is unbounded there (the
    php-0089 MemoryError), and on such files the churn only feeds
    winner-selection gates where the multiset answer is equally decisive.
    """
    b = base_text.splitlines()
    s = side_text.splitlines()
    if max(len(b), len(s)) > _SIDE_CHURN_MULTISETH_LINES:
        from collections import Counter

        cb, cs = Counter(b), Counter(s)
        return sum((cb - cs).values()) + sum((cs - cb).values())
    n = 0
    for tag, i1, i2, j1, j2 in line_matcher(b, s).get_opcodes():
        if tag != "equal":
            n += (i2 - i1) + (j2 - j1)
    return n


#: Two sides whose churn differs by less than this share of the larger did
#: the same-sized work; the churn orders neither.
CHURN_NEAR_TIE = 0.35


def churn_near_tie(cur_churn: float, rep_churn: float) -> bool:
    """Whether two sides' churn against the base is a near-tie: neither
    side changed, or they differ by less than ``CHURN_NEAR_TIE`` of the
    larger.

    The one test every seat that judges a side by its churn makes — the
    whole-side factor, the churn fallback takeover, the repair's
    tie-break — and no seat writes the ratio of its own. A near-tie is
    exactly where a list's order silently decided the side (redis-0049:
    11115 against 11109 changed lines). A seat whose doctrine needs more
    — for some, a side identical to the base is no tie — adds it beside
    the call."""
    mx = max(cur_churn, rep_churn)
    return mx == 0 or abs(cur_churn - rep_churn) / mx < CHURN_NEAR_TIE


def side_preservation(
    base_text: str, side_text: str, output_text: str
) -> float | None:
    """Share of one side's changes the output preserves (0.0-1.0).

    Added/changed lines (the side's side of the base diff) count as
    preserved when present in the output; deleted base lines count as
    preserved when absent from it. Whitespace-normalized line-set
    membership, so indentation drift doesn't dent the fraction. Returns
    None when the side made no changes vs base (nothing to preserve — the
    WORKING property is vacuous, not satisfied).

    CONSISTENCY CONTRACT: this is the ONE implementation of the
    preservation judge — the orchestrator's wholesale-winner floor and the
    live eval's WORKING classification MUST speak the same numbers (the
    floor's docstring promised "mirrors the live eval's post-hoc judge";
    the two hand-maintained copies are now delegates of this function, so
    the mirror cannot drift). The matcher is difflib.SequenceMatcher with
    autojunk=False — preserved verbatim from the copies; switching it to
    the histogram line_matcher seam would move threshold numbers and is a
    calibration decision, not a refactor.
    """
    import difflib as _dl

    b, s = base_text.splitlines(), side_text.splitlines()
    # S28-164: difflib with autojunk=False is quadratic past monster-file
    # sizes (the php 123K-line generated sides) — the same class that OOMs
    # the histogram seam. No preservation verdict is worth the wall there;
    # None reads as "n/a" to every caller (the floor's degeneracy check
    # simply declines, the shrinkage arm's measured-output guard declines).
    if max(len(b), len(s)) > _SIDE_CHURN_MULTISETH_LINES:
        return None
    added: list[str] = []
    deleted: list[str] = []
    for tag, i1, i2, j1, j2 in _dl.SequenceMatcher(
            None, b, s, autojunk=False).get_opcodes():
        if tag == "equal":
            continue
        if tag != "delete":
            added.extend(s[j1:j2])
        if tag != "insert":
            deleted.extend(b[i1:i2])
    if not added and not deleted:
        return None
    out = {ln.strip() for ln in output_text.splitlines() if ln.strip()}
    n_ok = 0
    n_tot = 0
    for ln in added:
        if ln.strip():
            n_tot += 1
            n_ok += ln.strip() in out
    for ln in deleted:
        if ln.strip():
            n_tot += 1
            n_ok += ln.strip() not in out
    return n_ok / n_tot if n_tot else None


def conflict_scaffold_lines(conflict_text: str) -> list[str]:
    """The conflicted buffer's lines OUTSIDE every conflict hunk.

    Those bytes no side disputed — they passed the three-way merge
    untouched, identical in base, current, and replayed. Any
    legitimate resolution (a side take, a unit splice, a frozen
    repair) carries them forward verbatim; only a buffer that is not
    a resolution of the file at all loses them. Marker-line scanning
    (<<<<<<< ... ======= ... >>>>>>>); content between the fences is
    the dispute, everything else is scaffold.
    """
    out: list[str] = []
    # RR21-50: the CANONICAL marker parser's spans (exact-7 divider
    # discipline, diff3-aware) — the hand-rolled scan matched any
    # '======='-prefixed line, so an RST/Markdown underline inside
    # the hunk armed past_sep early and a quoted '>>>>>>> note'
    # marker line then CLOSED the hunk mid-dispute, leaking the
    # divider, the replayed side, and the closing marker into the
    # scaffold (probe: 3 dispute lines certified as undisputed).
    from capybase.adapters.parsers import parse_marker_blocks
    try:
        spans = [b.span for b in parse_marker_blocks(conflict_text)]
    except Exception:  # noqa: BLE001 — odd/nested markers: no spans
        spans = []
    # THE LINE GRID (the composition guard's wholesale-builder law): the
    # parser's spans are split("\n") indices; splitlines() also tears at
    # a form feed, a vertical tab, a lone CR and the Unicode separators,
    # so a form feed above the hunk shifted every later index and the
    # wrong cells were certified as undisputed scaffold.
    lines = conflict_text.split("\n")
    hunk_indices = {i for start, end in spans
                    for i in range(start, end + 1)}
    return [ln for i, ln in enumerate(lines)
            if i not in hunk_indices]


#: M12-5b: below this many nonblank scaffold lines the floor is
#: vacuous (whole-file conflicts, tiny files) — None, never a pass
#: or a trip. Sized so a real code file's undisputed context always
#: clears it while a fully-disputed file (the reflowing generated
#: grammars: one giant hunk) honestly reports "nothing undisputed".
_SCAFFOLD_MIN_LINES = 8


def _relevant_scaffold_lines(conflict_text: str,
                             context_lines: int = 25) -> list[str]:
    """S30-243: the scaffold of the RELEVANT region — each conflict
    hunk's span widened by ``context_lines`` both sides, overlapping
    windows merged, hunk content itself excluded (conflict content is
    the resolution's business, never the guard's). Hunk spans come
    from the CANONICAL marker parser (exact-7 divider discipline,
    diff3-aware) — not the hand-rolled marker scan."""
    from capybase.adapters.parsers import parse_marker_blocks
    try:
        spans = [b.span for b in parse_marker_blocks(conflict_text)]
    except Exception:  # noqa: BLE001 — nested/odd markers: no windows
        spans = []
    if not spans:
        return []
    # THE LINE GRID: hunk spans are split("\n") indices — number the
    # lines on the same axis (splitlines() tears at form feed and the
    # wide boundaries and disagrees with the parser).
    lines = conflict_text.split("\n")
    n = len(lines)
    regions: list[list[int]] = []
    for start, end in spans:
        lo, hi = max(0, start - context_lines), min(n, end + 1
                                                    + context_lines)
        if regions and lo <= regions[-1][1]:
            regions[-1][1] = max(regions[-1][1], hi)
        else:
            regions.append([lo, hi])
    hunk_lines = {i for start, end in spans
                  for i in range(start, end + 1)}
    out: list[str] = []
    for lo, hi in regions:
        for i in range(lo, hi):
            if i not in hunk_lines:
                out.append(lines[i])
    return out


def conflict_union_presence(conflict_text: str,
                             output_text: str) -> "float | None":
    """S31-D2 (S30-243's registered closer, the RECORDED half): the
    share of the conflict regions' side-union content the output
    preserves — production-legal (the marker file's two sides, never
    the oracle).

    The union is current-side ∪ replayed-side line multisets over every
    hunk (a union merge keeps both sides; a legitimate one-side take
    keeps the taken side's share). The complement direction — the
    output's excess beyond the union — is :func:`conflict_excess_share`
    below; together they measure the conflict-region CONTENT the
    scaffold guard never saw. Whitespace-normalized like every line
    judge; None when the conflict has no side content.
    """
    from collections import Counter as _CounterD2

    cur: _CounterD2 = _CounterD2()
    rep: _CounterD2 = _CounterD2()
    try:
        from capybase.adapters.parsers import parse_marker_blocks
        for b in parse_marker_blocks(conflict_text or ""):
            cur.update(ln.strip() for ln in
                       (b.current_text or "").splitlines() if ln.strip())
            rep.update(ln.strip() for ln in
                       (b.replayed_text or "").splitlines() if ln.strip())
    except Exception:  # noqa: BLE001 — advisory metric
        return None
    # THE REVIEW CATCH (the concatenation bug): a multiset UNION is the
    # per-line MAX across the two sides, never the sum — a line both
    # sides carry is ONE union occurrence (an output holding it once
    # earns full credit), not two half-credits.
    want = _CounterD2({k: max(cur[k], rep[k])
                       for k in set(cur) | set(rep)})
    if not want:
        return None
    got = _CounterD2(
        ln.strip() for ln in (output_text or "").splitlines() if ln.strip())
    return sum(min(n, got[ln]) for ln, n in want.items()) / sum(
        want.values())


def conflict_excess_share(conflict_text: str,
                          output_text: str) -> "float | None":
    """The complement: among the output's lines that are NOT undisputed
    scaffold, the share that come from NOWHERE in either side — alien
    content relative to the file's own vocabulary. A verbatim side take
    or a union merge reads ~0; a rewritten-from-scratch region reads
    toward 1. Bounded to the region-like content (the file's clean
    majority never enters either numerator or denominator). None when
    nothing outside the scaffold remains.
    """
    union: set[str] = set()
    scaffold: set[str] = set()
    try:
        from capybase.adapters.parsers import parse_marker_blocks
        blocks = parse_marker_blocks(conflict_text or "")
        hunk_idx: set[int] = set()
        for b in blocks:
            hunk_idx.update(range(b.span[0], b.span[1] + 1))
            for side in (b.current_text, b.replayed_text):
                for ln in (side or "").splitlines():
                    if ln.strip():
                        union.add(ln.strip())
        # THE LINE GRID: hunk_idx is the parser's split("\n") axis —
        # enumerate the same grid, not splitlines()' (it tears at a
        # form feed above the hunk and shifts every later index).
        for i, ln in enumerate((conflict_text or "").split("\n")):
            if i not in hunk_idx and ln.strip():
                scaffold.add(ln.strip())
    except Exception:  # noqa: BLE001 — advisory metric
        return None
    region_like = [ln.strip() for ln in (output_text or "").splitlines()
                   if ln.strip() and ln.strip() not in scaffold]
    if not region_like:
        return 0.0
    alien = sum(1 for ln in region_like if ln not in union)
    return alien / len(region_like)


def scaffold_presence(conflict_text: str, output_text: str, *,
                      context_lines: int = 25) -> "float | None":
    """Share of the RELEVANT REGION's undisputed scaffold the output
    preserves (S30-243's windowed redesign).

    The relevant region is each conflict hunk widened by
    ``context_lines`` (25 — the merge-region convention), overlapping
    windows merged; hunk content itself is excluded. Content OUTSIDE
    the union of windows touches neither numerator nor denominator:
    doubling every distant non-conflict line moves the number zero
    (bulk-invariance by construction), while deleting the
    conflict-adjacent scaffold drops it proportionally at ANY file
    size (the whole-file metric diluted both — a 3,299-line file with
    a 329-line hunk read 1.00 with the hunk's neighborhood gutted,
    and redis-0003's distant 27% drops tripped a bar they had no
    business touching).

    Whitespace-normalized line-set membership (side_preservation's
    conventions): a scaffold line counts preserved when present
    anywhere in the output — placement is the splice's business,
    membership is the floor's. The oracle is never consulted; this is
    a STRUCTURAL check (the buffer is a resolution of THIS file's
    relevant region), not a quality or similarity judgment. Returns
    None when the relevant scaffold is too small to judge (whole-file
    conflicts, dense-hunk files).

    CONSISTENCY CONTRACT: the ONE implementation of the scaffold
    judge — the orchestrator's acceptance floor (M12-5b) and the live
    eval's WORKING guard + row stamp MUST speak the same numbers.
    """
    scaffold = [ln.strip() for ln in
                _relevant_scaffold_lines(conflict_text, context_lines)
                if ln.strip()]
    if len(scaffold) < _SCAFFOLD_MIN_LINES:
        return None
    out = {ln.strip() for ln in (output_text or "").splitlines()
           if ln.strip()}
    kept = sum(1 for ln in set(scaffold) if ln in out)
    return kept / len(set(scaffold))


def _scaffold_presence_fullfile(conflict_text: str,
                                output_text: str) -> "float | None":
    """The PRE-S30-243 whole-file computation — diagnostic only (the
    row's scaffold_share_full field), never a gate. Kept for
    comparability across the redesign."""
    scaffold = [ln.strip() for ln in
                conflict_scaffold_lines(conflict_text) if ln.strip()]
    if len(scaffold) < _SCAFFOLD_MIN_LINES:
        return None
    out = {ln.strip() for ln in (output_text or "").splitlines()
           if ln.strip()}
    kept = sum(1 for ln in set(scaffold) if ln in out)
    return kept / len(set(scaffold))


def minimal_change_score(
    candidate_text: str, current_text: str, replayed_text: str,
) -> dict:
    """M12-4: the minimal-change ranking's scorer — SHADOW ONLY, never
    a runtime ranking and never oracle-aware. Given a candidate and
    the two source histories, the registered signals as deterministic
    numbers: ``source_reuse`` (the share of the candidate's nonblank
    lines present in EITHER side — maximize exact source-chunk reuse);
    ``unsupported`` (the share present in NEITHER side — minimize
    edits outside the source histories; a hallucinated rewrite scores
    ~1.0); ``token_grounding`` (the token-set analogue — prefer
    expressions already present in either branch); and the LEAN PAIR
    ``reuse_current``/``reuse_replayed`` (the per-side shares — the
    style signal: a take scores ~1.0 on one side, a weave mixes).
    Whitespace-normalized line sets and token sets, the house
    conventions. TIE-BREAKING ONLY by law: these numbers may never
    beat obligation-correctness (S30-42's adjudication owns the side
    question; this owns nothing at runtime)."""
    def _lset(x: str) -> set:
        return {_norm_key(ln) for ln in (x or "").splitlines() if ln.strip()}
    cand, cur, rep = _lset(candidate_text), _lset(current_text), \
        _lset(replayed_text)
    both = cur | rep
    out = {"source_reuse": None, "unsupported": None,
           "token_grounding": None, "reuse_current": None,
           "reuse_replayed": None}
    if not cand:
        return out
    out["source_reuse"] = round(len(cand & both) / len(cand), 4)
    out["unsupported"] = round(len(cand - both) / len(cand), 4)
    tc = set((candidate_text or "").split())
    tb = set((current_text or "").split()) | \
        set((replayed_text or "").split())
    out["token_grounding"] = (
        round(len(tc & tb) / len(tc), 4) if tc else None)
    out["reuse_current"] = round(len(cand & cur) / len(cand), 4)
    out["reuse_replayed"] = round(len(cand & rep) / len(cand), 4)
    return out


def full_file_context(base_text: str, current_text: str, replayed_text: str) -> dict:
    """Whole-file three-way shape summary, for stamping on every unit.

    Keys: line counts; ``current_churn``/``replayed_churn`` (changed lines
    vs base); ``churn_ratio`` (normalized asymmetry); ``asymmetry_side``
    (the higher-churn side when the ratio clears
    ``FULL_FILE_ASYMMETRY_RATIO``, else None — the side whose wholesale
    rewrite/deletion carries the merge intent); ``deleting_side`` (the
    asymmetry side when its own side's TOTAL line count has shrunk to
    <= 70% of the base's lines — a whole-side size test, not a
    net-removal count; the side whose deletions are at resurrection
    risk; informational); ``dominant_churn``. Pure numbers — no texts,
    so it is cheap to stamp on every unit and inherit into sub-splits.
    """
    c = side_churn(base_text, current_text)
    r = side_churn(base_text, replayed_text)
    ratio = abs(c - r) / max(c, r, 1)
    winner = "current" if c >= r else "replayed"
    base_n = len(base_text.splitlines())
    winner_lines = len(
        (current_text if winner == "current" else replayed_text).splitlines()
    )
    asymmetry_side = winner if ratio >= FULL_FILE_ASYMMETRY_RATIO else None
    return {
        "base_lines": base_n,
        "current_lines": len(current_text.splitlines()),
        "replayed_lines": len(replayed_text.splitlines()),
        "current_churn": c,
        "replayed_churn": r,
        "churn_ratio": round(ratio, 4),
        "asymmetry_side": asymmetry_side,
        "deleting_side": (
            asymmetry_side
            if asymmetry_side is not None and winner_lines <= 0.70 * base_n
            else None
        ),
        "dominant_churn": max(c, r),
    }


def midband_subsumption_gates(
    base_text: str,
    current_text: str,
    replayed_text: str,
) -> dict:
    """Mid-band takeover gates: churn-dominant but not wholesale (0004 class).

    ``full_file_context`` covers the >= 0.90 wholesale band where taking the
    winner verbatim is safe on numbers alone. This gate covers the band just
    below it — one side's churn dominates the other's by >=
    ``FULL_FILE_MIDBAND_DOMINANCE_MULT`` while ``0.55 <= churn_ratio < 0.90``.
    Numbers-only in-band is NOT sufficient to act (16/116 corpus
    counter-examples are genuine both-sides merges — see the constants); the
    orchestrator additionally requires the LLM subsumption adjudication to
    say the winner's rewrite covers the loser's intent before firing.

    Returns the gate values (journalable) with an ``in_band`` key and the
    churn-``winner``/``loser`` side names the adjudication prompt needs.
    """
    ctx = full_file_context(base_text, current_text, replayed_text)
    c, r = ctx["current_churn"], ctx["replayed_churn"]
    mult = max(c, r) / max(1, min(c, r))
    winner = "current" if c >= r else "replayed"
    in_band = (
        FULL_FILE_MIDBAND_RATIO_MIN <= ctx["churn_ratio"] < FULL_FILE_ASYMMETRY_RATIO
        and mult >= FULL_FILE_MIDBAND_DOMINANCE_MULT
    )
    return {
        "churn_ratio": ctx["churn_ratio"],
        "churn_mult": round(mult, 2),
        "current_churn": c,
        "replayed_churn": r,
        "base_lines": ctx["base_lines"],
        "winner": winner,
        "loser": "replayed" if winner == "current" else "current",
        "in_band": in_band,
    }


def asymmetry_takeover_gates(
    base_text: str,
    current_text: str,
    replayed_text: str,
    merged_text: str,
) -> dict:
    """Evaluate the whole-file-side takeover gates for a candidate merge.

    Fires only when ALL of these hold (corpus-calibrated, see constants):

    1. ``churn_ratio >= 0.90`` — one side rewrote the file wholesale while
       the other barely touched it (the oracle in this regime is one side
       verbatim; below ~0.75 taking a side loses real mixed-merge content).
    2. dominance — the winning side's churn is >= 0.3 x base lines, so
       small-churn high-ratio files (both sides made minor edits) decline.
    3. staleness — >= 15% of the merge's line-set AND >= 3 lines are absent
       from the winning side's file: the merge kept meaningful stale-side
       content the winner superseded. Lines are whitespace-collapsed before
       set insertion so indentation drift doesn't inflate the fraction.
       Corpus separation is 17x (failing protobuf-0073 merge: 0.364; worst
       good merge in the band: 0.021). Note git's shared context already
       carries the winner's CLEAN deletions, so this — not a deleted-line
       resurrection count — is the measurable trace of the failure.

    The gate payload journals the stale-line count and a sample of the
    stale lines so post-hoc analysis can see WHAT the takeover would drop
    (the loser's-small-fix edge case: a legitimate small addition riding
    inside the stale content).

    Returns the gate values (all journalable) with a ``fires`` key.
    """
    ctx = full_file_context(base_text, current_text, replayed_text)
    ratio_ok = ctx["churn_ratio"] >= FULL_FILE_ASYMMETRY_RATIO
    dominance_ok = ctx["dominant_churn"] >= (
        FULL_FILE_DOMINANCE_FRACTION * max(ctx["base_lines"], 1)
    )
    winner = ctx["asymmetry_side"]
    gates: dict = {
        "churn_ratio": ctx["churn_ratio"],
        "ratio_ok": ratio_ok,
        "dominance_ok": dominance_ok,
        "winner": winner,
        "current_churn": ctx["current_churn"],
        "replayed_churn": ctx["replayed_churn"],
        "base_lines": ctx["base_lines"],
        "stale_fraction": 0.0,
        "stale_lines": 0,
        "stale_ok": False,
        "stale_sample": [],
    }
    if not (ratio_ok and dominance_ok and winner is not None):
        gates["fires"] = False
        return gates
    winner_text = current_text if winner == "current" else replayed_text

    def _line_set(text: str) -> set[str]:
        # Whitespace-collapsed: semantically identical lines with different
        # indentation must not count as stale. RR16-15: joined with a
        # SPACE, not "" — the fused join collapsed 'return x' and
        # 'returnx' to the same string, blinding stale-line detection to
        # identifier changes; a single space keeps whitespace-insensitivity
        # while preserving token boundaries.
        return {
            " ".join(ln.split())
            for ln in text.splitlines()
            if ln.strip()
        }

    merged_set = _line_set(merged_text)
    winner_set = _line_set(winner_text)
    stale = merged_set - winner_set
    frac = len(stale) / len(merged_set) if merged_set else 0.0
    gates["stale_fraction"] = round(frac, 4)
    gates["stale_lines"] = len(stale)
    gates["stale_ok"] = (
        frac >= FULL_FILE_STALE_FRACTION
        and len(stale) >= FULL_FILE_STALE_MIN_LINES
    )
    # First few stale lines, whitespace-resqueezed for readability.
    gates["stale_sample"] = [
        (s[:70] + "…") if len(s) > 70 else s
        for s in sorted(stale)[:3]
    ]
    gates["fires"] = bool(gates["stale_ok"])
    return gates

