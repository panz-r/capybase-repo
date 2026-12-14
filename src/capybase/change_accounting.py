"""Change accounting: derive the actionable obligations when a merge candidate
copies one side verbatim.

The preservation heuristic flags any resolution that exactly equals one side.
But "candidate == one side" is not itself proof of a lost intent — the other
side's base-relative changes may be:

- already present in the copied side (EQUIVALENT — the copy is correct);
- comment/documentation-only (DEFERRED — the comment pass handles them);
- formatting/trivia (IGNORED — no semantic content);
- genuinely missing executable code (MISSING — the actionable case).

This module computes the *specific* missing obligations so the CEGIS repair
loop can give the model a constructive counterexample ("integrate THIS line")
instead of the generic "you copied one side" feedback that small models can't
act on (they re-propose the same side and converge).

Pure of I/O. Line-based diff (difflib) with whitespace-normalized comparison,
so a re-indented line matches as PRESENT rather than MISSING. This is the
pragmatic starting point; a structural/AST-anchored representation is a
future refinement (the line-based fallback is deliberately conservative — it
only flags a line MISSING when no whitespace-normalized form of it appears in
the candidate, scoped to the changed line's TOML table when a table header
governs it).

The change channels (the design's "split changes into channels"):

  executable  — real code; the actionable missing changes
  comment     — /// // //! # → deferred (not a code-phase obligation)
  directive   — #[...] attributes → executable-significant (kept as obligations)
  formatting  — pure whitespace/punctuation → ignored (no obligation)
"""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass


# ---------------------------------------------------------------------------
# The obligation record
# ---------------------------------------------------------------------------


#: The channels a base-relative change can fall into.
CHANNELS = frozenset({"executable", "comment", "directive", "formatting"})

#: The disposition of a change relative to the candidate.
STATUSES = frozenset({"MISSING", "PRESENT", "DROPPED_DELETION"})


@dataclass(frozen=True)
class BranchObligation:
    """One base-relative change from the dropped side, classified + located.

    ``line`` is the verbatim changed line. Its channel is re-derived
    at the point of use (``classify_channel``) — an actionable
    code-phase obligation is executable/directive, deferred/ignored is
    comment/formatting. ``status`` is MISSING (absent from the candidate —
    the actionable signal), PRESENT (already accounted for — no obligation),
    or DROPPED_DELETION (the whole-file deletion arm's marker — RR51-08
    added it to the vocabulary it had omitted).
    ``side`` is which branch introduced it ("current" or "replayed").

    ``exclusive`` is True when the candidate already has a line at the same
    structural position (same leading identifier — field name, assignment
    target, function name) with a DIFFERENT value. This means the two sides
    propose mutually-exclusive alternatives (e.g. two type signatures for the
    same field: ``PhantomData<fn(Msg) -> St>`` vs ``PhantomData<fn() -> St>``).
    An exclusive obligation is NOT an integration task — the model should
    CHOOSE one side's value (both are valid), not try to combine them. Telling
    a small model to "integrate" an exclusive conflict is asking for the
    impossible, which is why it re-proposes the same side and converges.
    """
    line: str
    status: str
    side: str
    # The operation: "added" (line is new in the branch vs base) or "removed"
    # (line was in base, the branch deleted it). A removed line that's missing
    # from the candidate is usually fine (the branch intended to delete it); an
    # added line that's missing is the actionable case.
    operation: str = "added"
    exclusive: bool = False


# ---------------------------------------------------------------------------
# Channel classification
# ---------------------------------------------------------------------------


#: Rust/JS/TS attributes and compiler directives — executable-significant.
#: In Rust these are #[derive(...)], #[cfg(...)], #[allow(...)], etc. In
#: Python decorators (@dec) and type comments. These affect compilation /
#: generated code, so they are NOT deferred like ordinary comments.
_DIRECTIVE_RE = re.compile(
    r"^\s*#\["
    r"|" r"^\s*#!\["  # inner attributes #![...]
    r"|" r"^\s*@"      # Python decorators
)

#: Comment markers across supported languages.
_COMMENT_RE = re.compile(
    r"^\s*("
    r"///?"        # Rust doc + line comment: /// //!
    r"|" r"//!"    # Rust inner doc
    r"|" r"//"     # C-family line comment
    r"|" r"#"      # Python/shell line comment (but NOT #[ or @)
    r"|" r"/\*"    # C-family block comment open
    r"|" r"\*/"    # block close
    r"|" r"\*"     # block-comment continuation lines
    r")"
)

#: Pure formatting — whitespace, braces, parens, semicolons, commas. These carry
#: no semantic content and create no obligation when dropped.
_FORMATTING_RE = re.compile(r"^[\s{}()\[\];,]*$")



_PY_TRIPLE = ('"""', "'''")


def _docstring_mask(lines: "list[str]") -> "list[bool]":
    """RR20-27: which lines sit inside a python triple-quoted span
    (a docstring or a multi-line string literal). Line-LOCAL channel
    classification cannot see spans - the opener line reads as prose
    but the BODY lines classify executable, manufacturing phantom code
    obligations for docstring edits (the report's 15-line docstring
    -> 13 MISSING body-line obligations rejecting valid candidates)
    while the deferred-comment ledger never received them either. The
    triple-quote delimiters occur only in python-family text, so the
    mask is inert for other languages. Heuristic tier: diff lines are
    fragments, escapes and mixed-quote interleavings approximate.
    """
    mask = [False] * len(lines)
    open_q = None
    for i, ln in enumerate(lines):
        if open_q is None:
            for q in _PY_TRIPLE:
                if q in ln:
                    mask[i] = True
                    if ln.count(q) % 2 == 1:
                        open_q = q       # multi-line span opened
                    break
        else:
            mask[i] = True
            if open_q in ln:
                open_q = None           # span closed on this line
    return mask


_HUNK_RE = re.compile(r"^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@")


def _iter_changed_with_doc_mask(diff, base_lines, other_lines):
    """RR35-06: walk a unified diff yielding ``(op, changed, in_doc)``
    with the docstring mask computed on the REAL texts, not the diff
    sequence. The old mask walked the +/- lines themselves — but
    ``unified_diff(..., n=0)`` emits ZERO context, so a docstring
    BODY edit whose opener is unchanged on both sides never
    presented the opener to the sequence walk: RR20-27's mask never
    opened, the body line classified EXECUTABLE (a phantom code
    obligation rejecting valid candidates) and the deferred-comment
    ledger never received the edit either — the harm reappearing in
    the one geometry the sequence mask cannot reach. The hunk
    headers translate each changed line to its own side's index:
    ``+`` lines read the other-side mask (their true position in
    ``other_lines``), ``-`` lines the base-side mask. Strictly more
    correct than the sequence walk, too — a span whose CLOSER sits
    outside the diff no longer masks code lines forever."""
    for op, changed, in_doc, _side_idx in _iter_changed_with_side_idx(
            diff, base_lines, other_lines):
        yield (op, changed, in_doc)


def _iter_changed_with_side_idx(diff, base_lines, other_lines):
    """The same walk yielding a fourth member: the changed line's
    OWN-SIDE index (``+`` lines their true position in
    ``other_lines``, ``-`` lines their position in ``base_lines``).
    The hunk counters already hold it for the mask; the PRESENT
    test's table scoping reads it because a first-occurrence index
    of a duplicated line lands on the unchanged twin under the
    earlier table, not on the addition."""
    base_doc = _docstring_mask(base_lines)
    other_doc = _docstring_mask(other_lines)
    b_pos = o_pos = 0
    seen_hunk = False
    for line in diff:
        # `--- `/`+++ ` are file headers ONLY before the file's first
        # @@ — hunk-body content that spells the header (a removed
        # `-- sanity check` line, the SQL/Lua comment shape) must fall
        # through to its +/- arm, or the line is lost AND the hunk's
        # position counters stall (every following line reads the
        # previous index's mask). RF-725's law at this walk.
        if not seen_hunk and line.startswith(("+++", "---")):
            continue
        m = _HUNK_RE.match(line)
        if m:
            seen_hunk = True
            b_pos, o_pos = int(m.group(1)) - 1, int(m.group(2)) - 1
            continue
        if line.startswith("+"):
            in_doc = (other_doc[o_pos]
                      if 0 <= o_pos < len(other_doc) else False)
            o_pos += 1
            yield ("added", line[1:], in_doc, o_pos - 1)
        elif line.startswith("-"):
            in_doc = (base_doc[b_pos]
                      if 0 <= b_pos < len(base_doc) else False)
            b_pos += 1
            yield ("removed", line[1:], in_doc, b_pos - 1)


def classify_channel(line: str) -> str:
    """Classify a single line into a change channel.

    Priority: directive (#[...]/@dec) before comment (# is checked AFTER #[),
    because a Rust ``#[cfg(...)]`` starts with ``#`` but is a directive, not a
    comment. Formatting (pure punctuation) is checked last.
    """
    if not line.strip():
        return "formatting"
    if _DIRECTIVE_RE.match(line):
        return "directive"
    if _COMMENT_RE.match(line):
        return "comment"
    if _FORMATTING_RE.match(line):
        return "formatting"
    return "executable"


# ---------------------------------------------------------------------------
# The core: derive missing obligations from a one-sided copy
# ---------------------------------------------------------------------------


def _norm(line: str) -> str:
    """Whitespace-normalized form for PRESENT comparison (re-indented matches)."""
    return " ".join(line.split())


#: Extract the leading structural identifier from a code line — the field name,
#: assignment target, or function/variable name that anchors the line's position.
#: Used to detect EXCLUSIVE conflicts: when the candidate and the missing
#: obligation share the same anchor but differ in value, they're mutually-
#: exclusive alternatives (e.g. ``_marker: PhantomData<fn(Msg) -> St>`` vs
#: ``_marker: PhantomData<fn() -> St>`` — same field, different type).
#: RR-N-49: control-flow statements are never structural anchors — the old
#: regex captured the keyword itself ("if ok {" anchored "if"), so every
#: control statement in a file collided on one anchor per keyword and every
#: such addition read as an exclusive choice against the first one.
_CONTROL_FLOW_KEYWORDS = frozenset({
    "if", "else", "elif", "while", "for", "loop", "match", "return",
    "break", "continue", "yield", "try", "except", "catch", "finally",
    "throw", "raise", "switch", "case", "default",
})

#: RR-N-49: C/C++ builtin type tokens — after consuming ``const``/``static``,
#: the declarator's type precedes the name (``const int A``, ``static
#: uint32_t x``); skipping them anchors the NAME, not the type (without
#: this, every ``const int`` collided on "int" — the keyword-anchor disease
#: under a new label).
_ANCHOR_TYPE_TOKENS = frozenset({
    "int", "char", "long", "short", "float", "double", "bool", "void",
    "auto", "unsigned", "signed", "size_t", "ssize_t", "wchar_t",
    "int8_t", "int16_t", "int32_t", "int64_t",
    "uint8_t", "uint16_t", "uint32_t", "uint64_t",
})

#: RR-N-49: declaration/item keywords. When the extracted identifier IS one
#: of these, the regex backtracked out of keyword consumption (the pattern
#: after the keyword held no identifier — ``let (a, b) = t;`` destructuring):
#: the keyword itself must not become the anchor (the one-family-per-keyword
#: disease surviving in pattern shapes).
#:
#: RR35-01 (RF-709): the ONE declaration-keyword table, both anchor seats
#: consuming it — the frozenset here AND _ANCHOR_RE's keyword group (BUILT
#: from this table below, so the two seats cannot diverge). The original
#: set was a Python/Rust vocabulary; the machine's supported languages
#: include js/ts/go/java/csharp/kotlin, whose declaration spellings
#: (``function``/``func``/``fun``/``export``/``interface``/``type``/access
#: modifiers/``package``/``sub``/``namespace``) leaked as the ANCHOR itself:
#: two different top-level functions in a .go/.js file both anchored
#: ``func``/``function`` and collided into one "exclusive family" — a
#: one-side copy that dropped the other branch's entire addition laundered
#: into GENERIC_EXCLUSIVE and PASSED (the keyword-never-an-anchor law, line
#: ~248, violated for every non-Python/Rust spelling). Adding a language
#: means adding rows HERE, never a second spelling at the regex.
_DECL_KEYWORDS = frozenset({
    # the RR-N-49 python/rust/c set
    "let", "mut", "const", "static", "var", "val",
    "fn", "def", "class", "struct", "enum", "impl",
    # RR35-01, one row more: a macro's head is `macro_rules! name {` —
    # without the row every macro definition anchored the keyword
    # itself, and a side's ADDED macro read exclusive against any
    # other macro the candidate held (a dropped definition passed)
    "macro_rules",
    "trait",   # RR22-03 observation, closed: traits anchor on their NAME
    # RR35-01: the multi-language declaration spellings —
    # js/ts (function, export), go (func, type, interface, package),
    # java/c#/kotlin (fun + the access modifiers), perl (sub),
    # c++ (namespace)
    "function", "func", "fun", "export", "interface", "type",
    "public", "private", "protected", "internal", "package",
    "sub", "namespace",
})

#: RF-709: the anchor regex's keyword group, BUILT from the table — one
#: spelling, both seats. REPEATED (``export const x`` / ``public static
#: void f`` / ``let mut n`` consume every leading keyword before the
#: captured identifier), subsuming the old hand-cased
#: ``let\\s+(?:mut\\s+)?`` / ``static\\s+(?:mut\\s+)?`` forms.
_KEYWORD_GROUP = r"(?:(?:%s)\s+)*" % "|".join(
    map(re.escape, sorted(_DECL_KEYWORDS)))

_ANCHOR_RE = re.compile(
    r"^\s*(?:pub(?:\s*\([^)]*\))?\s+)?"  # RR22-03: pub + scoped visibility
    r"(?:async\s+)?(?:unsafe\s+)?(?:extern\s+)?"                 # modifiers
    + _KEYWORD_GROUP +                                          # keyword (optional)
    r"([A-Za-z_]\w*)"                                           # the identifier
)

#: Import/use/include statements. For these the anchor is the FULL import path
#: (``crate::a`` vs ``crate::b`` are DIFFERENT additions, not exclusive), not
#: just the ``use`` keyword (which would make every import look exclusive).
_IMPORT_RE = re.compile(
    r"^\s*(?:pub(?:\s*\([^)]*\))?\s+)?"  # RR22-03: pub(crate) use too
    r"(?:use\s+|import\s+|from\s+|#include\s+)"                 # import keyword
    r"(.+?)"                                                     # the path
    r"\s*(?:;|::\{|\s+as\s|$)"                                   # terminator
)


def _anchor_of(line: str) -> str:
    """The leading structural identifier of a line (for exclusive-conflict
    detection). Returns "" when the line has no clear anchor.

    For import/use/include statements, the anchor is the full import path
    (so ``use crate::a;`` and ``use crate::b;`` are DIFFERENT — both can
    coexist). For other statements, it's the field/var/function name (so
    ``_marker: PhantomData<fn(Msg) -> St>`` and ``_marker: PhantomData<fn() -> St>``
    share the anchor ``_marker`` → exclusive).

    RR-N-49 — A KEYWORD IS NEVER AN ANCHOR: variable declarations anchor
    on the declared NAME (``let mut count`` → ``count``, ``pub const CAP``
    → ``CAP``), control-flow statements have NO anchor (``if ok {`` → ""
    — every ``if`` in a file is not one exclusive family), and C/C++ typed
    declarators skip the type token to the name (``const int A`` → ``A``).
    """
    # Imports: anchor on the full path, not the keyword.
    m = _IMPORT_RE.match(line)
    if m:
        return "import:" + m.group(1).strip().rstrip(";").strip()
    m = _ANCHOR_RE.match(line)
    if not m:
        return ""
    ident = m.group(1)
    if ident == "pub":
        # RR22-03: a malformed qualifier leaking as the anchor — every
        # pub-scoped item must NOT collapse onto one exclusive family
        return ""
    if ident in _CONTROL_FLOW_KEYWORDS:
        return ""
    # RR35-01: the keyword suppression — UNLESS the identifier is
    # immediately followed by ':' (``type: String,`` — a struct/object
    # FIELD genuinely named after the keyword, always field-shape in
    # every supported language; the backtrack shapes ``let (a, b)`` /
    # a bare ``type`` are never colon-followed).
    if ident in _DECL_KEYWORDS and line[m.end():m.end() + 1] != ":":
        return ""
    # C/C++ typed declarators: skip type tokens to the declared name
    # (multi-token types — ``unsigned int x`` — skip repeatedly).
    pos = m.end()
    while ident in _ANCHOR_TYPE_TOKENS:
        m2 = re.match(r"\s*([A-Za-z_]\w*)", line[pos:])
        if not m2:
            return ""  # pointer-shaped declarator etc. — no anchor
        ident = m2.group(1)
        pos += m2.end()
    return ident


_ITEM_DEF_RE = None  # compiled lazily to avoid import cost at module load

# the one "is this a definition" keyword family (branch_intent._DEF_KEYWORDS):
# a second spelling per module had drifted — the family knew interface,
# function and func while this check did not, so a TypeScript interface, a TS
# function or a Go func head was a STATEMENT here, and in
# _audit_hunk_transformations a sibling definition sharing its compound
# suffix read as a rename (the rename-exclusivity guard fired against clean
# sibling definitions — the Rust shape of that defect, EXTEND-85).
from capybase.branch_intent import _DEF_KEYWORDS

#: The keyword-only leg's alternation: the family MINUS its two Python
#: heads (the Python leg below asks for the name the head defines — a bare
#: ``class`` is not a head) plus this module's own Rust additions.
#: ``macro_rules!`` rides outside the alternation: the closer is ``\b``,
#: which needs a word character after the keyword, and the canonical
#: spelling ends in ``!`` (``macro_rules! counters {`` — neither the
#: ``!`` nor the space is a word character), so the member could never
#: match there; the prefix is tested on its own line in
#: :func:`_is_item_definition`.
_ITEM_HEAD_KEYWORDS = "|".join(
    k for k in (*_DEF_KEYWORDS, "impl", "mod")
    if k not in ("def", "class"))


def _is_item_definition(line: str) -> bool:
    """True for a Rust/C/Python item DEFINITION head (fn/struct/enum/
    trait/impl/const/type/class/def/macro_rules!). Sibling definitions
    legitimately share signatures (overload families, generated table
    fns)."""
    import re as _re
    s = (line or "").strip()
    if not s:
        return False
    # RR21-39: extern's ABI string is OPTIONAL (bare `extern fn` is
    # the implicit-"C"-ABI idiom) — the old extern\s+\S+\s+ let \S+
    # eat the `fn` keyword itself, so every bare extern fn header
    # classified as a STATEMENT (sibling FFI definitions then read as
    # mutual renames through their shared signatures, arming the
    # rename-exclusivity guard against clean additions).
    return bool(_re.match(
        r"^(?:pub(?:\s*\([^)]*\))?\s+)?(?:pub\s+)?"
        r"(?:async\s+|unsafe\s+|extern(?:\s+\"[^\"]+\")?\s+)*"
        r"(?:" + _ITEM_HEAD_KEYWORDS + r")\b",
        s)
        or _re.match(r"^\s*(?:async\s+)?def\s+\w+|^\s*class\s+\w+", s)
        # a macro head's keyword ends in ``!``, which cannot sit in
        # the \b-closed alternation above — the prefix alone decides
        or s.startswith("macro_rules!"))


_CONTAINER_HEAD_RE = re.compile(
    r"^\s*(?:pub(?:\s*\([^)]*\))?\s+)?(?:unsafe\s+|async\s+)*"
    r"(?:impl|trait|class|fn)\s+[A-Za-z_<(\[]"
)
_TOML_TABLE_HEADER_RE = re.compile(
    r"^\s*(\[\[?\s*[A-Za-z0-9_.\-\"'()\s]+\s*\]?\]?)\s*(?:#.*)?$"
)


def _is_toml_table_header(line: str) -> str | None:
    """Return normalized TOML table header (e.g. ``[dependencies]`` or
    ``[[bin]]``) when ``line`` is a standalone TOML table header, else None."""
    s = line.strip()
    if not s.startswith("["):
        return None
    # Strip trailing inline comment outside quotes
    if "#" in s:
        in_q = None
        for idx_c, ch in enumerate(s):
            if ch in ('"', "'") and (idx_c == 0 or s[idx_c - 1] != "\\"):
                in_q = None if in_q == ch else (ch if in_q is None else in_q)
            elif ch == "#" and in_q is None:
                s = s[:idx_c].rstrip()
                break
    if s.startswith("[[") and s.endswith("]]") and len(s) > 4:
        inner = s[2:-2].strip()
        if inner and "=" not in inner and "\n" not in inner:
            return f"[[{inner}]]"
    elif (s.startswith("[") and s.endswith("]") and not s.startswith("[[")
          and len(s) > 2):
        inner = s[1:-1].strip()
        # Exclude JSON/Python/Rust list literals like ["a", "b"] or [1, 2]
        if (inner and "=" not in inner and "," not in inner
                and not (inner.startswith('"') and inner.endswith('"'))
                and not (inner.startswith("'") and inner.endswith("'"))):
            return f"[{inner}]"
    return None


def _toml_section_map(lines: list[str]) -> list[str | None]:
    """Per line, the TOML table header governing it — the nearest
    header line above (the header lines themselves None, top level
    None). The cheap forward form of _enclosing_container's TOML leg
    for the seats that ask it per line: presence is decided IN THE
    TABLE the changed line targets, and the same key under
    [dependencies] and [dev-dependencies] is two containers."""
    section: str | None = None
    sections: list[str | None] = []
    for ln in lines:
        hdr = _is_toml_table_header(ln)
        if hdr is not None:
            section = hdr
            sections.append(None)
        else:
            sections.append(section)
    return sections


def _enclosing_container(lines: list[str], idx: int) -> str | None:
    """The nearest impl/trait/class/FN header enclosing line ``idx``,
    brace-depth walked; None at top level. RR14-05's sibling law:
    same-name items in DIFFERENT containers are siblings (impl Foo's
    ``new`` vs impl Bar's ``new``), never exclusive choices. The deep
    review's extension: FN headers are containers too — without them,
    two same-name LOCALS in different fns of one impl read as the
    same container and the later one was silently dropped as
    "exclusive" (probe: let v = 3 in fn c vanished from the genuine
    obligations). Rust fns (fn NAME) and C return-typed fns stay
    containerless (no finding has forced their tracking).
    RR18-19: Python's brace-less defs were containerless TOO, and
    _same_container_as_any treats None == None as the SAME
    container — so same-name locals in DIFFERENT python functions
    read as one scope and the dropped one was silently dismissed
    as an 'exclusive choice' (the report's retries=3 vs retries=10
    victim). The indentation walk finds the enclosing def/class/
    async-def header; braces now count on comment/string-stripped
    lines (f'{var}' and '{' literals corrupted the depth).
    RR28-22 (RF-685): the strip is the CANONICAL length-preserving
    mask, not the partial _STRIP_RE this walk grew — the regex
    covered double-quoted strings and SINGLE-line /* */ only, so
    char literals ('{'), single-quoted strings, f-string
    interiors, and MULTI-LINE block comments all leaked braces
    (probe: a multi-line comment carrying '}' inside fn a bound
    the anchor to the outer impl; a '}' literal collapsed depth
    to 0 and read top-level — the None == None exclusive-drop).
    "php" selects the masker's BOTH-comment-styles mode (# and //):
    the seat serves python and brace languages in one pass."""
    if 0 <= idx < len(lines):
        line = lines[idx]
        curr_indent = len(line) - len(line.lstrip())
        if curr_indent > 0:
            for j in range(idx - 1, -1, -1):
                prev = lines[j]
                stripped_prev = prev.strip()
                if not stripped_prev or stripped_prev.startswith("#"):
                    continue
                prev_indent = len(prev) - len(prev.lstrip())
                if prev_indent == 0 and not re.match(
                        r"^\s*(?:def|class|async\s+def)\s+"
                        r"[A-Za-z_]\w*", prev):
                    # RR40-04: an indent-0 NON-container statement is
                    # the module top-level boundary — a top-level
                    # indented structure (a multi-line dict/list)
                    # following it must NOT bind to the preceding def.
                    break
                if prev_indent < curr_indent and re.match(
                        r"^\s*(?:def|class|async\s+def)\s+"
                        r"[A-Za-z_]\w*", prev):
                    return " ".join(prev.split())
    from capybase.brace_utils import masked_lines as _masked_lines
    mlines = _masked_lines("\n".join(lines), "php")

    def _mcount(j: int) -> int:
        mln = mlines[j] if j < len(mlines) else lines[j]
        return mln.count("{") - mln.count("}")

    depth = 0
    for j in range(idx):
        depth += _mcount(j)
    if depth <= 0:
        # TOML [table] headers scope top-level key assignments so the same key
        # under [dependencies] and [dev-dependencies] lives in distinct
        # containers.
        if 0 <= idx < len(lines) and _is_toml_table_header(lines[idx]) is None:
            for j in range(idx - 1, -1, -1):
                hdr = _is_toml_table_header(lines[j])
                if hdr is not None:
                    return hdr
        return None
    d = depth
    for j in range(idx - 1, -1, -1):
        d -= _mcount(j)
        if d < depth and _CONTAINER_HEAD_RE.match(lines[j]):
            return " ".join(lines[j].split())
        if d <= 0:
            return None
    return None


def _same_container_as_any(
    changed: str, side_lines: list[str],
    res_lines: list[str], res_indices: list[int],
) -> bool:
    """True when the changed side line lives in the SAME enclosing
    container as any candidate line at its anchor (or both are
    top-level) — the exclusive-choice shape. A first-occurrence index
    locates the changed line in its own side (duplicate lines share a
    container by construction)."""
    try:
        sidx = side_lines.index(changed)
    except ValueError:  # pragma: no cover - diff lines come from the side
        return True
    cont = _enclosing_container(side_lines, sidx)
    return any(_enclosing_container(res_lines, i) == cont
               for i in res_indices)


def _is_invocation_line(line: str) -> bool:
    """True for a CALL/expression line (``foo(db).await?;``) — its
    trailing suffix matches every sibling call, which says nothing
    about exclusivity."""
    s = (line or "").strip()
    return bool(s) and (
        s.endswith(";") and "(" in s
        and not s.startswith(("use ", "pub ", "fn ", "let ", "return ", "#"))
        and "=" not in s.split("(")[0])


def _structural_suffix(line: str) -> str:
    """Everything AFTER the leading identifier in a line — the structural
    'shape' that remains when the name is stripped. Used to detect rename-type
    exclusive conflicts where two lines have DIFFERENT leading identifiers but
    the SAME trailing structure (e.g. ``Self { stream }`` vs ``Sse { stream }``
    — a type rename; the constructor body is identical)."""
    m = _ANCHOR_RE.match(line)
    if not m:
        return _norm(line)
    return _norm(line[m.end():])


#: Matches a brace-grouped item list line — either a full ``use path::{A, B}``
#: import OR a continuation line ``path::{A, B},`` from a multi-line use
#: statement. The key signal is ``identifiers::{comma, separated, items}``.
#: RR19-77: visibility-qualified forms (``pub(crate) use path::{...}``)
#: and pathless root imports (``use {a, b};``) parse too. A pathless
#: line REQUIRES the ``use`` keyword — without it a struct-literal line
#: (``Foo { a: 1 };``) would parse as an import list (the old mandatory
#: ``::`` excluded them; a bare optional prefix would not).
_IMPORT_LIST_RE = re.compile(
    r"^\s*(?:pub(?:\s*\([^)]*\))?\s+)?"
    r"(?:(?:use\s+)?([\w:]+)::|use\s*)"
    r"\s*\{([^}]*)\}"    # the brace-grouped item list
    r"\s*,?\s*;?\s*$"    # optional trailing comma/semicolon
)


def _is_import_list_line(line: str) -> bool:
    """True when the line is a ``use path::{A, B, C}`` import-list form."""
    return bool(_IMPORT_LIST_RE.match(line))


def _import_list_items(line: str) -> frozenset[str]:
    """The items inside a ``use path::{A, B, C}`` brace group, as a set.
    Returns an empty set when the line isn't an import-list form."""
    m = _IMPORT_LIST_RE.match(line)
    if not m:
        return frozenset()
    items = m.group(2)
    return frozenset(i.strip() for i in items.split(",") if i.strip())


#: Matches a ``#[derive(...)]`` or ``#[derive(...)]`` attribute and captures
#: the comma-separated trait list inside the parens. Handles both outer
#: (``#[derive(...)]``) and inner (``#![derive(...)]``) attributes.
_DERIVE_RE = re.compile(
    r"^\s*#!?\[derive\s*\(([^)]*)\)\]"
)


def _is_derive_attr(line: str) -> bool:
    """True when the line is a ``#[derive(...)]`` attribute."""
    return bool(_DERIVE_RE.match(line))


def _derive_trait_set(line: str) -> frozenset[str]:
    """The set of trait names inside a ``#[derive(Debug, Clone)]`` attribute.
    Returns an empty set when the line isn't a derive attribute."""
    m = _DERIVE_RE.match(line)
    if not m:
        return frozenset()
    traits = m.group(1)
    return frozenset(t.strip() for t in traits.split(",") if t.strip())


_TOML_KEY_ASSIGN_RE = re.compile(
    r"""^\s*(?:["'][A-Za-z0-9_.\-]+["']|[A-Za-z0-9_.\-]+)\s*=\s*(.+)$"""
)


def _toml_additive_items(line: str) -> frozenset[str]:
    """Extract normalized items from a TOML key assignment whose RHS is an
    array (``key = ["a", "b"]``) or an inline table carrying an array
    (``tokio = { version = "1", features = ["rt", "net"] }``). Returns an
    empty set for non-list assignments so scalar replacements stay exclusive."""
    m = _TOML_KEY_ASSIGN_RE.match(line.strip())
    if not m:
        return frozenset()
    rhs = m.group(1).strip()
    arr_body: str | None = None
    if rhs.startswith("["):
        am = re.match(r"^\[([^\]]*)\]", rhs)
        if am:
            arr_body = am.group(1)
    elif rhs.startswith("{") and "[" in rhs:
        am = re.search(r"\[([^\]]*)\]", rhs)
        if am:
            arr_body = am.group(1)
    if arr_body is None:
        return frozenset()
    items = []
    for raw in arr_body.split(","):
        s = raw.strip()
        if not s:
            continue
        if len(s) >= 2 and s[0] == s[-1] and s[0] in ('"', "'"):
            s = s[1:-1]
        if s:
            items.append(s)
    return frozenset(items)


def derive_missing_obligations(
    base: str, current: str, replayed: str, resolved: str,
) -> list[BranchObligation]:
    """When ``resolved`` equals one side, compute the OTHER side's base-relative
    changes that are absent from the resolved text.

    For genuine two-sided merges (resolved != either side), checks BOTH sides'
    additive changes against the candidate and flags any that are missing.
    This catches compile-valid wrong merges where the model synthesizes a merge
    but silently drops a branch's contribution.

    Returns the MISSING obligations (executable + directive only — comment
    changes are deferred to the comment pass and don't block the code candidate;
    formatting changes are ignored). PRESENT changes (already in the candidate)
    are NOT returned (no obligation).

    The returned list is the actionable set: each is a specific line the model
    should integrate (or mark equivalent/superseded). An empty result means the
    copy is fully accounted for — the preservation heuristic should PASS.
    """
    cur = current or ""
    rep = replayed or ""
    res = resolved or ""
    # Determine which side was copied (resolved == one side, whitespace-trimmed).
    # An empty resolved == empty side IS a copy (the model resolved to the
    # deletion side). Allow it when at least one side is non-empty (both empty
    # is a degenerate conflict with no signal).
    if res.strip() == cur.strip() and (cur.strip() or rep.strip()):
        copied_side, other_text, other_label = "current", rep, "replayed"
    elif res.strip() == rep.strip() and (rep.strip() or cur.strip()):
        copied_side, other_text, other_label = "replayed", cur, "current"
    else:
        # Genuine two-sided merge: check BOTH sides' additive changes.
        return _derive_missing_for_genuine_merge(base, cur, rep, res)

    # Diff base → other side: what did the dropped side change?
    base_lines = (base or "").splitlines()
    other_lines = other_text.splitlines()
    diff = difflib.unified_diff(base_lines, other_lines, lineterm="", n=0)

    # The candidate's normalized line set (for PRESENT detection).
    res_norm = {_norm(l) for l in res.splitlines() if l.strip()}
    # The candidate's anchor → line map (for EXCLUSIVE detection: a missing
    # line whose anchor matches a candidate line at the same position is an
    # alternative, not an addition).
    # RR14-05: per-anchor INDICES — one identifier may legally belong
    # to several items (sibling `new` constructors on different
    # impls); a first-line-only map called every later sharer an
    # exclusive. The indices feed the enclosing-container lookup that
    # separates siblings from same-scope exclusives.
    res_lines = res.splitlines()
    res_anchors: dict[str, list[int]] = {}
    for _i, l in enumerate(res_lines):
        a = _anchor_of(l)
        if a and l.strip():
            res_anchors.setdefault(a, []).append(_i)
    # The candidate's norms per TOML table (the PRESENT test is
    # table-scoped: the same key under [dependencies] and
    # [dev-dependencies] is two containers, so a whole-file set
    # certified an addition the candidate held only under the other
    # table — the copy shipped without it and nothing reported it).
    res_sections = _toml_section_map(res_lines)
    res_by_section: dict[str | None, set[str]] = {}
    for _i, l in enumerate(res_lines):
        if l.strip():
            res_by_section.setdefault(
                res_sections[_i], set()).add(_norm(l))
    other_sections = _toml_section_map(other_lines)

    obligations: list[BranchObligation] = []
    seen_norm: set[str] = set()  # dedupe by normalized content (a line modified
    #                                 in multiple contexts shouldn't appear twice)
    # RR20-27: docstring spans classify WHOLE (opener+body+closer ride
    # the comment channel). RR35-06: the mask rides the REAL text
    # indices (see _iter_changed_with_doc_mask) — the n=0 diff's
    # +/- sequence cannot see an opener that never changed.
    diff = list(diff)   # unified_diff is a generator; two walks need a list
    for op, changed, in_doc, side_idx in _iter_changed_with_side_idx(
            diff, base_lines, other_lines):
        channel = "comment" if in_doc else classify_channel(changed)
        # Deferred / ignored channels never produce a code-phase obligation.
        if channel in ("comment", "formatting"):
            continue
        # Dedupe: a line can appear in multiple diff hunks (e.g. the same field
        # in a struct definition + its constructor). Only the first occurrence
        # is an obligation; duplicates add noise without new signal.
        norm = _norm(changed)
        if norm in seen_norm:
            continue
        seen_norm.add(norm)
        # PRESENT if any whitespace-normalized form of the line is in the
        # candidate (re-indented additions count as accounted for) —
        # table-scoped for an addition under a TOML header, against the
        # candidate lines under the SAME header.
        status = "MISSING" if norm not in res_norm else "PRESENT"
        if op == "added" and status == "PRESENT":
            hdr = (other_sections[side_idx]
                   if 0 <= side_idx < len(other_sections) else None)
            if hdr is not None and norm not in res_by_section.get(hdr, ()):
                status = "MISSING"
        if op == "added" and status == "MISSING":
            # An ADDED line absent from the candidate = a dropped addition.
                # EXCLUSIVE detection: does the candidate already have a line
                # at the same structural anchor (same field/var/fn name) with a
                # DIFFERENT value? If so, this is a mutually-exclusive choice,
                # not an integration task — flag it so the feedback tells the
                # model to CHOOSE, not integrate.
                anchor = _anchor_of(changed)
                # RR14-05: the SIBLING law — an addition whose anchor
                # names an item living in a DIFFERENT container (impl
                # Bar's `new` vs the candidate's impl Foo's `new`) is
                # a sibling definition, not an exclusive choice. Same
                # container (or both top-level) keeps the exclusive
                # reading (the model chose between same-scope items).
                exclusive = bool(
                    anchor and anchor in res_anchors
                    and _same_container_as_any(
                        changed, other_lines, res_lines, res_anchors[anchor])
                )
                # Import-list refinement: two ``path::{a, b}`` lines with the
                # same path prefix but different brace items are ADDITIVE (one
                # adds items to the list), NOT exclusive — even though they
                # share the anchor. Shared items or a superset relation both
                # read additive (two lists growing one base list); only
                # DISJOINT item sets are a genuine replacement. This catches
                # ``util::{MapErrLayer, Oneshot}`` vs ``util::{BoxCloneService,
                # MapErrLayer, Oneshot}`` — the second ADDS BoxCloneService.
                if exclusive and _is_import_list_line(changed):
                    for res_line in res.splitlines():
                        if _norm(res_line) != norm and _is_import_list_line(res_line):
                            added_items = _import_list_items(changed)
                            cand_items = _import_list_items(res_line)
                            if added_items and cand_items and (
                                    added_items & cand_items
                                    or added_items >= cand_items
                                    or cand_items >= added_items):
                                exclusive = False  # shared/superset — additive
                                break
                # Derive-attribute refinement: two ``#[derive(...)]`` lines are
                # usually ADDITIVE (one adds traits to the set), not exclusive.
                # ``#[derive(Debug, Clone)]`` vs ``#[derive(Debug, Serialize)]``
                # share Debug → the second ADDS Serialize. Only flag exclusive
                # when the trait sets are completely DISJOINT (a genuine
                # Debug-vs-Clone choice where picking one is a semantic decision).
                # This mirrors the import-list superset check above.
                if exclusive and _is_derive_attr(changed):
                    missing_traits = _derive_trait_set(changed)
                    if missing_traits:
                        for res_line in res.splitlines():
                            if (_norm(res_line) != norm
                                    and _is_derive_attr(res_line)):
                                cand_traits = _derive_trait_set(res_line)
                                if cand_traits:
                                    # Any shared trait → additive (union), not
                                    # exclusive. The missing derive adds traits
                                    # the candidate doesn't have yet.
                                    if missing_traits & cand_traits:
                                        exclusive = False
                                        break
                                    # No overlap but one is a superset of the
                                    # other → also additive (replacement superset).
                                    if (missing_traits >= cand_traits
                                            or cand_traits >= missing_traits):
                                        exclusive = False
                                        break
                # TOML array / inline-table list refinement: two same-key TOML
                # list assignments sharing items (or superset) are ADDITIVE so
                # manifest_union can merge them; disjoint replacements stay
                # exclusive.
                if exclusive:
                    added_toml = _toml_additive_items(changed)
                    if added_toml:
                        for _i in res_anchors[anchor]:
                            cand_toml = _toml_additive_items(res_lines[_i])
                            if cand_toml and (
                                    added_toml & cand_toml
                                    or added_toml >= cand_toml
                                    or cand_toml >= added_toml):
                                exclusive = False
                                break
                # Rename-type exclusive: different leading identifiers but the
                # SAME trailing structure (e.g. ``Self { stream }`` vs
                # ``Sse { stream }`` — a type rename). When the anchors differ
                # but the structural suffix matches, it's still exclusive.
                # SCOPED per line kind (EXTEND-85): sibling DEFINITIONS sharing
                # a signature (the table fns of a schema module all end
                # ``(db: &Conn) -> Result<Done, Error> {``) are a
                # FAMILY, not renames of one another — and a CALL line's
                # ``(db).await?;`` suffix matches every sibling call. Only
                # apply the rename rule when the changed line is NOT an item
                # definition and NOT a call/await invocation.
                if not exclusive and not _is_item_definition(changed) \
                        and not _is_invocation_line(changed):
                    suffix = _structural_suffix(changed)
                    # RR14-01: rename exclusivity needs COMPOUND
                    # delimiters (a constructor body ``{ ... }`` or an
                    # argument group ``(...)``) — a bare type annotation
                    # (``: u32,``) or scalar literal (`` = 0;``) suffix
                    # is shared by every sibling field/variable of that
                    # type, and the old len>=4-only gate flagged them
                    # all as mutual renames, disabling the Tier-A
                    # codecs for plain field additions. Type-annotation
                    # suffixes are excluded even when compound
                    # (``: (u32, u32),`` carries parens legitimately).
                    if (suffix and len(suffix) >= 6
                            and any(c in suffix for c in "{(")
                            and not suffix.startswith(":")):
                        # RR27-04: the SIBLING law rides the rename
                        # leg too — the anchor-based exclusive site
                        # above requires _same_container_as_any, but
                        # this loop scanned EVERY candidate line: an
                        # identical helper call in a SIBLING function
                        # (let a = execute(&conn) in fn first vs the
                        # branch's let b = execute(&conn) for fn
                        # second) matched the suffix with a different
                        # anchor and read as a rename CHOICE — the
                        # dropped line silently abandoned as exclusive.
                        # The changed line must share the enclosing
                        # container with the matching candidate line.
                        try:
                            _sidx = other_lines.index(changed)
                        except ValueError:  # not a side line: no law
                            _sidx = None
                        for _ri, res_line in enumerate(res_lines):
                            if (_structural_suffix(res_line) == suffix
                                    and _norm(res_line) != norm
                                    and _anchor_of(res_line) != anchor
                                    and (_sidx is None
                                         or _enclosing_container(
                                             res_lines, _ri)
                                         == _enclosing_container(
                                             other_lines, _sidx))):
                                exclusive = True
                                break
                obligations.append(BranchObligation(
                    line=changed, status=status,
                    side=other_label, operation=op, exclusive=exclusive,
                ))
        elif op == "removed" and status == "PRESENT":
            # A REMOVED line still present in the candidate = a dropped
            # deletion. The other side intended to DELETE this line (e.g.
            # removed an unsafe fallback call), but the model copied the side
            # that kept it — the deletion was not applied. This is a genuine
            # obligation: the candidate should remove the line. (The analysis's
            # DELETE operation — previously invisible because removed lines
            # produced no "missing line" to request.)
            obligations.append(BranchObligation(
                line=changed, status="DROPPED_DELETION",
                side=other_label, operation="removed", exclusive=False,
            ))
    return obligations


def _value_substring_preserved(side_line: str, cand_norm: str, base_lines: list[str]) -> bool:
    """Check if a side's distinctive value content appears in the candidate line.

    For list/set assignments like ``ENABLED_SERVICES = ["core", "cli", "scheduler"]``,
    the distinctive content is the items NOT in the base (e.g. ``"scheduler"``).
    If those items appear in the candidate's merged line (e.g. a union), the
    side's contribution IS preserved even though the full line differs.
    """
    # Find the side's distinctive items: values in the side line that aren't
    # in any base line at the same anchor.
    side_stripped = side_line.strip()
    # Extract quoted strings and bare identifiers from the side line
    side_items = set(re.findall(r'"([^"]+)"', side_stripped))
    side_items |= set(re.findall(r"'([^']+)'", side_stripped))
    if not side_items:
        return False  # no distinctive items to check
    # Which items are NOT in the base? (Those are the side's additions.)
    # RR27-04: the docstring's own words — "not in any base line AT
    # THE SAME ANCHOR" — the old whole-file join stripped any item
    # that appeared ANYWHERE in the base (a comment's "developer"
    # killed a "dev" list item; the union then read unpreserved).
    side_anchor = _anchor_of(side_line)
    base_text = " ".join(
        b for b in base_lines if _anchor_of(b) == side_anchor)
    distinctive = {item for item in side_items if item not in base_text}
    if not distinctive:
        return False  # nothing distinctive — can't tell
    # Are ALL distinctive items in the candidate line? RR27-04:
    # QUOTE-ANCHORED whole-token match — items are extracted as
    # quoted strings, so the candidate must carry the item AS a
    # quoted token; the old bare substring let "auth" ride inside
    # "author" and certified an item the candidate never had.
    return all(f'"{item}"' in cand_norm
               or f"'{item}'" in cand_norm
               for item in distinctive)


def _derive_missing_for_genuine_merge(
    base: str, current: str, replayed: str, resolved: str,
) -> list[BranchObligation]:
    """For genuine two-sided merges: check BOTH sides' additive changes.

    When the candidate is a synthesized merge (not equal to either side), we
    can't use the one-sided-copy analysis. Instead, compute each side's
    base-relative ADDITIONS and check whether each appears in the candidate.
    Any additive change from either side that's MISSING from the candidate
    is a silently-dropped branch contribution.

    This catches compile-valid wrong merges: the model synthesizes a merge
    that compiles, but silently drops a variant, field, method, or import
    from one side. The BothSidesRepresentedValidator catches this at token-
    set granularity; this function produces the precise per-line counterexample.

    Only ADDITIONS are checked (not modifications/deletions) — exclusive
    choices and deletions are handled by the proof-class system.
    """
    res = resolved or ""
    base_lines = (base or "").splitlines()
    res_norm = {_norm(l) for l in res.splitlines() if l.strip()}

    # Build the candidate's anchor map for exclusive detection: if a side's
    # addition has the SAME anchor as an existing candidate line with a
    # DIFFERENT value, it's an exclusive choice (the model picked the other
    # side's value), not a dropped addition. Skip it.
    # RR14-05: per-anchor INDICES — a single first-line-per-identifier
    # map called every name-sharing sibling (a `new` constructor on a
    # SECOND impl) an exclusive choice and SILENTLY DROPPED its
    # obligation entirely (no line, no signal — the method simply went
    # missing from the merge). The indices feed the container lookup:
    # an anchor living in a DIFFERENT container is a sibling item, and
    # only same-container (or both top-level) anchors are exclusive.
    res_lines = res.splitlines()
    res_anchors: dict[str, list[int]] = {}
    for _i, l in enumerate(res_lines):
        a = _anchor_of(l)
        if a and l.strip():
            res_anchors.setdefault(a, []).append(_i)
    # The candidate's norms per TOML table — the same table-scoped
    # PRESENT test as the single-branch path (a second-table addition
    # whose twin text lives under the first was certified present over
    # the whole file and silently dropped from the merge).
    res_sections = _toml_section_map(res_lines)
    res_by_section: dict[str | None, set[str]] = {}
    for _i, l in enumerate(res_lines):
        if l.strip():
            res_by_section.setdefault(
                res_sections[_i], set()).add(_norm(l))

    obligations: list[BranchObligation] = []
    seen_norm: set[str] = set()

    for side_text, side_label in ((current, "current"), (replayed, "replayed")):
        side_lines = (side_text or "").splitlines()
        side_sections = _toml_section_map(side_lines)
        diff = list(difflib.unified_diff(
            base_lines, side_lines, lineterm="", n=0))
        # RR20-27: docstring spans classify WHOLE here too — RR35-06's
        # law at this THIRD seat (the same iterator as the single-
        # branch walk): the mask rides the REAL text indices (the
        # n=0 sequence cannot see an opener that never changed), and
        # the --- / +++ skips consult hunk state (content that spells
        # a header is a +/- line).
        for op, changed, in_doc, side_idx in _iter_changed_with_side_idx(
                diff, base_lines, side_lines):
            if op != "added":
                continue
            channel = "comment" if in_doc else classify_channel(changed)
            if channel in ("comment", "formatting"):
                continue
            norm = _norm(changed)
            if norm in seen_norm:
                continue
            # Is this side's addition present in the candidate?
            # Table-scoped for an addition under a TOML header (the
            # same two-container law as the single-branch path).
            present_norms = res_norm
            hdr = (side_sections[side_idx]
                   if 0 <= side_idx < len(side_sections) else None)
            if hdr is not None:
                present_norms = res_by_section.get(hdr, ())
            if norm in present_norms:
                continue  # PRESENT — no obligation
            # Exclusive check: does the candidate already have a line at the
            # same anchor with a DIFFERENT value? If so, this is a mutually-
            # exclusive choice (the model picked the other side), not a
            # dropped addition. Skip it — the proof-class system handles these.
            # RR14-05: only when the candidate's anchor lives in the SAME
            # container (or both top-level) — a sibling item in a different
            # impl/trait/class is an addition to integrate, never a choice.
            anchor = _anchor_of(changed)
            if (anchor and anchor in res_anchors
                    and _same_container_as_any(
                        changed, side_lines, res_lines,
                        res_anchors[anchor])):
                # Subtle case: the candidate line at this anchor might be a
                # UNION of both sides' values (e.g. a merged list/set). If
                # the side's distinctive content (the part that differs from
                # base) appears as a substring of any candidate line at this
                # anchor, it's preserved, not dropped.
                if any(_value_substring_preserved(
                        changed, res_lines[_i], base_lines)
                        for _i in res_anchors[anchor]):
                    continue  # value IS in a merged line — not dropped
                # RR19-76: the single-branch path's two refinements,
                # which this genuine-merge path lacked — additive
                # import lists and derive traits sharing an anchor are
                # NOT exclusive choices (the model kept one side's list
                # and dropped the other's ITEMS): the dropped side
                # falls through to MISSING, where the fixup codecs
                # synthesize the union.
                exclusive = True
                if _is_import_list_line(changed):
                    added_items = _import_list_items(changed)
                    for _i in res_anchors[anchor]:
                        cand_items = _import_list_items(res_lines[_i])
                        if added_items and cand_items and (
                                added_items & cand_items
                                or added_items >= cand_items
                                or cand_items >= added_items):
                            # shared items or a superset: both lists grow
                            # one base list (the union is the natural
                            # merge — the report's {Foo,Bar} vs
                            # {Foo,Baz} shape, where the superset-only
                            # test would still read exclusive); only
                            # DISJOINT items are a genuine replacement
                            exclusive = False
                            break
                elif _is_derive_attr(changed):
                    missing_traits = _derive_trait_set(changed)
                    if missing_traits:
                        for _i in res_anchors[anchor]:
                            cand_traits = _derive_trait_set(res_lines[_i])
                            if cand_traits and (
                                    missing_traits & cand_traits
                                    or missing_traits >= cand_traits
                                    or cand_traits >= missing_traits):
                                exclusive = False  # shared/superset — additive
                                break
                else:
                    added_toml = _toml_additive_items(changed)
                    if added_toml:
                        for _i in res_anchors[anchor]:
                            cand_toml = _toml_additive_items(res_lines[_i])
                            if cand_toml and (
                                    added_toml & cand_toml
                                    or added_toml >= cand_toml
                                    or cand_toml >= added_toml):
                                exclusive = False  # shared/superset — additive
                                break
                if exclusive:
                    continue  # exclusive choice — not a dropped addition
            # MISSING — this side's addition was dropped from the merge.
            seen_norm.add(norm)
            obligations.append(BranchObligation(
                line=changed, status="MISSING",
                side=side_label, operation="added", exclusive=False,
            ))
    return obligations


def derive_deferred_comments(
    base: str, current: str, replayed: str, resolved: str,
) -> list[BranchObligation]:
    """The comment-channel changes from the dropped side (deferred to the
    comment-reconciliation pass).

    These do NOT block the executable candidate, but they are recorded so the
    comment pass knows the dropped side introduced comment changes that need
    reconciling. Returns only the MISSING comment obligations (comment changes
    already present in the candidate are satisfied).
    """
    cur = current or ""
    rep = replayed or ""
    res = resolved or ""
    if res.strip() == cur.strip() and (cur.strip() or rep.strip()):
        other_text, other_label = rep, "replayed"
    elif res.strip() == rep.strip() and (rep.strip() or cur.strip()):
        other_text, other_label = cur, "current"
    else:
        return []

    base_lines = (base or "").splitlines()
    other_lines = other_text.splitlines()
    diff = difflib.unified_diff(base_lines, other_lines, lineterm="", n=0)
    res_norm = {_norm(l) for l in res.splitlines() if l.strip()}

    deferred: list[BranchObligation] = []
    # RR20-27: docstring spans ride the deferred ledger WHOLE (body
    # lines are comment-channel here too - a stateless check dropped
    # them from the comment reconciliation pass entirely). RR35-06:
    # the mask rides the REAL text indices (the same iterator as the
    # obligation walk — a body edit with an unchanged opener reaches
    # THIS ledger now).
    diff = list(diff)   # unified_diff is a generator; two walks need a list
    for op, changed, in_doc in _iter_changed_with_doc_mask(
            diff, base_lines, other_lines):
        if op != "added":
            continue  # removed comments aren't obligations
        if not in_doc and classify_channel(changed) != "comment":
            continue
        if _norm(changed) not in res_norm:
            deferred.append(BranchObligation(
                line=changed, status="MISSING",
                side=other_label, operation=op,
            ))
    return deferred


__all__ = [
    "CHANNELS", "STATUSES",
    "BranchObligation",
    "classify_channel",
    "derive_missing_obligations",
    "derive_deferred_comments",
]
