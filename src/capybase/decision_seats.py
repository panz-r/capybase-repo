"""S30-DECISION-SEATS: the two orchestrator decision seats built from
the polars-0015 difficulty analysis.

Both seats obey the M15 law (decisions inform, never authorize) and
the empty_side-fork precedent's wiring discipline: ONE choice
question per seat through ``ask_question`` (the budgeted, cached,
breaker-guarded chokepoint) with the per-unit budget key; options of
ONE kind with self-describing keys and semantic criteria descriptions;
NONE is an answer, distinct from INSUFFICIENT_EVIDENCE; every outcome
journaled; every fail-open shape (flag off, endpoint absent, error,
abstention, malformed echo) leaves the pre-seat behavior
byte-identical. Confidence may only ever ABSTAIN (the probability
margin guard), never authorize.

This module is the PURE layer: question builders, evidence digests,
and the routing predicates. The orchestrator owns the seats' firing
conditions and journals.
"""

from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass, field
from typing import Any

from capybase.decisions import (
    QUESTION_VERSION,
    VERDICT_INSUFFICIENT_EVIDENCE,
    DecisionQuestion,
)

#: The three preservation heuristics Seat B may soften (and nothing
#: else — hard gates are untouchable by construction: the seat only
#: ever fires on candidates whose hard validation PASSED).
PRESERVATION_HEURISTICS = frozenset({
    "both_sides_represented",
    "preservation_heuristic",
    "intent_coverage",
})

#: Seat B's shape answers that soften the preservation heuristics for
#: the unit: in a mutual rewrite, keeping one side's version is the
#: expected outcome, not data loss; with one side unchanged, taking
#: the changed side loses nothing. Every other shape (and every
#: fail-open shape) keeps the heuristics' full authority.
SHAPE_SOFTENS_PRESERVATION = frozenset({
    "MUTUAL_REWRITE", "ONE_SIDE_UNCHANGED",
})

#: Seat B's fixed shape vocabulary (single kind: structural
#: classifications of the block's three versions).
SHAPE_OPTIONS = (
    "MUTUAL_REWRITE",
    "DISJOINT_ADDITIONS",
    "REMOVAL_VS_MODIFICATION",
    "ONE_SIDE_UNCHANGED",
)

_SHAPE_DESCRIPTIONS = {
    "MUTUAL_REWRITE": (
        "each side replaced the same original code with its own "
        "different version — competing rewrites of one region, where "
        "keeping one version means not keeping the other"),
    "DISJOINT_ADDITIONS": (
        "each side added different content while the shared original "
        "material survives in both versions — independent additions "
        "that could all be kept"),
    "REMOVAL_VS_MODIFICATION": (
        "one side removed the region's content while the other side "
        "changed it — a deletion racing a modification"),
    "ONE_SIDE_UNCHANGED": (
        "one version is effectively identical to the shared original "
        "— only one side actually changed the region"),
}

#: Evidence bounds (chars; the decisions module's local guard bounds
#: the whole packet — these keep each ITEM inside it).
SIDE_DIGEST_CHARS = 1200
CANDIDATE_DIGEST_CHARS = 800
CANDIDATE_CAP = 4

#: Seat A's probability margin: when probabilities measure the choice,
#: the CHOSEN option must hold the top probability and beat the second
#: by this much, else abstain (the confidence-is-never-authority law's
#: abstention-only use).
PROBABILITY_MARGIN = 0.10

#: Seat B's deterministic pre-classifier band (the B-mode precedent:
#: decision-guided when the endpoint is configured, deterministic for
#: the stark cases either way — the live read's fail-open gap: with no
#: endpoint, the polars-class misroute returned). CONSERVATIVE by
#: design: only a substantial base with BOTH sides dropping most of
#: it classifies without the wire (the polars-0015 block: 16-line
#: base, retentions 0.125/0.062); small blocks and kept-base shapes
#: stay in the wire band — the server owns the nuance.
SHAPE_MIN_BASE_LINES = 10
SHAPE_RETENTION_MAX = 0.34


def localized_shape_texts(unit) -> "tuple[str, str, str] | None":
    """RR-N-62 (review-refined): the LOCALIZED, COORDINATE-COHERENT
    (base, current, replayed) triple a seat measures and presents —
    never the whole Stage-1 file blob the extractor shares across
    every marker unit.

    When diff3 refinement narrowed the block, ``refined_sides`` is
    the coherent triple: the refined base AND the refined sides (the
    raw marker sides still carry the base-identical common lines
    refinement stripped, so measuring RAW sides against the REFINED
    base inflates both retentions and under-fires the band — the
    polars-class misroute would return endpoint-down). A whole_file
    unit's base IS its content (with the unit's own sides).
    Everything else — unrefined marker units, RR-F-18 split
    sub-units, blank refined bases — carries no coherent base
    evidence: None, the measured band declines, and the wire
    question presents the raw sides with an honest unavailable-base
    marker.
    """
    refined = getattr(unit, "refined_sides", None)
    if refined:
        base = refined[1]
        # RR3-11: an EMPTY refined side is a VALID outcome (that side
        # deleted the hunk) — truthiness rejected it, dropping
        # legitimate localized deletions to whole-file sides (the
        # token bloat + mislocalization the seat exists to prevent).
        # Only the BASE carries a decline law (a blank base has no
        # retention evidence — the rule above); the sides are always
        # strings per the property's contract (policy_v0 already
        # accepts empties).
        if base and base.strip():
            return (base, refined[0], refined[2])
    if getattr(unit, "unit_kind", "") == "whole_file":
        text = (getattr(unit.base, "text", "") or "")
        if text:
            return (text, (getattr(unit.current, "text", "") or ""),
                    (getattr(unit.replayed, "text", "") or ""))
    return None


def _substantive_lines(text: str) -> list[str]:
    return [l.strip() for l in (text or "").splitlines() if l.strip()]


def _retention(base: str, side: str) -> float | None:
    b = set(_substantive_lines(base))
    if not b:
        return None
    return len(b & set(_substantive_lines(side))) / len(b)


def measure_conflict_shape(
        base_text: str, current_text: str,
        replayed_text: str) -> tuple[str | None, dict]:
    """The deterministic shape pre-classifier. Returns (shape,
    measurements): "MUTUAL_REWRITE" only in the stark band (a
    substantial base with BOTH sides NON-EMPTY and retention at or
    under SHAPE_RETENTION_MAX — RR30-10: an empty side is a DELETION,
    honestly REMOVAL_VS_MODIFICATION, and routes to the wire), else
    None — the wire question owns everything ambiguous. Deliberately
    guesses only the ONE shape whose softening the measurements can
    carry: a wrong deterministic MUTUAL_REWRITE is the one harmful
    error, so the band is narrow; the other shapes soften nothing and
    stay wire-only."""
    base_n = len(_substantive_lines(base_text))
    ret_cur = _retention(base_text, current_text)
    ret_rep = _retention(base_text, replayed_text)
    m = {"base_lines": base_n, "retention_current": ret_cur,
         "retention_replayed": ret_rep}
    # RR30-10: an EMPTY side (no substantive lines) is a DELETION —
    # its 0.0 retention is numerically indistinguishable from a full
    # rewrite's, but the honest label is REMOVAL_VS_MODIFICATION,
    # which softens nothing. Deletion shapes route to the wire. A
    # NON-EMPTY side with 0.0 retention genuinely discarded the base
    # (the textbook mutual rewrite) and stays in-band — the report's
    # floored-bound alternative would have demoted exactly that shape
    # (both sides rewrite, keep nothing) and lost the seat's one
    # endpoint-down win.
    _cur_kept = bool(_substantive_lines(current_text))
    _rep_kept = bool(_substantive_lines(replayed_text))
    mutual = (
        base_n >= SHAPE_MIN_BASE_LINES
        and _cur_kept and _rep_kept
        and ret_cur is not None and ret_rep is not None
        and ret_cur <= SHAPE_RETENTION_MAX
        and ret_rep <= SHAPE_RETENTION_MAX)
    if mutual:
        return "MUTUAL_REWRITE", m
    return None, m


def _digest(text: str, limit: int) -> str:
    """A bounded verbatim digest: head + tail around an elision mark,
    with the total line count. Verbatim evidence (the retention law):
    never paraphrased, only elided in the middle."""
    if not text:
        return "(empty)"
    lines = text.splitlines()
    if len(text) <= limit:
        return text
    # RR20-52: the cut is LINE-aligned — raw character slicing
    # severed identifiers mid-token and fed the seats fractured
    # syntax (the model read incomplete declarations as corruption).
    # Whole lines accumulate within each half's budget.
    budget = max(1, limit // 2)
    head_lines: list = []
    head_chars = 0
    for line in lines:
        if head_lines and head_chars + len(line) + 1 > budget:
            break
        head_lines.append(line)
        head_chars += len(line) + 1
    tail_lines: list = []
    tail_chars = 0
    for line in reversed(lines[len(head_lines):]):
        if tail_lines and tail_chars + len(line) + 1 > budget:
            break
        tail_lines.append(line)
        tail_chars += len(line) + 1
    tail_lines.reverse()
    # RR30-26: each half's FIRST admitted line is unguarded (the loops
    # check the budget only once one line is in) — a single huge line
    # (minified JSON, a generated data row) blew the bound the digest
    # exists to enforce, and three such sides hit the packet guard's
    # packet_budget_exhausted and silently skipped the seat. The huge
    # line hard-truncates to its half's budget with an elision mark
    # (mid-token, deliberately: the token is a data blob, not code).
    if head_lines and len(head_lines[0]) > budget:
        head_lines = [head_lines[0][:max(1, budget - 1)] + "…"]
    if tail_lines and len(tail_lines[-1]) > budget:
        tail_lines = [tail_lines[-1][:max(1, budget - 1)] + "…"]
    head = "\n".join(head_lines)
    tail = "\n".join(tail_lines)
    return (f"{head}\n[… {len(lines)} lines total, middle elided …]\n"
            f"{tail}")


def _text_key(text: str) -> str:
    # RR38-39: surrogatepass — the house decodes git content with
    # surrogateescape, so lone surrogates are the NORMAL str form of
    # non-UTF-8 bytes; "replace" mapped every distinct surrogate to
    # the same U+FFFD and two materially different candidates
    # collapsed to one with no journal trace (the fingerprints
    # service's own convention).
    return hashlib.sha1((text or "").encode(
        "utf-8", "surrogatepass")).hexdigest()[:16]


def build_conflict_shape_question(
        *, path: str, base_text: str, current_text: str,
        replayed_text: str,
        measured: dict | None = None) -> DecisionQuestion:
    """Seat B's question: classify the structural relationship among
    the block's three versions. PURE judgment of the block — no
    candidate, no risk reasons, nothing that could bias toward or
    against whichever candidate triggered the seat. ``measured``: the
    deterministic pre-classifier's numbers (base_lines, both
    retentions) riding as neutral factual lines when the band declined
    — small blocks are exactly where an over-eager MUTUAL_REWRITE
    would be wrong, and the retention numbers are the discriminator
    (S30-SEATS ROUND 2; the journaled source/measured fields let the
    harvest audit whether the numbers changed any answers)."""
    context = [
        "Below are the three versions of one conflicted code region "
        "from a rebase: the shared original (the common ancestor), "
        "the current/upstream version, and the replayed/topic "
        "version (the commit being applied).",
        f"file: {path}",
        "sides: the replayed side is the commit being applied (the "
        "work the rebase is replaying); the current side is the "
        "upstream target it is being applied onto.",
        f"SHARED ORIGINAL ({len(base_text.splitlines())} lines):",
        _digest(base_text, SIDE_DIGEST_CHARS),
        f"CURRENT/UPSTREAM VERSION ({len(current_text.splitlines())} "
        f"lines):",
        _digest(current_text, SIDE_DIGEST_CHARS),
        f"REPLAYED/TOPIC VERSION ({len(replayed_text.splitlines())} "
        f"lines):",
        _digest(replayed_text, SIDE_DIGEST_CHARS),
    ]
    if measured:
        def _fmt(v):
            return f"{v:.2f}" if isinstance(v, float) else "(unmeasurable)"
        context.append(
            "measured base-line retention: current "
            f"{_fmt(measured.get('retention_current'))}, replayed "
            f"{_fmt(measured.get('retention_replayed'))}")
        context.append(
            "(retention = the fraction of the shared original's "
            "substantive lines a version still carries; low on both "
            "versions means both replaced the original's content)")
    return DecisionQuestion(
        text=(
            "Classify the structural relationship between the three "
            "versions of this conflicted region. Answer with the "
            "option key verbatim. Choose exactly one classification; "
            "choose the none option only if the region matches none "
            "of the offered shapes; choose the insufficient option "
            "only if the versions are too truncated to classify."),
        options=list(SHAPE_OPTIONS) + [VERDICT_INSUFFICIENT_EVIDENCE],
        criteria_descriptions=dict(_SHAPE_DESCRIPTIONS),
        context=context,
        allow_none=True,
        kind="choice",
        version=QUESTION_VERSION,
        key="conflict_shape_classification",
    )


@dataclass
class ValidatedCandidateRecord:
    """Seat A's registry entry: one candidate that passed HARD
    validation in the unit loop (soft warnings may ride it). The
    record carries its own passing validation so a boundary swap is
    honest — the chosen candidate's evidence ships with it."""

    cand: Any                     # CandidateResolution
    validation: Any               # VerificationResult (passed=True)
    warning_names: tuple[str, ...] = ()
    attempt: int = 0

    @property
    def text(self) -> str:
        return (getattr(self.cand, "resolved_text", "") or "")

    @property
    def provenance(self) -> str:
        return (getattr(self.cand, "provenance", "") or "unknown")

    @property
    def candidate_id(self) -> str:
        return (getattr(self.cand, "candidate_id", "") or "")


def offerable_candidates(
        records: list[ValidatedCandidateRecord],
        survivor: Any) -> list[ValidatedCandidateRecord]:
    """The offered set: deduped by content (first-production order),
    capped at CANDIDATE_CAP, the boundary survivor ALWAYS included
    (it takes the last slot if the cap would cut it)."""
    seen: set[str] = set()
    ordered: list[ValidatedCandidateRecord] = []
    for rec in records:
        k = _text_key(rec.text)
        if k in seen or not rec.text.strip():
            continue
        seen.add(k)
        ordered.append(rec)
    capped = ordered[:CANDIDATE_CAP]
    if len(ordered) > CANDIDATE_CAP:
        skey = _text_key(getattr(survivor, "resolved_text", "") or "")
        if skey not in {_text_key(r.text) for r in capped}:
            # the cap would cut the survivor — it takes the last slot
            for rec in ordered[CANDIDATE_CAP:]:
                if _text_key(rec.text) == skey:
                    capped = capped[:-1] + [rec]
                    break
    return capped


def boundary_margin_ok(
        probabilities: dict[str, float] | None,
        chosen_key: str | None = None) -> bool:
    """Seat A's abstention guard: with probabilities present, the top
    choice must beat the second by PROBABILITY_MARGIN — and when the
    probabilities MEASURE the choice (``chosen_key`` carries an entry),
    the choice must be that top (RR-N-63: the old guard certified a
    trailing choice with the LEADER's margin). No probabilities = no
    guard (the choice stands on its own); a chosen key with no entry is
    the same unmeasured state — confidence can only abstain, and
    unmeasured confidence cannot."""
    if not probabilities:
        return True
    # RR23-27's twin at the guard (fail closed, defense-in-depth —
    # the parser now refuses non-finite wire values, but the guard
    # takes dicts from any constructor): every NaN comparison is
    # False, so a non-finite probability made BOTH abstention checks
    # silently pass and the guard CERTIFIED the distribution
    # (probe pre-fix: {'A': 0.9, 'B': nan} returned True — the
    # exact bypass the margin exists to prevent). A corrupt
    # measurement is not the UNMEASURED state (None/absent): it
    # abstains — confidence may only ever abstain, never authorize.
    if not all(math.isfinite(v) for v in probabilities.values()):
        return False
    vals = sorted(probabilities.values(), reverse=True)
    if len(vals) < 2:
        return True
    if (vals[0] - vals[1]) < PROBABILITY_MARGIN:
        return False
    if (chosen_key is not None and chosen_key in probabilities
            and probabilities[chosen_key] < vals[0]):
        return False
    return True


def build_boundary_select_question(
        *, path: str, base_text: str, current_text: str,
        replayed_text: str,
        offered: list[ValidatedCandidateRecord],
        cached_shape: str | None = None,
) -> tuple[DecisionQuestion, dict[str, ValidatedCandidateRecord]]:
    """Seat A's question: which validated candidate is the strongest
    resolution, judged purely as code. Returns the question plus the
    key→record map (the caller routes the echoed key through it).
    Identity descriptions only — never what selecting an option
    does. ``cached_shape``: the shape Seat B classified this unit's
    block as (when it asked), riding as one advisory state line — the
    ranking deserves the same block context the shape seat had."""
    key_map: dict[str, ValidatedCandidateRecord] = {}
    context = [
        "A merge conflict region was resolved several different ways "
        "by a code model; every candidate below independently passed "
        "all machine checks (compiles, marker-free, structurally "
        "coherent) — they differ only in resolution strategy and "
        "quality.",
        f"file: {path}",
        "sides: the replayed side is the commit being applied; the "
        "current side is the upstream target it is being applied "
        "onto.",
    ]
    if cached_shape:
        context.append(
            f"an independent structural classification of the "
            f"conflicted region: {cached_shape}")
    context += [
        f"SHARED ORIGINAL ({len(base_text.splitlines())} lines):",
        _digest(base_text, SIDE_DIGEST_CHARS),
        f"CURRENT/UPSTREAM VERSION ({len(current_text.splitlines())} "
        f"lines):",
        _digest(current_text, SIDE_DIGEST_CHARS),
        f"REPLAYED/TOPIC VERSION ({len(replayed_text.splitlines())} "
        f"lines):",
        _digest(replayed_text, SIDE_DIGEST_CHARS),
    ]
    descriptions: dict[str, str] = {}
    for i, rec in enumerate(offered):
        key = f"CANDIDATE_{chr(ord('A') + i)}"
        key_map[key] = rec
        flags = (f"; advisory notes: {', '.join(rec.warning_names)}"
                 if rec.warning_names else "; no advisory notes")
        context.append(
            f"{key} (produced on attempt {rec.attempt + 1} via "
            f"{rec.provenance}; {len(rec.text.splitlines())} lines"
            f"{flags}):")
        context.append(_digest(rec.text, CANDIDATE_DIGEST_CHARS))
        descriptions[key] = (
            f"the resolution produced on attempt {rec.attempt + 1} "
            f"({len(rec.text.splitlines())} lines, via "
            f"{rec.provenance}{flags[2:]})")
    return DecisionQuestion(
        text=(
            "Judged purely as code — correctness, coherence, and how "
            "a competent developer would resolve this conflict — "
            "which candidate is the strongest resolution? Answer "
            "with the option key verbatim. Choose the none option "
            "only if no offered candidate is a sound resolution of "
            "the conflict; choose the insufficient option only if "
            "the provided evidence cannot rank them."),
        options=list(key_map) + [VERDICT_INSUFFICIENT_EVIDENCE],
        criteria_descriptions=descriptions,
        context=context,
        allow_none=True,
        kind="choice",
        version=QUESTION_VERSION,
        key="cap_boundary_best_candidate",
    ), key_map
