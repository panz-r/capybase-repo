"""Duplicate-definition evidence and enrichment: dropped-unit evidence, dup markers, type/function block removal, the enrichment pass (RF-811).

Moved VERBATIM from orchestrator.py (byte-identical
bodies; the 2,000,000-byte tracked-file cap forced the split).
Extraction only — no behavior, contract, or journaling change.
The names stay re-importable from capybase.orchestrator (the
compatibility surface for the test suite's imports and the
monkeypatch seams that resolve through orchestrator's globals).
"""

from __future__ import annotations

from capybase.conflict_model import CandidateResolution, ConflictUnit, VerificationFailure, VerificationResult
from capybase.langs import any_of as _lang_any_of
# The duplicate-definition vocabulary, derived from the eradicator's own
# diagnostic table (verification._DUP_DEF_DIAG_PATTERNS) plus the overload
# collision phrase — ONE table both seats read. A private copy here let
# three of the eradicator's five phrases enrich nothing: the failure was
# diagnosed but the model retried it with no existing-definition context.
from capybase.verification import _DUP_DEF_ENRICHMENT_MARKERS as _DUP_DEF_MARKERS
from capybase.verification import _PP_ELSE_ARMS
import re

def _dropped_units_for(
    unit: ConflictUnit, cand: CandidateResolution
) -> list[tuple[str, str]]:
    """The (kind, name) entities the resolution dropped, across both sides.

    Deterministic (abstract parser) — the quantitative per-side preservation signal.
    Returns [] when the structural parser is unavailable, the language isn't supported, or
    nothing structural was dropped (the critic's own message still carries the
    qualitative verdict in that case).
    """
    lang = getattr(unit, "language", None)
    if lang not in ("python", "rust"):
        return []
    try:
        from capybase.adapters import structural
    except Exception:  # noqa: BLE001
        return []
    if not structural.is_available(lang):
        return []
    base = unit.base.text or ""
    cur = unit.current.text or ""
    rep = unit.replayed.text or ""
    res = cand.resolved_text or ""
    dropped: list[tuple[str, str]] = []
    for e in (structural.dropped_entities(base, cur, res, lang) or []):
        dropped.append((e.kind, e.name))
    for e in (structural.dropped_entities(base, rep, res, lang) or []):
        if (e.kind, e.name) not in dropped:
            dropped.append((e.kind, e.name))
    return dropped

#: Warnings that drive ``risk.decide`` retries but carry concrete, actionable
#: feedback (the validator names a SPECIFIC problem: dropped entity, spurious
#: addition, dropped dependency). These are the signals the retry-seed below
#: lifts into the prompt so the model gets counterexample feedback instead of a
#: blind regeneration. ``verifier_model*`` is handled separately by
#: ``_critic_failure`` (separate budget) and is intentionally excluded here.
_ACTIONABLE_SOFT_WARNINGS: frozenset[str] = frozenset({
    "intent_coverage",          # dropped a side's added structural units (ratio)
    "unattributed_code",        # hallucinated a unit in neither side
    "both_sides_represented",   # copied one side verbatim (dropped the other)
    "preservation_heuristic",   # one-sided merge heuristic
    "referenced_symbol_dropped",  # dropped a base-referenced dependency
    "future_obligation",        # dropped a symbol a later commit needs
})

# Advisory-only validators: when hard failures (compiler/syntax errors) exist,
# these warnings are demoted to advisory — they're shown in the prompt context
# but NOT lifted to the failure list and NOT competing with the compiler error
# for the model's attention. The rationale: fix the compilation error first;
# the preservation concern may resolve itself or become moot after the fix.
# When NO hard failures exist, these remain fully actionable.
_ADVISORY_WHEN_HARD_EXISTS: frozenset[str] = frozenset({
    "preservation_heuristic",   # one-sided merge heuristic — often resolves after compile fix
    "unattributed_code",        # hallucinated unit — may disappear after structural fix
})

def _soft_warning_failures(
    validation: VerificationResult,
    *,
    hard_failures: list | None = None,
) -> list[VerificationFailure]:
    """Lift actionable soft-validator warnings into failure-shape prompt feedback.

    ``risk.decide`` retries on these warnings (``risk.py:156-213``), but the
    old retry seed only lifted ``hard_failures`` + the critic's warning. For a
    warning-driven retry that left ``failures`` empty, ``propose()`` fell
    through to ``build_resolve_prompt`` — a FRESH generation with NO feedback
    and NO memory of the rejected candidate (``prev_candidate`` is ignored
    when ``failures`` is falsy). So the model kept reproducing the same
    dropped-side merge across retries, burning a model call each time with
    zero guidance.

    This synthesizes a ``VerificationFailure`` (severity="warning") for each
    actionable warning, so ``_render_failure`` surfaces its structured
    ``detail`` (dropped entity names, ratios, etc.) in the repair prompt and
    ``propose()`` selects the targeted ``build_repair_prompt`` path against
    the previous candidate. ``verifier_model*`` warnings are excluded — they
    are handled by ``_critic_failure`` against the separate critic budget.

    ``hard_failures``: when provided and non-empty, advisory-tier validators
    (preservation_heuristic, unattributed_code) are skipped — their concerns
    are secondary to the compiler error and would just confuse the model.
    """
    has_hard = bool(hard_failures)
    out: list[VerificationFailure] = []
    for w in validation.warnings:
        if w.validator not in _ACTIONABLE_SOFT_WARNINGS:
            continue
        # Advisory tier: skip when hard failures exist (compiler error dominates).
        if has_hard and w.validator in _ADVISORY_WHEN_HARD_EXISTS:
            continue
        out.append(VerificationFailure(
            validator=w.validator,
            severity="warning",
            message=w.message,
            detail=dict(w.detail),
        ))
    return out


def _rest_definition_evidence(name_lines: dict[str, str]) -> set[str]:
    """RR29-31/32: the rest-of-file names that count as DUPLICATE
    EVIDENCE for a removal decision or a side recommendation.

    ``_extract_definition_names`` (the broad cross-reference) admits
    ``;``-terminated DECLARATIONS and scope-qualified methods
    (``void Baz::helper() {``) alongside real top-level definitions —
    fine for prompt enrichment, wrong as the sole evidence for
    excising a side's code: a genuinely new implementation colliding
    with a forward declaration or another class's same-name method
    reads as "duplicate" and is silently removed (the file's own ban:
    "false positives from same-name methods in different classes").
    This view keeps only unqualified brace-bodied lines. Known
    residual, accepted deliberately: an INDENTED in-class method
    definition has no scope signal on its stripped line and still
    counts — the compiler-guided removal path (gcc must NAME the
    symbol) stays the backstop there.
    """
    out: set[str] = set()
    for n, ln in name_lines.items():
        if ln.rstrip().endswith(";"):
            continue  # declaration, not a definition
        head = ln.split("(")[0].rstrip()
        tok = head.rsplit(None, 1)[-1] if head else ""
        if "::" in tok:
            continue  # a qualified method — another scope's symbol
        out.add(n)
    return out

#: Statement heads a definition's return-type prefix never ends with. The
#: expression characters below refuse most control statements; a paren-less
#: one — Go's and Rust's ``if f(x) > 0 {`` — carries none of them.
_STATEMENT_HEADS = frozenset({
    "if", "else", "elif", "for", "while", "switch", "case", "do", "return",
    "catch", "except", "with", "go", "defer", "await", "yield", "new"})


def _control_or_expression_prefix(prefix: str) -> bool:
    """Does the text before a name on its line bind a control statement or
    an expression rather than a definition? It holds one of ``=(,?+-/!|&``,
    or its last word is a statement head. One test for the removal arm
    and the note's definition finder, which spelled it separately."""
    if any(ch in prefix for ch in "=(,?+-/!|&"):
        return True
    return prefix.split()[-1] in _STATEMENT_HEADS


def _remove_duplicate_function_blocks(
    text: str, fn_names: set[str],
) -> str | None:
    """Remove duplicate function DEFINITION blocks from ``text``.

    For each name in ``fn_names``, finds the function's signature line (return-
    type prefix + name + ``(``), tracks the brace depth to the matching closing
    ``}``, and removes the entire block (signature through closing brace +
    trailing blank line). Returns the repaired text, or ``None`` if no blocks
    were removed.

    Safety: this removes from the CANDIDATE (the new, untested merge). The
    EXISTING definition elsewhere in the file is untouched — it's the well-
    tested version that remains after the duplicate is removed. gcc identified
    the specific function; this is compiler-guided, not regex-guessed.
    """
    if not text or not fn_names:
        return None
    lines = text.split("\n")
    # RR40-34: the brace walk counts MASKED braces — a '}' inside a
    # string literal (printf("}\n")) closed the block early and the
    # excision amputated the function mid-body; a '{' in a comment
    # held depth open past the closer and swallowed the functions
    # below (the length-preserving mask keeps the line grid).
    from capybase.verification import _mask_strings_and_comments
    masked = _mask_strings_and_comments(text, "c").split("\n")
    removals: list[tuple[int, int]] = []  # (start, end_inclusive)
    for target in fn_names:
        # RR29-30: word-boundary signature match — the raw substring
        # test found target="init" inside "void reinit_cache(int n) {"
        # and excised the WRONG function; the name must start on a
        # word boundary and open the argument list.
        sig_re = re.compile(rf"\b{re.escape(target)}\s*\(")
        for i, ln in enumerate(lines):
            m = sig_re.search(ln)
            if m is None:
                continue
            stripped = ln.strip()
            if stripped.endswith(";"):
                continue  # declaration, not definition
            # Require a return-type prefix before the name (not a bare call).
            idx = m.start()
            prefix = ln[:idx].strip()
            # a prefix that binds a control statement (`if (x(1)) {`,
            # `if x(1) > 0 {`) or an expression, not a definition — the
            # excision then walked braces from the control statement's
            # opener and removed the whole if block
            if prefix and _control_or_expression_prefix(prefix):
                continue
            if not prefix:
                # Multi-line signature: return type on the previous line,
                # function name on this line. Common in the model's merges.
                if i > 0:
                    prev = lines[i - 1].strip()
                    if (prev and not prev.startswith(("//", "/*", "*"))
                            and not prev.endswith((";", "{", "}", ","))):
                        pass  # previous line looks like a return type
                    else:
                        continue
                else:
                    continue
            # Skip if this line is inside a removal range already found.
            # Skip if this line is inside a removal range already found.
            # For multi-line signatures, also check the previous line.
            block_start = i - 1 if not prefix else i
            if any(s <= block_start <= e or s <= i <= e for s, e in removals):
                continue
            # Find the matching closing brace.
            depth = 0
            found_open = False
            end = i
            for j in range(i, len(lines)):
                for ch in masked[j]:
                    if ch == "{":
                        depth += 1
                        found_open = True
                    elif ch == "}":
                        depth -= 1
                        if found_open and depth == 0:
                            end = j
                            break
                if found_open and depth == 0:
                    break
            else:
                continue  # unbalanced — skip this match
            removals.append((block_start, end))
            break  # first match per name
    if not removals:
        return None
    # Remove blocks in reverse order (so indices stay valid).
    removals.sort(reverse=True)
    for start, end in removals:
        # Also remove one trailing blank line if present.
        if end + 1 < len(lines) and not lines[end + 1].strip():
            del lines[start:end + 2]
        else:
            del lines[start:end + 1]
    return "\n".join(lines)

#: A type definition's opening line: ``enum class X``, ``enum X``,
#: ``struct X``, ``class X`` (brace-bodied) or ``using X =`` (single-line).
_TYPE_DEF_START = re.compile(
    r"^\s*(?:enum(?:\s+class)?|struct|class)\s+(\w+)\b|^\s*using\s+(\w+)\s*=")

def _extract_type_definition_names(lines: list[str]) -> set[str]:
    """Names of type definitions among ``lines`` (enums, structs, classes,
    using-aliases). The type-level analog of ``_extract_definition_names``
    (which is function-oriented) — a header candidate that re-declares an
    enum the rest of the file already defines fails the standalone compile
    with "multiple definition of 'enum class X'" (prusaslicer-0008's
    header-CEGIS-cap escalate: the function-only removal saw nothing)."""
    names: set[str] = set()
    for ln in lines:
        m = _TYPE_DEF_START.match(ln)
        if m:
            names.add(m.group(1) or m.group(2))
    return names

def _rest_type_definition_evidence(lines: list[str]) -> set[str]:
    """RR31-08: the rest-of-file type names that count as DUPLICATE
    EVIDENCE for the removal decision. The broad extractor admits
    `class Peer;` FORWARD DECLARATIONS (no brace), and the removal arm
    then excised a candidate's genuinely-new DEFINITION on the
    strength of a bare declaration (RR29-31's own bar: declarations
    are not definitions). Brace bodies need a `{` on the matched line
    or the next non-blank line (the Allman-aware form _c_rawline_dupes
    uses); one-line `using` aliases are definitions as they stand."""
    names: set[str] = set()
    for i, ln in enumerate(lines):
        m = _TYPE_DEF_START.match(ln)
        if not m:
            continue
        if m.group(2):          # using-alias: complete on the line
            names.add(m.group(2))
            continue
        if "{" in ln:
            names.add(m.group(1))
            continue
        for nxt in lines[i + 1:i + 3]:
            if not nxt.strip():
                continue
            if nxt.lstrip().startswith("{"):
                names.add(m.group(1))
            break
    return names

def _remove_duplicate_type_blocks(text: str, names: set[str]) -> str | None:
    """Remove duplicate TYPE definition blocks from ``text``.

    For each name in ``names``, finds the definition's opening line and
    removes through the matching close (``};`` for brace bodies, the line
    itself for ``using`` aliases), plus one trailing blank line. Same
    safety doctrine as :func:`_remove_duplicate_function_blocks`: removes
    from the CANDIDATE only — the existing definition elsewhere in the
    file stays. Returns the repaired text, or None when nothing matched.
    """
    if not text or not names:
        return None
    lines = text.split("\n")
    # RR40-34: masked braces (the function sibling's comment)
    from capybase.verification import _mask_strings_and_comments
    masked = _mask_strings_and_comments(text, "c").split("\n")
    out: list[str] = []
    i = 0
    removed = 0
    while i < len(lines):
        m = _TYPE_DEF_START.match(lines[i])
        name = (m.group(1) or m.group(2)) if m else None
        if name in names:
            if m.group(2):  # `using X = ...;` — single line
                i += 1
                removed += 1
                continue
            # RR29-44: a forward DECLARATION (struct Peer;) — the
            # function sibling's own guard. The brace scan starting
            # here never opens and swallowed lines until the next
            # balanced brace group ANYWHERE below (an unrelated
            # helper's body rode along, compiler-attribution
            # laundered by the passing verify).
            if lines[i].strip().endswith(";") and "{" not in lines[i]:
                out.append(lines[i])
                i += 1
                continue
            depth = 0
            seen_open = False
            start = i
            while i < len(lines):
                depth += masked[i].count("{") - masked[i].count("}")
                seen_open = seen_open or "{" in masked[i]
                i += 1
                if seen_open and depth <= 0:
                    break
            if not seen_open:
                # never opened — not a removable definition; emit the
                # scanned lines untouched
                out.extend(lines[start:])
                break
            if i < len(lines) and not lines[i].strip():
                i += 1  # swallow the orphaned blank line
            removed += 1
            continue
        out.append(lines[i])
        i += 1
    return "\n".join(out) if removed else None

def _name_starts(line: str, name: str) -> list[int]:
    """Where ``name`` stands on its own in ``line``: the character on
    either side is not an identifier character, so ``init`` is not
    found inside ``reinit_cache``, nor ``queue`` inside ``queue_t``.
    """
    out: list[int] = []
    start = 0
    while (idx := line.find(name, start)) >= 0:
        end = idx + len(name)
        before = line[idx - 1] if idx else ""
        after = line[end:end + 1]
        if not _is_ident_char(before) and not _is_ident_char(after):
            out.append(idx)
        start = idx + 1
    return out


def _is_ident_char(ch: str) -> bool:
    return bool(ch) and (ch.isalnum() or ch == "_")


def _find_def_context(
    lines: list[str], fn_name: str, *, width: int = 8,
) -> tuple[int, str] | None:
    """Grep ``lines`` for ``fn_name``'s DEFINITION; return ``(1-based line, src)``.

    Lightweight (regex, no treesitter): finds the first line that is a real
    definition/declaration signature — a return-type prefix before the name, a
    parameter list, and a ``{`` body (same line or next non-blank line) — then
    returns ``width`` lines of surrounding source. This is the definition
    context appended to duplicate-def CEGIS feedback so the model can SEE the
    function it must not re-define (the original may be thousands of lines
    outside the conflict hunk).

    Crucially skips CALL sites (``…name(…);``) and bare calls — these appear
    BEFORE the definition in source order, so a naïve "first line with name+("
    grep would surface a call, not the conflicting definition. The name must
    stand on its own (:func:`_name_starts`): ``init`` found only inside
    ``reinit_cache`` is that function's line, not the definition sought.
    """
    for i, ln in enumerate(lines):
        if "(" not in ln:
            continue
        stripped = ln.strip()
        # Skip call/declaration statements (end with ';').
        if stripped.endswith(";"):
            continue
        for idx in _name_starts(ln, fn_name):
            # Require a return-type prefix before the name (not a bare call at
            # the start of the line, e.g. ``log_error(msg);``).
            if not ln[:idx].strip():
                continue
            # The removal arm's test: a prefix that binds a control
            # statement (``while (f(x) > 0) {``, ``if f(x) > 0 {``) or an
            # expression is not a definition's return type — the note
            # then named the loop as the existing definition and showed
            # the loop body as the code the model must not re-state.
            if _control_or_expression_prefix(ln[:idx].strip()):
                continue
            # Confirm a definition body: '{' on the same line after the closing
            # ')', or the next non-blank line starts with '{'.
            paren_end = stripped.rfind(")")
            if paren_end != -1 and "{" in stripped[paren_end:]:
                pass  # brace-on-same-line definition
            else:
                j = i + 1
                while j < len(lines) and not lines[j].strip():
                    j += 1
                if j >= len(lines) or not lines[j].strip().startswith("{"):
                    continue  # not a definition body — this spelling is done
            ctx_s = max(0, i - 1)
            ctx_e = min(len(lines), i + width)
            ctx = "\n".join(f"  {lines[k]}" for k in range(ctx_s, ctx_e))
            return i + 1, ctx
    return None

def _enrich_duplicate_definition_failures(
    unit: "ConflictUnit", cand: "CandidateResolution",
    validation: "VerificationResult",
) -> None:
    """Append existing-definition source to duplicate-def failures (in place).

    gcc reports "cannot be overloaded" / "redefinition" with only the symbol
    name — the model knows a function is duplicated but can't see WHERE the
    conflicting definition is (it may be 10K lines outside the conflict hunk).
    This mutates each such failure's ``message`` to include the existing
    definition's source, so the very first CEGIS retry gives the model the code
    it must not re-define.

    Three passes:

    1. **Single-symbol** — the function gcc named. Extracted from gcc's
       fully-qualified path (``::get_cbor_float_prefix(``); grepped in the file.

    2. **Multi-symbol** — gcc stops at the FIRST overload conflict, but the
       candidate often defines a FAMILY of functions that all already exist
       (e.g. ``get_{cbor,msgpack,ubjson}_float_prefix`` × {float,double}).
       This pass scans the candidate for ALL function definitions and
       cross-references each against the non-conflict part of the file so one
       retry can fix them all at once (instead of one-per-iteration, which
       exhausts the header retry cap of 1).

    3. **Side attribution** — the model often fails not because it lacks the
       duplicate LIST but because the prompt's obligation block says
       "CURRENT must preserve: added get_cbor_float_prefix" — actively fighting
       the correct resolution. When one side's function additions are ALL
       duplicates and the other side is clean (or deleted the block), this pass
       reframes the note as a **conclusion-first recommendation**: "accept the
       deletion" / "prefer the other side." It explicitly states the "must
       preserve" obligation is INCORRECT for these functions. Without this, a
       4B model oscillates between the duplicate candidate and an empty one.

    Idempotent. No-op when the candidate is empty, the file is empty, or no
    duplicate-def failure exists.
    """
    if validation.passed or not getattr(validation, "hard_failures", None):
        return
    res_text = getattr(cand, "resolved_text", "") or ""
    if not res_text.strip():
        return
    orig_text = getattr(unit, "original_worktree_text", "") or ""
    if not orig_text.strip():
        return

    try:
        from capybase.structural_resolver import _extract_definition_names
    except Exception:  # noqa: BLE001 - enrichment degrades gracefully
        _extract_definition_names = None

    # Idempotency: skip failures already carrying any enrichment NOTE form.
    # Covers the legacy "NOTE: This/These function(s)" and the new conclusion-
    # first "NOTE — RESOLVE BY / PREFER THE / DUPLICATE DEFINITIONS" headers.
    _ENRICHED_TAGS = (
        "NOTE: This function already exists",
        "NOTE: These functions",
        "NOTE \u2014 RESOLVE BY",
        "NOTE \u2014 PREFER THE",
        "NOTE \u2014 DUPLICATE DEFINITIONS",
    )
    orig_lines = orig_text.split("\n")

    # The "rest of file": orig_text MINUS the unit's own conflict region. The
    # candidate replaces ``marker_span``, so a function defined there is not a
    # duplicate of itself — only definitions OUTSIDE the region count.
    rest_lines = orig_lines
    ms = getattr(unit, "marker_span", None)
    if ms is not None:
        _s, _e = ms[0], ms[1]
        rest_lines = orig_lines[:max(0, _s)] + orig_lines[min(len(orig_lines), _e + 1):]

    rest_defs = (_extract_definition_names(rest_lines)
                 if _extract_definition_names is not None else {})

    def _rest_hit(fn: str) -> "tuple[int, str] | None":
        # grep the excised rest-of-region lines and remap the hit back
        # to the ORIGINAL file's coordinates (the region [s, e] was
        # excised; lines after it shift down by its width). Both note
        # passes ride this: grepping the full marker-laden orig_lines
        # bound the FIRST match, the IN-REGION copy (the one the
        # candidate is replacing), not the definition that lives
        # outside the region.
        hit = _find_def_context(rest_lines, fn)
        if not hit:
            return None
        _ln, _ctx = hit
        if ms is not None and _ln - 1 >= ms[0]:
            _ln += ms[1] + 1 - ms[0]
        return (_ln, _ctx)

    for f in validation.hard_failures:
        fmsg = getattr(f, "message", "") or ""
        if any(_tag in fmsg for _tag in _ENRICHED_TAGS):
            continue  # already enriched (e.g. by a prior validation reuse)
        fmsg_n = fmsg.replace("\u2018", "'").replace("\u2019", "'")
        if not any(m in fmsg_n for m in _DUP_DEF_MARKERS):
            continue

        # --- Pass 1+2: collect ALL duplicate functions (name -> (line, src)) ---
        dupes: dict[str, tuple[int, str]] = {}  # name -> (1-based line, context)

        # Pass 1: the function gcc named.
        # RR29-62: the rest-of-region guard pass 2 carries — grepping
        # the full marker-laden orig_lines bound the FIRST match, the
        # IN-REGION copy (the one the candidate is replacing), so the
        # CEGIS note pointed the model at the copy it was authoring
        # instead of the thousands-of-lines-away real definition.
        fm = re.search(r"::(\w+)\(", fmsg_n)
        if fm:
            fn = fm.group(1)
            hit = _rest_hit(fn)
            if hit:
                dupes[fn] = hit

        # Pass 2: all candidate functions that already exist in the file.
        if _extract_definition_names is not None:
            cand_defs = _extract_definition_names(res_text.split("\n"))
            for cname in cand_defs:
                if cname in dupes:
                    continue
                if cname not in rest_defs:
                    continue
                hit = _rest_hit(cname)
                if hit:
                    dupes[cname] = hit

        if not dupes:
            continue

        # --- Pass 3: side attribution + conclusion-first recommendation ---
        rec = _dup_def_side_recommendation(
            unit, set(dupes), rest_defs, _extract_definition_names)

        # Build the note. When side attribution succeeds, lead with the
        # actionable conclusion (accept deletion / prefer side) and explicitly
        # state the "must preserve" obligation is incorrect. Otherwise fall
        # back to the prohibition framing.
        dupe_lines = [
            f"  - {name} (defined at line {ln})"
            for name, (ln, _) in dupes.items()
        ]

        if rec is not None:
            side, other, other_empty, _side_dupe_names = rec
            if other_empty:
                header = (
                    f"NOTE \u2014 RESOLVE BY ACCEPTING THE {other} SIDE'S "
                    f"DELETION:"
                )
                tail = (
                    f"\n\nThe {other} side deleted this duplicate block. "
                    f"Since these functions are already defined at the lines "
                    f"above, output EMPTY resolved_text (accept the deletion). "
                    f"Do NOT include any of these function definitions in your "
                    f"merge."
                )
            else:
                header = f"NOTE \u2014 PREFER THE {other} SIDE:"
                tail = (
                    f"\n\nPrefer the {other} side's content for this region; "
                    f"do NOT include the {side} side's duplicate functions."
                )
            body = (
                f"The {side} side's \"must preserve\" obligation for these "
                f"functions is INCORRECT \u2014 they are duplicate definitions "
                f"that already exist elsewhere in this file, not unique "
                f"additions:\n"
                + "\n".join(dupe_lines)
                + tail
            )
        else:
            header = (
                "NOTE \u2014 DUPLICATE DEFINITIONS "
                "(these already exist elsewhere in this file):"
            )
            # Fallback: show source for the gcc-reported function (first entry)
            # to help the model understand what to omit.
            src_block = ""
            if dupes:
                _first_name = next(iter(dupes))
                _ln, _ctx = dupes[_first_name]
                src_block = f"\n\nExisting definition of {_first_name}:\n{_ctx}"
            body = (
                "Your merge re-defines functions that already exist in the "
                "non-conflicting part of this file:\n"
                + "\n".join(dupe_lines)
                + src_block
                + "\n\nRemove every duplicate definition from your merge \u2014 "
                "the existing definitions are kept."
            )

        f.message = f"{fmsg}\n\n{header}\n{body}"

def _dup_def_side_recommendation(
    unit: "ConflictUnit",
    dup_names: set[str],
    rest_defs: dict[str, str],
    extract_fn: "callable | None",
) -> tuple[str, str, bool, list[str]] | None:
    """Attribute duplicate functions to a conflict side and recommend an action.

    Returns ``(dup_side, clean_side, clean_side_empty, dup_names_from_side)``
    when one side's function additions are ALL duplicates and the other side is
    clean — so the note can recommend accepting the clean side. Returns ``None``
    when attribution is inconclusive (both sides have duplicates, neither is
    fully duplicates, or the unit is a whole-file conflict where side text IS
    the full file and the cross-reference is meaningless).

    ``dup_side``/``clean_side`` are ``"CURRENT"`` / ``"REPLAYED"``.
    ``clean_side_empty`` is True when the clean side deleted the block
    (modify/delete conflict) — the recommendation becomes "accept the deletion"
    rather than "prefer the clean side's content."
    """
    if extract_fn is None:
        return None
    ms = getattr(unit, "marker_span", None)
    if ms is None:
        return None  # whole-file unit — side text is the full file

    cur_text = getattr(getattr(unit, "current", None), "text", "") or ""
    rep_text = getattr(getattr(unit, "replayed", None), "text", "") or ""
    cur_defs = set(extract_fn(cur_text.split("\n")))
    rep_defs = set(extract_fn(rep_text.split("\n")))

    # RR29-32: this recommendation feeds a DETERMINISTIC empty-accept —
    # the evidence bar is definition-only. The broad bare-name view
    # counted a single collision with a rest-of-file DECLARATION (or
    # another scope's qualified method) as "ALL duplicates", and the
    # current side's genuinely new function was erased on the
    # unverified claim (the decline law: ambiguous attribution is
    # never resolved by a deterministic accept).
    real_rest = _rest_definition_evidence(rest_defs)
    cur_dupes = {n for n in cur_defs if n in real_rest}
    rep_dupes = {n for n in rep_defs if n in real_rest}

    # One side's function additions are ALL duplicates; the other is clean.
    if cur_dupes and cur_dupes == cur_defs and not rep_dupes:
        return ("CURRENT", "REPLAYED", not rep_text.strip(), sorted(cur_dupes))
    if rep_dupes and rep_dupes == rep_defs and not cur_dupes:
        return ("REPLAYED", "CURRENT", not cur_text.strip(), sorted(rep_dupes))
    return None

def _shared_context_duplicate_definitions(
    original: str, language: str | None,
) -> list[str]:
    """Repeated TOP-LEVEL definitions in the marker file's shared context.

    The dup-pathology takeover's trigger: content outside every marker
    span that no per-region resolution can remove. The premise — "a
    compilable unit cannot define the same signature twice" — holds ONLY
    for top-level definitions, so counting is scoped accordingly (three
    classes of LEGAL textual repeats taught the hard way, each by a
    corpus oracle the detector wrongly fired on):

    - SCOPED repeats: an identical signature line in different impls /
      traits / classes (rust ``fn fmt`` in every Debug impl; C++
      ``parse()`` in every formatter) — skipped by brace-depth tracking
      (only depth-0 items count), with string/char literals stripped so
      format braces don't skew the count.
    - PREPROCESSOR alternatives: ``#else``/``#elif``/``#elifdef``/
      ``#elifndef`` arms are mutually-exclusive definitions (redis's
      two ``setupSigSegvAction`` bodies) — later arms of any enclosing
      conditional are not counted.
    - PYTHON: exempt entirely — redefinition is legal Python
      (shadowing never fails compilation), so the premise itself fails.

    Definition lines are matched per language family and keyed by their
    whitespace-normalized text, so legitimate overloads (different
    params) don't fire. Returns the duplicated keys (empty = healthy).
    """

    lang = (language or "").lower()
    if lang in ("cpp", "c", "c++", "cxx", "cc", "hpp", "h"):
        patterns = [re.compile(
            r"^\s*(?:(?:static|inline|constexpr|virtual|explicit)\s+)*"
            r"(?:[A-Za-z_][\w:<>]*\s+)+\**[A-Za-z_]\w*\s*\([^;{}]*\)\s*"
            r"(?:const\s*)?(?:noexcept\s*)?\{\s*$")]
        skip_names = {"if", "for", "while", "switch", "catch", "do", "else",
                      "return", "sizeof", "typeof"}
    elif lang in _lang_any_of("rust"):
        patterns = [
            re.compile(r"^\s*(?:pub\s+)?(?:\w+\s+)*fn\s+\w+[^{]*\{\s*$"),
            re.compile(r"^\s*(?:pub\s+)?(?:struct|enum|trait)\s+\w+"),
        ]
        skip_names = set()
    elif lang in _lang_any_of("python"):
        # Redefinition is legal Python (shadowing) — the trigger's
        # premise fails; never fire for python.
        return []
    else:
        return []

    # Strings, then EXACT char literals ('x' is one char or an escape;
    # a greedy any-length match lets a lifetime's apostrophe eat text
    # to the next quote and corrupt the depth count), then remaining
    # lifetime apostrophes dropped so they can never pair.
    _str_re = re.compile(r'r#*"(?:[^"\\]|\\.)*"')
    _chr_re = re.compile(r"'(?:\\.|[^\\'])'")
    _lt_re = re.compile(r"'(?=\w)")

    from capybase.adapters.parsers import is_marker_line as _marker_kind
    counts: dict[str, int] = {}
    in_conflict = False
    depth = 0
    pp_stack: list[bool] = []  # per enclosing conditional: else-arm seen?
    for line in original.split("\n"):
        _mk = _marker_kind(line)
        if _mk == "<<<<<<<":
            in_conflict = True
            continue
        if _mk == ">>>>>>>":
            in_conflict = False
            continue
        stripped = line.strip()
        # Preprocessor conditionals: track alternative arms; directives
        # never count as definitions and never carry braces.
        if stripped.startswith("#"):
            d = stripped.lstrip("#").strip().split()
            if not d:
                continue
            head = d[0]
            if head in ("ifdef", "ifndef", "if"):
                pp_stack.append(False)
            elif head in _PP_ELSE_ARMS:
                if pp_stack:
                    pp_stack[-1] = True
            elif head == "endif":
                if pp_stack:
                    pp_stack.pop()
            continue
        # Depth from the literal-stripped line (the definition line's own
        # opening brace must not exclude it — count patterns at the depth
        # BEFORE the line's delta).
        bare = _lt_re.sub(
            "", _chr_re.sub("''", _str_re.sub('""', line)))
        at_top = depth == 0
        in_alt_arm = any(pp_stack)
        depth += bare.count("{") - bare.count("}")
        if in_conflict or _mk == "=======" or not at_top \
                or in_alt_arm:
            continue
        for pat in patterns:
            if pat.match(line):
                name = re.search(r"[A-Za-z_]\w*\s*\(", line)
                if name and name.group().rstrip(" (") in skip_names:
                    break
                key = re.sub(r"\s+", " ", line).strip()
                counts[key] = counts.get(key, 0) + 1
    if depth != 0:
        # Unbalanced brace count ⇒ the depth tracking itself was fooled
        # (raw strings, quote-heavy derive code) — the counts are
        # unreliable, so decline the trigger. Balanced files keep full
        # detection; the failure direction is under-firing, which only
        # skips an aggressive whole-file takeover.
        return []
    return [k for k, n in counts.items() if n > 1]
