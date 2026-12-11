"""Whole-file import deduplication linker.

A deterministic assembly-phase pass that runs AFTER per-unit resolution
splicing and BEFORE whole-file cargo validation. The #1 cause of
``WHOLE_FILE_FAILED`` is duplicate imports: the model's per-unit resolution
adds a ``use`` statement that already exists elsewhere in the file (outside
the conflict hunk). The cargo check catches it at the file level, and the
model-driven ``_whole_file_repair`` can't fix it (it re-resolves one unit,
which re-adds the same import).

This module deduplicates imports at the file level by:
1. Finding all ``use``/``pub use`` lines in the full spliced text
2. Parsing each into canonical ``ImportLeaf`` records (reusing
   :func:`import_union.parse_use_leaves`)
3. Building a set of seen import paths
4. Removing exact-duplicate lines and surgically editing partial-duplicate
   brace groups (e.g. ``use std::{io, sync::Arc, fmt}`` where ``io`` and
   ``fmt`` already exist but ``sync::Arc`` is new → keep only ``sync::Arc``)

Safety:
  - Only operates on ``use``/``pub use`` lines (never touches code)
  - Only removes EXACT duplicate paths (same canonical path + binding + alias)
  - Never merges across different ``cfg`` domains
  - Brace-balance check after removal (transactional rollback on failure)
  - Returns the original text unchanged if any parse fails

Pure of I/O.
"""

from __future__ import annotations

from capybase.import_union import parse_use_leaves, _parse_visibility_and_attrs
from capybase.langs import is_c_family
from capybase.brace_utils import \
    brackets_balanced, edit_preserves_balance



def deduplicate_imports(
    text: str, language: str | None = None,
) -> tuple[str, int]:
    """Remove duplicate import/include statements from the full file text.

    Returns ``(deduplicated_text, duplicates_removed)``. Never raises —
    on any parse failure returns ``(text, 0)``.

    Args:
        text: the full spliced file text.
        language: the file language. Processes Rust ``use`` statements and
            C/C++ ``#include`` directives.

    Returns:
        ``(deduplicated_text, count)`` where count is the number of
        duplicate lines removed (or partial-line edits made).

    TWO DEDUP LAWS, DELIBERATE — the division of labour with
    verification's ``_dedup_rust_use_statements`` (whose
    ``_use_stmt_canonical_key`` builds its identity): that sweep works on
    LOGICAL statements (a multi-line group is one statement) with
    canonical keys — whitespace collapsed, brace items sorted,
    attribute/cfg context INSIDE the identity — and collapses subsets.
    This linker is the spliced-file pass, one law per PHYSICAL line:
    leaf identity is (path, binding, visibility) (RR24-37), depth 0 only
    (RR11-48), a cfg attribute above makes the line ineligible (RR39-74),
    and a line that does not parse is skipped. They disagree by design on
    ``use a::X;`` against ``use a::{X};`` (the sweep's canonical forms
    differ, the leaf identity does not — both parse to the same leaf), on
    multi-line groups (the sweep merges them, the linker never enters a
    line it cannot parse), and on cfg-prefixed lines (identity there,
    ineligible here). The linker deletes only what a per-line identity
    proves on the lines it sees; the whole-file gate judges whatever
    either law deletes.
    """
    if not text or not text.strip():
        return text, 0

    # C/C++ #include dedup: exact-line duplicate removal (preserve first
    # occurrence, don't reorder). Simpler than Rust use-tree parsing —
    # #include is always a single line with no tree structure.
    if is_c_family(language):
        return _deduplicate_cpp_includes(text)

    # Rust use-statement dedup (tree-aware). Only rust enters; a None
    # language (unknown) still falls through to the best-effort pass,
    # which no-ops on non-rust text.
    if language and language != "rust":
        return text, 0

    try:
        # keepends semantics on the PHYSICAL axis (RR37-32): each line
        # keeps its own "\n"/"\r\n" (the rebuild's terminator law,
        # RR37-44) while splitting ONLY at "\n" — the same axis as the
        # masked list below
        _parts = text.split("\n")
        lines = [ln + "\n" for ln in _parts[:-1]] + (
            [_parts[-1]] if _parts[-1] else [])
        # RR11-48: only TOP-LEVEL (brace depth 0) imports not preceded
        # by an attribute line deduplicate — a use inside mod/fn scope
        # does not share scope with the file's earlier imports (deleting
        # it breaks the submodule: E0412/E0433), and rustfmt puts
        # #[cfg(...)] on the line ABOVE its use: the second of a cfg
        # pair is NOT a duplicate, and removing it left the attribute
        # DANGLING on the next item (silently disabling a function
        # under the other feature). Depth reads the length-preserving
        # string/comment mask; the attribute check walks to the nearest
        # non-blank line above.
        from capybase.adapters.string_lexer import blank_strings_and_comments
        # RR37-32: ONE splitter on BOTH sides — the raw list came from
        # splitlines() and the masked list from the whole-text mask +
        # splitlines(), so an exotic separator inside a string split
        # one and not the other, every depth sample past it read the
        # WRONG line's braces, and the nested use the RR11-48 guard
        # exists to keep was DELETED. CALIBRATED: per-line masking was
        # tried and REJECTED — a multi-line construct's INTERIOR lines
        # carry no quotes, so their braces read as code and the depth
        # corrupted the same way; the whole-text mask handles multi-
        # line strings/comments, and the shared split("\n") keeps the
        # two lists equal BY CONSTRUCTION (the mask is length-
        # preserving); `lines` above is the same axis with endings.
        masked_lines = blank_strings_and_comments(
            text, "rust").split("\n")
        import_indices: list[int] = []
        depth = 0
        import re as _fl_re
        # RR39-74: ANY visibility scope (pub(super), pub(self),
        # pub(in crate::sub)) — the three hardcoded prefixes missed
        # them and the import skipped dedup; and the attribute check
        # walks UP through the non-blank lines for a #[ opener (a
        # multi-line #[cfg(...))] attribute's last line is "))]",
        # which does not start with "#[" — the conditional import was
        # deleted as a plain duplicate, breaking conditional
        # compilation).
        _use_re = _fl_re.compile(
            r"^(?:pub(?:\([^)]*\))?\s+)?use\s")
        # RR39-74: the item-level lines that END an attribute walk —
        # anything else non-blank above a use is attribute or doc
        # material riding the same stack.
        _ITEM_START_RE = _fl_re.compile(
            r"^(?:pub(?:\([^)]*\))?\s+)?(?:use\b|fn\b|struct\b|enum\b"
            r"|mod\b|impl\b|trait\b|type\b|const\b|static\b|unsafe\b"
            r"|extern\b|async\b|macro_rules!|}\s*;?\s*$)")
        for i, ln in enumerate(lines):
            s = ln.strip()
            if _use_re.match(s):
                # RR39-74: the guard walks UP through the non-blank
                # lines for the attribute OPENING — a multi-line
                # #[cfg(...))] attribute's last line is "))]", which
                # does not start with "#["; the nearest-line-only form
                # left the conditional import dedup-eligible and the
                # CONDITIONAL one was deleted while its plain
                # duplicate survived (conditional compilation broke).
                # The walk continues over attribute/doc-comment
                # material and stops at the first item-level code
                # line; bounded so a malformed region can't scan the
                # whole file.
                _attr_above = False
                for k in range(i - 1, -1, -1):
                    _pk = lines[k].strip()
                    if not _pk:
                        continue
                    if _pk.startswith("#[") or _pk.startswith("#!["):
                        _attr_above = True
                        break
                    if _ITEM_START_RE.match(_pk):
                        break   # item-level code: this stack is not
                    # the import's; stop the walk. (The second review
                    # dropped the 8-intermediate-line bound: a 10+-line
                    # #[cfg(all(...))] re-deleted the conditional
                    # import past it — the exact RR39-74 victim. The
                    # item-start break is the stop; the walk is
                    # bounded by the nearest code line above, which in
                    # real files is close.)
                if (depth == 0
                        and not _attr_above
                        and brackets_balanced(ln.rstrip("\n"))):
                    import_indices.append(i)
            if i < len(masked_lines):
                depth += (masked_lines[i].count("{")
                          - masked_lines[i].count("}"))

        if not import_indices:
            return text, 0

        # Parse each import line into canonical leaves.
        # Build a map: line_index → list[ImportLeaf]
        line_leaves: dict[int, list] = {}
        seen_paths: set[tuple] = set()
        removed_count = 0

        for idx in import_indices:
            leaves = parse_use_leaves(lines[idx].rstrip("\n"))
            if leaves is None:
                continue  # unparseable — skip this line
            line_leaves[idx] = leaves

        # First pass: mark leaves that are already seen (from earlier lines).
        # Process in source order so the FIRST occurrence is kept.
        # Key includes visibility so `use X` and `pub use X` are distinct.
        line_vis: dict[int, str] = {}
        for idx in sorted(line_leaves.keys()):
            parsed = _parse_visibility_and_attrs(lines[idx].rstrip("\n"))
            # named access (§5.3-2): a bare positional index here is the
            # demonstrated silent-repurposing hazard — RR-N-60's indent
            # prepend silently shifted the first field's meaning (the
            # visibility became the indent) with no error anywhere;
            # parsed.vis cannot shift.
            vis = parsed.vis if parsed else ""
            line_vis[idx] = vis
        for idx in sorted(line_leaves.keys()):
            leaves = line_leaves[idx]
            vis = line_vis[idx]
            fresh = []
            for leaf in leaves:
                # Include visibility in the dedup key so `use X` and `pub use X`
                # are treated as distinct (they have different scoping semantics).
                # RR24-37: the key is the FULL declaration identity
                # (path + binding + vis) — _leaf_identity is a
                # COLLISION detector (binding-name only, path-blind
                # by design for its conflict-detection job), and
                # keying dedup on it silently DELETED distinct
                # imports that share a binding name
                # (crate::foo::Item after crate::bar::Item); the
                # separate path-only leg had the inverse disease,
                # dropping `use a::X as Y;` after `use a::X;` (same
                # path, DISTINCT binding). A duplicate is same path
                # AND same binding AND same vis — anything less is
                # the compiler's collision to report, never the
                # linker's to delete.
                identity = ("leaf", leaf.path, leaf.binding, vis)
                if identity in seen_paths:
                    continue  # duplicate — skip
                fresh.append(leaf)
                seen_paths.add(identity)
            line_leaves[idx] = fresh

        # Second pass: edit lines based on remaining fresh leaves.
        lines_to_remove: set[int] = set()
        for idx in sorted(line_leaves.keys()):
            fresh = line_leaves[idx]
            original = parse_use_leaves(lines[idx].rstrip("\n"))
            if original is None:
                continue
            if not fresh:
                # All leaves were duplicates — remove the entire line.
                lines_to_remove.add(idx)
                removed_count += 1
            elif len(fresh) < len(original):
                # Partial: some leaves were duplicates, some are fresh.
                # Surgically edit the line to keep only fresh leaves.
                edited = _rebuild_import_line(lines[idx], fresh)
                if edited is not None:
                    lines[idx] = edited
                    removed_count += 1

        if removed_count == 0:
            return text, 0

        # Remove fully-duplicate lines.
        result_lines = [
            ln for i, ln in enumerate(lines) if i not in lines_to_remove
        ]
        result = "".join(result_lines)

        # Safety: brace balance must hold. The removed windows are
        # SCATTERED lines — passed as chunks (a balanced concatenation
        # of scattered unbalanced windows is NOT a sound pass).
        if not edit_preserves_balance(
                [lines[i] for i in lines_to_remove],
                "", result, language=language):
            return text, 0  # transactional rollback

        return result, removed_count

    except Exception:  # noqa: BLE001 — never break the assembly
        return text, 0


def _deduplicate_cpp_includes(text: str) -> tuple[str, int]:
    """Remove exact-duplicate ``#include`` directives from C/C++ source.

    Preserves the FIRST occurrence of each ``#include`` line and removes
    subsequent exact duplicates. Does NOT reorder, normalize, or merge
    includes — only exact matches are removed. This is safe because an
    identical ``#include`` at a later position is provably redundant (the
    header is already in the translation unit). The whole-file build gate
    validates the result.

    Returns ``(deduplicated_text, count)``.
    """
    import re
    try:
        # the PHYSICAL axis (keepends on "\n" only) — the masked view
        # below splits on "\n", and splitlines() also breaks at
        # \x0c/U+2028/...: one such character shifted every index
        # after it and the dedup read the WRONG masked line (probe: the
        # real #endif deleted, the true duplicate kept)
        _cells = text.split("\n")
        lines = [c + "\n" for c in _cells[:-1]] + (
            [_cells[-1]] if _cells[-1] else [])
        seen: set[str] = set()
        removed_count = 0
        result_lines: list[str] = []
        pp_depth = 0
        # RR38-65: the conditional-depth walk reads MASKED lines — a
        # commented-out "#endif" desynced the raw walk's depth and the
        # WRONG include was deleted (the sibling brace walk has been
        # masked since RR37-32; this seat missed it).
        from capybase.adapters.string_lexer import blank_comments
        # comments-ONLY masking: the quoted include form ("x.h") is a
        # string literal, and string blanking would eat the directive
        # itself — the walk needs only commented-out #if/#endif gone.
        masked = blank_comments(text, "cpp").split("\n")
        for idx, ln in enumerate(lines):
            stripped = (masked[idx].strip()
                        if idx < len(masked) else ln.strip())
            # RR11-48: an include inside a CONDITIONAL block never
            # deduplicates — identical includes in EXCLUSIVE branches
            # (#ifdef _WIN32 / #else) are alternatives, not duplicates,
            # and removing the second orphaned the other platform
            # (the first sat in a branch not compiled there). Only
            # top-level (conditional depth 0) includes dedup.
            if re.match(r"^#\s*(if|ifdef|ifndef)\b", stripped):
                pp_depth += 1
            elif re.match(r"^#\s*endif\b", stripped):
                pp_depth = max(0, pp_depth - 1)
            # Match #include <...> or #include "..." — RR14-04: up to
            # the closing delimiter, TOLERATING a trailing comment
            # (the old \s*$ anchor refused `#include <vector> // x`,
            # so the directive never entered `seen` and its later
            # plain duplicate survived — redefinition failures).
            m = re.match(r"^#\s*include\s+([<\"].+?[>\"])", stripped)
            if m and pp_depth == 0:
                # The dedup key is the DIRECTIVE ALONE (whitespace-
                # unified): `#  include <vector>` and `#include
                # <vector>` and the commented form all share it.
                header = m.group(1).strip()
                normalized = f"#include {header}"
                if normalized in seen:
                    removed_count += 1
                    continue  # exact duplicate — skip
                seen.add(normalized)
            result_lines.append(ln)
        if removed_count == 0:
            return text, 0
        return "".join(result_lines), removed_count
    except Exception:  # noqa: BLE001
        return text, 0


def _rebuild_import_line(
    original_line: str, fresh_leaves: list,
) -> str | None:
    """Rebuild an import line keeping only the fresh (non-duplicate) leaves.

    Handles two cases:
    - Group form (``use PREFIX::{A, B, C}``): rebuild with only fresh members.
    - Separate form (``use path::item;``): keep as-is if it's the only fresh leaf.

    Returns the edited line (with original line ending), or None if the
    rebuild fails.
    """
    # RR37-44: the line's OWN terminator — endswith("\n") is true of
    # "\r\n" too, and rstrip() below had already eaten the \r, so the
    # rebuilt line was the file's only LF line
    ending = ("\r\n" if original_line.endswith("\r\n")
              else "\n" if original_line.endswith("\n") else "")
    line = original_line.rstrip()

    # Parse the original to get indent + visibility + cfg + path prefix.
    parsed = _parse_visibility_and_attrs(line)
    if parsed is None:
        return None
    indent, vis, cfg, body, trailing = parsed

    # Check if it's a group form (has ::{...}).
    from capybase.import_union import _find_group_introducer
    gidx = _find_group_introducer(body)
    if gidx is not None:
        # Group form: rebuild the brace group with only fresh members.
        # RR21-38: the ROOT prefix comes from the introducer
        # (body[:gidx]) — the old len(path[:-1])==1 gate demanded
        # every member sit at the SAME depth, so a mixed-depth group
        # (use std::{io, sync::Arc}) declined and a `self`-only
        # remainder (path[:-1] == () filtered) declined too. Members
        # render as their path RELATIVE to the root (sync::Arc keeps
        # its depth); every fresh leaf must live under the root or
        # the rebuild would lie — decline.
        root_str = body[:gidx].strip()
        if root_str.startswith("::"):
            root_str = root_str[2:]
        root_prefix = tuple(p for p in root_str.split("::") if p)
        if not root_prefix:
            return None
        members: list[str] = []
        for leaf in fresh_leaves:
            lp = tuple(leaf.path)
            if leaf.kind == "self":
                # the self leaf's path IS the root; rendered bare
                if lp != root_prefix:
                    return None
                members.append("self")
                continue
            if not lp[:len(root_prefix)] == root_prefix or \
                    len(lp) <= len(root_prefix):
                return None
            rel = "::".join(lp[len(root_prefix):])
            if leaf.kind == "glob":
                # the leaf's path IS the globbed module — the member
                # is the relative path plus the glob tail
                rel = rel + "::*"
            elif getattr(leaf, "alias", ""):
                rel = f"{rel} as {leaf.alias}"
            members.append(rel)
        # RR-N-60: the indent leads the rebuilt line — a nested ``use``
        # keeps its column through the dedup too.
        head = indent
        if cfg:
            head += cfg + " "
        if vis:
            head += vis + " "
        inner = ", ".join(m for m in members if m)
        return f"{head}use {'::'.join(root_prefix)}::{{{inner}}}{trailing}{ending}"

    # Separate form: if there's only one fresh leaf, rebuild as a simple use.
    if len(fresh_leaves) == 1:
        leaf = fresh_leaves[0]
        head = indent
        if cfg:
            head += cfg + " "
        if vis:
            head += vis + " "
        path_str = "::".join(leaf.path)
        # RR14-03: the single-leaf form keeps its trailing inline
        # comment — `trailing` carries the semicolon + comment (the
        # group form already preserved it; the hardcoded `;{ending}`
        # silently deleted the annotation).
        tail = trailing if trailing else ";"
        if leaf.alias:
            return f"{head}use {path_str} as {leaf.alias}{tail}{ending}"
        return f"{head}use {path_str}{tail}{ending}"

    return None


__all__ = ["deduplicate_imports"]
