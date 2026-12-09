"""Deterministic attribute/meta-list union editor.

Merges set-like Rust attribute lists through an explicit policy registry:
``#[derive(Debug, Clone)]`` + ``#[derive(Debug, Serialize)]`` →
``#[derive(Debug, Clone, Serialize)]``. Also handles ``#[allow(...)]`` and
``#[warn(...)]`` lint lists (same lint level only).

Policy-driven, not generic: each attribute has its own merge semantics. Some
attributes are opaque (``#[cfg(...)]``, ``#[repr(...)]``, ``#[serde(...)]``)
and are NEVER unioned. ``#[deny(...)]`` and ``#[forbid(...)]`` are NEVER
unioned (they cannot be overridden downstream).

Design contract (same as all Tier-A primitives):
  - **deterministic, idempotent, transactional, conservative.**
  - Tier-A for built-in derives; Tier-B risk_flags for external derives.
  - Pure of I/O; cargo/rustc remains authoritative after the edit.

Stage 3 (the SWITCH, primitive #4 of 5): the KeyedCollectionMerge
engine is the authoritative implementation. This module supplies only
the attribute/meta codec; the lifecycle lives in
:mod:`capybase.keyed_collection`. The codec was shadow-verified at
11/11 agreement with the original inline lifecycle before the switch.
"""

from __future__ import annotations

import re

from capybase.import_union import ImportUnionResult, RISK_TIER_A
from capybase.change_accounting import _derive_trait_set, _is_derive_attr


#: RR39-91: BLOCK comments ride the attribute stack too. A
#: ``/* note */`` between the derives and the item (or a bare
#: ``*``-continuation line inside one) is stack content under
#: Rust's own attachment semantics; the line-comment-only set made
#: the COMMENT the anchor in the context walk (the union then hunted
#: a comment text in the candidate and declined) and broke the
#: candidate's walk-up AT the comment, orphaning the derives above
#: it. ``*/`` needs no entry of its own: stripped, it prefixes ``*``.
_STACK_COMMENT_PREFIXES = ("///", "//!", "//", "/*", "*")

#: Built-in derives that are always safe to union (ordinary marker/ordering traits).
_SAFE_BUILTIN_DERIVES = frozenset({
    "Clone", "Copy", "Debug", "Default", "Eq", "PartialEq",
    "Ord", "PartialOrd", "Hash",
})

#: Matches #[allow(...)] / #[warn(...)] / #[deny(...)] / #[forbid(...)]
_LINT_ATTR_RE = re.compile(
    r"^(\s*)#(\!?)\[(allow|warn|deny|forbid)\s*\(([^)]*)\)\](\s*(?://.*|#.*))?$"
)

#: Matches #[derive(...)] (outer or inner).
#: Reuses the pattern from change_accounting._DERIVE_RE.
_DERIVE_OUTER_RE = re.compile(
    r"^(\s*)#(\!?)\[derive\s*\(([^)]*)\)\](\s*(?://.*|#.*))?$"
)


def _normalize(line: str) -> str:
    return " ".join(line.split())


def _split_meta_items(content: str) -> list[str]:
    """Split a meta-item list ``A, B, C`` into individual items."""
    return [i.strip() for i in content.split(",") if i.strip()]


def _attribute_codec():
    """The attribute/meta codec for the KeyedCollectionMerge engine.

    Carries the EXACT semantics of the original inline lifecycle
    (shadow-verified at 11/11 agreement before the switch):

    - ``already_present`` returns False (RR18-50): whole-file line
      membership suppressed legitimate additions whenever a SIBLING
      container carried the identical attribute; idempotency is the
      ANCHORED-site check inside try_edit (all traits already on the
      target container → None → decline).
    - ``try_edit`` returns a LINE-REPLACEMENT span (the union rewrites
      one existing attribute line in place), not a pure insertion.
      context (the other side) anchors WHICH container's site the
      union touches (RR-N-48; RR18-50 loops past complete siblings).
    - ``local_validity`` always True — the original had NO local
      validity gate.
    - ``risk_flags`` accumulates external-derive flags on the codec
      instance for the adapter to merge into the certificate.
    """

    class _AttributeCodec:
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
                if classify_channel(line) != "directive":
                    continue
                out.append(line)
            return out

        def already_present(self, text, item, context=None):
            # RR18-50: whole-file line membership was the
            # idempotency gate — but identical attributes on
            # SIBLING containers (two structs both carrying
            # #[derive(Debug, Clone)]) read as present and the
            # target never received its derives (probe: ServerConfig
            # left bare while ClientConfig owned the line). The
            # honest idempotency lives in try_edit's ANCHORED site
            # (all traits already on the target container → None →
            # the engine declines); this pre-check delegates to it.
            return False

        def try_edit(self, text, item, context):
            lines = text.splitlines(keepends=True)
            before = list(lines)  # _try_union_one_attribute mutates in place
            edited = _try_union_one_attribute(
                lines, item, self.risk_flags, context or "")
            if edited is None:
                return None
            # RR21-37: the union may CHANGE LENGTH — RR20-48's
            # multiline derive block INSERTS trait lines before the
            # closer, and the old zip(before, edited) single-line
            # replacement returned the FIRST differing line only:
            # the closer line was swapped for the first inserted
            # trait and the block's remainder DROPPED (a rustfmt
            # derive block lost its ')]' — corruption APPLIED as a
            # successful union). The edit span now covers the full
            # changed region.
            import difflib
            matcher = difflib.SequenceMatcher(
                None, before, edited, autojunk=False)
            opcodes = [op for op in matcher.get_opcodes()
                       if op[0] != "equal"]
            if not opcodes:
                return None
            b_start_idx = opcodes[0][1]
            b_end_idx = opcodes[-1][2]
            a_start_idx = opcodes[0][3]
            a_end_idx = opcodes[-1][4]
            start_char = sum(len(l) for l in before[:b_start_idx])
            end_char = sum(len(l) for l in before[:b_end_idx])
            replacement_text = "".join(edited[a_start_idx:a_end_idx])
            return (start_char, end_char, replacement_text)

        def local_validity(self, text):
            return True

        @staticmethod
        def _normalize(line):
            return " ".join(line.split())

    return _AttributeCodec()


def propose_attribute_meta_union(
    resolved_text: str, missing_obligations: list,
    *, other_side_text: str = "",
) -> ImportUnionResult:
    """Propose a deterministic attribute/meta-list union edit.

    Acts on additive directive-channel obligations (``#[derive(...)]`` and
    ``#[allow(...)]`` / ``#[warn(...)]`` lines). Version bumps, cfg, repr,
    serde, deny, forbid are never unioned.

    ``other_side_text`` (RR-N-48) anchors each union to the container the
    missing attribute sat on in its origin side — without it, a candidate
    with MULTIPLE attribute sites declines (the old first-match spliced
    the second struct's derive into the first).

    Stage 3 (the SWITCH): the KeyedCollectionMerge engine runs the
    lifecycle; this function is a thin adapter mapping the engine's
    :class:`PrimitiveResult` to the wire format
    (:class:`ImportUnionResult`, original certificate keys,
    ``rust.attribute_meta_union/v1``).

    Returns an :class:`ImportUnionResult`. Never raises.
    """
    from capybase.keyed_collection import merge_keyed_collection, to_wire_result

    codec = _attribute_codec()
    result = merge_keyed_collection(
        codec, resolved_text, missing_obligations,
        other_side_text=other_side_text,
        mechanism_id="rust.attribute_meta_union/v1",
    )

    def _applied_cert(r):
        cert = {
            "closed_obligations": [
                _normalize(c) for c in r.closed_obligations or []],
            "edits": [
                f"union: {c.strip()[:60]}"
                for c in r.closed_obligations or []],
            "preconditions": {"same_attribute": True},
            "risk_tier": RISK_TIER_A,
        }
        if codec.risk_flags:
            cert["risk_flags"] = codec.risk_flags
        return cert

    return to_wire_result(
        result, resolved_text,
        mechanism_id="rust.attribute_meta_union/v1",
        reason_map={
            "no applicable items": "no additive directive obligations",
            "no items could be safely inserted":
                "no attributes could be safely unioned",
            "all items already present (idempotent)":
                "all directive lines already present",
        },
        applied_cert=_applied_cert)


def _brace_scopes(lines) -> "list[tuple[str, ...]]":
    """RR38-82: every line's enclosing brace-block header chain (outer
    first), in ONE pass. Braces count on the canonical masked view
    (brace_utils.masked_lines — a '{' inside a string, char literal or
    comment never opens a scope); a header is the masked text before
    its brace (after the last ';'), or the previous non-blank line when
    the brace stands alone. Items inside ``mod a { }`` and
    ``mod b { }`` read distinct chains — the identity that neither a
    bare declaration text nor a bare ordinal carries."""
    from capybase.brace_utils import masked_lines
    raw = [ln.rstrip("\r\n") for ln in lines]
    masked = masked_lines("\n".join(raw), "rust")
    if len(masked) != len(raw):
        masked = raw
    stack: "list[str]" = []
    out: "list[tuple[str, ...]]" = []
    prev = ""
    for m in masked:
        out.append(tuple(stack))
        start = 0
        for pos, ch in enumerate(m):
            if ch == "{":
                head = " ".join(m[start:pos].split()).rsplit(";", 1)[-1]
                stack.append(head.strip() or prev)
                start = pos + 1
            elif ch == "}":
                if stack:
                    stack.pop()
                start = pos + 1
        if m.strip():
            prev = " ".join(m.split())
    return out


def _anchor_target_index(lines, missing_line, context, is_site,
                         _skip_sites=()):
    """RR-N-48: WHICH site an attribute union may touch.

    With the other side's text: anchor to the container the missing
    attribute sat on — find the missing line in the context, walk DOWN
    through its contiguous attribute lines to the item declaration (the
    ANCHOR), match that anchor line in the candidate, then walk UP
    through the candidate's attached attribute stack and take the first
    site. The anchor absent from the candidate (the container was
    dropped) or a stack with no unionable site declines.

    Without context: exactly ONE site in the candidate is unambiguous
    (the old behavior on every single-attribute file); more than one
    declines — the old code took the FIRST, so a missing derive for the
    file's SECOND struct landed on its first (an unwanted derive that
    may not compile, while the target never received it).

    ``_skip_sites`` (RR18-50) excludes sites already tried and found
    complete — the retry loop when earlier anchored sites carried
    every trait (SIBLINGS with the identical attribute anchored
    first); the walk serves the next anchored container that still
    lacks something."""
    site_indices = [i for i, cl in enumerate(lines)
                    if is_site(cl) and i not in _skip_sites]
    if not site_indices:
        return None
    if not context or not context.strip():
        return site_indices[0] if len(site_indices) == 1 else None
    # the family's "\n" axis — splitlines() also breaks on
    # \x0b/\x0c/\x85/\u2028, so a wide-boundary byte inside a line
    # comment tears it and the tail rises as a live anchor line
    ctx_lines = context.split("\n")
    norm = " ".join(missing_line.split())
    ctx_norm = [" ".join(x.split()) for x in ctx_lines]
    # RR18-50: EVERY context occurrence of the missing line anchors —
    # a SIBLING container often carries the IDENTICAL attribute line
    # (two structs with #[derive(Debug, Clone)]), and the first
    # occurrence alone anchored the sibling's already-complete site
    # while the container that actually lacked the traits went
    # unserved (the union died as "all traits already present").
    # RR38-82: an anchor is (SCOPE CHAIN, declaration text) — the
    # declaration text is not an identity (twin `pub struct Config`
    # in mod a and mod b), and neither is a bare ordinal (a candidate
    # that GAINED or reordered a twin realigned every ordinal onto the
    # wrong container while the certificate still closed the
    # obligation). The chain is every enclosing block header
    # (_brace_scopes); a declaration UNIQUE in both views may move
    # between scopes (an unambiguous relocation), and anything the
    # chain cannot disambiguate DECLINES — fail-closed, never a lucky
    # realignment onto the wrong sibling.
    anchors: "list[tuple[tuple[str, ...], str]]" = []
    ctx_scopes: "list[tuple[str, ...]] | None" = None
    for j, cxl in enumerate(ctx_lines):
        if ctx_norm[j] != norm:
            continue
        # Walk DOWN through the attribute stack to the declaration.
        # RR14-18: doc comments and regular comments are part of
        # the stack — idiomatic Rust interleaves /// between the
        # derives and the item; stopping at the comment made the
        # COMMENT the anchor instead of the declaration.
        k = j + 1
        # RR17-49: a BLANK line between the stack and the item
        # rides the stack — rustfmt and hand-written Rust both
        # separate a derive from its item; stopping AT the blank
        # made the blank the anchor's neighbor and the union
        # declined (an attribute attaches to the next item
        # across blanks; that is Rust's own semantics).
        while k < len(ctx_lines) and (
                not ctx_lines[k].strip()
                or ctx_lines[k].strip().startswith(("#[", "#!["))
                or ctx_lines[k].strip().startswith(
                    _STACK_COMMENT_PREFIXES)):
            k += 1
        if k < len(ctx_lines) and ctx_lines[k].strip():
            if ctx_scopes is None:
                ctx_scopes = _brace_scopes(ctx_lines)
            _a = (ctx_scopes[k], ctx_norm[k])
            if _a not in anchors:
                anchors.append(_a)
    if not anchors or ctx_scopes is None:
        return None
    decls = {d for _s, d in anchors}
    cand_norm = [" ".join(cl.split()) for cl in lines]
    cand_scopes = _brace_scopes(lines)
    cand_at: "dict[tuple, list[int]]" = {}
    ctx_at: "dict[tuple, list[int]]" = {}
    for i, cn in enumerate(cand_norm):
        if cn in decls:
            cand_at.setdefault((cand_scopes[i], cn), []).append(i)
    for i, cn in enumerate(ctx_norm):
        if cn in decls:
            ctx_at.setdefault((ctx_scopes[i], cn), []).append(i)

    def _everywhere(at, decl):
        return [i for (_s, d), idxs in at.items() if d == decl
                for i in idxs]

    for scope, decl in anchors:
        starts = list(cand_at.get((scope, decl), ()))
        if len(starts) > 1 or len(ctx_at.get((scope, decl), ())) > 1:
            continue    # same-name twins in ONE scope: no order to trust
        if not starts:
            if len(_everywhere(ctx_at, decl)) == 1 \
                    and len(_everywhere(cand_at, decl)) == 1:
                starts = _everywhere(cand_at, decl)
            else:
                continue
        for i in starts:
            # Walk UP through the attached stack; the first site is the
            # union target. RR14-18: interleaved comments ride the
            # stack both ways — breaking AT a /// left the derive above
            # it forever uninspected (the union declined).
            for u in range(i - 1, -1, -1):
                su = lines[u].strip()
                if not su:                 # RR17-49: blanks attach
                    continue               # the stack to the item
                if not (su.startswith(("#[", "#!["))          # RR10-46
                        or su.startswith(
                            _STACK_COMMENT_PREFIXES)):   # RR39-91
                    break
                if is_site(lines[u]) and u not in _skip_sites:
                    return u
            # this container's stack has no unionable site — the
            # next anchor may (RR18-50's whole point)
    return None  # no anchored container offered a unionable site


def _try_union_one_attribute(
    lines: list[str], missing_line: str, risk_flags: list[str],
    context: str = "",
) -> list[str] | None:
    """Try to union one missing attribute line into the existing lines.

    Returns the edited lines list, or None when no safe union is
    possible. Appends to ``risk_flags`` in-place when external derives
    are involved. The site is chosen by :func:`_anchor_target_index`
    (RR-N-48's container anchoring — never the bare first match)."""
    # Case 1: #[derive(...)] union.
    if _is_derive_attr(missing_line.strip()):
        missing_traits = _derive_trait_set(missing_line.strip())
        if not missing_traits:
            return None

        # RR20-48: rustfmt MULTILINE derive blocks — the opener line
        # alone fails the single-line regex; sites accept the opener
        # shape and the loop below re-validates through the block
        # reader (traits + closer).
        _DERIVE_OPEN_RE = re.compile(r"^(\s*)#(\!?)\[derive\s*\($")

        def _derive_site(cl):
            _c = cl.rstrip("\r\n")
            return (_is_derive_attr(_c) and bool(_derive_trait_set(_c))) \
                or _DERIVE_OPEN_RE.match(_c) is not None

        def _derive_block(idx):
            """The derive at lines[idx]: (traits, closer_idx,
            opener_match) — single-line (closer == idx) or a
            multiline block (opener at idx, ')]' at closer_idx);
            None when neither shape holds."""
            _c = lines[idx].rstrip("\r\n")
            m = _DERIVE_OUTER_RE.match(_c)
            if m is not None:
                return (_split_meta_items(m.group(3)), idx, m)
            mo = _DERIVE_OPEN_RE.match(_c)
            if mo is None:
                return None
            j = idx + 1
            traits: list = []
            while j < len(lines):
                lj = lines[j].rstrip("\r\n").strip()
                if lj.startswith(")]"):
                    return (traits, j, mo)
                for t in _split_meta_items(lj.rstrip(",")):
                    if t:
                        traits.append(t)
                j += 1
            return None

        i = _anchor_target_index(lines, missing_line, context,
                                 _derive_site)
        tried: set[int] = set()
        while i is not None:
            cl = lines[i]
            blk = _derive_block(i)
            if blk is None:
                tried.add(i)
                i = _anchor_target_index(
                    lines, missing_line, context, _derive_site,
                    _skip_sites=tried)
                continue
            cand_traits, _closer, _ = blk
            cand_traits = set(cand_traits)
            new_traits = missing_traits - cand_traits
            if new_traits:
                break
            # RR18-50: this anchored site already carries every trait
            # (a sibling with the identical line anchored first) —
            # exclude it and serve the next anchored container that
            # still lacks something (the review catch: a single retry
            # left the THIRD container unserved when two complete
            # siblings anchored before it).
            tried.add(i)
            i = _anchor_target_index(
                lines, missing_line, context, _derive_site,
                _skip_sites=tried)
        else:
            return None  # every anchored site already complete
        # Build merged list: candidate order + new appended.
        _dm = _DERIVE_OUTER_RE.match(cl.rstrip("\r\n"))
        if _dm is None and _closer > i:
            # RR20-48: the multiline block — append the missing traits
            # as block LINES before the closer, preserving the rustfmt
            # shape (collapsing to one line would be RR20-35's
            # disease in reverse). Indent copies the block's own
            # first trait line.
            trait_indent = "    "
            for _t in lines[i + 1:_closer]:
                if _t.strip():
                    trait_indent = _t[:len(_t) - len(_t.lstrip())]
                    break
            m_miss0 = _DERIVE_OUTER_RE.match(missing_line.strip())
            if m_miss0 is None:
                return None
            # RR34-17: the inserted trait lines ride the file's OWN
            # eol (union_text.file_eol over the joined lines) —
            # hardcoded "\n" seeded bare LFs between CRLF content
            # (the RR24-42 pin's mixed-endings shape; the
            # single-line rewrite was accidentally CRLF-safe, this
            # block branch was not).
            from capybase.union_text import file_eol as _feol
            _nl = _feol("".join(lines))
            add = [f"{trait_indent}{raw.strip()},{_nl}"
                   for raw in _split_meta_items(m_miss0.group(3))
                   if raw.strip() in new_traits]
            # RR38-98: the inserted lines are comma-terminated, but the
            # block's own LAST item line need not be (rustfmt writes
            # the trailing comma; a hand-written block may not) —
            # appending after a bare `Clone` emitted `Clone` then
            # `Serialize,`, an invalid meta list certified APPLIED
            # (local_validity checks bracket balance only). The last
            # item line gains its comma before any trailing // comment,
            # its own line ending kept.
            if add:
                for _k in range(_closer - 1, i, -1):
                    _body = lines[_k].rstrip("\r\n")
                    _code = _body.split("//", 1)[0].rstrip()
                    if not _code:
                        continue          # blank or comment-only line
                    if not _code.endswith(","):
                        lines[_k] = (_code + "," + _body[len(_code):]
                                     + lines[_k][len(_body):])
                    break
            lines[_closer:_closer] = add
            return lines
        # RR15-35: the CANDIDATE leg of RR13-15's law — the loose
        # change-accounting gate admits derive lines with trailing
        # tokens (a block comment, any non-// syntax) that the strict
        # codec regex end-anchor rejects; _dm is None for exactly the
        # shapes _derive_site just accepted. Decline (the engine then
        # declines the union) instead of raising AttributeError —
        # which the engine catches as generic control flow.
        if _dm is None:
            return None
        merged = [t for t in _split_meta_items(_dm.group(3))]
        # Check for external derives → Tier-B risk flag.
        external = [t for t in new_traits if t not in _SAFE_BUILTIN_DERIVES]
        if external:
            risk_flags.append(
                f"external_derive_union:{','.join(external)}")
        # Append new traits.
        # RR13-15: the LOOSE change-accounting gate admits derive
        # lines with TRAILING tokens (no end anchor) — the STRICT
        # codec regex does not, and .group(3) on None crashed the
        # union (an unhandled AttributeError for a line shape the
        # gate just accepted). Decline: the pair shape is beyond this
        # codec's strict grammar.
        m_miss = _DERIVE_OUTER_RE.match(missing_line.strip())
        if m_miss is None:
            return None
        missing_raw = _split_meta_items(m_miss.group(3))
        for raw in missing_raw:
            if raw.strip() in new_traits:
                merged.append(raw.strip())
        # Reconstruct the line.
        m = _DERIVE_OUTER_RE.match(cl.rstrip("\r\n"))
        indent = m.group(1)
        trailing = m.group(4) or ""
        inner = ", ".join(merged)
        # RR34-17 (R33RP-2's law at this emit): the replacement
        # keeps the line's OWN ending — "\n" if it ends \n else ""
        # re-terminated a CRLF line as bare LF (the only LF line in
        # the file). An unterminated line gains the file's own eol.
        ending = cl[len(cl.rstrip("\r\n")):]
        if not ending:
            from capybase.union_text import file_eol as _fe2
            ending = _fe2("".join(lines))
        _bang = m.group(2)   # RR10-46: the inner bang survives
        lines[i] = (f"{indent}#{_bang}[derive({inner})]"
                    f"{trailing}{ending}")
        return lines

    # Case 2: #[allow(...)] / #[warn(...)] lint union (same level only).
    lm = _LINT_ATTR_RE.match(missing_line.strip())
    if lm and lm.group(3) in ("allow", "warn"):
        missing_level = lm.group(3)
        # RR23-02: the BANG is polarity — an outer #[allow] annotates
        # the NEXT item, an inner #![allow] the ENCLOSING one (crate/
        # module scope). Matching on level alone anchored an outer
        # obligation onto the crate root (dead_code suppressed crate-
        # wide) and an inner one onto a local item (crate suppression
        # demoted, or rustc's "an inner attribute is wanted here").
        missing_bang = lm.group(2)
        missing_items = set(_split_meta_items(lm.group(4)))
        if not missing_items:
            return None

        def _lint_site(cl):
            cm = _LINT_ATTR_RE.match(cl.rstrip("\r\n"))
            return (bool(cm) and cm.group(3) == missing_level
                    and cm.group(2) == missing_bang)

        i = _anchor_target_index(lines, missing_line, context,
                                 _lint_site)
        tried: set[int] = set()
        while i is not None:
            cl = lines[i]
            cm = _LINT_ATTR_RE.match(cl.rstrip("\r\n"))
            cand_items = set(_split_meta_items(cm.group(4)))
            new_items = missing_items - cand_items
            if new_items:
                break
            tried.add(i)     # RR18-50's lint leg, review-catch looped
            i = _anchor_target_index(
                lines, missing_line, context, _lint_site,
                _skip_sites=tried)
        else:
            return None  # every anchored site already complete
        merged = [t for t in _split_meta_items(cm.group(4))]
        missing_raw = _split_meta_items(lm.group(4))
        for raw in missing_raw:
            if raw.strip() in new_items:
                merged.append(raw.strip())
        indent = cm.group(1)
        trailing = cm.group(5) or ""
        inner = ", ".join(merged)
        # RR37-15 (RR34-17's law, the derive leg's own form ~50 lines
        # up): the line's OWN ending — endswith("\n") is True for a
        # \r\n line too, re-terminating the merged CRLF line bare-LF
        ending = cl[len(cl.rstrip("\r\n")):]
        if not ending:
            from capybase.union_text import file_eol as _fe3
            ending = _fe3("".join(lines))
        # RR10-46: reproduce the BANG — an inner #![allow(...)] site
        # reconstructed as an outer attribute (syntax error at
        # crate root: "an inner attribute is wanted here").
        _bang = cm.group(2)
        lines[i] = (f"{indent}#{_bang}[{missing_level}({inner})]"
                    f"{trailing}{ending}")
        return lines

    # deny, forbid, cfg, repr, serde, etc. → never unioned.
    return None


__all__ = ["propose_attribute_meta_union"]
