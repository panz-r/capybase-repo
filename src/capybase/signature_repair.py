"""Sibling-signature injection (S28-54) — the weave-band repair lever.

The duckdb weave band (8 REPAIR_FAILURE/ESCALATE members) fails 1-2
compile errors from passing; 5/8 of the error identifiers have
declaration-shaped lines findable in a conflict side (naive-regex
census, S28-54). This module is the licensed deterministic pre-arm:

1. Extract ``'X' was not declared in this scope`` (and ``has no member
   named 'X'``) identifiers + their reported usage lines from the gcc
   build failures.
2. Find a declaration-shaped line for X in the conflict sides.
3. Insert it immediately before the reported usage line, re-indented to
   match, so the name is in scope at the usage.

GUARDS (the license's both-direction contracts):
- identifier already declared in the buffer -> NO injection (decline);
- identifier declaration absent from both sides -> decline.

The injection is a candidate generator, never a decider: the orchestrator
hook re-validates the injected buffer through the same whole-file gate,
and on failure restores the pre-injection state and continues the normal
repair ladder.
"""

from __future__ import annotations

import re

# gcc diagnostic shapes (the S28-54 census vectors, verbatim):
#   'parser_cache' was not declared in this scope; did you mean 'ParserCache'?
#   'class duckdb::TokenizerBehavior' has no member named 'keyword_helper'
# The harvest diagnostics carry UNICODE quotation marks (U+2018/U+2019);
# ASCII apostrophes accepted for raw-compiler variants.
_NOT_DECLARED_RE = re.compile("[‘']([^'’]+)['’] was not declared in this scope")
_NO_MEMBER_RE = re.compile("has no member named [‘']([^'’]+)['’]")
# Location prefix of a gcc diagnostic: <path>:<line>:<col>: — the path is
# repo-relative (sometimes ../../-prefixed). RR16-05: the PATH is captured
# too (only the line was), so multi-file builds can attribute each gap to
# its own file — the old pathless extraction let an include/ header
# diagnostic inject its declaration into the src/ file under repair.
_LOCATION_RE = re.compile(r"(?:^|\n)\s*([^:\n]+):(\d+):\d+:")

# A declaration-shaped line: optional whitespace, a TYPE-ish prefix
# (identifiers, ::, templates, &, *, commas, spaces — no '=' '(' '.' '!'),
# then the identifier as a whole word, then '=', '(' or ';' — and the line
# ends a statement (';'). This accepts the census's real declarations
#   auto &sink_store = Station::Open(context).GetSinkStore();
#   ParserCache cache;
#   SampleCodec codec(behavior, sheet.GetKeywordHelper());
# and rejects the real usages
#   parser_cache.GetCodec().ScanInput(behavior);
#   compiled_grammar = cache.GetMatcher();
#   state = tokenizer.keyword_helper.IsKeyword(last_word) ? ... ;
_DECL_TYPO = r"[A-Za-z_][\w:<>,&*\s]*"

#: RR-N-55: control-flow/keyword statements are USAGES, never
#: declarations — the old typo class matched 'return ' as a "type"
#: prefix, so 'return foo;' classified as a declaration of foo
#: (self-contained, front of the candidates — a bogus early-return
#: injection) and a bare 'return foo;' inside the present-in-scope
#: window falsely declined the genuine declaration. None of these
#: keywords begins a real type, so no true declaration is excluded.
_RESERVED_STATEMENT_KEYWORDS = frozenset({
    # RR29-85: co_await joins its coroutine siblings (co_return/
    # co_yield were present; co_await is the one of the three that
    # commonly appears as 'keyword identifier;' — it classified as a
    # DECLARATION of the awaited name, permanently declining genuine
    # injections or memoizing a failed probe on C++20 shapes).
    "return", "throw", "delete", "co_return", "co_yield", "co_await",
    "goto", "case", "new", "sizeof",
    # RR13-12: the control-flow heads the typo class could impersonate
    # as a "type" — 'else foo = 1;' (and if/for/while/switch/typedef/
    # break/continue/default shapes) classified as declarations.
    "else", "if", "for", "while", "switch", "break", "continue",
    "typedef", "default",
})


def _decl_pattern(identifier: str) -> re.Pattern:
    kw_neg = "".join(
        f"(?!{kw}\\b)" for kw in _RESERVED_STATEMENT_KEYWORDS)
    return re.compile(
        r"^\s*" + kw_neg + _DECL_TYPO + r"\b" + re.escape(identifier)
        + r"\b\s*(?:=|\(|;)"
    )


def extract_signature_gaps(
    messages: list[str], target_path: str = "",
) -> list[tuple[str, int | None]]:
    """Extract (identifier, reported_line) pairs from gcc failure messages.

    Order-preserving, de-duplicated by (identifier, line). ``reported_line``
    is None when the message carries no parseable ``:line:col:`` location.

    RR16-05: ``target_path`` (the file under repair) filters the gaps to
    THAT file's diagnostics — a gap attributed by basename suffix (the
    diagnostic path may be repo-relative or ../../-prefixed). Messages
    with no location carry no file and pass through unchanged; an empty
    ``target_path`` keeps today's unfiltered behavior.
    """
    out: list[tuple[str, int | None]] = []
    seen: set[tuple[str, int | None]] = set()
    # RR21-06: BASENAME equality, not an unanchored suffix —
    # "audio_engine.cpp".endswith("engine.cpp") is True, so the old
    # check attributed every similarly-SUFFIXED translation unit's
    # diagnostics to the file under repair (mock_engine,
    # string_util-vs-util, sub_parser-vs-parser), and the repair
    # loop then injected FOREIGN declarations into the target.
    _want_base = target_path.replace("\\", "/").split("/")[-1] \
        if target_path else ""
    for msg in messages or []:
        # RR33-33: ALL locations, not the first — gcc's include-chain
        # preamble emits several `path:line:col:` blocks per message,
        # and the single-search form either discarded the TARGET's
        # real diagnostic line on a basename mismatch or stamped a
        # same-basename preamble's line on every identifier. The
        # DIAGNOSTIC's own location is the LAST of the matching ones.
        _locs = [
            (m.group(1), int(m.group(2)))
            for m in _LOCATION_RE.finditer(msg or "")]
        if _want_base and _locs:
            _locs = [
                (p, ln) for p, ln in _locs
                if p.replace("\\", "/").split("/")[-1] == _want_base]
            if not _locs:
                continue          # none of them is the file under repair
        loc_path, line = _locs[-1] if _locs else ("", None)
        for pat in (_NOT_DECLARED_RE, _NO_MEMBER_RE):
            for m in pat.finditer(msg or ""):
                key = (m.group(1), line)
                if key not in seen:
                    seen.add(key)
                    out.append(key)
    return out


def has_signature_gap(messages: list[str]) -> bool:
    """True when any failure message names a missing declaration — the
    shape the wf repair budget raise (1 -> 3) is licensed for."""
    return bool(extract_signature_gaps(messages))


def find_declaration_line(side_texts: list[str], identifier: str) -> str | None:
    """First declaration-shaped line for ``identifier`` across the sides.

    Sides are searched in the given order (the orchestrator passes them
    most-likely-first). Returns the line WITHOUT its trailing newline.
    """
    lines = find_declaration_lines(side_texts, identifier)
    return lines[0] if lines else None


def find_declaration_lines(
    side_texts: list[str], identifier: str
) -> list[str]:
    """ALL distinct declaration-shaped lines for ``identifier``.

    Ordered SELF-CONTAINED-first (lines without a call — ``Type X;`` —
    before lines with one — ``auto &X = f();``): the S28-80 decline
    forensics showed the context-dependent variant and the self-contained
    variant often coexist in the sides, and the self-contained one is the
    only one that can compile at an arbitrary usage site. Scan order is
    preserved within each class. Deduplicated.
    """
    pat = _decl_pattern(identifier)
    out: list[str] = []
    seen: set[str] = set()
    for text in side_texts or []:
        for line in (text or "").splitlines():
            s = line.rstrip()
            if s in seen or not s:
                continue
            # RR13-12: judge the SEMICOLON on the code, not the
            # trailing comment — 'Type X; // note' is a declaration.
            s_code = re.sub(r"//.*$|/\*.*?\*/", "", s).strip()
            if pat.match(s) and s_code.endswith(";"):
                seen.add(s)
                out.append(s.strip())
    self_contained = [ln for ln in out if "(" not in ln]
    with_call = [ln for ln in out if "(" in ln]
    return self_contained + with_call


def _reindent(decl_line: str, usage_line: str) -> str:
    """The declaration verbatim, re-indented to the usage line's indent."""
    return " " * (len(usage_line) - len(usage_line.lstrip())) + decl_line.lstrip()


def inject_declaration(
    buffer: str,
    identifier: str,
    reported_line: int | None,
    decl_line: str,
    local_window: int = 50,
) -> str | None:
    """Insert ``decl_line`` before the identifier's usage line in ``buffer``.

    Returns the new buffer, or None when a guard declines:
    - ``buffer`` already declares ``identifier`` NEAR the usage (within
      ``local_window`` lines before it — the same local scope, plausibly).
      A declaration elsewhere in the file does NOT decline: gcc's
      not-declared error is scope-specific, and duckdb-0126's blocker was
      a declaration in an unrelated earlier function shadowing the guard
      (S28-82);
    - the usage line cannot be located (``reported_line`` out of range or
      not naming the identifier, with no usable fallback line).

    The declaration is re-indented to the usage line's indentation so it
    lands inside the usage's block, not at column 0.
    """
    pat = _decl_pattern(identifier)
    # RR37-26: the cluster_repair form — keepends preserves each line's
    # OWN ending (splitlines() stripped the \r and split on \f/\v/
    # \u2028, so every injection in a CRLF working tree rebuilt the file
    # whole-file LF under an accepted repair, and legal C whitespace
    # shifted the 1-based reported_line aim)
    # RR39-71: the physical axis — splitlines also breaks at \f/\v
    # regardless of keepends, so GNU/C++ page-break headers inflated
    # the line count and reported_line aimed INSIDE the wrong
    # function. Split strictly on \n, keeping each cell's terminator.
    lines = [ln + "\n" for ln in buffer.split("\n")]
    if lines and buffer.endswith("\n"):
        # the empty cell AFTER the final terminator is not a line —
        # kept, it re-emitted as a bare "\n" past every line's own
        # ending (a trailing-LF byte added to every terminated
        # buffer under an accepted repair, and one phantom line of
        # reported_line inflation besides)
        lines.pop()
    if lines and not buffer.endswith("\n"):
        lines[-1] = lines[-1][:-1]
    target: int | None = None
    if reported_line is not None and 1 <= reported_line <= len(lines):
        idx = reported_line - 1
        if re.search(r"\b" + re.escape(identifier) + r"\b", lines[idx]):
            target = idx
    if target is None:
        # Fallback: first line that names the identifier in a
        # non-comment position and is not itself a declaration
        # (inserting before the declaration would be nonsense).
        # Keeps the arm usable when the diagnostic's path prefix
        # shifts line numbers (coherence repairs rewrote the
        # buffer). RR33-34: the search runs on MASKED lines — the
        # raw form counted trailing-comment and string-literal
        # mentions as code, so a mis-aimed injection memoized a
        # false gate-decline for the (identifier, decl) pair even
        # at the correct site.
        from capybase.adapters.string_lexer import (
            blank_strings_and_comments as _blank)
        for i, line in enumerate(lines):
            s = line.strip()
            if s.startswith("//") or s.startswith("*"):
                continue
            masked = _blank(line, "c")   # the gcc/C++ diagnostic class
            if (re.search(r"\b" + re.escape(identifier) + r"\b", masked)
                    and not pat.match(line)):
                target = i
                break
    if target is None:
        return None

    # Present-in-scope guard: a declaration within the local window before
    # the usage declines the injection. Declarations further up are in
    # scopes the usage demonstrably cannot see (gcc said so).
    lo = max(0, target - local_window)
    for line in lines[lo:target]:
        # RR13-12: comment-tolerant — an existing declaration with a
        # trailing comment still satisfies the present-in-scope guard.
        _code = re.sub(r"//.*$|/\*.*?\*/", "", line).strip()
        if pat.match(line) and _code.endswith(";"):
            return None

    usage = lines[target]
    indent = usage[: len(usage) - len(usage.lstrip())]  # verbatim whitespace
    _eol = "\r\n" if usage.endswith("\r\n") else "\n"
    lines.insert(target, indent + decl_line.lstrip() + _eol)
    return "".join(lines)


def undeclared_progress(history: list[int]) -> bool:
    """S28-116: is the repair sequence STRICTLY reducing undeclared
    identifiers?

    The transitive local-reconstruction lever's stop condition (the
    S28-74 lesson made checkable): extra repair rounds are granted only
    while each round's net undeclared-identifier count is strictly
    lower than the previous round's. A sequence that stalls or
    whack-a-moles (introduces new undeclared names while closing old
    ones) ends the allowance immediately — that shape demonstrably
    diverges (S28-74's live evidence: 4-8x wall time, zero
    conversions).

    ``history`` is the per-round count sequence, oldest first. Requires
    at least two points and the LAST point must be an improvement over
    the FIRST — a flat or growing tail refuses.
    """
    if len(history) < 2:
        return False
    return history[-1] < history[0] and all(
        b < a for a, b in zip(history, history[1:]))
