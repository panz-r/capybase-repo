"""M15-5: RepairStrategy synthesis — between investigation and the brief.

A RepairStrategy is a STRUCTURED, EVIDENCE-GROUNDED hypothesis about
how to repair, synthesized DETERMINISTICALLY from a chosen
EvolutionHypothesis: objective, proposed adaptation, required
operations (multiple, coordinated, with explicit dependencies),
supporting evidence (claim verbatims), unresolveds (carried, never
hidden), and the editable scope (sites NAMED as proposals — the
existing machinery keeps edit-scope authority; nothing here applies,
stages, or approves an edit).

THE LAW: strategies are HYPOTHESES, NOT APPROVED EDITS. There is no
apply() anywhere in this module. The prompt compiler renders the
proposed adaptation EXPLICITLY (``render_brief``) so the generative
model receives a smaller, evidence-anchored task — and every site a
strategy names originated in a repository scan (the origin law again:
no invented symbols, no invented sites).
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace

from capybase.hypothesis import EvolutionHypothesis, HypothesisGraph
from capybase.adapters.language import is_header_path
from capybase.decisions import (
    VERDICT_CONTRADICTED,
    VERDICT_INSUFFICIENT_EVIDENCE,
    VERDICT_SUPPORTED,
)

#: The bounded strategy vocabulary (S30-9/M15's own list).
STRATEGY_ADAPT_CALLSITE = "ADAPT_CALLSITE"
STRATEGY_PROPAGATE_SIGNATURE = "PROPAGATE_SIGNATURE"
STRATEGY_MIGRATE_RECEIVER = "MIGRATE_RECEIVER"
STRATEGY_UPDATE_DECLARATION_DEFINITION = "UPDATE_DECLARATION_DEFINITION"
STRATEGY_ADD_COMPATIBILITY_ADAPTER = "ADD_COMPATIBILITY_ADAPTER"
STRATEGY_PRESERVE_BRANCH_BEHAVIOR = "PRESERVE_BRANCH_BEHAVIOR"
STRATEGY_COORDINATED_LOCAL_REPAIR = "COORDINATED_LOCAL_REPAIR"
STRATEGY_UNKNOWN = "UNKNOWN"
STRATEGY_VOCABULARY = (
    STRATEGY_ADAPT_CALLSITE,
    STRATEGY_PROPAGATE_SIGNATURE,
    STRATEGY_MIGRATE_RECEIVER,
    STRATEGY_UPDATE_DECLARATION_DEFINITION,
    STRATEGY_ADD_COMPATIBILITY_ADAPTER,
    STRATEGY_PRESERVE_BRANCH_BEHAVIOR,
    STRATEGY_COORDINATED_LOCAL_REPAIR,
    STRATEGY_UNKNOWN,
)

_OP_UPDATE_DEFINITION = "update_declaration_definition"
_OP_ADAPT_CALLSITE = "adapt_callsite"
_OP_PRESERVE_BRANCH = "preserve_branch_behavior"
_OP_ADD_ADAPTER = "add_compatibility_adapter"
_OP_MIGRATE_RECEIVER = "migrate_receiver"


@dataclass
class PlannedEdit:
    """One PROPOSED operation — a hypothesis, never an approved edit."""

    op: str                 # from the op vocabulary above
    repo_path: str          # site, repo-origin (from claim evidence)
    line: int | None = None
    rationale: str = ""     # which claim drives this operation
    #: RF-750: the claim IDENTITIES this op derives from, stamped at
    #: synthesis where the claim is in hand. The revision tie is
    #: membership against refuted identities — the rationale embeds
    #: the claim's SUBJECT too ("S evolved to E — adapt its uses"), so
    #: text-matching it against a refuted OBJECT dropped ops whose
    #: claim was never refuted (RR38-02's combined-migration shape).
    #: Rationale prose is the model's eyes only. Empty (hand-built or
    #: pre-RF-750 ops) degrades to the boundary matcher at revision.
    claim_ids: list[tuple] = field(default_factory=list)
    #: Indices (into the strategy's operations list) of edits that must
    #: land FIRST — the coordination expression. A signature update
    #: precedes the call-site adaptations that depend on its shape.
    depends_on: list[int] = field(default_factory=list)

    def describe(self) -> str:
        deps = (f" (after #{'/#'.join(str(d) for d in self.depends_on)})"
                if self.depends_on else "")
        where = f"{self.repo_path}:{self.line or '?'}"
        return f"[{self.op}] {where}{deps} — {self.rationale}"


@dataclass
class RepairStrategy:
    """The structured bridge between the hypothesis graph and the brief."""

    kind: str                       # from STRATEGY_VOCABULARY
    objective: str                  # one sentence
    proposed_adaptation: str        # the explicit change narrative
    #: Which hypothesis produced this strategy (journaling/provenance).
    label: str = ""
    operations: list[PlannedEdit] = field(default_factory=list)
    supporting_evidence: list[dict] = field(default_factory=list)
    #: INSUFFICIENT_EVIDENCE claims carried EXPLICITLY — the model is
    #: told what is unknown, so it does not invent it.
    unresolveds: list[dict] = field(default_factory=list)
    #: Sites this strategy PROPOSES to touch. The existing machinery
    #: (splice scope, gates, landing) keeps ALL edit authority — this
    #: field is a proposal surface for those gates to check against.
    editable_scope: list[dict] = field(default_factory=list)

    def __post_init__(self) -> None:
        if self.kind not in STRATEGY_VOCABULARY:
            raise ValueError(
                f"strategy kind {self.kind!r} outside the bounded "
                f"vocabulary {STRATEGY_VOCABULARY}")


def synthesize(hypothesis: EvolutionHypothesis,
               *, label: str | None = None) -> RepairStrategy:
    """Deterministically map a hypothesis's claims to a strategy.

    The mapping is a fixed table over the SUPPORTED claims' predicates;
    INSUFFICIENT claims ride as unresolveds; CONTRADICTED claims are
    excluded (they are not hypothesis content). Multiple operation
    families compose under COORDINATED_LOCAL_REPAIR with dependencies;
    an unmappable or evidence-empty hypothesis yields UNKNOWN — the
    honest "do not know what to do", never a fabricated strategy.

    ``label`` defaults to the source hypothesis's own label — the
    journaling provenance rides unless explicitly overridden.
    """
    if label is None:
        label = hypothesis.label
    supported = [c for c in hypothesis.claims
                 if c.verdict == VERDICT_SUPPORTED]
    unresolved = [c for c in hypothesis.claims
                  if c.verdict == VERDICT_INSUFFICIENT_EVIDENCE]
    evidence = [_claim_evidence(c) for c in hypothesis.claims
                if c.verdict != VERDICT_CONTRADICTED]

    kinds: list[str] = []
    ops: list[PlannedEdit] = []
    for cv in supported:
        pred = cv.claim.predicate
        subj = cv.claim.subject.symbol
        obj = cv.claim.obj.symbol
        obj_site = cv.claim.obj.repo_path
        if pred in ("MOVED_TO", "RENAMED_TO"):
            # the language layer's header question, not a hand tuple —
            # the catalog module is the extension authority
            to_header = is_header_path(obj_site)
            if to_header:
                kinds.append(STRATEGY_UPDATE_DECLARATION_DEFINITION)
            else:
                kinds.append(STRATEGY_ADAPT_CALLSITE)
            ops.append(PlannedEdit(
                op=(_OP_UPDATE_DEFINITION if to_header
                    else _OP_ADAPT_CALLSITE),
                repo_path=obj_site,
                line=cv.claim.obj.line,
                rationale=f"{subj} evolved to {obj} — "
                          + ("update its declaration/definition"
                             if to_header else "adapt its uses"),
                claim_ids=[cv.identity]))
        elif pred in ("ARGUMENT_ADDED", "ARGUMENT_REMOVED"):
            kinds.append(STRATEGY_PROPAGATE_SIGNATURE)
            old_site = cv.evidence.get("old_site")
            ops.append(PlannedEdit(
                op=_OP_UPDATE_DEFINITION, repo_path=obj_site,
                line=cv.claim.obj.line,
                rationale=(f"signature of {obj} changed "
                           f"({cv.claim.statement})"),
                claim_ids=[cv.identity]))
            if old_site:
                # dependency on the update op appended JUST ABOVE (its
                # index is len(ops)-1) — the call-site adaptation needs
                # the propagated signature's shape first
                update_idx = len(ops) - 1
                ops.append(PlannedEdit(
                    op=_OP_ADAPT_CALLSITE, repo_path=str(old_site[0]),
                    line=old_site[1] if len(old_site) > 1 else None,
                    rationale="old-form call sites pass the wrong arity",
                    depends_on=[update_idx],
                    claim_ids=[cv.identity]))
        elif pred == "RECEIVER_CHANGED":
            kinds.append(STRATEGY_MIGRATE_RECEIVER)
            ops.append(PlannedEdit(
                op=_OP_MIGRATE_RECEIVER, repo_path=obj_site,
                line=cv.claim.obj.line,
                rationale=f"receiver ownership moved to {obj}",
                claim_ids=[cv.identity]))
        elif pred == "WRAPPED_BY":
            kinds.append(STRATEGY_ADD_COMPATIBILITY_ADAPTER)
            ops.append(PlannedEdit(
                op=_OP_ADD_ADAPTER, repo_path=obj_site,
                line=cv.claim.obj.line,
                rationale=f"{obj} wraps the old form of {subj}",
                claim_ids=[cv.identity]))
        elif pred == "DELETED":
            kinds.append(STRATEGY_PRESERVE_BRANCH_BEHAVIOR)
            ops.append(PlannedEdit(
                op=_OP_PRESERVE_BRANCH, repo_path=cv.claim.subject.repo_path,
                line=cv.claim.subject.line,
                rationale=(f"{subj} was deleted — the repair must not "
                           "resurrect it; preserve surrounding behavior"),
                claim_ids=[cv.identity]))

    if not kinds:
        return RepairStrategy(
            kind=STRATEGY_UNKNOWN, label=label,
            objective=_objective_for(STRATEGY_UNKNOWN, supported),
            proposed_adaptation=(
                "Do not assume any specific evolution; the investigation "
                "found no supported correspondence. Resolve on the "
                "conflict's own content."),
            supporting_evidence=evidence,
            unresolveds=[_claim_evidence(c) for c in unresolved],
            editable_scope=[])

    distinct = sorted(set(kinds))
    kind = (distinct[0] if len(distinct) == 1
            else STRATEGY_COORDINATED_LOCAL_REPAIR)
    objective = _objective_for(kind, supported)
    adaptation = _adaptation_for(kind, supported, ops)
    return RepairStrategy(
        kind=kind, label=label, objective=objective,
        proposed_adaptation=adaptation,
        operations=ops, supporting_evidence=evidence,
        unresolveds=[_claim_evidence(c) for c in unresolved],
        editable_scope=[{"repo_path": o.repo_path, "line": o.line,
                         "proposed": o.op} for o in ops])


def synthesize_from_graph(graph: HypothesisGraph,
                          *, symbol: str | None = None) -> RepairStrategy | None:
    """Synthesize for the graph's deterministic-best hypothesis (None
    when the graph is empty — no hypothesis, no strategy, no invention).

    RR-F-09: ``symbol`` scopes the pick to the hypotheses whose claims
    involve that symbol — the investigator's graph is SHARED across
    units, and the global best() would hand a unit whatever story
    outranks its own symbol's."""
    best = graph.best_for(symbol) if symbol is not None else graph.best()
    if best is None:
        return None
    return synthesize(best, label=best.label)


def _claim_evidence(cv) -> dict:
    return {"predicate": cv.claim.predicate,
            "subject": cv.claim.subject.symbol,
            "object": cv.claim.obj.symbol,
            "object_site": cv.claim.obj.repo_path,
            "verdict": cv.verdict, "source": cv.source,
            "evidence": dict(cv.evidence)}


def _objective_for(kind: str, claims) -> str:
    subj = claims[0].claim.subject.symbol if claims else "?"
    obj = claims[0].claim.obj.symbol if claims else "?"
    return {
        STRATEGY_ADAPT_CALLSITE:
            f"Adapt uses of {subj} to the evolved {obj}",
        STRATEGY_PROPAGATE_SIGNATURE:
            f"Propagate {obj}'s changed signature to its callers",
        STRATEGY_MIGRATE_RECEIVER:
            f"Migrate receiver ownership to {obj}",
        STRATEGY_UPDATE_DECLARATION_DEFINITION:
            f"Update the declaration/definition of {obj} and its uses",
        STRATEGY_ADD_COMPATIBILITY_ADAPTER:
            f"Adapt through the wrapper around {subj}",
        STRATEGY_PRESERVE_BRANCH_BEHAVIOR:
            f"{subj} no longer exists — remove its uses, preserve behavior",
        STRATEGY_COORDINATED_LOCAL_REPAIR:
            f"Coordinated local repair of {subj}'s evolution to {obj}",
        STRATEGY_UNKNOWN:
            "No supported evolution correspondence",
    }[kind]


def _adaptation_for(kind: str, claims, ops) -> str:
    lines = [f"- {o.describe()}" for o in ops]
    head = (f"Proposed adaptation ({kind}): follow the repo's own "
            "evolution evidence below; every site named came from a "
            "repository scan.")
    return "\n".join([head] + lines)


def render_brief(strategy: RepairStrategy) -> str:
    """The prompt-compiler rendering: the model receives the objective,
    the EXPLICIT proposed adaptation with coordinated operations, the
    evidence verbatim, and the unresolveds as explicit unknowns."""
    parts = [f"OBJECTIVE: {strategy.objective}",
             strategy.proposed_adaptation]
    if strategy.supporting_evidence:
        parts.append("EVIDENCE (verbatim from the investigation):")
        for ev in strategy.supporting_evidence:
            parts.append(f"  - {ev['predicate']}: {ev['subject']} -> "
                         f"{ev['object']} @ {ev['object_site']} "
                         f"[{ev['verdict']} via {ev['source']}]")
    if strategy.unresolveds:
        parts.append("UNRESOLVED (do NOT assume these — treat as unknown):")
        for ev in strategy.unresolveds:
            if ev.get("predicate") == "MISSING_FACT":
                parts.append(f"  - MISSING_FACT: {ev.get('fact', '?')}")
            elif ev.get("predicate") == "REINVESTIGATE":
                parts.append(
                    f"  - REINVESTIGATE: {ev.get('subject', '?')} -> "
                    f"{ev.get('object', '?')} "
                    f"[refuted by counterexample; negative feedback: "
                    f"{ev.get('evidence', {}).get('negative_feedback')}]")
            else:
                parts.append(f"  - {ev.get('predicate')}: "
                             f"{ev.get('subject', '?')} -> "
                             f"{ev.get('object', '?')} [INSUFFICIENT_EVIDENCE]")
    parts.append("These operations are PROPOSALS anchored in evidence; "
                 "stay within the task's editable region.")
    return "\n".join(parts)


# --- M15-7: genuinely REVISED strategies ---------------------------------------

def revise_strategy(strategy: RepairStrategy,
                    revision: "RevisionResult",
                    graph: "HypothesisGraph | None" = None,
                    symbol: str | None = None) -> RepairStrategy:
    """The next attempt's strategy, REVISED from the counterexample —
    materially, not reworded.

    - Operations derived from REFUTED claims are DROPPED; the kind is
      recomputed from the surviving claims (UNKNOWN when nothing
      survives — the honest "re-investigate first").
    - FROZEN (unimplicated, supported) claims keep their operations —
      the next attempt does not re-litigate what already worked.
    - The revision's negative feedback rides as explicit unresolveds:
      the refuted correspondence is a DO-NOT-REPEAT fact, and the
      successor re-entry subjects are named for investigation.
    """
    refuted_objects = {c["refuted_object"] for c in revision.successor_reentry}
    # EVIDENCE STALENESS: the strategy's supporting_evidence snapshot
    # carries PRE-revision verdicts — a refuted correspondence would
    # render as SUPPORTED evidence in the revised brief. With the live
    # graph, re-snapshot from current verdicts; without it, at minimum
    # drop the refuted objects' entries.
    supporting = list(strategy.supporting_evidence)
    unresolveds = list(strategy.unresolveds)
    if graph is not None:
        supporting = []
        unresolveds = []
        # RR-F-09: scope the live-graph snapshot to the unit's symbol —
        # the shared graph carries EVERY unit's claims, and unfiltered
        # iteration dumped unit 1's migration evidence into unit 2's
        # revised brief.
        _hs = graph.hypotheses
        if symbol is not None:
            _hs = [h for h in _hs
                   if any(cv.claim.subject.symbol == symbol
                          or cv.claim.obj.symbol == symbol
                          for cv in h.claims)]
        for h in _hs:
            for cv in h.claims:
                if cv.verdict == VERDICT_CONTRADICTED:
                    continue
                entry = {"predicate": cv.claim.predicate,
                         "subject": cv.claim.subject.symbol,
                         "object": cv.claim.obj.symbol,
                         "object_site": cv.claim.obj.repo_path,
                         "verdict": cv.verdict, "source": cv.source,
                         "evidence": dict(cv.evidence)}
                if cv.verdict == VERDICT_INSUFFICIENT_EVIDENCE:
                    unresolveds.append(entry)
                else:
                    supporting.append(entry)
    elif refuted_objects:
        supporting = [e for e in supporting
                      if e.get("object") not in refuted_objects]
    # RF-750: the op→claim tie is claim IDENTITY membership, stamped
    # at synthesis where the claim is in hand — RR28-03 fixed the
    # matcher's boundaries and RR38-02 its input scope, but both were
    # patches on a LOSSY channel: the rationale embeds the claim's
    # SUBJECT too ("S evolved to E — adapt its uses"), so matching its
    # prose against a refuted OBJECT dropped ops whose claim was never
    # refuted (the combined-migration shape lost its half-validated
    # direction and the brief declared a false REFUTED). Ops WITHOUT
    # claim ids (hand-built, pre-RF-750) degrade to the boundary
    # matcher — the compatibility leg; refuted identities come from
    # the revision's own change records (the RR28-03 boundary law
    # still governs that leg).
    from capybase.revision import _signal_names
    # getattr: tests stub the revision with the successor_reentry arm
    # alone; an absent change record means no refuted identities.
    refuted_idents = {c["identity"]
                      for c in (getattr(revision, "changes", None) or ())
                      if c["after"] == VERDICT_CONTRADICTED}

    def _op_refuted(o: PlannedEdit) -> bool:
        if o.claim_ids:
            return any(cid in refuted_idents for cid in o.claim_ids)
        return any(_signal_names(o.rationale, obj)
                   for obj in refuted_objects)

    kept = [i for i, o in enumerate(strategy.operations)
            if not _op_refuted(o)]
    # The drop closes over DEPENDENCIES: an op whose depends_on edit was
    # dropped is orphaned (its precondition no longer exists) and drops
    # too — iteratively, until the surviving set is stable.
    changed = True
    while changed:
        changed = False
        for i in list(kept):
            op = strategy.operations[i]
            if any(d not in kept for d in op.depends_on):
                kept.remove(i)
                changed = True
    # RR24-20: the survivors' depends_on indices are REMAPPED — the
    # old slice kept ORIGINAL indices, so a dropped predecessor
    # turned a survivor's dependency onto ITSELF (op at new index 1
    # still carrying depends_on=[1]) or out of bounds: circular
    # deadlocks and phantom (after #N) renders for the planner.
    sorted_kept = sorted(kept)
    index_map = {old_i: new_i
                 for new_i, old_i in enumerate(sorted_kept)}
    surviving_ops = [
        replace(strategy.operations[old_i],
                depends_on=[index_map[d] for d
                            in strategy.operations[old_i].depends_on
                            if d in index_map])
        for old_i in sorted_kept]
    if not surviving_ops and refuted_objects:
        # RR57-93 (verified unreachable): revision.py pairs every
        # CONTRADICTED change 1:1 with a refuted object, so an
        # all-dropped survivor set with refutations cannot arise from
        # the live revision shape — kept as the honest floor for any
        # future producer that breaks the pairing.
        kind = STRATEGY_UNKNOWN
        objective = _objective_for(STRATEGY_UNKNOWN, [])
        adaptation = (
            "Proposed adaptation (REVISED after counterexample): the "
            "correspondence this strategy was built on was REFUTED by "
            "build evidence — re-investigate before proposing edits. "
            "Do NOT reintroduce: "
            + "; ".join(sorted(refuted_objects)) + ".")
    else:
        # The kind reflects the SURVIVING op families: a single family
        # keeps its own kind (one remaining adapt_callsite op is NOT a
        # "coordinated" repair); mixed survivors are the coordinated
        # shape. Unchanged op set -> the original kind stands.
        _family_kind = {
            "adapt_callsite": STRATEGY_ADAPT_CALLSITE,
            "update_declaration_definition":
                STRATEGY_UPDATE_DECLARATION_DEFINITION,
            "migrate_receiver": STRATEGY_MIGRATE_RECEIVER,
            "add_compatibility_adapter": STRATEGY_ADD_COMPATIBILITY_ADAPTER,
            "preserve_branch_behavior": STRATEGY_PRESERVE_BRANCH_BEHAVIOR,
        }
        families = {o.op for o in surviving_ops} - {"adapt_callsite"} or (
            {o.op for o in surviving_ops})
        if len(surviving_ops) == len(strategy.operations):
            kind = strategy.kind
            adaptation = strategy.proposed_adaptation
        else:
            if {o.op for o in surviving_ops} == {
                    "update_declaration_definition", "adapt_callsite"}:
                # RR57-93: the propagate-signature SURVIVOR PAIR keeps
                # its coordinated name — the family recompute (minus
                # adapt_callsite) read the pair as a bare definition
                # update, disagreeing with the original classifier's
                # own kind in the journals.
                kind = STRATEGY_PROPAGATE_SIGNATURE
            elif len(families) == 1 and next(iter(families)) in _family_kind:
                kind = _family_kind[next(iter(families))]
            else:
                kind = STRATEGY_COORDINATED_LOCAL_REPAIR
            # RR-N-17: PARTIAL survival — the original adaptation still
            # describes the REFUTED operations, and its stale prose rode
            # verbatim into every later repair round (the kind was
            # recomputed but the narrative never was). Recompute from the
            # survivors: what proceeds, and the do-not-reintroduce set.
            # RR38-02: the do-not-reintroduce set names the DROPPED
            # OPERATIONS, never bare refuted object SYMBOLS — the
            # object can be the SURVIVING direction's own source (the
            # combined-migration shape refutes the arity claim whose
            # object is S while the kept op's rationale is "S evolved
            # to E — adapt its uses"), and "Do NOT reintroduce: S"
            # beside that op is a false REFUTED the model obeys.
            _kept_set = set(sorted_kept)
            dropped_ops = [o for i, o in enumerate(strategy.operations)
                           if i not in _kept_set]
            dropped = len(dropped_ops)
            adaptation = (
                "Proposed adaptation (REVISED after counterexample): "
                f"{dropped} of {len(strategy.operations)} planned "
                "operation(s) were refuted by build evidence and DROPPED. "
                "Proceeding with the surviving operation(s): "
                + "; ".join(
                    f"{o.op} at {o.repo_path}:{o.line} ({o.rationale})"
                    for o in surviving_ops[:4])
                + ". Do NOT reintroduce the dropped operation(s): "
                + "; ".join(
                    f"{o.op} at {o.repo_path}" for o in dropped_ops[:4])
                + ".")
        objective = strategy.objective
    for reentry in revision.successor_reentry:
        unresolveds.append({
            "predicate": "REINVESTIGATE",
            "subject": reentry["subject"],
            "object": f"(not {reentry['refuted_object']})",
            "verdict": "REFUTED_BY_COUNTEREXAMPLE",
            "evidence": {"negative_feedback": reentry["negative_feedback"]},
        })
    unresolveds.extend({"predicate": "MISSING_FACT", "fact": f}
                       for f in revision.missing_facts)
    return RepairStrategy(
        kind=kind, objective=objective, proposed_adaptation=adaptation,
        operations=surviving_ops,
        supporting_evidence=supporting,
        unresolveds=unresolveds,
        editable_scope=[{"repo_path": o.repo_path, "line": o.line,
                         "proposed": o.op} for o in surviving_ops],
        label=strategy.label)
