"""Diagnostic text parsing: python literal/pystring diagnostics, gcc fixit text, failure-message classification (RF-811).

Moved VERBATIM from orchestrator.py (byte-identical
bodies; the 2,000,000-byte tracked-file cap forced the split).
Extraction only — no behavior, contract, or journaling change.
The names stay re-importable from capybase.orchestrator (the
compatibility surface for the test suite's imports and the
monkeypatch seams that resolve through orchestrator's globals).
"""

from __future__ import annotations

import bisect

from capybase.context_builder import _parse_failure_line
import re

def _normalize_failure_message(message: "str | None") -> str:
    """Normalize a hard-failure message for the no-progress signature (Fix C).

    Strips volatile line/column numbers so the SAME error at a shifted location
    still counts as "no progress" (the model moved the bug but didn't fix it).
    Preserves symbol names, error kinds, and diagnostic codes — so a genuinely
    different error (different symbol, different failure class) still registers
    as a changed signature. Example:
      "line 142: function 'foo' defined more than once (at lines 142, 160)"
      → "line N: function 'foo' defined more than once (at lines N, N)"
    """
    # RR40-24: a None message (a failure object with the field unset)
    # reached re.sub as TypeError — the crash converted an ordinary
    # validation failure into a process crash.
    if not message:
        return ""
    return re.sub(r"\b\d+\b", "N", str(message))

def _error_class(message: str) -> str:
    """P5 (sprint-23 batch E): extract the error class from a failure message.

    The no-progress guard fires when the signature is identical across
    retries. But "missing symbol X" → "type mismatch on X" is genuine
    progress (the symbol was found; its type is now wrong). Including
    the error class in the signature distinguishes these:
      syntax vs semantic vs type vs symbol vs marker vs build
    """
    # RR40-24 (review): a truthy NON-str message (int/tuple/dict) crashed
    # on .lower() — the same validation-failure-becomes-crash class
    msg = str(message or "").lower()
    if any(k in msg for k in ("syntax", "parse", "expected", "unterminated")):
        return "syntax"
    if any(k in msg for k in ("type", "pointer", "cast", "convert")):
        return "type"
    if any(k in msg for k in ("undeclared", "not found", "unresolved",
                              "unknown", "missing")):
        return "symbol"
    if any(k in msg for k in ("defined multiple", "duplicate", "redefin")):
        return "duplicate"
    if any(k in msg for k in ("marker", "conflict")):
        return "marker"
    if any(k in msg for k in ("build", "make", "cmake")):
        return "build"
    return "other"

def _whitespace_equal(a: str, b: str) -> bool:
    """S28-259.2 (anti-reroll v2): True when two texts differ only in
    whitespace — a whitespace-only resubmission is a reroll by any
    honest definition (0113's pilot session: a -8/+0 blank-only
    'repair' that passed the fragment validators and wasted the rescue
    + the gate round)."""
    return " ".join((a or "").split()) == " ".join((b or "").split())

_TA_SYMBOL_PATTERNS = (
    "no member named",
    "no matching function for call to",
    "' does not name a type",
    "use of undeclared identifier",
    "unknown type name",
    # S28-304(b) (the 0126/0128 measurement): gcc's phrasing for the same
    # class — clang's "use of undeclared identifier" was covered, gcc's
    # was not, and the era cascade's round-1 errors are exactly this
    # shape (`'cache' was not declared in this scope`). The rung is
    # flag-gated and its replayed-splice revalidation guards the net.
    "was not declared in this scope",
)

def _python_find_mismatched_closer_line(text: str) -> "tuple[int, int] | None":
    """(line_1based, col_0based) of the first ')' closing while a '[' is
    pending — the mismatched-closer diagnostic's family — or None.

    M12-1/S30-14 (the sklearn-0005 live finding): the diagnostic's line
    number is computed against the FAILING CANDIDATE's validation splice,
    but the repair rung applies it to the CURRENT assembly — different
    buffers, different line numbers (sklearn-0054/0005's beam-time
    assembly had a BLANK line at the named 1936). The line number cannot
    be trusted across buffers; THIS scan finds the true mismatch in the
    buffer being repaired. String/comment/triple-quote aware; a text
    that ends inside an unterminated string scans unreliably — None
    (that class belongs to the string arms, not the closer).
    """
    _expect = {"(": ")", "[": "]", "{": "}"}
    stack: list[str] = []   # the expected closer for each open bracket
    in_str = ""
    in_triple = ""
    i, n = 0, len(text)
    line, col = 1, 0
    while i < n:
        ch = text[i]
        if ch == "\n":
            line += 1
            col = 0
            i += 1
            continue
        if in_triple:
            if text.startswith(in_triple, i):
                i += 3
                col += 3
                in_triple = ""
                continue
            i += 1
            col += 1
            continue
        if in_str:
            if ch == "\\":
                if text[i + 1: i + 2] == "\n":
                    # the escaped newline of a line-continued string:
                    # a line boundary like any other
                    line += 1
                    col = 0
                else:
                    col += 2
                i += 2
                continue
            if ch == in_str:
                in_str = ""
            i += 1
            col += 1
            continue
        if ch in ("'", '"'):
            _trip = ch * 3
            if text.startswith(_trip, i):
                in_triple = _trip
                i += 3
                col += 3
                continue
            in_str = ch
            i += 1
            col += 1
            continue
        if ch == "#":
            while i < n and text[i] != "\n":
                i += 1
            continue
        if ch in _expect:
            stack.append(_expect[ch])
        elif ch in ")]}":
            if stack and stack[-1] == ch:
                stack.pop()
            else:
                _pending = stack[-1] if stack else ""
                if ch == ")" and _pending == "]":
                    return line, col
                # a different mismatch family (or an empty stack):
                # not this rung's shape — decline rather than guess.
                return None
        i += 1
        col += 1
    return None

def _python_seam_delimiter_variants(
        text: str, err_line_1based: int, window: int = 60) -> "list[str]":
    """The buffer-level seam-delimiter repair candidates (S30-20).

    M12-1's registered mechanism: a conflict boundary cut a docstring's
    delimiter — a region's resolution dropped the OPENER (the S30-19
    fragment probe's mirror, applied to the ASSEMBLY), so downstream
    prose reads as code (the bracket-at-prose cascade). The repair:
    insert a standalone triple-quote line (indent-matched) at each
    line in a bounded window above the first syntax error — NEAREST
    first (the seam is usually just above the prose) — and let the
    parse decide. Only parse-clean candidates return; the gate
    re-verifies downstream. The parse is the honesty bound: string
    content is arbitrary, so a wrong insertion either fails to parse
    or changes nothing the gate accepted before; an own defect
    elsewhere in the buffer keeps every candidate failing."""
    import ast as _ast_sd
    lines = text.split("\n")
    if not (1 <= err_line_1based <= len(lines)):
        return []
    out: list[str] = []
    _dq = chr(34) * 3
    _sq = chr(39) * 3
    lo = max(1, err_line_1based - window)
    for ln_no in range(err_line_1based - 1, lo - 1, -1):
        src = lines[ln_no - 1]
        indent = (src[:len(src) - len(src.lstrip())]
                  if src.strip() else "")
        for q in (_dq, _sq):
            cand_lines = list(lines)
            cand_lines.insert(ln_no - 1, indent + q)
            cand = "\n".join(cand_lines)
            try:
                _ast_sd.parse(cand)
            except SyntaxError:
                continue
            if cand != text:
                out.append(cand)
        if len(out) >= 4:
            break
    return out

def _python_find_unterminated_string_line(text: str) -> "tuple[int, str] | None":
    """(line_1based, quote_char) of the first physical line that opens a
    non-triple string and ends the line unclosed, or None.

    M12-1/S30-15 (sklearn-0028's family): python's ``unterminated string
    literal (detected at line N)`` points at the line where the PARSER
    gave up — often far below the opener. The line-number trust rule
    applies from the start: scan the buffer under repair, ignore the
    diagnostic's number. Triple-quote states consume their line
    wholesale (that family is the pystring arm's); escapes and comments
    are honored. A text whose string state persists across lines
    returns at the FIRST offending line (the parse arbitrates the
    variants downstream).
    """
    lines = text.split("\n")
    in_triple = ""
    for idx, line in enumerate(lines, 1):
        i = 0
        resume_triple = in_triple
        in_triple = ""
        # S30-15b: resume mid-line after a triple CLOSES (``x = """a"""
        # + "oops``) — the v1 whole-line skip missed a same-line
        # unterminated string after the closer.
        if resume_triple:
            while i <= len(line) - 3:
                if line.startswith(resume_triple, i):
                    i += 3
                    break
                i += 1
            else:
                in_triple = resume_triple  # still open; next line
                continue
        in_str = ""
        while i < len(line):
            ch = line[i]
            if in_str:
                if ch == "\\":
                    i += 2
                    continue
                if ch == in_str:
                    in_str = ""
                i += 1
                continue
            if ch == "#":
                break
            if ch in ("'", '"'):
                trip = ch * 3
                if line.startswith(trip, i):
                    close = line.find(trip, i + 3)
                    if close != -1:
                        i = close + 3
                        continue
                    in_triple = trip
                    i = len(line)
                    continue
                in_str = ch
            i += 1
        if in_str:
            return idx, in_str
    return None

def _python_unterminated_string_variants(
        text: str, line_1based: int, quote: str) -> "list[str]":
    """The bounded candidate repairs for an unterminated single-quoted
    string (the close-at-EOL reading first, then the
    string-continues-on-the-next-line reading); the parse decides."""
    lines = text.split("\n")
    idx = line_1based - 1
    if not (0 <= idx < len(lines)):
        return []
    variants: list[str] = []

    def _with(idx2: int, new_line: str) -> str:
        new_lines = list(lines)
        new_lines[idx2] = new_line
        return "\n".join(new_lines)

    # reading 1: the string should have closed at end of line
    variants.append(_with(idx, lines[idx] + quote))
    # reading 2: the string continues — the NEXT line's content joins it,
    # so it opens with the same quote after its indentation
    if idx + 1 < len(lines):
        nxt = lines[idx + 1]
        stripped = nxt.lstrip()
        indent = len(nxt) - len(stripped)
        variants.append(_with(idx + 1, nxt[:indent] + quote + stripped))
    seen: set[str] = set()
    return [v for v in variants if v != text
            and not (v in seen or seen.add(v))]

def _python_mismatch_closer_variants(
        text: str, line_1based: int) -> "list[str]":
    """The bounded candidate repairs for a mismatched-closer diagnostic
    (M12-1/S30-13 — the sklearn-0005 cross-line investigation).

    python's "closing X does not match opening Y" admits TWO readings at
    the closer's line: (a) the closer is WRONG (the Y-block should close
    here — flip it), or (b) the closer is RIGHT and Y should have closed
    EARLIER (insert Y's closer just before it). The in-line mismatch
    case takes the flip; the cross-line case (the line's own tokens
    balance — the opener lives upstream) takes BOTH. The parse decides:
    the rung gate-verifies each variant; a wrong one just declines.
    Returns the deduped, non-identical candidate texts, in try-order
    (the insert first for the cross-line case — closing the pending
    block before a correct closer is the more common merge-splice
    shape)."""
    _openers = {"(": ")", "[": "]", "{": "}"}
    _closers = {v: k for k, v in _openers.items()}
    lines = text.split("\n")
    idx = line_1based - 1
    if not (0 <= idx < len(lines)):
        return []
    line = lines[idx]
    variants: list[str] = []

    def _with_line(new_line: str) -> str:
        new_lines = list(lines)
        new_lines[idx] = new_line
        return "\n".join(new_lines)

    # string/comment-aware scan: collect the closer positions that are
    # REAL code (not inside a string or a trailing comment — the S30-13b
    # probe showed rfind(")") landing inside `# note)`, editing the
    # comment while the pending '[' stayed open), and flag the first
    # closer that mismatches its stack top.
    stack: list[str] = []
    in_str = ""
    esc = False
    mismatch_pos = None
    real_paren_closers: list[int] = []
    for i, ch in enumerate(line):
        if esc:
            esc = False
            continue
        if ch == "\\":
            esc = True
            continue
        if in_str:
            if ch == in_str:
                in_str = ""
            continue
        if ch in ("'", '"'):
            in_str = ch
            continue
        if ch == "#":
            break  # trailing comment: nothing after is code
        if ch in _openers:
            stack.append(_openers[ch])
        elif ch in _closers:
            if ch == ")":
                # the diagnostic family names a closing PAREN — the
                # cross-line target is a paren closer only (a balanced
                # line with just ']'/'}' never becomes a variant).
                real_paren_closers.append(i)
            if not stack or stack[-1] != ch:
                mismatch_pos = i
                break
            stack.pop()
    if mismatch_pos is not None:
        # in-line: the closer at mismatch_pos doesn't match its opener —
        # flip it to the pending opener's closer (the stack holds the
        # EXPECTED closer directly).
        _expected = stack[-1] if stack else "]"
        variants.append(_with_line(
            line[:mismatch_pos] + _expected
            + line[mismatch_pos + 1:]))
        # ...or the pending block should have closed just before it.
        variants.append(_with_line(
            line[:mismatch_pos] + _expected
            + line[mismatch_pos:]))
    elif real_paren_closers:
        # cross-line: the diagnostic's opener lives upstream; the LAST
        # REAL paren closer is the reported one. Insert the expected
        # square closer AFTER it FIRST (the common splice shape: a
        # multi-line [...] block closed one token late — the closer
        # itself correctly ends its own call), then the flip.
        pos = real_paren_closers[-1]
        variants.append(_with_line(line[:pos + 1] + "]" + line[pos + 1:]))
        variants.append(_with_line(
            line[:pos] + "]" + line[pos + 1:]))
    seen: set[str] = set()
    return [v for v in variants if v != text and not (v in seen or seen.add(v))]

def _python_mismatch_closer_fix(
        text: str, line_1based: int, expected_closer: str = "]") -> str | None:
    """S28-365 D2a: the mismatched-closer repair, single-variant legacy
    form — no rung calls it from src/ (the variant form above is the
    rung's own derivation and journals through its rung); this one is
    kept for the S28 pins."""
    _openers = {"(": ")", "[": "]", "{": "}"}
    _closers = {v: k for k, v in _openers.items()}
    lines = text.split("\n")
    idx = line_1based - 1
    if not (0 <= idx < len(lines)):
        return None
    line = lines[idx]
    stack: list[str] = []
    in_str = ""
    esc = False
    mismatch_pos = None
    for i, ch in enumerate(line):
        if esc:
            esc = False
            continue
        if ch == "\\":
            esc = True
            continue
        if in_str:
            if ch == in_str:
                in_str = ""
            continue
        if ch in ("'", '"'):
            in_str = ch
            continue
        if ch in _openers:
            stack.append(_openers[ch])
        elif ch in _closers:
            if not stack or stack[-1] != ch:
                mismatch_pos = i
                break
            stack.pop()
    if mismatch_pos is None:
        # no in-line mismatch: the cross-line case — the diagnostic names
        # the opener, so the line's LAST closer is the mismatched one
        pos = line.rfind(")" if expected_closer == "]" else "")
        if pos < 0:
            return None
        mismatch_pos = pos
    new_lines = list(lines)
    new_lines[idx] = (line[:mismatch_pos] + expected_closer
                      + line[mismatch_pos + 1:])
    new = "\n".join(new_lines)
    return new if new != text else None

def _python_triple_quote_fix(text: str, detect_line_1based: int) -> str | None:
    """S28-365 D2b: the unterminated triple-quote repair.

    python's diagnostic: unterminated triple-quoted string literal
    (detected at line N) — the splice lost the literal's closer. Find
    the LAST triple-single or triple-double opener strictly before the
    detection line (rightmost occurrence — the literal still open at N)
    and splice the matching closer at the END of the line before N.
    Returns the new text, or None: no opener was found, the detection
    line is the first, or it lies beyond the buffer."""
    lines = text.split("\n")
    det = detect_line_1based - 1
    if det <= 0 or det > len(lines):
        return None
    best = None  # (line_idx, col, quote)
    for i in range(min(det, len(lines)) - 1, -1, -1):
        for q in ("'''", '"""'):
            col = lines[i].find(q)
            if col != -1 and (best is None or (i, col) > (best[0], best[1])):
                best = (i, col, q)
        if best is not None and best[0] != i:
            break  # found on a strictly-earlier line: the nearest opener
    if best is None:
        return None
    new_lines = list(lines)
    # RR40-26: the closer splices after the line's CODE, before its
    # terminator — `lines[det-1] + '"""'` glued the closer onto the
    # carriage return (`    return 1\r"""`) in a CRLF file.
    _line = lines[det - 1]
    _crlf = _line.endswith("\r")
    new_lines[det - 1] = (
        (_line[:-1] if _crlf else _line) + best[2] + ("\r" if _crlf else ""))
    new = "\n".join(new_lines)
    return new if new != text else None

def _failure_in_file(message: str, path: str) -> bool:
    """TRIAL-R41 fix 5: does the diagnostic sit in ``path`` itself? The
    first ``file:line:col`` location decides (gcc's leading one, or
    rustc's ``--> file:line:col``), by file NAME — a header sharing the
    conflict file's stem is another file (an injection into wal.c cannot
    repair wal.h:137). No location: True (the caller's own business)."""
    from pathlib import PurePath as _PP
    m = re.search(r"(?:^|-->\s*)(\S+?):\d+:\d+", message or "", re.MULTILINE)
    if m is None:
        return True
    return _PP(m.group(1)).name == _PP(path).name


def _type_diagnostic_symbols(messages: str) -> set:
    """Symbols the compiler names as an unknown TYPE — no function
    prototype can supply one (sqlite-0080's C1b misfire)."""
    text = (messages or "").replace("\u2018", "'").replace("\u2019", "'")
    return set(re.findall(r"unknown type name '?(\w+)", text)) | set(
        re.findall(r"'(\w+)' does not name a type", text))


def _failures_shape_is_type_only(failures) -> bool:
    """S28-365 D3: True when the FIRST absent-symbol message in the round
    is the TYPE shape ("does not name a type") — the deletion rung's
    territory. The era rotation puts different symbols (with different
    shapes) in one list; the histogram showed each symbol maps to exactly
    one shape, so the FIRST-named symbol's shape is the round's routing
    fact (the symbol the rungs would act on). Quote-normalized (the
    S28-327 lesson)."""
    _type_re = re.compile(
        r"['\u2018](\w+)['\u2019] does not name a type")
    _other_res = (
        # gcc QUOTES the symbol: 'cache' was not declared in this scope
        re.compile(r"\b(\w+)['\u2019]? was not declared in this scope"),
        re.compile(r"['\u2018](\w+)['\u2019] is not a member of"),
        re.compile(r"no member named ['\u2018]?(\w+)"),
        re.compile(r"use of undeclared identifier ['\u2018]?(\w+)"),
        re.compile(r"unknown type name ['\u2018]?(\w+)"),
    )
    for f in failures:
        msg = (getattr(f, "message", "") or "").replace(
            "\u2018", "'").replace("\u2019", "'")
        if _type_re.search(msg):
            return True
        if any(r.search(msg) for r in _other_res):
            return False
    return False

def _failures_name_compiler_absent_member(failures):
    """S28-268/v2 (the trial35 correction): the first member symbol the
    failures name as ABSENT ON ITS TYPE — the COMPILER's word is the
    proof, and the previous tree-grep gate was the wrong predicate: it
    grepped the tree CONTAINING THE BROKEN FILE UNDER REPAIR, so the
    member string always matched and the trigger declined its own
    target class (redis-0032 never fired). Returns (symbol, suggestion)
    — suggestion is gcc's "did you mean 'N'" rename hint when present —
    or (None, None)."""
    seen: list[tuple[str, str]] = []
    for f in failures:
        # S28-327: gcc's in-tree diagnostics quote with U+2018/U+2019 —
        # normalize before the pattern gate, whose `' does not name a
        # type` entry is ASCII-quoted (the same normalization the header
        # cap's dup-marker check applies). Without it the does-not-name
        # class never matched real tree-build output and the whole
        # trigger family starved on the era files.
        msg = (getattr(f, "message", "") or "")
        msg = msg.replace("\u2018", "'").replace("\u2019", "'")
        if not any(pat in msg for pat in _TA_SYMBOL_PATTERNS):
            continue
        m = (re.search(r"named\s+[\u2018']([A-Za-z_]\w*)", msg)
             or re.search(r"call to\s+[\u2018']([\w:]+)", msg)
             or re.search(r"[\u2018']([A-Za-z_]\w*)[\u2019']? does not name", msg)
             or re.search(r"[\u2018']([A-Za-z_]\w*)[\u2019']? was not declared", msg))
        if not m:
            continue
        sym = m.group(1).split("::")[-1]
        if len(sym) < 4 or any(sym == s for s, _ in seen):
            continue
        sug_m = re.search(r"did you mean\s+[\u2018']([A-Za-z_]\w*)[\u2019']?", msg)
        seen.append((sym, sug_m.group(1) if sug_m else ""))
    return (seen[0] if seen else (None, None))

def _exptok_variants(failures) -> list[tuple[str, int, int, str]]:
    """S28-303/S29-113: gcc's expected-token diagnostics -> insert plans.

    Parses the FIRST failure naming `error: expected 'TOK'` (ASCII or
    typographic quotes) with TOK in the rung's splicable set, and returns
    (variant, line0, col0, token) tuples in try order:

    - ``reported_pos`` — the diagnostic's own line:col (the S28-303
      behavior, kept first);
    - ``prev_line_tail`` — append the token at the END of the PREVIOUS
      line, added only when the tail reads `after struct definition` or
      `at end of member declaration`: those phrasings mean the previous
      line lacks the token (gcc points one line past the definition),
      and the reported-pos insert parses without ever clearing the gate
      (0063's trace: the error walked 328 -> 329 -> 330 while every
      insert landed at the reported column). The caller gates each
      variant and the pass wins; declines journal the variant.

    Returns [] when no failure carries a covered expected-token shape.
    """
    for _f in failures:
        _m = re.search(
            r":(\d+):(\d+): error: expected "
            r"[\u2018']([^'\u2019]+)[\u2019'](.*)",
            getattr(_f, "message", "") or "")
        if (_m and _m.group(3) in (";", ",", ")", "]", "}", ">")):
            line0 = int(_m.group(1)) - 1
            col0 = int(_m.group(2)) - 1
            tok = _m.group(3)
            tail = (_m.group(4) or "").strip()
            variants = [("reported_pos", line0, col0, tok)]
            if (tok == ";" and tail.startswith(
                    ("after struct definition",
                     "at end of member declaration"))):
                variants.append(("prev_line_tail", line0 - 1, -1, ";"))
            return variants
    return []

def _try_boundary_glue(text: str) -> str | None:
    """S28-259/260 (the boundary-glue arm): the cross-unit docstring-seam
    deterministic repair.

    0052's concrete shape: adjacent units make OPPOSITE string-state
    assumptions at their boundary — one emits docstring-body content
    (its region sits inside the class docstring), the next RE-OPENS
    with ``\"\"\"`` (correct only after a CLOSED docstring). The
    assembled near-miss file fails py_compile while the string-scanner
    sees no imbalance, so the pystring closer declines. This arm tries
    the two mechanical glue variants at the tokenizer's detected line
    and lets py_compile judge:

    * **delete the stray opener**: strip the triple-quote tokens from
      the detected line (the fragment's `\"\"\"` that duplicates the
      still-open docstring — 0052's line 172);
    * **insert a closer** before the detected line (the mirror case:
      the predecessor left the string open).

    Both variants failing is the S28-242 truncated-tail cascade — the
    arm declines rather than looping. Returns the repaired text or
    None. Compile-judged end to end; zero model requests.
    """
    from capybase.verification import _py_compile_clean

    def _compiles(t: str) -> bool:
        # a timed-out probe is no evidence of a clean compile — the
        # input and every variant are judged by a compile that decided
        return _py_compile_clean(t)

    if _compiles(text):
        return None  # nothing to fix
    # the error line: compile() directly — the SyntaxError object carries
    # .lineno even when _compile_python's rendered message does not
    # (S28-259's reconstruction: 'invalid syntax' with no line info)
    detected = None
    try:
        compile(text, "<assembled>", "exec")
    except SyntaxError as _se:
        detected = _se.lineno
    except (ValueError, TypeError):
        return None
    if not detected:
        return None
    lines = text.split("\n")
    if not (1 <= detected <= len(lines)):
        return None
    idx = detected - 1
    line = lines[idx]
    # variant A: delete the stray triple-quote opener(s) on the line
    if '"""' in line or "'''" in line:
        candidate = "\n".join(
            lines[:idx] + [line.replace('"""', "").replace("'''", "")]
            + lines[idx + 1:])
        if candidate != text and _compiles(candidate):
            return candidate
    # variant B: insert a closer before the detected line. RR40-25:
    # BOTH closers (only the open literal's own closer can compile — a
    # foreign one is just more string content), and the inserted cell
    # rides the convention of the line it precedes (cells keep their
    # own \r; a bare '"""' cell was an LF line inside a CRLF file).
    # the line it precedes speaks the convention; an UNTERMINATED last
    # line (or the phantom "" after a final newline) carries none — the
    # previous line, then the file, decide
    _ref = lines[idx] if lines[idx].endswith("\r") or idx == 0 \
        or idx < len(lines) - 1 else lines[idx - 1]
    _eol = "\r" if _ref.endswith("\r") else ""
    for _closer in ('"""', "'''"):
        candidate = "\n".join(lines[:idx] + [_closer + _eol] + lines[idx:])
        if candidate != text and _compiles(candidate):
            return candidate
    return None

def _hard_failure_signature(failures) -> frozenset:
    """A multiset signature of a candidate's hard failures for the no-progress
    guard (Fix C). Returns ``frozenset(Counter(...).items())`` — a hashable
    multiset of ``(validator, normalized_message)`` tuples that preserves error
    counts, so:

    * the SAME error at a shifted line → identical signature → "no progress";
    * a DIFFERENT symbol/error → different signature → progress/exploring;
    * one error fixed, three remain → different (smaller-count) signature → progress.

    Keys on failure shape, not candidate hashes, so it catches the empty-output
    transport loop (random UUIDs defeat the hash backstops; the content-hash
    checks are also gated on non-empty resolved_text) AND genuine stuck-on-one-
    compiler-error cycling. ``failures`` is a list of VerificationFailure.

    S28-281 (trial36, polars-0015): validator="coherence" failures are
    EXCLUDED — the coherence-unverified note is a statement about the
    pipeline's provisional state, not a defect in the text, and it
    flattened materially different candidates into one signature (a
    round that DROPPED the coherence repair still normalized identical).
    It keeps its fail-closed semantics in `hard` (verification.py)."""
    from collections import Counter
    # RR40-24: early-stage callers pass RAW failures (str, tuple, dict
    # — no .message attribute): the object's own string form signs it;
    # a None/empty message signs as "".
    return frozenset(Counter(
        (getattr(f, "validator", ""),
         f"[{_error_class(_msg)}] {_normalize_failure_message(_msg)}")
        for f in failures
        for _msg in (str(getattr(f, "message", f) or ""),)
        if getattr(f, "validator", "") != "coherence"
    ).items())

def _failure_summary(val, *, limit: int = 600) -> str:
    """Format up to 4 hard failures, expanding detail['all_real_errors']
    so the retry and flip prompts see every conflict-file compiler
    diagnostic. The side-take reopen reads it."""
    hard = getattr(val, "hard_failures", None) or []
    out: list[str] = []
    for f in hard[:4]:
        detail = getattr(f, "detail", None)
        all_errs = detail.get("all_real_errors") if isinstance(detail, dict) else None
        if all_errs:
            for e in all_errs:
                s = str(e)
                if s and s not in out:
                    out.append(s)
        else:
            msg = getattr(f, "message", None) or str(f)
            if msg and msg not in out:
                out.append(msg)
    return "\n".join(out)[:limit]

def _fixit_slice_bounds(sc: int, ec: int) -> tuple[int, int]:
    """RR29-43: 0-based slice bounds for a gcc parseable-fixit column
    pair (1-based inclusive). gcc encodes an INSERTION as start col =
    end col + 1 (``{11:11-11:10}:";"``) — never zero-width (the
    ``{L:C-L:C}`` shape this applier's comment long assumed). The
    generic ``col_start/col_end`` pair overlapped by one character and
    duplicated the byte left of the insertion point ('    a = b' +
    ';' spliced as '    a = b;b') — the missing-token class, the
    arm's charter, corrupted or declined. An insertion splices at
    ``col_start`` only; zero-width (``sc == ec``) already reduced to
    it.
    """
    col_start = max(0, sc - 1)
    col_end = col_start if ec < sc else max(0, ec - 1)
    return col_start, col_end


def _fixit_char_bounds(line: str, sc: int, ec: int) -> tuple[int, int]:
    """The same slice bounds, in the CHARACTERS of ``line``.

    gcc's columns count BYTES: the fix-it pass compiles under
    ``LC_ALL=C``, and a non-ASCII character is two to four of them
    (measured on the compiler — one two-byte character left of a hint
    raises its start column by one, three raise it by three). The
    slice that applies the hint indexes a str, where that character is
    one. Taken straight, the bounds cut to the right of the hint by the
    number of extra bytes: the suggested repair landed in the wrong
    place on every line carrying a multibyte character before it. An
    ASCII line needs no map; a column inside a multibyte character (the
    compiler does not emit one) reads as the boundary after it.
    """
    col_start, col_end = _fixit_slice_bounds(sc, ec)
    if line.isascii():
        return col_start, col_end
    # the byte offset of every character start; a lone surrogate is the
    # one raw byte it carries (surrogateescape), as the compiler saw it
    offsets = [0]
    for ch in line:
        offsets.append(offsets[-1] + len(ch.encode("utf-8", "surrogateescape")))
    return (bisect.bisect_left(offsets, col_start),
            bisect.bisect_left(offsets, col_end))

def _failure_lines_out_of_span(
    failures: list,
    composed_ranges: list[tuple[int, int]],
) -> tuple[bool, list[int]]:
    """Whether every PARSEABLE failure line falls outside every unit's
    composed range (S30-173's context-owned-failure detector).

    Returns ``(out_of_span, lines)``: True only when at least one line
    parsed AND none landed inside any range — a failure with no parseable
    line is not evidence of anything (callers keep the legacy path for it).
    """
    lines: list[int] = []
    for f in failures:
        ln = _parse_failure_line(f)
        if ln is not None:
            lines.append(ln)
    if not lines:
        return False, []
    for ln in lines:
        for start, end in composed_ranges:
            if start + 1 <= ln <= end + 1:
                return False, lines
    return True, lines

_FIXIT_RE = re.compile(
    r'fix-it:"[^"]+":\{(\d+):(\d+)-(\d+):(\d+)\}:"(.*)"'
)

def _unescape_fixit_text(t: str) -> str:
    """S28-279 (trial36, php-0116): gcc's -fdiagnostics-parseable-fixits
    escapes the text field with standard C escapes — a multi-line hint
    arrives as LITERAL backslash-n sequences, and splicing them raw glued
    an include block into physical line 1 (jaccard 1.0 -> 0.9712 against
    the oracle). Unescape the documented set; the splicer below handles
    the resulting newlines as real line splits."""
    if "\\" not in t:
        return t
    out: list[str] = []
    i = 0
    while i < len(t):
        c = t[i]
        if c == "\\" and i + 1 < len(t):
            n = t[i + 1]
            mapped = {"n": "\n", "t": "\t", "\\": "\\", '"': '"',
                      "'": "'"}.get(n)
            if mapped is not None:
                out.append(mapped)
                i += 2
                continue
        out.append(c)
        i += 1
    return "".join(out)

def _count_gcc_errors(stderr: str) -> int:
    return sum(1 for ln in stderr.splitlines() if "error:" in ln.lower())

def _categorize_failure_mode(accepted, outcome) -> str:
    """Derive a categorical failure-mode from the accepted/last candidate + outcome.

    Used by the telemetry layer (feedback §5.1 ``failure_mode``) so future
    online-adaptation rules can target specific failure types (e.g., switch
    layout when json_escape spikes, increase samples when wrong_merge spikes).
    Returns ``""`` for accepted outcomes (no failure).

    Modes:
    - ``""`` — accepted (no failure).
    - ``json_escape`` — the repair tier salvaged malformed JSON (parse_warnings
      contain "salvaged via json-repair").
    - ``no_parse`` — failure_kind == "parse_failed" (no resolved_text extracted).
    - ``timeout`` — failure_kind == "truncated" or "request_failed".
    - ``model_refusal`` — failure_kind == "model_refusal" (needs_human).
    - ``wrong_merge`` — parsed but validation flagged hard failures (markers,
      brace imbalance, dropped intent).
    - ``escalated`` — escalated with no specific category.
    """
    # Accepted → no failure.
    if accepted is not None and not getattr(accepted, "needs_human", False):
        # Even accepted candidates can have had repair-tier salvage; surface that.
        warnings = getattr(accepted, "parse_warnings", None) or []
        if any("salvaged via json-repair" in w for w in warnings):
            return "json_escape"
        return ""

    # Escalated or rejected — categorize the failure.
    cand = accepted if accepted is not None else (
        outcome.attempts[-1] if getattr(outcome, "attempts", None) else None
    )
    if cand is None:
        return "escalated"

    fk = getattr(cand, "failure_kind", "") or ""
    if fk == "parse_failed":
        return "no_parse"
    if fk in ("truncated", "request_failed"):
        return "timeout"
    if fk == "model_refusal":
        return "model_refusal"

    # Parsed but validation flagged hard failures.
    validation = getattr(outcome, "validation", None)
    if validation is not None:
        hard = getattr(validation, "hard_failures", None)
        if hard:
            return "wrong_merge"

    warnings = getattr(cand, "parse_warnings", None) or []
    if any("salvaged via json-repair" in w for w in warnings):
        return "json_escape"

    return "escalated"


def rust_cargo_probe_diag(repo_root, cargo_path: str = "cargo") -> dict:
    """S27-extend instrumentation (relocated from orchestrator's wsr
    probe loop by the TRIAL-R86 size re-triage — behavior identical).

    The in-session cargo env fails pristine sides that pass standalone
    (axum-0019 — offline reproduction exhausted including the full eval
    env). Captures the RAW cargo output + the cargo-relevant env subset
    so the delta is readable from the journal. Best-effort: any failure
    returns an empty dict (diagnostics never block a probe).
    ``cargo_path`` is the configured toolchain (the same knob the syntax
    seats resolve) — the check runs where the config points, not on
    whatever bare ``cargo`` happens to be on PATH.
    """
    try:
        import subprocess as _sp
        import os as _os
        from capybase.adapters.lsp import _CARGO_HARD_CEILING_S

        _diag = _sp.run(
            [cargo_path, "check", "--message-format=short"],
            cwd=str(repo_root),
            stdin=_sp.DEVNULL,
            capture_output=True,
            text=True,
            timeout=_CARGO_HARD_CEILING_S,
        )
        _secret_parts = ("token", "key", "password")
        return {
            "diag_rc": _diag.returncode,
            "diag_tail": (_diag.stderr or "")[-600:],
            "env": {
                k: v for k, v in _os.environ.items()
                if k.startswith(("CARGO", "RUST", "CC", "PATH"))
                and not any(s in k.lower() for s in _secret_parts)
            },
        }
    except Exception:  # noqa: BLE001 — diagnostic is best-effort
        return {}
