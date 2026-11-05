"""M9 / SA5 (S29-313f, M9-E): BRANCH-TEST TRANSPLANTATION — the
plan that adapts an old branch test onto the target API with the
semantic assertions PROTECTED.

THE DOCTRINE (the registration's, verbatim in spirit): test edits
are forbidden to REPAIRS (P72 class 5 — a repair that edits a test
file never counts as a repair), but transplantation is a SEPARATE
operation that inverts the polarity DELIBERATELY: a transplant
touches test files ONLY (its destination must be a test path) and,
within the file, adapts INFRASTRUCTURE ONLY — the renamed API, the
moved import, the changed fixture call — while the ASSERTION LINES
are immutable obligations. ``foo(x) -> foo(x, default_options)``
in setup is adaptation; ``assert result == 10 -> 11`` is the
behavior the test exists to pin, laundered. A plan touching a
protected line declines, whole (atomicity, verify_plan parity).

THE P72 MACHINERY, REUSED NOT DUPLICATED: ``_is_test_path``,
``FORBIDDEN_PATH_RE`` and ``_SUPPRESSION_TOKENS`` are imported
from cluster_repair — one definition, one drift surface; SA5 flips
the polarity of their use (the destination MUST be a test path; a
suppression the plan INTRODUCES still declines — a vacuously
passing transplant is diagnostic manipulation exactly when a
vacuously passing repair is). The suppression set is EXTENDED with
the transplant-shaped tokens (``pytest.skip(``, ``skipif``, rust's
``#[ignore]``): a test that skips itself verifies nothing.

THE LINE-IDENTITY CONTRACT: edits are per-line REPLACEMENTS —
no insertions, no deletions. That is what makes the guard's
arithmetic trivial and total: line N of the source is line N of
the output, so a region protected on the source coordinates is
protected at the same coordinates after every edit, and the
renderer's belt re-checks exactly those slices. (A needed new
import replaces the old API's import line — the common shape of
a rename; wholesale insertion is out of scope by design.)

THE SOUNDNESS ARGUMENT (recorded): an assertion carried verbatim
cannot be DEMOTED from statementhood by bracket games in editable
lines — ``assert`` is a statement and cannot nest inside an
expression, so any edit that tried to swallow an assertion into a
call would produce a syntax error the executor catches at run
time. The line guard cannot see CONTROL FLOW: an edit flipping a
surrounding ``if`` to a constant guards assertions behind
unreachable code and they pass vacuously. That hole is the
reason transplantation RIDES THE SEMANTIC LADDER and never acts
alone — the four-version probe (SA1) and the classification table
(SA2) keep the authority with EXECUTED evidence, never with the
adapter's diff.

v1 LANGUAGES: python (assert / self.assert* / the explicit fail
calls self.fail & pytest.fail / the with-guard forms — with
pytest.raises, with self.assert*, spacing-tolerant — /
@pytest.mark.parametrize), rust (assert! / assert_eq! / assert_ne!
/ debug_assert* / #[should_panic]), c-family gtest (ASSERT_* /
EXPECT_* / static_assert). Anything else declines unsupported —
a language the guard cannot parse is a language it cannot
protect.
"""

from __future__ import annotations

from dataclasses import dataclass

from capybase.cluster_repair import (
    FORBIDDEN_PATH_RE,
    _SUPPRESSION_TOKENS,
    _is_test_path,
)

#: The suppression tokens P72 blocks in repairs, EXTENDED with the
#: transplant-shaped ones: a transplanted test that skips or ignores
#: itself verifies nothing (the vacuous pass, at source level).
_TRANSPLANT_SUPPRESSIONS = tuple(_SUPPRESSION_TOKENS) + (
    "pytest.skip", "pytest.xfail", "pytest.mark.skipif", "skipif",
    "pytest.exit", "#[ignore]", "GTEST_SKIP", "SKIP();",
)

_SUPPORTED_LANGUAGES = ("python", "rust", "c")


def _language_for(path: str) -> str:
    """The suffix-class of a path ('' when unsupported for v1)."""
    p = path.replace("\\", "/")
    if p.endswith(".py"):
        return "python"
    if p.endswith(".rs"):
        return "rust"
    if p.endswith((".c", ".cc", ".cpp", ".cxx", ".h", ".hpp")):
        return "c"
    return ""


def _word_start(stmt: str, prefix: str) -> bool:
    """``stmt`` starts with ``prefix`` as a WORD: the next character
    (when any) is a statement boundary, not an identifier
    continuation — ``assert x`` yes, ``assertion_helper(`` no."""
    if not stmt.startswith(prefix):
        return False
    rest = stmt[len(prefix):]
    return not rest or rest[0] in " ;(\t"


def _python_assert_shape(s: str) -> bool:
    """The python assertion shapes for one (stripped) statement
    start: bare assert, the unittest camelCase family, the explicit
    fail calls (``self.fail`` IS an assertion mechanism — replacing
    it with ``pass`` is the vacuous pass), and pytest.raises. The
    receiver shapes require a following uppercase method letter or
    the call paren, so ``self.assertion_helper`` and
    ``self.failure_mode`` stay editable infrastructure — EXCEPT the
    snake_case ``unittest.mock`` verification family (RR22-02:
    ``self.assert_called_once()`` et al. carry a leading underscore
    that neither rule matched, leaving mock verification deletable
    and laundering regressions into vacuous passes); the enumerated
    prefixes keep a helper named ``self.assert_x`` editable unless
    it IS the mock family."""
    if _word_start(s, "assert"):
        return True
    for recv in ("self.assert", "cls.assert"):
        if s.startswith(recv):
            rest = s[len(recv):]
            if rest and (rest[0].isupper() or rest[0] == "("
                         or rest.startswith(("_called", "_not_called",
                                             "_has_calls", "_any_call",
                                             "_count"))):
                return True
    for fail in ("self.fail", "cls.fail", "pytest.fail"):
        if _word_start(s, fail):
            return True
    return _word_start(s, "pytest.raises")


def _is_assertion_statement(stripped: str, language: str) -> bool:
    """Is this (stripped) physical line the START of an assertion
    logical line? The shapes per language; conservative direction —
    over-protecting a line only declines an edit to it."""
    if language == "python":
        if _python_assert_shape(stripped):
            return True
        # the guard forms ride a with/async-with prefix — the
        # stripped statement is checked against EVERY shape, not
        # just one (the review's find: ``with self.assert...`` and
        # a double-spaced ``with  pytest.raises`` both slipped)
        s = stripped
        stripped_any = True
        while stripped_any:
            stripped_any = False
            for pre in ("async with ", "async ", "with "):
                if s.startswith(pre):
                    s = s[len(pre):].lstrip()
                    stripped_any = True
        if _python_assert_shape(s):
            return True
        return stripped.startswith("@pytest.mark.parametrize")
    if language == "rust":
        if stripped.startswith("#[should_panic"):
            return True
        # RR14-10: the full debug family — _word_start's prefix check
        # could not stretch debug_assert! over debug_assert_eq!/ne!
        return any(_word_start(stripped, mac) for mac in (
            "assert!", "assert_eq!", "assert_ne!",
            "debug_assert!", "debug_assert_eq!", "debug_assert_ne!"))
    if language == "c":
        for mac in ("ASSERT_", "EXPECT_"):
            if stripped.startswith(mac):
                rest = stripped[len(mac):]
                if rest[:1].isupper() or rest[:1] == "_":
                    return True
        return (_word_start(stripped, "assert")
                or _word_start(stripped, "static_assert"))
    return False


def _scan_line(line: str, depth: int, in_triple, in_block: bool,
               language: str, in_raw_hashes: "int | None" = None):
    """Carry scanner state across one physical line and report
    whether the logical line TERMINATES here. String- and
    comment-aware so a bracket in a comment or literal cannot
    counterfeit continuation (the hole: ``// see foo(bar`` would
    otherwise swallow the next assertion into a non-assert logical
    line and unprotect it).

    The two grammars need different termination models — the live
    probe's finding: python's logical line ends when bracket depth
    returns to 0 (indentation carries bodies), but a rust/c
    FUNCTION BODY lives inside braces, so balance never returns to
    0 and every assertion would read as a continuation. There,
    statements end at a TERMINATOR (``;``, ``{``, ``}`` — plus
    rust's ``,`` for match arms) hit at statement depth 0; braces
    never count into the depth, so blocks open and close as pure
    terminators. Returns (depth, in_triple, in_block,
    saw_terminator, saw_comment, in_raw_hashes) — RR24-27: the RAW
    string's hash count now carries across lines, so a multi-line
    r#"..."# payload's interior ('{', ';', quotes) can never scan
    as live code."""
    k = 0
    n = len(line)
    saw_terminator = False
    saw_comment = False
    while k < n:
        if in_raw_hashes is not None:
            # RR24-27: inside a raw string opened on an EARLIER line
            # — scan for the closer (quote + the same hash count);
            # not found means the whole line is string interior.
            m = k
            while m < n:
                if line[m] == "\"":
                    h = 0
                    while (m + h + 1 < n
                           and line[m + h + 1] == "#"
                           and h < in_raw_hashes):
                        h += 1
                    if h == in_raw_hashes:
                        k = m + 1 + in_raw_hashes
                        in_raw_hashes = None
                        break
                m += 1
            else:
                k = n    # no closer: the rest (all of it) is string
            continue
        if in_triple is not None:
            idx = line.find(in_triple, k)
            if idx == -1:
                return (depth, in_triple, in_block, saw_terminator,
                        saw_comment, in_raw_hashes)
            k = idx + 3
            in_triple = None
            continue
        if in_block:
            idx = line.find("*/", k)
            if idx == -1:
                return (depth, in_triple, in_block, saw_terminator,
                        saw_comment, in_raw_hashes)
            k = idx + 2
            in_block = False
            continue
        ch = line[k]
        if language == "python" and ch == "#":
            saw_comment = True
            break
        if language in ("rust", "c"):
            if ch == "/" and line[k:k + 2] == "//":
                break
            if ch == "/" and line[k:k + 2] == "/*":
                in_block = True
                k += 2
                continue
        if language == "rust" and ch in "rR" and k + 1 < n \
                and line[k + 1] in "\"#":
            # RR20-44: a Rust RAW string opens here — r"..." or
            # r#"..."# with any number of hashes. The terminator is
            # a quote followed by the SAME hash count; backslashes
            # are NOT escapes inside. Scanning it as a normal string
            # closed at the first inner quote and the remainder
            # ('": "ok", "count": 1}'#);) scanned as live code —
            # braces corrupted depth and ';' fired the terminator
            # early, misplacing assertion boundaries.
            j = k + 1
            hashes = 0
            while j < n and line[j] == "#":
                hashes += 1
                j += 1
            if j < n and line[j] == "\"":
                # find quote + exactly `hashes` hashes
                m = j + 1
                while m < n:
                    if line[m] == "\"":
                        h = 0
                        while m + h + 1 < n \
                                and line[m + h + 1] == "#" \
                                and h < hashes:
                            h += 1
                        if h == hashes:
                            k = m + 1 + hashes
                            break
                    m += 1
                else:
                    # unterminated on THIS line: the raw string
                    # continues onto later lines — carry the hashes
                    k = n
                    in_raw_hashes = hashes
                continue
        if ch in "\"'":
            if language == "rust" and ch == "'":
                # RR15-33: a Rust lifetime or loop label ('static,
                # 'a, 'scan:) is an identifier prefix, not a string
                # opener — scanning it as an unclosed quote swallowed
                # the line's ';'/'}' and merged the following
                # assertion into a non-assertion span, dropping it
                # from protection. A CHAR literal ('x', '\n', '_')
                # carries its closing quote one char ahead and falls
                # through to the quote scanner below.
                rest = line[k + 1:]
                if rest and (rest[0].isalpha() or rest[0] == "_") \
                        and (len(rest) < 2 or rest[1] != "'"):
                    k += 1
                    continue
            triple = line[k:k + 3]
            if language == "python" and triple in ('"""', "'''"):
                in_triple = triple
                k += 3
                continue
            quote = ch
            k += 1
            while k < n and line[k] != quote:
                if line[k] == "\\":
                    k += 1
                k += 1
            k += 1
            continue
        terminators = ";{}," if language == "rust" else ";{}"
        if language in ("rust", "c") and ch in terminators \
                and depth == 0:
            saw_terminator = True
        if ch in "([":
            depth += 1
        elif ch in ")]":
            depth = max(0, depth - 1)
        elif ch == "{" and language == "python":
            depth += 1
        elif ch == "}" and language == "python":
            depth = max(0, depth - 1)
        k += 1
    return (depth, in_triple, in_block, saw_terminator,
            saw_comment, in_raw_hashes)


def _logical_spans(lines: list, language: str) -> list:
    """1-based inclusive (start, end) physical-line spans of the
    logical lines. Python: bracket balance + triple-quoted strings
    + the trailing backslash. Rust/c: the terminator model, plus
    the three anti-merge rules a naive version misses — a BLANK
    line, a full-line COMMENT, and a ``#`` line (preprocessor
    directive / rust attribute) each end their logical line AT
    BRACKET DEPTH ZERO (RR18-28: inside an open assertion they are
    the statement's own payload, not boundaries), or ``// note``
    and ``EXPECT_EQ(x, 1);`` would merge into one span starting at
    the comment and the assertion would slip out of protection."""
    spans = []
    i, n = 0, len(lines)
    depth = 0
    in_triple = None
    in_block = False
    in_raw_hashes = None      # RR24-27: multi-line raw strings
    while i < n:
        j = i
        while j < n:
            line = lines[j]
            stripped = line.strip()
            was_in_block = in_block
            (depth, in_triple, in_block, term, saw_comment,
             in_raw_hashes) = _scan_line(
                line, depth, in_triple, in_block, language,
                in_raw_hashes)
            if language == "python":
                # a full-line comment between statements ends its
                # span (a ``# ... \`` before an assertion must not
                # merge with it); a backslash inside a comment is
                # inert (the comment runs to end of line)
                backslash = (not saw_comment
                             and line.rstrip().endswith("\\"))
                if depth == 0 and in_triple is None and not in_block:
                    if stripped.startswith("#") or not backslash:
                        break
            else:
                # a line that STARTED inside a block comment carries
                # no statement code either — its close must not
                # swallow the assertion that follows it
                # RR18-28: these terminations apply only at bracket
                # depth ZERO. Inside an open assertion (EXPECT_EQ(
                # ... );) a blank line, a comment, or a block-comment
                # continuation is part of the statement — breaking
                # there bisected the logical span and left the
                # argument payload (the expected values!) outside
                # every ProtectedRegion.
                if depth == 0 and (was_in_block or term or not stripped
                                   or stripped.startswith(("//", "/*", "#"))):
                    break
            j += 1
        spans.append((i + 1, j + 1))
        i = j + 1
    return spans


@dataclass(frozen=True)
class ProtectedRegion:
    """One assertion's logical line: its physical span in the source
    and its exact text — the immutable obligation."""

    start: int                  # 1-based, inclusive
    end: int
    text: str
    language: str


def _brace_macro_end(lines: list, a: int, b: int,
                     language: str = "rust") -> int:
    """RR14-25: a brace MACRO (``assert! { ... };``) — the span broke
    at the opening ``{`` (the terminator model's law: a rust/c body
    lives inside braces and must not swallow what follows). The macro
    BODY belongs to the assertion: when the span's net brace depth is
    positive, extend through the line that closes it.

    RR16-34: two guards the plain count lacked. (1) EXTENSION IS
    EARNED: only a genuine brace-macro invocation on the span's first
    line — ``assert``/``debug_assert`` (+_eq/_ne) ``!`` ``{`` —
    extends at all; a PAREN assert carrying an unmatched ``{`` inside
    a string (``assert!(msg.contains("payload: {"));``) used to
    extend "through the closing brace," which was the enclosing
    FUNCTION's — the whole test body became an immutable assertion
    region and every infrastructure edit below it declined. (2) The
    count runs on MASKED text (string/comment content blanked via
    brace_utils; line structure preserved) so a brace inside a REAL
    macro body's strings cannot over- or under-extend."""
    import re
    if not re.search(r"\b(?:assert|debug_assert)(?:_eq|_ne)?!\s*\{",
                     lines[a - 1]):
        return b
    from capybase.brace_utils import _mask_strings_and_comments
    masked = _mask_strings_and_comments(
        "\n".join(lines[a - 1:]), language=language).split("\n")
    depth = sum(l.count("{") - l.count("}")
                for l in masked[:b - a + 1])
    if depth <= 0:
        return b
    for idx in range(b - a + 1, len(masked)):
        depth += masked[idx].count("{") - masked[idx].count("}")
        if depth <= 0:
            return a + idx
    return len(lines)


def protected_regions(text: str, *, language: str) -> list:
    """Every assertion logical line in the test text, as protected
    regions on source coordinates. Raises on an unsupported language
    — a language the guard cannot parse is a language it cannot
    protect (fail-closed: a silent [] would silently unprotect)."""
    if language not in _SUPPORTED_LANGUAGES:
        raise ValueError(
            f"unsupported language {language!r} (v1: "
            f"{'/'.join(_SUPPORTED_LANGUAGES)})")
    lines = text.split("\n")
    out = []
    for a, b in _logical_spans(lines, language):
        if _is_assertion_statement(lines[a - 1].strip(), language):
            end = _brace_macro_end(lines, a, b, language) \
                if language != "python" else b
            out.append(ProtectedRegion(
                start=a, end=end, text="\n".join(lines[a - 1:end]),
                language=language))
    return out


@dataclass(frozen=True)
class TransplantEdit:
    """One per-line replacement. ``reason`` is the adapter's stated
    purpose — evidence that rides the plan, never verified text."""

    line: int                   # 1-based physical line in the source
    new_text: str               # replacement line (no trailing newline)
    reason: str = ""

    def to_dict(self) -> dict:
        return {"line": self.line, "new_text": self.new_text,
                "reason": self.reason}

    @classmethod
    def from_dict(cls, d: dict) -> "TransplantEdit":
        # strict line typing: int() alone would silently truncate a
        # 2.7 to 2 and coerce JSON true to line 1 — a garbled store
        # entry must be REJECTED, not silently re-aimed (bool is an
        # int subclass; exclude it explicitly)
        line = d["line"]
        if isinstance(line, bool) or not isinstance(line, int):
            raise ValueError(
                f"transplant edit line must be an integer, got "
                f"{type(line).__name__}: {line!r}")
        return cls(line=line, new_text=d["new_text"],
                   reason=d.get("reason", ""))


@dataclass(frozen=True)
class TestTransplantPlan:
    """The transplantation plan: carry the source test to
    ``destination`` in the candidate tree with these infrastructure
    edits. Replacement-only (the line-identity contract); the
    assertions of the source are immutable obligations no edit may
    touch. ``origin`` records the SA4 provenance class the signal
    came from."""

    destination: str
    source_path: str
    edits: tuple = ()
    origin: str = ""
    note: str = ""

    #: the class is named Test* because it is ABOUT tests; pytest
    #: must not try to collect it as one
    __test__ = False

    def to_dict(self) -> dict:
        return {
            "destination": self.destination,
            "source_path": self.source_path,
            "origin": self.origin,
            "note": self.note,
            "edits": [e.to_dict() for e in self.edits],
        }

    @classmethod
    def from_dict(cls, d: dict) -> "TestTransplantPlan":
        return cls(
            destination=d["destination"],
            source_path=d["source_path"],
            origin=d.get("origin", ""),
            note=d.get("note", ""),
            edits=tuple(TransplantEdit.from_dict(x)
                        for x in d.get("edits", [])),
        )


#: statements whose INTRODUCTION makes every assertion downstream
#: pass vacuously (a silent exit mid-test is a skip in disguise —
#: ``raise`` stays allowed: an abort fails loudly, never lies).
#: RR33-32: the QUALIFIED spellings — std::process::exit(0) hid
#: behind "std" under the no-::-split law, and pytest.exit(...) /
#: GTEST_SKIP(); dodged both the prefixes and the suppression
#: tokens, laundering vacuous passes into accepted transplants.
_EARLY_EXIT_PREFIXES = ("return", "exit", "quit", "sys.exit",
                        "os._exit", "process::exit", "std::process::"
                        "exit", "pytest.exit")


def _statements(text: str, language: str | None = None) -> list:
    """The statement fragments of one (replacement) line — split on
    the statement separators, so an inline smuggle
    (``x = 1; assert y == 2``, ``if cfg: assert y``) is checked
    with the same shapes a line-start would be.

    RR18-29: the split runs on the string/comment-MASKED text. A
    colon inside a literal (``"done: return code 200"``) or a URL
    (``http://host:8080``) is not a statement separator — the raw
    split once isolated ``return status ok")`` as a fragment and
    the early-exit prefix test rejected whole valid plans. Masking
    blanks literal CONTENT, so a literal-born fragment is dropped
    by the strip filter and never reaches the prefix checks. The
    language selects the comment style (``//`` needs rust/c; the
    default is the python ``#`` family)."""
    import re
    from capybase.brace_utils import _mask_strings_and_comments
    masked = _mask_strings_and_comments(text, language)
    parts = []
    for semi in re.split(r";", masked):
        # RR14-24: never split a :: path — Rust/C++ namespace tails
        # (Mode::quit, Service::Exit) became bare fragments and the
        # early-exit prefix test rejected the whole transplant plan.
        parts.extend(re.split(r"(?<!:):(?!:)", semi))
    return [p.strip() for p in parts if p.strip()]


def _introduces_early_exit(text: str,
                           language: str | None = None) -> bool:
    for stmt in _statements(text, language):
        for pre in _EARLY_EXIT_PREFIXES:
            if _word_start(stmt, pre):
                return True
        if stmt.startswith("raise SystemExit"):
            return True
    return False


def verify_transplant(plan: TestTransplantPlan, source_text: str, *,
                      language: str = "") -> list:
    """Validate a transplant plan BEFORE anything is applied.
    Returns the decline reasons (empty = valid); every reason names
    its edit or line; ONE reason rejects the WHOLE plan (atomicity,
    verify_plan parity). The polarity-inverted P72 checks sit
    FIRST — the destination is judged on its own shape before any
    line is consulted."""
    reasons: list = []
    lang = language or _language_for(plan.source_path)
    if lang not in _SUPPORTED_LANGUAGES:
        reasons.append(
            f"source {plan.source_path}: unsupported suffix for "
            f"transplantation (v1: .py / .rs / .c-family — a language "
            f"the guard cannot parse is a language it cannot protect)")
        return reasons
    dest_lang = _language_for(plan.destination)
    if dest_lang != lang:
        reasons.append(
            f"destination {plan.destination}: "
            f"{dest_lang or 'unknown'} language (the source is "
            f"{lang}; a cross-language transplant changes what the "
            f"test IS, not how it is wired)")
    if not _is_test_path(plan.destination):
        reasons.append(
            f"destination {plan.destination}: not a test path — "
            f"transplantation touches test files ONLY (the P72 "
            f"class-5 polarity inverted: repairs never may, "
            f"transplants only may)")
    if FORBIDDEN_PATH_RE.search(plan.destination.replace("\\", "/")):
        reasons.append(
            f"destination {plan.destination}: forbidden/generated path")
    if "\r" in source_text:
        reasons.append("source carries CR — the LF line-identity "
                       "contract (P17a's convention)")
        return reasons
    lines = source_text.split("\n")
    regions = protected_regions(source_text, language=lang)
    seen: set = set()
    for e in plan.edits:
        tag = f"edit line {e.line}"
        try:
            e.new_text.encode("utf-8")
        except UnicodeEncodeError:
            reasons.append(f"{tag}: new_text is not UTF-8 encodable")
        if "\n" in e.new_text or "\r" in e.new_text:
            reasons.append(
                f"{tag}: a replacement is ONE line — an embedded "
                f"newline is an insertion, and insertion breaks the "
                f"line-identity contract")
            continue
        if e.line in seen:
            reasons.append(
                f"{tag}: duplicate (one replacement per line — line "
                f"identity is the guard's arithmetic)")
        seen.add(e.line)
        if e.line < 1 or e.line > len(lines):
            reasons.append(f"{tag}: out of range (the source has "
                           f"{len(lines)} lines)")
            continue
        hit = next((r for r in regions
                    if r.start <= e.line <= r.end), None)
        if hit is not None:
            reasons.append(
                f"{tag}: touches a protected assertion region (lines "
                f"{hit.start}-{hit.end}): "
                f"{hit.text.splitlines()[0].strip()[:80]}")
            continue
        orig = lines[e.line - 1]
        if e.new_text == orig:
            reasons.append(f"{tag}: no-op (new_text == source line)")
        if not _is_assertion_statement(orig.strip(), lang):
            for stmt in _statements(e.new_text, lang):
                if _is_assertion_statement(stmt, lang):
                    reasons.append(
                        f"{tag}: introduces assertion syntax — an "
                        f"editable line may not BECOME an assertion "
                        f"(the allowlist is infrastructure)")
                    break
        for tok in _TRANSPLANT_SUPPRESSIONS:
            if tok in e.new_text and tok not in orig:
                reasons.append(f"{tag}: adds suppression {tok!r}")
        if _introduces_early_exit(e.new_text, lang) \
                and not _introduces_early_exit(orig, lang):
            reasons.append(
                f"{tag}: introduces an early exit — every assertion "
                f"downstream would pass vacuously")
    # the file-level belt: a suppression token present in the
    # assembled output but absent from the source (the per-line
    # check covers it mathematically — replacement-only means the
    # output is the source plus the new_texts; the belt keeps the
    # invariant owned at file granularity too, P72's own shape)
    out_lines = list(lines)
    for e in plan.edits:
        if 1 <= e.line <= len(out_lines):
            out_lines[e.line - 1] = e.new_text
    out_text = "\n".join(out_lines)
    for tok in _TRANSPLANT_SUPPRESSIONS:
        if tok in out_text and tok not in source_text:
            reasons.append(f"plan: adds suppression {tok!r} (file level)")
    return reasons


def render_transplant(plan: TestTransplantPlan, source_text: str, *,
                      language: str = "") -> str:
    """Apply a VERIFIED plan: per-line replacement, then the belt —
    every protected region re-checked verbatim on the output's
    coordinates, independently of the bookkeeping above (the
    construction validates; P55/P57). Refuses (raises, listing the
    reasons) an unverified or declined plan — a declined transplant
    never renders."""
    reasons = verify_transplant(plan, source_text, language=language)
    if reasons:
        raise ValueError(
            "the transplant plan declines: " + "; ".join(reasons))
    lang = language or _language_for(plan.source_path)
    lines = source_text.split("\n")
    out = list(lines)
    for e in plan.edits:
        out[e.line - 1] = e.new_text
    for r in protected_regions(source_text, language=lang):
        if "\n".join(out[r.start - 1:r.end]) != r.text:
            raise ValueError(
                f"protected region lines {r.start}-{r.end} was "
                f"altered despite verification")
    return "\n".join(out)
