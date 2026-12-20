"""Deterministic Cargo.toml manifest-union editor.

A Tier-A primitive for TOML manifest conflicts (Cargo.toml), following the
:mod:`import_union` pattern: pure, text-surgical (no TOML writer dependency —
preserves formatting byte-for-byte), conservative.

Two merge operations:

1. **Feature-list union:** when both sides change the same dependency's
   ``features = [...]`` array with disjoint additions, union them.
   ``tokio = { features = ["rt"] }`` + ``tokio = { features = ["macros"] }``
   → ``tokio = { features = ["macros", "rt"] }``.

2. **Array union:** when both sides append to the same TOML array
   (``members = [...]``, ``features = [...]``, etc.) with disjoint additions,
   union them.

Version bumps (``tokio = "1.52.2"`` vs ``tokio = "1.51.3"``) are NOT unioned
— they're exclusive scalar choices, handled by the preservation validator's
exclusive-PASS path.

Design contract (same as the Rust primitives):
  - **deterministic, idempotent, transactional, conservative.**
  - Tier-A: lossless mechanical operation.
  - Pure of I/O; the existing ``_run_cargo_manifest_check`` gauntlet remains
    authoritative after the edit.
"""

from __future__ import annotations

import re

from capybase.import_union import ImportUnionResult, RISK_TIER_A
from capybase.brace_utils import brackets_balanced
from capybase.change_accounting import _is_toml_table_header
from capybase.union_text import file_eol, file_lines





#: Matches a TOML key = [...] array assignment, capturing the key and the
#: bracket-internal content. Handles both single-line and the key prefix of
#: multi-line arrays (we only handle single-line arrays in v1).
# RR20-22: keys may be QUOTED ("tokio-util" = [...] / 'x' = [...]) —
# quote-optional around the key group, unquoted shapes byte-identical.
_TOML_ARRAY_RE = re.compile(
    r"^(\s*)[\"']?([\w.-]+)[\"']?\s*=\s*\[([^\]]*)\]\s*(#.*)?$"
)

#: Extracts features = [...] from inside an inline table.
_FEATURES_IN_TABLE_RE = re.compile(r'features\s*=\s*\[([^\]]*)\]')


def _parse_toml_array_items(content: str) -> list[str]:
    """Parse the items inside a TOML array ``["a", "b", "c"]`` content string.

    Returns the list of raw item strings (with quotes preserved). Handles
    both quoted (``"a"``) and bare (``a``) items, split on top-level commas.
    """
    items: list[str] = []
    depth = 0
    # RR15-20: quote tracking — a comma inside a quoted item
    # ("foo,bar") is ITEM CONTENT, not a separator (the old split
    # shredded it into '"foo' + 'bar"', corrupting the manifest).
    in_quote: str | None = None
    escaped = False
    cur: list[str] = []
    for ch in content:
        if escaped:
            escaped = False
            cur.append(ch)
            continue
        if in_quote is not None and ch == "\\":
            escaped = True
            cur.append(ch)
            continue
        if ch in ('"', "'"):
            if in_quote == ch:
                in_quote = None
            elif in_quote is None:
                in_quote = ch
            cur.append(ch)
        elif in_quote is None and ch in "[{":
            depth += 1
            cur.append(ch)
        elif in_quote is None and ch in "]}":
            depth -= 1
            cur.append(ch)
        elif in_quote is None and ch == "," and depth == 0:
            item = "".join(cur).strip()
            if item:
                items.append(item)
            cur = []
        else:
            cur.append(ch)
    item = "".join(cur).strip()
    if item:
        items.append(item)
    return items


def _toml_array_item_norm(item: str) -> str:
    """Normalized form of a TOML array item for comparison (strip quotes/spaces)."""
    return item.strip().strip('"').strip("'")


def _manifest_codec():
    """The manifest-array codec (stage 3: the SWITCH — the engine is now
    the authoritative implementation; this codec was shadow-verified at
    6/6 agreement with the original inline lifecycle)."""
    from capybase.change_accounting import classify_channel as _cc

    class _ManifestCodec:
        """CollectionCodec for TOML manifest arrays (shadow-verified)."""

        def applicable_obligations(self, obligations):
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
                if _cc(line) in ("comment", "formatting"):
                    continue
                out.append(line)
            return out

        def _item_vals(self, item):
            """RR-N-45: the item's ADDITIVE values, scoped to the additive
            array — the item's own ``key = [...]`` array, or the
            ``features = [...]`` array inside its inline table. Returns
            ``(raw_items, kind)`` with kind in {"array", "features", None}.
            The old code took EVERY quoted string on the line, so a
            versioned obligation (``tokio = { version = "1.38.0",
            features = ["macros"] }``) unioned the VERSION (and any
            ``path = "..."``) into the features array — invalid Cargo.toml.
            Items with no additive array (version-only, scalar) return
            kind None: not this codec's job (the transplant fallback owns
            whole-line additions).
            """
            m_arr = _TOML_ARRAY_RE.match(item.strip())
            if m_arr:
                return _parse_toml_array_items(m_arr.group(3)), "array"
            m_feat = _FEATURES_IN_TABLE_RE.search(item)
            if m_feat:
                return _parse_toml_array_items(m_feat.group(1)), "features"
            return [], None

        def _scoped_array_match(self, text, item_key, item_vals, context):
            """The array-line match for ``item_key`` scoped to the table
            the ADDITION came from — the array leg of
            _scoped_features_match's rule, shared by try_edit (which
            splices it) and already_present (which gates on it): the
            two MUST pick the same occurrence, or a second table's
            array certifies "already present" for an edit try_edit
            would have made. The context occurrence whose values carry
            the added values names the source table; the text-side
            match must sit under the SAME header. No context / no
            derivable header / no match under it → the first
            occurrence (single-table files, backward compat). Returns
            ``(offset, line, match)``, or None when the text has no
            such array (a transplant shape)."""
            # RR-N-45: running byte offset over keepends lines — the old
            # text.index(line) found the first SUBSTRING occurrence, so a
            # superstring-tail earlier line (crate-b = ["y"] before
            # b = ["y"]) spliced the WRONG array. Exact-offset tracking
            # is also CRLF-safe (keepends carries the real line lengths).
            # RR33-18: quoted-aware array body — never swallows a ']'
            # that lives in the trailing comment (the greedy \[(.*)\]
            # body landed the spliced addition INSIDE the comment:
            # valid TOML, cargo-clean, the addition permanently lost
            # under an APPLIED certificate). Closes at the first
            # unquoted ']'.
            arr_rx = (rf"^\s*[\"']?{re.escape(item_key)}[\"']?"
                      rf"\s*=\s*\["
                      rf"((?:[^\"\[\]]|\"[^\"]*\"|'[^']*')*)"
                      rf"\](?:\s*#.*)?$")
            occs = []
            off = 0
            for raw_line in text.splitlines(keepends=True):
                line = raw_line.rstrip("\r\n")
                m_old = re.match(arr_rx, line)
                if m_old:
                    occs.append((off, line, m_old))
                off += len(raw_line)
            if not occs:
                return None
            want_norms = {_toml_array_item_norm(v) for v in item_vals
                          if _toml_array_item_norm(v)}
            target_section = None
            if context:
                ctx_off = 0
                for raw_ctx in context.splitlines(keepends=True):
                    ctx_line = raw_ctx.rstrip("\r\n")
                    m_ctx = re.match(arr_rx, ctx_line)
                    if m_ctx:
                        ctx_norms = {
                            _toml_array_item_norm(v)
                            for v in _parse_toml_array_items(
                                m_ctx.group(1))}
                        if want_norms and want_norms <= ctx_norms:
                            target_section = self._section_at(
                                context, ctx_off)
                            break
                    ctx_off += len(raw_ctx)
            if target_section is not None:
                for cand_off, _cl, _m in occs:
                    if self._section_at(text, cand_off) == \
                            target_section:
                        return (cand_off, _cl, _m)
                return None  # source table absent in candidate: decline
            return occs[0]

        def _merge_raw(self, old_vals, item_vals):
            """Union two raw-item lists: dedupe by normalized form keeping
            the first-seen RAW form (each item keeps its own quoting), sorted
            by norm for determinism (byte-identical to the old output for
            all-quoted arrays; bare items now survive instead of being
            silently dropped by the old findall)."""
            seen: dict[str, str] = {}
            for raw in list(old_vals) + list(item_vals):
                norm = _toml_array_item_norm(raw)
                if norm and norm not in seen:
                    seen[norm] = raw
            return [seen[n] for n in sorted(seen)]

        def already_present(self, text, item, context=None):
            # RR37-16 (RR18-49's scoping at the GATE): presence is
            # decided in the table the ADDITION targets — the context
            # (the dropped side's manifest) names it, exactly as
            # try_edit's _scoped_features_match does. The old key-scoped
            # check read the FIRST matching table: a prod-table feature
            # satisfied a dev-dependencies addition and the engine
            # certified "all items already present (idempotent)" for an
            # edit try_edit would have made.
            item_vals, kind = self._item_vals(item)
            if kind is None:
                # A bare line is present when a text line EQUALS it,
                # or when its key opens a line, under the quoting
                # rules _item_key reads. The old whole-text substring
                # test read `json = "1.0"` present inside
                # `serde_json = "1.0"` — a dropped dependency
                # certified idempotent behind a longer key that ends
                # with its name (the superstring tail the edit leg's
                # line anchor already refuses).
                stripped = item.strip()
                key = self._item_key(stripped)
                key_rx = (re.compile(
                            rf"^\s*[\"']?{re.escape(key)}[\"']?\s*=")
                          if key else None)
                # Presence is decided in the table the ADDITION
                # targets: the context (the dropped side's manifest)
                # names it — the item's own line sits under a header
                # there, derived exactly as _scoped_array_match
                # derives its target section — and the matching text
                # line must sit under the SAME header through
                # _section_at. The same key under two headers is two
                # containers, so the whole-file answer certified an
                # addition the candidate held only under the other
                # table while this codec's own transplant, one call
                # later, answered the insertion under the right one.
                # No context / no derivable header → the whole-file
                # answer (single-table files, backward compat).
                target_section = None
                key_off = None
                if context:
                    ctx_off = 0
                    for raw_ctx in context.splitlines(keepends=True):
                        ctx_line = raw_ctx.rstrip("\r\n")
                        if ctx_line.strip() == stripped:
                            target_section = self._section_at(
                                context, ctx_off)
                            break
                        if (key_off is None and key_rx is not None
                                and key_rx.match(ctx_line)):
                            key_off = ctx_off
                        ctx_off += len(raw_ctx)
                    if target_section is None and key_off is not None:
                        # the exact line is absent; the key's first
                        # occurrence names the table (the gate's own
                        # leg order: line equality, then the key)
                        target_section = self._section_at(context, key_off)
                if target_section is None:
                    if any(ln.strip() == stripped
                           for ln in file_lines(text)):
                        return True
                    return bool(key) and bool(re.search(
                        rf"(?m)^\s*[\"']?{re.escape(key)}[\"']?\s*=",
                        text))
                off = 0
                for raw_line in text.splitlines(keepends=True):
                    line = raw_line.rstrip("\r\n")
                    if (line.strip() == stripped
                            or (key_rx is not None
                                and key_rx.match(line))):
                        if self._section_at(text, off) == target_section:
                            return True
                    off += len(raw_line)
                # the target table holds no match: not present
                return False
            if kind == "features":
                m = self._scoped_features_match(
                    text, self._item_key(item), item_vals, context)
                if m is None:
                    return False
                have = {_toml_array_item_norm(v)
                        for v in _parse_toml_array_items(m.group(1))}
                return all(_toml_array_item_norm(v) in have
                           for v in item_vals)
            chosen = self._scoped_array_match(
                text, self._item_key(item), item_vals, context)
            if chosen is None:
                return False
            have = {_toml_array_item_norm(v)
                    for v in _parse_toml_array_items(
                        chosen[2].group(1))}
            return all(_toml_array_item_norm(v) in have for v in item_vals)

        def _item_key(self, item):
            # RR6-32: crate names legally carry hyphens and dots —
            # \w+ truncated tokio-util to "tokio" and tokio-util's
            # features spliced INTO tokio's array (the prefix-parent
            # corruption); a truncated-then-anchored key also silently
            # lost the edit when no prefix crate existed. The escaped
            # interpolations below are load-bearing now that the key
            # can carry '.' (a raw dot is a regex wildcard).
            # RR20-22: TOML keys may be QUOTED ("tokio-util" = ... /
            # 'my-crate' = ...) — the word-char matcher refused the
            # opening quote and the key read as "" (the deterministic
            # union declined and a trivial feature splice escalated).
            s = item.strip()
            if s.startswith(('"', "'")):
                q = s[0]
                end = s.find(q, 1)
                return s[1:end] if end != -1 else ""
            m = re.match(r"\s*([\w.-]+)", s)
            return m.group(1) if m else ""

        @staticmethod
        def _section_at(text, pos):
            """The enclosing TOML table header at ``pos`` (the last
            ``[header]`` line before it), or None. The header test is
            the obligation producer's own ``_is_toml_table_header`` —
            one table law for both seats: the bare-name regex used
            here answered None for an array-of-tables header and for
            a trailing comment, the shapes the producer calls tables,
            so a key added under either could not name its section
            and the scoped matchers fell back to the first
            occurrence. Only this codec's pairwise comparisons read
            the answer, so the bracketed name travels whole."""
            section = None
            off = 0
            for raw in text.splitlines(keepends=True):
                if off >= pos:
                    break
                hdr = _is_toml_table_header(raw.rstrip("\r\n"))
                if hdr is not None:
                    section = hdr
                off += len(raw)
            return section

        def _scoped_features_match(self, text, item_key, item_vals,
                                    context):
            """The features-array match for ``item_key`` scoped to the
            table the ADDITION came from. RR18-49: the same crate in
            two tables (production [dependencies] vs
            [dev-dependencies]) made the unscoped search splice
            test-only features into the PRODUCTION table. The scope
            comes from the context (the dropped side's manifest):
            the item_key occurrence whose features carry the added
            values names the source table; the text-side match must
            sit under the SAME header. No context / no derivable
            header / no match under it → the first occurrence
            (single-table files, backward compat)."""
            # RR20-22: the key may appear QUOTED in the text
            # ("serde_json" = {...}) — quote-optional on both sides of
            # the escaped key, unquoted shapes byte-identical.
            pat = (rf"(?m)^\s*[\"']?{re.escape(item_key)}[\"']?"
                   rf"\s*=\s*\{{"
                   rf"[^}}]*?features\s*=\s*\[([^\]]*)\]")
            matches = list(re.finditer(pat, text))
            if not matches:
                return None
            want_norms = {_toml_array_item_norm(v) for v in item_vals
                          if _toml_array_item_norm(v)}
            target_section = None
            if context:
                for cm in re.finditer(pat, context):
                    cm_norms = {
                        _toml_array_item_norm(v)
                        for v in _parse_toml_array_items(cm.group(1))}
                    if want_norms and want_norms <= cm_norms:
                        target_section = self._section_at(
                            context, cm.start())
                        break
            if target_section is not None:
                for m in matches:
                    if self._section_at(text, m.start()) == \
                            target_section:
                        return m
                return None  # source table absent in candidate: decline
            return matches[0]

        def try_edit(self, text, item, context):
            item_vals, kind = self._item_vals(item)
            if kind is None or not item_vals:
                return None  # no additive array → not a union shape
            item_key = self._item_key(item)

            if kind == "array":
                # RR18-49 review catch: the same key in two tables
                # (rustflags under [build] and a target table) spliced
                # into the FIRST table; the occurrence is chosen by the
                # table the addition came from (the context occurrence
                # whose values carry the addition's) — the SAME matcher
                # already_present gates on, so the gate can never
                # certify an edit this splice is about to make.
                chosen = self._scoped_array_match(
                    text, item_key, item_vals, context)
                if chosen is None:
                    return None
                off, line, m_old = chosen
                old_items = m_old.group(1)
                merged = self._merge_raw(
                    _parse_toml_array_items(old_items), item_vals)
                arr_start = off + line.index("[")
                arr_end = arr_start + len(old_items) + 2
                return (arr_start, arr_end,
                        f'[{", ".join(merged)}]')

            # RR14-09: line-anchored; RR18-49: table-scoped (the
            # same crate in [dependencies] and [dev-dependencies]
            # spliced dev features into production)
            m_feat = self._scoped_features_match(
                text, item_key, item_vals, context)
            if m_feat:
                old_items = m_feat.group(1)
                merged = self._merge_raw(
                    _parse_toml_array_items(old_items), item_vals)
                return (m_feat.start(1), m_feat.end(1), ", ".join(merged))
            return None

        def local_validity(self, text):
            # RR16-20: MASKED bracket check — the raw count equality
            # rejected any edit on a file whose STRINGS carried an
            # unpaired bracket (description = "Library [alpha") and
            # never checked nesting; TOML is # -commented (the lexer's
            # Family B default), so string/comment content is blanked
            # first and the structural tables carry the count.
            from capybase.brace_utils import _mask_strings_and_comments
            return brackets_balanced(
                _mask_strings_and_comments(text))

    # Extend try_edit with the transplant fallback (matching the old
    # primitive's _try_line_transplant — insert after the anchor line).
    _orig_try_edit = _ManifestCodec.try_edit

    def _try_edit_with_transplant(self, text, item, context):
        result = _orig_try_edit(self, text, item, context)
        if result is not None:
            return result
        # Transplant fallback: find the anchor (the line before the
        # missing line in the other side), insert after it.
        if not context:
            return None
        # the family's "\n" axis — splitlines() also breaks on
        # \x0b/\x0c/\x85/\u2028 and would split a wide-boundary
        # byte inside a comment into a phantom second line
        other_lines = context.split("\n")
        item_stripped = item.strip()
        anchor_idx = None
        for i, ol in enumerate(other_lines):
            if ol.strip() == item_stripped:
                # Found the item; the anchor is the line before it.
                if i > 0 and other_lines[i - 1].strip():
                    anchor_idx = i - 1
                break
        if anchor_idx is None:
            return None
        anchor = other_lines[anchor_idx].strip()
        # RR16-20: SECTION-SCOPED anchor — the last table header above
        # the item in the OTHER side scopes the candidate search; an
        # identical line in an EARLIER table (dependencies vs
        # dev-dependencies) used to hijack the splice. The header must
        # exist in the candidate; absent -> decline (position unknown).
        # Headers are read by the obligation producer's own test: a
        # trailing comment on the header line (``[profile.release] #
        # tuning``) is part of no table name, and the hand test that
        # required the bare brackets refused the line — the scope stayed
        # at the table before it and an identical anchor there took the
        # insertion.
        target_header = None
        for hl in other_lines[:anchor_idx]:
            hdr = _is_toml_table_header(hl)
            if hdr is not None:
                target_header = hdr
        cand_lines = text.splitlines(keepends=True)
        # One obligation stands per table, and two tables can carry the
        # same line. The second's transplant found the anchor again, in
        # the first table, and set the line there a second time — a
        # duplicate key no build accepts — where the second table never
        # received it. The line already standing in the target table is
        # present: nothing to transplant, and that obligation stays open.
        in_target = target_header is None
        for raw_line in cand_lines:
            line_header = _is_toml_table_header(raw_line)
            if line_header is not None:
                in_target = line_header == target_header
            elif in_target and raw_line.strip() == item_stripped:
                return None
        header_seen = target_header is None
        for j, raw_line in enumerate(cand_lines):
            cl = raw_line.strip()
            line_header = _is_toml_table_header(raw_line)
            if target_header is not None and line_header == target_header:
                header_seen = True
                continue
            if (header_seen and target_header is not None
                    and line_header is not None):
                # RR21-16: the target section ENDED without the
                # anchor — header_seen never reset, so an identical
                # anchor line in a LATER table (dev-dependencies)
                # stole the splice and the item leaked across
                # sections. Decline: position unknown.
                break
            if header_seen and cl == anchor:
                pos = min(sum(len(l) for l in cand_lines[:j + 1]),
                          len(text))
                # RR16-20: no trailing-newline fusion — a bare final
                # anchor line gains its newline before the insert.
                # RR33-22: RR22-18's family law at the transplant —
                # hardcoded "\n" seeded bare LFs into CRLF manifests
                # (mixed endings, git whitespace/safecrlf churn).
                # R33RP-3 (RR33 review): the anchor's GAINED
                # terminator is the file's own eol too — the bare
                # "\n" mixed endings into a CRLF manifest exactly at
                # the anchor line this branch exists to terminate.
                # file_eol: RR24-41's detection, shared (§3.4's RF).
                _eol = file_eol(text)
                if not cand_lines[j].endswith("\n"):
                    return (pos, pos, _eol + item_stripped + _eol)
                return (pos, pos, item_stripped + _eol)
        return None

    _ManifestCodec.try_edit = _try_edit_with_transplant
    return _ManifestCodec()


def propose_manifest_union(
    resolved_text: str, missing_obligations: list,
    *, other_side_text: str = "",
) -> ImportUnionResult:
    """Propose a deterministic TOML manifest-union edit.

    Acts on additive obligations from change-accounting. Specifically targets
    TOML array additions (feature lists, workspace members) and inline-table
    feature-list additions. Version bumps and structural table changes are
    left to the model (exclusive choices).

    **Stage 3 (the SWITCH)**: the KeyedCollectionMerge engine is now the
    authoritative implementation. The codec was shadow-verified at 6/6
    agreement with the original inline lifecycle (every shape from the
    test suite: feature-list union, workspace members, idempotent,
    version-bump exclusion, multi-feature, simple array). This function
    is a thin adapter: engine result → ImportUnionResult.

    Args:
        resolved_text: the candidate's current resolved_text.
        missing_obligations: ``BranchObligation`` records.
        other_side_text: the dropped side's text (for context).

    Returns an :class:`ImportUnionResult`. Never raises.
    """
    from capybase.keyed_collection import merge_keyed_collection, to_wire_result

    result = merge_keyed_collection(
        _manifest_codec(), resolved_text, missing_obligations,
        other_side_text=other_side_text,
        mechanism_id="toml.manifest_union/v1",
    )

    return to_wire_result(
        result, resolved_text,
        mechanism_id="toml.manifest_union/v1",
        # Certificate keys of the original inline lifecycle (the original
        # set risk_tier/preconditions only on the APPLIED certificate).
        applied_cert=lambda r: {
            "risk_tier": RISK_TIER_A,
            "preconditions": {"bracket_balanced": True},
        })




__all__ = ["propose_manifest_union"]
