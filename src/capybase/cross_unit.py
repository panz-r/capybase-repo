"""Cross-unit coherence (RF-811): coordination detection, arity mismatches, repair seeds, splice-context snippets, attribute whole-file failures.

Moved VERBATIM from orchestrator.py (byte-identical
bodies; the 2,000,000-byte tracked-file cap forced the split).
Extraction only — no behavior, contract, or journaling change.
The names stay re-importable from capybase.orchestrator (the
compatibility surface for the test suite's imports and the
monkeypatch seams that resolve through orchestrator's globals).
"""

from __future__ import annotations

from capybase.conflict_model import CandidateResolution, ConflictUnit, VerificationFailure
from capybase.context_builder import _parse_failure_line
from capybase.marker_sides import _resolved_buffer
import re

#: Regex for C/C++ local variable declarations: [modifiers] type [*&]+ name [=;{(]
_LOCAL_VAR_DECL_RE = __import__("re").compile(
    r"(?:const\s+)?(?:static\s+)?(?:inline\s+)?"
    r"(?:unsigned\s+|signed\s+)?"
    r"(?:int|long|short|char|bool|float|double|void|auto|size_t|ssize_t|"
    r"uint\d+_t|int\d+_t|std::\w+|[A-Z]\w*)"
    r"(?:\s*[*&])*\s+(\w+)\s*(?:[=;{(,])"
)

def _detect_cross_unit_coordination(
    units: list, side: str,
) -> set[str]:
    """Identifiers declared in one unit's side and used in another (same side).

    Returns the set of coordinating identifiers — variables declared in one
    conflict unit's ``side`` text and referenced in a DIFFERENT unit's ``side``
    text. This signals a deliberate cross-unit refactor (e.g., a local variable
    introduced in region 0 and consumed in regions 1+2). When one side has
    coordination and the other doesn't, the coordinated side is likely the
    intentional refactor; per-unit resolution that uniformly picked the other
    side may be wrong.
    """
    import re as _re_coord
    side_texts: list[str] = []
    for u in units:
        t = getattr(getattr(u, side, None), "text", "") or ""
        side_texts.append(t)
    # Extract declared names per unit.
    declared_per_unit: list[set[str]] = []
    for t in side_texts:
        declared_per_unit.append(set(_LOCAL_VAR_DECL_RE.findall(t)))
    # An identifier is "coordinating" if it's declared in one unit and appears
    # as a bare word in another unit's text.
    coordinating: set[str] = set()
    for i, declared in enumerate(declared_per_unit):
        for name in declared:
            if not name or len(name) < 2:
                continue
            for j, t in enumerate(side_texts):
                if i == j:
                    continue
                if _re_coord.search(rf"\b{_re_coord.escape(name)}\b", t):
                    coordinating.add(name)
                    break
    return coordinating

def _try_coordinated_side_swap(
    units: list,
    accepted: list[tuple["ConflictUnit", "CandidateResolution"]],
) -> list[tuple["ConflictUnit", "CandidateResolution"]] | None:
    """When all units took the same source-portfolio side and the OTHER side
    has cross-unit variable coordination, swap to the coordinated side.

    Per-unit resolution can't see variables declared in one conflict region
    and used in another. When it uniformly picks side A (because side B's
    per-unit compilation fails on the undeclared variable), but side B has
    a coherent cross-unit dependency (declares a variable in one unit, uses
    it in others), side B is likely the intentional refactor. Swapping all
    units to side B produces a consistent, compiling whole-file result.

    Conservative — only fires when:
    - ALL units took the SAME source-portfolio side (``current_only`` or
      ``replayed_only``), indicating uniform (likely default) side selection.
    - The OPPOSITE side has ≥1 cross-unit coordinating identifier.
    - The chosen side has NONE (asymmetric coordination).
    - ≥2 units in the file (single-unit files have no cross-unit dependency).

    Returns a new ``accepted`` list with all units swapped to the coordinated
    side, or ``None`` to keep the original.
    """
    if len(accepted) < 2:
        return None  # single unit — no cross-unit dependency possible
    from capybase.conflict_model import CandidateResolution
    provs = [getattr(c, "provenance", "") or "" for _, c in accepted]
    all_current = all(p == "deterministic_source_current_only" for p in provs)
    all_replayed = all(p == "deterministic_source_replayed_only" for p in provs)
    if not (all_current or all_replayed):
        return None  # mixed or non-portfolio provenance
    if all_current:
        chosen, opposite = "current", "replayed"
    else:
        chosen, opposite = "replayed", "current"
    # Detect coordination on both sides.
    opp_coord = _detect_cross_unit_coordination(units, opposite)
    if not opp_coord:
        return None  # opposite side has no coordination
    chosen_coord = _detect_cross_unit_coordination(units, chosen)
    if chosen_coord:
        return None  # BOTH sides coordinated — ambiguous, don't swap
    # Swap: build new accepted list with the opposite side's text.
    new_accepted: list[tuple] = []
    for unit, _ in accepted:
        side_obj = getattr(unit, opposite, None)
        side_text = getattr(side_obj, "text", "") or ""
        new_cand = CandidateResolution(
            candidate_id=f"{unit.unit_id}:{opposite}_only_coord",
            unit_id=unit.unit_id,
            model_name="coordinated_side_swap",
            resolved_text=side_text,
            provenance=f"deterministic_source_{opposite}_only",
            prompt_version=f"coord_swap.{opposite}",
        )
        new_accepted.append((unit, new_cand))
    return new_accepted

_RUST_FN_DEF_RE = re.compile(
    r"^[ \t]*(?:pub(?:\([^)]*\))?[ \t]+)?(?:const[ \t]+)?(?:async[ \t]+)?"
    r"(?:unsafe[ \t]+)?(?:extern[ \t]+\"[^\"]*\"[ \t]+)?fn[ \t]+"
    r"([A-Za-z_]\w*)",
    re.M,
)

_FREE_CALL_RE = re.compile(r"(?<![.\w:>:])([A-Za-z_]\w*)[ \t]*\(")

# RR40-31: a method receiver — self in any of Rust's borrowed/mutable
# forms (an optional lifetime rides the reference); outer attributes
# are stripped first (_strip_outer_attrs).
_RUST_RECEIVER_RE = re.compile(
    r"^(?:(?:mut\s+)?self\b|&(?:'[A-Za-z_]\w*\s+)?(?:mut\s+)?self\b)")

def _first_param(params: str) -> str:
    """The first TOP-LEVEL parameter of a raw list — a comma inside an
    attribute (`#[cfg(any(unix, windows))] self`), generics, or a string
    belongs to its parameter (RR40-31: a raw split cut the receiver's
    attribute in half and the method read as a free fn)."""
    depth = 0
    in_str = False
    prev = ""
    for k, ch in enumerate(params):
        if in_str:
            if ch == '"' and prev != "\\":
                in_str = False
        elif ch == '"':
            in_str = True
        elif ch in "([{<":
            depth += 1
        elif ch in ")]}>":
            depth = max(0, depth - 1)
        elif ch == "," and depth == 0:
            return params[:k].strip()
        prev = ch
    return params.strip()


def _strip_outer_attrs(param: str) -> str:
    """``param`` without its leading outer attributes (``#[...]``,
    bracket-balanced and string-aware: `#[doc = "x[0]"]`)."""
    s = param.lstrip()
    while s.startswith("#["):
        depth = 0
        in_str = False
        prev = ""
        end = -1
        for k, ch in enumerate(s):
            if in_str:
                if ch == '"' and prev != "\\":
                    in_str = False
            elif ch == '"':
                in_str = True
            elif ch == "[":
                depth += 1
            elif ch == "]":
                depth -= 1
                if depth == 0:
                    end = k
                    break
            prev = ch
        if end < 0:
            return s
        s = s[end + 1:].lstrip()
    return s


def _top_level_list_count(text: str, open_pos: int) -> tuple[int, int]:
    """Count the top-level elements of the ``(...)`` list opening at
    ``text[open_pos]``. Returns ``(count, close_pos)`` — count is
    commas+1 at top level (paren/angle/brace-aware, string-literal
    aware; rust generics and nested calls don't miscount), 0 for an
    empty list. ``(-1, -1)`` when the list never closes (truncated
    text — the caller declines)."""
    if open_pos >= len(text) or text[open_pos] != "(":
        return -1, -1
    depth_paren = 1
    depth_angle = 0
    depth_brace = 0
    commas = 0
    content_since_comma = False
    i = open_pos + 1
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == '"':
            j = i + 1
            while j < n and text[j] != '"':
                if text[j] == "\\":
                    j += 1
                j += 1
            i = j + 1
            content_since_comma = True
            continue
        if ch == "'":
            # Char literal ('x', '\n') vs a lifetime ('a): a lifetime is
            # never followed by the closing quote within 2 chars.
            if i + 2 < n and text[i + 2] == "'" and text[i + 1] != "\\":
                i += 3
                content_since_comma = True
                continue
            if i + 3 < n and text[i + 1] == "\\" and text[i + 3] == "'":
                i += 4
                content_since_comma = True
                continue
            i += 1  # lifetime tick — not a delimiter
            content_since_comma = True
            continue
        if ch not in " \t\r\n,(){}<>":
            content_since_comma = True
        if ch == "(":
            depth_paren += 1
        elif ch == ")":
            depth_paren -= 1
            if depth_paren == 0:
                inner = text[open_pos + 1:i]
                if not inner.strip():
                    return 0, i
                # A trailing comma (rust allows it) is not an element.
                return (
                    (commas + 1) if content_since_comma else commas), i
        elif ch == "<":
            depth_angle += 1
        elif ch == ">":
            depth_angle = max(0, depth_angle - 1)
        elif ch == "{":
            depth_brace += 1
        elif ch == "}":
            depth_brace = max(0, depth_brace - 1)
        elif (ch == "," and depth_paren == 1 and depth_angle == 0
                and depth_brace == 0):
            commas += 1
            content_since_comma = False
        i += 1
    return -1, -1

def _scan_fn_definitions(text: str) -> list[tuple[str, int, int]]:
    """Rust ``fn`` definitions in ``text``: ``(name, params, line0)`` —
    the param count from the definition's parameter list (generics
    skipped; where-clauses and bodies are not entered)."""
    out: list[tuple[str, int, int]] = []
    for m in _RUST_FN_DEF_RE.finditer(text):
        i = m.end()
        n = len(text)
        while i < n and text[i] in " \t":
            i += 1
        if i < n and text[i] == "<":
            depth = 0
            while i < n:
                if text[i] == "<":
                    depth += 1
                elif text[i] == ">":
                    depth -= 1
                    if depth == 0:
                        i += 1
                        break
                i += 1
            while i < n and text[i] in " \t":
                i += 1
        if i >= n or text[i] != "(":
            continue  # not a fn definition shape we can count
        params, _close = _top_level_list_count(text, i)
        if params < 0:
            continue
        # RR40-31: a receiver-first parameter list is a METHOD — out
        # of the free-call scope _scan_free_calls defines (a plain
        # `name(...)` call never targets it). Recording it keyed the
        # def map with the receiver-counted arity and a free call to a
        # same-named free function flagged a spurious mismatch (and
        # the reconciliation swapped a valid resolution).
        if _RUST_RECEIVER_RE.match(
                _strip_outer_attrs(_first_param(text[i + 1:_close]))):
            continue
        out.append((m.group(1), params, text.count("\n", 0, m.start())))
    return out

def _scan_free_calls(text: str) -> list[tuple[str, int, int]]:
    """Free-function call sites in ``text``: ``(name, args, line0)``.
    Method (``.name(``), path-qualified (``::name(``), turbofish
    (``name::<T>(``), macro (``name!(``) and definition sites (``fn
    name(``) are excluded — the coherence contract is about plain
    calls to unit-defined free functions."""
    out: list[tuple[str, int, int]] = []
    for m in _FREE_CALL_RE.finditer(text):
        name = m.group(1)
        head = text[:m.start(1)]
        # Definition sites: the token immediately before the name is `fn`.
        if re.search(r"\bfn\s+$", head):
            continue
        args, _close = _top_level_list_count(text, m.end() - 1)
        if args >= 0:
            out.append((name, args, text.count("\n", 0, m.start(1))))
    return out

def _cross_unit_arity_mismatches(
    original: str,
    accepted: list[tuple["ConflictUnit", "CandidateResolution"]],
    buffer: str,
    max_findings: int = 3,
) -> list[dict]:
    """Def-vs-call arity mismatches ACROSS units on the composed buffer.

    A finding fires only when a free call to a name DEFINED in one
    unit's accepted text sits inside a DIFFERENT unit's composed range
    with a different argument count (sea-orm-0019: the caller unit's
    structurally-kept 2-arg call vs the signature unit's 3-param merge,
    E0061 at the file gate). Calls in the fixed context outside every
    unit are not ours to fix (the context-merge leg's world); same-unit
    def+call is that unit's own business. Rust-only in v1 (the evidence
    class; c/cpp is a follow-up)."""
    if len(accepted) < 2:
        return []
    units = [u for u, _c in accepted]
    if (units[0].language or "") != "rust":
        return []
    def_map: dict[str, list[tuple[int, int]]] = {}
    for idx, (_u, cand) in enumerate(accepted):
        for name, params, _line in _scan_fn_definitions(
                cand.resolved_text or ""):
            def_map.setdefault(name, []).append((idx, params))
    if not def_map:
        return []
    try:
        from capybase.adapters.parsers import (
            splice_all_resolutions_with_ranges,
        )
        if any(u.marker_span is None for u in units):
            return []
        _text, entries = splice_all_resolutions_with_ranges(
            original,
            [(u.marker_span, c.resolved_text or "") for u, c in accepted],
        )
        ranges = [rng for _span, rng in entries]
    except Exception:  # noqa: BLE001 — mapping failure declines the check
        return []
    if not ranges:
        return []
    findings: list[dict] = []
    for name, args, line0 in _scan_free_calls(buffer):
        if name not in def_map or len(name) < 3:
            continue
        call_idx = next(
            (i for i, (s, e) in enumerate(ranges) if s <= line0 <= e), None)
        if call_idx is None:
            continue  # fixed-context call
        for def_idx, params in def_map[name]:
            if def_idx == call_idx:
                continue
            if args != params:
                findings.append({
                    "callee": name, "params": params,
                    "def_idx": def_idx, "args": args,
                    "call_idx": call_idx, "call_line0": line0,
                })
                if len(findings) >= max_findings:
                    return findings
                break
    return findings

_ARITY_ERROR_RE = re.compile(
    r"takes\s+(\d+)\s+arguments?\s+but\s+(\d+)\s+"
    r"(?:arguments?\s+w(?:as|ere)\s+supplied|supplied)")

def _repair_seed_in_range(failures, composed_range):
    """S30-195 Fix 2: the failures whose parsed line falls inside the
    chosen unit's composed range (EXACT bounds — a boundary line is not
    this unit's to own, the S30-195 Fix 3 alignment). Empty when none
    are in range — the caller then declines the model leg for
    context-owned failures (the mis-seed that duckdb-0002's model
    protested: 'the feedback references debug_heap_based_parser, which
    is not present in the conflict')."""
    out = []
    for f in failures or []:
        # the failure OBJECT — _parse_failure_line reads .message/.detail
        ln = _parse_failure_line(f)
        if ln is not None and composed_range[0] <= ln <= composed_range[1]:
            out.append(f)
    return out

def _failure_site_lines(f):
    """FU-S30-SEATS-1: EVERY parseable error site in one failure — the
    object's own line plus each new_errors entry's line.

    The consolidated diagnostic-delta failure packs multiple new errors
    into ONE object (message 'N new error(s): a; b' + detail.new_errors
    — both carrying '(line N)' since R-b'); a single-line parse
    classified the WHOLE object by its FIRST error, so a mixed object
    (one in-region fixable error + one out-of-region rider) went
    out-of-region and the fixable error was discarded with it — the
    polars-0015 conversion blocker (the repair seed declined
    ALL-OR-NOTHING on the mixed set). Returns [(line, source_text)]."""
    detail = getattr(f, "detail", None)
    detail = detail if isinstance(detail, dict) else {}
    msg = getattr(f, "message", "") or ""
    sites: list[tuple[int, str]] = []
    nes = detail.get("new_errors")
    if isinstance(nes, list):
        import re as _re_s
        for ne in nes:
            if not isinstance(ne, str):
                continue
            m = (_re_s.search(r"line\s+(\d+)", ne)
                 or _re_s.search(r":(\d+):\d+:\s*(?:fatal\s+)?error", ne))
            if m:
                try:
                    sites.append((int(m.group(1)), ne))
                except ValueError:
                    pass
    if not sites:
        # no fine-grained sites: the object's own (single-line) parse.
        # When new_errors DID carry lines, the object-level line
        # duplicates the first entry's and its TEXT is the packed
        # summary — not an individual error — so it must not ride a
        # split sub-failure.
        ln = _parse_failure_line(f)
        if ln is not None:
            sites.append((ln, msg))
    return sites

#: TRIAL-R46 IC21b: the seed's PROXIMITY tolerance — compilers report a
#: defective construct's error at its USE site, routinely a handful of
#: lines past the merged text (duckdb-0099: the merge's composed range
#: was ONE line, [19,19]; gcc's "no match for operator=" landed at 23
#: and "'result' was not declared" at 22 — both within 4 lines, both
#: dropped by the exact-bounds law, the seed came back empty, and the
#: exhausted merge's model round never ran: repair_seed_declined
#: out_of_region_failures -> tier-1 shipped one side). A site within
#: this many lines OUTSIDE the range rides the seed — the exact-bounds
#: law still governs BOUNDARY ownership between adjacent units (a
#: tolerant site strictly inside ANOTHER unit's range never rides
#: here; it belongs to that unit's own seed).
_SEED_PROXIMITY_TOLERANCE = 6


def _repair_seed_subset(failures, composed_range, other_ranges=None,
                        tolerance=_SEED_PROXIMITY_TOLERANCE):
    """FU-S30-SEATS-1: the seed SUBSET, per failure object.

    A failure RIDES when every parseable site is in-range (or within
    the PROXIMITY tolerance of it — IC21b's reporting-offset law,
    guarded against other units' strict ranges via ``other_ranges``),
    or when it has NO parseable site (unclassifiable is not
    context-owned — the _failure_lines_out_of_span philosophy); is
    DROPPED when every site is out-of-range (the context-owned latch
    owns it downstream); and is SPLIT into a synthesized in-region
    sub-failure when MIXED — the model sees the fixable error, the
    out-of-region riders stay with the latch. Site classification
    otherwise uses the SAME exact-bounds convention as
    _repair_seed_in_range (a boundary line is not this unit's to own).
    Returns (seed_list, {"split": n, "dropped": n, "proximal": n})."""
    lo, hi = composed_range
    others = [r for r in (other_ranges or []) if r]
    seed: list = []
    n_split = n_dropped = n_prox = 0

    def _claimed_by_other(l):
        return any(olo <= l <= ohi for olo, ohi in others)

    for f in failures or []:
        sites = _failure_site_lines(f)
        if not sites:
            seed.append(f)
            continue
        ins = [(l, t) for l, t in sites if lo <= l <= hi]
        prox = [
            (l, t) for l, t in sites
            if (lo - tolerance <= l < lo or hi < l <= hi + tolerance)
            and not _claimed_by_other(l)
        ]
        if not ins and prox:
            # IC21b: the failure rides on the reporting-offset law —
            # journaled as proximal so downstream censuses can split
            # exact-in-range from tolerance-in-range.
            n_prox += 1
            if len(prox) == len(sites):
                seed.append(f)
                continue
            # RR43-42 (RF-901): a MIXED ride (proximal sites + foreign
            # ones — a sibling-owned deep site or a far-out-of-
            # tolerance one) carries ONLY the proximal texts, exactly
            # as the split branch strips its out-of-region riders: the
            # whole failure's new_errors would hand the model feedback
            # about content its composed buffer never contained (the
            # duckdb-0002 mis-seed shape the S30-195 routing exists to
            # prevent — suspected_validator_error protests and a
            # wasted round on an unfixable side pick).
            seen_p: set[str] = set()
            texts_p: list[str] = []
            for _l, t in prox:
                if t not in seen_p:
                    seen_p.add(t)
                    texts_p.append(t)
            detail_p = getattr(f, "detail", None)
            new_detail_p = (dict(detail_p)
                            if isinstance(detail_p, dict) else {})
            new_detail_p["new_errors"] = texts_p
            prefix_p = (getattr(f, "message", "") or "").split(":", 1)[0] \
                or "error"
            seed.append(VerificationFailure(
                validator=getattr(f, "validator", "syntax") or "syntax",
                severity=getattr(f, "severity", "error") or "error",
                message=(f"{prefix_p}: {len(texts_p)} proximal error(s): "
                         + "; ".join(t[:100] for t in texts_p[:3])),
                detail=new_detail_p))
            continue
        if not ins:
            n_dropped += 1
            continue
        if len(ins) == len(sites):
            seed.append(f)
            continue
        n_split += 1
        seen: set[str] = set()
        texts: list[str] = []
        for _l, t in ins:
            if t not in seen:
                seen.add(t)
                texts.append(t)
        detail = getattr(f, "detail", None)
        new_detail = dict(detail) if isinstance(detail, dict) else {}
        new_detail["new_errors"] = texts
        prefix = (getattr(f, "message", "") or "").split(":", 1)[0] \
            or "error"
        seed.append(VerificationFailure(
            validator=getattr(f, "validator", "syntax") or "syntax",
            severity=getattr(f, "severity", "error") or "error",
            message=(f"{prefix}: {len(texts)} in-region error(s): "
                     + "; ".join(t[:100] for t in texts[:3])),
            detail=new_detail))
    return seed, {"split": n_split, "dropped": n_dropped,
                  "proximal": n_prox}


def _side_symbol_carriers(failures, accepted, language):
    """``[(failure, [unit index, ...], [symbol, ...])]`` for every failure
    that names a symbol — undeclared, implicitly declared, mismatched —
    carried by the side of at least one unit of the file.

    A diagnostic's line number is a coordinate of the file it names. The
    seed reads it against the unit's composed range, which is right for
    the unit's own file and meaningless for another's: libuv-history-0011's
    header took only the current side and dropped an enum constant the
    replayed side adds, its use failed the build in ``loop.c:204``, and
    the diagnostic was dropped as out of region against the header unit's
    ``[148, 158]`` — the unit whose side carries the symbol was never
    asked. What the diagnostic names is in the inputs: the missing symbol
    and the units' sides. A unit whose side carries it may be the one
    whose resolution dropped or changed what the symbol needed; a symbol
    no side carries stays the context's (duckdb-0002: the model protested
    a symbol "not present in the conflict").

    The symbols are the ones ``parse_missing_symbols`` reads — what the
    compiler reports missing, never the one it suggests instead. A side
    carries a symbol when the identifier stands whole in its text.
    Nothing here says which unit is asked: several carriers leave that
    undecided."""
    from capybase.verification import parse_missing_symbols

    out: list = []
    sides = []
    for unit, _cand in (accepted or ()):
        sides.append("\n".join(
            getattr(getattr(unit, arm, None), "text", "") or ""
            for arm in ("current", "replayed")))
    for f in failures or ():
        texts = [getattr(f, "message", "") or ""]
        detail = getattr(f, "detail", None)
        new_errors = detail.get("new_errors") if isinstance(detail, dict) else None
        if isinstance(new_errors, list):
            texts += [ne for ne in new_errors if isinstance(ne, str)]
        symbols = parse_missing_symbols("\n".join(texts), language)
        if not symbols:
            continue
        carriers = [
            ui for ui, side in enumerate(sides)
            if any(re.search(rf"\b{re.escape(s)}\b", side) for s in symbols)
        ]
        if carriers:
            out.append((f, carriers, symbols))
    return out


def _arity_pair_note(failures: list, original: str, accepted: list) -> str:
    """S30-180: render BOTH ends of an arity mismatch (the callee's
    definition and the mismatching call site) from the composed buffer,
    so the repair model picks the coherent end. Empty when no failure is
    E0061-shaped or the ends cannot be located."""
    msg = ""
    for f in failures or []:
        m = _ARITY_ERROR_RE.search(getattr(f, "message", "") or "")
        if m:
            msg = getattr(f, "message", "") or ""
            break
    if not msg:
        return ""
    try:
        buffer = _resolved_buffer(original, accepted)
    except Exception:  # noqa: BLE001
        return ""
    lines = buffer.split("\n")
    # The callee: a defined fn whose free calls in the buffer carry the
    # supplied-arg count while the definition carries the taken count.
    taken, supplied = None, None
    m = _ARITY_ERROR_RE.search(msg)
    if m:
        taken, supplied = int(m.group(1)), int(m.group(2))
    defs = {name: (params, ln) for name, params, ln in _scan_fn_definitions(buffer)}
    for name, args, ln in _scan_free_calls(buffer):
        if name in defs and args != defs[name][0]:
            if taken is not None and defs[name][0] != taken:
                continue
            if supplied is not None and args != supplied:
                continue
            d_ln = defs[name][1]
            c_ln = ln
            def_block = "\n".join(lines[max(0, d_ln - 1):d_ln + 4])
            call_block = "\n".join(lines[max(0, c_ln - 2):c_ln + 2])
            return (
                f"arity mismatch on `{name}` (defined with "
                f"{defs[name][0]} parameter(s), called with {args} "
                f"argument(s)). The definition:\n{def_block}\n\n"
                f"The call site:\n{call_block}\n\n"
                "Fix the COHERENT end: align the call's arguments with "
                "the definition (or vice versa) — do not orphan one end "
                "of the pair.")
    return ""

def _attribute_whole_file_failure(
    failures: list, units: list[ConflictUnit],
    composed_ranges: list[tuple[int, int, int]] | None = None,
) -> int:
    """Pick the index of the unit most likely at fault for a whole-file failure.

    Whole-file failures (cross-unit syntax errors, juxtaposition errors) are
    file-scoped, but repair is unit-scoped. Attribution reads the error line
    from the failure's ``detail`` (the splice-coherence gate records the brace-
    imbalance line; the syntax check records new-error lines) FIRST — this is
    precise. Falls back to regex-parsing the message string ("line N") for older
    failure shapes (Python SyntaxErrors). When no line is available or no span
    contains it, returns -1 (the caller decides; legacy mode maps it back to
    the last unit).

    S30-173: when ``composed_ranges`` is provided (each unit's occupied range
    in the COMPOSED buffer, from ``splice_all_resolutions_with_ranges``),
    containment is tested against THOSE instead of ``u.marker_span``. The
    error line arrives in composed coordinates; a splice that shrinks a block
    shifts surrounding context into the old span's coordinate range, making a
    context-owned failure look unit-owned (duckdb-0099: error at composed line
    23 — outside the 2-line merge's range [19,20] but inside the marker span
    [19,24] — sent the repair loop re-asking a unit that could never fix it).
    """
    if not units:
        return 0

    for f in failures:
        line = _parse_failure_line(f)
        if line is None:
            continue
        # Containment: composed ranges when the caller provided them (the
        # error line's true coordinate space), else the marker spans. Both
        # are 0-based inclusive [start, end]; the error line is 1-based.
        # composed_ranges is indexed like ``units`` (both derive from the
        # accepted list order at the single call site).
        if composed_ranges is not None:
            for i, (start, end) in enumerate(composed_ranges):
                if start + 1 <= line <= end + 1:
                    return i
            continue
        for i, u in enumerate(units):
            if u.marker_span is None:
                continue
            start, end = u.marker_span
            if start + 1 <= line <= end + 1:
                return i
    # No line attribution possible → return -1 so the caller can escalate
    # instead of blindly retrying the last unit. The old default (last unit)
    # wasted model calls on cross-unit errors that no single unit can fix.
    # When the tiered-verification time budget is NOT set (legacy mode),
    # callers map -1 back to the last-unit heuristic for backward compat.
    return -1

def _splice_context_snippet(
    failures: list, original: str,
    accepted: list[tuple[ConflictUnit, CandidateResolution]],
) -> str:
    """Build a context snippet of the spliced file around the error line.

    Enriches the whole-file repair feedback so the model sees the actual brace
    mismatch in context, not just the raw cargo message. For a multi-hunk
    conflict, the snippet is WIDENED to span the two adjacent units' marker
    spans when the error line falls at or near a hunk junction — the model
    couldn't see that unit A's ``}`` collided with unit B's structure because a
    narrow ±5 window only showed one unit's context. Returns empty string when
    no error line is available or the splice fails (the raw failures still
    reach the model; this is additive).
    """
    # Find the error line from the failures' detail (same sources as attribution).
    line: int | None = None
    for f in failures:
        detail = getattr(f, "detail", {}) or {}
        if isinstance(detail.get("brace_imbalance_line"), int):
            line = detail["brace_imbalance_line"]
            break
        elif isinstance(detail.get("preprocessor_imbalance_line"), int):
            line = detail["preprocessor_imbalance_line"]
            break
        elif isinstance(detail.get("lines"), list) and detail["lines"]:
            line = detail["lines"][0]
            break
    if line is None:
        # Fall back to regex on the message.
        import re

        for f in failures:
            m = re.search(r"line\s+(\d+)", getattr(f, "message", "") or "")
            if m:
                try:
                    line = int(m.group(1))
                    break
                except ValueError:
                    pass
    if line is None:
        return ""
    # Build the spliced file to show the actual content around the error.
    try:
        whole = _resolved_buffer(original, accepted)
    except Exception:  # noqa: BLE001 - splice may fail on bad spans
        return ""
    lines = whole.split("\n")
    # Default window: ±5 lines around the error line.
    start = max(0, line - 6)
    end = min(len(lines), line + 5)
    # Cross-hunk widening: when the error line falls at or near a hunk junction
    # (between two units' marker spans), widen the window to span BOTH adjacent
    # units so the model sees the splice boundary and both hunks' context. The
    # brace imbalance in a multi-hunk conflict lives at the junction; a narrow
    # window only shows one unit, hiding the collision.
    # Compute each unit's post-splice line range (adjusting for line-count
    # shifts from units spliced above it in document order).
    if len(accepted) > 1:
        # Sort units by original marker_span start (document order).
        indexed = sorted(
            ((i, u) for i, (u, _) in enumerate(accepted) if u.marker_span is not None),
            key=lambda t: t[1].marker_span[0],
        )
        # Post-splice line ranges via the shared splice-with-ranges helper
        # (S30-173's one source of truth for composed-coordinate ranges).
        splice_ranges: list[tuple[int, int, int]] = []  # (orig_idx, spliced_start, spliced_end)
        try:
            from capybase.adapters.parsers import (
                splice_all_resolutions_with_ranges as _splice_ranges_fn,
            )
            _rng_text, _rng_entries = _splice_ranges_fn(
                original,
                [(u.marker_span, accepted[orig_i][1].resolved_text or "")
                 for orig_i, u in indexed],
            )
            splice_ranges = [
                (orig_i, rng[0], rng[1])
                for (orig_i, _u), (_span, rng) in zip(indexed, _rng_entries)
            ]
        except Exception:  # noqa: BLE001 — widening is best-effort
            splice_ranges = []
        # Find the unit whose spliced range contains the error line (1-based),
        # and the adjacent unit (the one whose range ends just before or starts
        # just after). Widen to span both.
        err0 = line - 1  # convert to 0-based for range comparison
        for pos, (_oi, sp_start, sp_end) in enumerate(splice_ranges):
            if sp_start <= err0 <= sp_end:
                # Error is inside this unit. Check if it's near a boundary and
                # there's an adjacent unit to include.
                start = min(start, max(0, sp_start - 2))
                end = max(end, min(len(lines), sp_end + 3))
                # Include the previous unit's tail if the error is near the start.
                if err0 - sp_start <= 2 and pos > 0:
                    _, prev_start, prev_end = splice_ranges[pos - 1]
                    start = min(start, max(0, prev_start - 1))
                    end = max(end, min(len(lines), prev_end + 2))
                # Include the next unit's head if the error is near the end.
                if sp_end - err0 <= 2 and pos < len(splice_ranges) - 1:
                    _, next_start, next_end = splice_ranges[pos + 1]
                    start = min(start, max(0, next_start - 2))
                    end = max(end, min(len(lines), next_end + 2))
                break
            # Error is BETWEEN two units (in the gap). Span both neighbors.
            if pos > 0:
                _, prev_start, prev_end = splice_ranges[pos - 1]
                if prev_end < err0 < sp_start:
                    start = min(start, max(0, prev_start - 1))
                    end = max(end, min(len(lines), sp_end + 2))
                    break
    # Preprocessor widening: when the failure is a #if/#endif imbalance, widen
    # the window to the ENCLOSING conditional region. The cross-unit imbalance
    # has its matching directive outside the ±5 default window (often upstream
    # of the marker block), so the model can't see the #if/#endif pair that
    # must balance. Scan outward from the error line to the nearest depth-0
    # boundary on each side.
    _is_pp = any(
        isinstance((getattr(f, "detail", {}) or {}).get("preprocessor_imbalance_line"), int)
        for f in failures
    )
    if _is_pp and len(lines) > 0:
        err0 = line - 1
        # Scan backward from the error line to the nearest line that returns
        # preprocessor depth to 0 (the enclosing #if, or file start).
        depth = 0
        scan = min(err0, len(lines) - 1)
        for i in range(scan, -1, -1):
            s = lines[i].strip()
            if s.startswith("#"):
                d = s[1:].lstrip().split(None, 1)[0] if s[1:].lstrip() else ""
                if d in ("endif", "else", "elif"):
                    depth += 1
                elif d in ("if", "ifdef", "ifndef"):
                    depth -= 1
                    if depth <= 0:
                        start = min(start, max(0, i - 1))
                        break
        # Scan forward to the nearest #endif that closes the open conditional.
        depth = 0
        for i in range(min(err0, len(lines) - 1), len(lines)):
            s = lines[i].strip()
            if s.startswith("#"):
                d = s[1:].lstrip().split(None, 1)[0] if s[1:].lstrip() else ""
                if d in ("if", "ifdef", "ifndef"):
                    depth += 1
                elif d == "endif":
                    if depth <= 0:
                        end = max(end, min(len(lines), i + 2))
                        break
                    depth -= 1
    numbered = []
    for i in range(start, end):
        marker = " >>>" if (i + 1) == line else "    "
        numbered.append(f"{marker} {i + 1:4d} | {lines[i]}")
    return "\n".join(numbered)
