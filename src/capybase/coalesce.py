"""P64 (S29-253's M6-C): root-family COALESCING — one API break's N
caller diagnostics become ONE RepairProblem, so one repair attempt
fixes every caller in one pass (signature migrations are the
beneficiary: previously N clusters, N attempts, and the one-op-per-
file doctrine deferred all but the first root's repair).

THE STRONG-EVIDENCE LINKS (the ledger's list, mapped to what the
branch data can prove): the SAME EVOLVED SYMBOL (the diagnostics name
the same stale symbol — the classic one-break-N-callers shape); the
SAME CANDIDATE EDIT (the clusters share an attributed edit — a
declaration change IS an edit, so the "same declaration change" link
is this one); the SAME OBLIGATION (the clusters' edits carry a shared
obligation id). "Same inferred transformation" manifests at v1 as the
same-evolved-symbol rule (both roots are the old side of one
relation); family-level linking is future work once the families'
census shows distinct-symbol shapes.

THE CAPS APPLY PER COMPONENT: each root's cluster is extracted
bounded (P33's caps); the union merges the extracted components — a
merge never re-runs the distance walk."""

from __future__ import annotations

from dataclasses import dataclass, field

from capybase.repair_graph import ClusterFile, RepairCluster


@dataclass
class RepairProblem:
    """One coalesced repair unit: co-rooted diagnostics sharing strong
    evidence, one union cluster, the link evidence retained."""

    keys: tuple[str, ...]
    diagnostics: list
    cluster: RepairCluster
    evidence: tuple[str, ...]


#: RR18-34: identifiers that are LOCALS by convention in nearly
#: every codebase. Two diagnostics naming one of these match by
#: coincidence, not by shared evolution — cross-FILE they are noise
#: (undefined `ctx` in handler.go and unused `ctx` in db.go are two
#: unrelated facts), so the symbol link for them requires the same
#: path. A SPECIFIC symbol (`fetch_user`, `HasDefaultDatabase`)
#: matching across files stays the classic one-break-N-callers
#: evidence — the module's reason to exist.
_GENERIC_DIAG_SYMBOLS = frozenset({
    "err", "error", "data", "id", "val", "value", "key", "msg",
    "result", "item", "ctx", "self", "cls",
    "e", "ex", "exc", "ret", "res", "out", "idx", "tmp",
})


def _strong_link(problem: RepairProblem, diag, cluster: RepairCluster) \
        -> str | None:
    """The named strong-evidence link between an incoming root and a
    problem (any member), or None."""
    if diag.symbol and any(
            d.symbol == diag.symbol
            and (diag.symbol not in _GENERIC_DIAG_SYMBOLS
                 or (d.path or "") == (diag.path or ""))
            for d in problem.diagnostics):
        return f"same evolved symbol '{diag.symbol}'"
    prob_edit_ids = {e.id for e in problem.cluster.edits}
    shared = sorted(e.id for e in cluster.edits
                    if e.id in prob_edit_ids)
    if shared:
        return f"shared attributed edit {', '.join(shared[:2])}"
    shared_obl = sorted(set(cluster.obligations)
                        & set(problem.cluster.obligations))
    if shared_obl:
        return f"shared obligation {', '.join(shared_obl[:2])}"
    return None


def _merge_cluster(base: RepairCluster, add: RepairCluster) -> None:
    """Union ``add`` into ``base`` — files by path (the whys extend;
    a shared file's DISTINCT snippets join under an ellipsis —
    RR16-60: the first snippet standing alone erased the second
    diagnostic's code context, and the model was asked to repair a
    line the prompt did not contain), edits by id, the rest
    dedup-ordered."""
    add_whys: dict[str, tuple[str, ...]] = {
        f.path: f.why for f in add.files}
    add_snippets: dict[str, str] = {
        f.path: f.snippet for f in add.files}
    ordered: list[ClusterFile] = []
    seen: set[str] = set()
    for f in list(base.files) + list(add.files):
        if f.path in seen:
            continue
        seen.add(f.path)
        extra = tuple(w for w in add_whys.get(f.path, ())
                      if w not in f.why)
        snippet = f.snippet
        add_snip = add_snippets.get(f.path)
        if add_snip and add_snip != snippet:
            # both clusters carry context for this file: the model
            # sees BOTH diagnostic neighborhoods (each bounded; the
            # context budget below re-sums the join). RR20-66: the
            # substring check — a THIRD cluster carrying a snippet
            # already joined into the composite re-concatenated it
            # (X\n...\nY\n...\nY), duplicating whole functions into
            # the prompt and inflating the context budget.
            # RR24-36: the containment was ASYMMETRIC — the wide
            # snippet arriving second (base narrow, add the whole
            # enclosing function) duplicated the narrow lines inside
            # the join; the SUPERSET subsumes, both neighborhoods
            # stay visible through it.
            if snippet in add_snip:
                snippet = add_snip
            elif add_snip not in snippet:
                snippet = f"{snippet}\n...\n{add_snip}"
        ordered.append(ClusterFile(path=f.path, why=f.why + extra,
                                   snippet=snippet))
    base.files = tuple(ordered)
    edit_ids = {e.id for e in base.edits}
    base.edits = base.edits + tuple(
        e for e in add.edits if e.id not in edit_ids)
    base.obligations = tuple(dict.fromkeys(
        base.obligations + add.obligations))
    base.residuals = tuple(dict.fromkeys(
        base.residuals + add.residuals))
    base.symbols = tuple(dict.fromkeys(base.symbols + add.symbols))
    # RR15-11: recomputed from the DEDUPLICATED files — the blind sum
    # double-counted every shared file's snippet (probe: two clusters
    # sharing one 15k-char file read 30k) and the inflated budget
    # triggered spurious context truncation downstream.
    base.context_chars = sum(len(f.snippet) for f in base.files)
    base.capped = base.capped or add.capped


def coalesce_roots(keys: list[str], diagnostics: list,
                   clusters: list[RepairCluster]) -> list[RepairProblem]:
    """Greedy first-match union: each root joins the FIRST problem it
    shares strong evidence with (deterministic by iteration order), or
    opens its own. Single-root problems pass through unchanged."""
    problems: list[RepairProblem] = []
    for key, diag, cluster in zip(keys, diagnostics, clusters):
        placed = False
        for prob in problems:
            link = _strong_link(prob, diag, cluster)
            if link:
                prob.keys = prob.keys + (key,)
                prob.diagnostics.append(diag)
                _merge_cluster(prob.cluster, cluster)
                if link not in prob.evidence:
                    prob.evidence = prob.evidence + (link,)
                placed = True
                break
        if not placed:
            # RR20-66: the problem's cluster is a COPY — merges below
            # mutate it in place (union by assignment on base), and
            # the caller's input cluster embedded BY REFERENCE was
            # permanently modified (side-effects for callers that
            # retain their clusters for tracking/logging). The `add`
            # side is only ever READ, so the copy at embedding is the
            # one seam that needs it.
            import copy as _copy
            problems.append(RepairProblem(
                keys=(key,), diagnostics=[diag],
                cluster=_copy.deepcopy(cluster),
                evidence=()))
    return problems
