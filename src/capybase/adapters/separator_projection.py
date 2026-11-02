"""Sesame-style structural separator projection.

On brace/semicolon languages (Rust, C, C++, Java, JavaScript, Go, etc.) git's
line-diff anchors poorly when the *only* difference between two versions is a
trailing ``{``, ``}``, ``(``, ``)``, or ``;`` — producing spurious conflicts or
over-wide conflict regions. Sesame (arXiv:2407.18888) shows that projecting
these separators onto their own lines *before* an unstructured merge lets the
line-diff anchor on real statement/structure boundaries, yielding ~41% fewer
conflicts and ~88% fewer false positives vs raw diff3 — with **no AST**.

This is "projected syntax": structural hints encoded into the text so a simple
line merge operates over them. Capybase layers it onto the diff3 refinement
path (advisory only — it rewrites the recorded side texts for a sharper prompt;
splicing still uses worktree coordinates).

Python is exempt: it is indentation/colon-based, so the brace/semicolon set is
meaningless. The projection is a no-op for unsupported languages.
"""

from __future__ import annotations

# Language families the projection applies to. The's separator set is
# for brace/semicolon languages; Python (indentation/colon) is deliberately
# excluded — projecting ``:`` would shred Python structure. ``rust``/``c``/
# ``cpp``/``java``/``javascript``/``typescript``/``go``/``csharp``/``php`` all
# use braces for blocks and semicolons to terminate statements.
_SEPARATOR_LANGUAGES = frozenset(
    {
        "rust",
        "c",
        "cpp",
        "c++",
        "java",
        "javascript",
        "js",
        "typescript",
        "ts",
        "go",
        "golang",
        "csharp",
        "c#",
        "php",
        "kotlin",
        "swift",
        "scala",
    }
)

# The separators Sesame projects: the block/paren delimiters and the statement
# terminator. Each is placed on its own line so a line-merger treats them as
# independent structural units rather than incidental trailing characters.
_SEPARATORS = frozenset({"{", "}", "(", ")", ";"})


def supports(language: str | None) -> bool:
    """True if ``language`` is a brace/semicolon language the projection helps."""
    return bool(language) and language.lower() in _SEPARATOR_LANGUAGES


def project_separators(text: str, language: str | None) -> str:
    """Split each separator char onto its own line.

    Transforms ``fn f() { x; }`` into ``fn f ( ) { x ; }`` (each separator on its
    own line). This makes a line-merger anchor on statement/block boundaries: a
    change to the *body* no longer entangles the enclosing braces, and a single
    trailing ``;`` difference becomes a clean one-line region instead of a
    whole-statement conflict. Whitespace within lines is preserved verbatim
    (only the separator chars are split out); the round-trip is approximate by
    design because capybase uses the projection for *alignment*, not output.

    A no-op (returns ``text`` unchanged) for unsupported languages or when the
    text contains no separators.
    """
    if not supports(language) or not text:
        return text
    if not any(c in text for c in _SEPARATORS):
        return text
    out_lines: list[str] = []
    # RR10-47: the split decisions read a LENGTH-PRESERVING mask of
    # strings and comments (the canonical lexer — every quote form and
    # comment style), the fragments come from the ORIGINAL line: a
    # separator inside a string literal or comment never splits
    # (printf("ok; (3); {done}") was shredded into a dozen lines of
    # broken-string prompt). The mask preserves newlines, so the line
    # indices align 1:1.
    from capybase.adapters.string_lexer import blank_strings_and_comments
    masked_lines = blank_strings_and_comments(text, language).split("\n")
    for idx, line in enumerate(text.split("\n")):
        # RR22-24: a CRLF source leaves "\r" on each line's tail —
        # split WITHOUT it (the projection is alignment-only by this
        # docstring's own law; the CR must not become a phantom
        # standalone line after every separator, where diff3 reads it
        # as content). Line and mask rstrip TOGETHER so positions
        # stay aligned.
        clean_line = line.rstrip("\r")
        mline = (masked_lines[idx].rstrip("\r")
                 if idx < len(masked_lines) else clean_line)
        # RR24-38: a GENUINE blank line is a content line —
        # _split_line's unconditional empty-filter (RR19-07: no
        # phantom lines around bare separators) ate it, so a file
        # with an interior blank projected IDENTICALLY to the same
        # file without it — the alignment difference diff3 was
        # about to see, erased before it could. The caller
        # re-emits the blank; adjacent-separator intermediates
        # stay filtered (that law is untouched).
        if not clean_line:
            out_lines.append("")
        else:
            out_lines.extend(_split_line(clean_line, mline))
    # RR19-07: a POSIX trailing newline survives every OTHER path of
    # this function (the no-op returns, the no-separator return) but
    # was STRIPPED here — the empty final split fragment filtered to
    # [] left the join one newline short, and the same file flipped
    # its trailing-newline shape depending on whether it happened to
    # carry separators (an alignment-coordinate hazard for diff3).
    res = "\n".join(out_lines)
    if text.endswith("\n") and not res.endswith("\n"):
        res += "\n"
    return res


def _split_line(line: str, masked: str | None = None) -> list[str]:
    """Split a single line on separator chars, keeping each separator on its line.

    ``"fn f() { x; }"`` → ``["fn f", "(", ")", "{", " x", ";", " }"]``. Non-
    separator fragments keep their original text (including leading/trailing
    spaces); empty fragments between adjacent separators become bare separator
    lines (e.g. ``"()"`` → ``["(", ")"]``), which is exactly what the merger
    needs to treat each delimiter as independent.

    ``masked`` (RR10-47): the length-preserving string/comment mask of
    the same line — a separator is a SPLIT POINT only where the mask
    still shows it (inside a string literal or comment the mask blanks
    it, and the fragment rides verbatim). Positions align 1:1.
    """
    parts: list[str] = []
    buf = ""
    for pos, ch in enumerate(line):
        if ch in _SEPARATORS and (
                masked is None or (
                    pos < len(masked) and masked[pos] == ch)):
            parts.append(buf)
            parts.append(ch)
            buf = ""
        else:
            buf += ch
    parts.append(buf)
    # RR19-07 comment hygiene: empties are dropped UNCONDITIONALLY —
    # each separator becomes its own bare line and empty fragments
    # (edge or between adjacent separators) never emit extra lines
    # (the docstring's own example pins "()" -> ["(", ")"]; the old
    # comment claimed the intermediates were kept — stale prose from
    # an earlier design, contradicted by both the example and code).
    return [p for p in parts if p != ""]
