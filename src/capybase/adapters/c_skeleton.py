"""Lightweight C skeleton extractor — entity names without a full parser.

A depth-tracking token scanner that extracts top-level C entities (includes,
defines, typedefs, structs, functions, globals) for prompt context. Not a C
parser — it's a pragmatic structural index, the same spirit as ctags but
self-contained. Designed for the "file skeleton block" in oversized-file
prompts: gives the model global entity awareness (~300-500 tokens) without
the whole file.

Principle: parse enough structure to choose context. Let the compiler decide
correctness.

Handles:
- ``//`` and ``/* */`` comments (stripped)
- String/char literals (masked — braces/parens inside don't count)
- Line continuations (``\\`` at EOL — joined before scanning)
- Preprocessor directives (isolated — macro bodies don't affect brace depth)
- ``#include``, ``#define``, ``typedef``, ``struct/union/enum``,
  function definitions/declarations, global variables

Does NOT handle (safely degrades to "skip"):
- Macro-generated code, X-macros
- C++ templates/classes/namespaces
- Full declarator grammar (function pointers, K&R params)
- Expression/statement parsing inside function bodies
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field


# ---------------------------------------------------------------------------
# Token model
# ---------------------------------------------------------------------------

_TOKEN_RE = re.compile(
    r"(?P<ws>\s+)"
    r"|(?P<line_comment>//[^\n]*)"
    r"|(?P<block_comment>/\*[\s\S]*?\*/)"
    r"|(?P<string>\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'"
    # RR41-04: the C++ raw string (R"(...)"; the u8R/uR/UR/LR
    # prefixes) — the plain alternative pairs the first `"` with the
    # NEXT `"`, so an ODD inner-quote count left the closing
    # delimiter's quote opening a phantom string that swallowed every
    # declaration after it; the delimiter's named backreference closes
    # at the true end (abstract_parser._blank_raw_strings' prefix
    # set, the last C++-aware tier without the form)
    r"|(?:u8|[uUL])?R\"(?P<rdelim>[^ ()\\\n]*)\([\s\S]*?\)(?P=rdelim)\")"
    r"|(?P<pp_line>\#[^\n]*)"
    r"|(?P<ident>[A-Za-z_][A-Za-z0-9_]*)"
    r"|(?P<num>0[xX][0-9a-fA-F]+|\d+)"
    r"|(?P<punct>[{}()\[\];,#=<>+\-*/&|!~^%?.:])"
    r"|(?P<other>\S)"
)


@dataclass
class _Token:
    kind: str   # ident, num, punct, pp_line, other
    text: str


def _tokenize(text: str) -> list[_Token]:
    """Tokenize C source into a flat token list.

    Comments and whitespace are stripped. String/char literals are masked
    (replaced with a placeholder so their content doesn't affect depth
    tracking). Preprocessor lines are emitted as single ``pp_line`` tokens.
    """
    # RR-N-37: normalize newline conventions at entry — the tokenizer's
    # line-oriented regexes (pp_line, comments) are \n-based, so a bare-\r
    # file would match ``#[^\n]*`` to EOF and a CRLF continuation's \r
    # sat between the backslash and the \n the old stripper required:
    # multi-line macros leaked their braces into the top-level stream,
    # brace_depth wedged > 0, and every subsequent declaration silently
    # vanished from the skeleton.
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    # Join line continuations: replace ``\<newline>`` with a space so a
    # multi-line #define or statement becomes one logical line.
    text = re.sub(r"\\(?:\r\n|\n|\r)", " ", text)
    tokens: list[_Token] = []
    pos = 0
    while pos < len(text):
        m = _TOKEN_RE.match(text, pos)
        if not m:
            pos += 1
            continue
        pos = m.end()
        kind = m.lastgroup
        val = m.group()
        if kind in ("ws", "line_comment", "block_comment"):
            continue
        if kind == "string":
            tokens.append(_Token("punct", '"'))  # mask content as empty string
            continue
        if kind == "pp_line":
            tokens.append(_Token("pp_line", val))
            continue
        if kind == "ident":
            tokens.append(_Token("ident", val))
        elif kind == "num":
            tokens.append(_Token("num", val))
        elif kind == "punct":
            tokens.append(_Token("punct", val))
        else:
            tokens.append(_Token("other", val))
    return tokens


# ---------------------------------------------------------------------------
# Depth-tracking scanner
# ---------------------------------------------------------------------------

_C_TYPE_KEYWORDS = frozenset({
    "void", "char", "short", "int", "long", "float", "double",
    "signed", "unsigned", "_Bool", "const", "volatile", "static",
    "extern", "register", "auto", "inline", "struct", "union", "enum",
})

_C_CONTROL_KEYWORDS = frozenset({
    "if", "else", "for", "while", "do", "switch", "case", "default",
    "break", "continue", "return", "goto", "sizeof", "typeof",
    # RR21-42's neighbor, RR21-43: compiler attribute specifiers —
    # not functions, whatever follows the parens is the declaration
    "__attribute__", "__attribute", "__declspec",
})


def _designated_initializer_global(buf: list) -> "str | None":
    """RR41-09 (RF-842, the twin-shared form of RR24-79's law): the
    name of the GLOBAL a depth-0 buffer's ``=`` designates — an ``=``
    before the ``{`` means the brace opens a designated INITIALIZER
    (``struct point origin = { 0, 0 };``), the variable is a GLOBAL
    (its name the last plain ident BEFORE the ``=``), never a type
    definition. ``''`` when no plain ident precedes the ``=``; None
    when no ``=`` leads the brace (not an initializer). Consulted by
    both twins before any class-name extraction."""
    assign_idx = None
    for j, t in enumerate(buf):
        tk = t[0] if isinstance(t, tuple) else t
        if tk.kind == "punct" and tk.text == "=":
            assign_idx = j
            break
    if assign_idx is None:
        return None
    for t in reversed(buf[:assign_idx]):
        tk = t[0] if isinstance(t, tuple) else t
        if (tk.kind == "ident"
                and tk.text not in _C_TYPE_KEYWORDS
                and tk.text not in _C_CONTROL_KEYWORDS
                and tk.text not in ("struct", "union", "enum")):
            return tk.text
    return ""


def _extract_skeleton_from_tokens(tokens: list[_Token]) -> "SkeletonResult":
    """Walk tokens at brace_depth=0, classifying top-level declarations."""
    includes: list[str] = []
    macros: list[str] = []
    typedefs: list[str] = []
    structs: list[str] = []
    functions: list[str] = []
    globals_: list[str] = []

    i = 0
    n = len(tokens)
    brace_depth = 0
    paren_depth = 0
    bracket_depth = 0
    # extern "C" { ... } tracking: C headers wrap their API in this block for
    # C++ interop. The { opens a brace that swallows ALL function declarations
    # inside — the scanner enters brace_depth=1 and skips everything until the
    # matching }. We detect the pattern and skip both braces so the declarations
    # inside are scanned at depth 0 (where they belong). The design document
    # (§8.10) calls this out: "Do not let it confuse function name extraction."
    extern_c_depth = 0  # >0 means we're inside an extern "C" { ... } scope
    # Pending typedef: when we see `typedef struct Foo {`, the typedef alias
    # comes AFTER the body (} Foo;). The scanner splits this across the {
    # boundary: the pre-{ buffer is classified as a struct, and the post-}
    # buffer (} Foo ;) would be classified as a global variable. This flag
    # remembers that the next post-} declaration at depth 0 is a typedef alias.
    pending_typedef = False
    # Declaration buffer: list of (token, all_tokens_index) at depth 0.
    buf: list[tuple[_Token, int]] = []

    while i < n:
        tok = tokens[i]

        # Skip preprocessor lines (they don't affect code depth).
        if tok.kind == "pp_line":
            if brace_depth == 0 and paren_depth == 0 and bracket_depth == 0:
                _classify_preprocessor(tok.text, includes, macros)
            i += 1
            continue

        if tok.kind != "punct":
            if brace_depth == 0 and paren_depth == 0 and bracket_depth == 0:
                buf.append((tok, i))
            i += 1
            continue

        # Punctuation token.
        if tok.text == "{":
            # Detect extern "C" { (or extern "C++" {): C headers wrap their
            # API in this for C++ interop. If the buffer ends with the extern
            # "C" pattern, skip this brace so declarations inside are scanned
            # at depth 0. The matching } is skipped via extern_c_depth below.
            # Note: the tokenizer masks string contents to '"', so "C" becomes
            # just a '"' punct token — the pattern is: extern (ident) + " (punct).
            if (
                brace_depth == 0
                and extern_c_depth == 0
                and paren_depth == 0
                and bracket_depth == 0
                and len(buf) >= 2
            ):
                # Last two tokens in buffer: 'extern' (ident) + '"' (punct, masked string).
                last_tok = buf[-1][0]
                prev_tok = buf[-2][0]
                if (
                    last_tok.kind == "punct" and last_tok.text == '"'
                    and prev_tok.kind == "ident" and prev_tok.text == "extern"
                ):
                    # This is extern "C" { — skip the brace, don't enter depth.
                    extern_c_depth = 1
                    buf = []  # discard the extern "C" tokens
                    i += 1
                    continue
            if brace_depth == 0 and paren_depth == 0 and bracket_depth == 0:
                # Check if this is a typedef struct/union/enum { — the alias
                # comes after the body (} Alias;). Remember so the post-body
                # buffer classifies the alias as a typedef, not a global.
                buf_idents = [t for t, _ in buf if t.kind == "ident"]
                if buf_idents and buf_idents[0].text == "typedef":
                    pending_typedef = True
                _classify_buffer(buf, tokens, "{",
                                 functions, structs, typedefs, globals_)
                buf = []
            brace_depth += 1
            i += 1
            continue

        if tok.text == "}":
            # If we're in an extern "C" scope and this closes it, skip the brace.
            if extern_c_depth > 0 and brace_depth == 0:
                extern_c_depth = 0
                i += 1
                continue
            brace_depth = max(0, brace_depth - 1)
            # When closing a struct/union/enum body at depth 0, the next
            # declaration buffer (} Alias;) is the typedef alias if we had
            # a pending typedef. The } itself isn't added to the buffer;
            # the alias ident and ; will be accumulated next.
            i += 1
            continue

        if tok.text == "(":
            if brace_depth == 0:
                paren_depth += 1
                buf.append((tok, i))
            else:
                paren_depth += 1
            i += 1
            continue

        if tok.text == ")":
            paren_depth = max(0, paren_depth - 1)
            if brace_depth == 0:
                buf.append((tok, i))
            i += 1
            continue

        if tok.text == "[":
            if brace_depth == 0:
                bracket_depth += 1
                buf.append((tok, i))
            else:
                bracket_depth += 1
            i += 1
            continue

        if tok.text == "]":
            bracket_depth = max(0, bracket_depth - 1)
            if brace_depth == 0:
                buf.append((tok, i))
            i += 1
            continue

        if tok.text == ";":
            if brace_depth == 0 and paren_depth == 0 and bracket_depth == 0:
                buf.append((tok, i))
                # If we have a pending typedef (from typedef struct Foo { ... }),
                # the post-body buffer (} Alias;) should classify the alias as
                # a typedef, not a global variable. Extract the alias directly.
                if pending_typedef:
                    buf_idents = [t for t, _ in buf if t.kind == "ident"
                                  and t.text not in _C_TYPE_KEYWORDS]
                    if buf_idents:
                        alias = buf_idents[-1].text
                        if alias not in typedefs:
                            typedefs.append(alias)
                    pending_typedef = False
                    buf = []
                else:
                    _classify_buffer(buf, tokens, ";",
                                     functions, structs, typedefs, globals_)
                    buf = []
            i += 1
            continue

        # Other punctuation at depth 0.
        if brace_depth == 0 and paren_depth == 0 and bracket_depth == 0:
            buf.append((tok, i))
        i += 1

    # Handle trailing buffer (file without final ; — incomplete).
    if buf:
        _classify_buffer(buf, tokens, "",
                         functions, structs, typedefs, globals_)

    return SkeletonResult(
        includes=includes, macros=macros, typedefs=typedefs,
        structs=structs, functions=functions, globals=globals_,
    )


def _classify_preprocessor(
    line: str,
    includes: list[str],
    macros: list[str],
) -> None:
    """Classify a ``#`` preprocessor line."""
    stripped = line.strip()
    if stripped.startswith("#include"):
        # Extract the include path.
        rest = stripped[len("#include"):].strip()
        if rest.startswith("<") and rest.endswith(">"):
            includes.append(rest[1:-1])
        elif rest.startswith('"') and rest.endswith('"'):
            includes.append(rest[1:-1])
        elif rest:
            includes.append(rest)
    elif stripped.startswith("#define"):
        rest = stripped[len("#define"):].strip()
        # Macro name is the first identifier.
        m = re.match(r"([A-Za-z_]\w*)", rest)
        if m:
            name = m.group(1)
            # Check if function-like: name immediately followed by (.
            after = rest[m.end():]
            if after.startswith("("):
                macros.append(f"{name}(...)")
            else:
                macros.append(name)


def _extract_params(all_tokens: list, paren_idx: int) -> str:
    """Extract parameter text from the raw token stream starting at ``paren_idx``
    (the position of the opening ``(``).

    The ONE C/C++ parameter extractor (EXTEND-94 clone lift: cpp_skeleton
    carried a verbatim named copy and this module an inline copy of the same
    token loop + normalization chain; cpp now imports this).
    """
    param_parts: list[str] = []
    pd = 1
    pk = paren_idx + 1
    while pk < len(all_tokens) and pd > 0:
        pt = all_tokens[pk]
        if pt.kind == "pp_line":
            pk += 1
            continue
        if pt.text == "(":
            pd += 1
            param_parts.append("(")
        elif pt.text == ")":
            pd -= 1
            if pd > 0:
                param_parts.append(")")
        else:
            if param_parts and param_parts[-1] not in ("(", ","):
                param_parts.append(" ")
            param_parts.append(pt.text)
        pk += 1
    params = "".join(param_parts)
    params = re.sub(r"\s*([,()])\s*", lambda m: m.group(1), params).strip()
    params = re.sub(r"\*\s+\*", "**", params)
    params = re.sub(r"\s*,\s*", ", ", params)
    params = re.sub(r"\s+", " ", params)
    return params


def _fnptr_typedef_name(all_tokens: list, buf: list) -> str | None:
    """The ``(*name)`` function-pointer name inside this declaration's token
    range, or None when the declaration has no function-pointer group.

    Shared by the C and C++ classify buffers (EXTEND-94 clone lift). The
    isinstance guard tolerates buffer entries that are bare tokens (the C++
    member scanner's shape) as well as ``(token, raw_index)`` tuples.
    """
    if not buf:
        return None
    buf_start_idx = buf[0][1] if isinstance(buf[0], tuple) else 0
    buf_end_idx = buf[-1][1] if isinstance(buf[-1], tuple) else 0
    for k in range(buf_start_idx, min(buf_end_idx + 1, len(all_tokens) - 3)):
        if (all_tokens[k].kind == "punct" and all_tokens[k].text == "("
                and all_tokens[k + 1].kind == "punct"
                and all_tokens[k + 1].text == "*"
                and all_tokens[k + 2].kind == "ident"
                and all_tokens[k + 3].kind == "punct"
                and all_tokens[k + 3].text == ")"):
            return all_tokens[k + 2].text
    return None


def _classify_buffer(
    buf: list[tuple[_Token, int]],
    all_tokens: list[_Token],
    terminator: str,
    functions: list[str],
    structs: list[str],
    typedefs: list[str],
    globals_: list[str],
) -> None:
    """Classify a declaration buffer (tokens at depth 0 ending in ; or {)."""
    if not buf:
        return

    buf_tokens = [t for t, _ in buf]

    # Skip if buffer is just punctuation (e.g., stray ;).
    idents = [t for t in buf_tokens if t.kind == "ident"]
    if not idents:
        return

    # Check for typedef.
    if idents[0].text == "typedef":
        # Function-pointer typedef: typedef T (*name)(...);
        # The name is inside the (*name) group — it's NOT in the buffer's
        # idents list (the scanner strips tokens inside parens). Scan the raw
        # token stream for the (*ident) pattern within this declaration's range.
        fp_name = _fnptr_typedef_name(all_tokens, buf)
        if fp_name is not None:
            # A function-pointer typedef's alias IS the (*name) — consume the
            # buffer here (even when already recorded; no simple-typedef fall-
            # through for a repeat name).
            if fp_name not in typedefs:
                typedefs.append(fp_name)
            return
        # Simple typedef: last identifier before the terminator is the
        # alias. RR24-79: with terminator == "{" (typedef struct Foo {)
        # the buffer's last identifier is the struct TAG, not the
        # alias — the pending-typedef handler appends the real alias
        # after '}' closes; appending here polluted typedefs with the
        # tag ('Foo' beside the alias 'Bar').
        if terminator != "{":
            name = idents[-1].text if idents[-1].text not in _C_TYPE_KEYWORDS else None
            if name:
                typedefs.append(name)
        # Also record the struct/union/enum tag if present (typedef struct
        # Foo { ... } Foo; — both the tag 'Foo' and the alias 'Foo' are
        # useful for the model's context). Don't suppress on tag == name:
        # the pending-typedef handler captures the alias separately, and the
        # struct tag is valuable even when it matches the typedef alias.
        for j, t in enumerate(idents):
            if t.text in ("struct", "union", "enum"):
                if j + 1 < len(idents) and idents[j + 1].text not in _C_TYPE_KEYWORDS:
                    tag = idents[j + 1].text
                    if tag not in structs:
                        structs.append(tag)
                break
        return

    # Check for struct/union/enum definition.
    for j, t in enumerate(idents):
        if t.text in ("struct", "union", "enum") and j + 1 < len(idents):
            next_ident = idents[j + 1].text
            if next_ident not in _C_TYPE_KEYWORDS and next_ident not in _C_CONTROL_KEYWORDS:
                if terminator == "{":
                    # RR24-79 (RR41-09's twin-shared helper): an '=' in
                    # the buffer means the '{' opens a designated
                    # INITIALIZER (struct ops my_ops = {…}) — the
                    # variable is a GLOBAL, never a struct definition.
                    _init_g = _designated_initializer_global(buf_tokens)
                    if _init_g is not None:
                        if _init_g:
                            globals_.append(_init_g)
                        return
                    # struct Foo { ... } — definition with body.
                    if next_ident not in structs:
                        structs.append(next_ident)
                    return
                # Forward declaration: struct Foo; — don't record (too
                # noisy). RR14-30: RETURN when the tag is the LAST
                # identifier — falling through cataloged every forward-
                # declared TYPE TAG as a global variable. When further
                # identifiers follow (struct Foo bar; — a struct-typed
                # global), the fall-through to the global detector is
                # the correct path and stays.
                if j + 2 >= len(idents):
                    return

    # Find a function pattern: identifier followed by ( at depth 0 in the buffer.
    # Walk the buffer tracking paren depth.
    p_depth = 0
    seen_assign = False
    for j in range(len(buf_tokens)):
        tok = buf_tokens[j]
        if tok.kind == "punct" and tok.text == "=" and p_depth == 0:
            # RR24-79: everything after '=' is an INITIALIZER — a '('
            # there is a call in the initializer (int g = f(42);),
            # not a declarator's parameter list.
            seen_assign = True
        if tok.kind == "punct" and tok.text == "(":
            if seen_assign:
                p_depth += 1
                continue
            if p_depth == 0 and j > 0 and buf_tokens[j - 1].kind == "ident":
                name_tok = buf_tokens[j - 1]
                # Reject control keywords (if, while, for, switch,
                # sizeof...) and attribute specifiers — RR21-43: the
                # paren group must COUNT toward depth so the
                # attribute's contents never rescan at depth 0.
                if name_tok.text in _C_CONTROL_KEYWORDS:
                    p_depth += 1
                    continue
                # Reject if it's just a type keyword followed by ( (cast).
                if name_tok.text in _C_TYPE_KEYWORDS:
                    p_depth += 1
                    continue
                # Found a function name! Extract params from all_tokens.
                # buf[j] = ( ( token, _ ) ; the stored index is the position
                # in all_tokens where this ( appears.
                _, paren_raw_idx = buf[j]
                params = _extract_params(all_tokens, paren_raw_idx)
                if params:
                    functions.append(f"{name_tok.text}({params})")
                else:
                    functions.append(f"{name_tok.text}(void)")
                return  # only record the first function per buffer
            p_depth += 1
        elif tok.kind == "punct" and tok.text == ")":
            p_depth = max(0, p_depth - 1)

    # Not a function — check for global variable.
    # The last identifier (before ; or =) that's not a type keyword.
    # RR24-79: with an initializer, the DECLARED name is the last
    # ident BEFORE the '=' (int g_val = init_val(42); names g_val,
    # never the initializer's callee).
    cand = idents
    if seen_assign:
        assign_idx2 = next(
            (j2 for j2, tk in enumerate(buf_tokens)
             if tk.kind == "punct" and tk.text == "="), None)
        if assign_idx2 is not None:
            cand = [tk for tk in buf_tokens[:assign_idx2]
                    if tk.kind == "ident"]
    for t in reversed(cand):
        if t.text not in _C_TYPE_KEYWORDS and t.text not in _C_CONTROL_KEYWORDS:
            globals_.append(t.text)
            return


# ---------------------------------------------------------------------------
# Result type + rendering
# ---------------------------------------------------------------------------


@dataclass
class SkeletonResult:
    """Extracted top-level entity names from a C file."""
    includes: list[str] = field(default_factory=list)
    macros: list[str] = field(default_factory=list)
    typedefs: list[str] = field(default_factory=list)
    structs: list[str] = field(default_factory=list)
    functions: list[str] = field(default_factory=list)
    globals: list[str] = field(default_factory=list)

    @property
    def entity_count(self) -> int:
        return (len(self.includes) + len(self.macros) + len(self.typedefs)
                + len(self.structs) + len(self.functions) + len(self.globals))

    def render(self, max_tokens: int = 500) -> str:
        """Render a compact skeleton block for the LLM prompt.

        Each line is one entity, grouped by category. Duplicate names within
        a category are collapsed (a real file commonly re-#includes or
        re-defines); the first occurrence's position is preserved. Truncated
        when the estimated token count (chars/4) exceeds ``max_tokens``.
        """
        if self.entity_count == 0:
            return ""
        max_chars = max_tokens * 4
        lines: list[str] = ["File skeleton (global declarations):"]
        char_count = len(lines[0])

        def add_category(label: str, items: list[str]) -> bool:
            nonlocal char_count
            if not items:
                return True
            # Order-preserving dedup keyed on the NAME-BEFORE-PAREN:
            # C has no overloads and C++ overload sets share a name,
            # so the skeleton reports a name EXISTS (its first-seen
            # signature), not every signature — the deliberate stance
            # pinned in test_render_dedup. (RR17-48: the old comment
            # claimed this key "keeps overloads distinct" — the
            # opposite of what it does.)
            seen: set[str] = set()
            uniq: list[str] = []
            for it in items:
                key = it.split("(", 1)[0] if "(" in it else it
                if key in seen:
                    continue
                seen.add(key)
                uniq.append(it)
            shown = uniq if len(uniq) <= 30 else uniq[:30] + [f"... ({len(uniq) - 30} more)"]
            line = f"  {label}: {', '.join(shown)}"
            if char_count + len(line) > max_chars:
                return False
            lines.append(line)
            char_count += len(line) + 1
            return True

        # RR17-48: budget priority — the categories the resolution
        # actually reasons about (structs, functions) get the budget
        # FIRST; includes/macros are trivia and take the remainder.
        # The old Includes-first order let a long include list eat
        # the whole budget and starve Functions entirely.
        if not add_category("Structs/Enums", self.structs): return "\n".join(lines)
        if not add_category("Functions", self.functions): return "\n".join(lines)
        if not add_category("Types", self.typedefs): return "\n".join(lines)
        if not add_category("Globals", self.globals): return "\n".join(lines)
        if not add_category("Macros", self.macros): return "\n".join(lines)
        if not add_category("Includes", self.includes): return "\n".join(lines)

        return "\n".join(lines)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def extract_skeleton(text: str) -> SkeletonResult:
    """Extract the top-level entity skeleton from a C source file.

    Returns a :class:`SkeletonResult` with includes, macros, typedefs,
    structs, functions, and globals. Never raises — degrades gracefully
    to an empty result on any parsing failure.
    """
    if not text or not text.strip():
        return SkeletonResult()
    try:
        tokens = _tokenize(text)
        return _extract_skeleton_from_tokens(tokens)
    except Exception:  # noqa: BLE001 — skeleton is advisory; never crash
        return SkeletonResult()
