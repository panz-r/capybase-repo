"""Micro-CEGIS deterministic ops (RF-811): brace-block extraction, span/unused-function deletion, symbol declarations, signature injection.

Moved VERBATIM from orchestrator.py (byte-identical
bodies; the 2,000,000-byte tracked-file cap forced the split).
Extraction only — no behavior, contract, or journaling change.
The names stay re-importable from capybase.orchestrator (the
compatibility surface for the test suite's imports and the
monkeypatch seams that resolve through orchestrator's globals).
"""

from __future__ import annotations

import re

from capybase.union_text import file_eol

# Sprint-20 S20.6 — micro-CEGIS at the compiler-authority gate.
# RF-06 (review pass): both quote eras — gcc/clang under a standard
# UTF-8 locale emit U+2018/U+2019, and the old ASCII-only optional
# class could not step over the opening quote, so the identifier
# never matched and micro-CEGIS went blind on exactly those hosts.
_MICRO_REDEF_RE = re.compile(
    r"redefinition of ['\"\u2018]?([A-Za-z_]\w*)")
# Sprint-22 pre-eval: dead-code class — a -Werror=unused-function error
# whose function block has no call sites in the merged file is
# deterministically deletable (jsonc-0016: json_parse_double).
_MICRO_UNUSED_RE = re.compile(
    r"['\"\u2018]?([A-Za-z_]\w*)['\"\u2019]? defined but not used")
_MICRO_MISSING_RE = re.compile(
    r"['\"\u2018]([A-Za-z_]\w*)['\"\u2019] "
    r"(?:does not name a type|was not declared|is not a member of)")

def _micro_extract_brace_block(
    lines: list[str], anchor_line: int, lookahead: int = 6,
) -> tuple[int, int] | None:
    """(start_idx, end_idx) 0-based inclusive span of the brace-delimited
    block whose definition sits at/near ``anchor_line`` (1-based).

    Walks forward to the first code '{' (on the masked lines — the error
    line usually sits at the signature or just inside the body), matches
    braces to the closer, and extends the start backward over the
    declaration header (continuation lines that don't close a statement
    and aren't preprocessor/comment).
    """
    n = len(lines)
    # RR40-37: the opener AND the depth walk read the MASKED lines — a
    # `// {` comment or a brace in a string literal is not code. The
    # opener alone on the raw lines was enough to break it: a comment's
    # brace as the first raw `{` in the window bound the opener to the
    # comment line, the masked depth was zero on the first iteration,
    # the block closed at once, and the header walk extended the span
    # over the signature lines (the delete then removed the header
    # while the body stayed).
    from capybase.verification import _mask_strings_and_comments
    _masked = _mask_strings_and_comments("\n".join(lines), "c").split("\n")
    open_idx = None
    for j in range(max(0, anchor_line - 1), min(n, anchor_line - 1 + lookahead)):
        if "{" in _masked[j]:
            open_idx = j
            break
    if open_idx is None:
        return None
    depth = 0
    close_idx = None
    for j in range(open_idx, n):
        depth += _masked[j].count("{") - _masked[j].count("}")
        if depth <= 0:
            close_idx = j
            break
    if close_idx is None:
        return None
    start = open_idx
    for _ in range(6):
        k = start - 1
        if k < 0:
            break
        prev = lines[k].rstrip()
        if (not prev or prev.endswith((";", "}", "{"))
                or prev.startswith(("#", "//", "/*", "*"))):
            break
        start = k
    return (start, close_idx)

def _micro_delete_span(buffer: str, span: tuple[int, int]) -> str:
    """Remove the 0-based inclusive line span, collapsing a doubled blank."""
    lines = buffer.splitlines(keepends=True)
    end = span[1] + 1
    # swallow one following blank line when the preceding line is also blank
    if (span[0] > 0 and end < len(lines)
            and not lines[end].strip() and not lines[span[0] - 1].strip()):
        end += 1
    return "".join(lines[:span[0]] + lines[end:])

def _micro_delete_unused_function(
    buffer: str, name: str, error_line: int,
) -> str | None:
    """Sprint-22 pre-eval: deterministic dead-code removal.

    A -Werror=unused-function error on symbol ``name``: locate the
    function's brace block at the error line, verify the symbol has NO
    call sites elsewhere in the file (only the definition), delete the
    block. Conservative: any additional reference (call, address-of,
    mention in a string literal) declines — the function may be used
    by code outside the conflict region."""
    lines = buffer.splitlines()
    # find the block at the error line
    span = None
    for i in range(len(lines)):
        if name in lines[i] and i >= error_line - 3 and i <= error_line + 3:
            span = _micro_extract_brace_block(lines, i + 1)
            if span is not None:
                break
    if span is None:
        return None
    block = "\n".join(lines[span[0]:span[1] + 1])
    # verify no OTHER mention of the symbol outside the block
    # (skip the block's own lines; a call site elsewhere declines)
    for i, ln in enumerate(lines):
        if span[0] <= i <= span[1]:
            continue
        # strip comments crudely (a mention in a comment is not a use,
        # but conservatively count it anyway to avoid false deletions)
        if name in ln:
            return None
    # also check the block looks like a function definition (has '{' and
    # the name appears in the first few lines of the block)
    if "{" not in block or name not in "\n".join(
            lines[span[0]:min(span[0] + 3, span[1] + 1)]):
        return None
    return _micro_delete_span(buffer, span)

def _micro_delete_base_verbatim_duplicate(
    buffer: str,
    name: str,
    error_line: int,
    base_text: str,
    current_text: str,
    replayed_text: str,
) -> tuple[str, str] | None:
    """Deterministic duplicate repair for one ``redefinition of <name>``.

    Deletes the duplicate copy whose exact text is base-verbatim AND was
    deleted by a parent side (its text absent from current or replayed) —
    the splice wrongly resurrected content a parent removed. Any
    ambiguity (block unresolvable, no second copy, neither copy
    base-verbatim-deleted) declines: no LLM, no guess. Returns
    ``(new_buffer, provenance)`` or None.
    """
    lines = buffer.splitlines()
    span = _micro_extract_brace_block(lines, error_line)
    if span is None:
        return None
    # A candidate block is rebuilt from its lines to be compared with the
    # base and the sides as the file holds them: joined on the file's own
    # line ending. Joined on a bare newline, a multi-line block of a CRLF
    # file matched no CRLF base, both copies failed the base-verbatim
    # test, and the repair declined on a file whose LF twin it mended.
    eol = file_eol(buffer)
    block = eol.join(lines[span[0]:span[1] + 1])
    if name not in block:
        return None
    # Locate the OTHER copy: another definition-site line for ``name``
    # (contains the identifier + an argument list, isn't comment/directive)
    # whose brace block is disjoint from the error's block.
    other_span = None
    for j in range(len(lines)):
        if span[0] <= j <= span[1]:
            continue
        ln = lines[j]
        if (name in ln and "(" in ln
                and not ln.lstrip().startswith(("//", "*", "/*", "#"))):
            other = _micro_extract_brace_block(lines, j + 1)
            if (other is not None and other != span
                    and not (other[0] <= span[0] <= other[1])
                    and name in "\n".join(lines[other[0]:other[1] + 1])):
                other_span = other
                break
    if other_span is None:
        return None
    other_block = eol.join(lines[other_span[0]:other_span[1] + 1])

    def _prov(text: str) -> str | None:
        if text and text in base_text:
            if text not in replayed_text:
                return "replayed_deleted_base_copy"
            if text not in current_text:
                return "current_deleted_base_copy"
        return None

    for cand_text, cand_span in ((block, span), (other_block, other_span)):
        prov = _prov(cand_text)
        if prov is not None:
            return _micro_delete_span(
                buffer, cand_span), f"{prov}:{name}"
    return None

def _micro_symbol_decls(symbol: str, *texts: str, limit: int = 6) -> list[str]:
    """Declaration-ish lines mentioning ``symbol`` from the given texts.

    Feeds the micro-patch prompt: the model sees how the sides declared
    (or removed) the missing symbol before deciding the minimal patch.
    """
    decls: list[str] = []
    for text in texts:
        for ln in (text or "").splitlines():
            s = ln.strip()
            if (symbol in s and (s.endswith(";") or "(" in s)
                    and not s.startswith(("//", "*", "/*"))):
                if s not in decls:
                    decls.append(s)
                if len(decls) >= limit:
                    return decls
    return decls

def _try_signature_injection(
    buffer: str, hard_failures: list, side_texts: list[str],
    declined: "set[tuple[str, str]] | None" = None,
    target_path: str = "",
) -> "tuple[str | None, list[tuple[str, str]]]":
    """S28-54: build the signature-injected buffer, or None when nothing
    injectable.

    Pure candidate generation — the caller re-validates through the whole
    file gate. Guards live in capybase.signature_repair (present-in-
    resolution -> no injection; absent-from-both-sides -> decline); here
    we additionally skip identifiers with no findable side declaration
    and ``(identifier, declaration)`` pairs already GATE-DECLINED in this
    case (S28-74: a declined pair re-fires identically on every loop
    iteration and each retry burns a full build probe). Returns
    ``(buffer_or_None, applied_pairs)`` — the caller memoizes
    ``applied_pairs`` when the gate declines.
    """
    from capybase.signature_repair import (
        extract_signature_gaps,
        find_declaration_lines,
        inject_declaration,
    )
    # RR40-37: a raw string failure (or a None message) crashed the
    # pass with AttributeError — the RR40-24 coercion.
    gaps = extract_signature_gaps(
        [str(getattr(f, "message", f) or "") for f in hard_failures],
        target_path)
    out = buffer
    injected = 0
    applied: list[tuple[str, str]] = []
    for ident, line_no in gaps[:3]:
        # S28-82: try every declaration variant, self-contained-first — the
        # first-found variant is often context-dependent (a call the usage
        # site can't serve) while a later one compiles (0126/0128's
        # `SinkStore cache;` behind `auto &cache = OpenSink();`).
        decls = find_declaration_lines(side_texts, ident)
        placed = None
        for decl in decls:
            if declined and (ident, decl) in declined:
                continue
            new = inject_declaration(out, ident, line_no, decl)
            if new is None:
                continue
            placed = new
            applied.append((ident, decl))
            break
        if placed is None:
            continue
        out = placed
        injected += 1
    return (out if injected else None), applied
