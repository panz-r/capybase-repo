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


_LANG_FOR_EXT = {
    ".py": "python", ".rs": "rust", ".c": "c", ".h": "c",
    ".cpp": "cpp", ".hpp": "cpp", ".cc": "cpp", ".cxx": "cpp",
    ".go": "go", ".js": "javascript", ".ts": "typescript",
}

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

    return _LANG_FOR_EXT.get(PurePosixPath(path).suffix.lower(), "text")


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
    for f in files:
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
        t = (target_texts.get(path) or "").splitlines()
        c = (candidate_texts.get(path) or "").splitlines()
        sm = difflib.SequenceMatcher(None, t, c, autojunk=False)
        for tag, i1, i2, j1, j2 in sm.get_opcodes():
            if tag == "equal":
                continue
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
        self._defined: dict[str, set[str]] = {}   # file -> symbols
        self._referenced: dict[str, set[str]] = {}
        self._includes: dict[str, set[str]] = {}  # file -> files it includes
        self._included_by: dict[str, set[str]] = {}  # file -> its includers
        self._edit_meta: dict[str, CandidateEdit] = {}

    # -- construction -----------------------------------------------------

    def add_node(self, kind: str, key: str) -> Node:
        n = Node(kind, key)
        self.nodes.setdefault((kind, key), n)
        self._by_kind.setdefault(kind, set()).add(key)
        return n

    def add_edge(self, kind: str, src: Node, dst: Node,
                 provenance: str = "") -> Edge:
        e = Edge(kind, src, dst, provenance)
        self.edges.append(e)
        self._out.setdefault(src, []).append(e)
        self._in.setdefault(dst, []).append(e)
        return e

    def edges_of(self, kind: str) -> list[Edge]:
        return [e for e in self.edges if e.kind == kind]

    # -- queries ----------------------------------------------------------

    def files_defining(self, symbol: str) -> set[str]:
        return {f for f, syms in self._defined.items() if symbol in syms}

    def files_including(self, path: str) -> set[str]:
        """Files that (transitively) include ``path`` — the walk goes
        UP the include chain via the reverse map (who includes each
        includer), bounded so a wide include graph cannot become a
        repository crawl."""
        seen = set(self._included_by.get(path, ()))
        frontier = list(seen)
        while frontier:
            f = frontier.pop()
            for up in self._included_by.get(f, ()):
                if up not in seen:
                    seen.add(up)
                    frontier.append(up)
            if len(seen) > 64:  # a bounded walk, not a repo crawl
                break
        return seen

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
            include_link = bool(occurs & self.files_including(efile)) \
                if efile else False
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
                       ) -> RepairGraph:
    """Assemble the graph from the candidate's own evidence.

    ``obligations`` are duck-typed (``id``/``path``); ``residuals`` are
    duck-typed (``change_id``/``path``); ``new_diagnostics`` are
    causal_validation Diagnostics (ROOT causes preferred — the caller
    passes ``delta.root_new_diagnostics``).
    """
    g = RepairGraph()
    g._index_edit_meta(edits)
    files = set(candidate_texts) | set(target_texts or {})
    for f in sorted(files):          # pass 1: every node exists before
        g.add_node(NODE_FILE, f)     # any edge references it
    for f in sorted(files):          # pass 2: per-file evidence
        text = candidate_texts.get(f) or ""
        lang = language_for(f)
        g._defined[f] = set()
        g._referenced[f] = set(_references(text, lang))
        for ent in (_entities(text, lang) or []):
            g._defined[f].add(ent.name)
            g.add_edge(EDGE_DEFINES, g.nodes[(NODE_FILE, f)],
                       g.add_node(NODE_SYMBOL, ent.name),
                       provenance=f"{ent.kind} {ent.name} @{ent.span}")
        # T-side definitions: the rename story needs them — a missing
        # symbol's definition site is exactly where the change happened.
        # Provenance marks the side; ``_defined`` is the union (the graph
        # explains CAUSALITY across T and C, not just C's final state).
        ttext = (target_texts or {}).get(f)
        if ttext is not None and ttext != text:
            for ent in (_entities(ttext, lang) or []):
                if ent.name in g._defined[f]:
                    continue
                g._defined[f].add(ent.name)
                g.add_edge(EDGE_DEFINES, g.nodes[(NODE_FILE, f)],
                           g.add_node(NODE_SYMBOL, ent.name),
                           provenance=f"target-only: {ent.kind} {ent.name} "
                                      f"@{ent.span}")
        inc_re = _INCLUDE_RES.get(lang)
        if inc_re is not None:
            for ln in text.splitlines():
                m = inc_re.match(ln)
                if not m:
                    continue
                target = next(gr for gr in m.groups() if gr) if m.groups() else None
                if not target:
                    continue
                resolved = _resolve_include(target, files)
                if resolved and resolved != f:
                    g._includes.setdefault(f, set()).add(resolved)
                    g._included_by.setdefault(resolved, set()).add(f)
                    g.add_edge(EDGE_INCLUDES, g.nodes[(NODE_FILE, f)],
                               g.nodes[(NODE_FILE, resolved)],
                               provenance=ln.strip()[:80])
    # every symbol in the graph (defined anywhere) — the mention filter
    all_symbols = set(g._by_kind.get(NODE_SYMBOL, set()))
    for f, refs in g._referenced.items():
        for sym in refs:
            if sym in all_symbols:
                g.add_edge(EDGE_REFERENCES, g.nodes[(NODE_FILE, f)],
                           g.nodes[(NODE_SYMBOL, sym)],
                           provenance=f"referenced in {f}")
    for e in edits:
        en = g.add_node(NODE_EDIT, e.id)
        # modified_by: (a) a C-entity whose (0-based inclusive) span
        # overlaps the edit's (1-based inclusive) span, or (b) a
        # target-side entity NAMED in the edit's before-text (the edit
        # removed or rewrote that definition — the rename shape).
        lang = language_for(e.file)
        lo, hi = e.span[0] - 1, e.span[1] - 1
        for ent in (_entities(candidate_texts.get(e.file) or "", lang) or []):
            es, ee = ent.span
            if es <= hi and ee >= lo:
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
        key = f"D{i}:{(d.path or '?')}:{(d.symbol or '')[:40]}"
        dn = g.add_node(NODE_DIAGNOSTIC, key)
        if d.path and (NODE_FILE, d.path) in g.nodes:
            g.add_edge(EDGE_OCCURS_IN, dn, g.nodes[(NODE_FILE, d.path)],
                       provenance=render_short(d))
        for sym in _mentioned_symbols(d, all_symbols):
            g.add_edge(EDGE_DIAGNOSTIC_MENTIONS, dn,
                       g.add_node(NODE_SYMBOL, sym),
                       provenance=f"mentioned in: {d.message[:60]}")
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
