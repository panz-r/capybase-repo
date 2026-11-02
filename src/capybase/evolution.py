"""P60 (S29-253's M6-B): the EvolutionRelation — the first-class
intermediate abstraction between "clean rename" and "whole-file
rewrite", mined from the branches (the BuCoR direction).

The question a relation answers: can Capybase prove the current branch
already migrated this API consistently, and the replayed contribution
contains a stale use of the old form? Not global semantic equivalence.

THE RETENTION LAW: evidence is a tuple of named signals, carried
verbatim on the relation and onto the RepairApplication — never
flattened into a numeric confidence. The independent-evidence law is
encoded in :func:`is_proven`, not in a score."""

from __future__ import annotations

import re
from dataclasses import dataclass

from capybase.cluster_repair import derive_rename, parse_suggestion

MEMBER_REPLACEMENT = "MEMBER_REPLACEMENT"
SIGNATURE_CHANGE = "SIGNATURE_CHANGE"
DECLARATION_SYNC = "DECLARATION_SYNC"
CALL_SHAPE = "CALL_SHAPE"

#: The relation kinds (the P46 vocabulary). P61's transformation
#: families build on these; v1 mines the member shape only — plain
#: renames stay M2's vote path.
RELATION_KINDS = (MEMBER_REPLACEMENT, SIGNATURE_CHANGE,
                  DECLARATION_SYNC, CALL_SHAPE)

#: A relation scoping more uses than this is not a narrow member
#: replacement — the cap DECLINES the relation (never truncates).
MAX_APPLICABILITY_USES = 64

# The member/attribute diagnostic shapes, with the owner parsed out —
# the entity both names hang off (DatabaseManager in the golden case).
_OWNER_RES = (
    # gcc/clang: 'DatabaseManager' has no member 'HasDefaultDatabase' —
    # RR13-10: real C++ diagnostics carry the class/struct prefix and
    # namespace qualifiers ('class duckdb::DatabaseManager') and GCC
    # emits Unicode quotes; the bare [A-Za-z_]\w* owner never matched,
    # starving member mining on exactly the C++ corpora it exists for.
    re.compile(r"['\u2018](?:(?:class|struct)\s+)?"
               r"(?P<owner>[\w:]+)['\u2019] has no member "),
    # clang: no member named 'x' in 'duckdb::Config'
    re.compile(r"no member named ['\u2018](?P<member>[^'\u2018]+)['\u2019] "
               r"in ['\u2018](?:(?:class|struct)\s+)?"
               r"(?P<owner>[^'\u2019]+)['\u2019]"),
    # python: 'X' object has no attribute 'y' (or type/class object).
    # RR27-09: dotted module-qualified owners ('capybase.config.Config'
    # object has no attribute) — the bare \w* stopped at the first dot
    # and every modular-Python diagnostic starved member mining.
    re.compile(r"'(?P<owner>[A-Za-z_][\w.]*)' "
               r"(?:object|type object|class) has no attribute "),
    re.compile(r"type object '(?P<owner>[A-Za-z_][\w.]*)' "
               r"has no attribute"),
    # rustc: no method named `x` found for struct `Y`.
    # RR27-09: 'found for reference `&mut T`' is a common receiver
    # shape (the reference-deref method probe) — the kind allowlist
    # dropped every one, and the reference form carries an &/&mut
    # prefix the owner group must see past (the blueprint's kind-list
    # addition alone still missed it — probed live).
    re.compile(r"no (?:method|field|associated (?:function|item|const)) "
               r"named [`'\"]?[A-Za-z_]\w*[`'\"]? found for "
               r"(?:struct|enum|trait|type|reference) [`'\"]?"
               r"(?:&(?:\s*mut\s+|\s*))?"
               r"(?P<owner>[A-Za-z_][\w:]*)"),
)


@dataclass(frozen=True)
class EvolutionRelation:
    """old/new/kind/owner/evidence/applicability — the P46 fields.
    ``evidence`` is the RETAINED ledger of named signals;
    ``applicability`` is the (path, line) list of stale uses the
    relation scopes its own rewrites to."""

    old: str
    new: str
    kind: str
    owner: str
    evidence: tuple[str, ...]
    applicability: tuple[tuple[str, int], ...]


def _owner_from_message(message: str) -> tuple[str, bool]:
    """(owner, member_shape). owner is '' when the message does not
    name the entity both names hang off."""
    for rx in _OWNER_RES:
        m = rx.search(message or "")
        if m:
            return m.group("owner") or "", True
    return "", False


def is_proven(rel: EvolutionRelation) -> bool:
    """The independent-evidence law, encoded structurally: the core
    (the old API gone from the candidate, the new API defined in it)
    plus at least one INDEPENDENT corroborator — the compiler's
    suggestion, the attributed rename, or a migrated call site. The
    bare suggestion never proves: without the core the miner emits no
    relation at all (a suggested name that exists nowhere C-side is
    not an evolution)."""
    joined = "\n".join(rel.evidence)
    core = ("' is absent from the candidate" in joined
            and "' is defined in the candidate" in joined)
    corroborated = ("compiler suggested" in joined
                    or "renamed '" in joined
                    or "migrated call site" in joined)
    return core and corroborated


def mine_evolution_relations(graph, diagnostics, *, candidate_texts,
                             edits=()) -> list[EvolutionRelation]:
    """Mine relations from the branches: a diagnostic symbol gone
    from the candidate, its candidate replacements (the compiler's
    suggestion, the attributed edit's clean rename), and the
    structural checks that make the relation provable. The target-
    side evidence comes from the graph's indexes (built from the
    target texts at graph time). Dedup by (old, new) — three callers
    of one dead API are ONE evolution."""
    relations: list[EvolutionRelation] = []
    seen: set[tuple[str, str]] = set()
    for d in diagnostics:
        old = getattr(d, "symbol", "") or ""
        if not old or graph.files_defining_in_candidate(old):
            continue          # the shared-method-name guard: a name
            # still defined C-side is not an evolved-away API — that
            # shape belongs to the model task (P36), never to a
            # whole-word rewrite
        owner, member_shape = _owner_from_message(d.message or "")
        if not member_shape:
            continue          # v1: the member shape only
        news: dict[str, list[str]] = {}
        sug = parse_suggestion(d.message or "")
        if sug and sug != old:
            news.setdefault(sug, []).append(
                f"compiler suggested '{sug}' for '{old}'")
        for e in edits or ():
            rn = derive_rename(e)
            if rn and rn[0] == old and rn[1] != old:
                news.setdefault(rn[1], []).append(
                    f"attributed edit {e.id} renamed "
                    f"'{rn[0]}' -> '{rn[1]}'")
        for new, lines in sorted(news.items()):
            if (old, new) in seen or \
                    not graph.files_defining_in_candidate(new):
                continue      # the structural core: the new API must
                # EXIST in the candidate — a suggestion naming
                # nothing real proves nothing
            seen.add((old, new))
            evidence = list(lines)
            evidence.append(f"'{old}' is absent from the candidate "
                            f"(no definition sites)")
            t_sites = sorted(graph.files_defining(old))
            if t_sites:
                evidence.append(f"'{old}' is defined in the target "
                                f"({', '.join(t_sites)})")
            c_sites = sorted(graph.files_defining_in_candidate(new))
            evidence.append(f"'{new}' is defined in the candidate "
                            f"({', '.join(c_sites)})")
            # the migrated call sites: candidate files already
            # referencing the new name away from its definition
            # sites — BOUNDED (RR17-31): a common new name is
            # referenced in every file, and the unbounded list blew
            # up the ledger and every prompt rendering it. Evidence
            # is NARRATIVE, so the cap truncates WITH an honest
            # marker (the house display law) — unlike applicability
            # below, whose cap DECLINES (it scopes the rewrite).
            # RR27-09: LOOKAROUND boundaries, not \b — a trailing \b
            # after a punctuation-tailed symbol (operator->, operator[])
            # demands a word char where the grammar has none, and the
            # match never fires; for plain word names the lookarounds
            # are exactly \b's discipline.
            nrx = re.compile(
                rf"(?<!\w){re.escape(new)}(?!\w)")
            def_files = set(c_sites)
            migrated = 0
            for path in sorted(candidate_texts):
                if path in def_files:
                    continue
                for i, ln in enumerate(
                        candidate_texts[path].splitlines(), 1):
                    if nrx.search(ln):
                        if migrated >= MAX_APPLICABILITY_USES:
                            evidence.append(
                                f"... more than "
                                f"{MAX_APPLICABILITY_USES} migrated "
                                f"call sites reference '{new}' "
                                f"(capped)")
                            break
                        evidence.append(f"migrated call site "
                                        f"{path}:{i} references "
                                        f"'{new}'")
                        migrated += 1
                else:
                    continue
                break
            # applicability: the stale uses this relation scopes
            orx = re.compile(
                rf"(?<!\w){re.escape(old)}(?!\w)")
            stale: list[tuple[str, int]] = []
            for path in sorted(candidate_texts):
                for i, ln in enumerate(
                        candidate_texts[path].splitlines(), 1):
                    if orx.search(ln):
                        stale.append((path, i))
            # RR27-09: EMPTY applicability declines too — the stale
            # list scopes the rewrite, and a symbol with zero stale
            # uses scopes nothing: the relation would ride every
            # downstream list as a no-op (the same law as the cap
            # below — applicability scopes, it does not decorate)
            if not stale or len(stale) > MAX_APPLICABILITY_USES:
                continue      # a cap declines, never truncates
            relations.append(EvolutionRelation(
                old=old, new=new, kind=MEMBER_REPLACEMENT,
                owner=owner, evidence=tuple(evidence),
                applicability=tuple(stale)))
    return relations
