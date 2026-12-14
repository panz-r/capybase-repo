"""P32 (S29-235's order): the diagnostic -> impact graph — the repair
arc's attribution layer, deliberately SMALL.

Given a candidate C (its per-file texts), the pristine target T, the
edits that built C, the replay obligations and mapped residuals, and
the NEW ROOT diagnostics from causal validation, build a typed graph:

    nodes: CandidateEdit, obligation, symbol, file, residual, diagnostic
    edges: modified_by (edit->symbol), defines (file->symbol),
           references (file->symbol), includes (file->file),
           diagnostic_mentions (diag->symbol), occurs_in (diag->file),
           mapped_from (residual->file), obligation_affects
           (obligation->edit)

— every edge carrying provenance. NOT a code-property graph: symbol
evidence reuses the structural adapter's entity enumeration and
reference extraction; includes are line-parsed. The one query that
matters for the repair arc: for a diagnostic, WHICH candidate edits
most likely caused it, and WHY (the provenance chain).

The draft's duckdb-0100 chain, as the graph sees it:

    diagnostic MENTIONS DatabaseManager / HasDefaultDatabase /
      (the suggested) GetDefaultDatabase
    manager file DEFINES DatabaseManager + GetDefaultDatabase
    the edit MODIFIES that definition
    the diagnostic's file INCLUDES/IMPORTS the manager file
    => the manager edit is attributed, with every hop named.
"""

from __future__ import annotations

from collections import deque
import difflib
import re
from dataclasses import dataclass, field

#: Node kinds (the draft's node vocabulary).
NODE_EDIT = "edit"
NODE_OBLIGATION = "obligation"
NODE_SYMBOL = "symbol"
NODE_FILE = "file"
NODE_RESIDUAL = "residual"
NODE_DIAGNOSTIC = "diagnostic"

#: Edge kinds — the draft's list verbatim.
EDGE_MODIFIED_BY = "modified_by"          # edit -> symbol
EDGE_DEFINES = "defines"                  # file -> symbol
EDGE_REFERENCES = "references"            # file -> symbol
EDGE_INCLUDES = "includes"                # file -> file
EDGE_DIAGNOSTIC_MENTIONS = "diagnostic_mentions"   # diagnostic -> symbol
EDGE_OCCURS_IN = "occurs_in"              # diagnostic -> file
EDGE_MAPPED_FROM = "mapped_from"          # residual -> file
EDGE_OBLIGATION_AFFECTS = "obligation_affects"     # obligation -> edit


@dataclass(frozen=True)
class CandidateEdit:
    """One addressable change the candidate construction made (R1).

    ``span`` is the 1-based INCLUSIVE line range in the CANDIDATE file
    (marker_span's convention elsewhere is 0-based; the edit's is
    documented here and converted at the one place it matters — the
    entity-overlap check). ``provenance`` names the mechanism that made
    the edit (patch_map_transport, resolver, structural, ...);
    ``obligation_ids`` links the edit back to the replay obligations it
    implements.
    """

    id: str
    file: str
    span: tuple[int, int]
    before: str
    after: str
    provenance: str = ""
    obligation_ids: tuple[str, ...] = ()


#: P65: the expansion TIERS. Tier 0 is the attribution spine
#: (diagnostics -> edits -> obligations); Tier 1 adds symbol
#: definitions and references; Tier 2 adds include/import edges and
#: compile_commands relations; Tier 3 is language-aware information —
#: the frontier (AST-derived edges are future work); its constant
#: arrives with the first edge that carries it.
#: NOT a full code-property graph: the dependency-aware clustering
#: and context selection are the adopted ideas. THE PROVENANCE
#: CONVENTION (P32's, formalized): every edge carries (kind,
#: provenance, tier) — the provenance names the mechanism that
#: justified the edge, the tier names the expansion round that
#: created it.
TIER_SPINE = 0
TIER_SYMBOLS = 1
TIER_INCLUDES = 2


@dataclass(frozen=True)
class Node:
    kind: str
    key: str


@dataclass(frozen=True)
class Edge:
    kind: str
    src: Node
    dst: Node
    provenance: str = ""
    tier: int = TIER_SPINE


#: extension → language, filled lazily from the abstract parser's map.
_LANG_FOR_EXT: dict | None = None


def _ensure_lang_for_ext() -> dict:
    """Populate ``_LANG_FOR_EXT`` from the parser's extension map.

    Done lazily (first call) rather than at import time so
    ``repair_graph`` imports without pulling in the adapter stack. The
    hand table this replaces was already behind the catalog —
    ``.mjs``/``.cjs``/``.jsx``/``.tsx``/``.hh`` read as "text", so those
    files got no entity, reference or include edge in the repair arc —
    while the parser's map makes the arc track parser coverage by
    construction.
    """
    global _LANG_FOR_EXT
    if _LANG_FOR_EXT is None:
        from capybase.adapters import abstract_parser
        _LANG_FOR_EXT = dict(abstract_parser._EXT_LANG)
    return _LANG_FOR_EXT


_INCLUDE_RES = {
    # C/C++: #include "util.h" (quoted — the project-internal form)
    "c": re.compile(r'^\s*#\s*include\s+"([^"]+)"'),
    "cpp": re.compile(r'^\s*#\s*include\s+"([^"]+)"'),
    # python: import x / from x import y
    "python": re.compile(r'^\s*(?:from\s+([\w.]+)\s+import|import\s+([\w.]+))'),
    # rust: use crate::x / mod x;
    "rust": re.compile(r'^\s*(?:use\s+(?:crate::)?([\w:]+)|mod\s+([\w]+))'),
}

_IDENT_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def language_for(path: str) -> str:
    from pathlib import PurePosixPath

    return _ensure_lang_for_ext().get(
        PurePosixPath(path).suffix.lower(), "text")


def diagnostic_node_key(i: int, d) -> str:
    """The diagnostic node's key — ONE spelling for the producer below
    and the orchestrator's cluster lookups, which must agree byte for
    byte: a miss returns None from extract_repair_cluster and the
    causal loop declines "no repair application" on every round."""
    return f"D{i}:{(d.path or '?')}:{(d.symbol or '')[:40]}"


def _entities(text: str, language: str):
    """The file's coarse definitions (Entity list or None). Reuses the
    structural adapter's enumeration — deliberately not a new parser."""
    try:
        from capybase.adapters import structural
    except Exception:  # noqa: BLE001 — degrade to no DEFINES edges
        return None
    try:
        return structural.enumerate_entities(text, language, recursive=True) \
            or []
    except Exception:  # noqa: BLE001
        return None


def _references(text: str, language: str) -> list[str]:
    try:
        from capybase.adapters import structural
        return structural.referenced_symbols(text, language)
    except Exception:  # noqa: BLE001
        return []


def _resolve_include(target: str, files: set[str]) -> str | None:
    """Map an include/import/use target onto a known file path (basename
    tolerant — an include may be relative). None when it names nothing
    in the file set."""
    if target in files:
        return target
    base = target.replace(".", "/")
    for suffix in (".py", ".rs", ".h", ".c", ".hpp", ".cpp"):
        cand = base + suffix
        if cand in files:
            return cand
    import os

    stem = os.path.basename(target.replace("::", "/"))
    # RR20-80: same-stem files in different dirs (src/utils.py vs
    # tests/utils.py) made this fallback hash-seed dependent — the
    # raw set iteration decided which file an import linked to, and
    # the graph topology diverged across runs (probed: PYTHONHASHSEED
    # 0 vs 1 resolved the same target to two different files). The
    # lexicographically-first match is now the deterministic winner.
    for f in sorted(files):
        if os.path.basename(f).rsplit(".", 1)[0] == stem.rsplit(".", 1)[0]:
            if f.endswith((".h", ".hpp")) or stem in f:
                return f
    return None


def edits_from_diffs(target_texts: dict[str, str],
                     candidate_texts: dict[str, str],
                     *, provenance: str = "candidate_diff",
                     obligation_ids_for=None) -> list[CandidateEdit]:
    """Derive CandidateEdits from T->C text diffs (one per hunk).

    ``obligation_ids_for(path)`` optionally maps an edited path to the
    replay obligation ids it implements.
    """
    out: list[CandidateEdit] = []
    for path in sorted(set(target_texts) | set(candidate_texts)):
        if path not in candidate_texts:
            # absent means unreadable (the causal round's reader omits
            # a path it could not read): no candidate text, no edit.
            # "" keeps meaning deleted — an empty ENTRY still derives
            # the whole-file deletion the modify/delete resolution's
            # diff honestly states.
            continue
        # RR39-51: the physical axis — the span consumers
        # (modified_by's overlap leg, the snippet windows) speak
        # split("\n") per RR37-34's contract, and splitlines also
        # breaks at \f/\v/U+2028: every span past an exotic
        # separator shifted and the strongest attribution component
        # could attach to the wrong edit.
        _t_raw = target_texts.get(path) or ""
        _c_raw = candidate_texts.get(path)
        t = _t_raw.split("\n")
        c = _c_raw.split("\n")
        # RR39-51 carry: the phantom cell AFTER a final terminator is
        # not a line git numbers — kept, the matcher minted a tail
        # INSERT edit at a nonexistent line (an empty before/after
        # edit riding a real deletion's diff). Real-line indices are
        # identical with or without the cell, so the consumer
        # alignment RR39-51 built is untouched.
        if _t_raw.endswith("\n"):
            t.pop()
        if _c_raw.endswith("\n"):
            c.pop()
        sm = difflib.SequenceMatcher(None, t, c, autojunk=False)
        for tag, i1, i2, j1, j2 in sm.get_opcodes():
            if tag == "equal":
                continue
            # RR39-75 CALIBRATED against RR24-80's pinned law: a pure
            # deletion's span names the SURVIVOR line (the anchor
            # doctrine), and the modified_by overlap test's
            # strict-inside form (es < lo <= ee) already prevents the
            # false attribution onto the untouched neighbor — the
            # empty-slot reanchor would break both. The span stands.
            span = (j1 + 1, max(j1 + 1, j2))  # 1-based inclusive in C
            out.append(CandidateEdit(
                id=f"{path}:{span[0]}-{span[1]}", file=path, span=span,
                before="\n".join(t[i1:i2]), after="\n".join(c[j1:j2]),
                provenance=provenance,
                obligation_ids=tuple((obligation_ids_for or (lambda p: ()))(path))))
    return out


class RepairGraph:
    """The deliberately-small typed graph plus the attribution query."""

    def __init__(self):
        self.nodes: dict[tuple[str, str], Node] = {}
        self.edges: list[Edge] = []
        self._by_kind: dict[str, set[str]] = {}
        self._out: dict[Node, list[Edge]] = {}
        self._in: dict[Node, list[Edge]] = {}
        self._defined: dict[str, set[str]] = {}   # file -> symbols (C+T)
        self._defined_c: dict[str, set[str]] = {}  # file -> symbols (C only)
        self._referenced: dict[str, set[str]] = {}
        self._includes: dict[str, set[str]] = {}  # file -> files it includes
        self._included_by: dict[str, set[str]] = {}  # file -> its includers
        self._edit_meta: dict[str, CandidateEdit] = {}
        # P65: how far the lazy expansion has gone; Tier 2 builds on
        # demand from the pending inputs (the file set + texts + any
        # compile-units map)
        self.expanded_tier: int = TIER_SYMBOLS
        self._tier2_pending: tuple[set[str], dict[str, str],
                                   dict[str, str] | None] | None = None
        # RR37-36: a LIST per (file, name) — same-named entities of
        # different classes are distinct; a single-valued map (under any
        # key) collapsed them onto the first in file order and the
        # cluster showed the model the WRONG body. [(side, kind, span)],
        # the candidate side first, the target's tagged beside it.
        self._entity_spans: dict[
            tuple[str, str],
            list[tuple[str, str, tuple[int, int]]]] = {}

    def _span_for(self, path: str, sym: str,
                  side: str = "candidate") -> "tuple[int, int] | None":
        """RR37-36: the FIRST span of a possibly-multi entity, on the
        asked side (candidate by default). The candidate default falls
        back to a target-only name's recorded span (the cluster
        snippet's existing law); the target ask answers None for a name
        the target does not define — a span from the other side would
        slice the text at lines it does not describe."""
        lst = self._entity_spans.get((path, sym)) or []
        for s, _k, sp in lst:
            if s == side:
                return sp
        if side == "target":
            return None
        return lst[0][2] if lst else None

    # -- construction -----------------------------------------------------

    def add_node(self, kind: str, key: str) -> Node:
        n = Node(kind, key)
        self.nodes.setdefault((kind, key), n)
        self._by_kind.setdefault(kind, set()).add(key)
        return n

    def add_edge(self, kind: str, src: Node, dst: Node,
                 provenance: str = "", tier: int = TIER_SPINE) -> Edge:
        e = Edge(kind, src, dst, provenance, tier)
        self.edges.append(e)
        self._out.setdefault(src, []).append(e)
        self._in.setdefault(dst, []).append(e)
        return e

    def edges_of(self, kind: str) -> list[Edge]:
        return [e for e in self.edges if e.kind == kind]

    # -- queries ----------------------------------------------------------

    def files_defining(self, symbol: str) -> set[str]:
        return {f for f, syms in self._defined.items() if symbol in syms}

    def files_defining_in_candidate(self, symbol: str) -> set[str]:
        """C-side only — distinguishes 'the suggested symbol EXISTS in
        the candidate' from target-side definitions (the substitution
        guard: the replacement must be real in the code being repaired)."""
        return {f for f, syms in self._defined_c.items()
                if symbol in syms}

    def files_including(self, path: str,
                        max_depth: int | None = None, *,
                        expand: bool = True) -> set[str]:
        """Files that (transitively) include ``path`` — the walk goes
        UP the include chain via the reverse map (who includes each
        includer). ``max_depth`` bounds the chain length (BFS depth);
        None walks the whole chain. Always node-bounded so a wide
        include graph cannot become a repository crawl.

        RR16-59: JIT-expands a pending Tier-2 — this query IS the
        include tier's read path (attribution routes through it),
        and in lazy mode the reverse map was permanently empty, so
        include-based causal attribution failed on 100% of lazy
        builds. ``expand=False`` is the CONSTRAINED-tier contract
        (the never-pays-the-include-walk pin): a Tier-1 extraction
        reads no include links — a lazy graph honestly reports none,
        and the spine's designed escalation (unconstrained ->
        ensure_include_tier -> re-extract) is what pays the walk.
        And the walk is a true BFS (deque popleft): the old
        list.pop() LIFO walked one deep chain first, and the 64-node
        bound could bite before the depth-1 sibling includers were
        ever visited."""
        if expand:
            self.ensure_include_tier()
        seen: set[str] = set()
        frontier = deque([(path, 0)])
        while frontier:
            f, d = frontier.popleft()
            for up in self._included_by.get(f, ()):
                if up in seen:
                    continue
                if max_depth is not None and d + 1 > max_depth:
                    continue
                seen.add(up)
                frontier.append((up, d + 1))
            if len(seen) > 64:  # a bounded walk, not a repo crawl
                break
        return seen

    # -- P65: the lazy Tier-2 expansion -----------------------------------

    def _build_include_tier(self, files: set[str],
                            candidate_texts: dict[str, str]) -> None:
        """The include/import edges (Tier 2) — the same scan
        build_repair_graph has always run, callable on demand."""
        for f in sorted(files):
            text = candidate_texts.get(f) or ""
            lang = language_for(f)
            inc_re = _INCLUDE_RES.get(lang)
            if inc_re is None:
                continue
            for ln in text.splitlines():
                m = inc_re.match(ln)
                if not m:
                    continue
                target = next(gr for gr in m.groups() if gr) \
                    if m.groups() else None
                if not target:
                    continue
                resolved = _resolve_include(target, files)
                if resolved and resolved != f:
                    self._includes.setdefault(f, set()).add(resolved)
                    self._included_by.setdefault(resolved, set()).add(f)
                    self.add_edge(
                        EDGE_INCLUDES, self.nodes[(NODE_FILE, f)],
                        self.nodes[(NODE_FILE, resolved)],
                        provenance=ln.strip()[:80],
                        tier=TIER_INCLUDES)
        self.expanded_tier = TIER_INCLUDES

    def _build_compile_units(self, compile_units: dict[str, str]) -> None:
        """Tier 2's compile_commands relations: header -> translation
        unit edges (derived upstream from a compile_commands index)."""
        for header, tu in sorted(compile_units.items()):
            if (NODE_FILE, header) not in self.nodes or \
                    (NODE_FILE, tu) not in self.nodes:
                continue
            self.add_edge(
                "compiles_in", self.nodes[(NODE_FILE, header)],
                self.nodes[(NODE_FILE, tu)],
                provenance="tier2: compile_commands unit",
                tier=TIER_INCLUDES)
            # RR24-80: the walk's indexes — the edge alone was
            # decorative (files_including and attribution route
            # through _included_by, never through the edge list),
            # so a supplied compile_units map changed NOTHING.
            self._included_by.setdefault(header, set()).add(tu)
            self._includes.setdefault(tu, set()).add(header)

    def ensure_include_tier(self) -> None:
        """P65: expand to Tier 2 on demand — a no-op once expanded
        (the expansion is monotone and cached on the graph)."""
        if self.expanded_tier >= TIER_INCLUDES:
            return
        pending = self._tier2_pending
        if pending is not None:
            self._build_include_tier(pending[0], pending[1])
            if pending[2]:
                self._build_compile_units(pending[2])
            self._tier2_pending = None
        self.expanded_tier = TIER_INCLUDES

    def symbols_modified_by(self, edit_key: str) -> set[str]:
        n = self.nodes.get((NODE_EDIT, edit_key))
        if n is None:
            return set()
        return {e.dst.key for e in self._out.get(n, [])
                if e.kind == EDGE_MODIFIED_BY}

    def obligations_for(self, edit_key: str) -> list[str]:
        n = self.nodes.get((NODE_EDIT, edit_key))
        if n is None:
            return []
        return [e.src.key for e in self._in.get(n, [])
                if e.kind == EDGE_OBLIGATION_AFFECTS]

    def symbols_mentioned_by(self, diag_key: str) -> set[str]:
        n = self.nodes.get((NODE_DIAGNOSTIC, diag_key))
        if n is None:
            return set()
        return {e.dst.key for e in self._out.get(n, [])
                if e.kind == EDGE_DIAGNOSTIC_MENTIONS}

    def attribute(self, diag_key: str) -> list:
        """R1's question: which candidate edits most likely caused this
        diagnostic, and why. Returns Attributions ranked by evidence
        strength — every score component names its edges, and lexical
        coincidence alone (the same symbol text in an unrelated file)
        never outranks definition/reference/include evidence."""
        diag = self.nodes.get((NODE_DIAGNOSTIC, diag_key))
        if diag is None:
            return []
        mentioned = self.symbols_mentioned_by(diag_key)
        occurs = {e.dst.key for e in self._out.get(diag, [])
                  if e.kind == EDGE_OCCURS_IN}
        attributions = []
        for edit_key in sorted(self._by_kind.get(NODE_EDIT, ())):
            edit = self._edit_meta.get(edit_key)
            efile = edit.file if edit is not None else None
            reasons: list[str] = []
            score = 0
            modified = self.symbols_modified_by(edit_key)
            direct = modified & mentioned
            if direct:
                score += 4
                reasons.append(
                    f"edit MODIFIES {', '.join(sorted(direct))}; "
                    f"diagnostic MENTIONS {', '.join(sorted(direct))}")
            defines = set()
            for sym in mentioned:
                if efile in self.files_defining(sym):
                    defines.add(sym)
            if defines:
                score += 3
                reasons.append(
                    f"{efile} DEFINES {', '.join(sorted(defines))}; "
                    f"diagnostic MENTIONS {', '.join(sorted(defines))}")
            if occurs and efile in occurs:
                score += 2
                reasons.append(f"diagnostic OCCURS_IN {efile}; edit is there")
            # RR16-59 + the tier contract: attribution reads include
            # links ONLY at the tier the graph is AT (expand=False) —
            # a constrained Tier-1 run never pays the include walk
            # (the never-pays pin); the spine's unconstrained
            # escalation (ensure_include_tier, then re-attribute) is
            # what materializes the links and earns the +2.
            include_link = bool(occurs & self.files_including(
                efile, expand=False)) if efile else False
            if include_link:
                score += 2
                reasons.append(
                    f"diagnostic's file INCLUDES {efile}")
            refs = set()
            for sym in mentioned:
                if efile and sym in self._referenced.get(efile, ()):  # noqa: SIM118
                    refs.add(sym)
            if refs and not direct:
                score += 1
                reasons.append(
                    f"{efile} REFERENCES {', '.join(sorted(refs))}")
            if reasons:
                attributions.append(
                    Attribution(edit=edit_key, score=score, reasons=reasons))
        attributions.sort(key=lambda a: (-a.score, a.edit))
        return attributions

    def _index_edit_meta(self, edits: list[CandidateEdit]) -> None:
        self._edit_meta.update({e.id: e for e in edits})


@dataclass(frozen=True)
class Attribution:
    edit: str
    score: int
    reasons: list[str] = field(default_factory=list)


def build_repair_graph(*, candidate_texts: dict[str, str],
                       target_texts: dict[str, str] | None = None,
                       edits: list[CandidateEdit],
                       obligations=(),
                       residuals=(),
                       new_diagnostics: list = (),
                       max_tier: int = TIER_INCLUDES,
                       compile_units: dict[str, str] | None = None,
                       ) -> RepairGraph:
    """Assemble the graph from the candidate's own evidence.

    ``obligations`` are duck-typed (``id``/``path``); ``residuals`` are
    duck-typed (``change_id``/``path``); ``new_diagnostics`` are
    causal_validation Diagnostics (ROOT causes preferred — the caller
    passes ``delta.root_new_diagnostics``).

    P65: ``max_tier`` bounds the eager expansion. The default builds
    every tier (today's behavior); ``max_tier=TIER_SYMBOLS`` builds
    the spine + symbol tiers and STASHES the Tier-2 inputs — the
    include/import edges are then built on demand by
    :meth:`RepairGraph.ensure_include_tier`, so a constrained repair
    problem never pays the include walk. ``compile_units`` maps
    header path -> translation-unit path (derivable from a
    compile_commands index); each pair becomes a Tier-2 COMPILES_IN
    edge when provided.
    """
    g = RepairGraph()
    g._index_edit_meta(edits)
    files = set(candidate_texts) | set(target_texts or {})
    for f in sorted(files):          # pass 1: every node exists before
        g.add_node(NODE_FILE, f)     # any edge references it
    for f in sorted(files):          # pass 2: per-file evidence
        # (P65: the include/import scan lives in _build_include_tier —
        # eager when max_tier allows, stashed for on-demand otherwise)
        text = candidate_texts.get(f) or ""
        lang = language_for(f)
        g._defined[f] = set()
        g._referenced[f] = set(_references(text, lang))
        g._defined_c[f] = set()
        for ent in (_entities(text, lang) or []):
            g._defined[f].add(ent.name)
            g._defined_c[f].add(ent.name)
            # RR37-36: the entity's IDENTITY keys the span — (file,
            # name) collapsed same-named methods of different classes
            # onto the first, and the cluster showed the model the WRONG
            # body
            g._entity_spans.setdefault(
                (f, ent.name), []).append(
                ("candidate", ent.kind, ent.span))
            g.add_edge(EDGE_DEFINES, g.nodes[(NODE_FILE, f)],
                       g.add_node(NODE_SYMBOL, ent.name),
                       provenance=f"{ent.kind} {ent.name} @{ent.span}",
                       tier=TIER_SYMBOLS)
        # T-side definitions: the rename story needs them — a missing
        # symbol's definition site is exactly where the change happened.
        # Provenance marks the side; ``_defined`` is the union (the graph
        # explains CAUSALITY across T and C, not just C's final state).
        ttext = (target_texts or {}).get(f)
        if ttext is not None and ttext != text:
            for ent in (_entities(ttext, lang) or []):
                # the target side rides TAGGED beside the candidate's:
                # the prompt's target examples slice the target text and
                # must ask for the target's own span (an edit above the
                # definition moves the two sides' line numbers apart)
                g._entity_spans.setdefault(
                    (f, ent.name), []).append(
                    ("target", ent.kind, ent.span))
                if ent.name in g._defined[f]:
                    continue
                g._defined[f].add(ent.name)
                g.add_edge(EDGE_DEFINES, g.nodes[(NODE_FILE, f)],
                           g.add_node(NODE_SYMBOL, ent.name),
                           provenance=f"target-only: {ent.kind} {ent.name} "
                                      f"@{ent.span}",
                           tier=TIER_SYMBOLS)
    # every symbol in the graph (defined anywhere) — the mention filter
    all_symbols = set(g._by_kind.get(NODE_SYMBOL, set()))
    for f, refs in g._referenced.items():
        for sym in refs:
            if sym in all_symbols:
                g.add_edge(EDGE_REFERENCES, g.nodes[(NODE_FILE, f)],
                           g.nodes[(NODE_SYMBOL, sym)],
                           provenance=f"referenced in {f}",
                           tier=TIER_SYMBOLS)
    for e in edits:
        en = g.add_node(NODE_EDIT, e.id)
        # modified_by: (a) a C-entity whose (0-based inclusive) span
        # overlaps the edit's (1-based inclusive) span, or (b) a
        # target-side entity NAMED in the edit's before-text (the edit
        # removed or rewrote that definition — the rename shape).
        lang = language_for(e.file)
        lo, hi = e.span[0] - 1, e.span[1] - 1
        # RR24-80: a PURE DELETION's span names the SURVIVOR line
        # (RR19-41's anchor doctrine) — the deletion point sits
        # strictly BEFORE it, and the entity at that line was NOT
        # modified unless the deletion landed strictly INSIDE it
        # (es < lo <= ee); the plain overlap test marked the
        # untouched neighbor (deleting dead() flagged bar()).
        is_pure_deletion = (bool(getattr(e, "before", None))
                            and not getattr(e, "after", None))
        for ent in (_entities(candidate_texts.get(e.file) or "", lang) or []):
            es, ee = ent.span
            hit = (es < lo <= ee) if is_pure_deletion \
                else (es <= hi and ee >= lo)
            if hit:
                g.add_edge(EDGE_MODIFIED_BY, en,
                           g.add_node(NODE_SYMBOL, ent.name),
                           provenance=f"{ent.kind} {ent.name} @{ent.span}")
        ttext = (target_texts or {}).get(e.file)
        if ttext is not None:
            for ent in (_entities(ttext, lang) or []):
                if re.search(rf"\b{re.escape(ent.name)}\b", e.before or ""):
                    g.add_edge(
                        EDGE_MODIFIED_BY, en,
                        g.add_node(NODE_SYMBOL, ent.name),
                        provenance=f"target entity named in the edit's "
                                   f"before-text: {ent.name}")
        for ob in e.obligation_ids:
            g.add_edge(EDGE_OBLIGATION_AFFECTS,
                       g.add_node(NODE_OBLIGATION, ob), en,
                       provenance=f"{e.id} implements {ob}")
    for ob in obligations:
        key = str(getattr(ob, "id", ob))
        on = g.add_node(NODE_OBLIGATION, key)
        path = getattr(ob, "path", None)
        if path and (NODE_FILE, path) in g.nodes:
            g.add_edge(EDGE_OBLIGATION_AFFECTS, on,
                       g.nodes[(NODE_FILE, path)],
                       provenance=f"obligation on {path}")
    for res in residuals:
        key = str(getattr(res, "change_id", res))
        rn = g.add_node(NODE_RESIDUAL, key)
        path = getattr(res, "path", None)
        if path and (NODE_FILE, path) in g.nodes:
            g.add_edge(EDGE_MAPPED_FROM, rn, g.nodes[(NODE_FILE, path)],
                       provenance=f"residual mapped to {path}")
    for i, d in enumerate(new_diagnostics):
        key = diagnostic_node_key(i, d)
        dn = g.add_node(NODE_DIAGNOSTIC, key)
        if d.path and (NODE_FILE, d.path) in g.nodes:
            g.add_edge(EDGE_OCCURS_IN, dn, g.nodes[(NODE_FILE, d.path)],
                       provenance=render_short(d))
        for sym in _mentioned_symbols(d, all_symbols):
            g.add_edge(EDGE_DIAGNOSTIC_MENTIONS, dn,
                       g.add_node(NODE_SYMBOL, sym),
                       provenance=f"mentioned in: {d.message[:60]}")
    if max_tier >= TIER_INCLUDES:
        g._build_include_tier(files, candidate_texts)
        if compile_units:
            g._build_compile_units(compile_units)
    else:
        g._tier2_pending = (files, candidate_texts, compile_units)
    return g


def _mentioned_symbols(d, all_symbols: set[str]) -> set[str]:
    """The diagnostic's own ``symbol`` ALWAYS counts as a mention (the
    tool NAMED that entity — authoritative even when the symbol is gone
    from C, which is exactly the rename story). Message-identifier
    tokens only count when the graph can back them (defined somewhere),
    so prose never manufactures evidence."""
    out = set()
    if d.symbol:
        out.add(d.symbol)  # tool-named: authoritative even if gone from C
    for tok in _IDENT_RE.findall(d.message or ""):
        if tok in all_symbols:
            out.add(tok)
    return out


def render_short(d) -> str:
    return f"{d.path or '?'}:{d.line or '?'}: {(d.message or '')[:60]}"


# ---------------------------------------------------------------------------
# P33 (S29-235's order): bounded RepairCluster extraction — from a ROOT
# diagnostic, a SMALL problem with every file's presence explained.
# ---------------------------------------------------------------------------

#: Cluster selection defaults (the draft's "cap aggressively": the point
#: is a problem SMALLER than the merge originally was).
DEFAULT_MAX_FILES = 6
DEFAULT_CONTEXT_BUDGET = 12_000
DEFAULT_MAX_DISTANCE = 2
_SNIPPET_CONTEXT_LINES = 3


@dataclass(frozen=True)
class ClusterFile:
    """One file's membership in the cluster — with its WHY (the edge
    provenance that justified inclusion) and its selected snippet."""

    path: str
    why: tuple[str, ...]
    snippet: str


@dataclass
class RepairCluster:
    diagnostic: str
    symbols: tuple[str, ...]             # the mentioned symbols involved
    edits: tuple[CandidateEdit, ...]     # likely-causing, ranked
    obligations: tuple[str, ...]
    residuals: tuple[str, ...]
    files: tuple[ClusterFile, ...]       # capped; every entry justified
    context_chars: int                   # the budget actually spent
    capped: bool                         # True if any cap truncated

    @property
    def file_paths(self) -> tuple[str, ...]:
        return tuple(f.path for f in self.files)


def _merge_spans(spans) -> list[tuple[int, int]]:
    out: list[tuple[int, int]] = []
    for s, e in sorted(spans):
        if out and s <= out[-1][1] + _SNIPPET_CONTEXT_LINES:
            out[-1] = (out[-1][0], max(out[-1][1], e))
        else:
            out.append((s, e))
    return out


def extract_repair_cluster(
    g: RepairGraph, diag_key: str,
    *, candidate_texts: dict[str, str],
    max_files: int = DEFAULT_MAX_FILES,
    context_budget: int = DEFAULT_CONTEXT_BUDGET,
    max_distance: int = DEFAULT_MAX_DISTANCE,
) -> RepairCluster | None:
    """Walk from a ROOT diagnostic toward changed entities and
    unresolved obligations; return the bounded cluster.

    Priority (the repair needs the failure site AND the change site):
    1. the diagnostic's own file (OCCURS_IN);
    2. the files of the top attributed edits (rank order);
    3. other definition sites of mentioned symbols (include-distance
       <= max_distance from the diagnostic's file);
    Lexical coincidence (a file that merely references a mentioned
    symbol, with no definition, edit, or include path) never enters
    while a cap holds. Snippets: the relevant entity spans + edit
    spans with context lines, truncated to the budget in priority
    order.
    """
    diag = g.nodes.get((NODE_DIAGNOSTIC, diag_key))
    if diag is None:
        return None
    mentioned = g.symbols_mentioned_by(diag_key)
    occurs = [e.dst.key for e in g._out.get(diag, [])
              if e.kind == EDGE_OCCURS_IN]
    attributions = g.attribute(diag_key)
    ranked_edits = [g._edit_meta[a.edit] for a in attributions
                    if a.edit in g._edit_meta]

    order: list[str] = []
    why: dict[str, list[str]] = {}
    capped = False

    def _include(path: str, reason: str) -> None:
        if path not in why:
            why[path] = []
            order.append(path)
        if reason not in why[path]:
            why[path].append(reason)

    for f in occurs:
        _include(f, f"diagnostic OCCURS_IN {f}")
    for a in attributions:
        edit = g._edit_meta.get(a.edit)
        if edit is None:
            continue
        for reason in a.reasons:
            _include(edit.file, f"attributed edit {a.edit}: {reason}")
    for sym in sorted(mentioned):
        for f in sorted(g.files_defining(sym)):
            within = bool(set(occurs) & g.files_including(
                f, max_depth=max_distance,
                expand=False)) or f in occurs
            if within or any(e.file == f for e in ranked_edits):
                _include(f, f"DEFINES {sym} (within include distance "
                          f"<= {max_distance})")
            else:
                capped = True  # a definition site outside the distance cap

    # apply the file cap in priority order
    if len(order) > max_files:
        capped = True
        order = order[:max_files]

    obligations: list[str] = []
    for e in ranked_edits:
        for ob in g.obligations_for(e.id):
            if ob not in obligations:
                obligations.append(ob)
    residuals = [e.src.key for e in g.edges if e.kind == EDGE_MAPPED_FROM
                 and e.dst.key in order]

    budget_left = context_budget
    files: list[ClusterFile] = []
    for path in order:
        text = candidate_texts.get(path) or ""
        lines = text.split("\n")   # RR37-34: the ladder's line space
        spans = []
        for sym in mentioned:
            sp = g._span_for(path, sym)
            if sp is not None:
                spans.append(sp)
        for e in ranked_edits:
            if e.file == path:
                spans.append((e.span[0] - 1, e.span[1] - 1))
        regions = _merge_spans(spans) or [(0, min(len(lines) - 1,
                                                  2 * _SNIPPET_CONTEXT_LINES))]
        snippet_lines: list[str] = []
        for s, ee in regions:
            lo = max(0, s - _SNIPPET_CONTEXT_LINES)
            hi = min(len(lines) - 1, ee + _SNIPPET_CONTEXT_LINES)
            snippet_lines.extend(
                f"{i + 1:5d}: {lines[i]}" for i in range(lo, hi + 1))
        snippet = "\n".join(snippet_lines)
        if len(snippet) > budget_left:
            snippet = snippet[:max(0, budget_left)]
            capped = True
        budget_left -= len(snippet)
        files.append(ClusterFile(path=path, why=tuple(why[path]),
                                 snippet=snippet))
    return RepairCluster(
        diagnostic=diag_key, symbols=tuple(sorted(mentioned)),
        # RR39-52: the edits cap sets the flag too — the field's own
        # contract ("True if any cap truncated"); the other caps set
        # it, this one truncated silently and the census signal lied.
        capped=capped or len(ranked_edits) > max_files,
        edits=tuple(ranked_edits[:max_files]),
        obligations=tuple(obligations), residuals=tuple(residuals),
        files=tuple(files),
        context_chars=context_budget - max(0, budget_left),)
