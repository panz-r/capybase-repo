"""Deterministic named-field union editor.

Inserts struct fields that the model dropped by copying one side. When
CURRENT adds ``timeout: Duration`` and REPLAYED adds ``_marker: PhantomData``
to the same struct, the union preserves both additions.

Design contract (same as all Tier-A primitives):
  - **deterministic, idempotent, transactional, conservative.**
  - Uses :func:`brace_utils.find_container_close_line` to locate insertion point.
  - Tuple structs → AMBIGUOUS (fields are positional, not named).
  - Same field name → exclusive (left to the model).
  - ``repr(C)``/``repr(packed)``/serialization attrs → Tier-B risk_flags.
  - Pure of I/O; cargo/rustc remains authoritative after the edit.

Stage 3 (the SWITCH, primitive #2 of 5): the KeyedCollectionMerge
engine is the authoritative implementation. This module supplies only
the struct-field codec (the language/construct half); the lifecycle
(filter → idempotency → sequential transactional edits → local
validity → certificate) lives in :mod:`capybase.keyed_collection`.
The codec was shadow-verified at 6/6 agreement with the original
inline lifecycle before the switch.
"""

from __future__ import annotations

import re

from capybase.import_union import ImportUnionResult, RISK_TIER_A
from capybase.brace_utils import _mask_strings_and_comments
from capybase.brace_utils import find_container_close_line
from capybase.union_text import file_eol


def _normalize(line: str) -> str:
    return " ".join(line.split())


#: Matches a struct field declaration: [pub] name: Type
#: Captures the field name and the full field text.
_FIELD_RE = re.compile(
    # TRIAL-R41 fix 10: `name:` never the head of a `::` path —
    # `Command::Commit{commit_ts, ..} => {` (a match arm) read as field
    # `Command` of type `:Commit{…} => {`
    r"^(\s*)(?:pub(?:\s*\([^)]*\))?\s+)?([A-Za-z_]\w*)\s*:(?!:)\s*(.+?)\s*,?\s*$"
)

#: Matches a struct header: [pub] struct Name[<generics>] {
_STRUCT_HEADER_RE = re.compile(
    r"^(\s*)(?:pub(?:\s*\([^)]*\))?\s+)?struct\s+([A-Za-z_]\w*)"
)

#: Detects repr/serialization attributes (order-sensitive → Tier-B)
_ORDER_SENSITIVE_ATTR_RE = re.compile(
    r"#\s*\[repr\s*\(|#\s*\[serde\s*\("
)


def _field_name(line: str) -> str | None:
    """Extract the field name from a struct field line.

    ``    timeout: Duration,`` → ``timeout``
    ``    pub stream: S,`` → ``stream``
    Returns None for non-field lines (comments, blank, braces, attributes).
    """
    m = _FIELD_RE.match(line)
    return m.group(2) if m else None


def _is_tuple_struct(header: str) -> bool:
    """True for ``struct Foo(...)`` — tuple structs have positional fields.

    RR15-45: generic parameters are stripped first — a named-field
    struct with trait bounds carrying parens (``struct H<F: Fn(i32) ->
    i32> {``) is NOT a tuple struct; the old raw scan saw Fn's parens
    and declined the union, forcing an LLM call for a deterministic
    merge.
    RR20-74: the same parens live in trailing WHERE clauses (``struct
    Worker<F> where F: Fn(Job) -> Result<()> {``) — angle stripping
    can't touch them, so the where clause is cut from the head before
    the paren scan. ``where`` is a reserved word in Rust: a bare
    lowercase ``where`` can only be the clause keyword, never an
    identifier in the head."""
    stripped = re.sub(r"<[^<>]*>", "", header)
    while "<" in stripped and ">" in stripped:
        stripped = re.sub(r"<[^<>]*>", "", stripped)
    if "struct" not in stripped:
        return False
    head = stripped.split("struct", 1)[1].split("{", 1)[0]
    head_no_where = re.split(r"\bwhere\b", head, maxsplit=1)[0]
    return "(" in head_no_where


def _field_codec():
    """The struct-field codec for the KeyedCollectionMerge engine.

    Carries the EXACT semantics of the original inline lifecycle
    (shadow-verified at 6/6 agreement before the switch):

    - ``already_present`` always False — the original code decided
      idempotency inside the insert attempt: the scope-qualified
      collision check (per-destination-struct, claim-3 fix) returns
      "no safe insertion" for an existing field, which surfaces as
      ``unresolved`` rather than an early idempotent exit. The
      engine's pre-check must not front-run that decision.
    - ``local_validity`` always True — the original had NO local
      validity gate; candidate text mid-repair may be legitimately
      unbalanced, and the zero-regression bar for the switch forbids
      new BLOCKED paths.
    - ``risk_flags`` accumulates on the codec instance (one
      ``order_sensitive_attribute`` per insert attempt into a struct
      carrying repr/serde attributes — duplicates preserved, matching
      the original's per-field append).
    """

    class _StructFieldCodec:
        def __init__(self) -> None:
            self.risk_flags: list[str] = []

        def applicable_obligations(self, obligations):
            from capybase.change_accounting import classify_channel
            out = []
            for ob in obligations or []:
                if getattr(ob, "operation", "") != "added":
                    continue
                if getattr(ob, "status", "") != "MISSING":
                    continue
                if getattr(ob, "exclusive", False):
                    continue
                line = getattr(ob, "line", "") or ""
                if not line.strip():
                    continue
                if classify_channel(line) in (
                        "comment", "formatting", "directive"):
                    continue
                # Must look like a struct field: name: Type
                if _field_name(line) is None:
                    continue
                out.append(line)
            return out

        def already_present(self, text, item, context=None):
            return False

        def try_edit(self, text, item, context):
            field_name = _field_name(item)
            if field_name is None:
                return None
            if not context:
                return None
            # the "\n" axis ONLY (the module's line law below):
            # splitlines() also breaks on \x0b/\x0c/\x85/\u2028, so a
            # wide-boundary byte inside a line comment tears it and
            # resurrects the tail as a LIVE line the walk can bind
            other_lines = context.split("\n")
            # RR13-16: EXACT-LINE match first — the bare field NAME
            # bound the FIRST struct carrying that name (Header.id
            # hijacked Entry's id: String obligation: the walk bound
            # Header, the insert landed in Header, and Entry never
            # received its field). The exact-normalized obligation
            # line names ITS OWN struct; the bare-name fallback stays
            # for formatting drift, where today's behavior continues.
            field_line_idx = None
            _norm_item = " ".join(item.split())
            for i, ol in enumerate(other_lines):
                if " ".join(ol.split()) == _norm_item:
                    field_line_idx = i
                    break
            if field_line_idx is None:
                for i, ol in enumerate(other_lines):
                    if _field_name(ol) == field_name:
                        field_line_idx = i
                        break
            if field_line_idx is None:
                return None
            # Walk backwards to the struct header in the other side.
            # RR6-31: BRACE-BOUNDED — walking backward, a net closer
            # (cumulative `}` over `{` goes positive) means the field
            # line lives OUTSIDE every preceding struct's body: a
            # multi-line fn signature's parameter (`timeout:
            # Duration,`) matches _FIELD_RE, and the old depth-blind
            # walk crossed the function's context AND the preceding
            # struct's `}` to bind the parameter to that struct —
            # splicing a function argument in as a struct field. A
            # genuine field's walk stays at depth <= 0 until its own
            # header line (`struct S {` reads as -1: the opener).
            struct_name = None
            struct_header_line = None
            brace_depth = 0
            # RR39-90: the depth scan reads the WHOLE context masked
            # in ONE pass — the per-line mask below lost the block-
            # comment opener on an earlier line, so a multi-line
            # `/* ... } ... */` between field and header counted its
            # interior closer as CODE, the depth went positive, and
            # the walk aborted (a valid struct's union declined).
            # masked_lines is the canonical length-preserving form
            # split on "\n": the join/split round-trip keeps the
            # 1:1 index alignment with other_lines.
            from capybase.brace_utils import masked_lines
            _masked_other = masked_lines(
                "\n".join(other_lines), language="rust")
            for j in range(field_line_idx - 1, -1, -1):
                # RR16-21: count braces on CODE only — a doc comment
                # carrying braces ('/// uses {inner} internally')
                # corrupted the depth and aborted the header walk
                # early. RR18-42: the // split was blind to block
                # comments ('/* drop } */') and string literals in
                # attributes (#[doc = "maps key -> }"]) — any NET-
                # unbalanced brace inside them broke the walk just
                # the same; the canonical mask covers every form
                # (this primitive is rust-only by certificate).
                line = other_lines[j]
                code_only = _masked_other[j]
                brace_depth += code_only.count("}") - code_only.count("{")
                if brace_depth > 0:
                    break  # crossed a closer: outside any preceding struct
                stripped = line.strip()
                m = _STRUCT_HEADER_RE.match(stripped)
                if m:
                    struct_name = m.group(2)
                    struct_header_line = stripped
                    break
                if brace_depth < -1:
                    # TRIAL-R41 fix 10: a field's struct header opens the
                    # FIRST unmatched brace above it; crossing a second
                    # means the line sits inside some other construct
                    # (tikv-0015: a match arm inside fn inside impl was
                    # bound to `struct Scheduler` and spliced in)
                    break
            if struct_name is None:
                return None
            # Tuple structs: fields are positional, not named.
            if _is_tuple_struct(struct_header_line):
                return None
            # Find the same struct header in the candidate. RR-N-46: the
            # match must be on the EXACT identifier — a substring test
            # let a prefix-named struct claim the field (ContextManager
            # before Context stole Context's dropped fields).
            # REVIEW PASS (RR23-29 followup): BOTH line lists split
            # on "\n" ONLY — str.splitlines() also breaks on \x0b/
            # \x0c/\x85/\u2028..., and the masker BLANKS those
            # inside comments, so splitlines() desynced the masked
            # indices from the plain ones (a form-feed-"lined"
            # comment made the live header's masked index point at
            # the COMMENTED header's plain line — the collision
            # range then covered the commented fields and the false
            # decline returned). The masker preserves every \n, so
            # splitting on \n alone is alignment-by-construction.
            cand_lines_plain = text.split("\n")
            # RR23-29: the header hunt runs on the MASKED text — a
            # commented-out struct header (/* struct Config { ... */
            # or //) used to bind header_idx to the DEAD copy: the
            # scope-qualified collision check then conflated fields
            # inside the comment with the live struct's, and a
            # commented field matching the obligation name falsely
            # aborted the whole insertion (probe pre-fix: None —
            # the obligation dropped). The mask is computed over
            # the WHOLE text once (per-line masking cannot track a
            # multi-line block comment's interior) and the lexer
            # preserves line structure, so the masked lines align
            # 1:1 with the plain ones.
            cand_masked = _mask_strings_and_comments(
                text, language="rust").split("\n")
            header_idx = None
            _n_headers = 0
            for i, cl in enumerate(cand_masked):
                m = _STRUCT_HEADER_RE.match(cl.strip())
                if m and m.group(2) == struct_name:
                    _n_headers += 1
                    if header_idx is None:
                        header_idx = i
            # RR33-20: a duplicate container name (struct Config at
            # top level AND inside mod tests) spliced the field into
            # the FIRST — the obligation-side walk knows the item's
            # own scope, but only its NAME survived the hunt; the
            # wrong struct takes the field, often still-compiling,
            # silently wrong, certified APPLIED. Decline on
            # ambiguity: the position is unknown until the scope
            # path carries (a single match keeps today's behavior).
            if header_idx is None or _n_headers > 1:
                return None
            # repr/serialization attrs → order-sensitive risk flag
            # (masked: a "repr" mention inside a comment is not an
            # attribute).
            for k in range(max(0, header_idx - 5), header_idx):
                if _ORDER_SENSITIVE_ATTR_RE.search(cand_masked[k]):
                    self.risk_flags.append("order_sensitive_attribute")
                    break
            close_line = find_container_close_line(
                cand_lines_plain, header_idx, language="rust")
            if close_line is None:
                return None
            if close_line <= header_idx:
                # RR14-21: single-line struct (close on the header's
                # own line) — inserting at close_line would place the
                # field BEFORE the struct header. Expanding a
                # single-line struct needs an AST reformatter this
                # codec is not; decline.
                return None
            # SCOPE-QUALIFIED collision (claim 3): the name must not
            # exist in THIS struct — not anywhere in the file. Read on
            # the MASK, like the header hunt above: a field-shaped line
            # inside a block comment is commented-out code, not a field
            # the struct holds, and reading it raw declined the union.
            for k in range(header_idx + 1, close_line):
                if _field_name(cand_masked[k]) == field_name:
                    return None
            # Detect indentation from existing fields.
            indent = ""
            for k in range(header_idx + 1, close_line):
                if _field_name(cand_lines_plain[k]):
                    stripped = cand_lines_plain[k].lstrip()
                    indent = cand_lines_plain[k][
                        :len(cand_lines_plain[k]) - len(stripped)]
                    break
            field_text = item.rstrip()
            if not field_text.endswith(","):
                field_text += ","
            if indent:
                field_text = indent + field_text.strip()
            # Insert before the closing brace (keepends offsets are
            # the exact string positions). REVIEW PASS (RR23-29
            # followup): the keepends list is the "\n"-ONLY split —
            # splitlines() also breaks on \x0b/\x0c/\x85/\u2028,
            # and those phantom breaks desynced these byte offsets
            # from the \n-split indices above (a form-fed comment
            # put the splice INSIDE the comment while the indices
            # named the live struct). Every use below — the offset
            # sums, rstrip("\r\n"), the "\n"-membership test —
            # wants exactly this form.
            _parts = text.split("\n")
            cand_lines = ([l + "\n" for l in _parts[:-1]]
                          + [_parts[-1]])
            # RR22-18: splice with the file's OWN eol — hardcoded "\n"
            # seeded bare LFs into CRLF files (mixed endings, git
            # whitespace rejections). file_eol: RR24-41's detection,
            # shared (§3.4's RF).
            eol = file_eol(text)
            pos = min(sum(len(l) for l in cand_lines[:close_line]),
                      len(text))
            # RR16-21: Rust's trailing comma on the LAST field is
            # optional — when the struct omitted it, the inserted field
            # spliced in without a separator ('expected ',', found
            # <field>'). The comma rides IN THE EDIT SPAN (the engine
            # splices against the ORIGINAL text — mutating cand_lines
            # alone was invisible and shifted pos): the span covers the
            # preceding field line, the replacement re-emits it WITH
            # the comma plus the new field.
            if close_line > header_idx + 1:
                # RR21-15: the line before the brace may be a
                # trailing COMMENT, attribute, or blank — the comma
                # belongs on the preceding FIELD, so scan backward
                # past non-field lines to find it; the skipped lines
                # ride verbatim between the comma'd field and the
                # new one.
                prev = close_line - 1
                while prev > header_idx:
                    pt = cand_lines[prev].strip()
                    if (not pt or pt.startswith("//")
                            or pt.startswith("/*") or pt.startswith("*")
                            or pt.startswith("#[")):
                        prev -= 1
                        continue
                    break
                if prev > header_idx:
                    prev_text = cand_lines[prev].strip()
                    if (prev_text and not prev_text.endswith(",")
                            and not prev_text.endswith("{")
                            and "\n" in cand_lines[prev]):
                        body = cand_lines[prev].rstrip("\r\n")
                        trailing = "".join(
                            cand_lines[prev + 1:close_line])
                        start = min(sum(len(l) for l in cand_lines[:prev]),
                                    len(text))
                        return (start, pos,
                                body + "," + eol + trailing
                                + field_text + eol)
            return (pos, pos, field_text + eol)

        def local_validity(self, text):
            return True

    return _StructFieldCodec()


def propose_named_field_union(
    resolved_text: str, missing_obligations: list,
    *, other_side_text: str = "",
) -> ImportUnionResult:
    """Propose a deterministic struct-field union.

    For each additive obligation that looks like a struct field (``name: Type``),
    find the destination struct in the candidate by matching the struct name.
    If the field name doesn't collide, transplant the field before the struct's
    closing brace.

    Stage 3 (the SWITCH): the KeyedCollectionMerge engine runs the
    lifecycle; this function is a thin adapter mapping the engine's
    :class:`PrimitiveResult` to the wire format
    (:class:`ImportUnionResult`, original certificate keys,
    ``rust.named_field_union/v1``).

    Returns an :class:`ImportUnionResult`. Never raises.
    """
    from capybase.keyed_collection import merge_keyed_collection, to_wire_result

    codec = _field_codec()
    result = merge_keyed_collection(
        codec, resolved_text, missing_obligations,
        other_side_text=other_side_text,
        mechanism_id="rust.named_field_union/v1",
    )

    def _applied_cert(r):
        # Certificate keys of the original inline lifecycle.
        cert = {
            "closed_obligations": [
                _normalize(c) for c in r.closed_obligations or []],
            "edits": [
                f"insert field {_field_name(c)}"
                for c in r.closed_obligations or []],
            "preconditions": {"no_name_collision": True},
            "risk_tier": RISK_TIER_A,
        }
        if codec.risk_flags:
            cert["risk_flags"] = codec.risk_flags
        return cert

    return to_wire_result(
        result, resolved_text,
        mechanism_id="rust.named_field_union/v1",
        reason_map={
            "no applicable items": "no additive field obligations",
            "no items could be safely inserted": "no fields could be inserted",
            "all items already present (idempotent)":
                "all fields already present",
        },
        applied_cert=_applied_cert)


__all__ = ["propose_named_field_union"]
