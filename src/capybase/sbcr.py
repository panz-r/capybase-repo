"""SBCR: Search-Based Combination Resolution.

A deterministic, language-agnostic resolver that searches for the best
*combination* resolution of a conflict: a merge made entirely of lines taken
from the two sides, each side's lines kept in their original relative order (an
order-preserving interleaving). The found ~98.6% of real-world
combination resolutions contain no newly-invented lines, so this search space
covers the overwhelming majority of "both sides added / both sides restructured"
conflicts that have no single correct side.

Fitness (the evaluation function) is the **mean character-level similarity
(Gestalt) of the candidate to both parents** (arXiv:2605.16646 §4.1: median
Spearman ≈0.79 to developer-chosen resolutions). Similarity uses
:func:`capybase.diff.char_ratio` (C-accelerated LCS) — no training, no model,
no external dependencies.

Search strategy:
- **Exhaustive** enumeration of all order-preserving interleavings when the
  block is small (product of side line counts ≤ ``EXHAUSTIVE_THRESHOLD``).
  This is optimal over the space and fast (≤ ~1k candidates).
- **Random-restart hill climbing** for larger blocks, with prior work's three
  operators (add a line, remove a line, exchange positions). Bounded by
  ``max_iterations`` so cost is predictable.

Safety contract: like the structural resolver, SBCR is a *candidate generator*.
Its output is STILL run through the full validation pipeline
(markers/splice/AST/syntax) by the orchestrator before being accepted. So SBCR
can only help — when its combination guess is wrong, validation rejects it and
the conflict falls through to the LLM. It is wired in AFTER the structural
pre-resolver and BEFORE the model, so the cheap provably-safe rules always run
first; SBCR only fires on conflicts the structural resolver declined.

Scope guard: SBCR fires ONLY when the diff3-refined base is empty — i.e. a true
*addition* conflict where both sides added content with no shared base line. The
's search space is combination resolutions, which presuppose additions;
applying it to *modifications* of a shared line (e.g. both sides changed
``x = 1`` differently) would let the fitness rank the two contradictory lines'
concatenation above either side alone — a semantically-wrong last-wins merge
that can even be syntactically valid (the second assignment shadows the first).
Restricting to empty-base conflicts keeps SBCR safe-by-scope in addition to
safe-by-validation: it never even proposes on a modification conflict.

All functions here are pure (no I/O, no model, no git) and exhaustively
unit-testable.
"""

from __future__ import annotations

import random
import time
from dataclasses import dataclass
from math import comb
from typing import Iterator

from capybase.diff import char_ratio

from capybase.conflict_model import ConflictUnit

# Exhaustive search when C(len(ours)+len(theirs), len(ours)) is at most this.
# Keeps exhaustive cost ≤ ~1k candidates / sub-millisecond. Beyond it, hill
# climbing takes over (near-optimal in practice, bounded cost).
EXHAUSTIVE_THRESHOLD = 1024

# TRIAL-R44 IC17 (php-history-0024, the split sub-unit class): the
# replace-shape containment guard. A lopsided split's fragmented base
# degrades to "" even when the parent block is a modification conflict
# (the old version vs its rewrite), so BOTH empty-base scope guards read
# "addition" and the interleave space keeps both versions — the
# Frankenstein concatenation: the classref block duplicated, the stale
# copy's ``if (...) {`` unclosed (its closers live outside the fragment),
# brace COUNT unchanged so no counter sees it, and gcc reports the
# nesting damage 500 lines downstream. The missing scope fact is in the
# SIDES: when one side's content is largely CONTAINED in the other's
# (normalized lines; the old version's skeleton survives inside the
# rewrite), the pair is replace-shaped whatever the degraded base
# claims — the union of two versions is a duplicate definition, not a
# combination. Calibrated over every selection file's corpus sweep
# (68 sbcr accepts): zero existing wins carry containment ≥ this.
REPLACE_SHAPE_CONTAINMENT = 0.80
REPLACE_SHAPE_MIN_LINES = 4

#: Structural punctuation that is coincidence at any conflict seam, not
#: content — excluded from the containment signal's numerator AND
#: denominator so shared ``}`` / ``return;`` lines can't fake a replace
#: shape (the calibration's accepts share these freely).
_REPLACE_SHAPE_DELIMS = frozenset({
    "{", "}", "};", ")", ");", "else", "} else {", "return;", "break;",
    "continue;", "return",
})


def _content_lines(text: str) -> list[str]:
    """The replace-shape signal's grain: non-blank lines, whitespace
    collapsed (the split's sides carry the same code at different
    indentation — raw comparison saw 0.07 where the content matched 0.88),
    delimiter-only lines dropped."""
    return [
        s
        for s in (" ".join(ln.split()) for ln in (text or "").split("\n"))
        if s and s not in _REPLACE_SHAPE_DELIMS
    ]


def _replace_shaped(ours: str, theirs: str) -> bool:
    """TRIAL-R44 IC17: are these two block versions near-duplicates — one
    side's content largely contained in the other's (≥
    REPLACE_SHAPE_CONTAINMENT of its content lines present verbatim in the
    other side, over at least REPLACE_SHAPE_MIN_LINES lines)? True
    additions are disjoint by construction, so the guard is silent for
    them (corpus-sweep calibration: all 68 accepts at 0.00)."""
    a, b = _content_lines(ours), _content_lines(theirs)
    if not a or not b:
        return False
    sb = set(b)
    a_in = sum(1 for ln in a if ln in sb)
    sa = set(a)
    b_in = sum(1 for ln in b if ln in sa)
    return (
        (len(a) >= REPLACE_SHAPE_MIN_LINES
         and a_in / len(a) >= REPLACE_SHAPE_CONTAINMENT)
        or (len(b) >= REPLACE_SHAPE_MIN_LINES
            and b_in / len(b) >= REPLACE_SHAPE_CONTAINMENT)
    )


def _search_blocks(
    ours: list[str], theirs: list[str], *, floor: float,
    max_iterations: int, stagnation_limit: int, max_time: float,
    rng: random.Random,
) -> tuple[list[str] | None, float]:
    """Best interleaving of two side line lists (shared by raw + refined).

    RR15-47: the search runs over BLOCKS, not flattened lines — the old
    code grouped into blocks and immediately discarded them, exploding
    the space from C(blocks) to C(lines) and letting the interleaver
    splice single lines between a control header and its body (probe:
    a hill-climb seed settled init_c() right after the setup() header,
    splitting the block). _group_into_blocks' docstring contract —
    lines within a block stay together — is now the search's actual
    unit; the winning block sequence flattens back to lines."""
    ob = _group_into_blocks(ours)
    tb = _group_into_blocks(theirs)
    space = _interleaving_count(len(ob), len(tb))
    if space == 0:
        return None, 0.0
    if space <= EXHAUSTIVE_THRESHOLD and len(ob) + len(tb) <= 500:
        res, score = _exhaustive_best(ob, tb, floor=floor)
    else:
        res, score = _hill_climb_best(
            ob, tb, floor=floor, max_iterations=max_iterations,
            stagnation_limit=stagnation_limit, max_time=max_time, rng=rng)
    if res is None:
        return None, score
    return [line for block in res for line in block], score


def _fill_skeleton(skeleton: str, fills: list[str],
                   labels: tuple[str, str, str] | None = None) -> str | None:
    """Replace the skeleton's conflict blocks with resolutions, in order.

    Everything outside the ``<<<<<<< … >>>>>>>`` regions — the clean merge
    git already produced — passes through untouched.

    RR16-30: returns None when the skeleton and the fills do not
    align — more conflict regions than fills (the excess region's raw
    markers used to leak verbatim into the "resolved" text), or fewer
    (the surplus fill used to vanish silently, a clean-looking file
    missing a whole resolution). The caller declines; it never splices
    markers and never crashes mid-loop. ``=======`` is deliberately
    NOT a decline trigger: every real leak retains its region
    delimiters (``<<<<<<<``/``|||||||``/``>>>>>>>``), while a lone
    ``=======`` line is legitimate content (markdown setext, RST
    underlines) that the fills may lawfully carry.

    With ``labels`` (the run's nonce labels — the production path) only
    git's OWN labeled marker lines open, close or leak (RF-871, the
    parser's law): a marker-SHAPED content line in the clean merge is
    content. The shape walk opened a region at such a line and swallowed
    every clean line up to git's real closer, under an alignment check
    that still passed."""
    from capybase.adapters.parsers import is_marker_line
    if labels is not None:
        own = {f"<<<<<<< {labels[0]}": "<<<<<<<",
               f"||||||| {labels[1]}": "|||||||",
               f">>>>>>> {labels[2]}": ">>>>>>>"}

        def marker(line: str) -> str | None:
            return own.get(line.rstrip("\r"))
    else:
        marker = is_marker_line
    lines = skeleton.split("\n")
    out: list[str] = []
    i = 0
    k = 0
    while i < len(lines):
        if marker(lines[i]) == "<<<<<<<" and k < len(fills):
            while i < len(lines) and marker(lines[i]) != ">>>>>>>":
                i += 1
            i += 1  # past >>>>>>>
            out.extend(fills[k].split("\n"))
            k += 1
        else:
            out.append(lines[i])
            i += 1
    if k != len(fills) or any(
            marker(ln) in ("<<<<<<<", "|||||||", ">>>>>>>")
            for ln in out):
        return None
    return "\n".join(out)


@dataclass(frozen=True)
class CombinationResolution:
    """Result of a combination-search attempt.

    ``text`` is the resolved block-interior (same shape as an LLM candidate's
    ``resolved_text`` — splices identically). ``None`` means no candidate was
    found (the search space was empty or every candidate was rejected as
    degenerate). ``fitness`` is the candidate's mean similarity to the two
    parents, recorded for journaling/tuning. ``skip_reason`` is a short human
    phrase naming WHY the search declined (empty base, below floor, shrinkage
    guard, …) so the orchestrator can journal a meaningful decline rather than
    a silent fall-through.
    """

    text: str | None
    fitness: float
    skip_reason: str | None = None
    #: "raw" (interleave of the marker sides — the prior behavior) or
    #: "refined-blocks" (per-block search filled into the clean-merge
    #: skeleton — the 0017 path).
    mode: str = "raw"

    @property
    def resolved(self) -> bool:
        return self.text is not None


def _effective_base(unit: ConflictUnit) -> str:
    """The conflict's true base region: the diff3-refined base when the extractor
    recorded one, else the raw marker base.

    The raw ``unit.base.text`` is the text between the ``|||||||`` and ``=======``
    markers as git wrote them — which can include adjacent context lines that
    aren't actually part of the conflict's ancestor region. The extractor's
    ``_refine_with_diff3`` recomputes the minimal conflict base via
    ``git merge-file``; when available, that is the accurate ancestor region and
    is what the empty/non-empty scope check should see. Missing keys are treated
    as "no refinement" (fall back to raw) — refinement is advisory.
    """
    # RR15-47: assignment-bypassed None (pydantic normalizes only at
    # construction) — the advisory refinement falls back to the raw base.
    refined = (unit.structural_metadata or {}).get("diff3_refined")
    if isinstance(refined, dict) and "base" in refined:
        return refined.get("base") or ""
    return unit.base.text or ""


def _nonblank_lines(text: str) -> int:
    """Count of non-blank lines — the size signal for the balance metric."""
    return sum(1 for line in (text or "").splitlines() if line.strip())


def balance(unit: ConflictUnit) -> float:
    """How balanced the two conflict sides are, in ``[0, 1]``.

    Defined as ``min(cur, rep) / max(cur, rep)`` over non-blank line counts.
    1.0 = perfectly balanced (both sides the same size); →0 = heavily imbalanced
    (one side much larger). Survey §4.2: SBCR (combination search) WINS on
    balanced conflicts and LOSES to the LLM on imbalanced ones — the LLM is
    better when one side changed far more than the other. So the orchestrator
    uses this to decide whether an SBCR result is accepted outright (balanced)
    or treated as advisory while the LLM runs (imbalanced).

    Pure function of the unit's current/replayed side texts; no I/O. Returns 0.0
    if either side is empty (those are degenerate — SBCR declines anyway).
    """
    cur = _nonblank_lines(unit.current.text or "")
    rep = _nonblank_lines(unit.replayed.text or "")
    if cur == 0 or rep == 0:
        return 0.0
    return min(cur, rep) / max(cur, rep)


# ---------------------------------------------------------------------------
# Fitness: mean textual similarity to both parents
# ---------------------------------------------------------------------------


def _ratio(a: list[str], b: list[str]) -> float:
    """Character-level Gestalt similarity over two side line lists.

    The lines are joined before measuring, so the ratio is computed at
    *character* granularity (``2·|LCS|/(|a|+|b|)``) rather than line
    granularity. Empirical SBCR tuning work (camposjunior2025 / arXiv:2605.16646
    §4.1) found character-level LCS (Gestalt) the best similarity metric for the
    SBCR fitness function, with the mean aggregation here reaching median
    Spearman ≈0.79 to human resolutions — above line-level and token-level
    alternatives. Uses :func:`capybase.diff.char_ratio` (C-accelerated) on the
    joined text. Returns 1.0 for identical; 0.0 only when the two share no
    characters at all.
    """
    if not a and not b:
        return 1.0
    # RR15-47: the search carries BLOCKS as items — flatten before
    # joining so fitness measures the same text whichever granularity
    # the candidate sequence is in.
    fa = [x for it in a for x in (it if isinstance(it, list) else [it])]
    fb = [x for it in b for x in (it if isinstance(it, list) else [it])]
    return char_ratio("\n".join(fa), "\n".join(fb))


def fitness(candidate: list[str], ours: list[str], theirs: list[str]) -> float:
    """Mean character-level similarity of the candidate to each parent.

    This is prior work's evaluation function: a good combination is close in
    text to BOTH sides (it contains lines from both, in a sensible order).
    Character-level Gestalt + mean aggregation reaches median Spearman ≈0.79
    with developer-chosen resolutions (arXiv:2605.16646 §4.1).
    """
    return (_ratio(candidate, ours) + _ratio(candidate, theirs)) / 2.0


# ---------------------------------------------------------------------------
# Search space: order-preserving interleavings
# ---------------------------------------------------------------------------


def _group_into_blocks(lines: list[str]) -> list[list[str]]:
    """Split lines into logical blocks for block-aware interleaving.

    A block boundary occurs at:
    - Blank lines
    - Preprocessor directives at column 0 (``#include``, ``#define``, etc.)
    - Indentation drops of ≥2 spaces relative to the previous non-blank line

    Lines within a block stay together during interleaving — the combination
    search never breaks a block across an insertion boundary. This reduces
    the search space and prevents syntactically nonsensical splices (e.g.,
    splitting an if/for/while block).
    """
    if not lines:
        return []
    blocks: list[list[str]] = []
    current: list[str] = []
    prev_indent = -1
    for line in lines:
        is_blank = not line.strip()
        is_pp = line.lstrip().startswith("#") and (not line or line[0] == "#")
        indent = len(line) - len(line.lstrip())
        # Start a new block at boundaries.
        if current and (is_blank or is_pp or (indent < prev_indent - 1 and indent >= 0)):
            blocks.append(current)
            current = []
        current.append(line)
        if not is_blank:
            prev_indent = indent
    if current:
        blocks.append(current)
    return blocks


def _interleavings(ours: list[str], theirs: list[str]) -> Iterator[list[str]]:
    """Yield every order-preserving interleaving of ``ours`` and ``theirs``.

    A candidate is a sequence where each side's lines appear in their original
    relative order, but the two sides may be merged in any way. This is exactly
    prior work's search space (line-wise combinations, no new lines). The count
    is C(m+n, m); the caller bounds this before calling.
    """
    if not ours:
        yield list(theirs)
        return
    if not theirs:
        yield list(ours)
        return
    head_o, *rest_o = ours
    for rest in _interleavings(rest_o, theirs):
        yield [head_o, *rest]
    head_t, *rest_t = theirs
    for rest in _interleavings(ours, rest_t):
        yield [head_t, *rest]


def _interleaving_count(m: int, n: int) -> int:
    """Number of order-preserving interleavings of m and n lines = C(m+n, m)."""
    if m < 0 or n < 0:
        return 0
    return comb(m + n, m)


# ---------------------------------------------------------------------------
# Search: exhaustive (small) or random-restart hill climbing (large)
# ---------------------------------------------------------------------------


def _exhaustive_best(
    ours: list[str], theirs: list[str], *, floor: float
) -> tuple[list[str] | None, float]:
    """Try every interleaving; return the highest-fitness one (ties → first).

    Optimal over the full search space. Only called when the space is small
    (≤ ``EXHAUSTIVE_THRESHOLD`` candidates). ``floor`` is the minimum fitness a
    candidate must clear to be accepted — the empty/one-sided candidates that
    would just drop a whole side are filtered here.
    """
    best: list[str] | None = None
    best_fit = -1.0
    for cand in _interleavings(ours, theirs):
        f = fitness(cand, ours, theirs)
        if f > best_fit:
            best_fit, best = f, cand
    if best is None or best_fit < floor:
        return None, best_fit
    return best, best_fit


def _hill_climb_best(
    ours: list[str],
    theirs: list[str],
    *,
    floor: float,
    max_iterations: int,
    rng: random.Random,
    stagnation_limit: int = 10,
    max_time: float = 15.0,
) -> tuple[list[str] | None, float]:
    """Random-restart hill climbing over the order-preserving union space.

    SBCR's scope is addition conflicts (empty base), so every candidate is the
    UNION of both sides' lines — the search is over *orderings* of that union,
    not over subsets. This is critical for the character-level Gestalt fitness:
    a shorter candidate has proportionally fewer non-matching characters and so
    scores spuriously high under mean similarity. Constraining the search to
    full unions makes the fitness a tie-breaker over orderings (its strength,
    Spearman ≈0.79) rather than a length-biased selector.

    The neighborhood is **adjacent cross-side swaps**: swapping two adjacent
    lines that originate from different sides. This preserves each side's
    internal order (the order-preserving invariant) while exploring exactly the
    interleaving space that ``_interleavings`` enumerates exhaustively. Random
    restarts sample fresh orderings when a local optimum is reached.

    Three termination criteria:
    - ``max_iterations``: hard budget on fitness evaluations.
    - ``stagnation_limit``: stop after this many consecutive non-improving evals.
    - ``max_time``: wall-clock budget in seconds.

    Returns the best candidate found above ``floor``, else (None, score).
    """
    pool = ours + theirs  # the union; every candidate uses all of it
    if not pool:
        return None, -1.0
    deadline = time.monotonic() + max_time if max_time > 0 else None

    # Origin tags: which side each line in the union came from (Ours=True).
    # Needed so the neighborhood only swaps adjacent lines from DIFFERENT sides
    # (a same-side swap would violate the order-preserving invariant).
    origins = [True] * len(ours) + [False] * len(theirs)

    def _random_interleaving() -> tuple[list[str], list[bool]]:
        # Merge the two ordered lists, choosing at random which side to draw
        # from next. Returns the merged lines AND their origins.
        merged: list[str] = []
        m_orig: list[bool] = []
        i = j = 0
        while i < len(ours) and j < len(theirs):
            if rng.random() < 0.5:
                merged.append(ours[i]); m_orig.append(True); i += 1
            else:
                merged.append(theirs[j]); m_orig.append(False); j += 1
        while i < len(ours):
            merged.append(ours[i]); m_orig.append(True); i += 1
        while j < len(theirs):
            merged.append(theirs[j]); m_orig.append(False); j += 1
        return merged, m_orig

    def _neighbors(cand: list[str], orig: list[bool]) -> Iterator[tuple[list[str], list[bool]]]:
        # Adjacent cross-side swap: swap positions k, k+1 where origins differ.
        # This is the minimal move that changes the interleaving while keeping
        # each side's internal order intact. Every order-preserving interleaving
        # is reachable from any other via a sequence of these swaps.
        for k in range(len(cand) - 1):
            if orig[k] == orig[k + 1]:
                continue  # same side → swapping would violate order preservation
            nb = list(cand)
            nb[k], nb[k + 1] = nb[k + 1], nb[k]
            no = list(orig)
            no[k], no[k + 1] = no[k + 1], no[k]
            yield nb, no

    best: list[str] | None = None
    best_fit = -1.0
    iters = 0
    # Consecutive restarts that reached their local peak without improving
    # the global best (reset to 0 whenever the best improves). When this
    # exceeds stagnation_limit, the search has plateaued → stop.
    stagnation = 0

    def _time_up() -> bool:
        return deadline is not None and time.monotonic() >= deadline

    while iters < max_iterations and stagnation < stagnation_limit and not _time_up():
        current, cur_orig = _random_interleaving()
        current_fit = fitness(current, ours, theirs)
        iters += 1
        if current_fit > best_fit:
            best_fit, best = current_fit, list(current)
            stagnation = 0
        # Climb until no neighbor improves (first-improvement move).
        improved = True
        while improved and iters < max_iterations and stagnation < stagnation_limit and not _time_up():
            improved = False
            for nb, no in _neighbors(current, cur_orig):
                if iters >= max_iterations or stagnation >= stagnation_limit or _time_up():
                    break
                iters += 1
                f = fitness(nb, ours, theirs)
                if f > best_fit:
                    best_fit, best = f, list(nb)
                    stagnation = 0
                if f > current_fit:
                    current, cur_orig, current_fit = nb, no, f
                    improved = True
                    break  # first-improvement: re-scan neighbors from the new current
        # RR18-30: stagnation counts RESTARTS, not neighbor evals — a
        # first-improvement climb must scan past any number of
        # non-improving neighbors to find its next move (counting
        # those aborted the whole search after 11 of 200 evals, and
        # the random restarts the design exists for never ran).
        # stagnation carries across restarts, bounding churn.
        if not improved:
            stagnation += 1
    if best is None or best_fit < floor:
        return None, best_fit
    return best, best_fit


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------


def _refined_block_search(
    unit: ConflictUnit, *, floor: float, max_iterations: int,
    stagnation_limit: int, max_time: float, seed: int | None,
) -> tuple[str, float] | None:
    """Search the diff3 conflict blocks; reconstruct via the merge skeleton.

    Returns ``(full_region_text, worst_block_fitness)`` or None to fall
    back to the raw-interleave path. Every block must be a clean add/add
    shape (both sides non-empty — the refined analog of the empty-base
    scope guard) and clear the fitness floor; one bad block declines the
    whole refined attempt, keeping the two modes from mixing.
    """
    from capybase.adapters.git_diff3 import merge_file_diff3_with_skeleton
    result = merge_file_diff3_with_skeleton(
        unit.base.text or "", unit.current.text or "",
        unit.replayed.text or "")
    if result is None:
        return None
    blocks, skeleton, labels = result
    # RR24-11: defense at the consumer too — `not blocks` must mean
    # a parsed EMPTY conflict list (the clean-merge-at-git's-own-
    # alignment verdict), never an unparseable stream smuggled in
    # as a None first element.
    if blocks is None:
        return None
    rng = random.Random(seed)
    if not blocks:
        # The sides merge cleanly at git's own alignment — the union IS
        # the clean merge (the markers over-included a pseudo-conflict).
        return skeleton, 1.0
    fills: list[str] = []
    worst = 1.0
    for b in blocks:
        if b.base.strip():
            # Modification conflict (shared base lines the sides changed) —
            # the same scope guard as the raw path, applied per block: the
            # interleave space is unsafe here (a contradictory last-wins
            # concatenation can outrank either side), so decline and let
            # the raw path's gate / the LLM handle it.
            return None
        # TRIAL-R44 IC17: the replace-shape guard, per block. With the
        # degraded empty base the block IS the whole sides (no skeleton
        # context to separate versions), so this is the exact seat where
        # the old-version/new-version pair reads add/add.
        if _replace_shaped(b.ours, b.theirs):
            return None
        # RR38-62: the PHYSICAL axis — splitlines tore at U+2028 and
        # the "\n".join below rewrote the separator into a literal
        # newline INSIDE the resolution's string content.
        o = b.ours.split("\n")
        t = b.theirs.split("\n")
        if not o or not t:
            return None  # deletion/mixed shape — not add/add
        best, best_fit = _search_blocks(
            o, t, floor=floor, max_iterations=max_iterations,
            stagnation_limit=stagnation_limit, max_time=max_time, rng=rng)
        if best is None:
            return None  # below floor — leave the unit to the raw path
        worst = min(worst, best_fit)
        fills.append("\n".join(best))
    filled = _fill_skeleton(skeleton, fills, labels)
    if filled is None:
        # RR16-30: skeleton/fills misalignment — marker leakage or a
        # dropped fill. Decline to the raw path rather than splice raw
        # conflict markers into a "resolved" file.
        return None
    return filled, worst


def resolve_by_combination_search(
    unit: ConflictUnit,
    *,
    floor: float = 0.6,
    max_iterations: int = 2000,
    stagnation_limit: int = 10,
    max_time: float = 15.0,
    seed: int | None = None,
    use_refined: bool = True,
) -> CombinationResolution:
    """Attempt a search-based combination resolution of ``unit``.

    Searches order-preserving interleavings of the conflict's ours/theirs side
    lines for the one with maximal mean similarity to both parents. Returns the
    best candidate if its fitness clears ``floor``; otherwise an unresolved
    result (the search found nothing worth proposing, so defer to the LLM).

    Parameters
    ----------
    floor : float
        Minimum fitness to accept a candidate. The's fitness tops out at
        ~0.83 for a clean both-sides combination; below ~0.6 the candidate is
        essentially one-sided (it drops most of a side), which is not a genuine
        combination and is better left to the LLM.
    max_iterations : int
        Hard budget on total fitness evaluations for hill climbing on large
        blocks.
    stagnation_limit : int
        Stop the hill-climb search after this many consecutive non-improving
        evaluations.
        Once fitness plateaus, further restarts re-find the same local optima,
        so continuing wastes budget.
    max_time : float
        Wall-clock budget in seconds for hill climbing on large blocks
        (arXiv:2605.16646 §4.1 tunes to 15s). 0 disables the time budget. The
        exhaustive path is already bounded by ``EXHAUSTIVE_THRESHOLD`` and
        ignores this.
    seed : int | None
        RNG seed for reproducible hill climbing (tests pass a fixed seed).

    The resolver reads ``unit.current.text`` / ``unit.replayed.text`` (the
    diff3-refined sides are preferred at extraction, so these are the tightest
    available). Base gates the *scope*: SBCR fires only when base is empty (a
    true addition conflict). On a non-empty base the sides modify shared content,
    where the search space includes semantically-wrong concatenations (two
    contradictory lines, last-wins) — so we decline and defer to the LLM. This
    makes SBCR safe-by-scope, not just safe-by-validation.

    The base used for the scope check is the **diff3-refined** base when the
    extractor recorded one (``structural_metadata["diff3_refined"]["base"]``),
    else the raw ``unit.base.text``. The refined base is the true minimal
    conflict-ancestor region; the raw marker base can over-include adjacent
    context lines that aren't actually part of the conflict, which would wrongly
    trip the non-empty guard on a genuine addition conflict.
    """
    base = _effective_base(unit)
    # RR38-62's axis at the raw seat too (the finding's FIRST-named
    # location; the refined seat above was fixed alone): splitlines()
    # tore a side at U+2028/\x0c and the "\n".join below rewrote the
    # separator into a literal newline inside string content.
    # file_lines matches splitlines on ordinary text (CRLF, the
    # trailing terminator) and keeps those characters in their line.
    from capybase.union_text import file_lines
    ours_raw = file_lines(unit.current.text or "")
    theirs_raw = file_lines(unit.replayed.text or "")
    if not ours_raw and not theirs_raw:
        return CombinationResolution(
            text=None, fitness=0.0, skip_reason="both sides empty",
        )
    # The trivial degenerate cases: if one side is empty, the only interleaving
    # is the other side verbatim — that's a one-sided resolution the structural
    # resolver already handles (and the LLM would too). SBCR adds no value, so
    # decline rather than echo a side back. (Checked BEFORE the refined path:
    # a one-empty side merges cleanly through diff3, which would otherwise
    # bypass this guard.)
    if not ours_raw or not theirs_raw:
        return CombinationResolution(
            text=None, fitness=0.0, skip_reason="one side empty",
        )

    # Refined-block search (S27, the 0017 specimen): when the marker sides
    # over-include shared context, interleaving the RAW sides duplicates it
    # in EVERY candidate — an interleave must include all lines of both
    # sides — so the space cannot represent the oracle's weave (common
    # context once + both sides' true additions). The duplicated-context
    # candidates fail the file gate (duplicate definitions) and the
    # true-side portfolio rescues with a one-sided swap. Instead: search
    # the diff3 conflict blocks (the TRUE conflict regions) and fill the
    # winning interleavings into the clean-merge skeleton. Falls back to
    # the raw path on any block that isn't a clean add/add shape, a
    # below-floor block, or a git failure — the raw behavior is unchanged
    # for everything the refined path can't handle.
    if use_refined:
        refined = _refined_block_search(
            unit, floor=floor, max_iterations=max_iterations,
            stagnation_limit=stagnation_limit, max_time=max_time,
            seed=seed)
        if refined is not None:
            return CombinationResolution(
                text=refined[0], fitness=refined[1],
                skip_reason=None,
                mode="refined-blocks")

    if base.strip():
        # Non-empty base ⇒ a modification conflict, not an addition. The
        # combination search space is unsafe here (see module docstring), so we
        # refuse to propose. The structural resolver already declined (it runs
        # first); the LLM will handle this.
        return CombinationResolution(
            text=None, fitness=0.0,
            skip_reason="modification conflict (non-empty base)",
        )
    # TRIAL-R44 IC17: the same scope fact the base guard encodes, read
    # from the SIDES when the base has been degraded to empty (the split
    # sub-unit class). Fitness 0.0 keeps the ordered-splice ambiguity
    # band cold — its verbatim chunk materialization could re-duplicate
    # the same pair SBCR just refused.
    if _replace_shaped(unit.current.text or "", unit.replayed.text or ""):
        return CombinationResolution(
            text=None, fitness=0.0,
            skip_reason="replace-shaped sides (near-duplicate versions)",
        )
    best, best_fit = _search_blocks(
        ours_raw, theirs_raw, floor=floor,
        max_iterations=max_iterations,
        stagnation_limit=stagnation_limit, max_time=max_time,
        rng=random.Random(seed))

    if best is None:
        if best_fit <= 0.0:
            return CombinationResolution(
                text=None, fitness=0.0, skip_reason="empty search space",
            )
        return CombinationResolution(
            text=None, fitness=best_fit,
            skip_reason=f"fitness {best_fit:.3f} < floor {floor:.2f}",
        )
    return CombinationResolution(text="\n".join(best), fitness=best_fit)
