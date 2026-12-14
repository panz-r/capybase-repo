"""SBCR: Search-Based Combination Resolution.

A deterministic, language-agnostic resolver that proposes a
*combination* resolution of a conflict: a merge made entirely of lines taken
from the two sides, each side's lines kept in their original relative order
(an order-preserving union). The found ~98.6% of real-world
combination resolutions contain no newly-invented lines, so this space
covers the overwhelming majority of "both sides added / both sides restructured"
conflicts that have no single correct side.

RR55-14 — THE FITNESS IS CONSTANT OVER THE INTERLEAVING SPACE, SO THERE IS
NO SEARCH. Each side's joined text is a SUBSEQUENCE of every
order-preserving interleaving of the two sides (interleaving only inserts
the other side's lines), so both LCS terms of the character-level Gestalt
metric are exactly the full side lengths and every candidate's joined
length is the same — ``fitness ≡ ½(2·|O|/(|C|+|O|) + 2·|T|/(|C|+|T|))``,
the same number for EVERY candidate (probed: exactly one distinct fitness
value over every enumerated interleaving space, matching the closed form
to 1e-12). The true-LCS ``char_ratio`` upgrade (correct by design) erased
the order-sensitivity the original greedy metric's undercounting supplied.
The former exhaustive branch was therefore a fixed ours-then-theirs
concatenator (all ties, first wins), and the hill climb burned its whole
budget to return its first random draw. THE RESOLUTION: embrace
determinism — the proposal is OURS' lines then THEIRS' (an
order-preserving union through the same validation pipeline), the fitness
is computed once for the floor gate, and the former search-shaping
parameters (``max_iterations`` / ``stagnation_limit`` / ``max_time`` /
``seed``) are accepted-and-inert, kept for signature stability with the
orchestrator's call sites.

Fitness (the evaluation function) is the **mean character-level similarity
(Gestalt) of the candidate to both parents** (arXiv:2605.16646 §4.1: median
Spearman ≈0.79 to developer-chosen resolutions over metrics that DO vary).
Similarity uses :func:`capybase.diff.char_ratio` (C-accelerated LCS) — no
training, no model, no external dependencies.

Safety contract: like the structural resolver, SBCR is a *candidate generator*.
Its output is STILL run through the full validation pipeline
(markers/splice/AST/syntax) by the orchestrator before being accepted. So SBCR
can only help — when its combination guess is wrong, validation rejects it and
the conflict falls through to the LLM. It is wired in AFTER the structural
pre-resolver and BEFORE the model, so the cheap provably-safe rules always run
first; SBCR only fires on conflicts the structural resolver declined.

Scope guard: SBCR fires ONLY when the diff3-refined base is empty — i.e. a true
*addition* conflict where both sides added content with no shared base line.
The space is combination resolutions, which presuppose additions;
applying it to *modifications* of a shared line (e.g. both sides changed
``x = 1`` differently) would let the proposal carry the two contradictory
lines' concatenation — a semantically-wrong last-wins merge
that can even be syntactically valid (the second assignment shadows the first).
Restricting to empty-base conflicts keeps SBCR safe-by-scope in addition to
safe-by-validation: it never even proposes on a modification conflict.

All functions here are pure (no I/O, no model, no git) and exhaustively
unit-testable.
"""

from __future__ import annotations

from dataclasses import dataclass

from capybase.diff import char_ratio

from capybase.conflict_model import ConflictUnit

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
    rng: "object | None" = None,
) -> tuple[list[str] | None, float]:
    """The DETERMINISTIC union proposal of two side line lists (shared
    by raw + refined) — ours' lines then theirs', gated on the floor.

    RR55-14: the interleaving search is DELETED — the fitness is
    CONSTANT over the order-preserving interleaving space (see the
    module docstring's law), so no search could ever select: the
    exhaustive branch was a fixed ours-then-theirs concatenator (all
    candidates tie; first wins) and the hill climb burned its whole
    budget to return its first random draw. The proposal is the
    concatenation those ties always produced — every line of both
    sides, each side's internal order preserved, the two sides
    contiguous (RR15-47's block-atomicity law subsumed: nothing is
    ever interleaved BETWEEN a control header and its body). The
    floor gate stands: the constant computed once, constant-vs-floor.
    The search-shaping parameters (max_iterations / stagnation_limit
    / max_time / rng) are accepted and INERT — signature stability
    with the orchestrator's call sites; exactly ONE fitness
    evaluation runs per call."""
    best = list(ours) + list(theirs)
    if not best:
        return None, 0.0
    best_fit = fitness(best, ours, theirs)
    if best_fit < floor:
        return None, best_fit
    return best, best_fit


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


def _skeleton_frames(skeleton: str, labels: tuple[str, str, str]) -> list[list[str]]:
    """For each conflict region of a merge skeleton, the lines that follow
    it — up to the next region, or the end. Only git's OWN labeled lines
    open and close a region here, for the reason ``_fill_skeleton`` gives:
    the run's labels are nonces, so a marker-shaped content line is
    content."""
    own_open = f"<<<<<<< {labels[0]}"
    own_close = f">>>>>>> {labels[2]}"
    lines = skeleton.split("\n")
    if lines and lines[-1] == "":
        lines.pop()  # the file terminator's phantom cell
    frames: list[list[str]] = []
    i = 0
    while i < len(lines):
        if lines[i].rstrip("\r") == own_open:
            j = i + 1
            while j < len(lines) and lines[j].rstrip("\r") != own_close:
                j += 1
            k = j + 1
            while k < len(lines) and lines[k].rstrip("\r") != own_open:
                k += 1
            frames.append([ln.rstrip("\r") for ln in lines[j + 1:k]])
            i = k
        else:
            i += 1
    return frames


@dataclass(frozen=True)
class CombinationResolution:
    """Result of a combination-search attempt.

    ``text`` is the resolved block-interior (same shape as an LLM candidate's
    ``resolved_text`` — splices identically). ``None`` means the resolver
    declined to propose (out of scope or below the fitness floor). ``fitness``
    is the proposal's mean similarity to the two parents, recorded for
    journaling/tuning. ``skip_reason`` is a short human phrase naming WHY the
    resolver declined (non-empty base, one side empty, replace-shaped sides,
    below floor, …) so the orchestrator can journal a meaningful decline
    rather than a silent fall-through.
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
    recorded one, else the whole stage-1 blob.

    The raw ``unit.base.text`` is NOT a hunk: extraction binds it to the
    WHOLE stage-1 blob (the entire merge-base file; the hunk's own
    ``|||||||``..``=======`` section rides separately in
    ``marker_base_text``). A whole-file base read against block sides
    makes an empty/non-empty scope check answer "is the base FILE
    non-empty" instead of "is this dispute's ancestor region non-empty"
    — for every conflict the same yes. So the refined base (the
    extractor's ``_refine_with_diff3`` minimization via ``git
    merge-file``) is load-bearing here, not merely more accurate: it is
    the only grain on which the scope check means what its caller asks.
    Missing keys are treated as "no refinement" (fall back to the whole
    blob) — refinement is advisory.
    """
    # RR15-47: assignment-bypassed None (pydantic normalizes only at
    # construction) — the advisory refinement falls back to the raw base.
    # RR55-17: the refined base must be a STRING — ConflictUnit's
    # structural_metadata is dict[str, Any], so a non-string value
    # (probed with {"base": 12345}) flowed into base.strip() and
    # crashed with AttributeError; a drifted value is advisory-ignored
    # like every other malformed refinement, never fatal.
    refined = (unit.structural_metadata or {}).get("diff3_refined")
    if isinstance(refined, dict) and isinstance(refined.get("base"), str):
        return refined["base"]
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

    Pure function of the unit's side texts at the accessor's grain (the
    diff3-refined triple when present, else the raw sides) — the same texts
    ``conflict_features`` derives its balance from, so the accept gate and
    the unit's feature vector answer "how imbalanced" with one number; no
    I/O. Returns 0.0
    if either side is empty (those are degenerate — SBCR declines anyway).
    """
    from capybase.conflict_extractor import _unit_side_texts
    cur_t, _base_t, rep_t = _unit_side_texts(unit)
    cur = _nonblank_lines(cur_t)
    rep = _nonblank_lines(rep_t)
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
# Public entry point
# ---------------------------------------------------------------------------


def _refined_block_search(
    unit: ConflictUnit, *, floor: float, max_iterations: int,
    stagnation_limit: int, max_time: float, seed: int | None,
) -> tuple[str, float] | None:
    """Resolve the diff3 conflict blocks; reconstruct via the merge
    skeleton.

    Returns ``(full_region_text, worst_block_fitness)`` or None to fall
    back to the raw path. Every block must be a clean add/add
    shape (both sides non-empty — the refined analog of the empty-base
    scope guard) and clear the fitness floor; one bad block declines the
    whole refined attempt, keeping the two modes from mixing. The
    search-shaping parameters are RR55-14-inert (threaded for signature
    stability; ``_search_blocks`` documents the law).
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
    if not blocks:
        # The sides merge cleanly at git's own alignment — the union IS
        # the clean merge (the markers over-included a pseudo-conflict).
        return skeleton, 1.0
    frames = _skeleton_frames(skeleton, labels)
    fills: list[str] = []
    worst = 1.0
    for k, b in enumerate(blocks):
        if b.base.strip():
            # Modification conflict (shared base lines the sides changed) —
            # the same scope guard as the raw path, applied per block: the
            # combination space is unsafe here (a contradictory last-wins
            # concatenation), so decline and let the raw path's gate /
            # the LLM handle it.
            return None
        # TRIAL-R44 IC17: the replace-shape guard, per block. With the
        # degraded empty base the block IS the whole sides (no skeleton
        # context to separate versions), so this is the exact seat where
        # the old-version/new-version pair reads add/add.
        if _replace_shaped(b.ours, b.theirs):
            return None
        # Two halves that the lines after the block complete: each side
        # leaves the same thing open and the skeleton's next lines close
        # it. The block's union would nest the second half inside the
        # first one's open construct. The unit-level guard in
        # resolve_by_combination_search reads the marker sides; a marker
        # block that over-includes shared context keeps this shape inside
        # itself, where only the blocks see it. Decline the refined
        # attempt; the raw path keeps its own behavior for the unit.
        from capybase.framed_union import frame_completes_both
        if frame_completes_both(
                b.ours, b.theirs, frames[k] if k < len(frames) else [],
                path=getattr(unit, "path", "") or "",
                language=getattr(unit, "language", None)) is not None:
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
            stagnation_limit=stagnation_limit, max_time=max_time)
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
    """Attempt a combination resolution of ``unit`` (RR55-14: the
    DETERMINISTIC union — no search).

    Proposes the order-preserving union of the conflict's ours/theirs
    side lines — ours' lines then theirs', each side's internal order
    and contiguity preserved — gated on the fitness floor. The former
    interleaving search is deleted: the fitness is CONSTANT over the
    space (the module docstring's law), so the search never selected
    anything (the exhaustive branch's all-ties first-win WAS this
    concatenation; the hill returned its first random draw). On a
    below-floor or out-of-scope shape the result is unresolved (defer
    to the LLM).

    Parameters
    ----------
    floor : float
        Minimum fitness to accept the proposal — the constant
        computed once over the union. A balanced both-sides combination
        sits ≈0.65; below ~0.6 the shape is essentially one-sided
        (one side dwarfs the other), which is not a genuine
        combination and is better left to the LLM.
    max_iterations : int
        RR55-14-inert (accepted for signature stability with the
        orchestrator's call sites; the former hill-climb budget).
    stagnation_limit : int
        RR55-14-inert (the former hill-climb early-exit).
    max_time : float
        RR55-14-inert (the former hill-climb wall-clock budget).
    seed : int | None
        RR55-14-inert (the former hill-climb RNG seed — the outcome is
        deterministic regardless).

    The resolver reads ``unit.current.text`` / ``unit.replayed.text`` — the
    RAW marker sides, not a refined pair: extraction records the
    diff3-refined triple in the unit's metadata and leaves the marker sides
    alone, and only the base's scope gate below consults that record. Base
    gates the *scope*: SBCR fires only when base is empty (a
    true addition conflict). On a non-empty base the sides modify shared content,
    where the combination space includes semantically-wrong concatenations (two
    contradictory lines, last-wins) — so we decline and defer to the LLM. This
    makes SBCR safe-by-scope, not just safe-by-validation.

    The base used for the scope check is the **diff3-refined** base when the
    extractor recorded one (``structural_metadata["diff3_refined"]["base"]``),
    else the raw ``unit.base.text``. The raw base is NOT a hunk — extraction
    binds it to the WHOLE stage-1 blob — so under the unrefined fallback the
    non-empty scope check answers "is the base FILE non-empty" instead of "is
    this dispute's ancestor region non-empty", the same yes for every
    conflict, and a genuine addition conflict declines here as a modify. The
    refined base is the grain on which the check means what its caller asks;
    refinement is advisory (missing keys fall back to the whole blob).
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

    # Two halves that the lines after the conflict complete: each side
    # leaves the same thing open and the frame's leading lines close it.
    # The union — in either mode below — puts the second half inside the
    # first one's open construct: one closer for two open constructs. The
    # framed union derives that shape and runs before this seat; it owns
    # the shape whether or not it is enabled, so the search declines it
    # here unconditionally. Fitness 0.0 keeps the ordered-splice band
    # cold, as the replace-shape guard below does.
    from capybase.framed_union import framed_shape
    if framed_shape(unit)[0] is not None:
        return CombinationResolution(
            text=None, fitness=0.0,
            skip_reason=("frame-completed sides (each side is completed by "
                         "the lines after the conflict)"),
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
        stagnation_limit=stagnation_limit, max_time=max_time)

    if best is None:
        # RR55-17: the old "empty search space" phrase was unreachable
        # (both sides non-empty is guarded above) and once mislabeled a
        # max_iterations=0 drive — every decline below the floor says so
        return CombinationResolution(
            text=None, fitness=best_fit,
            skip_reason=f"fitness {best_fit:.3f} < floor {floor:.2f}",
        )
    return CombinationResolution(text="\n".join(best), fitness=best_fit)
