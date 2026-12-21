"""Canonical string/comment lexer — the single source of truth for blanking.

Prior to this module, string/comment blanking was scattered across 7 sites in
6 files (``_blank_all_strings``, ``_blank_text_strings``, ``_mask_strings_and_
comments``, ``_strip_trailing_comment``, ``_multi_string_open_count``/``_closes``,
``_body_below_header``) with 3 tiers of coverage that
DRIFTED: some handled Rust raw strings, others C++ raw, others neither; some
preserved f-string interpolations, others blanked them. Every raw-string /
f-string / C++-raw silent-wrong-output bug traced to one site using a narrower
definition of "string" than another.

This module exposes ONE function — :func:`blank_strings_and_comments` — backed
by the character-scan state machine originally written for ``parse_family_a``
(``_advance_string_comment`` + ``_AStrState``). The char-scan was already the
correct, complete implementation (Rust raw hash-count matching, C++ raw
delimiter matching, escapes, line/block comments, f-string interpolation); it
was just private to the parser loop. Lifting it here makes it available to every
blanking site so the definition of "string" and "comment" is uniform everywhere.

Coverage (all handled by the single char-scan):

* **Regular strings** — ``"..."`` and ``'...'`` (with ``\\`` escapes).
* **Python triple-quotes** — ``\"\"\"...\"\"\"`` and ``'''...'''`` (multi-line).
* **Rust raw strings** — ``r"..."``, ``r#"..."#``, ``r##"..."##`` (any hash
  count); the closer must match the opener's hash count exactly. Also ``br#"..."#``
  / ``rb#"..."#``.
* **C++ raw strings** — ``R"DELIM(...)DELIM"`` (DELIM any d-char run, incl.
  empty) with optional encoding prefixes ``u8``/``L``/``u``/``U`` (so ``u8R"x(...)x"``,
  ``LR"(...)"``, etc.). The closer is ``)DELIM"``.
* **Rust char literals** — ``'X'`` (NOT lifetimes ``'a`` / ``'static``, which are
  left as code; NOT C++14 digit separators ``1'000``).
* **Comments** — ``//`` line and ``/* */`` block (Family-A brace languages) OR
  ``#`` line (Family-B Python/Ruby), selected by the ``lang`` parameter.

The blanking is **length-preserving** (each consumed char becomes ``"_"`` for
strings / ``" "`` for comments by default) so byte offsets in the blanked text
align with the original — the inline-comment-stripping and region-extraction
sites depend on this alignment.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from capybase.adapters.language import _DERIVED as _LANG_DERIVED


# ---------------------------------------------------------------------------
# Language → comment-style dispatch
# ---------------------------------------------------------------------------

#: Languages using ``//`` line comments and ``/* */`` block comments (Family A).
#: Every other language defaults to ``#`` line comments (Family B: Python/Ruby).
#: Derived from ``language._LANGUAGE_CATALOG`` (the single literal) so it stays
#: in sync with ``abstract_parser._LANG_FAMILY`` — previously these were two
#: independent sets that had drifted.
_FAMILY_A_LANGS: frozenset[str] = _LANG_DERIVED.family_a_langs


def _lang_uses_slash_comments(lang: str | None) -> bool:
    """True when ``lang`` uses ``//`` / ``/* */`` comments (Family A).

    ``None`` defaults to Family B (Python/Ruby, ``#`` comments) — matching the
    long-standing default of every blanking site that predates this module.
    """
    if lang is None:
        return False
    return (lang or "").strip().lower() in _FAMILY_A_LANGS


#: Languages whose preprocessor splices ``\\`` + newline into a logical line.
#: A ``\\`` immediately before a newline inside a ``//`` line comment continues
#: the comment onto the next line. Scoped to C/C++ only (the canonical IDs plus
#: the ``c++`` alias): Rust/Go/JS/TS are also slash-comment (Family A) but do
#: NOT splice, and changing them would risk regressions for no benefit. Python's
#: explicit line continuation (``\\``-newline) does not apply to ``#`` comments.
#: The set is language NAMES (matching ``_FAMILY_A_LANGS``'s membership model),
#: NOT file extensions — ``detect_language`` canonicalizes ``.h``/``.cc`` etc.
#: to ``c``/``cpp`` before any caller reaches the blanker.
_LINE_CONTINUATION_LANGS: frozenset[str] = frozenset({"c", "cpp", "c++"})


def _lang_splices_line_continuation(lang: str | None) -> bool:
    """True when a ``\\`` immediately before a newline continues a line comment.

    Scoped to C/C++: the C/C++ preprocessor splices ``\\`` + newline, so a
    ``//`` comment ending in ``\\`` runs onto the next physical line. Without
    this, braces inside such a continued comment would leak into brace-balance
    on macro-heavy C/C++ — a silent correctness skew.
    """
    if lang is None:
        return False
    return (lang or "").strip().lower() in _LINE_CONTINUATION_LANGS


#: Not a language: the masker's reading for a text written in several
#: languages at once — a repository's test files, a manifest beside code
#: — where BOTH ``//`` and ``#`` open a line comment. The seats that read
#: such a text pass this where a language goes.
MIXED_LINE_COMMENTS = "mixed-line-comments"

#: RF-751: ONE comment-style table. The blanker wrapper AND the walk
#: both read this, so a new comment law lands ONCE — RR38-16 (the C/C++
#: ``\\`` line-continuation) was the second law the wrapper learned and
#: the walk never did; RR36-09's canonicalization was the first. Returns
#: ``(slash_comments, hash_comments, line_continuation)``.
def comment_style_table(lang: str | None) -> tuple[bool, bool, bool]:
    slash_lang = _lang_uses_slash_comments(lang)
    mixed = (lang or "").strip().lower() == MIXED_LINE_COMMENTS
    # Every language uses exactly one style (Family A → ``//``, Family B
    # and unknown text → ``#``); the mixed reading uses both.
    slash = slash_lang or mixed
    hash_c = (not slash_lang) or mixed
    line_cont = _lang_splices_line_continuation(lang)
    return slash, hash_c, line_cont


# ---------------------------------------------------------------------------
# String-prefix detection (Rust raw + C++ raw)
# ---------------------------------------------------------------------------

#: String-prefix runes that introduce a non-plain string literal whose closing
#: quote rule differs from a bare ``"``. Used to recover Rust raw strings.
_RAW_PREFIX_RUNES = frozenset("rRbB")

#: String-prefix runes that can carry an f-string prefix (``f`` alone or the
#: raw combos ``fr``/``rf``, any case). Python-only — no other language here
#: prefixes a string literal with ``f``.
_FSTRING_PREFIX_RUNES = frozenset("fFrR")

#: Hex-digit characters — used to detect C++14 digit separators (``1'000``).
_HEXDIGITS = frozenset("0123456789abcdefABCDEF")


def _match_string_prefix(src: str, quote_idx: int) -> int:
    """Detect a Rust string prefix ending at ``src[quote_idx] == '"'``.

    Returns the number of trailing ``#`` chars for a Rust raw string
    (``r#"..."#`` → N; ``r"..."`` → 0), or ``0`` for a recognized prefix that
    still closes on a plain ``"`` (byte strings ``b"..."``, ordinary ``"``).
    Returns ``0`` when no prefix is present (the caller treats it as a plain
    quote with hash count 0).

    Recognized Rust raw forms: ``r#*"`` / ``b"`` / ``br#*"`` / ``rb#*"`` — the
    rune ``r`` (possibly preceded by ``b``) optionally followed by 1+ ``#``.
    A raw string's closer is ``"`` + the same number of ``#``.
    """
    j = quote_idx - 1
    # Count trailing ``#`` (the raw-string hash count).
    hash_count = 0
    while j >= 0 and src[j] == "#":
        hash_count += 1
        j -= 1
    # Collect the identifier-run of prefix runes (r, b, br, rb — only these).
    runes: list[str] = []
    while j >= 0 and src[j] in _RAW_PREFIX_RUNES:
        runes.append(src[j])
        j -= 1
    if not runes:
        # No prefix rune. ``#`` before a bare ``"`` (e.g. ``#"``) isn't a raw
        # string — treat as plain quote.
        return 0
    # Word-boundary check: the rune run must be preceded by a non-identifier
    # character (or start of input). Otherwise the runes are the tail of an
    # identifier (``myr#"..."#`` — the ``r`` is part of ``myr``), not a prefix.
    if j >= 0 and (src[j].isalnum() or src[j] == "_"):
        return 0
    prefix = "".join(reversed(runes)).lower()
    # Valid raw-string prefixes: ``r`` or ``br``/``rb`` (raw / byte-raw). A bare
    # ``b`` is a byte string that closes on a plain ``"`` (hash_count must be 0).
    if prefix in ("r", "br", "rb"):
        return hash_count
    if prefix == "b" and hash_count == 0:
        return 0
    # Unrecognized rune combination — treat as plain (no special closer).
    return 0


def _match_fstring_prefix(src: str, quote_idx: int) -> bool:
    """Detect a Python f-string prefix ending at ``src[quote_idx]``.

    The word-boundary law ``_match_string_prefix`` uses: the rune run
    before the quote must be an f-bearing prefix (``f``/``F``, raw combos
    included) preceded by a non-identifier character (or start of input) —
    else the ``f`` is the tail of an identifier and the quote opens a
    plain string.
    """
    j = quote_idx - 1
    runes: list[str] = []
    while j >= 0 and src[j] in _FSTRING_PREFIX_RUNES:
        runes.append(src[j])
        j -= 1
    if not runes:
        return False
    if j >= 0 and (src[j].isalnum() or src[j] == "_"):
        return False
    return "".join(reversed(runes)).lower() in ("f", "fr", "rf")


def _opens_fstring_field(src: str, brace_idx: int) -> bool:
    """True when the ``{`` at ``src[brace_idx]`` opens a replacement field.

    Python's doubled-brace law: a brace run renders its pairs as literal
    braces and, when the run is odd, its final brace opens a field — so
    a brace opens a field only when an EVEN number of braces immediately
    precede it in its run AND the next source character is not ``{``
    (``f"{{x}}"`` is a literal; ``f"{{{x}}}"`` renders braces around a
    live field). Refusing the entry on the next char alone is not
    enough: the second brace of a doubled pair is followed by the field
    text and would open on it.
    """
    j = brace_idx - 1
    left = 0
    while j >= 0 and src[j] == "{":
        left += 1
        j -= 1
    return left % 2 == 0 and src[brace_idx + 1 : brace_idx + 2] != "{"


def _match_cpp_raw_prefix(src: str, quote_idx: int, n: int) -> str | None:
    """Detect a C++ raw-string opener ending at ``src[quote_idx] == '"'``.

    C++ raw strings have the form ``[u8|L|u|U]R"DELIM(...)DELIM"`` where DELIM
    is an optional identifier (the raw-string delimiter). The closer is
    ``)DELIM"``. Returns the delimiter string (possibly empty) when this is a
    C++ raw string opener, or ``None`` otherwise.
    """
    j = quote_idx - 1
    if j < 0 or src[j] != "R":
        return None
    k = j - 1
    # Optional encoding prefix: u8, L, u, U (case-sensitive per the standard).
    if k >= 0 and src[k] == "8" and k - 1 >= 0 and src[k - 1] in ("u", "U", "L"):
        k -= 2
    elif k >= 0 and src[k] in ("L", "u", "U"):
        k -= 1
    # Word boundary: the char before the (encoding-prefixed) R must be a
    # non-identifier char (or start of input).
    if k >= 0 and (src[k].isalnum() or src[k] == "_"):
        return None
    # Look ahead from after the quote for DELIM + "(". DELIM is an optional run
    # of d-chars (anything except whitespace, parens, backslash; up to 16 chars).
    a = quote_idx + 1
    delim_start = a
    while a < n and src[a] not in ("(", ")", " ", "\t", "\n"):
        delim = src[delim_start:a]
        if len(delim) > 16:
            return None
        a += 1
    if a >= n or src[a] != "(":
        return None
    return src[delim_start:a]


def match_string_prefix(src: str, quote_idx: int) -> int:
    """Public canonical form of :func:`_match_string_prefix`.

    Single implementation of the Rust string-prefix detection (raw/byte
    strings, hash counts) — abstract_parser's drifted copy was removed in
    favor of this one (EXTEND-94). Returns the raw-string hash count, 0 for
    a prefix that closes on a plain quote, 0 for no prefix.
    """
    return _match_string_prefix(src, quote_idx)


def match_cpp_raw_prefix(src: str, quote_idx: int, n: int) -> str | None:
    """Public canonical form of :func:`_match_cpp_raw_prefix`.

    Single implementation of the C++ raw-string opener detection
    (``[u8|L|u|U]R"DELIM(...)DELIM"``) — abstract_parser's drifted copy was
    removed in favor of this one (EXTEND-94). Returns the delimiter (possibly
    empty) or None.
    """
    return _match_cpp_raw_prefix(src, quote_idx, n)


# ---------------------------------------------------------------------------
# Char-scan state machine
# ---------------------------------------------------------------------------


@dataclass
class _LexState:
    """Mutable string/comment state for the char-scan.

    ``in_str`` is one of ``'"'``, ``"'"``, ``"`"`` (JS template), ``"char"``
    (Rust char literal), ``"triple_d"`` / ``"triple_s"`` (Python triple-quoted),
    or ``None``. When ``in_str == '"'`` and ``hash_count > 0`` we're inside a
    Rust raw string (``r#"..."#``). When ``in_cpp_raw`` is True we're inside a
    C++ raw string (whose delimiter may be empty — ``R"(...)"`` — so a separate
    flag is needed rather than testing ``cpp_raw_delim`` for truthiness).
    ``in_fstring`` is True when the current string's opener carried an
    f-string prefix (``f``/``F``, raw combos included): the interpolation
    entries require it — a plain string's ``{`` is string content, not
    interpolation — and, like ``in_cpp_raw``, it is a flag because the
    opener branch only marks prefixes.
    """
    in_str: str | None = None
    # R30-F1: the 0-based line where the CURRENT string opened (the
    # opt-in unclosed-string report rides EOF state; -1 = none).
    str_open_line: int = -1
    hash_count: int = 0
    in_cpp_raw: bool = False
    cpp_raw_delim: str = ""
    in_fstring: bool = False
    in_line_comment: bool = False
    in_block_comment: bool = False
    # Python f-string: when non-None, we're inside the ``{...}`` interpolation of
    # an f-string whose opener quote is this char (so the interpolation's code
    # is NOT blanked even though we're "inside a string"). Nested braces track
    # depth via ``fstring_depth``.
    in_fstring_interp: str | None = None
    fstring_depth: int = 0



def _blank_strings_and_comments_scan(
    src: str,
    *,
    slash_comments: bool,
    hash_comments: bool,
    blank_strings: bool,
    blank_comments: bool,
    preserve_fstring_interpolation: bool,
    string_char: str = "_",
    comment_char: str = " ",
    line_continuation: bool = False,
    nested_block_comments: bool = False,
    unclosed_string_out: "list[tuple[int, str]] | None" = None,
) -> str:
    """The core char-scan. Produces blanked text, length-preserving.

    See :func:`blank_strings_and_comments` for the public wrapper. This internal
    takes explicit comment-style flags so it can be reused for mixed cases.
    ``nested_block_comments`` (RF-757): rust's nested-block-comment law,
    the walk's own — pass True only for rust.

    R30-F1: ``unclosed_string_out`` (opt-in, output-identical when unset)
    receives ``(open_line, quote_kind)`` when the scan reaches EOF inside
    an UNCLOSED string — the state the masked view hides by swallowing
    everything below the opener (an unclosed comment at EOF is a legal
    trailing comment and is never reported).
    """
    n = len(src)
    st = _LexState()
    out: list[str] = []
    cur_line = 0
    block_depth = 0  # rust nested-block-comment depth (RF-757)
    i = 0
    while i < n:
        ch = src[i]
        nxt = src[i + 1] if i + 1 < n else ""

        # --- newline: emit as-is, close line comment (unless continued) ---
        if ch == "\n":
            if st.in_line_comment:
                # C/C++ preprocessor line-continuation: when the char just
                # before this newline in the SOURCE was a backslash, the ``//``
                # comment runs onto the next physical line. Inspect ``src``
                # (not ``out`` — the backslash was already blanked to
                # ``comment_char`` by the in-comment branch) and stay in the
                # comment. RR30-18: the NEWLINE ITSELF still emits as-is —
                # blanking it (the old ``comment_char`` append) made the
                # masked text carry one fewer ``\n`` than the source,
                # breaking masked_lines' one-for-one index law for c/cpp;
                # the splice needs the comment STATE to continue, not the
                # line PARTITION to merge (the continued line's content
                # blanks either way).
                prev_src = src[i - 1] if i > 0 else ""
                if line_continuation and prev_src == "\\":
                    out.append(ch)
                    cur_line += 1
                    i += 1
                    continue
                st.in_line_comment = False
            out.append(ch)
            cur_line += 1
            i += 1
            continue

        # --- inside a line comment: blank until newline ---
        if st.in_line_comment:
            out.append(comment_char if blank_comments else ch)
            i += 1
            continue

        # --- inside a block comment: blank until ``*/`` ---
        if st.in_block_comment:
            if nested_block_comments and ch == "/" and nxt == "*":
                # RF-757 (RR37-56): the walk's rust nested-block law —
                # /* /* */ */ is ONE comment. The blanker closed at the
                # inner */ and emitted `trailing } */` as CODE, and
                # _braces_balanced false-failed legal rustdoc.
                block_depth += 1
                out.append(comment_char if blank_comments else ch)
                out.append(comment_char if blank_comments else "*")
                i += 2
                continue
            if ch == "*" and nxt == "/":
                if nested_block_comments and block_depth > 1:
                    block_depth -= 1
                    out.append(comment_char if blank_comments else ch)
                    out.append(comment_char if blank_comments else "/")
                    i += 2
                    continue
                st.in_block_comment = False
                block_depth = 0
                out.append(comment_char if blank_comments else ch)
                out.append(comment_char if blank_comments else "/")
                i += 2
                continue
            out.append(comment_char if blank_comments else ch)
            i += 1
            continue

        # --- inside an f-string interpolation: emit code verbatim until ``}`` ---
        if st.in_fstring_interp is not None and preserve_fstring_interpolation:
            # Nested braces inside the interpolation (e.g. ``f"{d['x']}"`` or
            # ``f"{ {x:1} }"``) — track depth so the interpolation's own ``}``
            # doesn't end it prematurely.
            if ch in ("'", '"'):
                # RR21-26: a quote opens a NESTED string literal inside
                # the interpolation expression — its content may carry
                # braces ('}'), and the depth counter read one as the
                # interpolation's terminator, closed the state early,
                # and blanked the REST OF THE LINE as string content
                # (the mask corrupted the source). Scan the nested
                # literal to its own closer (backslash escapes
                # honored), emitting verbatim: the delimiters bound
                # what the brace counter may see.
                quote_char = ch
                out.append(ch)
                i += 1
                while i < n and src[i] != quote_char:
                    if src[i] == "\\" and i + 1 < n:
                        out.append(src[i])
                        out.append(src[i + 1])
                        i += 2
                        continue
                    out.append(src[i])
                    i += 1
                if i < n:
                    out.append(src[i])
                    i += 1
                continue
            if ch == "{":
                st.fstring_depth += 1
                out.append(ch)
                i += 1
                continue
            if ch == "}":
                st.fstring_depth -= 1
                if st.fstring_depth == 0:
                    # End of interpolation — return to string state.
                    st.in_str = st.in_fstring_interp
                    st.in_fstring_interp = None
                    out.append(ch)
                    i += 1
                    continue
                out.append(ch)
                i += 1
                continue
            # A quote INSIDE the interpolation opens a nested string — recurse
            # via the normal string-entry logic below by NOT treating this char
            # as interpolation code. Fall through to the string detection, but
            # remember we're in an interpolation so the nested string's closer
            # returns us here. (Simplified: blank the nested string content.)
            # For now, emit interpolation code verbatim (the common case).
            out.append(ch)
            i += 1
            continue

        # --- inside a string literal: blank until the closer ---
        if st.in_str is not None:
            # Backslash escapes (NON-raw strings only).
            if ch == "\\":
                # RR23-25: C++ raw strings (R"(...)") carry
                # hash_count == 0 — the raw-ness test must include
                # in_cpp_raw, else a trailing backslash ate the
                # following newline and the line mask desynced by
                # one line per escaped newline (probe pre-fix:
                # [False, True, False, False] for a 3-line raw
                # string). Same law _in_spanning already holds.
                if st.in_str == '"' and (st.hash_count > 0
                                         or st.in_cpp_raw):
                    # Raw strings treat backslash literally.
                    out.append(string_char if blank_strings else ch)
                    i += 1
                    continue
                out.append(string_char if blank_strings else ch)
                if i + 1 < n:
                    # RR9-43: an escaped NEWLINE (the line-continuation
                    # \<lf> inside a string) stays a NEWLINE — the mask
                    # is length-preserving AND line-structure-preserving;
                    # blanking it to '_' collapsed physical lines and
                    # diverged masked line counts from the source (the
                    # brace-depth walkers then IndexError'd off the end).
                    _nxt = src[i + 1]
                    if _nxt == "\n":
                        # RR32-02: the emitted newline is a REAL line
                        # — every other newline path increments
                        # cur_line; the omission shifted the unclosed
                        # opener's line by one per preceding
                        # line-continuation, and the repair rung
                        # appended the closer to the WRONG raw line.
                        cur_line += 1
                    out.append(
                        "\n" if _nxt == "\n"
                        else (string_char if blank_strings else _nxt))
                i += 2
                continue
            # Char-literal closer: 'X'
            if st.in_str == "char" and ch == "'":
                st.in_str = None
                out.append(string_char if blank_strings else ch)
                i += 1
                continue
            # Single-quoted string closer.
            if st.in_str == "'" and ch == "'":
                st.in_str = None
                out.append(string_char if blank_strings else ch)
                i += 1
                continue
            # JS template literal closer.
            if st.in_str == "`" and ch == "`":
                st.in_str = None
                out.append(string_char if blank_strings else ch)
                i += 1
                continue
            # Double-quoted string: handle closers (plain / Rust raw / C++ raw)
            # and f-string interpolation entry. Only fires when ch == '"'.
            if st.in_str == '"' and ch == '"':
                # C++ raw closer: ``"`` preceded by ``)`` + delim. The delimiter
                # may be empty (``R"(...)"``), so we check a dedicated flag
                # (``in_cpp_raw``) rather than the delim string's truthiness.
                if st.in_cpp_raw:
                    delim = st.cpp_raw_delim
                    need = ")" + delim
                    start = i - len(need)
                    if start >= 0 and src[start:i] == need:
                        st.in_str = None
                        st.in_cpp_raw = False
                        st.cpp_raw_delim = ""
                        out.append(string_char if blank_strings else ch)
                        i += 1
                        continue
                    # Embedded quote — not the closer; fall through to blank.
                # Rust raw closer: ``"`` + EXACTLY ``hash_count`` ``#`` chars
                # (not more). ``"###`` (3 hashes) does NOT close ``r##"..."##``
                # (2 hashes) — the closing hash run must equal the opener's
                # exactly (Rust Reference).
                elif st.hash_count > 0:
                    hc = st.hash_count
                    tail = src[i + 1 : i + 1 + hc]
                    after = src[i + 1 + hc] if i + 1 + hc < n else ""
                    if (
                        len(tail) == hc
                        and tail == "#" * hc
                        and after != "#"  # not part of a longer hash run
                    ):
                        st.in_str = None
                        st.hash_count = 0
                        out.append(string_char if blank_strings else ch)
                        for _ in range(hc):
                            out.append(string_char if blank_strings else "#")
                        i += 1 + hc
                        continue
                    # Not the closer; fall through to blank.
                else:
                    # Plain double-quote closer.
                    st.in_str = None
                    out.append(string_char if blank_strings else ch)
                    i += 1
                    continue
            # Triple-quote closer (Python ``"""`` / ``'''``).
            if st.in_str in ("triple_d", "triple_s"):
                marker = '"""' if st.in_str == "triple_d" else "'''"
                if src[i : i + 3] == marker:
                    st.in_str = None
                    out.append(string_char if blank_strings else ch)
                    out.append(string_char if blank_strings else ch)
                    out.append(string_char if blank_strings else ch)
                    i += 3
                    continue
                # f-string interpolation entry inside a triple-quote string.
                if (
                    preserve_fstring_interpolation
                    and st.in_fstring
                    and ch == "{"
                    and _opens_fstring_field(src, i)
                    and st.in_fstring_interp is None
                ):
                    st.in_fstring_interp = st.in_str
                    st.fstring_depth = 1
                    out.append(ch)
                    i += 1
                    continue
                # Content char in triple-quote — blank and advance.
                out.append(string_char if blank_strings else ch)
                i += 1
                continue
            # f-string interpolation entry inside a regular double-quote string.
            if (
                st.in_str == '"'
                and preserve_fstring_interpolation
                and st.in_fstring
                and ch == "{"
                and _opens_fstring_field(src, i)
                and not st.in_cpp_raw
                and st.hash_count == 0
                and st.in_fstring_interp is None
            ):
                st.in_fstring_interp = '"'
                st.fstring_depth = 1
                out.append(ch)
                i += 1
                continue
            # f-string interpolation entry inside a single-quote string: the
            # opener files Python's ``f'...'`` under the ``char`` kind, so the
            # entry rides that kind — the state class's ``in_fstring`` law
            # (a real f-string's ``{`` starts code) must hold for it like it
            # does for the ``"`` kind above.
            if (
                st.in_str == "char"
                and preserve_fstring_interpolation
                and st.in_fstring
                and ch == "{"
                and _opens_fstring_field(src, i)
                and st.hash_count == 0
                and st.in_fstring_interp is None
            ):
                st.in_fstring_interp = "char"
                st.fstring_depth = 1
                out.append(ch)
                i += 1
                continue
            # Ordinary content char inside any string — blank and advance.
            out.append(string_char if blank_strings else ch)
            i += 1
            continue

        # --- not in string/comment: detect transitions into one ---
        # R30-F1: stamp the current line on every code char — whichever
        # open branch fires below reads it as the string's opening line.
        st.str_open_line = cur_line
        if slash_comments and ch == "/" and nxt == "/":
            st.in_line_comment = True
            out.append(comment_char if blank_comments else ch)
            out.append(comment_char if blank_comments else "/")
            i += 2
            continue
        if slash_comments and ch == "/" and nxt == "*":
            st.in_block_comment = True
            block_depth = 1  # nested-block depth (rust `/* /* */ */`)
            out.append(comment_char if blank_comments else ch)
            out.append(comment_char if blank_comments else "*")
            i += 2
            continue
        if hash_comments and ch == "#":
            st.in_line_comment = True
            out.append(comment_char if blank_comments else ch)
            i += 1
            continue
        if ch == '"':
            # Python triple-quote opener?
            if src[i : i + 3] == '"""':
                st.in_str = "triple_d"
                st.in_fstring = _match_fstring_prefix(src, i)
                out.append(string_char if blank_strings else ch)
                out.append(string_char if blank_strings else ch)
                out.append(string_char if blank_strings else ch)
                i += 3
                continue
            # C++ raw string opener?
            cpp_delim = _match_cpp_raw_prefix(src, i, n)
            if cpp_delim is not None:
                st.in_str = '"'
                st.in_cpp_raw = True
                st.cpp_raw_delim = cpp_delim
                st.in_fstring = False
                out.append(string_char if blank_strings else ch)
                i += 1
                continue
            # Rust raw / byte string?
            prefix = _match_string_prefix(src, i)
            st.in_str = '"'
            st.hash_count = prefix
            st.in_fstring = _match_fstring_prefix(src, i)
            # f-string interpolation entry on the NEXT ``{`` is handled in the
            # in_str branch above (we mark the raw prefix and the f-string
            # prefix here).
            out.append(string_char if blank_strings else ch)
            i += 1
            continue
        if ch == "'":
            # Triple single-quote (Python)?
            if src[i : i + 3] == "'''":
                st.in_str = "triple_s"
                st.in_fstring = _match_fstring_prefix(src, i)
                out.append(string_char if blank_strings else ch)
                out.append(string_char if blank_strings else ch)
                out.append(string_char if blank_strings else ch)
                i += 3
                continue
            nxt1 = src[i + 1] if i + 1 < n else ""
            nxt2 = src[i + 2] if i + 2 < n else ""
            prev = src[i - 1] if i > 0 else ""
            # Rust lifetime ('a / 'static) — only in Family-A (Rust). In
            # Python/JS, 'x' is always a string/char literal, never a lifetime.
            if (
                slash_comments  # Family-A only
                and (nxt1.isalpha() or nxt1 == "_")
                and nxt2 != "'"
                and not (prev.isalnum() or prev == "_")
            ):
                # Rust lifetime — code, not a string.
                out.append(ch)
                i += 1
                continue
            # C++14 digit separator (1'000'000): hex ' hex, no closing '.
            # Family-A only, like the lifetime gate above: in Python the
            # one identifier text that can precede a ' is a string prefix
            # and two are hex digits — b'abc' / f'deadbeef' read as a
            # separator, the literal's CLOSER opened a string, and the
            # rest of the file desynced.
            if (slash_comments and prev in _HEXDIGITS
                    and nxt1 in _HEXDIGITS and nxt2 != "'"):
                out.append(ch)
                i += 1
                continue
            st.in_str = "char"
            # Python's single-quoted f-string (``f'...'``, the common
            # spelling) files under this kind too — the kind exists for
            # Rust's char literal, but the opener must still mark the
            # f-string prefix so the interpolation entry below can ride
            # it like the ``"`` kind's.
            st.in_fstring = _match_fstring_prefix(src, i)
            out.append(string_char if blank_strings else ch)
            i += 1
            continue
        if ch == "`":
            # JS template literal.
            st.in_str = "`"
            # The latch assigns at every opener: a plain opener's False
            # clears a latch a preceding f-string left set. Nothing reads
            # it for this kind (template literals have no interpolation
            # entry here), but the field's law is that the latch describes
            # the CURRENT string, not whichever opened last with a prefix.
            st.in_fstring = False
            out.append(string_char if blank_strings else ch)
            i += 1
            continue

        # Ordinary code char.
        out.append(ch)
        i += 1

    if (unclosed_string_out is not None and st.in_str is not None
            and st.str_open_line >= 0):
        # RR32-01: a RAW opener (rust r#".. / r#"..#, C++ R"(..)")
        # reports kind "raw" — its closer is quote+hash(es) or the
        # paren delimiter, NOT a bare quote; consumers that can only
        # append a plain closer must decline the class instead of
        # "repairing" it into a still-unterminated string.
        _kind = st.in_str
        if (_kind in ('"', "'")
                and (st.hash_count > 0 or st.in_cpp_raw)):
            _kind = "raw"
        unclosed_string_out.append((st.str_open_line, _kind))
    return "".join(out)


def blank_strings_and_comments(
    text: str,
    lang: str | None = None,
    *,
    blank_strings: bool = True,
    blank_comments: bool = True,
    preserve_fstring_interpolation: bool = False,
    string_char: str = "_",
    comment_char: str = " ",
    unclosed_string_out: "list[tuple[int, str]] | None" = None,
) -> str:
    """Blank string-literal and comment contents (length-preserving).

    The canonical lexer for all structural-analysis blanking sites. Handles
    every string form (regular, triple-quote, Rust raw, C++ raw, char literals,
    JS template literals) and both comment styles (``//``/``/* */`` for Family A,
    ``#`` for Family B), selected by ``lang``.

    Args:
        text: the source text.
        lang: the language (selects comment style). ``None`` defaults to
            Family B (Python/Ruby, ``#`` comments) — matching the historical
            default of every blanking site.
        blank_strings: when True (default), replace string-literal contents with
            ``string_char`` (length-preserving; default ``"_"``).
        blank_comments: when True (default), replace comment contents with
            ``comment_char`` (length-preserving; default ``" "``).
        preserve_fstring_interpolation: when True, the ``{...}`` interpolation
            of an f-string is emitted VERBATIM (as code) rather than blanked.
            The validator path needs this (it must see ``{foo()}`` calls so a
            dropped side-effect is detectable); the fingerprint path leaves it
            False (the whole f-string is blanked uniformly).

    Returns:
        The blanked text (same length as ``text``).
    """
    # RF-751: the ONE comment-style table (shared with the walk —
    # see comment_style_table; the laws must not drift between the
    # mask view and the ledger view).
    slash, hash_c, line_cont = comment_style_table(lang)
    from capybase.langs import canonical_language
    nested = canonical_language(lang) == "rust"
    return _blank_strings_and_comments_scan(
        text,
        slash_comments=slash,
        hash_comments=hash_c,
        blank_strings=blank_strings,
        blank_comments=blank_comments,
        preserve_fstring_interpolation=preserve_fstring_interpolation,
        string_char=string_char,
        comment_char=comment_char,
        line_continuation=line_cont,
        nested_block_comments=nested,
        unclosed_string_out=unclosed_string_out,
    )


def blank_strings(text: str, lang: str | None = None, *,
                  preserve_fstring_interpolation: bool = False,
                  string_char: str = "_") -> str:
    """Blank ONLY string-literal contents (comments preserved). Thin wrapper."""
    return blank_strings_and_comments(
        text, lang,
        blank_strings=True, blank_comments=False,
        preserve_fstring_interpolation=preserve_fstring_interpolation,
        string_char=string_char,
    )


def blank_comments(text: str, lang: str | None = None) -> str:
    """Blank ONLY comment contents (strings preserved). Thin wrapper."""
    return blank_strings_and_comments(
        text, lang,
        blank_strings=False, blank_comments=True,
    )


# Rust raw strings: r"...", r#"..."#, r##"..."##, br#"..."#, rb#"..."#.
# C++ raw strings: R"(...)", R"x(...)x", R"DELIM(...)DELIM" with optional
# prefixes LR/u8R/uR/UR. The Rust closer is ``"`` + exactly N ``#`` matching the
# opener; the C++ closer is ``)DELIM"`` matching the opener's delimiter. Both
# handle embedded quotes (content stops only at the matching closer). Without
# this, raw strings with embedded quotes split the regular-string match,
# exposing their content to comment/identifier extraction (false renames,
# phantom symbols). The C++ uppercase ``R`` forms must be recognized too, or a
# C++ rename touching a raw-string value fails to pair in the fingerprint layer
# (parser-level brace tracking already handles them via match_cpp_raw_prefix).
# Two patterns (can't be one alternation: the Rust closer backreferences the
# ``#``-run capture, the C++ closer backreferences the delimiter capture, and a
# backreference can't be conditional). Apply C++ first (longer prefixes), then
# Rust.
_CPP_RAW_STRING_RE = re.compile(
    # DELIM is any run of non-paren/quote/backslash chars (incl. empty). The
    # closer is )<DELIM>" (paren, delimiter, quote) — NOT ")<DELIM>".
    r'(?<![A-Za-z0-9_])(?:u8R|uR|UR|LR|R)"([^()\\]*)\(.*?\)\1"',
    re.DOTALL,
)
_RAW_STRING_RE = re.compile(
    r'(?<![A-Za-z0-9_])(?:br|rb|r)(#*)"((?:(?!"\1).)*?)"\1',
    re.DOTALL,  # raw strings can span multiple lines; '.' must match '\n'
)


def blank_raw_strings(text: str) -> str:
    """Blank Rust and C++ raw strings only (regular strings and comments
    preserved). Used by sites that run a SEPARATE regular-string blanking pass
    afterward (the order matters: raw first, then regular, so the regular pass
    doesn't mis-handle an embedded quote inside a raw string).

    Language-agnostic (raw strings are Rust/C++-specific; in other languages
    this is a no-op pass that the regular-string pass handles correctly).
    C++ first (its longer prefixes like ``u8R`` would otherwise be partially
    consumed by the Rust pattern's ``r`` alternative), then Rust. The two
    patterns are this module's: the fingerprint layer and the consensus
    module read them here."""
    # Raw-only blanking: the unified scanner doesn't separate raw from regular
    # strings, so for the two-pass case we use the dedicated raw-string regexes
    # (Rust r#"..."# and C++ R"DELIM(...)DELIM") directly.
    text = _CPP_RAW_STRING_RE.sub(lambda m: "_" * len(m.group(0)), text)
    return _RAW_STRING_RE.sub(lambda m: "_" * len(m.group(0)), text)


def mask_deferable_comments(
    text: str, lang: str | None = None
) -> tuple[str, list[tuple[int, int, str]]]:
    """Mask ONLY deferable (prose) comments, preserving non-deferable ones verbatim.

    Runs :func:`enumerate_comment_spans` + :func:`classify_spans`, then blanks
    each DEFERRED comment's content with spaces (length-preserving). MACHINE
    (directives), LEGAL (license), GENERATED (codegen), and DOCTEST (executable
    examples) comments survive verbatim — they're code-significant.

    Returns ``(masked_text, deferred_spans)`` where ``deferred_spans`` is the
    list of ``(start, end, original_text)`` for the blanked comments — the
    comment ledger's input for the reconciliation pass.

    The masked text is length-preserving: ``len(masked) == len(text)`` and every
    non-comment byte is unchanged. This is the "comment-free code view" sent to
    the code-resolution model (more useful context, less confusion from stale
    prose). The original text + deferred_spans remain in the sidecar ledger for
    restoration.
    """
    from capybase.adapters.comment_classifier import (
        classify_spans, CommentClass,
    )
    spans = enumerate_comment_spans(text, lang)
    classified = classify_spans(spans, text, lang)
    # Build the masked text: copy original, blank each DEFERRED span.
    masked = list(text)  # mutable char list
    deferred: list[tuple[int, int, str]] = []
    for cc in classified:
        if cc.cls == CommentClass.DEFERRED:
            for j in range(cc.start, cc.end):
                # Don't blank newlines (preserve line structure).
                if masked[j] != "\n":
                    masked[j] = " "
            deferred.append((cc.start, cc.end, cc.text))
    return "".join(masked), deferred


def enumerate_comment_spans(
    text: str, lang: str | None = None
) -> list[tuple[int, int, str]]:
    """Every comment region in ``text`` as ``(start, end, text)``, in
    character offsets.

    Runs the canonical char-scan state machine to detect comment regions (``//``
    line, ``/* */`` block for Family A; ``#`` line for Family B), tracking
    exact spans in character offsets. Comments INSIDE string literals are NOT
    counted (the string absorbs them). Rust nested block comments
    (``/* /* */ */``) are handled.

    This is the foundation for the deferred-comment-reconciliation system:
    classify → mask → reconcile. The spans align exactly with the original text
    (``text[start:end] == comment_text``), so the masked view and the restoration
    are offset-correct.

    Args:
        text: the source text.
        lang: the language (selects comment style). ``None`` defaults to Family B.

    Returns:
        A list of ``(start, end, comment_text)`` tuples in source order.
    """
    spans: list[tuple[int, int, str]] = []
    _walk_string_comment_states(
        text, lang,
        on_comment_span=lambda start, end: spans.append(
            (start, end, text[start:end])),
    )
    return spans


def _walk_string_comment_states(
    text: str,
    lang: str | None = None,
    *,
    on_comment_span=None,
    on_newline=None,
) -> None:
    """THE canonical string/comment char-scan (ONE implementation).

    EXTEND-94c collapsed the two drifted copies of this walk
    (enumerate_comment_spans' full version and multiline_string_line_mask's
    "simplified" one — which lacked Rust nested-block-comment depth, so it
    could mis-scan after a nested ``*/``). Both views are now collectors over
    this walk:

    - ``on_comment_span(start, end_exclusive)`` fires for every completed
      comment (including an unterminated tail at EOF).
    - ``on_newline(newline_char_idx, spanning)`` fires at each ``\n``;
      ``spanning`` is True when the scan is mid-SPANNING-string at the line
      boundary (triple-quote, raw ``r#"..."#``, C++ raw, template literal —
      single-line strings never span).

    The walk carries the FULL canonical state machine: nested Rust block
    comments, raw-string hash counts, C++ raw delimiters, lifetimes vs
    char literals. (F-string interpolation braces are the blanking scan's
    own state — ``_blank_strings_and_comments_scan`` — not this walk's.)
    """
    if lang:  # RR36-09: the nested-block gate below compares canonical
        from capybase.langs import canonical_language
        lang = canonical_language(lang)
    n = len(text)
    # RF-751: the ONE comment-style table — RR38-16 (the walk closed a
    # line comment at EVERY newline, so a `\`-continued `//` comment was
    # two spans in the ledger view while the mask blanked both lines).
    slash, hash_c, line_cont = comment_style_table(lang)
    st = _LexState()
    comment_start: int | None = None  # character offset where the comment began
    # Rust nested block-comment depth (/* /* */ */ is ONE comment). Family A
    # block comments nest in Rust but NOT in C/C++/JS. Track depth for Rust only.
    block_depth = 0

    def _in_spanning() -> bool:
        return (
            st.in_str in ("triple_d", "triple_s", "`")
            or (st.in_str == '"' and (st.hash_count > 0 or st.in_cpp_raw))
        )

    i = 0
    while i < n:
        ch = text[i]
        nxt = text[i + 1] if i + 1 < n else ""

        # --- newline: close a line comment; notify the line-mask view ---
        if ch == "\n":
            if st.in_line_comment:
                # RR38-16: the C/C++ preprocessor splices ``\`` +
                # newline — a ``//`` comment ending in a backslash
                # runs onto the next physical line, the span covers
                # BOTH lines, and the ledger view finally agrees with
                # the blanker's mask (the splice keeps the comment
                # STATE open; the newline itself still notifies the
                # line-mask view — the line PARTITION is untouched).
                prev_src = text[i - 1] if i > 0 else ""
                if not (line_cont and prev_src == "\\"):
                    st.in_line_comment = False
                    if comment_start is not None:
                        if on_comment_span is not None:
                            on_comment_span(comment_start, i)
                        comment_start = None
            if on_newline is not None:
                on_newline(i, _in_spanning())
            i += 1
            continue

        if st.in_line_comment:
            i += 1
            continue

        if st.in_block_comment:
            # Rust nested block comments: /* /* */ */ is one comment. Track depth.
            if slash and lang == "rust" and ch == "/" and nxt == "*":
                block_depth += 1
                i += 2
                continue
            if ch == "*" and nxt == "/":
                if slash and lang == "rust" and block_depth > 0:
                    block_depth -= 1
                    if block_depth > 0:
                        # Still nested — don't close yet.
                        i += 2
                        continue
                st.in_block_comment = False
                end = i + 2
                if comment_start is not None:
                    if on_comment_span is not None:
                        on_comment_span(comment_start, end)
                    comment_start = None
                i += 2
                continue
            i += 1
            continue

        # Inside a string — skip (don't detect comments).
        if st.in_str is not None:
            if ch == "\\":
                # RR23-25: same law as the blanking scan — a C++
                # raw string's backslash is literal (skipping the
                # next char swallowed escaped newlines and the
                # newline handler never fired, desyncing every
                # line-counting consumer of this walk).
                if st.in_str == '"' and (st.hash_count > 0
                                         or st.in_cpp_raw):
                    i += 1
                    continue
                if i + 1 < n and text[i + 1] == "\n":
                    # RR23-25 twin: an escaped NEWLINE is a line
                    # continuation — the walk must still FIRE the
                    # newline handler (advance past the backslash
                    # only), else the line boundary the mask keys
                    # on never happens and every later line's
                    # inside/outside verdict desyncs (probe
                    # pre-fix: "a\<lf>b" masked [False, False,
                    # False] where line 1 starts INSIDE the
                    # string). The blanking scan's RR9-43 already
                    # keeps this newline; the walk now agrees.
                    i += 1
                    continue
                i += 2
                continue
            if st.in_str == "char" and ch == "'":
                st.in_str = None
                i += 1
                continue
            if st.in_str == "'" and ch == "'":
                st.in_str = None
                i += 1
                continue
            if st.in_str == "`" and ch == "`":
                st.in_str = None
                i += 1
                continue
            # Only fires when ch == '"' (the blanking scan's own guard):
            # without it every plain "..." string closed at its FIRST
            # character — "a # b" spanned a phantom comment, a ''' or ` in
            # "..." opened a phantom spanning string, and "http://x" / "a/*b"
            # carved phantom Family-A comments the default-on prompt mask
            # blanked out of the model's view (to EOF for the /* case).
            if st.in_str == '"' and ch == '"':
                if st.in_cpp_raw:
                    delim = st.cpp_raw_delim
                    need = ")" + delim
                    start_check = i - len(need)
                    if start_check >= 0 and text[start_check:i] == need:
                        st.in_str = None
                        st.in_cpp_raw = False
                        st.cpp_raw_delim = ""
                        i += 1
                        continue
                    i += 1
                    continue
                if st.hash_count > 0:
                    hc = st.hash_count
                    tail = text[i + 1 : i + 1 + hc]
                    after = text[i + 1 + hc] if i + 1 + hc < n else ""
                    if len(tail) == hc and tail == "#" * hc and after != "#":
                        st.in_str = None
                        st.hash_count = 0
                        i += 1 + hc
                        continue
                    i += 1
                    continue
                st.in_str = None
                i += 1
                continue
            if st.in_str in ("triple_d", "triple_s"):
                marker = '"""' if st.in_str == "triple_d" else "'''"
                if text[i : i + 3] == marker:
                    st.in_str = None
                    i += 3
                    continue
                i += 1
                continue
            i += 1
            continue

        # --- transitions INTO a comment ---
        if slash and ch == "/" and nxt == "/":
            st.in_line_comment = True
            comment_start = i
            i += 2
            continue
        if slash and ch == "/" and nxt == "*":
            st.in_block_comment = True
            block_depth = 1  # nested block-comment depth (Rust `/* /* */ */`)
            comment_start = i
            i += 2
            continue
        if hash_c and ch == "#":
            st.in_line_comment = True
            comment_start = i
            i += 1
            continue

        # --- transitions INTO a string (so we don't mis-detect // inside) ---
        if ch == '"':
            if text[i : i + 3] == '"""':
                st.in_str = "triple_d"
                i += 3
                continue
            cpp_delim = _match_cpp_raw_prefix(text, i, n)
            if cpp_delim is not None:
                st.in_str = '"'
                st.in_cpp_raw = True
                st.cpp_raw_delim = cpp_delim
                i += 1
                continue
            st.in_str = '"'
            st.hash_count = _match_string_prefix(text, i)
            i += 1
            continue
        if ch == "'":
            if text[i : i + 3] == "'''":
                st.in_str = "triple_s"
                i += 3
                continue
            nxt1 = text[i + 1] if i + 1 < n else ""
            nxt2 = text[i + 2] if i + 2 < n else ""
            prev = text[i - 1] if i > 0 else ""
            if (
                slash
                and (nxt1.isalpha() or nxt1 == "_")
                and nxt2 != "'"
                and not (prev.isalnum() or prev == "_")
            ):
                i += 1
                continue
            if (slash and prev in _HEXDIGITS
                    and nxt1 in _HEXDIGITS and nxt2 != "'"):
                i += 1
                continue
            st.in_str = "char"
            i += 1
            continue
        if ch == "`":
            st.in_str = "`"
            i += 1
            continue

        i += 1

    # If the file ends mid-line-comment (no trailing newline), emit the span.
    if comment_start is not None and (st.in_line_comment or st.in_block_comment):
        if on_comment_span is not None:
            on_comment_span(comment_start, n)


def enumerate_docstring_spans(
    text: str, lang: str | None = None,
) -> list[tuple[int, int, str]]:
    """Python docstring spans — triple-quoted strings in docstring position.

    A docstring is the first statement of a module, class, or function body and
    must be a string literal (``\"\"\"...\"\"\"`` or ``'''...'''``). Docstrings
    are STRING LITERALS, not comments, so :func:`enumerate_comment_spans` doesn't
    see them. This function finds them via Python's :mod:`ast` module (the
    canonical source — handles every legal docstring position, including
    nested-function bodies and class-level docstrings).

    Returns ``(start_byte, end_byte_exclusive, docstring_text)`` for each
    docstring, in source order. The reconciler treats docstrings like comments
    (DEFERRED unless they match MACHINE/LEGAL/DOCTEST patterns) and the CST
    editor rewrites them via the triple-quote prefix in :func:`_format_comment`.

    Non-Python languages yield ``[]`` (graceful degradation). Syntax errors in
    the text also yield ``[]`` — the reconciler never breaks on unparseable input.
    """
    if lang not in ("python", "py"):
        return []
    try:
        import ast
    except ImportError:  # pragma: no cover — ast is stdlib
        return []
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return []

    spans: list[tuple[int, int, str]] = []

    def _visit(node) -> None:
        # Module docstring.
        if isinstance(node, ast.Module):
            ds = ast.get_docstring(node, clean=False)
            if ds is not None and node.body and isinstance(node.body[0], ast.Expr):
                _record(node.body[0])
        # Function/method docstring.
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            ds = ast.get_docstring(node, clean=False)
            if ds is not None and node.body and isinstance(node.body[0], ast.Expr):
                _record(node.body[0])
        # Class docstring.
        elif isinstance(node, ast.ClassDef):
            ds = ast.get_docstring(node, clean=False)
            if ds is not None and node.body and isinstance(node.body[0], ast.Expr):
                _record(node.body[0])
        for child in ast.iter_child_nodes(node):
            _visit(child)

    def _record(expr_node: ast.Expr) -> None:
        """Record the byte span of a docstring-bearing Expr statement."""
        val = expr_node.value
        # ast.Constant is the modern node for all string literals (ast.Str was
        # removed in Python 3.14; ast.Constant.value holds the string).
        if not isinstance(val, ast.Constant):
            return
        v = val.value
        if not isinstance(v, str):
            return
        # ast line/col are 0-based at the START of the statement (which is the
        # start of the string literal in docstring position). end_lineno is the
        # last line; end_col_offset is the col on the last line.
        try:
            start_byte = _line_col_to_byte(text, val.lineno - 1, val.col_offset)
            end_lineno = val.end_lineno or val.lineno
            end_col = val.end_col_offset if val.end_col_offset is not None else val.col_offset + len(v) + 2
            end_byte = _line_col_to_byte(text, end_lineno - 1, end_col)
        except (AttributeError, IndexError):
            return
        # Clip to valid range (defensive — ast offsets can be tricky).
        start_byte = max(0, min(start_byte, len(text)))
        end_byte = max(start_byte, min(end_byte, len(text)))
        content = text[start_byte:end_byte]
        if content:
            spans.append((start_byte, end_byte, content))

    _visit(tree)
    return spans


def _line_col_to_byte(text: str, lineno: int, col: int) -> int:
    """Convert 0-based (lineno, col) AST coordinates to a CHARACTER index
    in ``text``.

    ast's col_offset/end_col_offset (3.8+) are UTF-8 BYTE columns on their
    line; ``text`` is a str, so the byte column must be converted to the
    equivalent character column (RR19-27: adding the byte column to the
    line's character start overshot by the multibyte prefix — a docstring
    with non-ASCII content swallowed the executable lines after it).
    Lines are split on "\\n" only: ast counts lines by newline, not by
    the extra separators str.splitlines honors (\\f is legal whitespace).
    """
    lines = text.split("\n")
    if lineno >= len(lines):
        return len(text)
    char_pos = sum(len(lines[i]) + 1 for i in range(lineno))
    from capybase.carrier import carrier_key
    line_bytes = carrier_key(lines[lineno])
    col_clipped = max(0, min(col, len(line_bytes)))
    char_offset = len(line_bytes[:col_clipped].decode(
        "utf-8", errors="ignore"))
    return min(char_pos + char_offset, len(text))


def multiline_string_line_mask(text: str, lang: str | None = None) -> list[bool]:
    """For each line of ``text``, True if the line is INSIDE a multi-line string.

    A multi-line string is one that opens on a prior line and hasn't closed by
    the start of this line (Python triple-quote, Rust raw ``r#"..."#``, C++ raw
    ``R"DELIM(...)DELIM"``, JS template literal). A line whose OWN opener is
    closed on the same line is NOT "inside" (the string didn't span).

    Used by the consensus normalizer (and any other site that needs to preserve
    multi-line string interior verbatim — docstrings, raw SQL, etc.) to decide
    which lines to skip comment-stripping / blank-collapse on. This replaces the
    bespoke ``_multi_string_open_count`` / ``_multi_string_closes`` heuristics,
    which (a) didn't handle C++ raw strings and (b) matched closers by a
    hash-count-blind ``"#+`` regex (closing a 2-hash string on a 3-hash line).

    Computed as a collector over the ONE canonical walk
    (:func:`_walk_string_comment_states`) — previously this was a second,
    "simplified" copy of the state machine that had drifted from the comment-
    span walk (no Rust nested-block-comment depth), so a line after a
    nested ``*/`` could be mis-masked.
    """
    lines = text.split("\n")
    mask = [False] * len(lines)
    seen_newlines = 0

    def _on_newline(_idx: int, spanning: bool) -> None:
        nonlocal seen_newlines
        seen_newlines += 1
        if spanning and seen_newlines < len(lines):
            mask[seen_newlines] = True

    _walk_string_comment_states(text, lang, on_newline=_on_newline)
    return mask


__all__ = [
    "blank_strings_and_comments",
    "blank_strings",
    "blank_comments",
    "blank_raw_strings",
    "enumerate_comment_spans",
    "enumerate_docstring_spans",
    "mask_deferable_comments",
    "multiline_string_line_mask",
]
