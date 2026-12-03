"""Histogram diff: a drop-in line/token diff with better code alignment.

A pure-Python implementation of the **histogram diff** algorithm (the default
xdiff backend in git since 1.7.2). Histogram diff is Myers diff with a
different anchor-selection strategy: instead of finding the globally-longest
common subsequence directly, it selects region anchors from the shared
elements and refines the remaining regions. In THIS implementation the
anchoring is patience-style: every shared-element candidate pair is collected,
and the longest strictly-increasing run of ``b``-indices survives (the
patience emission order — see steps 2/3 below; RR51-07: an earlier opening
taught a "rarest element" anchor-selection step, the dead-design story the
step-2 note already retracted). Patience-anchored diffs track the
low-ambiguity lines on real code — producing more intuitive, shorter diffs
than Myers for ~62.6% of files (ConGra §5.1; large-scale diff studies of
163k diffs).

This module exposes :class:`HistogramMatcher`, a drop-in replacement for
``difflib.SequenceMatcher`` over line/token *lists* exposing the API surface
capybase uses: ``get_opcodes()``, ``get_matching_blocks()``, ``ratio()``. It also
exposes :func:`char_ratio` — the character-level Gestalt similarity
(``2·|LCS|/(|a|+|b|)``) used by SBCR's fitness and entity-name matching. The hot
paths (char ratio + histogram matching) are C-accelerated via the ``_cdiff``
extension; a pure-Python fallback keeps the module correct without a compiler.

This module is fully self-contained — capybase has no ``difflib`` dependency.

Algorithm (per raygard's reconstruction of git's xdiffhistogram):

1. Build a histogram of element occurrences in ``b`` (the second sequence).
2. Collect the candidate matches: for each ``a`` element that also appears in
   ``b``, every ``(a_index, b_index)`` pair (RR50-02: an earlier docstring
   claimed a "rarest element" anchor-selection step here — the RR15-15
   comment's autopsy showed those frequency tables were DEAD code; no rarity
   is computed, the anchoring emerges from the patience emission order).
   If no element is shared, the region is a pure replace.
3. Over those candidates, find the longest strictly-increasing subsequence of
   ``b``-indices (the patience-sort step — the matches are monotonically
   increasing on both axes; each ``a``-position emits its ``b``-indices in
   descending order so only one survives per pile).
4. Recurse on the prefix (before the first matched pair) and the suffix (after
   the last), skipping the matched run.

There is NO gap-refinement step, and none is needed (RR57-68): the
patience LIS runs over the FULL candidate cross-product (step 2 admits
every shareable pair), so its result is already a maximal common
subsequence — a ``_refine_gaps`` pass over the unmatched gaps lived
here for years claiming to be "the histogram+Myers hybrid git itself
uses" while calling no difflib at all (its gap LCS recursed into this
same anchoring) and adding ZERO pairs (probed across the corpus); the
story was retracted twice and is now deleted with the code that
carried it.

All functions are pure. No I/O, no globals. The matcher memoizes its result on
construction.
"""

from __future__ import annotations

import math
from collections import namedtuple
from typing import Hashable, Sequence

# The C-accelerated core. When the extension is unavailable (no compiler / failed
# build), we fall back to the pure-Python implementations below — capybase.diff
# is correct either way; the C path is the performance optimization for the hot
# SBCR fitness and name-similarity paths.
try:
    from capybase import _cdiff as _c
    _HAS_C = True
except ImportError:  # pragma: no cover - exercised only without the .so
    _HAS_C = False
    _c = None

# Our own Match namedtuple (the type get_matching_blocks returns). Field names
# mirror difflib.Match (a, b, size) so callers using .size work unchanged; we no
# longer depend on difflib for the type.
Match = namedtuple("Match", ["a", "b", "size"])


def char_ratio(a: str, b: str) -> float:
    """Character-level Gestalt similarity: ``2·|LCS|/(|a|+|b|)``.

    The metric SBCR's fitness and entity-name similarity use. Computes the TRUE
    maximal character LCS (correct where difflib's greedy matching undercounts).
    C-accelerated when the ``_cdiff`` extension is available; otherwise a
    pure-Python O(n·m) DP (correct but slower on large inputs).

    Returns 1.0 for identical, 0.0 for disjoint (no shared characters), in
    ``[0, 1]``. Both-empty → 1.0; one-empty → 0.0.
    """
    # RR26-31: an absent name (an optional identifier that resolved
    # to None) is not a crash — both absent reads as identical (the
    # both-empty convention), one absent as disjoint
    if a is None or b is None:
        return 1.0 if (a is None and b is None) else 0.0
    if _HAS_C:
        return _c.char_ratio(a, b)
    return _char_ratio_py(a, b)


def cosine_similarity(a: list[float], b: list[float]) -> float:
    """Cosine similarity of two equal-length float vectors.

    Returns 0.0 for zero vectors, empty inputs, or length mismatch. The
    canonical vector-similarity helper — shared by the structural entity-match
    tier, the memory embedding retriever, and the orchestrator's critic scorer.
    Previously each of the three had its own copy; the retriever's lacked the
    length-mismatch guard the other two had (a latent bug on unequal-length
    vectors).
    """
    if not a or not b or len(a) != len(b):
        return 0.0
    # RR26-31: a non-finite component (an encoder timeout, a division
    # by zero upstream) poisons dot and the norms to NaN — and IEEE-754
    # comparisons against NaN are all False, so min(1.0, nan) == 1.0
    # and the clamp CERTIFIED corrupt vectors as a PERFECT match (the
    # critic scorer then prioritized the corrupt candidate over valid
    # deterministic solutions). Non-finite input reads as no signal.
    for v in a:
        if not isinstance(v, (int, float)) or not math.isfinite(v):
            return 0.0
    for v in b:
        if not isinstance(v, (int, float)) or not math.isfinite(v):
            return 0.0
    dot = 0.0
    na = 0.0
    nb = 0.0
    for x, y in zip(a, b):
        dot += x * y
        na += x * x
        nb += y * y
    if na <= 0.0 or nb <= 0.0:
        return 0.0
    # RR15-13: clamped to [-1, 1] — the raw quotient drifts past 1.0
    # on near-identical large-magnitude vectors (measured
    # 1.0000000000000007), and downstream math.acos raises domain
    # errors on the overshoot.
    val = dot / (math.sqrt(na) * math.sqrt(nb))
    if not math.isfinite(val):
        return 0.0
    return max(-1.0, min(1.0, val))


def _char_ratio_py(a: str, b: str) -> float:
    """Pure-Python fallback for :func:`char_ratio`: O(n·m) LCS DP.

    Two-row DP over the byte strings (memory O(min(n,m))). Used only when the C
    extension is unavailable — correct but slower on large inputs.
    """
    if not a and not b:
        return 1.0
    if not a or not b:
        return 0.0
    la, lb = len(a), len(b)
    # Outer over the longer, rows sized to the shorter (keeps the DP table small).
    outer, inner = (a, b) if la >= lb else (b, a)
    n_outer, n_inner = max(la, lb), min(la, lb)
    prev = [0] * (n_inner + 1)
    for i in range(n_outer - 1, -1, -1):
        cur = [0] * (n_inner + 1)
        oc = outer[i]
        for j in range(n_inner - 1, -1, -1):
            if oc == inner[j]:
                cur[j] = prev[j + 1] + 1
            else:
                cur[j] = prev[j] if prev[j] >= cur[j + 1] else cur[j + 1]
        prev = cur
    return 2.0 * prev[0] / (la + lb)


class HistogramMatcher:
    """Drop-in replacement for ``difflib.SequenceMatcher`` over element lists.

    Implements histogram diff and exposes the difflib API surface the codebase
    uses: :meth:`get_opcodes`, :meth:`get_matching_blocks`, :meth:`ratio`. The
    constructor signature matches difflib's for a one-line swap:
    ``HistogramMatcher(isjunk=None, a=(), b=(), autojunk=False)``. ``isjunk``
    and ``autojunk`` are accepted for API parity but ignored — the histogram
    implementation never consults them (RR51-07: the old rationale leaned on
    the dead "rarest-element anchoring deprioritizes high-frequency elements"
    story; junk plays no role in this algorithm, and that is the whole of it).

    Like difflib, sequences may be set at construction or via
    :meth:`set_seqs` / :meth:`set_seq1` / :meth:`set_seq2`. The match is
    computed lazily on first access and memoized.
    """

    def __init__(
        self,
        isjunk: object = None,
        a: Sequence[Hashable] = (),
        b: Sequence[Hashable] = (),
        *,
        autojunk: bool = False,
    ) -> None:
        # isjunk/autojunk accepted but ignored (see class docstring).
        self._a: list = list(a)
        self._b: list = list(b)
        self._matches: list[tuple[int, int]] | None = None  # memoized LCS pairs

    # -- difflib API parity --------------------------------------------------

    def set_seqs(self, a: Sequence[Hashable], b: Sequence[Hashable]) -> None:
        self._a, self._b = list(a), list(b)
        self._matches = None

    def set_seq1(self, a: Sequence[Hashable]) -> None:
        self._a = list(a)
        self._matches = None

    def set_seq2(self, b: Sequence[Hashable]) -> None:
        self._b = list(b)
        self._matches = None

    def get_opcodes(self) -> list[tuple[str, int, int, int, int]]:
        """The diff as a list of ``(tag, i1, i2, j1, j2)`` opcode tuples.

        ``tag`` is one of ``equal`` / ``replace`` / ``delete`` / ``insert``.
        Opcodes are contiguous and cover both sequences fully, exactly as
        ``difflib.SequenceMatcher.get_opcodes`` produces.
        """
        matches = self._matching_pairs()
        return _matches_to_opcodes(self._a, self._b, matches)

    def get_matching_blocks(self) -> list[Match]:
        """The matching regions as ``Match(i, j, n)`` namedtuples.

        ``a[i:i+n] == b[j:j+n]``. The list is terminated by the sentinel
        ``Match(len(a), len(b), 0)``. Field names mirror difflib's so callers
        using ``.size`` / ``.a`` / ``.b`` work unchanged.
        """
        matches = self._matching_pairs()
        return _matches_to_matching_blocks(self._a, self._b, matches)

    def ratio(self) -> float:
        """Similarity in [0, 1]: ``2*M/T`` where M = matched, T = len(a)+len(b).

        Same formula as difflib's ``SequenceMatcher.ratio``. Note: this is a
        *line/token-level* ratio over the list inputs; for character-level
        Gestalt similarity use :func:`char_ratio` on the joined strings.
        """
        matches = self._matching_pairs()
        total = len(self._a) + len(self._b)
        if total == 0:
            return 1.0
        return 2.0 * len(matches) / total

    # -- core ----------------------------------------------------------------

    #: Maximum total cross-product candidate pairs (sum count_a * count_b)
    #: handed to the LIS matcher in one pass. Pathological generated files
    #: with thousands of identical lines (e.g. ``}``) can generate 100M+
    #: pairs well below a 30k-line count guard and blow the 7 GB memory cap.
    #: When exceeded, the heaviest repeated elements are excluded first until
    #: the pair sum fits, preserving exact matching on unique/rare anchors.
    _MAX_CANDIDATE_PAIRS: int = 5_000_000

    def _matching_pairs(self) -> list[tuple[int, int]]:
        """The memoized LCS as a sorted list of ``(a_index, b_index)`` pairs.

        C-accelerated when the ``_cdiff`` extension is available; otherwise the
        pure-Python ``_histogram_diff``. Both produce the same maximal monotone
        matching — the C path is the hot default.
        """
        if self._matches is None:
            a, b = self._a, self._b
            if not a or not b:
                self._matches = []
                return self._matches
            from collections import Counter
            ca = Counter(a)
            cb = Counter(b)
            shared = [
                (cnt * cb[k], k) for k, cnt in ca.items() if k in cb
            ]
            pair_sum = sum(w for w, _ in shared)
            if pair_sum <= self._MAX_CANDIDATE_PAIRS:
                if _HAS_C:
                    raw = _c.histogram_match(a, b)
                    # The C path mirrors this same anchoring (its internal
                    # gap refinement is the same no-op — RR57-68); sort
                    # for stability.
                    self._matches = sorted(raw) if raw else []
                else:
                    self._matches = _histogram_diff(a, b)
            else:
                shared.sort(key=lambda item: item[0], reverse=True)
                excluded: set = set()
                rem = pair_sum
                for w, k in shared:
                    if rem <= self._MAX_CANDIDATE_PAIRS:
                        break
                    excluded.add(k)
                    rem -= w
                idx_a = [i for i, x in enumerate(a) if x not in excluded]
                idx_b = [j for j, y in enumerate(b) if y not in excluded]
                if not idx_a or not idx_b:
                    self._matches = []
                else:
                    sub_a = [a[i] for i in idx_a]
                    sub_b = [b[j] for j in idx_b]
                    raw_sub = (
                        sorted(_c.histogram_match(sub_a, sub_b) or [])
                        if _HAS_C else _histogram_diff(sub_a, sub_b)
                    )
                    self._matches = [
                        (idx_a[i], idx_b[j]) for i, j in raw_sub
                    ]
        return self._matches


def line_matcher(a: Sequence[Hashable], b: Sequence[Hashable]) -> HistogramMatcher:
    """Convenience constructor: the one-seam swap target for line/token diffs.

    Equivalent to ``HistogramMatcher(None, a, b, autojunk=False)`` — the form
    capybase's call sites use with difflib. Provided so a swap is a single
    import + construction change with no logic edit.
    """
    return HistogramMatcher(None, a, b, autojunk=False)


# ---------------------------------------------------------------------------
# Core histogram-diff algorithm
# ---------------------------------------------------------------------------


def _histogram_diff(a: list, b: list) -> list[tuple[int, int]]:
    """Histogram diff of two element lists → matching ``(i, j)`` index pairs.

    Returns the longest common subsequence as a list of ``(a_index, b_index)``
    pairs, sorted by ``a_index`` (equivalently by ``b_index`` — the pairs are a
    monotonically increasing matching on BOTH axes, the LCS invariant). An empty
    list means the two share no common element (a pure replace).

    The algorithm collects every ``(a, b)`` candidate pair for shared
    elements and matches them via a patience-style
    longest-increasing-subsequence on b-indices (each a-position's
    b-candidates emitted in descending order — the anchoring emerges
    from that emission order, not from any rarity computation; see the
    RR15-15 comment below). There is NO gap-refinement step
    (RR57-68 deleted it) — the LIS anchors are the answer. See the
    module docstring. (RR51-07.)
    """
    if not a or not b:
        return []
    # Index of every element in b: element → list of b-indices (ascending).
    b_index: dict = {}
    for j, elem in enumerate(b):
        b_index.setdefault(elem, []).append(j)

    # Candidate matches: for each a-index whose element appears in b, the full
    # cross-product of (a_index, b_index) pairs. To find the maximal monotone
    # matching (strictly increasing on both axes), we take the longest
    # strictly-increasing subsequence on b — patience diff. (RR15-15: the
    # frequency tables an earlier "rarest-first" design computed were DEAD
    # code — the anchoring comes entirely from the patience emission order
    # below, and the docstring's rarest-first claim described that dead
    # design.)
    # For each a-index (ascending), emit its (a_index, b_index) candidates with
    # b descending — this is the patience-diff trick: emitting a candidate's
    # b-indices in DESCENDING order means each replaces the pile top, so only
    # one b-value per a-index survives into the LIS (no two pairs share an
    # a-index), and the longest increasing run is found.
    candidates: list[tuple[int, int]] = []
    for i, elem in enumerate(a):
        idxs = b_index.get(elem)
        if not idxs:
            continue
        for bj in reversed(idxs):  # descending → patience one-per-a-index
            candidates.append((i, bj))
    if not candidates:
        return []
    matches = _patience_lis(candidates)
    # RR57-68: no gap refinement — the LIS ran over the FULL candidate
    # cross-product above, so it already IS the maximal common
    # subsequence (the deleted _refine_gaps pass added 0 pairs and its
    # "histogram+Myers hybrid" story described code that never ran).
    return matches


def _patience_lis(
    candidates: list[tuple[int, int]],
) -> list[tuple[int, int]]:
    """Patience-sort longest strictly-increasing subsequence on b-index.

    ``candidates`` is a list of ``(a_index, b_index)`` pairs in a-ascending
    order, with each a-index's b-candidates emitted in DESCENDING order (so
    only one b per a-index survives into the LIS). Returns the longest
    subsequence strictly increasing on b — a valid LCS matching.

    Standard patience-sort with binary search: piles[k] holds the candidate
    ending the best length-(k+1) increasing run. Predecessors reconstruct the
    full subsequence.
    """
    piles: list[int] = []  # indices into candidates
    pred: list[int] = [-1] * len(candidates)
    for i, (_, bv) in enumerate(candidates):
        # Find the leftmost pile whose b-value >= bv (strictly increasing).
        lo, hi = 0, len(piles)
        while lo < hi:
            mid = (lo + hi) // 2
            if candidates[piles[mid]][1] < bv:
                lo = mid + 1
            else:
                hi = mid
        if lo > 0:
            pred[i] = piles[lo - 1]
        if lo == len(piles):
            piles.append(i)
        else:
            piles[lo] = i
    # Reconstruct from the top pile.
    result: list[tuple[int, int]] = []
    k = piles[-1] if piles else -1
    while k >= 0:
        result.append(candidates[k])
        k = pred[k]
    result.reverse()
    return result


# ---------------------------------------------------------------------------
# Matches → difflib API shapes
# ---------------------------------------------------------------------------


def _matches_to_opcodes(
    a: list, b: list, matches: list[tuple[int, int]],
) -> list[tuple[str, int, int, int, int]]:
    """Convert matching pairs to difflib-style ``(tag, i1, i2, j1, j2)`` opcodes.

    Walks the matches, emitting ``equal`` for matched runs and
    ``replace``/``delete``/``insert`` for the gaps, exactly as difflib does:
    a gap with elements on both sides → replace; a gap only in a → delete;
    a gap only in b → insert.
    """
    opcodes: list[tuple[str, int, int, int, int]] = []
    i = j = 0
    # Group consecutive matches into equal runs; emit opcodes for gaps between.
    idx = 0
    while idx < len(matches):
        # Emit any gap before this match run.
        run_start_i, run_start_j = matches[idx]
        if run_start_i > i or run_start_j > j:
            opcodes.append(_gap_opcode(i, run_start_i, j, run_start_j))
        # Extend the equal run as far as consecutive (i+1, j+1) pairs go.
        i, j = run_start_i, run_start_j
        run_len = 1
        idx += 1
        while (
            idx < len(matches)
            and matches[idx] == (i + run_len, j + run_len)
        ):
            run_len += 1
            idx += 1
        opcodes.append((
            "equal", i, i + run_len, j, j + run_len,
        ))
        i += run_len
        j += run_len
    # Trailing gap after the last match.
    if i < len(a) or j < len(b):
        opcodes.append(_gap_opcode(i, len(a), j, len(b)))
    return opcodes


def _gap_opcode(
    i1: int, i2: int, j1: int, j2: int,
) -> tuple[str, int, int, int, int]:
    """The opcode for an unmatched region: replace / delete / insert."""
    if i1 < i2 and j1 < j2:
        return ("replace", i1, i2, j1, j2)
    if i1 < i2:
        return ("delete", i1, i2, j1, j2)
    return ("insert", i1, i2, j1, j2)


def _matches_to_matching_blocks(
    a: list, b: list, matches: list[tuple[int, int]],
) -> list[Match]:
    """Convert matching pairs to matching blocks (``Match`` namedtuples).

    Returns ``Match(a=i, b=j, size=n)`` namedtuples (field names mirror
    difflib's so callers using ``.size`` / ``.a`` / ``.b`` work unchanged).
    Coalesces consecutive ``(i+k, j+k)`` pairs into a single block of length
    ``n``, terminated by the sentinel ``Match(len(a), len(b), 0)``.
    """
    blocks: list[Match] = []
    idx = 0
    while idx < len(matches):
        i, j = matches[idx]
        n = 1
        idx += 1
        while (
            idx < len(matches)
            and matches[idx] == (i + n, j + n)
        ):
            n += 1
            idx += 1
        blocks.append(Match(i, j, n))
    blocks.append(Match(len(a), len(b), 0))  # sentinel
    return blocks
