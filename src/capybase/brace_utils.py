"""Shared brace-matching utilities for deterministic merge primitives.

These text-surgical helpers find the matching closing delimiter for an opening
``{``, ``(``, or ``[`` by tracking bracket depth. They are string-level scans
(no AST), used by the keyed-item and named-field primitives to locate insertion
points (before a container's closing brace).

The scans are comment/string-aware: brackets inside comments and string
literals are not counted, so a ``// comment with a }`` or a ``"hello {"`` does
not confuse the depth tracker.
"""

from __future__ import annotations


def _mask_strings_and_comments(text: str, language: str | None = None) -> str:
    """Replace string/char-literal and comment content with spaces (preserve length).

    This lets a brace-depth scan ignore brackets that appear inside strings or
    comments. Language-aware: Rust uses ``//`` and ``/* */``; Python uses ``#``
    and triple-quotes. Falls back to C-family comment syntax.

    Thin delegate to the canonical ``adapters.string_lexer.blank_strings_and_comments``.
    The prior hand-rolled char scanner was abandoned upstream (it leaked raw-
    string content, corrupting the brace count when a raw string contained
    ``{``/``}``); ``string_lexer`` handles every string form correctly.
    ``string_char=" "`` preserves this function's historical space-replacement
    output so callers' behavior is byte-identical.

    Note: ``string_lexer.MIXED_LINE_COMMENTS`` selects the masker's
    both-comment-styles reading (``//``/``/* */`` AND ``#``) — the right
    choice for a language-agnostic scanner that must survive python ``#``
    comments and rust/c ``//`` comments in one pass.
    """
    from capybase.adapters.string_lexer import blank_strings_and_comments
    return blank_strings_and_comments(text, language, string_char=" ")


def masked_lines(text: str, language: str | None = None) -> list[str]:
    """RF-685: the canonical masked line list every brace/paren/terminator
    scan counts on — the canonical mask (length-preserving, raw-string- and
    f-string-aware) split on ``"\\n"``, so masked indices align with
    ``text.split("\\n")`` indices one-for-one.

    The RR22-14/RR17-40 law in one place: syntax scanners that count braces
    (or test terminators like ``;``) on RAW lines drift back toward the
    string/comment-brace corruption this family keeps re-fixing — six such
    walkers were found in the RR28 review alone. Count on the masked lines;
    read content (headers, keywords) from the raw lines at the same index.
    """
    return _mask_strings_and_comments(text, language).split("\n")


def sub_word_boundary_literal(
    text: str, old: str, new: str, *, language: str | None = None,
) -> str:
    """RF-686: word-boundary rewrite with a LITERAL replacement, optionally
    syntax-aware. The three stamped laws in one helper so the next sibling
    copies the fixed shape instead of regressing all three (the RR28-06
    finding was exactly such a regression):

    - RR16-19: word boundaries — ``Anderson`` never matches ``and``.
    - RR22-04: the replacement is substituted through a lambda, LITERALLY —
      a template ``new`` parses backslashes (``\\1`` raises ``re.error`` on
      the groupless pattern; ``\\t`` silently corrupts).
    - RR14-15 (when ``language`` is given): string-literal and comment
      interiors are never rewritten — the whole text is masked once
      (length-preserving, so match indices splice into the raw text) and
      only matches that survive on the MASKED text are replaced.
    """
    import re as _re
    rx = _re.compile(rf"\b{_re.escape(old)}\b")
    if language is None:
        return rx.sub(lambda _m: new, text)
    masked = _mask_strings_and_comments(text, language)
    out: list[str] = []
    pos = 0
    for m in rx.finditer(masked):
        out.append(text[pos:m.start()])
        out.append(new)
        pos = m.end()
    out.append(text[pos:])
    return "".join(out)


def _undetected_family(text: str) -> "str | None":
    """RR38-36: the comment family for a text whose language is NOT
    known, read from the text itself. A line that BEGINS with ``//`` or
    ``/*`` (outside strings — checked on the string-masked view, so a
    docstring line cannot vote) marks the C family: ``"cpp"`` masks
    ``//`` and ``/* */`` and leaves ``#`` as code (a Rust attribute, a
    C directive). Anything else stays the lexer's ``#`` family (None):
    Python never begins a line with ``//``, and masking ``//`` there
    would blank floor division (``items[len(items) // 2]`` read
    unbalanced — the both-styles mask's false block)."""
    import re as _re
    probe = _mask_strings_and_comments(text, None)
    if _re.search(r"(?m)^[ \t]*(?://|/\*)", probe) \
            or "/*" in probe or "//! " in probe or "//!" in probe:
        # the re-review's residual: a rust file whose only comments are
        # /* */ blocks or //! docs casts no line-initial vote — any
        # /* (python cannot contain it outside strings, which the probe
        # blanks) or rust inner doc marks the C family
        return "cpp"
    return None


def brackets_balanced_masked(s: str, language: str | None = None) -> bool:
    """Whole-file bracket balance with strings/comments MASKED.

    RR16-02: the naive :func:`brackets_balanced` is a FRAGMENT pre-filter
    (its own docstring says so), but whole-file gates used it — any file
    whose strings or comments carry unbalanced brackets (``println!("{")``,
    ``r"\\{"``, ``// todo: closure {``) failed the gate and BLOCKED purely
    mechanical Tier-A edits. NOTE: language=None is the lexer's Family B
    default (``#`` comments) — pass the real language when the path is
    known; language-less sites should prefer :func:`edit_preserves_balance`.
    """
    if language is None:
        # RR38-36: an UNDETECTED language must not inherit Family B's
        # mask alone — a rust/c file's `// }` comment then counted as
        # code and a comment brace REPAIRED the stack, passing a
        # genuinely unbalancing edit on this acceptance-adjacent gate
        # (fail-open). The family is read from the text: masking BOTH
        # families (the first form) blanked Python's floor division
        # and every `(a // b)` falsely blocked a valid edit.
        language = _undetected_family(s)
    return brackets_balanced(_mask_strings_and_comments(s, language))


def edit_preserves_balance(
    removed, added, edited_text: str,
    language: str | None = None,
) -> bool:
    """RR16-02's language-free law for whole-file edit gates, as
    corrected by the round-16 review: an edit whose per-pair bracket
    delta is neutral AND whose removed/added text is a set of chunks
    each PROPERLY NESTED standalone passes by construction —
    inserting or removing balanced chunks at any position of a
    balanced text preserves balance (the stack argument), whatever
    strings and comments do elsewhere in the file.

    ``removed``/``added`` are a string (ONE chunk) or an iterable of
    chunks — one per CONTIGUOUS window the edit touches. The first
    cut passed every count-neutral edit unconditionally, which is
    UNSOUND for nesting: count-neutrality holds for a scattered
    removal whose windows interleave badly (delete an ``if a {``
    line here and a ``}``-carrying line there — each chunk
    unbalanced, the concatenation balanced, the file left as ``} {``)
    and for cross-pair interleave (a net-zero ``} ] [ {`` window);
    the naive gate this law replaced was a STACK and caught both.

    A neutral edit with an unbalanced chunk (string/comment braces
    inside the moved text), and every bracket-SHIFTING edit, fall to
    the masked whole-file check (or the site's refusal)."""
    # RR27-02: a None side reads as no chunks — list(None) crashed
    # the gate (all in-tree callers pass strings/lists; the door is
    # duck-typed and best-effort by design)
    if removed is None:
        removed = ()
    if added is None:
        added = ()
    rem_chunks = [removed] if isinstance(removed, str) else list(removed)
    add_chunks = [added] if isinstance(added, str) else list(added)
    if language is None:
        # the chunks and the whole-file fallback mask with ONE family
        # (RR38-36), read from the edited file
        language = _undetected_family(edited_text)
    # RR22-35: neutrality and per-chunk balance read MASKED chunks —
    # braces inside string literals (fmt("open {")) forced the fast
    # path off and the language=None fallback masked Family B only,
    # so a rust // comment's stray brace rejected a valid edit.
    rem_masked = [_mask_strings_and_comments(ch, language)
                  for ch in rem_chunks]
    add_masked = [_mask_strings_and_comments(ch, language)
                  for ch in add_chunks]
    rem_all = "".join(rem_masked)
    add_all = "".join(add_masked)
    neutral = all(
        rem_all.count(o) - rem_all.count(c)
        == add_all.count(o) - add_all.count(c)
        for o, c in ("()", "[]", "{}"))
    if (neutral
            and all(brackets_balanced(ch) for ch in rem_masked)
            and all(brackets_balanced(ch) for ch in add_masked)):
        return True
    return brackets_balanced_masked(edited_text, language)


def brackets_balanced(s: str) -> bool:
    """True when ``()``, ``[]``, ``{}`` are properly nested and balanced.

    A NAIVE scan — it does not skip comments or string literals (a ``}``
    inside a string counts). The union/insertion primitives use it as a cheap
    pre-filter on small fragments; the authoritative syntax gates (compilers,
    verification's string-aware ``_braces_balanced``) are masked first. This
    is the single implementation of that pre-filter (EXTEND-94 lifted five
    verbatim copies: manifest_union, import_union, block_insertion,
    deletion_union, file_linker).
    """
    pairs = {")": "(", "]": "[", "}": "{"}
    opens = set("([{")
    stack: list[str] = []
    for ch in s:
        if ch in opens:
            stack.append(ch)
        elif ch in pairs:
            if not stack or stack[-1] != pairs[ch]:
                return False
            stack.pop()
    return not stack


def find_closing_brace(
    text: str, open_idx: int, *, language: str | None = None,
) -> int | None:
    """Find the index of the ``}`` matching the ``{`` at ``open_idx``.

    Returns the character index of the matching closing brace, or None when:
    - ``text[open_idx]`` is not ``{``
    - the braces are unbalanced (no matching close found)

    Tracks brace depth, skipping brackets inside strings and comments (via
    :func:`_mask_strings_and_comments`). Only ``{``/``}`` are tracked (not
    parens/brackets) — the caller is responsible for passing the index of a
    genuine ``{``.
    """
    if open_idx < 0 or open_idx >= len(text) or text[open_idx] != "{":
        return None
    masked = _mask_strings_and_comments(text, language)
    # RR27-02: the opener must be a CODE brace. Validating against the
    # RAW text let a comment/string '{' (masked to a space) start the
    # walk at depth 0 — the scan then matched the closing brace of an
    # UNRELATED downstream function and handed the caller a corrupt
    # insertion boundary (probe: a '// { comment' header returned the
    # closer of the next fn). find_container_close_line already
    # guarantees this for its own opener (RR15-15-19); this door now
    # enforces it for direct callers too.
    if masked[open_idx] != "{":
        return None
    depth = 0
    for i in range(open_idx, len(masked)):
        ch = masked[i]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return i
    return None


def find_container_close_line(
    lines: list[str], header_line_idx: int, *, language: str | None = None,
) -> int | None:
    """Find the LINE index of the closing ``}`` for a brace block opened on or
    after ``header_line_idx``.

    Scans from ``header_line_idx`` for the first ``{``, then tracks brace depth
    across subsequent lines to find the matching ``}``. Returns the line index,
    or None when the block is unbalanced.
    """
    # RR27-02: a header index outside the line list is a caller
    # error — the old code IndexError'd past the end and silently
    # searched from line 0 on negatives (range(negative) is empty).
    # None is this function's not-found answer (both in-tree callers
    # derive the index from bounded searches; this is the public door).
    if not isinstance(header_line_idx, int) \
            or header_line_idx < 0 or header_line_idx >= len(lines):
        return None
    full_text = "\n".join(lines)
    # Find the first { at or after the header line's start.
    char_offset = sum(len(lines[j]) + 1 for j in range(header_line_idx))
    # RR15-15-19: search the MASKED text — the opener must be a CODE
    # brace, never one inside a comment/string (the raw find's masked
    # opener was inert in the depth loop — masked strays contribute
    # nothing — so behavior is byte-equivalent; this pins the intent).
    open_idx = _mask_strings_and_comments(
        full_text, language).find("{", char_offset)
    if open_idx == -1:
        return None
    close_idx = find_closing_brace(full_text, open_idx, language=language)
    if close_idx is None:
        return None
    # Convert char index back to line index.
    line_idx = full_text[:close_idx].count("\n")
    return line_idx


__all__ = [
    "brackets_balanced",
    "brackets_balanced_masked",
    "find_closing_brace",
    "find_container_close_line",
]
