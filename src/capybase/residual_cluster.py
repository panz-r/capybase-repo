"""M8 / RP5 (S29-313b, M8-E): MULTI-FILE RESIDUAL CLUSTERS — P64's
coalescing generalized to the plan's residual obligations. One API
break's stale callers across files become ONE cluster — the unit
handed to the existing resolver — so the model problems SHRINK (the
draft's send(x) -> send(x, RequestOptions) shape is one cluster, not
five conflicts).

THE STRONG-LINK DOCTRINE (P64's, at plan scale): residuals whose
preimages reference the same PROVEN relation's old symbol coalesce —
the same-symbol link, which at plan scale also IS the same-
declaration-change link (one relation = one attributed declaration
change). PATH CO-LOCATION IS NOT A FAMILY LINK (S29-279's pinned
rule): same-file residuals stay separate clusters — the file
relatedness surfaces only as non-resident context. Every RESIDUAL/
UNSUPPORTED obligation lands in EXACTLY ONE cluster — isolated
residuals stand as singletons, never dropped (the no-silent-
satisfaction echo).

THE SEVEN CONTENT CLASSES (the draft's enumeration, verbatim): the
cluster gathers declarations, definitions, callers, imports/
includes, mapped regions, evolution relations, and related replay
obligations as ONE bounded problem. P70's hypotheses carry this
evidence into the resolver's prompts; the handoff itself is RP18's
seam — this module GATHERS, it does not prompt.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from capybase.evolution import is_proven
from capybase.replay_plan import (
    ReplayObligationState,
    ReplayPlan,
    symbol_pattern,
)


def _uses_symbol(preimage, symbol: str) -> bool:
    """Whether the preimage names ``symbol`` as one whole symbol (the
    S29-273 doctrine — 'send' never matches 'sender').

    The boundary is the plan's own (``replay_plan.symbol_pattern``). A
    symbol that ends in punctuation (operator+, operator==, ~Foo) is
    found where it is used — a word boundary never holds after it — and
    is not found at the start of a longer operator (operator+ inside
    operator+= or operator++). The strong link needs a relation proven
    for that symbol alone: a residual of the longer operator is no
    stale use of the shorter one."""
    if not symbol or not preimage:
        return False
    text = "\n".join(preimage)
    return symbol_pattern(symbol).search(text) is not None


@dataclass
class ResidualCluster:
    """One resolver unit: the member residual obligations plus the
    seven content classes (the draft's enumeration)."""

    obligation_ids: list[str] = field(default_factory=list)
    files: list[str] = field(default_factory=list)
    #: 1. declarations — the new forms' sites in the graph's symbol
    #:    tier (file, symbol): where T declares the evolved API
    declarations: list[tuple[str, str]] = field(default_factory=list)
    #: 2. definitions — the new member's owning entity (the
    #:    relation's owner, new symbol): the entity both names hang
    #:    off ('DatabaseManager' in the golden case) — an entity
    #:    name, never a file path; empty-owner relations (a
    #:    module-level function evolution) contribute no pair
    definitions: list[tuple[str, str]] = field(default_factory=list)
    #: 3. callers — the stale-call sites (path, target span) of the
    #:    members whose preimage references an evolved old symbol
    callers: list[tuple[str, tuple[int, int]]] = \
        field(default_factory=list)
    #: 4. imports/includes — the files including the new form's
    #:    declaring files (importer, symbol)
    imports: list[tuple[str, str]] = field(default_factory=list)
    #: 5. mapped regions — every member's span correspondence
    #:    (path, source span, target span) — the mapper's both-spans
    #:    doctrine: the region needing an edit, symbol-attributed or
    #:    not (callers is the symbol-attributed subset)
    mapped_regions: list[tuple[str, tuple[int, int],
                              tuple[int, int]]] = \
        field(default_factory=list)
    #: 6. evolution relations — the proven relations binding the
    #:    cluster (old, new, evidence ledger)
    evolution: list[tuple[str, str, tuple[str, ...]]] = \
        field(default_factory=list)
    #: 7. related replay obligations — the plan's non-residual
    #:    obligations touching the cluster's symbols or files
    #:    (context, not work)
    related_obligations: list[str] = field(default_factory=list)
    #: why each member is residual (the plan's own reasons)
    reasons: dict[str, str] = field(default_factory=dict)

    @property
    def key(self) -> str:
        return "+".join(self.obligation_ids)


def build_residual_clusters(plan: ReplayPlan, obligations, *,
                            relations=(), graph=None) \
        -> list[ResidualCluster]:
    """Coalesce the plan's RESIDUAL/UNSUPPORTED obligations by the
    strong links and gather each cluster's seven sections.

    ``plan`` must be a VERIFIED plan (RP2's contract): every residual
    state carries its reason — a missing reason raises here rather
    than propagating a silent drop. Non-residual states never
    cluster; they ride as related-obligation context only.
    Deterministic: every section is a sorted, deduplicated union.

    RR24-09: the cluster is scoped to the obligations the caller
    SUPPLIED — a residual state whose obligation is not among them
    (a solver-filtered candidate list, a deserialized plan) has no
    preimage to cluster on and rides in obligation_states only;
    a missing REASON among the supplied ones still raises (the
    RP2 law is not relaxed).
    """
    relations = [r for r in relations if is_proven(r)]
    by_id = {o.obligation_id: o for o in obligations}
    reason_of = {r.obligation_id: r.reason for r in plan.residuals}
    residual_ids = sorted(
        oid for oid, state in plan.obligation_states.items()
        if state in (ReplayObligationState.RESIDUAL,
                     ReplayObligationState.UNSUPPORTED)
        # RR24-09: scope to the caller's corpus — a state without
        # its obligation has no preimage to cluster on (probe
        # pre-fix: KeyError out of the symbols_of comprehension)
        and oid in by_id)

    # the strong link's ground: the PROVEN relations' old symbols
    # each member's replayed preimage still references
    symbols_of = {
        oid: {r.old for r in relations
              if _uses_symbol(by_id[oid].preimage, r.old)}
        for oid in residual_ids}

    parent: dict[str, str] = {oid: oid for oid in residual_ids}

    def find(x: str) -> str:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for i, a in enumerate(residual_ids):
        for b in residual_ids[i + 1:]:
            if symbols_of[a] & symbols_of[b]:
                ra, rb = find(a), find(b)
                if ra != rb:
                    parent[max(ra, rb)] = min(ra, rb)

    groups: dict[str, list[str]] = {}
    for oid in residual_ids:
        groups.setdefault(find(oid), []).append(oid)

    clusters: list[ResidualCluster] = []
    for root in sorted(groups):
        members = sorted(groups[root])
        objs = [by_id[m] for m in members]
        cluster = ResidualCluster(obligation_ids=members)
        cluster.files = sorted({o.path for o in objs})
        cluster.mapped_regions = sorted(
            {(o.path, o.source_span, o.target_span) for o in objs})
        cluster.callers = sorted(
            {(o.path, o.target_span) for o in objs
             if symbols_of[o.obligation_id]})
        cluster.reasons = {m: reason_of[m] for m in members}

        relevant = {s for m in members for s in symbols_of[m]}
        rels = [r for r in relations if r.old in relevant]
        cluster.evolution = sorted(
            {(r.old, r.new, tuple(r.evidence)) for r in rels})
        cluster.definitions = sorted(
            {(r.owner, r.new) for r in rels if r.owner})

        # declarations + imports/includes from the graph's own
        # indexes (the symbol tier + the include chain) — absent
        # without a graph, present as bounded context with one
        if graph is not None:
            # RR21-31: declarations ride the same sorted-deduplicated
            # law as every other section (the builder's own contract)
            # — the old extend() listed by SYMBOL iteration order and
            # duplicated on overlapping homes, non-canonical for the
            # serializers hashing these sections.
            decl_pairs: set[tuple[str, str]] = set()
            import_pairs: set[tuple[str, str]] = set()
            for sym in sorted({r.new for r in rels}):
                homes = sorted(graph.files_defining(sym))
                decl_pairs.update((f, sym) for f in homes)
                import_pairs.update(
                    (imp, sym) for f in homes
                    for imp in graph.files_including(f))
            cluster.declarations = sorted(decl_pairs)
            cluster.imports = sorted(import_pairs)

        # related replay obligations: the plan's non-residual work
        # touching the cluster's files or evolved symbols
        cluster.related_obligations = sorted(
            oid for oid, state in plan.obligation_states.items()
            if state not in (ReplayObligationState.RESIDUAL,
                             ReplayObligationState.UNSUPPORTED)
            and oid in by_id
            and (by_id[oid].path in set(cluster.files)
                 or ({r.old for r in relations
                      if _uses_symbol(by_id[oid].preimage, r.old)}
                     & relevant)))
        clusters.append(cluster)
    return clusters
