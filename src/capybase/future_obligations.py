"""Future obligations — what later source commits expect of this resolution.

Side obligations (#3, :mod:`obligations`) capture what the two conflicting sides
demand of the resolution. *Future* obligations capture what the REST of the
source branch demands: a later replayed commit may rename a symbol the resolution
defines, edit a config key, or import a helper the region provides. A resolution
that's locally valid (satisfies both sides) but deletes ``parse_config`` while a
later commit still calls ``parse_config`` would break that later commit's replay.

These are derived structurally from future source-commit patches — never from the
LLM — so they're a trustworthy guardrail the model can't talk itself out of.

Three obligation kinds:

- **symbol survival**: a future commit references a name the resolution defines
  (call/import/reference) → the resolution must keep it. "later commit X expects
  ``parse_config`` to still exist."
- **key edits**: a future commit edits a config key inside the region → the
  resolution should keep the key. "later commit X modifies key ``strict_mode``."
- **imports**: a future commit imports a name the region defines → "later commit
  X imports ``normalize_path``."

The module is pure: :func:`extract_future_obligations` takes a RegionKey, the
future ReplayCommits touching the region, their patches (bytes), and the
resolution's defined symbols; returns a :class:`FutureObligations`. The
validation (:func:`obligations_satisfied`) checks a candidate's resolved text
against them and rejects a candidate that drops a survival/required obligation.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

# the one "is this a definition" keyword family (see _DEF_RE below)
from capybase.branch_intent import _DEF_KEYWORDS, _PREFIX

if TYPE_CHECKING:
    from capybase.history import ReplayCommit

#: Cap the number of obligations derived per conflict (keeps the prompt/report
#: small; the LLM doesn't need 20 future obligations, the top few carry the
#: signal). Match the obligations.py summary truncation philosophy.
_MAX_OBLIGATIONS = 8


@dataclass(frozen=True)
class FutureObligation:
    """One thing a later source commit expects of the resolution.

    ``kind`` is ``symbol_survival`` / ``key_edit`` / ``import``. ``symbol`` is
    the name the later commit depends on (empty for key edits, which carry
    ``key`` instead). ``commit_subject`` is the depending commit's subject for
    the report; ``required`` marks obligations a candidate MUST satisfy (symbol
    survival/imports are required; key edits are advisory — a key edit might be
    superseded, but a deleted-then-referenced symbol is a hard break).
    """

    kind: str
    symbol: str = ""
    key: str = ""
    commit_subject: str = ""
    required: bool = True

    def render(self) -> str:
        """One-line human rendering for prompts/reports."""
        s = self.commit_subject or "a later commit"
        if self.kind == "symbol_survival":
            return f"later commit \"{s}\" expects `{self.symbol}` to still exist"
        if self.kind == "import":
            return f"later commit \"{s}\" imports `{self.symbol}`"
        if self.kind == "key_edit":
            return f"later commit \"{s}\" modifies key `{self.key}`"
        return f"later commit \"{s}\" depends on `{self.symbol or self.key}`"


@dataclass(frozen=True)
class FutureObligations:
    """The set of future obligations for one conflict's resolution."""

    obligations: list[FutureObligation] = field(default_factory=list)

    @property
    def empty(self) -> bool:
        return not self.obligations

    @property
    def required_symbols(self) -> set[str]:
        """The symbol names a candidate MUST keep (survival + imports)."""
        return {
            o.symbol for o in self.obligations
            if o.required and o.kind in ("symbol_survival", "import") and o.symbol
        }

    @property
    def expected_keys(self) -> set[str]:
        """Config keys the later commits edit (advisory)."""
        return {o.key for o in self.obligations if o.kind == "key_edit" and o.key}

    def render_block(self) -> str:
        """A prompt block. Empty when no obligations (caller omits)."""
        if self.empty:
            return ""
        lines = ["Future obligations (later source commits expect these — preserve them):"]
        for o in self.obligations[:_MAX_OBLIGATIONS]:
            lines.append(f"  - {o.render()}")
        return "\n".join(lines)


# ---------------------------------------------------------------------------
# symbol extraction (lightweight; no full AST needed for the survival check)
# ---------------------------------------------------------------------------

# Names a future patch REFERENCES (calls/uses). We scan added lines (``+``) for
# identifier uses — a definition in the future commit itself doesn't count as a
# dependency on our resolution. This is intentionally recall-biased: it's better
# to over-derive a survival obligation (and require the candidate keep a symbol)
# than to miss one and break a later commit. The candidate re-validation is the
# backstop; an over-derived obligation just rejects a deletion that *might* be
# fine, falling through to the LLM (safe).
_IDENT = r"[A-Za-z_][A-Za-z0-9_]*"

# Definitions introduced BY the future commit (so we can exclude self-definitions
# from the "expects to exist" set — a future commit defining its own helper
# doesn't depend on our resolution for it). The keyword family is the one
# shared tuple (branch_intent._DEF_KEYWORDS) plus this site's own `let`
# addition — the private copy missed interface/type/function/func, and a
# future commit's own `interface Repo {` then read as an external
# dependency, over-deriving a survival obligation for a symbol the commit
# itself provides. The visibility prefix rides the shared _PREFIX for the
# same reason: the inline bare `(?:pub\s+|async\s+)*` matched no qualified
# pub(crate) or export form, and a future commit's own `pub(crate) fn f()`
# read as a USE of f.
_DEF_RE = re.compile(
    r"^\s*" + _PREFIX + "(?:"
    + "|".join(_DEF_KEYWORDS + ("let",))
    + r")\s+"
    r"([A-Za-z_][A-Za-z0-9_]*)"
)
# Imports a future commit adds: ``from x import y`` / ``import x.y as z`` /
# ``use crate::y`` / ``use self::y``. The imported name may be one we define.
_PY_IMPORT_RE = re.compile(
    r"^\s*from\s+\S+\s+import\s+(.+)|^\s*import\s+([A-Za-z_][\w.]*(?:\s+as\s+(\w+))?)"
)
# RR14-08: pub use re-exports are imports of the symbol too.
# RR20-05: visibility may be QUALIFIED (pub(crate)/pub(super)/pub(in
# path)) — the old bare-`pub` group refused every qualified form.
_RS_USE_RE = re.compile(
    r"^\s*(?:pub(?:\s*\([^)]*\))?\s+)?use\s+(.+?);")
#: RR20-05: a use statement may START on its own line — rustfmt's
#: grouped imports span lines (`use p::{\n    A,\n    B,\n};`).
_RS_USE_START_RE = re.compile(r"^\s*(?:pub(?:\s*\([^)]*\))?\s+)?use\s")


def _join_py_import_continuations(text: str) -> list[str]:
    """RR38-23: a python from-import may wrap its names in a paren
    body across lines (the STANDARD multi-name idiom); join each
    unbalanced-paren import line through its close so the per-line
    regex sees one logical line."""
    out: list[str] = []
    buf: str | None = None
    for line in text.split("\n"):
        if buf is None:
            if not _PY_IMPORT_RE.match(line):
                out.append(line)
                continue
            # an import statement carries no string literal, so its
            # comment starts at the first '#': a trailing comment glued
            # itself to the last leaf ('b  # legacy') or hid the closing
            # paren from this join, and the real names were lost on
            # BOTH faces
            code = line.split("#", 1)[0].rstrip()
            m = _PY_IMPORT_RE.match(code)
            g = m.group(1) if m else ""
            if g and g.count("(") > g.count(")"):
                buf = code
                continue
            out.append(code)
            continue
        buf += " " + line.split("#", 1)[0].strip()
        if buf.count("(") <= buf.count(")"):
            out.append(buf)
            buf = None
    if buf is not None:
        out.append(buf)
    return out


def _py_import_body(names_raw: str) -> str:
    """RR38-23: strip ONE wrapping paren pair from a from-import
    name body — the old split yielded the literal '(' or
    '(parse_config'/'load)' and the real leaves were lost."""
    body = names_raw.strip()
    if body.startswith("(") and body.endswith(")"):
        body = body[1:-1]
    return body


def _strip_rs_comments(s: str) -> str:
    """RR38-24: rustfmt keeps comments INSIDE grouped uses; strip
    them BEFORE the comma split or the fragment glues the following
    leaf to itself and both are lost."""
    s = re.sub(r"//[^\n]*", " ", s)
    return re.sub(r"/\*.*?\*/", " ", s, flags=re.S)


def _imported_leaf_names(text: str) -> set[str]:
    """Every name the text IMPORTS — python import/from-import leaves
    and rust ``use`` leaves, via the module's ONE leaf law
    (:func:`_use_leaf_names`, pre-alias — the same extraction the
    generator side uses, so obligation names and candidate names can
    never disagree). Python aliases resolve to their LOCAL name (the
    name a later line can reference); ``*`` is not a name. RR24-31:
    an import provides a symbol as surely as a definition does.
    """
    names: set[str] = set()
    # RR38-23: continuation-joined so the paren form's leaves parse.
    for line in _join_py_import_continuations(text):
        pym = _PY_IMPORT_RE.match(line)
        if not pym:
            continue
        if pym.group(1):  # from x import a, b as c (parens: RR38-23)
            for n in _py_import_body(pym.group(1)).split(","):
                n = n.strip()
                if " as " in n:
                    n = n.split(" as ")[-1].strip()
                n = n.split(".")[-1]
                if n and n != "*":
                    names.add(n)
        elif pym.group(2):  # import x.y [as z] — the local name wins
            names.add(pym.group(3) or pym.group(2).split(".")[-1])
    # RR20-05: rust use statements may span lines; join first.
    for stmt in _rs_use_statements(text):
        rsm = _RS_USE_RE.match(stmt)
        if not rsm:
            continue
        body = rsm.group(1).strip()
        if "{" in body and "}" in body:
            inner = body[body.find("{") + 1: body.rfind("}")]
            for item in _split_group_items(inner):
                names |= _use_leaf_names(item)
        else:
            names |= _use_leaf_names(body)
    return names


def _defined_symbols(resolved_text: str) -> set[str]:
    """Names the resolution PROVIDES (defines OR imports).

    Uses the shared signature extractor so Python and Rust definitions are both
    caught with the codebase's existing patterns. Deliberately EXCLUDES plain
    ``NAME =`` assignments: those are config values, not symbols a later commit
    "depends on surviving" — a future commit reassigning ``strict_mode`` is a key
    edit (advisory), not a survival obligation. Only callables/types qualify,
    because deleting/renaming a function a later commit calls is a hard break.
    RR24-31: imported leaves are folded in on BOTH faces — the
    generator mints obligations for names the text makes available,
    and the checker's ``dropped`` test passes a candidate that keeps
    the name via import while its definition moved elsewhere (a
    candidate that adds ``use crate::other::HashMap;`` after the
    symbol moved files did NOT drop HashMap, but the old
    definitions-only read flagged it — a false Tier-A regression).
    """
    try:
        from capybase.resolution_engine import _extract_signatures

        sigs = _extract_signatures(resolved_text)
    except Exception:  # noqa: BLE001 - defensive
        sigs = []
    out: set[str] = set()
    for s in sigs:
        # Signatures look like "fn: name", "def: name", "test: name", etc.
        parts = s.split(":", 1)
        name = parts[1].strip() if len(parts) == 2 else s.strip()
        if name:
            out.add(name)
    try:
        out |= _imported_leaf_names(resolved_text)
    except Exception:  # noqa: BLE001 - defensive
        pass
    return out


def _patch_added_text(patch: bytes) -> str:
    """The added (``+``) lines of a unified diff, as text (no ``+`` prefix)."""
    if not patch:
        return ""
    text = patch.decode("utf-8", errors="replace")
    out: list[str] = []
    for line in text.split("\n"):
        if line.startswith("+") and not line.startswith("+++"):
            out.append(line[1:])
    return "\n".join(out)


#: RR17-09: the suffix class whose `key =` / `key:` lines are CONFIG
#: keys, not local variables.
_CONFIG_SUFFIXES = (".toml", ".yaml", ".yml", ".json", ".ini", ".cfg")

#: git QUOTES any path holding a space/tab/quote/backslash/non-ASCII
#: (branch_intent's header law, whose segmenter carries both forms):
#: the old bare-path regexes matched no quoted header, and a config
#: edit at 'docs/my conf.toml' contributed no key-edit obligation.
#: Quoted and unquoted are DISTINCT alternatives (the sibling's
#: RR20-51 law: the identical-unquoted leg is greedy to the LAST
#: ' b/'); the b-side path is whichever leg matched.
_HEADER_RE = re.compile(
    r'^diff --git (?:"a/(?P<qa>.+?)" "b/(?P<qb>.+?)"'
    r'|a/(?P<ua>.+) b/(?P=ua)'
    r'|a/(?P<ra>.+) b/(?P<rb>.+))$',
    re.MULTILINE)
_PLUS_HEADER_RE = re.compile(
    r'^\+\+\+ (?:"b/(?P<qa>.+?)"|b/(?P<ua>.+))$', re.MULTILINE)


def _patch_is_config(patch: bytes) -> bool:
    """The patch's destination file is a config file (by its diff
    header path) — the only shape whose assignments are keys."""
    if not patch:
        return False
    text = patch.decode("utf-8", errors="replace")
    path = None
    m = _HEADER_RE.search(text)
    if m:
        path = m.group("qb") or m.group("ua") or m.group("rb")
    else:
        m = _PLUS_HEADER_RE.search(text)
        if m:
            path = m.group("qa") or m.group("ua")
    if not path:
        return False
    return path.strip().lower().endswith(_CONFIG_SUFFIXES)


def _references_in_added(added: str, defined: set[str]) -> set[str]:
    """Names from ``defined`` that appear as references in the added lines.

    Excludes lines that DEFINE the name themselves (a future commit adding its
    own ``def foo`` doesn't depend on our resolution for ``foo``).
    """
    if not defined or not added:
        return set()
    self_defined: set[str] = set()
    for line in added.split("\n"):
        m = _DEF_RE.match(line)
        if m:
            self_defined.add(m.group(1))
    candidates = defined - self_defined
    if not candidates:
        return set()
    # Find all identifiers in the added text, intersect with candidates.
    found = set(re.findall(_IDENT, added))
    return candidates & found


def _rs_use_statements(text: str):
    """Yield complete Rust ``use`` statements from added diff text.

    RR20-05: rustfmt's grouped imports SPAN lines — the statement
    opens a brace on the `use` line and closes it lines later, so the
    old per-line match (requiring the `;` on the opening line) saw
    none of them. Statements are accumulated until their braces
    balance and a `;` lands, then joined onto one line for the
    single-statement regex. An unterminated tail is dropped (rustfmt
    never emits one).

    RR28-08 (RF-685): depth and the ``;`` terminator count on MASKED
    lines — rustfmt keeps comments INSIDE grouped imports, and a
    ``{``-bearing comment held depth at 1 past the real ``};`` (the
    buffer never yielded: the guardrail silently saw nothing) while a
    ``;``-bearing comment truncated the accumulation into a mangled
    statement. The opener match runs on the masked line too (a
    commented-out ``use`` never starts a statement); the yielded
    text is comment-stripped per line (RR38-24 — comment text is no
    leaf's part; both consumers are leaf extractors)."""
    from capybase.brace_utils import masked_lines
    masked = masked_lines(text, "rust")
    buf = ""
    depth = 0
    for k, line in enumerate(text.split("\n")):
        # RR30-18: masked_lines' one-for-one law (fixed at the lexer
        # for every language) makes the fallback unreachable — and it
        # fails CLOSED (blank), never silently reverting to raw-line
        # counting, the exact drift RF-685 landed to kill.
        mline = masked[k] if k < len(masked) else ""
        if not buf:
            if not _RS_USE_START_RE.match(mline):
                continue
            buf = _strip_rs_comments(line)
        else:
            # RR38-24: comments strip PER LINE as the buffer joins —
            # after the join collapses the newlines, a `//` fragment
            # would swallow the rest of the group (the yield stays
            # name-raw; comment text is no leaf's part).
            buf = buf + " " + _strip_rs_comments(line).strip()
        depth += mline.count("{") - mline.count("}")
        if depth <= 0 and ";" in mline:
            yield buf
            buf = ""
            depth = 0


def _split_group_items(inner: str) -> list[str]:
    """Split a use-group body on TOP-LEVEL commas only (RR24-17) —
    a nested subgroup's commas are structure, not separators, so
    the old flat split mangled 'atomic::{AtomicBool, Ordering}' into
    'atomic::{AtomicBool' / 'Ordering}'."""
    items: list[str] = []
    cur: list[str] = []
    depth = 0
    for ch in inner:
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
        elif ch == "," and depth == 0:
            items.append("".join(cur).strip())
            cur = []
            continue
        cur.append(ch)
    if cur and "".join(cur).strip():
        items.append("".join(cur).strip())
    return items


def _use_leaf_names(item: str) -> set[str]:
    """Every LEAF name a use-group item references (RR24-17) — a
    nested item descends into its subgroup ('atomic::{AtomicBool,
    Ordering}' yields AtomicBool and Ordering; the 'atomic::' head
    is a path prefix, not a leaf), a plain item yields its
    alias-stripped path-final segment."""
    names: set[str] = set()
    item = item.strip()
    if "{" in item:
        _head, _sep, rest = item.partition("{")
        inner = rest.rsplit("}", 1)[0]
        for sub in _split_group_items(inner):
            names |= _use_leaf_names(sub)
        return names
    tail = item.split(" as ")[0].strip()
    tail = tail.split("::")[-1].strip()
    if tail:
        names.add(tail)
    return names


def _imports_from_added(added: str, defined: set[str]) -> set[str]:
    """Names from ``defined`` that a future commit IMPORTS."""
    if not defined or not added:
        return set()
    imported: set[str] = set()
    # RR38-23: the same continuation join + paren strip as the
    # generator face — the two faces must never disagree.
    for line in _join_py_import_continuations(added):
        pym = _PY_IMPORT_RE.match(line)
        if pym:
            names = (_py_import_body(pym.group(1))
                     if pym.group(1) else (pym.group(2) or ""))
            for n in names.split(","):
                # the IMPORTED (source) name decides — `from m import
                # parse_config as pc` depends on parse_config; the local
                # alias is the generator face's concern
                n = n.strip().split(" as ")[0].strip().split(".")[-1]
                if n and n in defined:
                    imported.add(n)
    # RR20-05: Rust statements join across lines (grouped imports)
    # before matching; python's per-line scan is complete above.
    for stmt in _rs_use_statements(added):
        rsm = _RS_USE_RE.match(stmt)
        if rsm:
            # RR14-08: the three idiomatic shapes the old tail-only
            # grab refused — group imports (`p::{A, B}`, the tail was
            # the literal "{A, B}"), re-exports (`pub use`, never
            # matched), and aliases (`A as B`, tail was "A as B").
            body = rsm.group(1).strip()
            if "{" in body and "}" in body:
                inner = body[body.find("{") + 1: body.rfind("}")]
                for item in _split_group_items(inner):
                    for leaf in _use_leaf_names(item):
                        if leaf in defined:
                            imported.add(leaf)
            else:
                tail = body.split("::")[-1].strip().split(" as ")[0].strip()
                if tail in defined:
                    imported.add(tail)
    return imported


_KEY_RE = re.compile(rf"^\s*({_IDENT})\s*[:=]")


def _keys_in_added(added: str) -> set[str]:
    """Config keys the future patch edits (``key:`` / ``key =`` assignments)."""
    keys: set[str] = set()
    for line in added.split("\n"):
        m = _KEY_RE.match(line)
        if m:
            keys.add(m.group(1))
    return keys


# ---------------------------------------------------------------------------
# public API
# ---------------------------------------------------------------------------


def extract_future_obligations(
    *,
    resolved_text: str,
    future_commits: "list[ReplayCommit]",
    patches: "dict[str, bytes]",
) -> FutureObligations:
    """Derive future obligations from the future source commits' patches.

    Args:
        resolved_text: the candidate resolution text (to learn what symbols it
            defines — only names the resolution PROVIDES can be "expected to
            survive" by a later commit).
        future_commits: the region-touching future commits (oldest-first).
        patches: a mapping from commit OID → its path-filtered patch bytes. The
            caller fetches these via ``git.commit_patch``; passing them in keeps
            this function pure and testable without a repo.

    Returns a :class:`FutureObligations`, possibly empty when no future commit
    depends on anything the resolution defines. Never raises.
    """
    if not future_commits or not resolved_text:
        return FutureObligations()
    try:
        defined = _defined_symbols(resolved_text)
    except Exception:  # noqa: BLE001
        return FutureObligations()
    if not defined:
        # The region defines no named symbols (e.g. a config block); we can
        # still derive key-edit obligations, but no symbol-survival ones.
        defined = set()

    obligations: list[FutureObligation] = []
    seen: set[tuple[str, str]] = set()  # (kind, name) dedup
    for commit in future_commits:
        patch = patches.get(commit.oid) or b""
        added = _patch_added_text(patch)
        if not added:
            continue
        subject = commit.subject
        # RR17-09: the import set is computed ONCE — an imported
        # symbol is one dependency, not two (the old shape emitted
        # BOTH an `import` and a `symbol_survival` obligation for
        # the same name, and each pair burned two of the eight
        # _MAX_OBLIGATIONS prompt slots).
        imported_syms = _imports_from_added(added, defined)
        # Symbol survival: the future commit references a name we
        # define (an import IS that reference — not a second one).
        for sym in sorted(
                _references_in_added(added, defined) - imported_syms):
            key = ("symbol_survival", sym)
            if key in seen:
                continue
            seen.add(key)
            obligations.append(FutureObligation(
                kind="symbol_survival", symbol=sym,
                commit_subject=subject, required=True,
            ))
        # Imports: the future commit imports a name we define.
        for sym in sorted(imported_syms):
            key = ("import", sym)
            if key in seen:
                continue
            seen.add(key)
            obligations.append(FutureObligation(
                kind="import", symbol=sym,
                commit_subject=subject, required=True,
            ))
        # Key edits: the future commit edits a config key (advisory).
        # RR17-09: EARNED by the file — `ident =` / `ident:` matches
        # ordinary local assignments in code files (i = 0, let mut x),
        # and a code patch's locals flooded the advisory key-edit
        # list, starving the eight-slot budget the required
        # obligations live in. Only CONFIG-file patches contribute.
        if _patch_is_config(patch):
            for key_name in sorted(_keys_in_added(added)):
                ko = ("key_edit", key_name)
                if ko in seen:
                    continue
                seen.add(ko)
                obligations.append(FutureObligation(
                    kind="key_edit", key=key_name,
                    commit_subject=subject, required=False,
                ))
    # RR20-06: priority-ordered allocation — a required constraint
    # (symbol_survival / import: a later commit FAILS TO COMPILE
    # without it) must never be displaced by advisory key edits
    # under the _MAX_OBLIGATIONS cap. The old linear slice took
    # encounter order, so a config-heavy earlier commit saturated
    # the budget and the required obligations of later commits were
    # sliced away — obligations_satisfied saw NO required symbols
    # and a candidate deleting them passed clean (the next replayed
    # commit then failed with the import the engine never demanded).
    # Required first (encounter order stable within each class).
    _req = [o for o in obligations if o.required]
    _adv = [o for o in obligations if not o.required]
    # RR37-08: the cap lives at RENDER time ONLY — the collection stays
    # whole so obligations_satisfied checks every obligation (the
    # obligations.py law: "The VALIDATOR still checks every obligation;
    # only the prompt listing is capped"); required-first ordering keeps
    # the rendered head the load-bearing ones.
    return FutureObligations(obligations=_req + _adv)


def obligations_satisfied(
    obligations: FutureObligations, resolved_text: str
) -> tuple[bool, list[str]]:
    """Check a candidate's resolved text against the future obligations.

    Returns ``(satisfied, dropped)``. ``dropped`` lists the required symbol names
    the candidate no longer defines (a survival/import obligation violated). Key
    edits are advisory and never flag a drop. Symbol survival is checked by
    re-deriving the candidate's defined names: if a required symbol is missing,
    the candidate deleted/renamed it and would break the later commit.
    """
    required = obligations.required_symbols
    if not required:
        return True, []
    try:
        candidate_defs = _defined_symbols(resolved_text)
    except Exception:  # noqa: BLE001
        return True, []  # can't tell → don't block (advisory)
    dropped = sorted(required - candidate_defs)
    return (not dropped, dropped)
