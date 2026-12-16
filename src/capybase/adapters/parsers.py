"""Pure text parsers: conflict-marker blocks and LLM JSON responses.

No git, no IO — these are pure functions so they are trivially testable and
reusable by both the extractor and the resolution engine.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass


@dataclass
class MarkerBlock:
    """One ``<<<<<<< ... >>>>>>>`` conflict marker block found in a file.

    Line numbers are 0-based and inclusive. ``start`` is the line holding
    ``<<<<<<<``; ``current_start..current_end`` spans the CURRENT side
    (between ``<<<<<<<`` and ``=======``); ``replayed_start..replayed_end``
    spans the REPLAYED side (between ``=======`` and ``>>>>>>>``).

    ``base_text`` holds the merged-base content from a diff3/zdiff3 style
    conflict (the ``|||||||`` section). Empty for the default (merge) style.
    """

    start: int  # line index of <<<<<<<
    divider: int  # line index of =======
    end: int  # line index of >>>>>>>

    current_text: str  # text between <<<<<<< and (||||||| or =======)
    replayed_text: str  # text between ======= and >>>>>>>
    base_text: str = ""  # text between ||||||| and ======= (diff3/zdiff3 only)

    @property
    def span(self) -> tuple[int, int]:
        """Inclusive [start, end] line span of the whole marker block."""
        return (self.start, self.end)


# The conflict markers. We match prefixes so trailing labels (branch names,
# commit summaries) on the ``<<<<<<<``/``>>>>>>>`` lines are tolerated.
_MARK_CURRENT = "<<<<<<<"
_MARK_BASE = "|||||||"  # diff3/zdiff3 base section (optional)
_MARK_DIVIDER = "======="
_MARK_REPLAYED = ">>>>>>>"


def _is_marker(line: str) -> str | None:
    """Return which marker a line is (column-0 prefix), or None.

    Strips a trailing ``\\r`` first so CRLF files match cleanly (a marker line
    ``<<<<<<< HEAD\\r`` would otherwise miss ``startswith`` and leak ``\\r`` into
    parsed text). The returned marker is the canonical prefix, not the raw line.

    The ``=======`` divider is AMBIGUOUS with RST/Markdown section underlines
    (``============`` under a title). Git conflict markers are EXACTLY 7
    characters, so a pure-``=`` line longer than 7 is an underline, not a
    divider — the scikit-rebase-0008 class: the human oracle's own title
    underline (32 ``=``) false-positived every whole-file markers check and
    made the file un-passable regardless of the splice.

    IC1 (TRIAL-R42, php-history-0018): the exact-7 law, carried from the
    divider arm to CURRENT/BASE/REPLAYED. Git writes EXACTLY seven of the
    char, optionally + a space and label (``<<<<<<< HEAD``,
    ``||||||| merged common ancestors``, ``>>>>>>> sha (subject)``); a
    LONGER column-0 run of the same char is a banner — php-src's NEWS
    header is 79 ``|`` and prefix-matched ``_MARK_BASE`` on a buffer where
    every unit had resolved cleanly (parse_marker_blocks found 0 blocks in
    it), false-failing the whole-file markers gate twice, forcing a repair
    draw that regressed correct content, and mislabeling the row
    escalated. (A repo MAY widen markers via .gitattributes
    ``conflict-marker-size``; the harness materializes conflicts
    hermetically at git's default 7 — the same caveat the divider's
    exact-7 law has carried since S27-10 with no corpus case ever wider.)
    """
    stripped = line[:-1] if line.endswith("\r") else line
    for mark in (_MARK_CURRENT, _MARK_BASE, _MARK_REPLAYED):
        if stripped.startswith(mark):
            if len(stripped) > 7 and stripped[7] == mark[0]:
                return None  # longer same-char run: banner, not a marker
            return mark
    if stripped.startswith(_MARK_DIVIDER):
        # Git's conflict divider is EXACTLY seven '=' and nothing else.
        # Longer pure-'=' runs are RST/Markdown underlines (S27-10); runs
        # with other content (letters/spaces) are banners — duckdb's
        # '==============         STDERR          =============' test-output
        # separators (S27-28). Only the exact 7-char form divides.
        if stripped == _MARK_DIVIDER:
            return _MARK_DIVIDER
        return None
    return None


def is_marker_line(line: str) -> str | None:
    """The canonical conflict-marker test for non-parser call sites.

    Returns the marker prefix (``"<<<<<<<"``, ``"|||||||"``, ``"======="``,
    ``">>>>>>>"``) or ``None``. This is the ONE place marker awareness lives;
    every hand-rolled ``startswith(("<<<<<<<", ...))`` tuple elsewhere was a
    chance to forget diff3's ``|||||||`` base marker — exactly the EXTEND-90
    defect (verification's marker blanking missed it, and every candidate on
    diff3-materialized cases false-failed syntax validation). New marker
    handling must go through this helper so diff3/zdiff3 awareness stays
    centralized.
    """
    return _is_marker(line)


def parse_marker_blocks(text: str) -> list[MarkerBlock]:
    """Parse all conflict-marker blocks in ``text``.

    Handles both the default (merge) style::

        <<<<<<< label
        current
        =======
        replayed
        >>>>>>> label

    and the diff3/zdiff3 style, which adds an optional merged-base section::

        <<<<<<< label
        current
        ||||||| label
        base
        =======
        replayed
        >>>>>>> label

    Without diff3-aware parsing, the ``||||||| base`` section would be silently
    appended to ``current_text`` — corrupting the model's input. CRLF line
    endings are normalized (trailing ``\\r`` stripped) so parsed text is clean.

    Lines outside any block are ignored. Malformed nesting is reported by
    raising ``ValueError`` with the offending line number so callers can
    escalate rather than silently splice.
    """
    lines = text.split("\n")
    blocks: list[MarkerBlock] = []
    i = 0
    n = len(lines)
    while i < n:
        if _is_marker(lines[i]) != _MARK_CURRENT:
            i += 1
            continue
        start = i
        # Collect the CURRENT side until we hit ||||||| (diff3 base) or =======.
        current_lines: list[str] = []
        j = i + 1
        base_marker_line: int | None = None
        while j < n:
            m = _is_marker(lines[j])
            if m == _MARK_CURRENT:
                # A nested opener inside the current side is malformed nesting
                # (git never emits nested markers; this is a hand/LLM edit). The
                # docstring promises a ValueError rather than silently appending
                # the nested block's content as this side's text.
                raise ValueError(
                    f"malformed conflict markers: nested '<<<<<<<' at line {j} "
                    f"inside block starting at line {start}"
                )
            if m == _MARK_BASE:
                base_marker_line = j
                break
            if m == _MARK_DIVIDER:
                break
            current_lines.append(lines[j])
            j += 1
        # If a diff3 base section was found, collect base lines until =======.
        base_lines: list[str] = []
        if base_marker_line is not None:
            j = base_marker_line + 1
            while j < n and _is_marker(lines[j]) != _MARK_DIVIDER:
                if _is_marker(lines[j]) == _MARK_CURRENT:
                    # RR20-15: the nested-opener guard the current and
                    # replayed sides already carry — a '<<<<<<<' inside
                    # the base section is a truncated block whose base
                    # was silently absorbing the NEXT block's opener
                    # (and the next block's content rode into this
                    # block's replayed side through the divider).
                    raise ValueError(
                        f"malformed conflict markers: nested '<<<<<<<' "
                        f"at line {j} inside base section starting at "
                        f"line {base_marker_line}"
                    )
                base_lines.append(lines[j])
                j += 1
        if j >= n or _is_marker(lines[j]) != _MARK_DIVIDER:
            raise ValueError(
                f"unterminated conflict block: '<<<<<<<' at line {start} "
                f"with no matching '======='"
            )
        divider = j
        replayed_lines: list[str] = []
        k = j + 1
        while k < n and _is_marker(lines[k]) != _MARK_REPLAYED:
            if _is_marker(lines[k]) == _MARK_CURRENT:
                # A nested opener while collecting the replayed side means this
                # block's ``>>>>>>>`` is missing — the next block's ``<<<<<<<``
                # was reached. Without this guard, everything between (including
                # entire subsequent well-formed blocks) was silently absorbed as
                # this block's replayed text, and those blocks were lost. Raise
                # so the caller escalates instead of silently mis-splicing.
                raise ValueError(
                    f"malformed conflict markers: nested '<<<<<<<' at line {k} "
                    f"(missing '>>>>>>>') inside block starting at line {start}"
                )
            replayed_lines.append(lines[k])
            k += 1
        if k >= n:
            raise ValueError(
                f"unterminated conflict block: '<<<<<<<' at line {start} "
                f"with no matching '>>>>>>>'"
            )
        end = k
        blocks.append(
            MarkerBlock(
                start=start,
                divider=divider,
                end=end,
                current_text=_normalize(current_lines),
                replayed_text=_normalize(replayed_lines),
                base_text=_normalize(base_lines),
            )
        )
        i = end + 1
    return blocks


def _normalize(lines: list[str]) -> str:
    """Join lines, stripping trailing ``\\r`` (CRLF normalization).

    Git marker lines on Windows-style files carry ``\\r``; without stripping,
    the parsed text would carry ``\\r`` at every line end, polluting the model
    input and breaking splice comparisons.
    """
    return "\n".join(ln[:-1] if ln.endswith("\r") else ln for ln in lines)


def _setext_title_ok(title: str) -> bool:
    """RR39-06: the exact-7 divider's title rescue, punctuation-aware.

    A heading may carry a TRAILING colon and space-separated
    parentheticals ("Setup:", "Usage (v2):" — rst/setext section
    syntax; the underline need not match the title's length). Code
    operators anywhere ("x = 1", "a; b", "k: v" dict lines) and
    call-shaped parens ("foo()" — no space before the paren) still
    read as real divider contexts.
    """
    if not title or len(title) > 80:
        return False
    body = title[:-1].rstrip() if title.endswith(":") else title
    if not body:
        return False
    if any(ch in body for ch in "={};#,:"):
        return False
    if "(" in body or ")" in body:
        if not re.fullmatch(r"[^()]+(?:\s\([^()]*\))+", body):
            return False
    return not body.endswith((".", ",", "!"))


def contains_markers(text: str) -> bool:
    """True if ``text`` contains any conflict marker prefix (column-0).

    Uses line-start matching so ``// =====`` comment banners, indented rules,
    and marker-shaped strings inside content are NOT flagged. Handles CRLF.

    The exact-7 ``=======`` divider is context-checked (S27-33): a bare
    ``=======`` line with a non-blank text line directly above and no
    ``<<<<<<<`` elsewhere is an RST/section underline of exactly 7 chars
    (scikit's README.rst: ``Install`` / ``=======``) — the ONE length the
    S27-10 split cannot disambiguate. A real leftover divider implies the
    file has (or had) the other markers; an isolated one under a title is
    an underline.
    """
    lines = text.split("\n")
    has_cur = any(_is_marker(l) == "<<<<<<<" for l in lines)
    for idx, line in enumerate(lines):
        m = _is_marker(line)
        if m is None:
            continue
        if m == "=======" and not has_cur:
            # isolated exact-7 divider with a text title above -> underline
            prev = lines[idx - 1].rstrip("\r") if idx > 0 else ""
            # An RST/section underline: the line above is a TITLE —
            # short text, heading punctuation allowed (RR39-06: a
            # trailing colon and space-separated parentheticals are
            # title syntax), code operators not ("x = 1", "foo()" are
            # real divider contexts).
            prev_s = prev.strip()
            if (prev_s and _is_marker(prev) is None
                    and _setext_title_ok(prev_s)):
                continue
            # RST OVERLINE style: '=======' / Title / '=======' — the
            # rule above has no title, but a title-like line sits directly
            # BELOW with another rule under it (doc/support.rst).
            if not prev_s and idx + 2 < len(lines):
                title = lines[idx + 1].strip()
                under = lines[idx + 2].rstrip("\r")
                under_s = under.strip()
                title_ok = (title and _is_marker(lines[idx + 1]) is None
                            and _setext_title_ok(title))
                under_is_rule = (set(under_s) == {"="} and len(under_s) >= 7)
                if title_ok and under_is_rule:
                    continue
        return True
    return False


def _resolved_splice_lines(text: str, *, followed: bool) -> list[str]:
    """RR-F-07 + the RR3-14/RR4-16 CONTEXT law, in ONE place: the line
    elements a resolution renders when spliced. Empty text -> ``[]`` (a
    whole-block delete occupies zero lines). The trailing-``""`` split
    element is the join model's file TERMINATOR — rendered as a line
    only when original lines FOLLOW the span (``followed``); when the
    span is the tail it IS the POSIX terminator and joins invisibly.
    Never splitlines(): its wider boundary class splits \x0c/\x0b/
    \u2028 inside literals (the RR3-12 review's catch).
    """
    if not text:
        return []
    part = text.split("\n")
    if part[-1] == "" and followed:
        part.pop()
    return part


def splice_resolution(
    worktree_text: str, marker_span: tuple[int, int], resolved_text: str
) -> str:
    """Replace the inclusive marker-block line span with ``resolved_text``.

    The block occupies whole lines ``[start, end]`` inclusive. We reconstruct
    by splicing on the newline-separated line list so offsets stay exact.
    """
    lines = worktree_text.split("\n")
    start, end = marker_span
    if start < 0 or end >= len(lines) or start > end:
        raise ValueError(
            f"marker_span {marker_span} out of range for {len(lines)} lines"
        )
    # RR-F-07 (zero lines for a delete) + the RR4-16/RR3-14 context law,
    # through the ONE shared helper so the splice and every downstream
    # line-count consumer (the variant freeze's region) cannot drift.
    resolved_lines = _resolved_splice_lines(
        resolved_text, followed=end + 1 < len(lines))
    new_lines = lines[:start] + resolved_lines + lines[end + 1 :]
    return "\n".join(new_lines)


def splice_all_resolutions(
    original: str,
    spans_and_texts: list[tuple[tuple[int, int], str]],
) -> str:
    """Apply a batch of resolutions to one original file, offset-correctly.

    Each entry is ``(marker_span, resolved_text)`` where ``marker_span`` is an
    inclusive 0-based ``[start, end]`` line range into ``original`` (the full
    marker-laden worktree text). All spans are interpreted against the same
    ``original``; resolutions are applied in *reverse line order* (highest
    ``start`` first) so that replacing a span never shifts the line numbers of
    any not-yet-applied span. This is what makes multi-hunk splicing correct:
    a naive accumulate-into-buffer loop would invalidate later spans' offsets
    as soon as an earlier resolution changes the line count.

    Spans must be non-overlapping and in range; otherwise ``ValueError`` is
    raised so the caller escalates rather than silently writing a bad file.
    An empty list returns ``original`` unchanged.
    """
    return splice_all_resolutions_with_ranges(original, spans_and_texts)[0]


def splice_all_resolutions_with_ranges(
    original: str,
    spans_and_texts: list[tuple[tuple[int, int], str]],
) -> tuple[str, list[tuple[tuple[int, int], tuple[int, int]]]]:
    """``splice_all_resolutions`` + each resolution's occupied line range in
    the COMPOSED buffer.

    Returns ``(composed_text, entries)`` where ``entries[i]`` is
    ``(marker_span, composed_span)`` for ``spans_and_texts[i]`` — both
    inclusive 0-based. The composed span is where that resolution's text
    lives in the returned text: the coordinate space build diagnostics
    arrive in. S30-173: failure attribution must test error lines against
    THESE ranges, not the marker spans — a splice that shrinks a block
    shifts the surrounding context into the old span's coordinate range,
    making a context-owned failure look unit-owned (duckdb-0099: a 6-line
    block replaced by a 2-line merge moved the failing context line to
    composed line 22, inside the marker span [19,24] but outside the
    composed range [19,20]).

    An empty resolution occupies zero lines (an inverted ``composed_span``
    that contains nothing). Validation and ordering semantics are exactly
    ``splice_all_resolutions``'s.
    """
    if not spans_and_texts:
        return original, []
    lines = original.split("\n")
    n = len(lines)
    spans: list[tuple[int, int, str]] = []
    for (start, end), text in spans_and_texts:
        if start < 0 or end >= n or start > end:
            raise ValueError(
                f"marker_span ({start}, {end}) out of range for {n} lines"
            )
        spans.append((start, end, text))
    spans.sort(key=lambda t: t[0])
    prev_end: int | None = None
    for start, end, _ in spans:
        if prev_end is not None and start <= prev_end:
            raise ValueError(
                f"overlapping spans: ({start},{end}) overlaps a span ending at {prev_end}"
            )
        prev_end = end
    out: list[str] = []
    composed_by_span: dict[tuple[int, int], tuple[int, int]] = {}
    cursor = 0  # next raw line index to copy (inclusive)
    pos = 0  # next composed line index (inclusive)
    for start, end, text in spans:
        out.extend(lines[cursor:start])
        pos += start - cursor
        # RR19-51: the SAME line-rendering law as splice_all_resolutions
        # (the docstring promises "exactly" its semantics) — the raw
        # append joined a trailing-newline text into a spurious blank
        # line and counted the split's trailing "" as an occupied line,
        # so the composed buffer diverged from the canonical splice and
        # every composed span after it rode the divergence.
        resolved_lines = _resolved_splice_lines(text, followed=end + 1 < n)
        text_lines = len(resolved_lines)
        composed_by_span[(start, end)] = (pos, pos + text_lines - 1)
        out.extend(resolved_lines)
        pos += text_lines
        cursor = end + 1
    out.extend(lines[cursor:])
    entries = [
        (tuple(span), composed_by_span[tuple(span)])
        for span, _ in spans_and_texts
    ]
    return "\n".join(out), entries


# ---------------------------------------------------------------------------
# LLM response parsing
# ---------------------------------------------------------------------------


def parse_resolution_json(
    raw: str, *, layout: str | None = None, repair_mode: str = "auto_repair"
) -> tuple[dict, list[str]]:
    """Parse a model response into a resolution dict + parse warnings.

    Tolerates the common failure modes of small/reasoning models:

    1. A fenced ```json ... ``` block (preferred).
    2. Raw JSON at top level.
    3. Chain-of-thought prose *followed by* JSON — we scan for a balanced
       top-level ``{ ... }`` object, preferring the last one (the final
       answer), and we ignore braces that appear inside string literals so
       constructs like ``f'hi {name}'`` don't fool the scanner.

    ``layout`` (the active :class:`~capybase.prompt_profile.OutputLayout`'s
    value string) selects the response shape the model was asked to produce:

    - ``None`` / ``"json_v6"`` (default): the model emits ONE ```json object
      whose ``resolved_text`` string holds the merged code (escaped). This is
      the legacy path, unchanged.
    - ``"markdown_code"``: the model emits the merged code as a RAW fenced code
      block (no escaping), followed by a small ```json metadata object. We
      extract the code block as ``resolved_text`` (verbatim — the whole point
      of this layout is to avoid JSON-escaping code) and merge the metadata
      object on top. Falls back to the legacy JSON path when no code block is
      found (a model that ignored the layout).

    JSON repair (small-model hardening): when strict ``json.loads`` fails on a
    candidate, a lenient ``repair_json`` pass salvages the common formatting
    errors small models produce — trailing commas, missing brackets, single
    quotes, stray prose, markdown fences, unescaped characters. A pre-processor
    first escapes unescaped double quotes inside known code-content fields
    (``resolved_text``, ``search``, ``replace``) — the highest-priority fix for
    the confirmed small-model failure where embedded ``"`` breaks the JSON
    envelope. Repair never raises; an unrepairable response falls through to the
    scan and ultimately returns ``{}`` (a parse_failed candidate → retry).
    """
    warnings: list[str] = []

    # Markdown-code layout: extract the raw code block first, then parse the
    # small metadata JSON object. The code goes straight into resolved_text
    # verbatim (no unescaping — that's the win). When the model didn't produce
    # a code block, fall through to the legacy JSON path so a non-conforming
    # response still parses instead of being rejected outright.
    if layout == "markdown_code":
        code = _extract_markdown_code_block(raw)
        if code is not None:
            meta = _parse_markdown_metadata(raw)
            data = dict(meta) if meta else {}
            data["resolved_text"] = code
            _strip_snippet_echo(data, warnings)
            if not meta:
                warnings.append("markdown-code layout: code block found but no metadata JSON")
            return data, warnings
        warnings.append("markdown-code layout: no fenced code block found; falling back to JSON parse")

    # RR15-27 (hardening; the reported corruption was NOT REPRODUCIBLE
    # — on VALID JSON every inner quote is already escaped and the
    # preprocessor reassembles byte-identical, corpus-verified 2000/2000):
    # STRICT FIRST — never run the regex on a response that already
    # parses; the preprocessor runs only as the repair fallback.
    fenced0 = _extract_fenced(raw)
    # RR38-20: the strict-first returns gate on DICT-ness — a
    # valid-JSON non-object inside a fence used to hit _as_dict's
    # terminal {} here, foreclosing every later tier (including the
    # documented "prefer the last balanced object" scan): a model
    # emitting an example list before its real answer was classified
    # parse_failed and the ladder burned a round-trip for an answer
    # the response already contained. Non-dicts defer to the scan.
    if fenced0 is not None:
        data, ok = _try_json(fenced0)
        if ok and isinstance(data, dict):
            return _as_dict(data, warnings)
    data, ok = _try_json(raw.strip())
    if ok and isinstance(data, dict):
        return _as_dict(data, warnings)
    # Fallback pre-processor: escape unescaped " inside known
    # code-content fields (small models emit bare " in code strings).
    preprocessed = _escape_code_quotes(raw)

    # 1. Prefer a fenced ```json (or ```) block.
    fenced = _extract_fenced(preprocessed)
    if fenced is not None:
        data, ok = _try_json(fenced)
        if ok and isinstance(data, dict):
            return _as_dict(data, warnings)
        # Tier 2: lenient repair on the fenced block (skipped under strict mode).
        if repair_mode != "strict":
            data, ok = _try_repair(fenced)
            if ok and isinstance(data, dict):
                warnings.append("fenced block salvaged via json-repair")
                return _as_dict(data, warnings)
        warnings.append("fenced block was not valid JSON; falling back to scan")

    # 2. Direct parse of the whole response. (RR38-20's dict gate rides
    # every strict/repair return: a non-object hits the terminal {} at
    # _as_dict and forecloses the tiers below.)
    data, ok = _try_json(preprocessed.strip())
    if ok and isinstance(data, dict):
        return _as_dict(data, warnings)
    # 2b. s27-82 (B2): scan for balanced top-level objects BEFORE the
    # whole-response repair tier — json_repair accepts essentially any
    # non-empty input, so the old order returned a junk fragment-dict for
    # prose+JSON responses (mislabeling them parse_failed) and the
    # documented "prefer the last embedded object" scan was unreachable.
    data, ok = _last_balanced_object(preprocessed.strip())
    if ok:
        warnings.append("parsed embedded JSON object (prose-wrapped)")
        return _as_dict(data, warnings)
    # Tier 3: lenient repair on the whole response (skipped under strict mode).
    if repair_mode != "strict":
        data, ok = _try_repair(preprocessed.strip())
        if ok and isinstance(data, dict):
            warnings.append("response salvaged via json-repair")
            return _as_dict(data, warnings)
    candidates = _find_balanced_objects(preprocessed)
    for cand in reversed(candidates):
        data, ok = _try_json(cand)
        if ok and isinstance(data, dict):
            return _as_dict(data, warnings)
        if repair_mode != "strict":
            data, ok = _try_repair(cand)
            if ok and isinstance(data, dict):
                warnings.append("embedded object salvaged via json-repair")
                return _as_dict(data, warnings)
    warnings.append("no valid JSON object found in response")
    return {}, warnings


def _try_json(text: str) -> tuple[object, bool]:
    try:
        return json.loads(text), True
    except json.JSONDecodeError:
        pass
    # RR40-15: the escaper tolerates raw control characters in code
    # values (the model's `\n` decoding to a REAL newline); the escaper
    # already verified the document, so this stays a first-class parse
    # — json-repair mangles escaped code (`\"` kept as literal `\"`)
    # and the candidate carried a salvage warning for nothing
    try:
        return json.loads(text, strict=False), True
    except json.JSONDecodeError:
        return None, False


def _try_repair(text: str) -> tuple[object, bool]:
    """Tier 2: lenient JSON repair via json-repair (small-model hardening).

    Handles trailing commas, missing brackets, single quotes, stray prose,
    markdown fences, unescaped characters. Lazy-imported so the dependency is
    optional at runtime (absent → degrades to the strict scan, the prior path).
    Never raises; returns ``(None, False)`` on any failure.
    """
    if not text or not text.strip():
        return None, False
    try:
        from json_repair import repair_json

        result = repair_json(text, return_objects=True)
        if result is not None:
            return result, True
    except Exception:  # noqa: BLE001 - repair is best-effort, never breaks parsing
        pass
    return None, False


# Known code-content fields where small models emit unescaped double quotes.
# The pre-processor (_escape_code_quotes) escapes bare " inside these fields'
# string values so the outer JSON envelope stays intact. Mirrors the confirmed
# small-model failure where a code snippet's embedded " breaks the parse.
def normalize_model_nbsp(text: str, reference: str) -> str:
    """Fold model-emitted U+00A0 non-breaking spaces to ASCII spaces when the
    original/reference source carries no U+00A0. Prevents LLM tokenization
    artifacts (GCC 'stray \\302 in program') from entering buffers or
    surviving a rolled-back deterministic repair while leaving files whose
    own fixtures/literals legitimately contain U+00A0 untouched."""
    if text and "\u00a0" in text and "\u00a0" not in (reference or ""):
        return text.replace("\u00a0", " ")
    return text


_CODE_FIELD_NAMES = (
    "resolved_text", "search", "replace", "explanation", "reason",
    "contents", "changes", "code", "diff",
)


def _escape_code_quotes(raw: str) -> str:
    """Pre-processor: escape unescaped ``"`` inside known code-content fields.

    Small models emit code snippets with bare ``"`` inside JSON string values
    (e.g. ``"resolved_text": "x = "hello""``), breaking the envelope. This
    escapes the inner quotes so the JSON parses. Operates only on the known
    code-bearing fields; other string values are untouched. A robust
    implementation would use a stateful parser; this regex is the pragmatic
    middle ground that handles the common single-line and multi-line cases.
    """
    if not raw or '"' not in raw:
        return raw

    fields = "|".join(_CODE_FIELD_NAMES)
    pattern = re.compile(
        rf'("(?:{fields})"\s*:\s*")'
        r'(.*?)'
        # RR15-27: never treat an ESCAPED quote as the field's closer
        r'((?<!\\)"(?:\s*[,}\]]))',
        re.DOTALL,
    )

    def _escape_inner(m: re.Match) -> str:
        inner = m.group(2)
        # Protect already-escaped quotes, escape bare ones, then restore.
        # (Known corner, unchanged by RR40-15: a literal NUL in the code
        # collides with the sentinel, and an escaped backslash before a
        # bare quote — `\\"` — reads as an escaped quote.)
        inner = inner.replace('\\"', '\x00').replace('"', '\\"').replace('\x00', '\\"')
        return m.group(1) + inner + m.group(3)

    first = pattern.sub(_escape_inner, raw)
    # RR40-15: the non-greedy body closes each field at the FIRST `",`
    # / `"}` — the comma of an inner call argument (`printf("x", v);`)
    # ended the field early, and json-repair then "salvaged" the
    # TRUNCATED code as a successful parse. The first pass stands
    # whenever its result decodes; otherwise the fields' closers are
    # searched among STRUCTURAL candidates only — a quote followed by
    # the outer object's next key (`, "explanation":`) or its `}` —
    # and every assignment the bounded search reaches is verified by
    # decoding the object that carries the code fields. Among the
    # decodable ones the MOST decoded keys wins (a premature closer
    # swallows real keys into a value) — less one per value that reads
    # as the TAIL of a split code literal (code holding `{"a": "x",
    # "reason": "y"}` read its fake `reason` key as real; _split_value)
    # — then the FEWER such tails (the fake reading mints exactly one
    # key and one tail, so it ties the true reading on the first term),
    # then the longest first code field. A response no assignment
    # decodes keeps the first pass — today's output. Depth-first over
    # an explicit stack: a long `changes` array nests one level per
    # field, past the interpreter's recursion limit.
    opener = re.compile(rf'"(?:{fields})"\s*:\s*"')
    if _code_fields_decode(first, opener) is not None:
        return first
    closer = re.compile(
        r'(?<!\\)"(?=\s*(?:,\s*"[^"\\\n]{1,64}"\s*:|\}))')
    # a closer whose `}` is followed by more JSON structure (or the end)
    # is STRUCTURAL; one whose `}` is followed by code (`printf("}", x)`
    # — the `}` was a string's content) is tried only after every
    # structural candidate: in a long array of bare-quoted fields the
    # first-found closer is wrong at EVERY field, and first-found order
    # needed 2^fields leaves to reach the true assignment
    strong = re.compile(r'\s*(?:,|\}\s*(?:[,\]}]|```|\Z))')
    # The search tracks the JSON STRUCTURE between fields (_glue_state):
    # a closer whose glue — the raw text up to the next code field's key
    # — no JSON continues through, or whose next key repeats one its
    # object holds (a fake `reason` read twice), is PRUNED: the verifier
    # refuses every leaf below it, and without the pruning depth-first
    # spent the whole budget there (a value holding a few dict literals
    # `{"a": "x", "reason": "y", "n": 1}` never reached its true
    # reading). Untracked (prose with braces before the object, or past
    # a first top-level object) the glue only reorders (_json_glue).
    # A structural closer straight before another code field whose value
    # — read to ITS first viable closer — is the tail of a split literal
    # (_split_value) cut the code inside a string: the fake-key head. It
    # is tried after the other structural closers.
    nxt = re.compile(rf'"\s*,\s*"(?:{fields})"\s*:\s*"')

    def _key(m: "re.Match[str]") -> str:
        return raw[m.start() + 1:raw.index('"', m.start() + 1)]

    def _step(state, c: "re.Match[str]", m):
        """(viable, state after m's key) for the glue from closer c."""
        if m is None:
            return True, state
        glue = raw[c.end():m.start()]
        if state is None:
            return _json_glue(glue), None
        nstate = _glue_state(state, glue, _key(m))
        return nstate is not _DEAD, nstate

    def _tail_follows(c: "re.Match[str]", state) -> bool:
        m = nxt.match(raw, c.start())
        if m is None:
            return False
        nm = None
        for c2 in closer.finditer(raw, m.end()):
            if not strong.match(raw, c2.end()):
                continue
            if nm is None or (nm and nm.start() < c2.start()):
                nm = opener.search(raw, c2.start()) or False
            if _step(state, c2, nm or None)[0]:
                return bool(_split_value(raw[m.end():c2.start()]))
        return False

    def _ordered(start: int, state):
        weak = []
        late = []
        nm = None  # the first opener after the latest closer, reused
        for c in closer.finditer(raw, start):
            if nm is None or (nm and nm.start() < c.start()):
                nm = opener.search(raw, c.start()) or False
            ok, nstate = _step(state, c, nm or None)
            if not ok and state is not None:
                continue
            if not strong.match(raw, c.end()):
                weak.append((c, nstate))
            elif not ok or (nm and _tail_follows(c, nstate)):
                late.append((c, nstate))
            else:
                yield c, nstate
        yield from late
        yield from weak

    # the review pass (starvation behind a NON-CODE trailing field):
    # after a fake closer with no further code-field opener every
    # closer yields a leaf, and a flat 128 died inside the fake
    # subtree for chains past ~60 dicts (the k=100 chain needs 203).
    # The scaling is CAPPED: an uncapped budget let the all-bare
    # array's DFS wander 16k leaves (77s at 2000 entries — the fold's
    # forced-path search needs 128 and stays at ~1s under the cap)
    budget = min(256, 128 + 2 * len(opener.findall(raw)))
    best: list = []  # [((keys - pairs, -pairs, first_len), doc)]
    frames: list = []

    def _enter(pos: int, parts: list[str], first_len: int,
               vals: list[str], state) -> None:
        nonlocal budget
        m = opener.search(raw, pos)
        if m is None:
            budget -= 1
            doc = "".join(parts) + raw[pos:]
            keys = _code_fields_decode(doc, opener)
            if keys is not None:
                # the review pass (the -tails tiebreak inverted on
                # tail-shaped FRAGMENTS): a value reading as a split
                # tail is evidence against its reading only when the
                # PREVIOUS field's value reads as the corresponding
                # HEAD (odd quotes — it ends mid-literal). A lone
                # tail (a hunk fragment ending inside a string that
                # holds a closing bracket, `send("}`) is a legitimate
                # value, and the old flat count flipped the winner to
                # the swallow reading, silently.
                # the review pass's second form: the fake reading's
                # MIDDLE value can swallow the next field's opener and
                # read even (adjacency missed it) — a tail PAIRS with
                # any preceding value whose innermost unclosed bracket
                # matches the tail's over-closed type (the head's `{`
                # closes with the tail's `}`; a fragment's `(` does
                # not pair with a `}` tail). vals carry the RAW values
                # — an escaped value's quotes are all `\"` and the
                # walk's escape rule would skip every one.
                pairs = 0
                for k in range(1, len(vals)):
                    t = _split_kind(vals[k])
                    if not t:
                        continue
                    for j in range(k - 1, -1, -1):
                        n_, _, unc_ = _walk_stack(vals[j])
                        if unc_ and n_ & 1 and {
                                "{": "}", "(": ")", "[": "]"}[unc_] == t:
                            # the head is ODD (ends mid-literal); a
                            # code fragment ending at a body brace
                            # (`if (c == '"') {`) is EVEN and never
                            # pairs
                            pairs += 1
                            break
                score = (keys - pairs, -pairs, first_len)
                if not best or score > best[0][0]:
                    best[:] = [(score, doc)]
            return
        if not parts:
            state = _initial_state(raw[:m.start()], _key(m))
        frames.append((pos, m.end(), parts, first_len, vals,
                       _ordered(m.end(), state)))

    _enter(0, [], 0, [], None)
    while frames and budget > 0:
        pos, start, parts, first_len, vals, it = frames[-1]
        nxt_c = next(it, None)
        if nxt_c is None:
            frames.pop()
            continue
        c, nstate = nxt_c
        value = raw[start:c.start()]
        inner = value.replace('\\"', '\x00').replace(
            '"', '\\"').replace('\x00', '\\"')
        _enter(c.start(), parts + [raw[pos:start], inner],
               first_len if parts else c.start() - start,
               vals + [value], nstate)
    return best[0][1] if best else first


def _split_kind(value: str) -> str:
    """The bracket type a value OVER-CLOSES read as the tail of a
    split code literal (the empty string when it does not): the value
    is ODD-quote and, read from its first quote (the tail's reading),
    closes a bracket at depth 0 — the closer of the construct whose
    head a previous field kept."""
    n, _, _ = _walk_stack(value, 0)
    if not n & 1:
        return ""
    k = 0
    size = len(value)
    while k < size and value[k] != '"':
        k += 2 if value[k] == "\\" else 1
    _, over, _ = _walk_stack(value, k + 1)
    return over[1] if over else ""


def _split_value(value: str) -> int:
    return 1 if _split_kind(value) else 0


def _walk_stack(value: str, k: int = 0):
    """(double quotes counted, the first bracket closed at depth 0 and
    its type or None, the INNERMOST bracket still open at the end or
    None) for ``value`` walked from ``k`` in CODE: double-quoted runs
    walked whole, same-line single-quoted spans skipped."""
    n = 0
    stack: list[str] = []
    over: "tuple[int, str] | None" = None
    size = len(value)
    while k < size:
        ch = value[k]
        if ch == "\\":
            k += 2
            continue
        if ch == '"':
            n += 1
            k += 1
            while k < size and value[k] != '"':
                k += 2 if value[k] == "\\" else 1
            if k < size:
                n += 1
                k += 1
            continue
        if ch == "'":
            j = k + 1
            while j < size and value[j] not in "'\n":
                j += 1
            if j < size and value[j] == "'":
                k = j + 1
                continue
        if ch in "([{":
            stack.append(ch)
        elif ch in ")]}":
            if stack:
                stack.pop()
            elif over is None:
                over = (k, ch)
        k += 1
    return n, over, (stack[-1] if stack else None)



_JSON_TOKEN = re.compile(
    r'\s*(?:"(?:[^"\\]|\\.)*"|-?(?:\d+(?:\.\d+)?(?:[eE][+-]?\d+)?'
    r'|Infinity)|true|false|null|NaN|[{}\[\],:])')
_GLUE_NEXT = {
    "value": ("comma", "colon", "close"),
    "close": ("comma", "close"),
    "open": ("value", "open", "close"),
    "comma": ("value", "open"),
    "colon": ("value", "open"),
}
_TOP_OPEN = re.compile(r"(?m)^[^\S\n]*\{")
_KEY_DECODER = json.JSONDecoder(strict=False)
_DEAD = object()


def _json_glue(glue: str) -> bool:
    """True when ``glue`` — the raw text between a code field's closing
    quote and the next code field's key — can sit between those two
    JSON tokens: JSON tokens only, each legal after the one before (no
    value straight after a value or a closing bracket: `1}"}, {` is the
    glue of a closer drawn inside code), ending where a key may start.
    The UNTRACKED form (no structure known): prose between two top-level
    objects fails it too, so the escaper only reorders on it."""
    after = "value"
    k = 0
    while True:
        m = _JSON_TOKEN.match(glue, k)
        if m is None:
            break
        ch = m.group().lstrip()[0]
        kind = ("open" if ch in "{[" else "close" if ch in "}]"
                else "comma" if ch == "," else "colon" if ch == ":"
                else "value")
        if kind not in _GLUE_NEXT[after]:
            return False
        after = kind
        k = m.end()
    return not glue[k:].strip() and after in ("comma", "open")


def _json_run(text: str, k: int, stack: tuple, expect: str):
    """Walk the JSON tokens of ``text`` from ``k``. ``stack`` holds the
    open containers — a frozenset of its keys per object, None per array
    — and ``expect`` what may come next: "key" ("key0": or the close, the
    object just opened), "colon", "value" ("value0": or the close, the
    array just opened), "end" (a comma or the close). Returns (stack,
    expect, k) at the end of ``text``, or right after the OUTERMOST
    container closes (stack empty); None where no JSON continues: a token
    out of place, non-JSON text, or a key its object already holds (json
    refuses duplicates; a premature closer mints them). Lexically a
    superset of json (any escape, leading zeros, any whitespace) and
    structurally exact: it refuses only what json refuses."""
    st = list(stack)
    while True:
        m = _JSON_TOKEN.match(text, k)
        if m is None:
            if text[k:].strip():
                return None
            return tuple(st), expect, len(text)
        k = m.end()
        tok = m.group().lstrip()
        ch = tok[0]
        if expect == "colon":
            if ch != ":":
                return None
            expect = "value"
            continue
        if expect in ("key", "key0") and ch == '"':
            try:
                name = _KEY_DECODER.decode(tok)
            except ValueError:
                return None
            if name in st[-1]:
                return None
            st[-1] = st[-1] | {name}
            expect = "colon"
            continue
        if expect in ("value", "value0"):
            if ch in "{[":
                st.append(frozenset() if ch == "{" else None)
                expect = "key0" if ch == "{" else "value0"
                continue
            if ch not in "}],:":
                expect = "end"
                continue
        if expect == "end" and ch == ",":
            expect = "key" if st[-1] is not None else "value"
            continue
        if ch == "}":
            ok = st[-1] is not None and expect in ("end", "key0")
        elif ch == "]":
            ok = st[-1] is None and expect in ("end", "value0")
        else:
            ok = False
        if not ok:
            return None
        st.pop()
        if not st:
            return (), "end", k
        expect = "end"


_GLUE_TRACK_MAX = 4096


def _glue_state(stack: tuple, glue: str, key: str):
    """The open containers at code field ``key`` after ``glue`` — the raw
    text from the previous code field's closing quote — from ``stack``
    (that field's object on top). _DEAD when no JSON reaches the key this
    way; None (tracking stops) when the glue closes the outermost object
    and a LATER top-level object can open in it under the verifier's
    multi-object rule (prose leads to it, not code punctuation, and it
    opens its own line)."""
    res = _json_run(glue, 0, stack, "end")
    if res is None:
        return _DEAD
    st, expect, k = res
    if st:
        if expect not in ("key", "key0") or st[-1] is None \
                or key in st[-1]:
            return _DEAD
        return st[:-1] + (st[-1] | {key},)
    if len(glue) > _GLUE_TRACK_MAX:
        # the review pass (perf cliff): a long chain's glue re-walked
        # per candidate closer went quadratic (54KB -> 7.2s); past the
        # cap the structure goes UNTRACKED (reordering only, the
        # pre-fold behavior) — the safe direction
        return None
    lead = glue[k:].lstrip()[:1]
    for t in _TOP_OPEN.finditer(glue, k):
        p = t.end() - 1
        if lead in tuple(",;)]}") and glue[k:p].strip():
            break
        r = _json_run(glue, p + 1, (frozenset(),), "key0")
        if r is not None and (not r[0] or (
                r[1] in ("key", "key0") and r[0][-1] is not None)):
            return None
    return _DEAD


def _initial_state(head: str, key: str):
    """The open containers at the FIRST code field ``key``, tracked from
    the first `{` of ``head`` (the text before the key): a verified
    leaf's first top-level object starts there — an earlier `{` that
    never decodes leaves an open bracket the verifier refuses. None
    (untracked) when JSON does not run from it to the key (prose
    braces, an earlier complete object)."""
    p = head.find("{")
    if p < 0:
        return None
    r = _json_run(head, p + 1, (frozenset(),), "key0")
    if r is None or not r[0] or r[1] not in ("key", "key0") \
            or r[0][-1] is None:
        return None
    st = r[0]
    return st[:-1] + (st[-1] | {key},)


def _code_fields_decode(doc: str, opener: "re.Pattern[str]") -> int | None:
    """RR40-15's verifier: the decoded key count (every object, every
    nesting level) when the document's top-level JSON objects decode
    with every code field's opener inside one of them — raw control
    characters tolerated (the escaper owns QUOTES; raw newlines are
    the repair tier's), duplicate keys refused (a model never repeats
    one; a premature closer mints them) — and no DANGLING closer in
    the text between/after them: a premature field closer ends its
    object early and leaves the object's real `}` unmatched there
    (`;\nint n = 2;"}`), while prose, a fence, or a second object stay
    balanced. None otherwise."""
    positions = [m.start() for m in opener.finditer(doc)]
    if not positions:
        return None
    n_keys = [0]

    def _pairs(pairs: list) -> dict:
        if len({k for k, _v in pairs}) != len(pairs):
            raise ValueError("duplicate key")
        n_keys[0] += len(pairs)
        return dict(pairs)

    decoder = json.JSONDecoder(strict=False, object_pairs_hook=_pairs)
    spans: list[tuple[int, int]] = []
    total = 0
    prev = 0
    i = 0
    while True:
        j = doc.find("{", i)
        if j == -1:
            break
        n_keys[0] = 0
        try:
            obj, end = decoder.raw_decode(doc, j)
        except ValueError:
            i = j + 1
            continue
        if not isinstance(obj, dict):
            i = end
            continue
        if _bracket_depth(doc, prev, j) is None:
            # a closer DANGLES before the span — a premature field
            # closer ended its object early and left the object's real
            # `}` unmatched (`;\\nint n = 2;"}`)
            return None
        # the review pass: the fold's two later-object rules (a
        # punctuation-led gap; an opener sharing its line with code)
        # and the net-positive gap refusal over-fired on GENUINE
        # multi-object responses the pre-fold code parsed — a
        # comma-joined `{"a": 1},\\n{...}`, a same-line `} {`, a
        # bracketed-prose preamble (`The mapping { old -> new\\n{...}`)
        # each lost the answer object. The minted-object shapes those
        # rules aimed at are carried by the SEARCH's structure
        # tracking and the score's split-pair penalty; the nesting
        # refusal below keeps the never-decoded-container case
        if spans and _bracket_depth(doc, prev, j) > 0 and _json_glue(
                doc[prev:j] + ","):
            # the span sits inside a bracket that never decoded AND
            # the gap between the spans is pure JSON tokens — the
            # top-level object failed (`{"changes": [` left open) and
            # its inner fragments decoded one by one: not top-level
            # objects. A PROSE gap (an unclosed prose brace before the
            # answer) has non-JSON text and stays allowed.
            return None
        spans.append((j, end))
        total += n_keys[0]
        prev = i = end
    if _bracket_depth(doc, prev, len(doc)) is None:
        return None
    k = 0
    for p in positions:
        while k < len(spans) and spans[k][1] <= p:
            k += 1
        if k == len(spans) or p < spans[k][0]:
            return None
    return total


def _bracket_depth(doc: str, a: int, b: int) -> int | None:
    """The net `{[` minus `}]` count of ``doc[a:b]``; None the moment a
    closer dangles (the count dips below zero)."""
    depth = 0
    for ch in doc[a:b]:
        if ch in "{[":
            depth += 1
        elif ch in "}]":
            depth -= 1
            if depth < 0:
                return None
    return depth


def _as_dict(data: object, warnings: list[str]) -> tuple[dict, list[str]]:
    if not isinstance(data, dict):
        warnings.append("parsed JSON is not an object")
        return {}, warnings
    _strip_snippet_echo(data, warnings)
    return data, warnings


_SNIPPET_ECHO_RE = re.compile(r"^\s{0,8}\d{1,6}\s*\|\s?(.*)$")


def _strip_snippet_echo(data: dict, warnings: list[str]) -> None:
    """F3 (s27): strip shattered-prompt snippet prefixes the model echoed.

    The shattered repair prompt renders its window as ``NNNNN | line``; a
    struggling model sometimes copies the FORMAT into resolved_text —
    sqlite-0113's garbage candidates carried '      497 |   #define ...'
    with content pulled from unrelated file regions. When a MAJORITY of
    lines carry the prefix, strip it from those lines (a legitimate
    resolution almost never numbers its lines; the majority rule guards
    the odd real coincidence). In-place on the parsed dict.
    """
    text = data.get("resolved_text")
    if not isinstance(text, str) or not text:
        return
    lines = text.split("\n")
    coded = sum(1 for ln in lines if _SNIPPET_ECHO_RE.match(ln))
    if len(lines) >= 2 and coded >= max(2, int(len(lines) * 0.6)):
        data["resolved_text"] = "\n".join(
            m.group(1) if (m := _SNIPPET_ECHO_RE.match(ln)) else ln
            for ln in lines
        )
        warnings.append(
            f"stripped shattered-snippet line prefixes from {coded}/{len(lines)} lines")


def parse_micro_json(raw: str) -> "dict | None":
    """RR-F-16: parse a micro-decision response (region replacements,
    repair edits, adjudication choices) as a JSON dict — tolerating the
    think/fence shapes a bare ``json.loads`` reads as unparseable.

    The guards mirror llm_openai's streaming early-termination laws
    (RR-F-14), adapted to FINAL responses:

    1. CLOSED ``<think>`` blocks strip in a loop; an UNCLOSED one means
       the whole answer is inside thinking — the response is garbage
       (None), never a guess.
    2. Strict ``json.loads`` on the stripped text first (the json_mode
       happy path — most responses are bare JSON).
    3. A fenced block, when present, IS the answer; dicts outside a
       fence are content (prose examples, merged code), so the bare
       balanced-object scan runs ONLY when there is no fence marker
       at all — taking the LAST object (answers follow the reasoning
       preamble).
    4. Non-dict results decline (every micro-decision caller expects
       an object with named fields).
    """
    if not isinstance(raw, str) or not raw.strip():
        return None
    stripped = raw
    while True:
        _start = stripped.find("<think>")
        if _start == -1:
            break
        _end = stripped.find("</think>", _start)
        if _end == -1:
            return None     # unclosed think — the answer never arrived
        stripped = (stripped[:_start]
                    + stripped[_end + len("</think>"):])
    try:
        data = json.loads(stripped)
        if isinstance(data, dict):
            return data
    except json.JSONDecodeError:
        pass
    fenced = _extract_fenced(stripped)
    if fenced is not None:
        try:
            data = json.loads(fenced)
            if isinstance(data, dict):
                return data
        except json.JSONDecodeError:
            pass
        return None      # a fence present but not JSON — its outside
        # dicts are content; no bare-scan fallback
    if "```" in stripped or "~~~" in stripped:
        return None      # an OPEN fence (either fence char) — same law,
        # no bare-scan
    for cand in reversed(_find_balanced_objects(stripped)):
        try:
            data = json.loads(cand)
            if isinstance(data, dict):
                return data
        except json.JSONDecodeError:
            continue
    return None


def fence_opens(line: str) -> "str | None":
    """The fence token a line opens with (`` ``` `` or ``~~~``), or None.

    The fence grammar — CommonMark §4.5's backtick and tilde runs — is
    stated HERE once: the opener by this function, the closer by
    :func:`fence_closes`; the fence readers (``_extract_fenced``,
    ``_iter_fenced_blocks``, llm_openai's streaming early-stop guard)
    call them instead of spelling the tests themselves. Spelled
    separately, the tilde fence was invisible to three of the four
    readers: a still-open ``~~~`` fence left the streaming guard's
    open-fence toggle false and the bare balanced-object scan ran over
    a still-writing reply.
    """
    stripped = line.strip()
    if stripped.startswith("```"):
        return "```"
    if stripped.startswith("~~~"):
        return "~~~"
    return None


def fence_run(line: str) -> str:
    """The full fence run a line opens with — four ticks for a four-tick
    opener — or ``""`` when the line opens no fence.

    ``fence_opens`` answers the three-character token whatever the
    opener's run. A caller that closes what a line opened carries this
    run instead: a closing fence is at least as long as the opener's.
    """
    token = fence_opens(line)
    if token is None:
        return ""
    stripped = line.strip()
    return stripped[:len(stripped) - len(stripped.lstrip(token[0]))]


def fence_closes(open_token: str, line: str) -> bool:
    """True if ``line`` closes the fence opened with ``open_token``.

    CommonMark §4.5's closing fence: a run of the SAME fence char at
    least as long as the opener's run, followed by nothing but spaces
    and tabs — a run carrying an info string is CONTENT, not a closer
    (accepting one truncated a merged document to its head fragment).
    ``open_token`` is the opener's FULL run: ``fence_opens`` returns the
    3-char token, so the caller passes ``fence_run`` of the opener line
    — a four-tick opener is not closed by a three-tick line. The
    candidate's own run is read from ``fence_run`` as well. The closer
    was spelled three ways that disagreed
    (a bare prefix test, an inline run-length test, a per-line parity
    count): one fence, three verdicts on the same reply.
    """
    stripped = line.strip()
    # the candidate's run, read where a line's run is spelled (fence_run):
    # none when the line opens no fence or opens the other fence's char
    run = fence_run(line)
    if not run or run[0] != open_token[0] or len(run) < len(open_token):
        return False
    return not stripped[len(run):].strip()


def fence_run_for(*cargo: str, minimum: int = 3) -> str:
    """The backtick run that fences ``cargo`` as one arm: one tick longer
    than the longest backtick run the cargo carries (``minimum`` at the
    floor), so every fence inside it is content under :func:`fence_closes`.

    For the arms a model copies its answer from — a merge's source.
    Rewriting the interior fences, as the prompt-side sanitizer does for
    arms that are only evidence for a verdict, would put the rewritten
    line in the copied answer, and the resolved file would ship it. The
    run grows instead; the cargo rides byte-identical.
    """
    longest = 0
    for text in cargo:
        run = best = 0
        for ch in text or "":
            run = run + 1 if ch == "`" else 0
            best = max(best, run)
        longest = max(longest, best)
    return "`" * max(minimum, longest + 1)


def _extract_fenced(raw: str) -> str | None:
    """Return the contents of the last ```json / ~~~json or bare fenced
    block, or None."""
    blocks: list[str] = []
    lines = raw.split("\n")
    i = 0
    n = len(lines)
    while i < n:
        line = lines[i]
        stripped = line.strip()
        tok = fence_opens(stripped)
        if tok:
            _open_token = fence_run(stripped)
            _open_run = len(_open_token)
            # RR39-80: a SINGLE-LINE fence pair (```json {... } ```)
            # carries its closer on the opener line — the multi-line
            # walk never found it and the extraction returned None.
            # Slice and search by the opener's OWN run, not the 3-char
            # token: on a wider pair the token arithmetic rides a tick
            # into the body (the opener's extra ticks and tag stay in
            # the content, and a shorter interior run closes it early).
            _tail = stripped[_open_run:]
            _close = _tail.find(_open_token)
            if _close != -1:
                # drop the language tag the opener carries
                # (```json {...} ``` -> the json word is not content)
                _body = re.sub(r"^[a-zA-Z0-9_+*-]*\s", "",
                               _tail[:_close])
                blocks.append(_body)
                i += 1
                continue
            # opening fence (```json / ~~~json or bare)
            buf: list[str] = []
            j = i + 1
            closed = False
            while j < n:
                # the closer law — same char, run >= the opener's, no
                # info string — lives in fence_closes beside fence_opens
                if fence_closes(_open_token, lines[j]):
                    closed = True
                    break
                buf.append(lines[j])
                j += 1
            if closed:
                blocks.append("\n".join(buf))
            i = j + 1
        else:
            i += 1
    return blocks[-1] if blocks else None


def _iter_fenced_blocks(raw: str):
    """Yield ``(lang, body, is_code_block)`` for every fenced block in ``raw``.

    ``lang`` is the fence info string (``json`` for `` ```json ``, ``""`` for a
    bare fence). ``body`` is the raw text between the fences. ``is_code_block``
    distinguishes the merged-code block (any non-``json`` fence) from the
    metadata JSON fence so the markdown-code layout can split the two.

    Supports BOTH backtick fences (`` ``` ``) and tilde fences (``~~~``) per
    CommonMark §4.5. A closing fence must use the SAME fence char as the opener
    and a run length ≥ the opener's — a tilde line never closes a backtick
    fence and vice versa.
    """
    lines = raw.split("\n")
    i = 0
    n = len(lines)
    while i < n:
        stripped = lines[i].strip()
        # Detect an opening fence: a run of backticks or tildes (≥3 chars)
        # — the grammar lives in fence_opens.
        tok = fence_opens(stripped)
        if tok is not None:
            # The opening fence's run length. Per CommonMark, a fence opened with
            # N chars is closed ONLY by a line whose run is N or longer AND uses
            # the SAME fence char — a shorter run inside the block is literal
            # content, and a different-char fence never closes it. Without the
            # length guard, a merged-code block containing a ``` line
            # (Markdown/docs/config files, a code-comment with triple-backticks)
            # was prematurely closed and the block truncated to the fragment
            # after the inner fence (silent data loss).
            # the opener's run, read where a line's run is spelled
            open_run = fence_run(stripped)
            # info string = everything after the opening fence
            info = stripped[len(open_run):].strip()
            buf: list[str] = []
            j = i + 1
            closed = False
            while j < n:
                # The closer law — SAME char, run >= the opener's, no info
                # string after it (RR37-58: a run carrying an info string,
                # ` ```js ` INSIDE the block, is CONTENT) — lives in
                # fence_closes beside fence_opens.
                if fence_closes(open_run, lines[j]):
                    closed = True
                    break
                buf.append(lines[j])
                j += 1
            if closed:
                yield info, "\n".join(buf), True
                i = j + 1
                continue
            # Unterminated fence: the response was CUT before the closer.
            # Zenodo-0079 (EXTEND-82): the half-block flowed through as
            # resolved_text, spliced against the following context, and
            # died as "unmatched ')'" — burning the retry budget as a
            # syntax failure instead of retrying a truncated response.
            # Yield the fragment UNGRADED so extractors can refuse it.
            yield info, "\n".join(buf), False
            i = j + 1
        else:
            i += 1


def _extract_markdown_code_block(raw: str) -> str | None:
    """Return the body of the FIRST non-JSON fenced code block, or None.

    Under the markdown-code output layout the model emits the merged code as a
    raw fenced block (e.g. `` ```python `` ... `` ``` ``) followed by a small
    ```json metadata object. This returns the code block's contents verbatim —
    no unescaping (that's the whole point of the layout: avoid JSON-escaping
    code with embedded quotes / newlines). A ``json``-tagged fence is treated
    as the metadata block, not the code; a bare `` ``` `` fence counts as code
    (the model may not know the language). Returns ``None`` when no suitable
    block exists so the caller can fall back to the legacy JSON parse.

    Takes the FIRST non-json block (not the last): the merged code leads, the
    metadata follows. When the code itself contains a ```` ``` ```` line (a
    Markdown/docs/config file being merged) and the model didn't use a longer
    outer fence, the CommonMark fence matcher splits the block into fragments —
    the FIRST fragment is the real merged code's head, while the LAST is just
    the trailing fragment after an inner fence (which silently truncated the
    resolved text).
    """
    blocks = list(_iter_fenced_blocks(raw))
    # RR20-16: when the TARGET FILE is itself JSON (package.json,
    # tsconfig.json, ...), the model tags the CODE fence ```json too.
    # A json fence is the METADATA block only when a non-json code
    # fence accompanies it; when every fence is json-tagged, the FIRST
    # is the resolved document and the second (if any) the metadata.
    has_non_json = any(
        not info.lower().startswith("json") for info, _, _ in blocks)
    for info, body, closed in blocks:
        is_json = info.lower().startswith("json")
        if is_json and has_non_json:
            continue
        if is_json and _looks_like_resolution_payload(body):
            # RR20-16 calibration: a json-only response whose block
            # carries the PAYLOAD shape ({"resolved_text": ...}) is the
            # legacy JSON contract — the model ignored the layout and
            # answered in the old format. Decline so the caller's JSON
            # fallback parses the payload (taking this block as code
            # would hand the model the raw envelope as resolved_text).
            continue
        # An UNTERMINATED code fence is a truncated response — refuse it
        # (None falls back to the JSON parse, which will classify the
        # response parse_failed/truncated: retryable, never a half-block
        # merge).
        if not closed:
            return None
        return body
    return None


def _looks_like_resolution_payload(body: str) -> bool:
    """True when a fenced block's content is the legacy resolution
    payload (a JSON object carrying ``resolved_text``) rather than a
    resolved JSON document (package.json and friends never key their
    identity on it)."""
    try:
        data = json.loads(body)
    except ValueError:
        return False
    return isinstance(data, dict) and "resolved_text" in data


#: The metadata keys the markdown-code layout's contract defines. The
#: balanced-object scan accepts an object only when it carries at least one
#: of these keys — an arbitrary dict-literal from the CODE body (a config
#: default, a constant in the merged source) is not metadata.
_METADATA_KEYS = frozenset({
    "needs_human", "explanation", "merge_analysis", "current_side_intent",
    "replayed_commit_intent", "preserved_current_side",
    "preserved_replayed_commit_side", "self_reported_confidence",
})


def _is_metadata_like(data: object) -> bool:
    return isinstance(data, dict) and bool(
        _METADATA_KEYS & set(data))


def _parse_markdown_metadata(raw: str) -> dict | None:
    """Return the metadata dict from the markdown-code layout's JSON fence.

    The model emits a small ```json object (``needs_human``, ``explanation``,
    intent arrays) after the code block. This finds the last ```json fence and
    parses it tolerantly (reusing the repair + balanced-object scan). Returns
    ``None`` when no JSON fence / object is found. Bare top-level JSON (no
    fence) is also accepted so a terse model still parses.

    s27-82 (tenth-pass follow-up B1/B3): the balanced-object scan previously
    ran over the WHOLE response — a dict-literal INSIDE the merged code (a
    config default, a ``REJECTION = {...}`` constant) was parsed as metadata,
    fabricating a refusal from the code's own content; and a TRUNCATED
    ```json fence was "repaired" into metadata despite never closing. Now:
    objects are scanned only AFTER the last code fence, only CLOSED fences
    qualify, and an accepted object must carry at least one contract key.
    """
    json_blocks: list[str] = []
    last_fence_end = 0
    search_from = 0
    for info, body, closed in _iter_fenced_blocks(raw):
        pos = raw.find(body, search_from)
        if pos < 0:
            continue
        search_from = pos + len(body)
        if info.lower().startswith("json") and closed:
            json_blocks.append(body)
        last_fence_end = max(last_fence_end, search_from)
    candidates: list[str] = []
    if json_blocks:
        candidates.append(json_blocks[-1])
    # Bare top-level objects (a model that emitted the metadata without a
    # fence) — scanned only in the text AFTER the last code fence: an object
    # inside the CODE body is code content, not metadata.
    tail = raw[last_fence_end:]
    candidates.extend(_find_balanced_objects(tail))
    for cand in candidates:
        data, ok = _try_json(cand)
        if not ok:
            data, ok = _try_repair(cand)
        if ok and _is_metadata_like(data):
            return data
    return None


def _last_balanced_object(text: str) -> tuple[object, bool]:
    """Parse the LAST balanced top-level ``{...}`` object in ``text``.

    The prose-wrapped tier's primitive (s27-82): the documented contract is
    "chain-of-thought prose followed by JSON — prefer the last one", which
    the whole-response json-repair tier was shadowing.
    """
    try:
        objects = _find_balanced_objects(text)
    except Exception:  # noqa: BLE001 — scanner must not raise
        return None, False
    for cand in reversed(objects):
        data, ok = _try_json(cand)
        if ok:
            return data, True
    return None, False


def _find_balanced_objects(text: str) -> list[str]:
    """Return every top-level balanced ``{...}`` substring.

    Braces inside JSON string literals (double-quoted) are ignored so that
    values like ``"f'hi {name}'"`` do not break scanning. Single quotes are
    *not* treated as string delimiters — they appear in prose apostrophes
    (``I'll``) and Python f-strings inside values, and honoring them would
    swallow real JSON.
    """
    objects: list[str] = []
    depth = 0
    start = -1
    in_str = False
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if in_str:
            if ch == "\\":
                i += 2  # skip escaped char
                continue
            if ch == '"':
                in_str = False
            i += 1
            continue
        if ch == '"':
            in_str = True
            i += 1
            continue
        if ch == "{":
            if depth == 0:
                start = i
            depth += 1
        elif ch == "}":
            if depth > 0:
                depth -= 1
                if depth == 0 and start != -1:
                    objects.append(text[start : i + 1])
                    start = -1
        i += 1
    return objects
