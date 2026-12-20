"""Deterministic keyed-item union editor.

Inserts complete named items (methods, functions, associated types, consts)
into ``impl`` blocks, ``mod`` blocks, and ``trait`` definitions when the model
dropped them by copying the other side.

The convergence pattern: CURRENT adds ``fn encode()`` to ``impl Client``, REPLAYED
adds ``fn decode()`` to the same ``impl Client``. The model copies one side,
dropping the other's method. The keyed-item editor transplants the method into
the surviving impl block before its closing brace.

Semantic key: ``container_name + item_kind + item_name``. Different keys union;
same key = exclusive (left to the model). Rust doesn't support method
overloading, so same-name items are always a semantic conflict.

Design contract (same as all Tier-A primitives):
  - **deterministic, idempotent, transactional, conservative.**
  - Uses :func:`brace_utils.find_container_close_line` to locate insertion point.
  - Tier-A for distinct items; same-key collisions are NOT unioned.
  - Pure of I/O; cargo/rustc remains authoritative after the edit.

Stage 3 (the SWITCH, primitive #3 of 5): the KeyedCollectionMerge
engine is the authoritative implementation. This module supplies only
the Rust-item codec; the lifecycle lives in
:mod:`capybase.keyed_collection`. The codec was shadow-verified at
6/6 agreement with the original inline lifecycle before the switch.
"""

from __future__ import annotations

import re

from capybase.import_union import ImportUnionResult, RISK_TIER_A
from capybase.brace_utils import find_container_close_line
from capybase.union_text import file_eol, file_lines, line_cells


def _normalize(line: str) -> str:
    return " ".join(line.split())


#: Extracts the item name from a Rust declaration line.
#: Handles: fn, async fn, pub fn, const, static, type, struct, enum, trait, mod, macro_rules!
#: RR20-73: `const fn` is a fn MODIFIER, not a const item — the old
#: regex matched `const` as the item keyword and captured the literal
#: word "fn" as the name, so every const fn collided with every other
#: (both sides extract "fn") and applied certificates read
#: "insert fn before line N".
#: RR21-14: `extern` may carry NO ABI string (bare `extern fn` —
#: the implicit "C" ABI); the old `(?:extern\s+\S+\s+)?` demanded a
#: token after extern and \S+ ate "fn" itself, so every bare
#: extern fn declined (_item_name -> None) and a purely mechanical
#: C-FFI insertion fell to the LLM.
_ITEM_NAME_RE = re.compile(
    r"^\s*(?:pub(?:\s*\([^)]*\))?\s+)?(?:async\s+)?(?:const\s+)?(?:unsafe\s+)?(?:extern(?:\s+(?:\"[^\"]*\"|\S+))?\s+)?"
    r"(?:fn|const|static|type|struct|enum|trait|mod)\s+"
    r"([A-Za-z_]\w*)"
)
#: RR14-17: container heads — generic impls (impl<T>, no space before
#: the bracket), visibility-qualified mods/traits (pub mod, pub(crate)
#: mod, pub trait), and unsafe impls all start the block; the old
#: bare startswith("impl ") prefix tests refused every one.
_CONTAINER_HEAD_RE = re.compile(
    r"^(?:pub(?:\s*\([^)]*\))?\s+)?(?:unsafe\s+)?"
    r"(?:impl(?:<|\s)|mod\s|trait\s)"
)
#: macro_rules! name extraction
_MACRO_NAME_RE = re.compile(r"^\s*macro_rules!\s+([A-Za-z_]\w*)")


def _item_name(line: str) -> str | None:
    """Extract the declared name from a Rust item line.

    Returns the bare identifier (e.g. ``encode`` from ``fn encode(&self) {``),
    or None when the line isn't a recognizable item declaration.
    """
    s = line.strip()
    m = _MACRO_NAME_RE.match(s)
    if m:
        return m.group(1)
    m = _ITEM_NAME_RE.match(s)
    if m:
        return m.group(1)
    return None


def _is_rust_item(line: str) -> bool:
    """True when the line declares a Rust item (fn, const, struct, etc.)."""
    return _item_name(line) is not None


def _is_macro(line: str) -> bool:
    """True for ``macro_rules!`` — excluded from auto-union."""
    return bool(_MACRO_NAME_RE.match(line.strip()))


def _item_codec():
    """The Rust-item codec for the KeyedCollectionMerge engine.

    Carries the EXACT semantics of the original inline lifecycle
    (shadow-verified at 6/6 agreement before the switch):

    - no channel filter — ``_is_rust_item`` already rejects comments
      and blank lines (the original had no classify_channel call).
    - ``already_present`` always False — the original decided
      idempotency inside the insert attempt via the scope-qualified
      per-container collision (claim-3 fix), surfacing as
      ``unresolved`` rather than an early idempotent exit.
    - ``local_validity`` always True — the original had NO local
      validity gate; the zero-regression bar forbids new BLOCKED
      paths on mid-repair (possibly unbalanced) candidates.
    - ``edit_notes`` accumulates the original certificate's edit
      strings (``insert <name> before line <N>``) — the engine's
      own edit reasons don't carry the destination line number.
    """

    class _RustItemCodec:
        def __init__(self) -> None:
            self.edit_notes: list[str] = []

        def applicable_obligations(self, obligations):
            from capybase.block_insertion import _is_import_line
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
                # Must be a Rust item declaration (fn/const/type/etc.)
                if not _is_rust_item(line):
                    continue
                # Refuse macro_rules! (opaque expansion).
                if _is_macro(line):
                    continue
                # Skip imports (handled by import_union).
                if _is_import_line(line):
                    continue
                out.append(line)
            return out

        def already_present(self, text, item, context=None):
            return False

        def try_edit(self, text, item, context):
            item_name_str = _item_name(item)
            if item_name_str is None:
                return None
            dest_info = _find_destination_container(text, item, context)
            if dest_info is None:
                return None
            container_close_line, indent = dest_info

            # SCOPE-QUALIFIED collision (claim-3 fix): the name must
            # not exist in THIS container — find the container header
            # by scanning backward for the first impl/mod/trait line.
            cand = file_lines(text)
            # RR24-15: an EOF destination (close == len) is a
            # FILE-LEVEL insertion — its collision scope is the
            # ENTIRE file. The old backward scan broke on the LAST
            # container anywhere (an impl at line 30 of 80) and the
            # `container_start == 0` file-level guard then never
            # fired, so everything ABOVE that container went
            # unchecked and a same-named top-level item earlier in
            # the file duplicated (E0428 at build, probe pre-fix).
            if container_close_line == len(cand):
                for k in range(len(cand)):
                    if _item_name(cand[k]) == item_name_str:
                        return None  # duplicate top-level definition
            else:
                # RR38-22: the container whose depth BRACKETS the
                # insertion point, on MASKED lines (the other-side
                # twin's own machinery in _find_destination_container
                # — RR-N-44's depth scan, RR22-14's mask). The old
                # first-head backward scan bound the NEAREST header
                # regardless of closures: an ordinary nested `mod`
                # hijacked it, the destination's direct children went
                # unchecked (a duplicate definition inserted,
                # certified APPLIED — E0428 downstream) and the inner
                # module's interior was over-flagged (valid resolves
                # declined). RR15-34's head-regex law rides (an
                # `impl` head still matches — it declares no item
                # name); a header that never brackets the insertion
                # point falls to the whole-range check below.
                from capybase.adapters.string_lexer import \
                    blank_strings_and_comments
                _masked = blank_strings_and_comments(
                    text, "rust").split("\n")

                def _mline(k):
                    # past the mask's length: blank, never the raw line
                    # (the fail-closed law of the two sibling scans)
                    return _masked[k] if k < len(_masked) else ""

                depth = 0
                container_start = None
                for k in range(container_close_line - 1, -1, -1):
                    depth -= _mline(k).count("}") - _mline(k).count("{")
                    if depth > 0 and _CONTAINER_HEAD_RE.match(
                            cand[k].strip()):
                        container_start = k
                        break
                if container_start is None:
                    # no header brackets the insertion point — the
                    # conservative whole-range scope (any same-named
                    # item above the insert is a collision)
                    for k in range(0, container_close_line):
                        if _item_name(cand[k]) == item_name_str:
                            return None
                else:
                    # the destination's DIRECT children only: items at
                    # the container's own depth — a nested module's
                    # same-named item is a DIFFERENT path
                    # (foo::bar::helper != foo::helper), never a
                    # collision
                    running = (_mline(container_start).count("{")
                               - _mline(container_start).count("}"))
                    for k in range(container_start + 1,
                                   container_close_line):
                        if running == 1 and _item_name(
                                cand[k]) == item_name_str:
                            return None  # genuine collision in the dest
                        running += (_mline(k).count("{")
                                    - _mline(k).count("}"))

            # Extract the full item subtree from the other side.
            item_subtree = _extract_item_subtree(context, item)
            if item_subtree is None:
                # Fall back to just the obligation line(s) — but only
                # if it's a complete item (has a body or ends with ;).
                item_subtree = item.strip()

            # Insert before the container's closing brace. RR-N-44: the
            # subtree from the other side carries its ORIGINAL indentation
            # — prefixing the destination indent on top DOUBLE-indented
            # every container transplant (the standard method insertion
            # landed at 8/12 spaces). Normalize by delta: strip the
            # subtree's base indent (its declaration line's), then add the
            # destination's — identity when the depths coincide, correct
            # under divergence.
            # RF-753/RR38-21: the subtree rides the file's OWN eol —
            # the old bare-splitlines + "\n".join rebuilt a CRLF
            # subtree all-LF and SHIPPED the rewrite certified APPLIED.
            _eol = file_eol(text)
            insertion = item_subtree.rstrip() + _eol
            sub_lines = file_lines(insertion)
            # The base indent comes from the first NON-BLANK line — the
            # subtree's attribute/blank-line collection can lead with an
            # empty line, and reading the base from it stripped nothing.
            base = ""
            for ln in sub_lines:
                if ln.strip():
                    bm = re.match(r"^[ \t]*", ln)
                    base = bm.group(0) if bm else ""
                    break
            if indent or base:
                out = []
                for ln in sub_lines:
                    if base and ln.startswith(base):
                        ln = ln[len(base):]
                    out.append((indent + ln) if ln.strip() else ln)
                insertion = _eol.join(out) + _eol
            # RF-753: the byte-offset walk rides the family's cell
            # space (line_cells — each cell keeps its own \r), not
            # splitlines(keepends) whose extended axis disagrees with
            # every other index in this module on exotic separators.
            _cells = line_cells(text)
            pos = sum(len(c) + 1 for c in _cells[:container_close_line])
            pos = min(pos, len(text))
            # RR33-19: the RR16-20 no-fusion guard, ported from the
            # manifest sibling — a candidate ending without a
            # trailing newline got 'fn a() {}fn b() {' glued
            # mid-line at EOF, certified APPLIED by a local_validity
            # that is literally `return True`. Prepend the newline
            # when the insertion point doesn't follow one.
            # R33RP-3 (RR33 review): the separator is the file's OWN
            # eol — a hardcoded "\n" left a bare LF inside a CRLF
            # file (the RR33-22 law this guard's sibling states).
            if pos > 0 and not text[:pos].endswith(("\n", "\r")):
                insertion = file_eol(text) + insertion
            self.edit_notes.append(
                f"insert {item_name_str} before line {container_close_line}")
            return (pos, pos, insertion)

        def local_validity(self, text):
            return True

    return _RustItemCodec()


def propose_keyed_item_union(
    resolved_text: str, missing_obligations: list,
    *, other_side_text: str = "",
) -> ImportUnionResult:
    """Propose a deterministic keyed-item insertion.

    For each additive obligation that declares a Rust item (fn, const, type,
    etc.), find the destination container (impl/mod/trait) in the candidate by
    matching the container header. If the item name doesn't collide with an
    existing item in that container, transplant the complete item subtree.

    The item subtree is reconstructed from the other side's text: the full
    text from the item's declaration through its matching closing brace.

    Stage 3 (the SWITCH): the KeyedCollectionMerge engine runs the
    lifecycle; this function is a thin adapter mapping the engine's
    :class:`PrimitiveResult` to the wire format
    (:class:`ImportUnionResult`, original certificate keys,
    ``rust.keyed_item_union/v1``).

    Returns an :class:`ImportUnionResult`. Never raises.
    """
    from capybase.keyed_collection import merge_keyed_collection, to_wire_result

    codec = _item_codec()
    result = merge_keyed_collection(
        codec, resolved_text, missing_obligations,
        other_side_text=other_side_text,
        mechanism_id="rust.keyed_item_union/v1",
    )

    def _applied_cert(r):
        return {
            "closed_obligations": [
                _normalize(c) for c in r.closed_obligations or []],
            "edits": list(codec.edit_notes),
            "preconditions": {
                "no_name_collision": True,
                "destination_found": True,
            },
            "risk_tier": RISK_TIER_A,
        }

    return to_wire_result(
        result, resolved_text,
        mechanism_id="rust.keyed_item_union/v1",
        reason_map={
            "no applicable items": "no additive item obligations",
            "no items could be safely inserted": "no items could be inserted",
            "all items already present (idempotent)":
                "all items already present (collision or idempotent)",
        },
        applied_cert=_applied_cert)


def _is_file_level(other_lines: list[str], item_line_idx: int,
                   masked_other: list[str] | None = None) -> bool:
    """True when the item is TOP-LEVEL in the other side (the file is the
    module). Walks backward counting braces: any depth-0 closing of an
    impl/mod/trait block above the item means the item is inside it.

    RR28-07 (RF-685): the walk counts braces on MASKED lines — the same
    RR22-14 law its sibling scan 70 lines below already carries (a
    ``}``-bearing doc comment above an item inside ``extern "C" {`` /
    ``bitflags! {`` — headers the sibling's container regex does not
    match — netted the walk to <= 0 and the item ESCAPED its container
    to a file-level EOF destination: a fn freed from an extern block
    changes linkage). The caller passes its already-computed masked
    list; the fallback masks the joined lines (indices align).
    """
    if masked_other is None:
        from capybase.brace_utils import masked_lines
        masked_other = masked_lines("\n".join(other_lines), "rust")
    depth = 0
    for j in range(item_line_idx - 1, -1, -1):
        # RR30-18: the one-for-one law makes the fallback unreachable;
        # it fails CLOSED (blank — no brace counts) instead of
        # silently counting a raw line.
        mline = masked_other[j] if j < len(masked_other) else ""
        depth -= mline.count("}") - mline.count("{")
        if depth > 0:
            return False  # inside an open block
    return True


def _find_destination_container(
    text: str, item_line: str, other_side_text: str,
) -> tuple[int, str] | None:
    """Find where to insert an item in the candidate text.

    Returns ``(close_line_idx, indent)`` where close_line_idx is the line
    number of the container's closing ``}`` and indent is the indentation
    of items inside the container (e.g. ``"    "``). Returns None when no
    unique destination is found.

    Strategy: look at the other side's text to find which container the item
    was added to (by scanning for the container header above the item line).
    Then find the SAME container header in the candidate text.
    """
    # Find the item in the other side to determine its container.
    item_name = _item_name(item_line)
    if item_name is None or not other_side_text:
        return None

    # RR29-36: ONE coordinate space — splitlines() and split("\n")
    # disagree on wide-boundary bytes (\x0c, \u2028, …): the masked
    # list (split("\n") per RR28-04) grew longer than the raw walk's
    # list and every index past the byte was the WRONG line, with the
    # guard falling back to UNMASKED lines beyond the mask's length —
    # the unmasked-walker disease resurrected on exactly the inputs
    # RR28-04 proved occur.
    other_lines = other_side_text.split("\n")
    item_line_idx = None
    # RR14-16: the EXACT-normalized item line is matched FIRST (the
    # named_field_union RR13-16 law) — a bare-name match bound the
    # FIRST container carrying that name (Request::new hijacked
    # Response::new's obligation); the bare-name fallback stays for
    # formatting drift.
    _norm_item = " ".join(item_line.split())
    for i, ol in enumerate(other_lines):
        if " ".join(ol.split()) == _norm_item:
            item_line_idx = i
            break
    if item_line_idx is None:
        for i, ol in enumerate(other_lines):
            if _item_name(ol) == item_name:
                item_line_idx = i
                break
    if item_line_idx is None:
        return None

    # Walk backwards from the item to find the container header. RR-N-44 —
    # THE DEPTH-AWARE SCAN: the old loop broke at the FIRST impl/mod/trait
    # line above the item regardless of closures — an impl that CLOSED
    # before the item claimed it (a top-level free fn after any impl was
    # transplanted INSIDE it as an associated method; a mod member below a
    # closed inner impl landed in the inner impl). The scan now carries
    # the same per-line brace accounting as _is_file_level: a header
    # contains the item only when the cumulative depth is POSITIVE at the
    # header line — a header whose block closed before the item brings
    # depth back to 0 and is skipped. Method bodies' own braces cancel in
    # the accounting; multi-line headers (the `{` on a later line) raise
    # depth before the scan reaches the keyword line, so they still match.
    container_header = None
    depth = 0
    # RR22-14: braces counted on MASKED lines — string/comment braces
    # (format!("}}"), // handle { case) drifted the cumulative depth
    # below zero at the true header and the item escaped its container
    # to a file-level destination. Whole-text masking (once) keeps
    # multi-line raw strings honest too; indices align because the
    # mask is length-preserving.
    from capybase.adapters.string_lexer import blank_strings_and_comments
    _masked_other = blank_strings_and_comments(
        other_side_text, "rust").split("\n")
    for j in range(item_line_idx - 1, -1, -1):
        line = other_lines[j]
        mline = _masked_other[j] if j < len(_masked_other) else ""
        depth -= mline.count("}") - mline.count("{")
        stripped = line.strip()
        if depth > 0 and _CONTAINER_HEAD_RE.match(stripped):
            container_header = stripped
            break
    if container_header is None:
        # FILE-LEVEL item (EXTEND-83): the item sits at top level — the
        # file itself is the module (schema.rs's free fns, consts). The
        # destination is the candidate's end-of-file, with the item's own
        # indentation from the other side preserved. Guarded by the
        # name-collision check in the codec like any container.
        # RR28-07: the file-level walk rides the SAME masked lines the
        # header scan above already computed.
        if not _is_file_level(other_lines, item_line_idx, _masked_other):
            return None
        cand_lines = file_lines(text)
        if not cand_lines:
            return None
        indent = ""
        m = re.match(r"^[ \t]*", other_lines[item_line_idx])
        if m:
            indent = m.group(0)
        # EOF destination: AFTER the last line (len, not len-1 — the
        # insert-before-close semantics of container destinations put
        # the item before line N; EOF has no closing brace, so the
        # position is past the final line).
        return (len(cand_lines), indent)

    # Find the same container header in the candidate text.
    cand_lines = file_lines(text)
    header_idx = None

    # RR22-15: headers drift across branches — cargo-fmt spacing
    # (impl<T:  Clone>) and inline trailing comments (impl Cache { //
    # LRU). Byte equality first, then comment-blanked + whitespace-
    # normalized equality (the RR14-16 item-line law, applied to the
    # header whose EXACT text the candidate may legitimately respell).
    def _norm_head(s: str) -> str:
        from capybase.adapters.string_lexer import (
            blank_strings_and_comments)
        clean = blank_strings_and_comments(s, "rust")
        return " ".join(clean.split())

    target_norm = _norm_head(container_header)
    header_idx = None
    _n_headers = 0
    for i, cl in enumerate(cand_lines):
        if cl.strip() == container_header or \
                _norm_head(cl) == target_norm:
            _n_headers += 1
            if header_idx is None:
                header_idx = i
    # RR33-20 (the named_field twin's law): a duplicate container
    # name homed the item in the FIRST match — the wrong container
    # takes it, often still-compiling, certified APPLIED. Decline on
    # ambiguity; a single match keeps today's behavior.
    if header_idx is None or _n_headers > 1:
        return None

    # Find the container's closing brace.
    close_line = find_container_close_line(cand_lines, header_idx, language="rust")
    if close_line is None:
        return None

    # Detect indentation: the item's OWN indentation from the other side —
    # its original home — is the source of truth (the file-level branch's
    # law, uniform now for container destinations too). The old sniff of
    # the candidate's first rust item read the DEEPEST nesting available
    # (a mod whose first content is a nested impl gave its members' indent
    # to a mod-level transplant) and returned "" for empty containers.
    indent = ""
    m = re.match(r"^[ \t]*", other_lines[item_line_idx])
    if m:
        indent = m.group(0)

    return (close_line, indent)


def _extract_item_subtree(other_text: str, item_line: str) -> str | None:
    """Extract the complete item subtree from the other side's text.

    Finds the item declaration and returns everything from its start through
    its matching closing brace (or the line ending with ``;`` for bodyless
    items).
    """
    if not other_text:
        return None
    # RF-753/RR38-21: the family's content-line axis (file_lines) —
    # bare splitlines tore at \x0c/\u2028 and the "\n".join rejoins
    # below shipped a CRLF subtree byte-rewritten to LF.
    other_lines = file_lines(other_text)
    _oeol = file_eol(other_text)
    item_name = _item_name(item_line)
    if item_name is None:
        return None

    start_idx = None
    # RR14-16: exact line first, bare name second (the RR13-16 law)
    _norm_item = " ".join(item_line.split())
    for i, ol in enumerate(other_lines):
        if " ".join(ol.split()) == _norm_item:
            start_idx = i
            break
    if start_idx is None:
        for i, ol in enumerate(other_lines):
            if _item_name(ol) == item_name:
                start_idx = i
                break
    if start_idx is None:
        return None

    # Collect preceding attributes/comments.
    collect_start = start_idx
    for k in range(start_idx - 1, -1, -1):
        stripped = other_lines[k].strip()
        if stripped.startswith("#[") or stripped.startswith("#![") or stripped.startswith("///") or stripped.startswith("//!") or not stripped:
            collect_start = k
        else:
            break

    # Find the end of the item: either a line ending with ; or the
    # matching }. RR-N-59 — the search runs on MASKED text (strings and
    # comments blanked; length-preserving, indices transfer to the
    # original for slicing) from the DECLARATION start, and the
    # bodyless branch returns through the SEMICOLON's line:
    # - a `;` inside a preceding doc comment (/// Parses header;
    #   allocates buffer.) or attribute string (#[doc = "config;
    #   default"]) preceded the function's `{` in the OLD raw-text
    #   search-from-collect_start, took the bodyless branch, and
    #   AMPUTATED the body — an unclosed header that fails cargo;
    # - the old bodyless return truncated at start_idx + 1,
    #   discarding multi-line signatures' arguments, return type,
    #   and the terminating `;` itself.
    # find_closing_brace also runs on the masked text (a `}` inside a
    # string could no longer break the match).
    full_text = "\n".join(other_lines)
    from capybase.adapters.string_lexer import blank_strings_and_comments
    masked = blank_strings_and_comments(full_text, "rust")
    decl_start = sum(len(other_lines[j]) + 1 for j in range(start_idx))
    brace_idx = masked.find("{", decl_start)
    # RR5-27: the terminating `;` must be at BRACKET DEPTH 0 — the old
    # bare find took the `;` inside an array type (`-> [u8; 32]` in a
    # return type or a const-generic), which precedes the body's `{`,
    # took the bodyless branch, and AMPUTATED the function at its
    # signature (the transplanted item failed cargo). Parens ride the
    # same depth: a `;` can never legally appear inside either.
    semi_idx = -1
    _depth = 0
    for _i in range(decl_start, len(masked)):
        _ch = masked[_i]
        if _ch in "[(":
            _depth += 1
        elif _ch in "])":
            _depth = max(0, _depth - 1)
        elif _ch == ";" and _depth == 0:
            semi_idx = _i
            break
    if semi_idx != -1 and (brace_idx == -1 or semi_idx < brace_idx):
        # Bodyless item (trait method / associated const) — through
        # the SEMICOLON's line, preserving multi-line signatures.
        semi_line = masked[:semi_idx].count("\n")
        return _oeol.join(other_lines[collect_start:semi_line + 1])
    if brace_idx == -1:
        return None
    from capybase.brace_utils import find_closing_brace
    close_idx = find_closing_brace(masked, brace_idx, language="rust")
    if close_idx is None:
        return None
    end_line = masked[:close_idx].count("\n")
    return _oeol.join(other_lines[collect_start:end_line + 1])


__all__ = ["propose_keyed_item_union"]
