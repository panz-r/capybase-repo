"""Statement/boundary overlap and edit-pattern extraction/instantiation (RF-811).

Moved VERBATIM from orchestrator.py (byte-identical
bodies; the 2,000,000-byte tracked-file cap forced the split).
Extraction only — no behavior, contract, or journaling change.
The names stay re-importable from capybase.orchestrator (the
compatibility surface for the test suite's imports and the
monkeypatch seams that resolve through orchestrator's globals).
"""

from __future__ import annotations

from capybase.conflict_model import CandidateResolution, ConflictUnit
from capybase.unit_outcomes import UnitOutcome

import re

def _is_statement_line(line: str) -> bool:
    """Whether a line is a structurally-significant statement (not blank/comment).

    Used by ``_try_deterministic_prefix_dedup`` to decide whether a consecutive
    duplicate line is a genuine doubled statement (worth stripping) versus a
    cosmetic duplicate (blank line, comment) that shouldn't be touched.
    """
    stripped = line.strip()
    if not stripped:
        return False
    # Comments (Rust //, Python #, block /* * */).
    if stripped.startswith("//") or stripped.startswith("#") or stripped.startswith("*"):
        return False
    # Statement keywords that indicate a real code boundary.
    for kw in ("use ", "pub use", "pub fn", "fn ", "impl ", "struct ",
               "enum ", "trait ", "mod ", "const ", "static ", "type ",
               "import ", "from ", "def ", "class ",
               # C/C++ type-introducer leading forms (function/field headers).
               "int ", "void ", "char ", "double ", "float ", "long ",
               "short ", "unsigned ", "signed ", "bool ", "auto ",
               "namespace ", "template "):
        if stripped.startswith(kw):
            return True
    return False

_STATEMENT_KEYWORDS = (
    "use ", "pub use", "pub fn", "fn ", "impl ", "struct ",
    "enum ", "trait ", "mod ", "const ", "static ", "type ",
    "import ", "from ", "def ", "class ",
    # C/C++ type-introducer leading forms (function/field headers).
    "int ", "void ", "char ", "double ", "float ", "long ",
    "short ", "unsigned ", "signed ", "bool ", "auto ",
    "namespace ", "template ",
)

def _statement_head(line: str) -> str:
    """The leading keyword + module/path prefix of a statement line.

    For ``use crate::{error::*, ...}`` → ``use crate::``. For ``pub fn foo()``
    → ``pub fn``. Used to check whether two consecutive lines are the same
    statement re-stated (a redundant wrapper vs its full form).
    """
    stripped = line.strip()
    for kw in _STATEMENT_KEYWORDS:
        if stripped.startswith(kw):
            # For use/import, include the module path up to the first ``{`` or
            # ``;`` — ``use crate::{...}`` and ``use crate::foo;`` share the
            # ``use crate::`` head. For other keywords, just the keyword.
            if kw in ("use ", "pub use"):
                idx = stripped.find("{")
                if idx > 0:
                    return stripped[:idx]
                return stripped
            return kw
    return ""

def _same_statement_head(a: str, b: str) -> bool:
    """Whether two lines share the same statement head AND one is a prefix of
    the other (the signature of a redundant wrapper re-stated by the splice)."""
    ha, hb = _statement_head(a), _statement_head(b)
    if not ha or ha != hb:
        return False
    return a.strip().startswith(b.strip()) or b.strip().startswith(a.strip())

#: How many lines of file context immediately outside the marker span to compare
#: against the candidate's boundaries when detecting boundary echoes. The model
#: frequently re-states content it sees in the surrounding context (an import, a
#: function header, a closing brace); a K-line window catches the common cases
#: without searching the whole file.
_BOUNDARY_ECHO_CONTEXT_LINES = 5

def _normalize_line_for_overlap(line: str) -> str:
    """Conservative normalization for boundary-overlap comparison.

    Strips trailing whitespace only (line-ending + trailing spaces). Preserves
    leading indentation and all tokens/comments/identifiers — a different
    indentation or a single changed token means the lines are NOT the same echo.
    Deliberately stricter than quality.py's punctuation-stripping normalize.
    """
    return line.rstrip()

def _boundary_overlap_len(
    context_lines: list[str], candidate_lines: list[str]
) -> int:
    """The largest k for which the final k context lines equal the first k
    candidate lines (after conservative normalization).

    0 when there is no contiguous overlap. Used to detect the model echoing the
    file's surrounding context at the start (context before — left boundary) of
    its resolved_text — a splice-boundary duplicate.
    """
    n = min(len(context_lines), len(candidate_lines))
    for k in range(n, 0, -1):
        ctx_slice = [_normalize_line_for_overlap(l) for l in context_lines[-k:]]
        cand_slice = [_normalize_line_for_overlap(l) for l in candidate_lines[:k]]
        if ctx_slice == cand_slice:
            return k
    return 0

def _boundary_suffix_overlap_len(
    candidate_lines: list[str], context_lines: list[str]
) -> int:
    """The largest k for which the final k candidate lines equal the first k
    context lines (after conservative normalization).

    The right-boundary counterpart to :func:`_boundary_overlap_len`: detects the
    model echoing the file context immediately AFTER the span at the end of its
    resolved_text. Trailing empty context lines (from the worktree's trailing
    newline) are skipped so they don't mask a real suffix match.
    """
    # Drop trailing empty context lines (the worktree often ends with "\n",
    # producing a spurious "" that breaks suffix comparison).
    ctx = [l for l in context_lines if l.strip()] if context_lines else []
    n = min(len(ctx), len(candidate_lines))
    for k in range(n, 0, -1):
        cand_slice = [_normalize_line_for_overlap(l) for l in candidate_lines[-k:]]
        ctx_slice = [_normalize_line_for_overlap(l) for l in ctx[:k]]
        if cand_slice == ctx_slice:
            return k
    return 0

def _boundary_windowed_overlap_len(
    context_lines: list[str], candidate_lines: list[str]
) -> int:
    """The largest k for which the FIRST k candidate lines equal ANY
    contiguous k-line sub-run of the context window (after conservative
    normalization).

    S30-170: generalizes :func:`_boundary_overlap_len` beyond flush-adjacency.
    The strict probe requires the echoed head to abut the span edge (the k
    context lines ENDING at the edge); cython-0054's echo skipped the flush
    lines — comments sat directly above the span — so the adjacent probe
    returned 0 while a real echo sat one line further out. Here the head may
    match any contiguous sub-run of the K-line window; flush-adjacency is the
    ``j == len(context) - k`` special case. Longest k wins; first-found j on
    ties. Still conservative per-line: rstrip-only normalization means an
    indentation or token difference never matches.
    """
    n = min(len(context_lines), len(candidate_lines))
    for k in range(n, 0, -1):
        cand_slice = [_normalize_line_for_overlap(l) for l in candidate_lines[:k]]
        for j in range(len(context_lines) - k + 1):
            ctx_slice = [
                _normalize_line_for_overlap(l) for l in context_lines[j:j + k]
            ]
            if ctx_slice == cand_slice:
                return k
    return 0

def _boundary_windowed_suffix_overlap_len(
    candidate_lines: list[str], context_lines: list[str]
) -> int:
    """The largest k for which the LAST k candidate lines equal ANY
    contiguous k-line sub-run of the context window.

    The right-boundary mirror of :func:`_boundary_windowed_overlap_len`
    (windowed counterpart to :func:`_boundary_suffix_overlap_len`; empty
    context lines are skipped for the same spurious-``""`` reason).
    """
    ctx = [l for l in context_lines if l.strip()] if context_lines else []
    n = min(len(ctx), len(candidate_lines))
    for k in range(n, 0, -1):
        cand_slice = [_normalize_line_for_overlap(l) for l in candidate_lines[-k:]]
        for j in range(len(ctx) - k + 1):
            ctx_slice = [_normalize_line_for_overlap(l) for l in ctx[j:j + k]]
            if ctx_slice == cand_slice:
                return k
    return 0

def _overlap_is_actionable(overlap_lines: list[str]) -> bool:
    """Whether a detected overlap is strong enough to authorize a strip.

    A single duplicated ``}`` or blank line is weak evidence — it could be a
    legitimate repeated delimiter. Require either ≥2 nonblank lines, or one
    nontrivial line (contains an identifier — a function/``use``/symbol header,
    not a bare delimiter). Delimiter-only lines contribute to a multi-line
    overlap but don't independently authorize a transform.
    """
    nonblank = [l for l in overlap_lines if l.strip()]
    if len(nonblank) >= 2:
        return True
    if len(nonblank) == 1:
        # A single line is actionable only if it's nontrivial: it contains an
        # alphanumeric identifier of length ≥ 2. This distinguishes a real
        # code line (``fn foo() {``, ``use std::io;``) from a bare delimiter
        # (``}``, ``};``, ``)``) or punctuation-only line.
        line = nonblank[0].strip()
        return bool(re.search(r"[A-Za-z_][A-Za-z0-9_]+", line))
    return False

def _find_core_line_span(
    resolved_lines: list[str], core_lines: list[str],
) -> int:
    """Line index where the deferred core sits in the resolved text, or -1.

    The structural resolver joins ``[pre_resolved, core_cur, post_resolved]``,
    so the core sits between the tails. ``core_cur`` (the upstream side of the
    overlap) may appear several times in the resolved text — a lone ``}``,
    ``break;``, or blank line recurs in the reconstructed tails. A naive
    ``str.find``/``replace(.., 1)`` returns the FIRST match, which is often a
    tail line, not the core.

    We scan for every line range that textually matches ``core_lines`` and
    return the one closest to the centre of the text — the core is the
    "middle" element by construction, so the centremost match is the most
    reliable heuristic when there are several.
    """
    n = len(resolved_lines)
    clen = len(core_lines)
    if clen == 0 or clen > n:
        return -1
    best = -1
    best_dist = n  # distance from centre; smaller is better
    centre = n / 2
    for i in range(n - clen + 1):
        if resolved_lines[i:i + clen] == core_lines:
            dist = abs((i + clen / 2) - centre)
            if dist < best_dist:
                best_dist = dist
                best = i
    return best

_TOKEN_RE_PAT = re.compile(r"[A-Za-z_]\w*|[0-9]+|\s+|[^\sA-Za-z0-9]+")

def _tokenize_for_pattern(text: str) -> list[str]:
    """Tokenize for pattern extraction (Summer's 4-category lossless tokenizer)."""
    return _TOKEN_RE_PAT.findall(text or "")

def _token_category(tok: str) -> str:
    """Map a token to its structural category for pattern normalization.

    Identifiers → ``IDENT``, numbers → ``NUM``, whitespace → ``WS``,
    punctuation kept verbatim. Two conflicts with the same structure but
    different variable names normalize to the same category sequence.
    """
    if re.fullmatch(r"[A-Za-z_]\w*", tok):
        return "IDENT"
    if re.fullmatch(r"[0-9]+", tok):
        return "NUM"
    if tok.strip() == "":
        return "WS"
    return tok  # punctuation — kept verbatim for anchor matching

def _extract_edit_pattern(base: str, resolved: str) -> list[tuple[str, str, str, str]] | None:
    """Extract a normalized token-level edit pattern from base→resolved.

    Returns a list of ``(base_category_seq, resolved_category_seq, base_raw,
    op_type)`` tuples — one per non-equal opcode in the token diff — or None
    when the pattern is empty or too complex (>10 ops).

    * ``base_category_seq`` is the category sequence the sibling must match,
      ``\\x00``-separated: the base span the op consumes (replace/delete), or
      the single anchor token's category (insert). Matching runs on
      categories, not on the donor's raw tokens — the reuse is
      identifier-insensitive, which is what ``_token_category`` exists for.
    * ``base_raw`` carries the donor's raw tokens for the same span, as a
      record of what the edit touched.
    * ``op_type`` is ``"replace"`` (default), ``"insert"``, ``"insert_after"``,
      or ``"delete"``.

    For **insert** opcodes (where nothing was removed from base), the anchor
    is the **next base token after the insertion point** — the token the
    insertion goes *before*. This lets pure-insertion patterns (e.g.
    ``Type x;`` → ``Type x{};``, which inserts ``{}`` before ``;``) be
    instantiated on sibling units. An insertion at the very END of the base
    has no next token — the anchor is the LAST base token and the op records
    ``insert_after`` (an empty anchor is skipped by the instantiate step, so
    a tail-insert pattern could never apply).
    """
    from capybase.diff import line_matcher
    bt = _tokenize_for_pattern(base)
    rt = _tokenize_for_pattern(resolved)
    matcher = line_matcher(bt, rt)
    pattern: list[tuple[str, str, str, str]] = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        repl_cats = "".join(_token_category(t) for t in rt[j1:j2])
        if tag == "insert":
            # Insert: nothing removed from base. Anchor = the base token
            # right AFTER the insertion point (the token the inserted content
            # goes before). Critical for nlohmann-0019 shape (insert "{}"
            # before ";"). At the very end of the base there is no next
            # token: anchor on the LAST base token and record insert_after.
            if i1 < len(bt):
                anchor_tok, op_type = bt[i1], "insert"
            elif bt:
                anchor_tok, op_type = bt[-1], "insert_after"
            else:
                anchor_tok, op_type = "", "insert"
            # an empty anchor stores an empty category: _token_category("")
            # answers WS, which made the instantiate step's documented
            # empty-anchor skip never fire (the op then anchored on the
            # sibling's first whitespace token)
            pattern.append(("" if anchor_tok == ""
                            else _token_category(anchor_tok),
                            repl_cats, anchor_tok, op_type))
        elif tag == "delete":
            base_cats = "\x00".join(_token_category(t) for t in bt[i1:i2])
            base_raw = "\x00".join(bt[i1:i2])
            pattern.append((base_cats, "", base_raw, "delete"))
        else:  # replace
            base_cats = "\x00".join(_token_category(t) for t in bt[i1:i2])
            base_raw = "\x00".join(bt[i1:i2])
            pattern.append((base_cats, repl_cats, base_raw, "replace"))
    if not pattern or len(pattern) > 10:
        return None
    # Length guard: reject when the base or resolved text is too large (the
    # pattern should be a small local edit, not a whole-file diff). Without
    # this, a whole-file base (unit.base.text is the entire file for marker
    # units) produces a few gigantic garbage opcodes that pass the op-count
    # check but corrupt the output when instantiated.
    if len(bt) > 200 or len(rt) > 200:
        return None
    # Ratio guard: reject extreme size mismatches (>5x) — a 1-line resolution
    # vs a 200-line base is almost certainly a whole-file-vs-hunk mismatch.
    if len(bt) > 0 and len(rt) > 0:
        ratio = max(len(bt), len(rt)) / min(len(bt), len(rt))
        if ratio > 5:
            return None
    return pattern

def _instantiate_pattern(
    base: str, pattern: list,
) -> str | None:
    """Apply a normalized edit pattern to a sibling's base text.

    Walks the pattern's ops: for each, looks for the donor's own tokens in
    the sibling first; an anchor the sibling spells differently (another
    identifier, another number) takes the op's category sequence against the
    sibling's token categories — the same normalization the extractor
    produced. The guard runs on what matched, tokens or categories. If found
    unambiguously, applies the edit (replace, insert, or delete). If
    ambiguous (the sequence appears multiple times) or not found, skips the
    op.

    Supports four op types (4th tuple element; legacy 3-tuples default to
    ``"replace"``):
    * ``"replace"``: replace the matched tokens with the resolved tokens.
    * ``"insert"``: insert the resolved tokens BEFORE the matched token.
    * ``"insert_after"``: insert the resolved tokens AFTER the matched
      token (a tail insert, anchored on the base's last token).
    * ``"delete"``: remove the matched tokens.

    Returns the instantiated resolved text, or None if no ops could be applied.
    """
    bt = _tokenize_for_pattern(base)
    applied = list(bt)
    cats = [_token_category(t) for t in bt]
    any_applied = False
    for entry in pattern:
        # Support both 3-tuple (legacy) and 4-tuple patterns.
        if len(entry) == 4:
            base_cats, repl_cats, base_raw, op_type = entry
        else:
            base_cats, repl_cats, base_raw = entry
            op_type = "replace"
        anchor_seq = base_cats.split("\x00") if base_cats else []
        if not anchor_seq:
            continue
        # The donor's own tokens first. A keyword or punctuation anchor is
        # the edit itself (``and`` -> ``&&``, ``;`` -> ``{};``), and a
        # keyword's category is IDENT — every identifier's — so on a sibling
        # with more than one identifier the category sequence is ambiguous
        # where the token is unique.
        anchor_toks = base_raw.split("\x00") if base_raw else []
        idx = (_find_subsequence_simple(applied, anchor_toks)
               if anchor_toks else -1)
        if idx >= 0:
            matched, hay = anchor_toks, applied
        else:
            idx = _find_subsequence_simple(cats, anchor_seq)
            matched, hay = anchor_seq, cats
        if idx < 0:
            continue
        # Ambiguity guard: skip if the sequence appears again after the match.
        next_idx = _find_subsequence_simple(hay[idx + len(matched):], matched)
        if next_idx >= 0:
            continue
        if op_type == "delete":
            del applied[idx:idx + len(matched)]
            del cats[idx:idx + len(matched)]
            any_applied = True
            continue
        # Build the replacement/insertion tokens from the category sequence.
        repl_toks = _category_seq_to_tokens(repl_cats)
        if repl_toks is None:
            continue  # can't instantiate — has IDENT/NUM we can't resolve
        repl_cats_list = [_token_category(t) for t in repl_toks]
        if op_type == "insert":
            # Insert BEFORE the anchor (don't consume the anchor).
            applied[idx:idx] = repl_toks
            cats[idx:idx] = repl_cats_list
        elif op_type == "insert_after":
            applied[idx + len(matched):idx + len(matched)] = repl_toks
            cats[idx + len(matched):idx + len(matched)] = repl_cats_list
        else:  # replace
            applied[idx:idx + len(matched)] = repl_toks
            cats[idx:idx + len(matched)] = repl_cats_list
        any_applied = True
    if not any_applied:
        return None
    return "".join(applied)

def _find_subsequence_simple(haystack: list[str], needle: list[str]) -> int:
    """Index of the first occurrence of needle in haystack, or -1."""
    if not needle:
        return 0
    n, m = len(haystack), len(needle)
    if m > n:
        return -1
    for i in range(n - m + 1):
        if haystack[i:i + m] == needle:
            return i
    return -1

def _category_seq_to_tokens(cats: str) -> list[str] | None:
    """Convert a category sequence back to concrete tokens.

    For literal patterns (punctuation/WS only), the categories ARE the tokens.
    For IDENT/NUM categories, we can't recover the original identifier —
    decline (return None) so the caller falls through to the LLM.
    """
    # If the pattern contains IDENT or NUM, we can't instantiate it — those
    # would need the sibling's specific identifier, which we don't know how
    # to place without full structural matching. The WS marker is the same
    # unrecoverable class: the category is the WORD "WS", not the whitespace
    # it stands for, and instantiating it would inject that word into the
    # sibling's text.
    if "IDENT" in cats or "NUM" in cats or "WS" in cats:
        return None
    # All-literal pattern: split by WS boundaries. The category string for
    # literals is the raw text (e.g. "{};" or "&&"). Re-tokenize it to get
    # the individual tokens.
    return _tokenize_for_pattern(cats)

#: The tokens two texts are compared by when the question is whether they
#: are the same code: a string literal is ONE token (the space inside it is
#: the literal's own), and the whitespace between tokens is no token.
_SAME_CODE_RE = re.compile(
    r'"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\''
    r'|[A-Za-z_]\w*|[0-9]+|\s+|[^\sA-Za-z0-9\'"]+')


def _code_tokens(text: str) -> list[str]:
    return [t for t in _SAME_CODE_RE.findall(text or "")
            if not t.isspace()]


def _side_that_holds(instantiated: str, *sides: str) -> "str | None":
    """The first of ``sides`` that is the same code as ``instantiated``
    (the same tokens, however they are spaced), or None when none is.

    A sibling's edit is a unit's own edit only when the result is a text
    one of the unit's sides holds: the candidate is the base with the
    sibling's change, and a unit whose sides carry another change would
    have it written over. The answer is that side's text, as the side
    spaced it."""
    want = _code_tokens(instantiated)
    if not want:
        return None
    for side in sides:
        if side and _code_tokens(side) == want:
            return side
    return None

def _strip_boundary_echo(
    resolved_text: str,
    original: str,
    marker_span: tuple[int, int] | None,
    language: str | None,
) -> tuple[str, dict] | None:
    """Pure core of the boundary-echo strip: detect and remove context-owned
    lines echoed at the splice boundary of ``resolved_text``.

    Returns ``(stripped_text, diagnostics)`` when an actionable echo is found and
    the stripped result is brace-balanced (when spliced), else ``None``. The
    diagnostics dict carries ``variant`` / ``left_overlap`` / ``right_overlap``
    for causal-attribution journaling.

    Shared by three call sites:
      - the whole-file repair loop (``_try_boundary_echo_strip``), which runs
        after a candidate passes per-unit validation but fails whole-file
        composition;
      - the per-unit pre-validation pass (``_apply_deterministic_closure``),
        which runs BEFORE per-unit syntax validation so a wrapping echo that
        would cause a parse failure is caught before escalation (closing the
        reachability gap where such echoes previously spun until the retry
        budget exhausted and escalated);
      - the unit-gate rescue (``_try_unit_gate_echo_rescue``), which runs
        AFTER a failed verify for ANY language (S30-170: the closure above is
        rust/toml-gated, so python echo failures had no deterministic arm) —
        the trim is a hypothesis the unit verify judges, accepted only on
        pass.

    S30-170: matching is WINDOWED — the echoed head/tail may equal any
    contiguous sub-run of the K-line context window, not just the flush
    lines (cython-0054's echo skipped the flush lines: comments sat directly
    above the span). Flush-adjacency is the j=len(context)-k special case.
    """
    from capybase.verification import _brace_imbalance_line
    from capybase.adapters.parsers import splice_resolution

    if marker_span is None or not resolved_text.strip():
        return None
    start, end = marker_span
    orig_lines = original.split("\n")
    resolved_lines = resolved_text.split("\n")
    K = _BOUNDARY_ECHO_CONTEXT_LINES
    context_before = orig_lines[max(0, start - K):start] if start > 0 else []
    context_after = orig_lines[end + 1:end + 1 + K] if end + 1 < len(orig_lines) else []

    left_k = _boundary_windowed_overlap_len(context_before, resolved_lines)
    right_k = (
        _boundary_windowed_suffix_overlap_len(resolved_lines, context_after)
        if context_after else 0
    )

    left_actionable = left_k > 0 and _overlap_is_actionable(resolved_lines[:left_k])
    right_actionable = right_k > 0 and _overlap_is_actionable(resolved_lines[-right_k:])
    # Paired-delimiter exception: a bare closer at the right boundary is
    # strippable when paired with an actionable left overlap (the closer of the
    # echoed opener). Mirrors prefix_dedup's strip_last case b.
    _is_closing_delim = lambda s: s.strip() in ("}", "};", ")", "]", ">", "},")
    if (not right_actionable and left_actionable and right_k > 0
            and right_k <= 2
            and all(_is_closing_delim(l) for l in resolved_lines[-right_k:] if l.strip())):
        right_actionable = True
    if not left_actionable and not right_actionable:
        return None

    def _strip(text: str, lk: int, rk: int) -> str:
        lines = text.split("\n")
        if lk > 0:
            lines = lines[lk:]
        if rk > 0 and lines:
            lines = lines[:len(lines) - rk] if rk < len(lines) else []
        return "\n".join(lines)

    if left_actionable and right_actionable:
        name, text, lk, rk = "both", _strip(resolved_text, left_k, right_k), left_k, right_k
    elif left_actionable:
        name, text, lk, rk = "left", _strip(resolved_text, left_k, 0), left_k, 0
    else:
        name, text, lk, rk = "right", _strip(resolved_text, 0, right_k), 0, right_k

    if not text.strip():
        return None  # empty result remains a failure

    # Safety: the stripped candidate spliced into the file must be brace-balanced.
    try:
        spliced = splice_resolution(original, marker_span, text)
    except Exception:  # noqa: BLE001
        return None
    if _brace_imbalance_line(spliced, language) is not None:
        return None

    return text, {"variant": name, "left_overlap": lk, "right_overlap": rk}

def _try_boundary_echo_strip(
    failures: list,
    original: str,
    accepted: list[tuple[ConflictUnit, CandidateResolution]],
    fault_idx: int,
) -> tuple[list[tuple[ConflictUnit, CandidateResolution]], dict] | None:
    """Strip context-owned lines echoed at the splice boundary.

    Generalizes ``_try_deterministic_prefix_dedup`` beyond statement-keyword
    lines: when the model's ``resolved_text`` begins (or ends) with a run of
    lines that already exist immediately outside the marker span, the splice
    produces a duplicate. This detects the overlap by exact line equality at the
    boundary and trims it from the candidate.

    Examples it catches that prefix_dedup (statement-keyword gated) misses:
      - a duplicated multi-line ``pub use crate::{...};`` block
      - a duplicated function header + body fragment
      - a duplicated closing-brace run (``}\\n}\\n}`` echoed from below the span)

    Safe by construction (the 3rd-reviewer discipline):
      - removes ONLY text that exists immediately outside the replaced span;
      - changes ONLY the generated candidate, never retained file context;
      - the caller's whole-file loop validates the stripped variant (same as
        prefix_dedup), and the strip's own splice keeps only a balanced result.

    Returns ``(accepted_list, diagnostics)`` where diagnostics carries the
    overlap lengths + accepted variant for causal-attribution journaling, or
    ``None`` to defer to the LLM repair path.
    """
    if fault_idx < 0 or fault_idx >= len(accepted):
        return None
    unit, old_cand = accepted[fault_idx]
    resolved_text = old_cand.resolved_text or ""
    stripped = _strip_boundary_echo(
        resolved_text, original, unit.marker_span, unit.language,
    )
    if stripped is None:
        return None
    text, diag = stripped

    trial_cand = old_cand.model_copy(
        update={"resolved_text": text,
                "provenance": (old_cand.provenance or "plain_llm") + "+boundary_echo_strip"},
    )

    # Keep the unit's marker_span: the echo strip is a CANDIDATE transformation
    # (removing echoed boundary lines from resolved_text), NOT a whole-file
    # replacement. Unlike brace_repair (which composes the full spliced file and
    # thus produces a complete buffer), the stripped resolved_text is still a
    # FRAGMENT that must be spliced into the original file context. Converting to
    # whole_file would write the fragment as the entire file (the check-vs-write
    # mismatch that corrupted sqlite-history-0001: a 282-byte fragment written as
    # an 11K-char file). The splice composes the stripped text with the
    # surrounding original context correctly when marker_span is preserved.
    result = [(unit, trial_cand)]
    diagnostics = {"mechanism": "boundary_echo_strip", **diag}
    return result, diagnostics

def _extract_alternates(
    outcome: UnitOutcome,
) -> tuple[list[CandidateResolution], dict | None]:
    """Extract losing cluster representatives + consensus stats from an outcome.

    When self-consistency was used and the unit escalated, the consensus
    report carries multiple clusters. The winner is already shown as the best
    candidate; the losers (other cluster representatives) are returned as
    alternates for the side-by-side review bundle. Returns ([], None) when
    no consensus was computed (single-sample or missing).
    """
    rep = outcome.consensus
    if rep is None:
        return [], None
    alternates = []
    clusters = getattr(rep, "clusters", [])
    for i, cl in enumerate(clusters):
        if i == 0:
            continue  # winner is already the best candidate
        rep_cand = getattr(cl, "representative", None)
        if rep_cand is not None and rep_cand.resolved_text:
            alternates.append(rep_cand)
    consensus = {
        "entropy": getattr(rep, "entropy", None),
        "agreement_score": getattr(rep, "agreement_score", None),
        "cluster_count": getattr(rep, "cluster_count", None),
    }
    return alternates, consensus

_IDENT_TOKEN_RE = re.compile(r"\b[A-Za-z_]\w*\b")


def _ident_set_of(text: str) -> frozenset:
    """RR40-23: the text's identifier tokens (word-bounded)."""
    return frozenset(_IDENT_TOKEN_RE.findall(text or ""))


def _has_undeclared_side_local_identifier(
    candidate: str, base: str, current: str, replayed: str,
) -> str | None:
    """Detect an identifier used in the sbcr candidate but not declared in it,
    where the identifier appears in exactly ONE side's text.

    Catches the clickhouse-0041 defect: sbcr interleaved a ``return suffix...``
    from replayed into a candidate where ``suffix`` was never declared
    (replayed's declaration was in a part the interleave dropped).

    Conservative: only checks identifiers used in ``return``/``throw``/
    ``break``/``continue`` statements — the stacking zone where sbcr is most
    likely to introduce side-local variables. An identifier is "declared" if
    it appears as a C/C++ declaration (``type name`` pattern) earlier in the
    candidate, or if it appears 3+ times (likely a parameter or member).

    Returns the undeclared identifier name, or None.
    """
    from collections import Counter as _Counter
    if not candidate:
        return None
    _term_re = re.compile(
        r"^\s*(return|throw|break|continue)\s+(.+?);", re.MULTILINE
    )
    _ident_re = re.compile(r"[A-Za-z_]\w*")
    _decl_re = re.compile(
        r"\b(?:int|long|short|char|bool|float|double|void|auto|const|unsigned|"
        r"signed|std::\w+|"
        # User-defined types: require either a capital letter (CamelCase
        # types like Foo, MyType), underscore prefix (_t types),
        # or a known lowercase typedef pattern (size_t, uint32_t, int64_t).
        # This excludes C/C++ control keywords (return, if, while, etc.)
        # which start lowercase and would wrongly match as type names.
        r"[A-Z_][A-Za-z_]\w*|"
        r"(?:size|u?int\d*|u?char|ssize|off|pid|mode|dev|time|clock)_t)"
        r"\s*[*&]*\s*([a-z_]\w*)\s*[=;,]"
    )
    declared = set(_decl_re.findall(candidate))
    all_cand_ids = _ident_re.findall(candidate)
    id_counts = _Counter(all_cand_ids)
    frequent = {ident for ident, cnt in id_counts.items() if cnt >= 3}
    declared |= frequent

    _reserved = frozenset({
        "true", "false", "nullptr", "NULL", "0", "1", "this", "self",
    })
    # RR40-23: the side token sets are loop-invariant — tokenized once
    _base_ids = _ident_set_of(base)
    _cur_ids = _ident_set_of(current)
    _rep_ids = _ident_set_of(replayed)
    for m in _term_re.finditer(candidate):
        expr = m.group(2)
        for ident in _ident_re.findall(expr):
            if ident in _reserved or ident in declared:
                continue
            # RR40-23: word-bounded token membership, not substring
            # containment — `res` in a base holding `int result = 0;`
            # counted as present-in-base (the guard went blind for
            # every short identifier that prefixes a common word).
            in_base = ident in _base_ids
            in_cur = ident in _cur_ids
            in_rep = ident in _rep_ids
            side_count = sum([in_base, in_cur, in_rep])
            # Only flag if it's in exactly one side and NOT in base — it's a
            # side-local variable whose declaration context was likely dropped.
            if side_count == 1 and not in_base:
                return ident
    return None
