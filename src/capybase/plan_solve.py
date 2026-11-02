"""M8 / RP4 (S29-313b, M8-D): the WHOLE-COMMIT CONSTRAINT SOLVER —
small deterministic backtracking with pruning over per-obligation
CANDIDATE LISTS. NO SAT/SMT (the registered adjustment — unless a
candidate space ever demands it, none has); the pruning is the
seven hard constraints checked incrementally, so a partial
assignment that already violates one is cut before enumeration
continues.

THE SEVEN HARD CONSTRAINTS (each concrete, each checkable, each
pinned):
1. obligation_coverage — every obligation assigned exactly one
   candidate (the solver's structure; verified over solutions).
2. operation_non_overlap — no two chosen operations overlap spans
   in one file (the P57 doctrine).
3. symbol_evolution_consistency — every chosen transform on an old
   symbol maps it to the SAME new symbol across the plan (O1
   choosing compute->fast while O2 chooses compute->v2 is
   inconsistent).
4. transformation_compatibility — THE JOINTLY-DECIDED EVOLUTION:
   if any chosen op transforms symbol X, every chosen op whose
   content still USES X must also transform it (a plan must not
   re-introduce the stale call it exists to avoid — the ambiguity
   that disappears jointly).
5. decl_def_compatibility — no two chosen ops DEFINE the same
   symbol differently (definition lines detected by the light
   def/fn/function heuristic over the content).
6. mapping_consistency — obligations sharing a SOURCE span (the
   same original primitive) choose consistently: both edit-
   producing or both no-edit, never one transported while its twin
   is silently satisfied.
7. target_preservation — every op's span lies within its
   obligation's declared target span (the plan never writes
   outside the mapped region).

UNIQUE => the plan. MULTIPLE global solutions => preserved and
deferred (the P63 portfolio doctrine at commit scale: choosing
precedes inventing, and the choice belongs to the model rung or
the resolver). ZERO => infeasible, honestly reported with the
pruned-why.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from capybase.brace_utils import _mask_strings_and_comments
from capybase.replay_plan import (
    ReplayObligationState,
    ReplayOperation,
)

# RR18-27: visibility/concurrency modifiers (pub, pub(crate),
# export, export default, async) may precede the keyword in any
# combination, and Go func / Rust enum / trait are definitions too.
_DEFINE_RE = re.compile(
    r"^\s*(?:pub(?:\s*\([^)]+\))?\s+|export(?:\s+default)?\s+|async\s+)*"
    r"(?:def|fn|func|function|class|struct|enum|trait)\s+([A-Za-z_]\w*)"
    # RR21-47 leg 1: C/C++ function definitions lead with TYPE and
    # storage tokens, no definition keyword — 'int compute_crc(...) {'
    # never matched, PlanCandidate.defines was EMPTY for C/C++, and
    # duplicate-definition / decl-def constraints never fired there.
    r"|^\s*(?:(?:static|inline|extern|virtual|const|constexpr|unsigned|"
    r"signed|void|int|char|long|short|float|double|bool|size_t|"
    r"uint8_t|uint16_t|uint32_t|uint64_t|int8_t|int16_t|int32_t|"
    r"int64_t)\s+)+"
    r"[*&]*\s*([A-Za-z_]\w*)\s*\(")


@dataclass(frozen=True)
class PlanCandidate:
    """One unit's choice: the terminal state, its operation (None
    for no-edit states), and the metadata the constraints read
    (``transforms`` the (old, new) pairs it applies; ``uses`` the
    symbols its content still uses; ``defines`` the symbols its
    content defines)."""

    state: ReplayObligationState
    operation: ReplayOperation | None = None
    transforms: tuple[tuple[str, str], ...] = ()
    uses: tuple[str, ...] = ()
    defines: tuple[str, ...] = ()
    evidence: tuple[str, ...] = ()

    @classmethod
    def from_operation(cls, op: ReplayOperation,
                       symbol_universe=()) -> "PlanCandidate":
        """Derive the metadata from the operation: the via's
        transform pair (transform:x->y / registry:p->q) plus a
        word-scan of the content against the caller's symbol
        universe for ``uses`` and the definition heuristic for
        ``defines``."""
        transforms: list[tuple[str, str]] = []
        m = re.match(r"^(?:transform|registry):(.+?)->(.+)$",
                     op.via)
        if m:
            transforms.append((m.group(1), m.group(2)))
        content = "\n".join(op.content)
        uses = tuple(sorted(
            s for s in symbol_universe
            if re.search(rf"\b{re.escape(s)}\b", content)))
        defines = tuple(sorted({
            (m.group(1) or m.group(2)) for line in op.content
            if (m := _DEFINE_RE.match(line))}))
        return cls(state=ReplayObligationState.TRANSFORMED
                   if transforms
                   else ReplayObligationState.DIRECT_TRANSPORT,
                   operation=op, transforms=tuple(transforms),
                   uses=uses, defines=defines,
                   evidence=tuple(op.evidence))

    @property
    def produces_edit(self) -> bool:
        return self.operation is not None


@dataclass
class SolveReport:
    """unique => the assignment ({oid: PlanCandidate}); multiple =>
    all preserved for the deferral; zero => infeasible with the
    last pruning reason for each unit (the honest why)."""

    solutions: list[dict] = field(default_factory=list)
    pruned: dict[str, list[str]] = field(default_factory=dict)

    @property
    def unique(self) -> bool:
        return len(self.solutions) == 1

    @property
    def verdict(self) -> str:
        return ("unique" if self.unique
                else "defer" if self.solutions else "infeasible")


def _span_overlaps(a, b) -> bool:
    # RR-N-21: delegates to the canonical rule — duplicate same-line
    # insertions ((k,k-1) empty spans) collide; adjacency unchanged.
    from capybase.replay_plan import _overlaps as _rp_overlaps
    return _rp_overlaps(a, b)


def _violates_pair(a_oid: str, a: PlanCandidate, a_span,
                   b_oid: str, b: PlanCandidate, b_span,
                   a_file: str | None = None,
                   b_file: str | None = None) -> str | None:
    """The pair constraints (2-6): the first violation names
    itself, None when the pair is consistent. Checked
    incrementally, so the backtracker prunes on it."""
    if a.operation is not None and b.operation is not None:
        if (a.operation.file == b.operation.file
                and _span_overlaps(a.operation.span,
                                   b.operation.span)):
            return f"operation_non_overlap: {a_oid}/{b_oid} " \
                   f"spans overlap in {a.operation.file}"
    a_map = {o: n for o, n in a.transforms}
    b_map = {o: n for o, n in b.transforms}
    for old in set(a_map) & set(b_map):
        if a_map[old] != b_map[old]:
            return f"symbol_evolution_consistency: {a_oid} maps " \
                   f"{old}->{a_map[old]} but {b_oid} maps " \
                   f"{old}->{b_map[old]}"
    # the jointly-decided evolution: if either side transforms X,
    # the other side's content must not still use X untransformed.
    # The WORD-SCAN of the operation content is the ground truth —
    # never the precomputed ``uses`` (which derives from the
    # caller's symbol universe and would SILENTLY switch this
    # constraint off when that universe is empty or narrow — the
    # review's catch, probed: a stale call coexisted "uniquely"
    # with its own evolution)
    for old in set(a_map) | set(b_map):
        for oid, c, amap in ((a_oid, a, a_map), (b_oid, b, b_map)):
            if old in amap:
                continue
            other = b if c is a else a
            other_map = b_map if c is a else a_map
            # RR21-47 leg 2: the stale-use scan reads MASKED content —
            # a comment MENTIONING the retired symbol ('// Replaced
            # legacy_api with modern_api') matched the raw scan and
            # pruned valid candidate pairs as "still uses old while
            # transforming it". A use is a CODE use; comment/string
            # mentions never re-introduce a stale call. The solver is
            # language-less, so BOTH comment families mask (two
            # passes: C-family // and /* */, then the # default —
            # string masking is idempotent across passes).
            if old in other_map and c.operation is not None:
                _code = _mask_strings_and_comments(
                    "\n".join(c.operation.content), "c")
                _code = _mask_strings_and_comments(_code, None)
                if re.search(rf"\b{re.escape(old)}\b", _code):
                    who = a_oid if c is a else b_oid
                    transformer = b_oid if c is a else a_oid
                    return f"transformation_compatibility: {who} " \
                           f"still uses {old} while {transformer} " \
                           f"transforms it — the plan would " \
                           f"re-introduce the stale call"
    # RR16-41: one definition per symbol PER FILE — defines carries
    # bare names (no path), so the unscoped intersection read 'def
    # validate():' in src/foo/config.py and the same name in
    # src/bar/config.py as ONE duplicate definition and pruned every
    # assignment, infeasible-ing clean multi-file commits (the
    # sibling constraint operation_non_overlap scopes by file
    # already). Cross-file name twins are legal Python/Rust.
    if (a.operation is not None and b.operation is not None
            and a.operation.file == b.operation.file):
        for sym in set(a.defines) & set(b.defines):
            # two chosen ops in ONE file both defining sym is a
            # duplicate definition (a conflict regardless of body —
            # the review's catch: the weaker defining-line
            # comparison let identical signatures with divergent
            # bodies through)
            return f"decl_def_compatibility: {a_oid} and {b_oid} " \
                   f"both define {sym} — duplicate definition"
    # RR24-70: line spans are FILE-LOCAL coordinates — twins are
    # born from ONE source primitive in ONE file, so a span
    # collision across DIFFERENT files is coincidence, not a
    # shared primitive (a multi-file commit rejected infeasible
    # because src/logger.py and src/auth.py both had lines
    # 15-30). Only the span leg scopes by file; the symbol
    # constraints above are file-agnostic by their own nature.
    a_file = a_file if a_file is not None else ""
    b_file = b_file if b_file is not None else ""
    if a_span == b_span and a_span != (0, 0):
        if not (a_file and b_file and a_file != b_file):
            if a.produces_edit != b.produces_edit:
                return f"mapping_consistency: {a_oid} and {b_oid} " \
                       f"share source span {a_span} but disagree " \
                       f"on producing an edit"
    return None


def solve_commit(units, *, source_spans=None, target_spans=None,
                 source_files=None) -> SolveReport:
    """``units``: [(obligation_id, [PlanCandidate...])] in
    deterministic order. ``source_spans``: {oid: (s1, s2)} the
    obligations' DECLARED source spans (constraint 6).
    ``target_spans``: {oid: (s1, s2)} the declared target regions
    (constraint 7 — the plan never writes outside the mapped
    region)."""
    source_spans = source_spans or {}
    # RR24-70: the obligations' source FILES — spans alone are
    # file-local coordinates; a cross-file span coincidence is not
    # a shared primitive. Optional: absent files keep the
    # historical span-only law.
    source_files = source_files or {}
    target_spans = target_spans or {}
    report = SolveReport()
    solutions: list[dict] = []

    def _check_target(oid: str, cand: PlanCandidate) -> str | None:
        if cand.operation is None:
            return None
        declared = target_spans.get(oid)
        if declared is None:
            return None
        lo, hi = declared
        clo, chi = cand.operation.span
        if not (lo <= clo and chi <= hi):
            return f"target_preservation: {oid} writes " \
                   f"{cand.operation.span} outside the declared " \
                   f"{declared}"
        return None

    def _backtrack(i: int, chosen: dict):
        if len(solutions) > 64:
            return    # bounded: the deferral path never needs the
            # tail of an exploding space — the first 64 solutions
            # already prove non-uniqueness
        if i == len(units):
            solutions.append(dict(chosen))
            return
        oid, cands = units[i]
        for cand in cands:
            reason = _check_target(oid, cand)
            if reason:
                report.pruned.setdefault(oid, []).append(reason)
                continue
            ok = True
            for other_oid, other in chosen.items():
                pair = _violates_pair(
                    oid, cand, source_spans.get(oid, (0, 0)),
                    other_oid, other,
                    source_spans.get(other_oid, (0, 0)),
                    a_file=source_files.get(oid),
                    b_file=source_files.get(other_oid))
                if pair:
                    report.pruned.setdefault(oid, []).append(pair)
                    ok = False
                    break
            if not ok:
                continue
            chosen[oid] = cand
            _backtrack(i + 1, chosen)
            del chosen[oid]

    _backtrack(0, {})
    report.solutions = solutions
    return report
