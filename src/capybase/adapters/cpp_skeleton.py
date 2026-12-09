"""Lightweight C++ skeleton extractor — entity names without a full parser.

A depth-tracking token scanner that extracts top-level C++ entities (includes,
defines, namespaces, classes with their method signatures, templates, free
functions, globals) for prompt context. Not a C++ parser — it's a pragmatic
structural index, the same spirit as ctags but self-contained. Designed for the
"file skeleton block" in oversized-file prompts: gives the model global entity
awareness (~300-500 tokens) without the whole file.

Reuses the tokenizer (``_tokenize``), the result type (``SkeletonResult`` +
``render``), and the preprocessor classifier (``_classify_preprocessor``) from
``c_skeleton`` — these are language-agnostic. This module adds the three
extensions C++ needs over C:

1. **``namespace`` transparency** — a namespace opens a transparent scope (like
   ``extern "C"``): the ``{`` is skipped so declarations inside surface at
   brace_depth 0. Nested namespaces are tracked via a depth counter.
2. **``class``/``struct`` body descent** — a class definition's members
   (methods) are *inside* the braces. The scanner descends into the body and
   captures method signatures as ``ClassName::MethodName(params)``. Fields and
   access specifiers (``public:``/``private:``) are skipped.
3. **``template<...>`` prefix skipping** — the angle brackets aren't ``{}``/
   ``()``/``[]`` so they don't affect the depth tracker. The scanner strips a
   leading ``template < ... >`` before classifying the real declaration beneath.

Principle: parse enough structure to choose context. Let the compiler decide
correctness. Never raises — degrades gracefully to an empty result.
"""

from __future__ import annotations


from capybase.adapters.c_skeleton import (
    SkeletonResult,
    _C_CONTROL_KEYWORDS,
    _C_TYPE_KEYWORDS,
    _classify_preprocessor,
    _designated_initializer_global,
    _extract_params,
    _fnptr_typedef_name,
    _tokenize,
)


# ---------------------------------------------------------------------------
# C++ keyword sets
# ---------------------------------------------------------------------------

_CPP_TYPE_KEYWORDS = _C_TYPE_KEYWORDS | frozenset({
    "class", "template", "typename", "namespace", "using",
    "virtual", "override", "final", "constexpr", "noexcept",
    "nullptr", "auto", "decltype", "explicit", "mutable",
})

_CPP_ACCESS_KEYWORDS = frozenset({"public", "private", "protected"})

# Container keywords that open a transparent scope (skip the brace so members
# surface at depth 0). Mirrors the C scanner's extern "C" handling.
_CPP_NAMESPACE_KEYWORDS = frozenset({"namespace"})

# RR41-03: namespace-specifier idents that may LEAD the buffer before
# the keyword — `inline namespace v2 {` failed the first-identifier
# test, the `{` fell to the global classifier, the trailing name
# minted a phantom global, and the whole body turned opaque (the
# C++17 ABI/versioning idiom; plain/nested/a::b/attribute namespaces
# all extracted correctly — `inline` was the sole miss).
_CPP_NAMESPACE_LEADING = frozenset({"inline", "extern"})

# Type-definition keywords whose body we descend into to extract methods.
_CPP_CLASS_KEYWORDS = frozenset({"class", "struct", "union"})

# Operator-overload detection: ``operator`` followed by punctuation.
_OPERATOR_PUNCT = frozenset("+-*/%=<>!&|^~,.()[]")


def _operator_name_before_paren(tokens: list, paren: int) -> tuple[bool, str]:
    """The operator overload whose parameter list opens at ``paren``.

    RR21-42's law, in ONE seat (RR36-11): the operator SYMBOL sits between
    the ``operator`` keyword and ``(`` — ``tokens[paren - 1]`` is the
    symbol, never the keyword — so scan back (within the operator-symbol
    span) for the ``operator`` ident and classify from there. Both the
    member and the top-level classifier call this; the top-level one kept
    the condemned ``_is_operator_name(buf_tokens, j - 1)`` and every
    free/out-of-line overload vanished, a phantom global ``operator`` in
    its place."""
    for k in range(max(0, paren - 4), paren):
        if tokens[k].kind == "ident" and tokens[k].text == "operator":
            is_op, name = _is_operator_name(tokens, k)
            if is_op:
                return True, name
    return False, ""


def _is_operator_name(tokens: list, start: int) -> tuple[bool, str]:
    """Check if tokens[start:] is an ``operator<symbol>`` and return the name.

    Returns ``(True, "operator+"``) when the token at ``start`` is the ident
    ``operator`` and the next token(s) form an overloadable operator. Otherwise
    ``(False, "")``. Handles multi-char operators (``<<``, ``()``, ``[]``).
    """
    if start >= len(tokens):
        return False, ""
    t = tokens[start]
    if t.kind != "ident" or t.text != "operator":
        return False, ""
    # Collect the operator symbol from the following punctuation tokens.
    # RR21-42 (leg 2 — dead code until the caller fix above reached
    # it): a '(' after a collected symbol is the PARAMETER list of a
    # non-call operator (operator+(const T&) collected '+(' before)
    # — '(' may only OPEN the symbol (the call operator '()').
    parts: list[str] = []
    k = start + 1
    while k < len(tokens) and tokens[k].kind == "punct" and tokens[k].text in _OPERATOR_PUNCT:
        if tokens[k].text == "(" and parts:
            break
        parts.append(tokens[k].text)
        k += 1
        # ``()`` and ``[]`` are two-token operators; stop after the closing half.
        if len(parts) == 2 and parts[0] in ("(", "["):
            break
    if not parts:
        # ``operator new`` / ``operator delete`` — keyword operators.
        if k < len(tokens) and tokens[k].kind == "ident" and tokens[k].text in ("new", "delete"):
            return True, f"operator {tokens[k].text}"
        return False, ""
    return True, "operator" + "".join(parts)


# ---------------------------------------------------------------------------
# Class-body member extraction
# ---------------------------------------------------------------------------

def _extract_class_members(
    tokens: list,
    start: int,
    end: int,
    class_name: str,
    functions: list[str],
    structs: "list[str] | None" = None,
) -> int:
    """Scan a class/struct body [start, end) for method declarations.

    Captures method signatures as ``ClassName::MethodName(params)``.
    Skips fields (``Type field;`` — too noisy for a skeleton) and
    access specifiers (``public:`` etc.). RR41-11: a NESTED type
    definition (``class Outer { class Inner { ... }; };``) recurses
    with a qualified name — the old comment claimed "they're handled
    by the outer scanner when the depth tracker sees their ``{``",
    which never happened: the whole nested body was consumed opaquely
    and its methods lost.

    Returns the index past the matching ``}`` that closes the class body.
    """
    i = start
    brace_depth = 0
    paren_depth = 0
    buf: list = []

    while i < end:
        tok = tokens[i]

        # Access specifiers: skip (they're labels, not declarations).
        if tok.kind == "ident" and tok.text in _CPP_ACCESS_KEYWORDS:
            # Expect a ':' next; skip both.
            if i + 1 < end and tokens[i + 1].kind == "punct" and tokens[i + 1].text == ":":
                i += 2
                buf = []
                continue

        if tok.kind == "punct":
            if tok.text == "{":
                if brace_depth == 0 and paren_depth == 0 and buf:
                    # RR41-11: a paren-free buffer leading with a
                    # class keyword (past an optional `typedef`, and
                    # with no '=' initializer — the shared law) is a
                    # NESTED type definition: record the qualified
                    # name and recurse into its body. The paren guard
                    # keeps method declarations with struct return
                    # types (`struct Foo make(int x) {`) on the
                    # inline-method path below; an ANONYMOUS nested
                    # body (`typedef struct { ... } Alias;`) recurses
                    # under the OUTER name — its members still surface.
                    _nbuf = [t for t in buf
                             if (t[0] if isinstance(t, tuple) else t
                                 ).kind != "ident"
                             or (t[0] if isinstance(t, tuple) else t
                                 ).text != "typedef"]
                    if (_buf_starts_with_keyword(_nbuf, _CPP_CLASS_KEYWORDS)
                            and not any(
                                (t[0] if isinstance(t, tuple) else t
                                 ).text == "(" for t in buf)
                            and _designated_initializer_global(buf)
                            is None):
                        # the review pass: EXACTLY ONE plain ident may
                        # follow the class keyword IN THE PRE-COLON
                        # PREFIX (attribute spans skipped) — `struct
                        # timeval tv {};` (an elaborated-type-specifier
                        # MEMBER with a {} initializer) has TWO and
                        # minted a phantom nested struct for a type
                        # never defined at this scope, while
                        # `class B : public Base {` keeps one. The
                        # attribute-span-cleaned buffer feeds the name
                        # extraction too (the member scan has no
                        # bracket tracking — `deprecated` leaked as
                        # the name)
                        _toks = [(t[0] if isinstance(t, tuple) else t)
                                 for t in _nbuf]
                        _clean: list = []
                        _prefix: list[str] = []
                        _in_br = 0
                        for tk in _toks:
                            if tk.kind == "punct" and tk.text == "[":
                                _in_br += 1
                                continue
                            if tk.kind == "punct" and tk.text == "]":
                                _in_br = max(0, _in_br - 1)
                                continue
                            if _in_br:
                                continue
                            if tk.kind == "punct" and tk.text == ":":
                                break
                            _clean.append(tk)
                            if tk.kind == "ident":
                                _prefix.append(tk.text)
                        _k = next((m for m, nm in enumerate(_prefix)
                                   if nm in _CPP_CLASS_KEYWORDS), None)
                        _plain = [nm for nm in _prefix[_k + 1:]
                                  if nm not in _CPP_TYPE_KEYWORDS
                                  and nm not in _CPP_ACCESS_KEYWORDS]
                        if len(_plain) <= 1:
                            _nested = _extract_class_name(_clean)
                            _q = (f"{class_name}::{_nested}"
                                  if _nested is not None else class_name)
                            if _nested is not None and structs is not None \
                                    and _q not in structs:
                                structs.append(_q)
                            i = _extract_class_members(
                                tokens, i + 1, end, _q, functions, structs)
                            buf = []
                            continue
                    # RR19-46: an inline method definition opens its
                    # body right after the buffered signature — classify
                    # BEFORE the wipe (the body's '}' used to leave buf
                    # empty and ';' never follows, so every inline
                    # method vanished from the skeleton). No-paren
                    # buffers (fields, nested types) fall through
                    # _classify_member's own guard, unchanged.
                    _classify_member(buf, tokens, class_name, functions)
                brace_depth += 1
                buf = []
                i += 1
                continue
            if tok.text == "}":
                if brace_depth == 0:
                    # This is the class's closing brace.
                    return i + 1
                brace_depth -= 1
                buf = []
                i += 1
                continue
            if tok.text == "(":
                paren_depth += 1
                buf.append((tok, i))
                i += 1
                continue
            if tok.text == ")":
                paren_depth = max(0, paren_depth - 1)
                buf.append((tok, i))
                i += 1
                continue
            if tok.text == ";":
                if brace_depth == 0 and paren_depth == 0:
                    _classify_member(buf, tokens, class_name, functions)
                    buf = []
                i += 1
                continue

        if brace_depth == 0 and paren_depth == 0:
            buf.append((tok, i))
        i += 1

    return end


def _classify_member(
    buf: list,
    all_tokens: list,
    class_name: str,
    functions: list[str],
) -> None:
    """Classify a member declaration buffer inside a class body.

    Captures methods (``Type name(params)``) as ``Class::name(params)``. Skips
    fields (no parens = a field declaration, not a method).
    """
    if not buf:
        return
    buf_tokens = [t[0] if isinstance(t, tuple) else t for t in buf]
    idents = [t for t in buf_tokens if t.kind == "ident"]
    if not idents:
        return

    # Skip constructors/destructors: name == class_name (or ~class_name).
    # These ARE methods but their signature is just ClassName(params) — capture
    # them as ClassName::ClassName(params) / ClassName::~ClassName(params).

    # Look for the function pattern: ident followed by ( at depth 0.
    p_depth = 0
    for j in range(len(buf_tokens)):
        tok = buf_tokens[j]
        if tok.kind == "punct" and tok.text == "(":
            if p_depth == 0 and j > 0:
                name_tok = buf_tokens[j - 1]
                # Skip type keywords and access specifiers.
                if name_tok.text in _CPP_TYPE_KEYWORDS or name_tok.text in _CPP_ACCESS_KEYWORDS:
                    p_depth += 1
                    continue
                # Extract the method name (handle operator overloads).
                # RR21-42: the operator SYMBOL sits between
                # 'operator' and '(' — j-1 is the symbol, never the
                # keyword, so the old _is_operator_name(buf_tokens,
                # j - 1) failed for EVERY overload (operator+,
                # operator==, operator[] erased from the skeleton).
                # Scan back for the 'operator' ident (within the
                # operator-symbol span) and classify from there.
                is_op, op_name = _operator_name_before_paren(buf_tokens, j)
                if is_op:
                    method_name = op_name
                elif (name_tok.kind == "ident"
                      and j >= 2
                      and buf_tokens[j - 2].kind == "punct"
                      and buf_tokens[j - 2].text == "~"):
                    # RR37-14: fold the destructor's `~` into the name —
                    # the module's own comment promises
                    # ClassName::~ClassName(params), and the plain ident
                    # name collapsed the destructor into the constructor
                    # (the dedup then kept only one).
                    method_name = "~" + name_tok.text
                elif name_tok.kind == "ident":
                    method_name = name_tok.text
                else:
                    p_depth += 1
                    continue
                # Extract params from the raw token stream.
                _, paren_raw_idx = buf[j] if isinstance(buf[j], tuple) else (None, 0)
                params = _extract_params(all_tokens, paren_raw_idx) if paren_raw_idx else ""
                qualified = f"{class_name}::{method_name}({params})"
                if qualified not in functions:
                    functions.append(qualified)
                return
            p_depth += 1
        elif tok.kind == "punct" and tok.text == ")":
            p_depth = max(0, p_depth - 1)


# ---------------------------------------------------------------------------
# C++ depth-tracking scanner
# ---------------------------------------------------------------------------

def _extract_cpp_skeleton_from_tokens(tokens: list) -> SkeletonResult:
    """Walk tokens tracking C++ scopes, classifying declarations."""
    includes: list[str] = []
    macros: list[str] = []
    typedefs: list[str] = []
    structs: list[str] = []
    functions: list[str] = []
    globals_: list[str] = []
    usings: list[str] = []

    i = 0
    n = len(tokens)
    brace_depth = 0
    paren_depth = 0
    bracket_depth = 0
    # Namespace / extern "C" transparency: these scopes open a brace whose
    # members surface at brace_depth 0. The stack records WHICH transparent
    # scope each skipped brace opened, so the closer pops the right one — a
    # namespace may hold several linkage blocks, and counters tested in a
    # fixed order closed the wrong scope (the first block's } drained the
    # namespace count; the second block's open gate failed and its
    # declarations left the skeleton).
    transparent_scopes: list[str] = []
    # extern "C" { } tracking (same as C scanner — C++ headers use it too).
    extern_c_depth = 0
    # template<> prefix: when seen, skip the angle-bracket contents before
    # classifying the real declaration beneath.
    in_template_prefix = False
    template_angle_depth = 0
    # RR37-14: pending typedef (typedef struct Foo { ... } Bar;) — the
    # alias arrives at the depth-0 `;` AFTER the body closes.
    pending_typedef = False
    # Declaration buffer.
    buf: list = []

    while i < n:
        tok = tokens[i]

        # template<...> prefix skipping: accumulate nothing until the closing >.
        if in_template_prefix:
            if tok.kind == "punct":
                if tok.text == "<":
                    template_angle_depth += 1
                elif tok.text == ">":
                    template_angle_depth -= 1
                    if template_angle_depth <= 0:
                        in_template_prefix = False
                        template_angle_depth = 0
                # ``>>`` can close two levels (e.g. vector<vector<int>>).
                elif tok.text == ">>" and template_angle_depth >= 2:
                    template_angle_depth -= 2
                elif tok.text == ">=":
                    if template_angle_depth >= 1:
                        template_angle_depth -= 1
                        if template_angle_depth <= 0:
                            in_template_prefix = False
                            template_angle_depth = 0
            i += 1
            continue

        # Detect template keyword to enter prefix-skipping mode.
        if (
            tok.kind == "ident"
            and tok.text == "template"
            and brace_depth == 0
            and paren_depth == 0
            and bracket_depth == 0
        ):
            in_template_prefix = True
            template_angle_depth = 0
            i += 1
            continue

        # Preprocessor lines.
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

        # Punctuation.
        if tok.text == "{":
            # Detect namespace Name { — transparent scope, skip the brace.
            # Works at any depth (nested namespaces: namespace a {
            # namespace b { ... } } — each open pushes the scope stack).
            if (
                brace_depth == 0
                and extern_c_depth == 0
                and paren_depth == 0
                and bracket_depth == 0
                and _buf_starts_with_keyword(
                    buf, _CPP_NAMESPACE_KEYWORDS,
                    skip=_CPP_NAMESPACE_LEADING)
            ):
                transparent_scopes.append("namespace")
                buf = []
                i += 1
                continue
            # Detect extern "C" { — same transparent-scope technique.
            # RR23-26: a linkage block inside a NAMESPACE (the common
            # polyglot-library idiom) is just as transparent — the old
            # namespace_depth == 0 restriction dropped the block into
            # the regular-brace leg, everything inside read as opaque
            # body content, and the skeleton lost every declaration
            # it held (probe pre-fix: a namespaced extern "C" block
            # extracted ZERO functions). The close-side handler
            # already nets out (each closer pops whichever
            # transparent scope is open at brace 0).
            if (
                brace_depth == 0
                and extern_c_depth == 0
                and paren_depth == 0
                and bracket_depth == 0
                and len(buf) >= 2
            ):
                last_tok = buf[-1][0] if isinstance(buf[-1], tuple) else buf[-1]
                prev_tok = buf[-2][0] if isinstance(buf[-2], tuple) else buf[-2]
                if (
                    getattr(last_tok, "kind", "") == "punct" and last_tok.text == '"'
                    and getattr(prev_tok, "kind", "") == "ident" and prev_tok.text == "extern"
                ):
                    extern_c_depth = 1
                    transparent_scopes.append("extern_c")
                    buf = []
                    i += 1
                    continue

            if brace_depth == 0 and paren_depth == 0 and bracket_depth == 0:
                # RR37-14 (the C twin's pending-typedef law, ported):
                # `typedef struct Foo { ... } Bar;` splits at the { —
                # the pre-{ buffer records the TAG, and the post-}
                # buffer (} Bar ;) used to classify the ALIAS as a
                # global variable. Remember the typedef so the next
                # depth-0 `;` extracts the alias.
                buf_idents = [t[0] if isinstance(t, tuple) else t
                              for t in buf]
                buf_idents = [t for t in buf_idents if t.kind == "ident"]
                pending_typedef = bool(
                    buf_idents and buf_idents[0].text == "typedef")
                # RR41-09 (RR24-79's law, unported on this twin): an
                # '=' in the buffer means the '{' opens a designated
                # INITIALIZER (struct point origin = { 0, 0 };) — the
                # variable is a GLOBAL, never a class definition; the
                # C twin refused it and this twin minted a phantom
                # struct and lost the global (RF-842's shared helper)
                _init_g = _designated_initializer_global(buf)
                if _init_g is not None:
                    if _init_g:
                        globals_.append(_init_g)
                    buf = []
                else:
                    # Check for class/struct/union Name { — descend
                    # into body.
                    class_name = _extract_class_name(buf)
                    if class_name is not None:
                        if class_name not in structs:
                            structs.append(class_name)
                        # Descend into the class body to extract methods.
                        i = _extract_class_members(
                            tokens, i + 1, n, class_name, functions,
                            structs,
                        )
                        buf = []
                        continue
                    # Regular brace open at depth 0 (function body, etc.).
                    _classify_cpp_buffer(
                        buf, tokens, "{",
                        functions, structs, typedefs, globals_, usings,
                    )
                buf = []
            brace_depth += 1
            i += 1
            continue

        if tok.text == "}":
            # Namespace or extern "C" closing brace: pop the transparent
            # scope this brace actually opened (LIFO — a namespace can hold
            # several linkage blocks, and they nest with namespaces; the old
            # fixed-order counter tests closed the wrong scope).
            if transparent_scopes and brace_depth == 0:
                if transparent_scopes.pop() == "extern_c":
                    extern_c_depth = 0
                i += 1
                continue
            brace_depth = max(0, brace_depth - 1)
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
                # RR37-14: the pending typedef's alias — the C twin's
                # extraction, verbatim (last non-type ident of the
                # post-} buffer).
                if pending_typedef:
                    buf_idents = [
                        t[0] if isinstance(t, tuple) else t for t in buf]
                    buf_idents = [t for t in buf_idents
                                  if t.kind == "ident"
                                  and t.text not in _CPP_TYPE_KEYWORDS]
                    if buf_idents:
                        alias = buf_idents[-1].text
                        if alias not in typedefs:
                            typedefs.append(alias)
                    pending_typedef = False
                    buf = []
                else:
                    _classify_cpp_buffer(
                        buf, tokens, ";",
                        functions, structs, typedefs, globals_, usings,
                    )
                    buf = []
            i += 1
            continue

        # Other punctuation at depth 0.
        if brace_depth == 0 and paren_depth == 0 and bracket_depth == 0:
            buf.append((tok, i))
        i += 1

    # Trailing buffer.
    if buf:
        _classify_cpp_buffer(
            buf, tokens, "",
            functions, structs, typedefs, globals_, usings,
        )

    # Fold usings into includes for rendering (they serve the same "what's
    # available" purpose and SkeletonResult has no separate usings field).
    result = SkeletonResult(
        includes=includes + usings,
        macros=macros, typedefs=typedefs, structs=structs,
        functions=functions, globals=globals_,
    )
    return result


# ---------------------------------------------------------------------------
# Buffer classification helpers
# ---------------------------------------------------------------------------

def _buf_starts_with_keyword(buf: list, keywords: frozenset,
                            skip: frozenset = frozenset()) -> bool:
    """True if the buffer's FIRST identifier token is in ``keywords``.

    Used to detect ``namespace Name {`` — the keyword leads, followed by an
    optional name. The buffer at the ``{`` is ``[namespace, Name]``.
    RR41-03: leading namespace-specifier idents (``inline``) are
    skipped before the test — ``[inline, namespace, v2]`` is the
    inline-namespace idiom's buffer.
    """
    for t in buf:
        tok = t[0] if isinstance(t, tuple) else t
        if tok.kind == "ident":
            if tok.text in skip:
                continue
            return tok.text in keywords
    return False


def _extract_class_name(buf: list) -> str | None:
    """Extract the class/struct/union name from a buffer ending before ``{``.

    Returns the name (e.g. ``Foo`` from ``class Foo``) or None if the buffer
    isn't a class/struct/union definition. Handles inheritance (``class Foo
    : public Bar``) and attributes (``class [[deprecated]] Foo``).
    """
    idents = []
    _next_is_colon: dict[int, bool] = {}
    for t in buf:
        tok = t[0] if isinstance(t, tuple) else t
        if tok.kind == "ident":
            _next_is_colon[len(idents)] = False
            idents.append(tok.text)
        elif tok.kind == "punct" and tok.text == ":" and idents:
            # the base clause (or a '::' half) sits directly after the
            # previous ident
            _next_is_colon[len(idents) - 1] = True
    if not idents:
        return None
    # RR14-29: an EXPORT MACRO (CAPY_API, FOO_EXPORT — the ALL-CAPS
    # dllexport/visibility convention) sits between the class keyword
    # and the real name: `class CAPY_API QueryEngine {`. A no-lowercase
    # identifier that has a FURTHER identifier after it is the macro,
    # never the name. The [[...]] attribute shape is already excluded
    # by the lexer's bracket handling.
    # RR41-10: the filter's "a genuinely all-caps class name has
    # nothing after it" was FALSE with inheritance — `class CLOCK :
    # public Base {` filtered CLOCK itself as the macro and attributed
    # the class and its members to the BASE. The discriminator is the
    # token IMMEDIATELY after the caps ident: a macro is followed by
    # the real name (`FOO_EXPORT Widget : Base`), a caps NAME by the
    # base-clause colon.
    _macs = {i for i, nm in enumerate(idents)
             if nm.isupper() and i + 1 < len(idents)
             and any(c.isalpha() for c in nm)
             and not _next_is_colon.get(i, False)}
    idents = [nm for i, nm in enumerate(idents) if i not in _macs]
    # Find the class/struct/union keyword, then take the next non-keyword ident.
    for j, name in enumerate(idents):
        if name in _CPP_CLASS_KEYWORDS:
            # Skip attribute tokens and base-specifier colons; the name is the
            # next identifier that isn't a type/access keyword.
            for k in range(j + 1, len(idents)):
                if idents[k] not in _CPP_TYPE_KEYWORDS and idents[k] not in _CPP_ACCESS_KEYWORDS:
                    return idents[k]
            return None
    return None


def _classify_cpp_buffer(
    buf: list,
    all_tokens: list,
    terminator: str,
    functions: list[str],
    structs: list[str],
    typedefs: list[str],
    globals_: list[str],
    usings: list[str],
) -> None:
    """Classify a C++ declaration buffer at depth 0 ending in ; or {."""
    if not buf:
        return
    buf_tokens = [t[0] if isinstance(t, tuple) else t for t in buf]
    idents = [t for t in buf_tokens if t.kind == "ident"]
    if not idents:
        return

    # ``using`` declarations.
    if idents[0].text == "using":
        # using namespace std;  /  using std::vector;
        parts = [t.text for t in buf_tokens if t.kind in ("ident",)]
        # Reconstruct: using namespace X / using X::Y
        name_parts: list[str] = []
        for t in buf_tokens[1:]:  # skip 'using'
            if t.kind == "ident":
                name_parts.append(t.text)
            elif t.text == ":" and name_parts:
                name_parts[-1] += ":"  # scope resolution marker
            elif t.text == ":" and not name_parts:
                pass  # stray
        if name_parts:
            usings.append(" ".join(name_parts))
        return

    # typedef (reuse C logic — function-pointer typedefs work the same).
    if idents[0].text == "typedef":
        # Function-pointer typedef: the shared (*name) scan.
        fp_name = _fnptr_typedef_name(all_tokens, buf)
        if fp_name is not None:
            if fp_name not in typedefs:
                typedefs.append(fp_name)
            return
        # Simple typedef: last non-keyword identifier. RR37-14 (RR24-79,
        # ported): with terminator == "{" (typedef struct Foo {) the
        # buffer's last identifier is the struct TAG, not the alias —
        # the pending-typedef handler appends the real alias after '}'
        # closes; appending here polluted typedefs with the tag.
        if terminator != "{":
            name = idents[-1].text if idents[-1].text not in _CPP_TYPE_KEYWORDS else None
            if name:
                typedefs.append(name)
        # Also record the struct/union/enum/class tag if present — the
        # tag and the alias are both context for the model; the pending
        # handler captures the alias separately (the C twin's own law).
        for j, t in enumerate(idents):
            if t.text in ("struct", "union", "enum", "class"):
                if j + 1 < len(idents) and idents[j + 1].text not in _CPP_TYPE_KEYWORDS:
                    tag = idents[j + 1].text
                    if tag not in structs:
                        structs.append(tag)
                break
        return

    # Check for struct/union/enum/class definition (forward decl or with body).
    for j, t in enumerate(idents):
        if t.text in ("struct", "union", "enum", "class") and j + 1 < len(idents):
            next_ident = idents[j + 1].text
            # RR37-13: the C twin's control set — the _CPP_CONTROL_KEYWORDS
            # this line named was defined nowhere; the NameError emptied the
            # WHOLE skeleton for any forward decl, struct-typed global or
            # named enum (the "never raises" envelope swallowed it)
            if next_ident not in _CPP_TYPE_KEYWORDS and next_ident not in _C_CONTROL_KEYWORDS:
                if terminator == "{":
                    if next_ident not in structs:
                        structs.append(next_ident)
                    return
                # Forward declaration (class Foo;) — RR14-30's law, ported
                # from the C twin: RETURN when the tag is the LAST identifier
                # (falling through cataloged the type tag as a global); a
                # struct-typed global (struct Foo bar;) falls through.
                if j + 2 >= len(idents):
                    return

    # Function pattern: ident followed by ( at depth 0.
    p_depth = 0
    seen_assign = False
    for j in range(len(buf_tokens)):
        tok = buf_tokens[j]
        if tok.kind == "punct" and tok.text == "=" and p_depth == 0:
            # RR37-14 (RR24-79's law, ported): everything after '=' is
            # an INITIALIZER — a '(' there is a call in the initializer
            # (auto cfg = load_config(42);), not a declarator's
            # parameter list. The old scan recorded load_config as a
            # phantom function and never named cfg at all.
            seen_assign = True
        if tok.kind == "punct" and tok.text == "(":
            if seen_assign:
                p_depth += 1
                continue
            if p_depth == 0 and j > 0:
                name_tok = buf_tokens[j - 1]
                # Check for operator overload (RR36-11: the shared seat).
                is_op, op_name = _operator_name_before_paren(buf_tokens, j)
                if is_op:
                    _, paren_raw_idx = buf[j] if isinstance(buf[j], tuple) else (None, 0)
                    params = _extract_params(all_tokens, paren_raw_idx) if paren_raw_idx else ""
                    sig = f"{op_name}({params})"
                    if sig not in functions:
                        functions.append(sig)
                    return
                if name_tok.text in _C_CONTROL_KEYWORDS or name_tok.text in _CPP_TYPE_KEYWORDS:
                    p_depth += 1
                    continue
                if name_tok.kind == "ident":
                    _, paren_raw_idx = buf[j] if isinstance(buf[j], tuple) else (None, 0)
                    params = _extract_params(all_tokens, paren_raw_idx) if paren_raw_idx else ""
                    sig = f"{name_tok.text}({params})" if params else f"{name_tok.text}(void)"
                    if sig not in functions:
                        functions.append(sig)
                    return
            p_depth += 1
        elif tok.kind == "punct" and tok.text == ")":
            p_depth = max(0, p_depth - 1)

    # Global variable: last non-keyword identifier.
    # RR37-14 (RR24-79's law, ported): with an initializer, the DECLARED
    # name is the last ident BEFORE the '=' (int g_val = init(42); names
    # g_val, never the initializer's callee).
    cand = idents
    if seen_assign:
        assign_idx2 = next(
            (j2 for j2, tk in enumerate(buf_tokens)
             if tk.kind == "punct" and tk.text == "="), None)
        if assign_idx2 is not None:
            cand = [tk for tk in buf_tokens[:assign_idx2]
                    if tk.kind == "ident"]
    for t in reversed(cand):
        if (t.text not in _CPP_TYPE_KEYWORDS
                and t.text not in _C_CONTROL_KEYWORDS
                and t.text not in _CPP_ACCESS_KEYWORDS):
            globals_.append(t.text)
            return


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def extract_skeleton(text: str) -> SkeletonResult:
    """Extract the top-level entity skeleton from a C++ source file.

    Returns a :class:`SkeletonResult` (reused from c_skeleton) with includes,
    macros, typedefs, structs (class names), functions (free functions +
    ``Class::method`` signatures), and globals. ``using`` declarations are
    folded into ``includes`` for rendering. Never raises — degrades gracefully
    to an empty result on any parsing failure.
    """
    if not text or not text.strip():
        return SkeletonResult()
    try:
        tokens = _tokenize(text)
        return _extract_cpp_skeleton_from_tokens(tokens)
    except Exception:  # noqa: BLE001 — skeleton is advisory; never crash
        return SkeletonResult()
