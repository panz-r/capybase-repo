"""Cross-commit dependency guardian — a deterministic window-level
check that closes the per-commit blind spot.

Every per-commit validator operates on one replayed commit in isolation. A
window like:

    commit A: renames ``foo`` → ``bar``           (locally valid)
    commit B: calls ``foo`` (the old name)        (locally valid)

replays with both commits passing every per-commit gate — A's rename is a
legitimate local change, B's call is a legitimate local reference — yet the
final rebased branch is broken: ``foo`` no longer exists. Neither commit's
validator sees the other. The existing ``future_obligations`` check only covers
a resolution's OWN defined symbols against future references; it cannot catch a
rename elsewhere in the window.

This module builds a lightweight per-commit DEFINES/USES map across the whole
rebase window and, after the rebase completes, verifies every cross-commit
dependency edge (commit B uses a symbol commit A defines) still resolves in the
final rebased tree — by name OR by a recognized rename (body-fingerprint match).

Pure and deterministic. The orchestrator supplies the per-commit file contents
(via ``git.blob_at``) and the final tree's entities; this module reports
``DependencyBreak`` violations. No LLM is involved — prior work's finding that
this gap is "entirely deterministic, no LLM required".
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Mapping

if TYPE_CHECKING:
    from capybase.adapters.structural import Entity

#: Languages the cross-commit guardian can build a defines/uses map for. Derived
#: from the abstract parser's own family map so the guardian tracks parser
#: coverage by construction — adding a language to the parser automatically
#: extends the guardian here. The guardian is a no-op for other languages
#: (degrades gracefully, like every structural check). Resolved lazily to avoid
#: an import cycle at module load.
_SUPPORTED_LANGUAGES: tuple[str, ...] | None = None
_LANG_BY_EXT: dict[str, str] | None = None


def _ensure_lang_maps() -> None:
    """Populate ``_SUPPORTED_LANGUAGES`` / ``_LANG_BY_EXT`` from the parser.

    Done lazily (first call) rather than at import time so ``cross_commit`` can
    be imported without pulling in the adapter stack, mirroring the lazy
    ``from capybase.adapters import structural`` pattern used throughout this
    module.
    """
    global _SUPPORTED_LANGUAGES, _LANG_BY_EXT
    if _LANG_BY_EXT is not None:
        return
    from capybase.adapters import abstract_parser
    _SUPPORTED_LANGUAGES = tuple(abstract_parser._LANG_FAMILY.keys())
    # The parser's ext→lang map is the source of truth; copy it so the guardian
    # sees every extension the parser recognizes (.go/.java/.js/.ts/.c/.cpp/...).
    _LANG_BY_EXT = dict(abstract_parser._EXT_LANG)


def _language_for_path(path: str) -> str | None:
    """The canonical language for a file path, or None if unsupported.

    Routes through the abstract parser's extension map, so the guardian covers
    every language the grammar-free parser recognizes (Family A + Family B).
    Returns None for unrecognized extensions — callers treat that as "no
    structural signal, skip this file" (the guardian degrades gracefully).

    Also gates on ``detect_family``: text/config formats (markdown, json, yaml,
    toml, shell) are in the consolidated extension map for language-tagging but
    have no structural family, so the guardian skips them — there are no
    definitions to track in a markdown file. Fix #11 made the map the single
    source of truth, which surfaced this distinction.
    """
    _ensure_lang_maps()
    # Route through the canonical detect_language (handles :line:col suffixes
    # in git conflict paths — the same bug that was fixed in conflict_extractor).
    from capybase.conflict_extractor import detect_language
    lang = detect_language(path)
    if lang is None:
        return None
    # Only scan languages the parser can structurally parse (have a family).
    from capybase.adapters import abstract_parser
    if abstract_parser.detect_family(lang, path) is None:
        return None
    return lang


@dataclass(frozen=True)
class CommitSymbols:
    """The defines/uses picture for one replayed commit's touched files.

    ``defines`` is the set of (kind, name) entities the commit's content
    introduces; ``uses`` is the set of bare names the commit references but does
    NOT define itself (a dependency on an earlier commit's definition). Both are
    derived from the commit's post-image file contents (the symbols present after
    the commit applied), scoped to the files it touched — a commit that doesn't
    touch a file doesn't depend on or define symbols there.
    """

    defines: frozenset[tuple[str, str]] = field(default_factory=frozenset)
    uses: frozenset[str] = field(default_factory=frozenset)
    # RR17-10: the PATH-QUALIFIED picture — name-only sets let an
    # unrelated module's same-name definition mask a deletion in the
    # definer's own module. {path: {(kind, name)}}.
    defines_by_path: Mapping[str, frozenset[tuple[str, str]]] = \
        field(default_factory=dict)
    # (path, name) → (kind, body_fingerprint) for each defined entity
    # (RR34-26: pair-keyed — the defines_by_path RR17-10 law). Used by
    # the audit to recognize a CONSISTENT rename: a symbol gone by
    # name but whose body survives under a different name (and whose
    # call sites were updated) is not a missing definition.
    defines_body: Mapping[tuple[str, str], tuple[str, str]] = \
        field(default_factory=dict)


@dataclass(frozen=True)
class DependencyEdge:
    """Commit B references a symbol commit A defines (B depends on A).

    ``symbol`` is the used name; ``definer`` is the commit OID that defines it;
    ``user`` is the commit OID that references it. ``body_fingerprint`` is the
    ``(kind, body_fp)`` of the definer's original definition, used by the audit
    to recognize a consistent rename (the symbol survives under a new name with
    the same body, and the user's call site was updated).
    ``definer_paths`` (RR17-10) are the definer commit's files that defined the
    symbol — the resolution checks the symbol survives THERE first; an
    unrelated module's same-name definition never masks a deletion (a genuine
    MOVE keeps the body and resolves through the rename check). Empty (older
    hand-built edges) falls back to the historical unscoped name check.
    """

    symbol: str
    definer: str
    user: str
    body_fingerprint: tuple[str, str] | None = None
    definer_paths: frozenset[str] = frozenset()


@dataclass(frozen=True)
class DependencyBreak:
    """A cross-commit dependency that the final rebased tree no longer satisfies.

    ``symbol`` is the name the user-commit references; ``definer``/``user`` are
    the two commit OIDs; ``break_type`` is ``missing_definition`` (the symbol is
    gone from the final tree entirely) or ``stale_reference`` (the symbol exists
    only under a renamed name the user-commit didn't adopt).
    """

    symbol: str
    definer: str
    user: str
    break_type: str  # "missing_definition" | "stale_reference"

    def render(self) -> str:
        return (
            f"commit {self.user[:8]} references `{self.symbol}` defined by "
            f"commit {self.definer[:8]}, but the final tree {self.break_type} "
            f"(symbol missing/renamed away)"
        )


def build_commit_symbols(
    files: "dict[str, str]",
    *,
    added_text: "dict[str, str] | None" = None,
    defined_kinds: tuple[str, ...] = ("function", "method", "class"),
) -> CommitSymbols:
    """Build the defines/uses map for one commit's touched files.

    Args:
        files: ``{path: file_text}`` for the files the commit touched (post-image
            contents — what the file looks like AFTER the commit applied). Used
            to derive DEFINES.
        added_text: optional ``{path: only_the_added_lines}`` — the commit's
            actual contribution (its ``+`` lines). When provided, USES is
            computed from these added lines only (a name a commit references in
            content it ADDED is a cross-commit dependency), which is the correct
            signal: a later commit whose post-image re-includes an earlier
            definition should NOT count that name as locally-used. When None,
            USES falls back to the full post-image text (looser; for callers
            without diff access).
        defined_kinds: the entity kinds that count as "definitions" a later
            commit may depend on (functions/methods/classes; fields/config are
            advisory-only and excluded, matching future_obligations' policy).

    Returns a :class:`CommitSymbols`. Defines = entities of the given kinds
    present in the files; uses = bare names referenced in the (added) text that
    are NOT locally defined. Never raises — a parse failure on one file is skipped.
    """
    from capybase.adapters import structural

    defines: set[tuple[str, str]] = set()
    # RR34-26: pair-keyed, matching the dataclass field above
    defines_body: dict[tuple[str, str], tuple[str, str]] = {}
    defines_by_path: dict[str, set[tuple[str, str]]] = {}
    for path, text in files.items():
        lang = _language_for_path(path)
        if lang is None or not structural.is_available(lang):
            continue
        # recursive=True: methods/fields NESTED inside a class must enter
        # ``defines`` (bug #6/BUG C — the guardian's whole point is catching
        # cross-commit method drops, which requires method-level visibility).
        ents = structural.enumerate_entities(text, lang, recursive=True)
        if ents is None:
            continue
        for e in ents:
            if e.kind in defined_kinds:
                defines.add((e.kind, e.name))
                defines_by_path.setdefault(path, set()).add(
                    (e.kind, e.name))
                bf = structural.entity_body_fingerprint(e, "") or ""
                if bf:
                    # RR34-26: keyed by (path, name) — the bare name
                    # made a second file's same-named definition
                    # lose/overwrite the first (rename recognition
                    # compared the wrong twin's body); the
                    # defines_by_path RR17-10 law, two fields up.
                    defines_body.setdefault((path, e.name),
                                            (e.kind, bf))
    # When added_text is provided, USES is computed from the commit's actual
    # contribution (its + lines), and "locally defined" for the subtraction is
    # the names the commit DEFINES in that added content — NOT the full post-image
    # (which re-includes earlier definitions). This is the key correctness point:
    # a later commit re-including an earlier definition and referencing it in new
    # code IS a cross-commit dependency (the new code depends on the earlier def).
    source = added_text if added_text is not None else files
    if added_text is not None:
        locally_defined: set[str] = set()
        for path, text in added_text.items():
            lang = _language_for_path(path)
            if lang is None or not structural.is_available(lang):
                continue
            ents = structural.enumerate_entities(text, lang, recursive=True)
            if ents is None:
                continue
            for e in ents:
                if e.kind in defined_kinds:
                    locally_defined.add(e.name)
    else:
        locally_defined = {name for _k, name in defines}
    uses: set[str] = set()
    for path, text in source.items():
        lang = _language_for_path(path)
        if lang is None or not structural.is_available(lang):
            continue
        for name in structural.referenced_symbols(text, lang):
            if name not in locally_defined:
                uses.add(name)
    return CommitSymbols(
        defines=frozenset(defines), uses=frozenset(uses),
        defines_body=dict(defines_body),
        defines_by_path={k: frozenset(v)
                         for k, v in defines_by_path.items()},
    )


def build_dependency_graph(
    commit_symbols: "dict[str, CommitSymbols]",
    commit_order: "list[str]",
) -> list[DependencyEdge]:
    """Build cross-commit dependency edges from the per-commit defines/uses map.

    An edge A→B (here represented with definer=A, user=B) exists when commit B
    USES a name that commit A DEFINES and A comes BEFORE B in the replay order.
    This captures "B depends on a symbol A introduced." A self-edge (a commit
    using a symbol it defines) is excluded by build_commit_symbols.

    Args:
        commit_symbols: ``{commit_oid: CommitSymbols}`` for each replayed commit.
        commit_order: the commit OIDs oldest-first (replay order), used to direct
            edges earlier→later only (a later commit can't be depended on by an
            earlier one in a linear rebase).

    Returns the dependency edges. OIDs missing from ``commit_symbols`` are
    skipped (the guardian degrades to whatever symbols it could build).
    """
    # Map each defined name → the EARLIEST commit that defines it, plus that
    # definer's (kind, body_fingerprint) for consistent-rename recognition.
    first_definer: dict[str, str] = {}
    first_definer_body: dict[str, tuple[str, str] | None] = {}
    # RR17-10: the definer's own files that define each name — the
    # resolution's home-scope.
    definer_name_paths: dict[str, frozenset[str]] = {}
    position: dict[str, int] = {oid: i for i, oid in enumerate(commit_order)}
    for oid in commit_order:
        syms = commit_symbols.get(oid)
        if syms is None:
            continue
        for _kind, name in syms.defines:
            if name not in first_definer:
                first_definer[name] = oid
                _paths = sorted(
                    path for path, pairs
                    in syms.defines_by_path.items()
                    if any(n == name for _k, n in pairs))
                definer_name_paths[name] = frozenset(_paths)
                # RR34-26: the body from the FIRST path defining the
                # name (deterministic under the pair key)
                first_definer_body[name] = (
                    syms.defines_body.get((_paths[0], name))
                    if _paths else None)
    edges: list[DependencyEdge] = []
    for user in commit_order:
        syms = commit_symbols.get(user)
        if syms is None:
            continue
        for name in syms.uses:
            definer = first_definer.get(name)
            if definer is None or definer == user:
                continue
            # Forward dependency only: the definer must PRECEDE the user in the
            # replay order. An earlier commit using a symbol a later commit
            # defines is not a rebase-introduced dependency (it resolved to a
            # builtin/external at the earlier commit's time, or was already so
            # ordered in the source branch); only "user depends on an EARLIER
            # definer" is a relationship the rebase must preserve.
            if position.get(definer, -1) < position.get(user, -1):
                edges.append(DependencyEdge(
                    symbol=name, definer=definer, user=user,
                    body_fingerprint=first_definer_body.get(name),
                    definer_paths=definer_name_paths.get(
                        name, frozenset()),
                ))
    return edges


def audit_cross_commit_dependencies(
    edges: "list[DependencyEdge]",
    final_tree_entities: "dict[str, list[Entity]]",
    final_tree_text: "dict[str, str] | None" = None,
) -> list[DependencyBreak]:
    """Verify each dependency edge survives in the final rebased tree.

    For each edge (definer defines ``symbol``, user references it), check that
    ``symbol`` is still resolvable in the final rebased tree — present by name in
    ANY file, OR present under a different name that body-matches the original
    definition (a recognized rename). A symbol that's gone entirely is a
    ``missing_definition`` break; one that survives only under a renamed name the
    user-commit didn't adopt is informational (the rename is consistent if the
    user was updated) — reported as ``stale_reference`` only when the name is
    truly absent everywhere.

    Args:
        edges: the cross-commit dependency edges (from build_dependency_graph).
        final_tree_entities: ``{path: [Entity]}`` for the final rebased tree's
            files (the orchestrator enumerates these from the final HEAD).

    Returns the violations. Empty list = every dependency resolves.
    """
    from capybase.adapters import structural

    # Index the final tree: (name, kind) pairs present anywhere, names present
    # anywhere, plus bodies for rename match. The kind matters: a kind-changing
    # refactor at the same name (function→class) is a behavior change for any
    # call site — foo() now constructs an instance instead of calling a function.
    # Indexing name-only would silently treat that as "still defined".
    final_name_kinds: set[tuple[str, str]] = set()
    final_names: set[str] = set()
    final_by_body: dict[tuple[str, str], str] = {}  # (kind, body_fp) → name
    for path, ents in final_tree_entities.items():
        for e in ents:
            final_name_kinds.add((e.name, e.kind))
            final_names.add(e.name)
            bf = structural.entity_body_fingerprint(e, "") or ""
            if bf:
                final_by_body.setdefault((e.kind, bf), e.name)

    # RR15-52: precompute the referenced-symbol index ONCE, over code
    # files in structurally supported languages only — the old edge-loop
    # re-tokenized the WHOLE tree per edge (O(E*F)), and with no
    # is_available gate a markdown/README mention of the old name read
    # as a live reference: a clean rename reported stale_reference.
    referenced_names: set[str] = set()
    if final_tree_text is not None:
        for path, text in final_tree_text.items():
            lang = _language_for_path(path)
            if lang is None or not structural.is_available(lang):
                continue
            referenced_names.update(
                structural.referenced_symbols(text, lang))

    breaks: list[DependencyBreak] = []
    seen: set[tuple[str, str, str]] = set()
    for edge in edges:
        # The original definer's kind (from body_fingerprint); None when the edge
        # has no fingerprint (older call sites). When known, the symbol must
        # survive under the SAME kind — a kind change at the same name is a
        # behavior change, not a resolution.
        edge_kind = edge.body_fingerprint[0] if edge.body_fingerprint else None
        # RR17-10: PATH-QUALIFIED resolution. With definer paths known,
        # the name check is satisfied only by a definition surviving in
        # one of the definer's OWN files — an unrelated module's
        # same-name definition never masks a deletion (the report's
        # render/dashboard case). A genuine MOVE keeps the body and
        # resolves through the rename check below. Pathless edges
        # (older hand-built shapes) keep the historical unscoped check.
        if edge.definer_paths:
            home_alive = False
            for path in edge.definer_paths:
                for e2 in final_tree_entities.get(path, ()):
                    if e2.name != edge.symbol:
                        continue
                    if edge_kind is None or e2.kind == edge_kind:
                        home_alive = True
                        break
                if home_alive:
                    break
            if home_alive:
                continue  # survived in the definer's own module → resolved
        elif edge.symbol in final_names:
            if edge_kind is None or (edge.symbol, edge_kind) in final_name_kinds:
                continue  # still defined by name (and same kind) → resolved
            # Same name, DIFFERENT kind → fall through to the missing/rename
            # check below. The body won't match (different kind), so it reports
            # as missing_definition — the kind change broke the call site.
        key = (edge.symbol, edge.definer, edge.user)
        if key in seen:
            continue
        seen.add(key)
        # Not present by name. Check whether the original definition's BODY
        # survives under a different name (a consistent rename). If it does,
        # the symbol was renamed, not dropped. The rename is COMPLETE (not a
        # break) only if the old name is no longer REFERENCED anywhere in the
        # final tree — a stale reference (the user's call site still uses the
        # old name) is a genuine ``stale_reference`` break. Requires the final
        # tree text; without it, fall through to the conservative report.
        if edge.body_fingerprint and edge.body_fingerprint in final_by_body:
            survivor_name = final_by_body[edge.body_fingerprint]
            if survivor_name == edge.symbol:
                # RR19-44: the body survives under the SAME name — a
                # file relocation, not a rename. The name still resolves
                # everywhere (the path-qualified branch skipped the
                # by-name check above precisely because the definer's
                # home module was expected to hold it), so every
                # reference to it is valid — never stale.
                continue
            if final_tree_text is not None:
                old_name_still_referenced = edge.symbol in referenced_names
                if not old_name_still_referenced:
                    continue  # consistent rename: old name gone, body survives → resolved
                # Stale reference — report as informational, not missing_definition.
                breaks.append(DependencyBreak(
                    symbol=edge.symbol, definer=edge.definer, user=edge.user,
                    break_type="stale_reference",
                ))
                continue
            # No text to check staleness — fall through to the conservative
            # missing_definition report (preserves prior behavior for callers
            # that don't supply final_tree_text).
        breaks.append(DependencyBreak(
            symbol=edge.symbol, definer=edge.definer, user=edge.user,
            break_type="missing_definition",
        ))
    return breaks


# ---------------------------------------------------------------------------
# Intent evolution trace — post-window assurance audit
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class EvolutionStep:
    """One step in an entity's evolution across the rebase window.

    ``commit_oid`` is the commit that touched the entity; ``change`` is the
    entity-level change (body_changed/renamed/signature_changed) relative to the
    PRIOR step; ``body_fingerprint`` is the entity's body content AFTER this
    commit (the post-image), so the chain's last step's fingerprint is what the
    final merged version SHOULD match.
    """

    commit_oid: str
    change: "EntityChange | None"
    body_fingerprint: str


@dataclass(frozen=True)
class EvolutionChain:
    """The ordered evolution of one entity across the commits that touched it.

    ``name`` is the entity's name; ``kind`` is its coarse kind; ``steps`` are
    ordered oldest-first; ``path`` is the defining file. RR-F-42: identity is
    (path, kind, name) — a bare name collides across files (`validate` in
    client.py AND server.py minted fictitious cross-file "evolutions" and
    shadowed final-tree lookups). A mid-window RENAME therefore breaks the
    chain (the entity at the new path starts a fresh single-commit chain):
    a coverage loss only, never a spurious gap — no rename information is
    plumbed to this seam.
    """

    name: str
    kind: str
    steps: list[EvolutionStep] = field(default_factory=list)
    path: str = ""

    @property
    def expected_body_fingerprint(self) -> str:
        """The body fingerprint the final merge SHOULD have — the LAST step's
        post-image (the most recent evolution of the entity in the source branch)."""
        return self.steps[-1].body_fingerprint if self.steps else ""


@dataclass(frozen=True)
class EvolutionGap:
    """A divergence between an entity's expected final evolution and the merge.

    ``name``/``kind``/``path`` identify the entity ((path, kind, name)
    identity — RR-F-42); ``commit_count`` is how many commits
    touched it; ``expected_from_commit`` is the OID of the last commit that
    evolved it; the final merged tree's body fingerprint does NOT match that
    step's — the merge likely reverted to or kept an earlier version.
    """

    name: str
    kind: str
    commit_count: int
    expected_from_commit: str
    actual_body_fingerprint: str
    expected_body_fingerprint: str
    path: str = ""

    def render(self) -> str:
        where = f" in {self.path}" if self.path else ""
        return (
            f"{self.kind} `{self.name}`{where} evolved across {self.commit_count} commit(s); "
            f"final merge does not match the last evolution (from "
            f"{self.expected_from_commit[:8]}) — a step may have been lost or reverted"
        )


def build_evolution_chains(
    per_commit_files: "dict[str, dict[str, str]]",
    commit_order: "list[str]",
    language: str,
) -> "list[EvolutionChain]":
    """Build the per-entity evolution chains across the rebase window.

    For each entity — identified by (path, kind, name), RR-F-42 — that
    appears in ≥2 commits' post-images, the chain is the ordered list of
    commits that defined it, each carrying the entity's body fingerprint
    AFTER that commit. The chain's last step's fingerprint is the expected
    final body the merge should preserve. A mid-window file rename breaks
    the chain at the move (a new path is a new identity): coverage loss
    only, never a spurious gap.

    Args:
        per_commit_files: ``{commit_oid: {path: file_text}}`` for each replayed
            commit's touched files (post-image contents).
        commit_order: the commit OIDs oldest-first (replay order).
        language: the language to enumerate entities in.

    Returns chains of length ≥2 only (single-commit entities don't evolve).
    Empty list when the structural parser is unavailable or no entity spans ≥2 commits.
    Pure; takes pre-fetched contents so it's testable without a repo.
    """
    from capybase.adapters import structural

    if not structural.is_available(language):
        return []
    # For each commit, enumerate entities. RR-F-42: identity is
    # (path, kind, name) — a bare name collides across files within
    # ONE commit (the later file's fingerprint silently overwrote the
    # earlier's) and across commits (client.py:validate chained with
    # server.py:validate into a fictitious evolution).
    per_commit_ents: dict[str, dict[tuple[str, str, str], str]] = {}
    for oid in commit_order:
        files = per_commit_files.get(oid)
        if not files:
            per_commit_ents[oid] = {}
            continue
        ents_map: dict[tuple[str, str, str], str] = {}
        for path, text in files.items():
            if _language_for_path(path) != language:
                continue
            # RR-N-12: the audit path matches RR-F-42's recursive
            # representation — nested methods/struct fields evolve too,
            # and the final-tree side (the orchestrator's evolution
            # audit) must enumerate identically or nested evolutions
            # are invisible to the audit entirely.
            ents = structural.enumerate_entities(
                text, language, recursive=True)
            if ents is None:
                continue
            for e in ents:
                ents_map[(path, e.kind, e.name)] = (
                    structural.entity_body_fingerprint(e, language) or "")
        per_commit_ents[oid] = ents_map

    # Group: (path, kind, name) → [(commit_oid, body_fingerprint)] in order.
    by_entity: dict[tuple[str, str, str], list[tuple[str, str]]] = {}
    for oid in commit_order:
        for (_p, _k, _n), bf in per_commit_ents.get(oid, {}).items():
            by_entity.setdefault((_p, _k, _n), []).append((oid, bf))

    chains: list[EvolutionChain] = []
    for (path, kind, name), hits in by_entity.items():
        if len(hits) < 2:
            continue  # single-commit entity — no evolution to lose
        steps = [
            EvolutionStep(commit_oid=oid, change=None, body_fingerprint=bf)
            for oid, bf in hits
        ]
        chains.append(EvolutionChain(
            name=name, kind=kind, steps=steps, path=path))
    return chains


def audit_evolution(
    chains: "list[EvolutionChain]",
    final_tree_entities: "dict[str, list[Entity]]",
    langs: "dict[str, str] | None" = None,
) -> list[EvolutionGap]:
    """Flag entities whose final merged body diverges from their last evolution.

    For each chain (an entity that evolved across ≥2 commits), the final rebased
    tree's entity with the same name should have the body fingerprint of the
    chain's LAST step (the most recent source-branch evolution). A mismatch
    means the merge kept/reverted to an earlier version — a lost intermediate
    evolution step no per-commit validator sees.

    This is the SOUND version of prior work's evolution check: rather than
    speculatively composing body deltas (which don't compose like arithmetic),
    it verifies the merge matches the LATEST known evolution of the entity. A
    merge that silently drops the last step (the practical bug) is caught; the
    rare case where a merge legitimately revises the body further is flagged for
    review (advisory, not a hard gate).

    Args:
        chains: the evolution chains (from build_evolution_chains).
        final_tree_entities: ``{path: [Entity]}`` for the final rebased tree.

    Returns the gaps. Empty list = every evolved entity matches its last step.
    """
    from capybase.adapters import structural

    # Index the final tree by (path, kind, name) → body fingerprint.
    # RR-F-42: the bare-name setdefault SHADOWED same-named entities in
    # other files (first path won), so a client.py chain compared
    # against server.py's body and flagged fictitious regressions.
    final_by_entity: dict[tuple[str, str, str], str] = {}
    for path, ents in final_tree_entities.items():
        # RF-762/RR38-43: the final side fingerprints with the PATH'S
        # OWN LANGUAGE — the chains fingerprint with it, and an
        # identity comparison must ride the same representation on
        # both sides (S30-80b): "" is a PYTHON-default walker
        # (#-comments only, [ never skipped), so every C# attribute
        # row or Family-A comment lead flagged a FICTITIOUS
        # intent_evolution_gap on an UNCHANGED final tree.
        _lang = (langs or {}).get(path, "")
        for e in ents:
            final_by_entity.setdefault(
                (path, e.kind, e.name),
                structural.entity_body_fingerprint(e, _lang) or ""
            )

    gaps: list[EvolutionGap] = []
    for chain in chains:
        if not chain.steps:
            continue
        last = chain.steps[-1]
        actual = final_by_entity.get((chain.path, chain.kind, chain.name))
        if actual is None:
            continue  # entity gone entirely — the dependency guardian covers that
        if actual == last.body_fingerprint:
            continue  # matches the latest evolution → no gap
        gaps.append(EvolutionGap(
            name=chain.name, kind=chain.kind,
            commit_count=len(chain.steps),
            expected_from_commit=last.commit_oid,
            actual_body_fingerprint=actual,
            expected_body_fingerprint=last.body_fingerprint,
            path=chain.path,
        ))
    return gaps
