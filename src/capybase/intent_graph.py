"""M8 / RP1 (S29-313b, M8-A): the REPLAY INTENT GRAPH — the graph
over P18's obligations, P60's evolution relations, and the existing
repair graph, with the EXTENDED edge vocabulary (IMPLEMENTS /
DEPENDS_ON / MAPS_TO / EVOLVED_TO / CONFLICTS_WITH / SATISFIES).

A VIEW, NOT A STORAGE (the registered contract): build_intent_graph
walks the existing graph + the patch-map obligations + the mined
relations and yields intent edges — nothing is copied into a second
home; the underlying graph stays authoritative.

THE REASONING WIN (the registration's own example, implemented as
the graph walk): "O17 modifies foo; foo EVOLVED_TO bar; a mapped
replay call still uses foo => a CANDIDATE transformation
foo(...) -> bar(...) — never automatically authoritative."
derive_candidate_transforms is that walk with an
evidence-collecting visitor: every emitted transformation carries
the RELATION'S OWN evidence ledger as its attestation, and
authoritative stays False until a deterministic guard (RP3's
portfolio application, judged downstream) says otherwise. The
unproven-relation gate is P60's independent-evidence law — an
unproven EVOLVED_TO edge exists in the graph for context but
derives NOTHING.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from capybase.repair_graph import (
    EDGE_EVOLVED_TO,
    EDGE_MODIFIED_BY,
    EDGE_OBLIGATION_AFFECTS,
    NODE_EDIT,
    NODE_OBLIGATION,
    NODE_SYMBOL,
)


@dataclass(frozen=True)
class IntentEdge:
    """One edge of the intent view: (kind, src, dst, provenance,
    tier, evidence) — the P65 convention; ``evidence`` is the
    attesting ledger (the relation's own evidence tuple, the
    obligation's row, or the underlying graph edge's provenance)."""

    kind: str
    src: str                      # entity ref text (kind:stable_id)
    dst: str
    provenance: str = ""
    tier: int = 0
    evidence: tuple[str, ...] = ()


@dataclass(frozen=True)
class CandidateTransformation:
    """The walk's product: an obligation whose attributed edit
    modifies a symbol that PROVABLY evolved in the target, while
    the replayed content still uses the old form. A CANDIDATE,
    never authoritative — the attestation is the relation's own
    evidence ledger, and RP3's portfolio application (judged by the
    verifier) decides."""

    obligation_id: str
    old_symbol: str
    new_symbol: str
    evidence: tuple[str, ...] = field(default=())

    @property
    def authoritative(self) -> bool:
        """Always False at derivation (the law); the property reads
        as the docstring for every downstream consumer."""
        return False


def _edit_symbol_refs(graph, edit_node) -> list[str]:
    """The edit node's modified symbols as entity-ref texts (the
    underlying graph's modified_by edges — Node objects, matched
    identity)."""
    return [f"symbol:{e.dst.key}" for e in graph.edges
            if e.kind == EDGE_MODIFIED_BY and e.src == edit_node
            and e.dst.kind == NODE_SYMBOL]


def _obligation_edit_edges(graph, obligation):
    """The graph's own obligation->edit edges (created from the
    edit's obligation_ids — the P18 ledger rows join the graph
    through them)."""
    oid = getattr(obligation, "obligation_id", "")
    for e in graph.edges:
        if e.kind == EDGE_OBLIGATION_AFFECTS \
                and e.src.kind == NODE_OBLIGATION \
                and e.src.key == oid \
                and e.dst.kind == NODE_EDIT:
            yield e.dst


def build_intent_graph(graph, obligations=(), relations=()) \
        -> list[IntentEdge]:
    """The intent VIEW over the existing graph + P18's obligations
    + P60's evolution relations. Yields:

    - obligation_affects: obligation -> its attributed edit (from
      the underlying graph), evidence = the ledger row;
    - modified_by: the edit's symbols (the underlying edges,
      re-carried so the walk is one shape);
    - evolved_to: symbol:old -> symbol:new for every relation —
      PROVEN relations carry the relation's evidence ledger and
      tier 1; UNPROVEN relations carry tier 0 and the honest
      evidence, and the walk will not derive from them.
    """
    out: list[IntentEdge] = []
    for o in obligations or ():
        edit_nodes = list(_obligation_edit_edges(graph, o))
        if not edit_nodes:
            continue
        # RR17-02: EVERY attributed edit gets the affects edge — the
        # old edit_nodes[0] indexing orphaned the rest of a
        # multi-edit obligation's edits (an obligation spanning two
        # hunks linked only its first edit; the walk never reached
        # the others' symbols, and reachability queries from the
        # obligation stopped at edit #1).
        # RR24-30: unmapped/file-level obligations legally carry
        # target_span=None (the classifier's UNMAPPED leg) — the
        # bare subscript crashed the whole graph build on the first
        # such obligation.
        span = (f"{o.target_span[0]}-{o.target_span[1]}"
                if o.target_span else "unmapped")
        for edit_node in edit_nodes:
            out.append(IntentEdge(
                kind=EDGE_OBLIGATION_AFFECTS,
                src=f"patch_obligation:{o.obligation_id}",
                dst=f"change:{edit_node.key}",
                provenance="p18-ledger",
                tier=1,
                evidence=(f"obligation {o.obligation_id} accounts "
                          f"{o.operation} at {o.path} "
                          f"{span} "
                          f"as {o.state.value}",)))
        for edit_node in edit_nodes:
            for ref in _edit_symbol_refs(graph, edit_node):
                out.append(IntentEdge(
                    kind=EDGE_MODIFIED_BY,
                    src=f"change:{edit_node.key}", dst=ref,
                    provenance="repair-graph", tier=1))
    from capybase.evolution import is_proven
    for rel in relations or ():
        out.append(IntentEdge(
            kind=EDGE_EVOLVED_TO,
            src=f"symbol:{rel.old}", dst=f"symbol:{rel.new}",
            provenance=f"p60:{rel.kind}",
            tier=1 if is_proven(rel) else 0,
            evidence=tuple(rel.evidence)))
    return out


def derive_candidate_transforms(intent_edges, obligations=()) \
        -> list[CandidateTransformation]:
    """THE WALK (the registration's reasoning win): for every
    obligation, follow obligation_affects -> modified_by -> the
    symbol; if that symbol has a PROVEN evolved_to edge (tier 1 —
    P60's law) and the obligation's replayed content still uses the
    OLD form (the postimage mentions the old symbol), emit the
    candidate transformation foo(...) -> bar(...) attested by the
    relation's evidence. Never authoritative."""
    by_obligation: dict[str, list[str]] = {}
    for e in intent_edges:
        if e.kind == EDGE_OBLIGATION_AFFECTS:
            by_obligation.setdefault(
                e.src.split(":", 1)[1], []).append(e.dst)
    change_symbols: dict[str, list[str]] = {}
    for e in intent_edges:
        if e.kind == EDGE_MODIFIED_BY:
            change_symbols.setdefault(e.src, []).append(e.dst)
    # a LIST per old symbol: two proven relations from one old
    # form (foo->bar and foo->baz) are BOTH candidates — the
    # ambiguity belongs to the solver (RP4's candidate lists, the
    # P63 portfolio doctrine), never silently collapsed to
    # last-wins (the review's catch)
    evolved: dict[str, list[tuple[str, tuple[str, ...]]]] = {}
    for e in intent_edges:
        if e.kind == EDGE_EVOLVED_TO and e.tier >= 1:
            evolved.setdefault(
                e.src.split(":", 1)[1],
                []).append((e.dst.split(":", 1)[1], e.evidence))
    out: list[CandidateTransformation] = []
    import re as _re

    for o in obligations or ():
        # RR14-14: the REPLAYED content rides in postimage (empty
        # preimage for insertions — the walk was blind to every
        # newly added stale call); replacement is the uniform
        # channel across states. Both sides are inspected.
        post = getattr(o, "postimage", ()) or \
            getattr(o, "replacement", ()) or ()
        pre = getattr(o, "preimage", ()) or ()
        # RR24-30: pre is the HISTORICAL (pre-repair) side — content
        # the candidate REPLACES, never lands. Joining it under post
        # let an already-adapted obligation (postimage=new_fn,
        # preimage=old_fn) still match its old form in pre and emit
        # a phantom adaptation for code that no longer exists.
        # post is the replayed channel; pre stands in only when the
        # replayed side is silent (RR14-14's insertion blindness fix
        # relied on postimage, which still holds).
        content = "\n".join(post) if post else "\n".join(pre)
        # the WORD-BOUNDARY doctrine (the S29-273 lesson): 'compute'
        # inside 'compute_fast' is not a use of the old form.
        # RR17-01: the ground check is PER SYMBOL — the old global
        # any-evolved-symbol gate let an UNRELATED evolved name in a
        # comment authorize transformations for symbols the content
        # never uses (probe: 'render_ui' in a comment emitted
        # compute_tax->calc_tax for content with no compute_tax) —
        # ungrounded candidates flooding the solver's ambiguity lists
        # with adaptations that can never apply. The per-symbol check
        # subsumes the old gate entirely.
        # RR19-43: \b collapses on symbols with punctuation edges —
        # 'operator[]' ends non-word, so \b demanded a WORD char after
        # ']' and could never match 'vec.operator[](idx)'. Explicit
        # identifier-edge lookarounds keep the doctrine (no match
        # inside a longer identifier) and work for operator overloads.
        seen_candidates: set[tuple[str, str, str]] = set()
        for change in by_obligation.get(o.obligation_id, ()):
            for sym_ref in change_symbols.get(change, ()):
                sym = sym_ref.split(":", 1)[1]
                pattern = (rf"(?<![A-Za-z0-9_]){_re.escape(sym)}"
                           rf"(?![A-Za-z0-9_])")
                if not _re.search(pattern, content):
                    continue   # this old form is not used here
                for new_sym, evidence in evolved.get(sym, ()):
                    cand_key = (o.obligation_id, sym, new_sym)
                    if cand_key in seen_candidates:
                        continue
                    seen_candidates.add(cand_key)
                    out.append(CandidateTransformation(
                        obligation_id=o.obligation_id,
                        old_symbol=sym, new_symbol=new_sym,
                        evidence=evidence))
    return out
