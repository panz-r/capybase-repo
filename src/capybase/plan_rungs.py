"""M8 / RP8 (S29-313b, M8-H): the P68 rung hierarchy RE-EXPRESSED AT
PLAN LEVEL — the model planning jobs BEFORE synthesis, ordered by
how much freedom they grant. The FIRST rung that can carry the
commit's work is the one asked; most commits should never reach the
last.

THE SIX RUNGS (the draft's, verbatim):
  1. DETERMINISTIC_UNIQUE — the solver returned a unique plan; no
     model job exists at all.
  2. CHOOSE_AMONG_GROUNDED — the solver preserved multiple global
     solutions; choosing precedes inventing, and the model CHOOSES
     one (never authors one).
  3. FILL_TEMPLATE_PARAMETERS — a grounded plan template carries
     parameter holes; the model fills ONLY the holes (the fill
     becomes the shape verbatim, so the grammar IS the guard).
  4. BOUNDED_PLAN_OPERATIONS — no global assignment, but every
     obligation is a plannable kind with a declared target region;
     the model proposes operations within those bounds.
  5. LOCALIZED_RESIDUAL — the undecidable work is localized to
     residual clusters (RP5's units); the model works one bounded
     cluster, not the commit.
  6. FREE_FORM — the budgeted last resort; nothing bounded
     remains, and even here the verifier judges the result.

THE ENFORCEMENT IS AT PARSE, NOT PROMPTING ALONE (P68's lesson,
carried over verbatim): :func:`parse_rung_response` declines any
out-of-vocabulary response — a well-formed FREEFORM blob offered to
rung 2 is an honest decline, and the caller escalates via
``floor`` (re-select at a strictly higher rung).

A MODEL-SELECTED PLAN STAYS MODEL_PROPOSAL: every accepted response
at rungs 2-6 carries ``origin='model'`` and the rung in its
evidence, and the plan built from it is judged INDEPENDENTLY by
RP2's verifier (mapping, spans, coverage, obligation preservation)
— acceptance by the rung never substitutes for the verifier.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import IntEnum

from capybase.replay_plan import SUPPORTED_OPERATIONS

#: P68's fill grammar (families.py's _FILL_VALUE_RE — ONE source;
#: RR18-06 closed the verbatim-copy drift the two sites could
#: diverge by, and the grammar itself now fullmatches with
#: , ; = excluded from the call interior)
from capybase.families import _FILL_VALUE_RE


class PlanRung(IntEnum):
    """The six rungs, freedom-ordered (a higher rung grants more)."""

    DETERMINISTIC_UNIQUE = 1
    CHOOSE_AMONG_GROUNDED = 2
    FILL_TEMPLATE_PARAMETERS = 3
    BOUNDED_PLAN_OPERATIONS = 4
    LOCALIZED_RESIDUAL = 5
    FREE_FORM = 6


@dataclass(frozen=True)
class TemplateHole:
    """Rung 3's ask: one fill-needing parameter of a grounded plan
    template (determinism must never invent a value)."""

    hole_id: str
    template_id: str


@dataclass(frozen=True)
class OperationBound:
    """Rung 4's ask: one obligation's bounds — the vocabulary and
    the declared target region the proposed operation must live
    within."""

    obligation_id: str
    path: str
    span: tuple[int, int]
    kinds: tuple[str, ...] = tuple(sorted(SUPPORTED_OPERATIONS))
    #: RR28-28: the target file's line count when the composer knows
    #: it. The ``(k, k)`` realization of an insertion slot is a
    #: single-line REPLACEMENT of line k — constructible only
    #: mid-file (``k <= n``); at an EOF slot (``k = n+1``) the
    #: simulate fit law can never build it, so the parse declines
    #: that realization there and the exact insertion form
    #: ``(lo, lo-1)`` stands. None (the default — the ladder's
    #: composer does not carry texts yet) keeps today's admission.
    line_count: int | None = None


@dataclass(frozen=True)
class ModelPlanJob:
    """The ask at one rung. ``solutions`` indexes the solver's
    preserved assignments (rung 2); ``clusters`` carries
    (key, obligation_ids) per residual cluster (rung 5)."""

    rung: PlanRung
    obligation_ids: tuple[str, ...] = ()
    solutions: tuple[int, ...] = ()
    holes: tuple[TemplateHole, ...] = ()
    bounds: tuple[OperationBound, ...] = ()
    clusters: tuple[tuple[str, tuple[str, ...]], ...] = ()
    evidence: tuple[str, ...] = ()


@dataclass(frozen=True)
class PlanRungDecision:
    """The descent's result: the rung, why it, and the job (None
    only at rung 1 — there is nothing to ask)."""

    rung: PlanRung
    reason: str
    job: ModelPlanJob | None = None


@dataclass(frozen=True)
class PlanProposal:
    """A parsed, in-vocabulary model response. Runs 2-6 are
    MODEL_PROPOSALs by construction (``origin='model'``); the plan
    built from one is judged by RP2's verifier, never trusted on
    the rung's say-so."""

    rung: PlanRung
    origin: str = "model"
    chosen: int | None = None                 # rung 2
    fills: dict[str, str] = field(default_factory=dict)   # rung 3
    operations: tuple[dict, ...] = ()          # rung 4, validated
    cluster: str = ""                          # rung 5
    resolutions: dict[str, tuple[str, ...]] = \
        field(default_factory=dict)            # rung 5
    free_form: dict = field(default_factory=dict)          # rung 6
    evidence: tuple[str, ...] = ()

    @property
    def is_model_proposal(self) -> bool:
        return self.rung >= PlanRung.CHOOSE_AMONG_GROUNDED


def _plannable(o) -> bool:
    """Rung 4's boundability: a supported kind with a declared
    target region ((0, 0) or beyond-empty inverted spans are
    undeclared). RR-N-21: the patch-map EMPTY span (k, k-1) — a pure
    insertion before line k, RR-F-43's convention — is declared and
    plannable; only deeper inversion ((k, k-2) and worse) stays out."""
    span = getattr(o, "target_span", (0, 0))
    return (getattr(o, "operation", "") in SUPPORTED_OPERATIONS
            and span[0] >= 1 and span[1] >= span[0] - 1)


def select_plan_rung(solve_report, *, templates=(), obligations=(),
                     clusters=(),
                     floor: PlanRung = PlanRung.DETERMINISTIC_UNIQUE) \
        -> PlanRungDecision:
    """The descent: the FIRST rung (from the top, never below
    ``floor``) that can carry the work. Deterministic; each decline
    to a lower rung names its reason. ``floor`` is the escalation
    path — after an honest parse decline at rung N, re-select with
    ``floor=N+1`` and the ladder grants the next freedom that can
    carry."""
    if solve_report.verdict == "unique" \
            and floor <= PlanRung.DETERMINISTIC_UNIQUE:
        return PlanRungDecision(
            PlanRung.DETERMINISTIC_UNIQUE,
            "the solver's unique plan — no model job exists")
    if solve_report.verdict == "defer" \
            and floor <= PlanRung.CHOOSE_AMONG_GROUNDED:
        oids = tuple(sorted(solve_report.solutions[0]))
        return PlanRungDecision(
            PlanRung.CHOOSE_AMONG_GROUNDED,
            f"the solver preserved {len(solve_report.solutions)} "
            f"global solutions — choosing precedes inventing",
            ModelPlanJob(
                rung=PlanRung.CHOOSE_AMONG_GROUNDED,
                obligation_ids=oids,
                solutions=tuple(range(len(
                    solve_report.solutions))),
                evidence=(f"{len(solve_report.solutions)} grounded "
                          f"solutions preserved by the solver",)))
    if templates and floor <= PlanRung.FILL_TEMPLATE_PARAMETERS:
        holes = tuple(TemplateHole(str(t.hole_id),
                                   str(t.template_id))
                      for t in templates)
        oids = tuple(sorted(getattr(o, "obligation_id", "")
                            for o in obligations))
        return PlanRungDecision(
            PlanRung.FILL_TEMPLATE_PARAMETERS,
            f"{len(holes)} fill-needing template hole(s) — the "
            f"model fills parameters, never structure",
            ModelPlanJob(rung=PlanRung.FILL_TEMPLATE_PARAMETERS,
                         obligation_ids=oids, holes=holes,
                         evidence=tuple(
                             f"hole {h.hole_id} of template "
                             f"{h.template_id}" for h in holes)))
    if obligations and all(_plannable(o) for o in obligations) \
            and floor <= PlanRung.BOUNDED_PLAN_OPERATIONS:
        bounds = tuple(
            OperationBound(o.obligation_id, o.path, o.target_span)
            for o in obligations)
        return PlanRungDecision(
            PlanRung.BOUNDED_PLAN_OPERATIONS,
            "every obligation is boundable (supported kind, "
            "declared region) — the model proposes within bounds",
            ModelPlanJob(rung=PlanRung.BOUNDED_PLAN_OPERATIONS,
                         obligation_ids=tuple(
                             b.obligation_id for b in bounds),
                         bounds=bounds,
                         evidence=(f"{len(bounds)} bounded "
                                   f"operation slot(s)",)))
    if clusters and floor <= PlanRung.LOCALIZED_RESIDUAL:
        members = tuple((c.key, tuple(c.obligation_ids))
                        for c in clusters)
        return PlanRungDecision(
            PlanRung.LOCALIZED_RESIDUAL,
            "the undecidable work is localized to residual "
            "clusters — the model works one bounded unit",
            ModelPlanJob(rung=PlanRung.LOCALIZED_RESIDUAL,
                         obligation_ids=tuple(
                             oid for _, m in members for oid in m),
                         clusters=members,
                         evidence=tuple(
                             f"cluster {k}: {len(m)} obligation(s)"
                             for k, m in members)))
    return PlanRungDecision(
        PlanRung.FREE_FORM,
        "nothing bounded remains — the budgeted last resort",
        ModelPlanJob(
            rung=PlanRung.FREE_FORM,
            obligation_ids=tuple(
                getattr(o, "obligation_id", "")
                for o in obligations),
            evidence=("free-form: no vocabulary enforced; the "
                      "verifier still judges the result",)))


def _int(x) -> bool:
    return isinstance(x, int) and not isinstance(x, bool)


def parse_rung_response(job: ModelPlanJob | None,
                        response) -> "PlanProposal | None":
    """The parse-side enforcement (P68's lesson): a response is
    accepted ONLY in the job's rung's vocabulary — exact keys,
    bounded values, full coverage where the rung demands it. Any
    out-of-vocabulary shape (a FREEFORM blob at rung 2, an
    out-of-range choice, a grammar-violating fill, an operation
    outside its bound, a plan that drops an obligation) is an
    honest None; the caller escalates."""
    if job is None or not isinstance(response, dict):
        return None
    r = job.rung

    if r is PlanRung.CHOOSE_AMONG_GROUNDED:
        # exactly one key, one in-range index — choosing, never
        # authoring
        if set(response) != {"choose"} or not _int(response["choose"]):
            return None
        i = response["choose"]
        if i not in job.solutions:
            return None
        return PlanProposal(
            rung=r, chosen=i,
            evidence=(f"chose grounded solution {i} of "
                      f"{len(job.solutions)}",))

    if r is PlanRung.FILL_TEMPLATE_PARAMETERS:
        if set(response) != {"fill"} \
                or not isinstance(response["fill"], dict):
            return None
        fills = response["fill"]
        if set(fills) != {h.hole_id for h in job.holes}:
            return None          # missing or extra holes
        for v in fills.values():
            if not isinstance(v, str) \
                    or not _FILL_VALUE_RE.fullmatch(v):
                return None      # the grammar IS the guard
        return PlanProposal(
            rung=r, fills=dict(fills),
            evidence=tuple(f"filled {k} within the grammar"
                           for k in sorted(fills)))

    if r is PlanRung.BOUNDED_PLAN_OPERATIONS:
        if set(response) != {"operations"} \
                or not isinstance(response["operations"], list):
            return None
        by_id = {b.obligation_id: b for b in job.bounds}
        seen: dict[str, dict] = {}
        for op in response["operations"]:
            if not isinstance(op, dict):
                return None
            oid = op.get("obligation_id")
            span = op.get("span")
            # RR18-07: model JSON can carry lists/objects where a
            # KEY is expected — the membership test on an unhashable
            # value raises, violating the contract ('any
            # out-of-vocabulary shape is an honest None')
            if not isinstance(oid, str):
                return None
            if oid not in by_id or oid in seen:
                return None          # unknown or duplicated
            kind = op.get("kind")
            content = op.get("content")
            if kind not in by_id[oid].kinds:
                return None
            if not (isinstance(span, (list, tuple))
                    and len(span) == 2 and _int(span[0])
                    and _int(span[1])):
                return None
            if span[0] - span[1] > 1:
                return None          # inverted spans corrupt
                # construction; RR-N-21: the patch-map convention
                # (RR-F-43) admits the EMPTY form (k, k-1) as a pure
                # insertion before line k — only deeper inversion
                # (k, k-2 and worse) is corrupt
            lo, hi = by_id[oid].span
            # RR24-06: an EMPTY bound (k, k-1) is a pure insertion
            # slot — the model may propose the exact insertion
            # (k, k-1) OR realize it as a single-line replacement
            # AT line k ((k, k) — replacing the insertion point with
            # content is the same edit); the old flat comparison
            # refused the latter and forced honest proposals up the
            # ladder to FREE_FORM (probe pre-fix: (5,5) on (5,4)
            # declined). For NON-EMPTY bounds the flat test already
            # carries the insertion law (an insertion span (s0, s0-1)
            # passes iff lo <= s0 and s0-1 <= hi, i.e. s0 <= hi+1 —
            # the tail insertion after the region's last line) — the
            # blueprint's split legs are algebraically the same
            # test there, so only the empty-bound leg changes.
            if lo > hi:
                # RR28-28: the (k, k) realization is MID-FILE only —
                # at an EOF slot (k = n+1) line k does not exist and
                # the simulate fit law rejects it structurally (a
                # wasted model ask + escalation-after-failure); with
                # the bound's line_count known, decline it here.
                if (span[0], span[1]) == (lo, lo) \
                        and by_id[oid].line_count is not None \
                        and lo > by_id[oid].line_count:
                    return None  # the exact (lo, lo-1) form stands
                if (span[0], span[1]) not in ((lo, lo - 1), (lo, lo)):
                    return None      # outside the insertion slot
            elif not (lo <= span[0] and span[1] <= hi):
                return None          # outside the declared region
            if not isinstance(content, list) \
                    or not all(isinstance(x, str) for x in content):
                return None
            seen[oid] = {"obligation_id": oid, "kind": kind,
                         "span": (span[0], span[1]),
                         "content": tuple(content)}
        # no-silent-satisfaction: a plan accounts EVERY bounded
        # obligation exactly once
        if set(seen) != set(by_id):
            return None
        return PlanProposal(
            rung=r, operations=tuple(
                seen[b.obligation_id] for b in job.bounds),
            evidence=(f"bounded operations for {len(seen)} "
                      f"obligation(s), every span within its "
                      f"declared region",))

    if r is PlanRung.LOCALIZED_RESIDUAL:
        if set(response) != {"cluster", "resolutions"}:
            return None
        key = response["cluster"]
        if not isinstance(key, str):     # RR18-07: unhashable key
            return None                  # honest None, never a raise
        members = dict(job.clusters).get(key)
        if members is None:
            return None              # not one of the bounded units
        res = response["resolutions"]
        if not isinstance(res, dict) \
                or set(res) != set(members):
            return None              # every member exactly once
        out: dict[str, tuple[str, ...]] = {}
        for oid, lines in res.items():
            if not isinstance(lines, list) \
                    or not all(isinstance(x, str) for x in lines):
                return None
            out[oid] = tuple(lines)
        return PlanProposal(
            rung=r, cluster=key, resolutions=out,
            evidence=(f"resolved cluster {key} "
                      f"({len(out)} obligation(s))",))

    if r is PlanRung.FREE_FORM:
        if set(response) != {"plan"} or not response["plan"]:
            return None
        return PlanProposal(
            rung=r, free_form=dict(response["plan"])
            if isinstance(response["plan"], dict)
            else {"value": response["plan"]},
            evidence=("free-form proposal accepted for "
                      "verification — no vocabulary enforced",))

    return None          # rung 1 asks nothing; nothing parses


def apply_choice(solve_report, proposal: PlanProposal) -> dict | None:
    """Rung 2's bridge to construction: the chosen solution's
    assignment ({oid: PlanCandidate}). The caller builds the
    ReplayPlan from it and RP2's verifier judges the result —
    acceptance by the rung never substitutes for the verifier."""
    if proposal.rung is not PlanRung.CHOOSE_AMONG_GROUNDED \
            or proposal.chosen is None \
            or not 0 <= proposal.chosen < len(solve_report.solutions):
        return None
    return solve_report.solutions[proposal.chosen]
