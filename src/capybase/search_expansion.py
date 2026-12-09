"""M15-3(b): hypothesis-directed SEARCH EXPANSION — repo-origin only.

When candidate screening answers NONE_MATCH (no offered candidate is
the evolved entity), that is NOT termination: SystemOne selects a
bounded search STRATEGY (M15-3c wires that choice), and THIS module
executes the corresponding DETERMINISTIC expansion of the candidate
search over the repository worktree — target-side symbol changes,
receiver ownership, original callers, same-data methods, moved
fragments, signature-compatible alternatives, wrapper shapes, removal
verification.

THE ORIGIN LAW: every candidate this module returns was found by
SCANNING THE REPOSITORY — a :class:`SourceAnchor` with a repo-relative
path and a real line number. SystemOne never invents symbols; the
decision endpoint only ever CHOOSES among candidates that originated
here. This is enforced by construction: there is no API surface that
accepts a synthetic symbol.

Deterministic, dependency-light (regex scans; no parser, no network,
no LLM). Expansion results carry named evidence verbatim (the
retention law) — never a score.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from capybase.decisions import SourceAnchor

#: RR37-40 — words that are never declaring TYPES in a receiver_decl
#: match (keywords the capture group would otherwise promote).
_NON_TYPE_WORDS = (
    "return|if|else|for|while|switch|case|break|continue|const|static|"
    "auto|new|delete|throw|try|catch|do|sizeof|let|fn|pub|use|import|"
    "from|not|and|or|in|is|as|elif|except|finally|raise|yield|with")

#: The bounded strategy vocabulary (SystemOne chooses among THESE in
#: the M15-3c loop; nothing else is an expansion strategy).
STRATEGY_MOVED_TO_OBJECT = "moved_to_object"
STRATEGY_WRAPPER = "wrapper"
STRATEGY_DISTRIBUTED = "distributed"
STRATEGY_REMOVED = "removed"
STRATEGY_RECEIVER_OWNERSHIP = "receiver_ownership"
STRATEGY_ORIGINAL_CALLERS = "original_callers"
STRATEGY_SIGNATURE_COMPATIBLE = "signature_compatible"
#: S30-245: the member-DECLARATION-only strategy — struct/class fields
#: and Rust struct members, never uses (the shakedown's member screens
#: offered for-loop USE lines because VERIFY_ABSENCE's occurrence scan
#: was feeding the candidate list)
STRATEGY_MEMBER_DECLARATION = "member_declaration"

EXPANSION_STRATEGIES = (
    STRATEGY_MOVED_TO_OBJECT, STRATEGY_WRAPPER, STRATEGY_DISTRIBUTED,
    STRATEGY_REMOVED, STRATEGY_RECEIVER_OWNERSHIP,
    STRATEGY_ORIGINAL_CALLERS, STRATEGY_SIGNATURE_COMPATIBLE,
    STRATEGY_MEMBER_DECLARATION,
)

_SKIP_DIRS = {".git", ".rebase-agent", "build", "target", "node_modules",
              "__pycache__", ".m15-baseline"}
_TEXT_EXTS = {
    ".cpp", ".cc", ".cxx", ".c", ".h", ".hpp", ".hh", ".rs", ".py",
    ".ts", ".tsx", ".js", ".jsx", ".mts", ".cts", ".mjs", ".cjs",
    ".java", ".go", ".rb", ".m", ".mm", ".sql", ".hxx", ".inl", ".tpp",
}


@dataclass
class ExpansionHit:
    """One repo-origin candidate found by an expansion strategy."""

    anchor: SourceAnchor
    kind: str                    # "definition" | "call" | "decl" | ...
    #: The matched line, stripped — named evidence, carried verbatim.
    line_text: str = ""


@dataclass
class ExpansionResult:
    """What one strategy expansion found, with its evidence verbatim."""

    strategy: str
    symbol: str
    hits: list[ExpansionHit] = field(default_factory=list)
    #: Absence/shape evidence (e.g. removed: "no definition or call of
    #: <symbol> anywhere in the scanned tree").
    evidence: dict[str, object] = field(default_factory=dict)


#: The return-type/storage-class chunk (S30-232, the F1a completion):
#: one or more word-tokens (type characters only) separated by
#: whitespace/star/amp and ENDING at a token boundary. Both prior
#: defect classes are structurally impossible here: a multi-word
#: return (`static void`, `unsigned int`, `const char *`, `public
#: void`) matches because tokens repeat, and a mid-token split cannot
#: happen because the chunk may never end inside a word (the lazy
#: pre-cfbe82b form captured 'nstructorSlot' for 'ConstructorSlot(').
#: Assignments stay excluded: '=' is not a type character, so the
#: chunk cannot cross 'int x = ' to reach the symbol.
_RET_TYPE_CHUNK = (r"[A-Za-z_][\w:<>,*&]*(?:[\s*&]+[A-Za-z_]"
                   r"[\w:<>,*&]*)*[\s*&]+")


def _conflict_interior(lines: list[str]) -> list[bool]:
    """Per line: inside a COMPLETE conflict-marker block (``<<<<<<<`` …
    ``=======`` … ``>>>>>>>``, an optional ``|||||||`` base section) —
    markers included. An unterminated or separator-less block is not a
    conflict (a file that merely mentions the markers keeps its lines)."""
    out = [False] * len(lines)
    if not any(l.startswith("<<<<<<<") for l in lines):
        return out
    i = 0
    n = len(lines)
    while i < n:
        if lines[i].startswith("<<<<<<<") and lines[i][7:8] in ("", " "):
            sep = end = None
            for j in range(i + 1, n):
                if lines[j].startswith("<<<<<<<"):
                    break
                if sep is None and lines[j].rstrip() == "=======":
                    sep = j
                elif (sep is not None and lines[j].startswith(">>>>>>>")
                        and lines[j][7:8] in ("", " ")):
                    end = j
                    break
            if end is not None:
                for k in range(i, end + 1):
                    out[k] = True
                i = end + 1
                continue
        i += 1
    return out


class SearchExpander:
    """Deterministic repo scanning behind the bounded strategies."""

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root)

    # --- scanning primitives (repo-origin only) -------------------------
    def _iter_files(self):
        # RR39-84: os.walk with IN-PLACE directory pruning — rglob
        # descended the whole .git/objects and vendor trees before
        # the filter ran (tens of seconds and OOM-scale memory on
        # large repos). Pruning the dirs list stops the descent.
        import os as _os
        for root, dirs, files in _os.walk(self.root):
            dirs[:] = sorted(
                d for d in dirs
                if d not in _SKIP_DIRS)
            for f in sorted(files):
                p = Path(root) / f
                if p.suffix.lower() in _TEXT_EXTS:
                    yield p

    def _scan(self, pattern: str) -> list[tuple[Path, int, str, str]]:
        from capybase.subsumption_evidence import TREE_MAX_FILE_BYTES
        rx = re.compile(pattern)
        out = []
        for p in self._iter_files():
            try:
                # The evidence gatherer's per-file bound: a generated
                # parser (the C++ suffixes admit them) or a binary blob
                # with a text suffix was read WHOLE on every walk —
                # past the byte cap or carrying a NUL early it is not
                # candidate material.
                if p.stat().st_size > TREE_MAX_FILE_BYTES:
                    continue
                with open(p, "rb") as fh:
                    if b"\0" in fh.read(8000):
                        continue
                text = p.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            # RR34-23: the "\n" axis — anchors are consumed in
            # split("\n") space by the evidence windows (±3/±12);
            # splitlines() also breaks on \x0c/\x85/\u2028, so a form
            # feed above a definition shifted EVERY anchor line and
            # the windows read the wrong region.
            lines = text.split("\n")
            inside = _conflict_interior(lines)
            for lineno, line in enumerate(lines, start=1):
                # TRIAL-R41 fix 9: a conflicted file's marker interiors
                # are side TEXTS, not code that exists — tikv-0015's
                # "exec_scan unchanged (defined at mod.rs:148)" was the
                # diff3 base section of the very conflict
                if inside[lineno - 1]:
                    continue
                if rx.search(line):
                    # RR37-33: the RAW line rides out — the third
                    # exclusion clause is documented column-0 and was
                    # fed the STRIPPED text, so `^` anchored at the
                    # first non-blank char and every indented bare call
                    # vanished from the evidence
                    out.append((p, lineno, line.strip(), line))
        return out

    @staticmethod
    def _is_definition_head(text: str, symbol: str, raw: str) -> bool:
        """Whether a line that names ``symbol`` is its definition's own head
        and not a call: the keyword forms (``def f(``, ``fn f(``), a real
        prefix — a return type or a qualified path — before the name, or the
        bare column-0 form on the raw line. A trailing ``;`` marks a call
        statement, even a qualified one.

        One law for both scans. The keyword and return-type forms never
        matched a bare symbol-head pattern, so ``def compute(``, ``fn
        compute(`` and ``void compute(`` were reported as call sites of
        themselves (RR14-36 at the first scan, RR19-63 at the second, which
        had copied the bare pattern); the third clause is the raw-text law
        of column 0 (RR37-33)."""
        _s = text.lstrip()
        return bool((not text.rstrip().endswith(";")) and (
            re.match(rf"(?:def\s+|fn\s+){re.escape(symbol)}\s*\(", _s)
            or re.match(
                rf"(?!(?:return|let|else|if|while|for|switch"
                rf"|match)\b)"
                rf"(?:{_RET_TYPE_CHUNK}|\w[\w:<>,\s]*::)"
                rf"{re.escape(symbol)}\s*\(", _s)
            or re.match(
                rf"^(?:[\w:<>,\s]*::)?{re.escape(symbol)}\s*\(",
                raw)))   # RR37-33: column-0 on the RAW line

    def _hit(self, path: Path, line: int, line_text: str, kind: str,
             symbol: str = "") -> ExpansionHit:
        rel = str(path.relative_to(self.root))
        return ExpansionHit(
            anchor=SourceAnchor(repo_path=rel, symbol=symbol, line=line),
            kind=kind, line_text=line_text[:200],
        )

    # --- the bounded strategies ------------------------------------------
    def expand(self, strategy: str, symbol: str,
               *, exclude_paths: set[str] | None = None) -> ExpansionResult:
        """Run ONE bounded strategy expansion. Deterministic order.

        ``exclude_paths`` (repo-relative) removes hits at sites the
        caller already screened — expansion must surface NEW candidates.
        """
        if strategy not in EXPANSION_STRATEGIES:
            raise ValueError(
                f"strategy {strategy!r} outside the bounded vocabulary "
                f"{EXPANSION_STRATEGIES}")
        exclude = exclude_paths or set()
        fn = getattr(self, f"_expand_{strategy}")
        res = fn(symbol)
        # RR34-30: SITE-level removal (the docstring's contract) — a
        # (repo_path, line) tuple removes exactly the screened site;
        # a bare path keeps the whole-file reading (no production
        # caller passes the parameter today — the latent seam, now
        # honest for the day it gains one).
        res.hits = [h for h in res.hits
                    if (h.anchor.repo_path, h.anchor.line) not in exclude
                    and h.anchor.repo_path not in exclude]
        return res

    # strategy: the symbol is DEFINED somewhere else (any owner) —
    # definitions whose name matches, outside the original file.
    def _expand_moved_to_object(self, symbol: str) -> ExpansionResult:
        res = ExpansionResult(strategy=STRATEGY_MOVED_TO_OBJECT, symbol=symbol)
        # Definition-shaped lines: an optional return-type chunk (free
        # C/C++ functions carry one — `void Transform(...)` must match,
        # not only qualified `Owner::Transform(...)`), an optional
        # qualifier, then the symbol opening its parameter list; plus
        # the Python `def` / Rust `fn` keyword forms.
        rx = (rf"^(?:{_RET_TYPE_CHUNK})?(?:[\w:<>,\s]*::)?"
              rf"{re.escape(symbol)}\s*\("
              rf"|\bdef\s+{re.escape(symbol)}\s*\("
              rf"|\bfn\s+{re.escape(symbol)}\s*\("
              # S30-237: declaration shapes WITHOUT a parameter list —
              # an enum/class head (`enum class MatchMode {`) and a
              # member/field declaration (`bool heap_based_parser =
              # false;`) are definition sites too; the member form
              # REQUIRES the type chunk so assignments never match
              rf"|\b(?:class|struct|enum|union|interface|trait)\s+"
              rf"(?:[\w:<>,\s]*::)?{re.escape(symbol)}\b"
              # the member-declaration form: a type chunk is REQUIRED
              # (assignments can never match) and an expression lead
              # (`return X;` `throw X;`) is not a type (S30-239: the
              # review caught 'return Transform;' surfacing as a
              # definition)
              rf"|^\s*(?!return\b|throw\b|yield\b|await\b|case\b"
              rf"|goto\b|else\b)"
              rf"(?:{_RET_TYPE_CHUNK}){re.escape(symbol)}\s*[=;]")
        for path, line, text, _raw in self._scan(rx):
            res.hits.append(self._hit(path, line, text, "definition", symbol))
        res.evidence["scan_pattern"] = rx
        return res

    # S30-245 strategy: the member's DECLARATION site only — typed
    # field declarations (`vector<column_t> column_indexes;`, Rust
    # `pub size: usize,`), never its uses. The type chunk is REQUIRED
    # (assignments can never match) and the expression leads are
    # guarded; the terminators cover =;, (C-family) and : , (Rust and
    # struct fields).
    def _expand_member_declaration(self, symbol: str) -> ExpansionResult:
        res = ExpansionResult(strategy=STRATEGY_MEMBER_DECLARATION,
                              symbol=symbol)
        rx = (rf"^\s*(?!return\b|throw\b|yield\b|await\b"
              rf"|case\b|goto\b|else\b)"
              rf"(?:{_RET_TYPE_CHUNK}){re.escape(symbol)}\s*[=;,:]"
              # the Rust field shape: `name: Type` (the type FOLLOWS the
              # colon; no type-before-name exists)
              rf"|^\s*(?:pub\s+)?{re.escape(symbol)}\s*:\s*"
              rf"[A-Za-z_<]")
        for path, line, text, _raw in self._scan(rx):
            res.hits.append(self._hit(path, line, text,
                                      "member_declaration", symbol))
        res.evidence["scan_pattern"] = rx
        return res

    # strategy: something WRAPS the old symbol — a definition whose
    # body still calls it (the adapter shape).
    def _expand_wrapper(self, symbol: str) -> ExpansionResult:
        res = ExpansionResult(strategy=STRATEGY_WRAPPER, symbol=symbol)
        call_rx = rf"\b{re.escape(symbol)}\s*\("
        for path, line, text, _raw in self._scan(call_rx):
            # RR14-36: the definition-exclusion must know the keyword
            # and return-type forms — `def foo(`, `fn foo(`, `void
            # foo(` never matched the bare foo(-headed pattern, and
            # every python/rust/free-C definition became a wrapper of
            # ITSELF (a call_in_body hit on its own head line). The
            # keyword forms test the LSTRIPPED text; the type form
            # demands a REAL prefix (a return-type chunk or a Qual::)
            # so `return target()` and an indented bare call stay
            # hits; the third clause is the pre-fix raw-text law
            # (column-0 bare/qualified) unchanged.
            if self._is_definition_head(text, symbol, _raw):
                continue  # the definition itself, not a wrapping call
            res.hits.append(self._hit(path, line, text, "call_in_body", symbol))
        res.evidence["scan_pattern"] = call_rx
        return res

    # strategy: methods operating on the same DATA — signatures whose
    # parameter lists share a type token with the symbol's call sites.
    def _expand_distributed(self, symbol: str) -> ExpansionResult:
        res = ExpansionResult(strategy=STRATEGY_DISTRIBUTED, symbol=symbol)
        call_rx = rf"(\w+)(?:\.|->){re.escape(symbol)}\s*\("
        receivers: set[str] = set()
        for _path, _line, text, _raw in self._scan(call_rx):
            m = re.search(call_rx, text)
            if m:
                receivers.add(m.group(1))
        if receivers:
            res.evidence["receivers_seen"] = sorted(receivers)
            # RR37-40: identifier-bounded BOTH sides — the unbounded
            # alternation matched any identifier ENDING in the receiver
            # (`web.render()` for receiver `b`, `return b - 1;` via the
            # arithmetic operator) and flooded the correspondence
            # evidence for short receivers
            # CALIBRATED past the blueprint's own regex: the char
            # class still matched the ARITHMETIC minus (`b - 1`) — the
            # receiver relation is member access (`.` or `->`)
            type_rx = (r"\b(?:" + "|".join(
                re.escape(r) for r in receivers)
                + r")\b\s*(?:->|\.)")
            for path, line, text, _raw in self._scan(type_rx):
                res.hits.append(self._hit(path, line, text, "same_data_use"))
        return res

    # strategy: REMOVAL — the absence check, expressed as evidence
    # (absence of examples is never proof of falsity; this reports WHAT
    # was scanned, it does not assert a verdict).
    def _expand_removed(self, symbol: str) -> ExpansionResult:
        res = ExpansionResult(strategy=STRATEGY_REMOVED, symbol=symbol)
        any_rx = rf"\b{re.escape(symbol)}\b"
        seen = self._scan(any_rx)
        res.evidence = {
            "occurrences_anywhere": len(seen),
            "scanned_files": sum(1 for _ in self._iter_files()),
            "note": ("absence is evidence for the DELETED claim, never "
                     "proof by itself (absence-of-examples != falsity)"),
        }
        for path, line, text, _raw in seen:
            res.hits.append(self._hit(path, line, text, "occurrence", symbol))
        return res

    # strategy: WHO owns the receiver at the call sites — decl lines
    # binding the receiver variables (ownership evidence for
    # MIGRATE_RECEIVER strategies).
    def _expand_receiver_ownership(self, symbol: str) -> ExpansionResult:
        res = ExpansionResult(strategy=STRATEGY_RECEIVER_OWNERSHIP,
                              symbol=symbol)
        call_rx = rf"(\w+)(?:\.|->){re.escape(symbol)}\s*\("
        receiver_names: set[str] = set()
        for _p, _l, text, _raw in self._scan(call_rx):
            m = re.search(call_rx, text)
            if m:
                receiver_names.add(m.group(1))
        res.evidence["receiver_names"] = sorted(receiver_names)
        for name in sorted(receiver_names):
            # RR37-40: the declaring TYPE may not be a keyword — the
            # group captured ANY preceding word (`return` in
            # `return b - 1;`)
            decl_rx = (rf"\b(?!(?:{_NON_TYPE_WORDS})\b)"
                       rf"([A-Za-z_]\w*(?:<[^>]*>)?)"
                       rf"\s+\*?&?{re.escape(name)}\b")
            for path, line, text, _raw in self._scan(decl_rx):
                res.hits.append(self._hit(path, line, text, "receiver_decl"))
        return res

    # strategy: the ORIGINAL callers of the old symbol — every call
    # site that a migration/adaptation must touch.
    def _expand_original_callers(self, symbol: str) -> ExpansionResult:
        res = ExpansionResult(strategy=STRATEGY_ORIGINAL_CALLERS,
                              symbol=symbol)
        call_rx = rf"\b{re.escape(symbol)}\s*\("
        for path, line, text, _raw in self._scan(call_rx):
            # RR19-63 = RR14-36's law, which this site missed: the
            # keyword and return-type definition forms never matched
            # the bare symbol-head pattern, so `def compute(`, `fn
            # compute(` and `void compute(` were reported as call
            # sites of themselves (the wrapper site's comment carries
            # the full history). Same three clauses, same semantics.
            if self._is_definition_head(text, symbol, _raw):
                continue  # definition heads are not callers
            res.hits.append(self._hit(path, line, text, "call_site", symbol))
        res.evidence["scan_pattern"] = call_rx
        return res

    # strategy: SIGNATURE-COMPATIBLE alternatives — same-arity near-name
    # definitions (edit distance <= 2), the rename-with-drift shape.
    def _expand_signature_compatible(self, symbol: str) -> ExpansionResult:
        res = ExpansionResult(strategy=STRATEGY_SIGNATURE_COMPATIBLE,
                              symbol=symbol)
        # definition-ish: optional return-type chunk + optional
        # qualifier, then NAME(params); call statements (lines ending
        # in ";") are excluded — bodies open with "{" or close with "}".
        # RR24-60: CALLABLE shapes only — the old n2/n3 clauses
        # ingested class/struct/enum names and member-variable
        # declarations (`int parse_toke;`) as near-name
        # definitions, and the repair ladder substituted a VARIABLE
        # into a call site; the params tail now demands a
        # definition shape (; prototype, { body, : python def, or
        # line end).
        def_rx = (rf"^\s*(?!if\b|while\b|for\b|switch\b|catch\b"
                  rf"|return\b|case\b)"
                  rf"(?P<c>{_RET_TYPE_CHUNK})?(?:[\w:<>,\s]*::)?"
                  r"(?P<n>[A-Za-z_]\w*)\s*\((?P<p>[^)]*)\)"
                  r"(?:\s*const)?\s*(?:;|\{|:|$)")
        # RR19-64: collect EVERY definition of a near-name (overloads,
        # interface implementations, multi-crate twins across files) and
        # carry the VERBATIM line — the old first-wins dict dropped all
        # but the first file, and line_text carried the bare identifier,
        # starving downstream signature parsing of every parameter.
        defs_by_name: dict[str, list[tuple[str, int, str]]] = {}
        arities_by_name: dict[str, set[int]] = {}
        for path, line, text, _raw in self._scan(def_rx):
            m = re.match(def_rx, text)
            if not m:
                continue
            name = m.group("n")
            if not name:
                continue
            if (m.group("p") is not None and m.group("c") is None
                    and text.rstrip().endswith(";")):
                continue
            defs_by_name.setdefault(name, []).append(
                (str(path.relative_to(self.root)), line, text))
            arities_by_name.setdefault(name, set()).add(
                _param_arity(m.group("p")))
        # RR24-60: the strategy's own contract is SAME-ARITY near
        # names — the symbol's discoverable definitions are the
        # reference set; a 6-parameter parse_tok is not the
        # rename-with-drift of a 1-parameter parse_token. When the
        # symbol itself has no discoverable definition the arity is
        # unverifiable and every callable near-name stands.
        ref_arities = arities_by_name.get(symbol)
        for name in sorted(defs_by_name):
            if name == symbol:
                continue
            if _edit_distance(name, symbol) > 2:
                continue
            if (ref_arities is not None
                    and not (arities_by_name.get(name, set())
                             & ref_arities)):
                continue
            for rel, line, line_text in defs_by_name[name]:
                res.hits.append(ExpansionHit(
                    anchor=SourceAnchor(repo_path=rel, symbol=name,
                                        line=line),
                    kind="near_name_definition",
                    line_text=line_text[:200]))
        res.evidence["edit_distance_max"] = 2
        res.evidence["reference_arities"] = (
            sorted(ref_arities) if ref_arities else None)
        return res


def _param_arity(params: str | None) -> int:
    """Top-level comma count of a raw parameter list ('' is 0,
    'void' is 0, 'A<T>, int' is 2 — angle/paren nesting guards the
    template/function-pointer splits)."""
    if not params:
        return 0
    inner = params.strip()
    if not inner or inner == "void":
        return 0
    # RR40-05: mask string/char literals (a ',' inside them counted)
    # and neutralize LEFT shifts — '1 << 4' opened depth TWICE with no
    # matching '>', swallowing every later top-level comma. A '>>' is
    # usually two template closers (A<B<int>>) and must keep BOTH —
    # deleting it swallowed the next top-level comma; as a right
    # shift its extra closer clamps at depth 0 (harmless).
    inner = re.sub(r'"(?:[^"\\]|\\.)*"'
                   r"|'(?:[^'\\]|\\.)*'", '""', inner)
    inner = inner.replace("<<", " ")
    depth = 0
    count = 1
    for ch in inner:
        if ch in "(<[":
            depth += 1
        elif ch in ")>]":
            depth = max(0, depth - 1)
        elif ch == "," and depth == 0:
            count += 1
    return count


def _edit_distance(a: str, b: str) -> int:
    """Levenshtein (bounded use: short identifiers)."""
    if a == b:
        return 0
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, start=1):
        cur = [i]
        for j, cb in enumerate(b, start=1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1,
                           prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]
