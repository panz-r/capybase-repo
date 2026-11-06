"""Keyed-item shadow-mode port (reuse-design stage 2, item 6a).

The existing `propose_keyed_item_union` stays authoritative; the
engine runs alongside via a Rust-item codec. Shadow agreement is the bar.
"""

from __future__ import annotations

import pytest

from capybase.change_accounting import BranchObligation, classify_channel
from capybase.keyed_collection import merge_keyed_collection
from capybase.keyed_item_union import propose_keyed_item_union


def _ob(line: str) -> BranchObligation:
    return BranchObligation(
        line=line, channel=classify_channel(line), status="MISSING",
        side="replayed", operation="added", exclusive=False,
    )


class RustItemCodec:
    """Rust keyed-item insertion (fn/const/type in impl/mod/trait).

    Implements the same subtree-extraction + container-match shape as
    the existing primitive: find the item in the other side, extract
    its complete subtree (walking back for attributes), find the same
    container in the candidate, check for name collision in-scope.
    """

    _CONTAINER = __import__("re").compile(
        r"^\s*(impl|mod|trait)\s+")
    _ITEM_NAME = __import__("re").compile(
        r"^\s*(?:pub\s+)?(?:const\s+)?(?:unsafe\s+)?"
        r"(fn|const|type|static|struct|enum)\s+(\w+)")
    _MACRO = __import__("re").compile(r"^\s*macro_rules!")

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
            if classify_channel(line) in ("comment", "formatting"):
                continue
            # Must declare a Rust item.
            if not self._ITEM_NAME.match(line):
                continue
            # macro_rules! is opaque — never auto-inserted.
            if self._MACRO.match(line):
                continue
            out.append(line)
        return out

    def already_present(self, text, item, context=""):
        m = self._ITEM_NAME.match(item)
        if not m:
            return True  # can't extract a name — treat as present (safe)
        kind, name = m.group(1), m.group(2)
        # Check if the item name exists in the text (conservative
        # global check — the scope-qualified check is in try_edit).
        return f"{kind} {name}" in text

    def try_edit(self, text, item, context):
        if not context:
            return None
        m = self._ITEM_NAME.match(item)
        if not m:
            return None
        kind, name = m.group(1), m.group(2)
        other_lines = context.splitlines()
        # Find the item in the other side.
        item_start = None
        for i, ol in enumerate(other_lines):
            om = self._ITEM_NAME.match(ol)
            if om and om.group(2) == name:
                item_start = i
                break
        if item_start is None:
            return None
        # Walk back for attributes (#[test], #[cfg(...)], doc comments)
        # — and BLANK lines, mirroring production's collection (the
        # subtree's own leading blank is the insertion's separator;
        # the old explicit prefix compensated for not collecting it).
        subtree_start = item_start
        while subtree_start > 0:
            prev = other_lines[subtree_start - 1].strip()
            if (prev.startswith("#[") or prev.startswith("///")
                    or prev.startswith("//!") or not prev):
                subtree_start -= 1
            else:
                break
        # Walk forward to the closing brace.
        depth = 0
        item_end = item_start
        for i in range(item_start, len(other_lines)):
            depth += other_lines[i].count("{") - other_lines[i].count("}")
            if depth == 0:
                item_end = i + 1
                break
        # Extract the subtree.
        subtree = "\n".join(other_lines[subtree_start:item_end])
        # Find the container by walking back from the item. RR-N-44
        # mirror: depth-aware — a header whose block CLOSED before the
        # item brings the cumulative depth back to 0 and is skipped (a
        # top-level free fn after any impl; a mod member below a closed
        # inner impl).
        container_start = None
        d = 0
        for j in range(subtree_start - 1, -1, -1):
            d -= other_lines[j].count("}") - other_lines[j].count("{")
            if d > 0 and self._CONTAINER.match(other_lines[j]):
                container_start = j
                break
        if container_start is None:
            # RR-N-44 mirror: FILE-LEVEL fallback (EXTEND-83, now
            # reachable via the depth-aware scan for items following
            # closed containers) — the item is top level when no
            # unmatched opener sits above it; the destination is the
            # candidate's EOF with the item's own indentation, the
            # collision scope the WHOLE candidate.
            fd = 0
            for j in range(item_start - 1, -1, -1):
                fd -= other_lines[j].count("}") - other_lines[j].count("{")
                if fd > 0:
                    return None  # inside a non-container block
            for cl in text.splitlines():
                km = self._ITEM_NAME.match(cl)
                if km and km.group(2) == name:
                    return None  # whole-file collision
            indent = ""
            im = __import__("re").match(r"^[ \t]*", other_lines[item_start])
            if im:
                indent = im.group(0)
            base = ""
            for ln in subtree.splitlines():
                if ln.strip():
                    bm = __import__("re").match(r"^[ \t]*", ln)
                    base = bm.group(0) if bm else ""
                    break
            reindented = "\n".join(
                (indent + (ln[len(base):] if base and ln.startswith(base) else ln)
                 if ln.strip() else ln)
                for ln in subtree.splitlines())
            return (len(text), len(text), reindented + "\n")
        container_header = other_lines[container_start].strip()
        # Find the same container in the candidate.
        cand_lines = text.splitlines()
        cont_idx = None
        for i, cl in enumerate(cand_lines):
            if cl.strip() == container_header:
                cont_idx = i
                break
        if cont_idx is None:
            return None
        # Find the container's close brace.
        depth = 0
        close_idx = None
        for i in range(cont_idx, len(cand_lines)):
            depth += cand_lines[i].count("{") - cand_lines[i].count("}")
            if depth == 0 and i > cont_idx:
                close_idx = i
                break
        if close_idx is None:
            return None
        # Scope-qualified collision: does the item name exist in THIS container?
        for k in range(cont_idx + 1, close_idx):
            km = self._ITEM_NAME.match(cand_lines[k])
            if km and km.group(2) == name:
                return None  # genuine collision
        # RR-N-44 mirror: the item's OWN other-side indentation is the
        # source of truth (the old candidate-sniff read the deepest
        # nesting available — a mod whose first content is a nested
        # impl — and returned "" for empty containers).
        indent = ""
        im = __import__("re").match(r"^[ \t]*", other_lines[item_start])
        if im:
            indent = im.group(0)
        # Insert before the closing brace, re-indented to the container's
        # depth (matching the existing primitive — the known divergence fix).
        pos = sum(len(l) + 1 for l in cand_lines[:close_idx])
        pos = min(pos, len(text))
        # Re-indent, RR-N-44 mirror: normalize by DELTA — strip the
        # subtree's base indent (first non-blank line; the attribute
        # collection can lead with a blank line), then add the
        # destination's (the old unconditional prefix double-indented).
        base = ""
        for ln in subtree.splitlines():
            if ln.strip():
                bm = __import__("re").match(r"^[ \t]*", ln)
                base = bm.group(0) if bm else ""
                break
        reindented = "\n".join(
            (indent + (ln[len(base):] if base and ln.startswith(base) else ln)
             if ln.strip() else ln)
            for ln in subtree.splitlines())
        return (pos, pos, reindented + "\n")

    def local_validity(self, text):
        return text.count("{") == text.count("}")


SHADOW_CASES = [
    ("method_insert",
     "impl Client {\n    fn encode(&self) -> Vec<u8> {\n        vec![]\n    }\n}\n",
     "impl Client {\n    fn encode(&self) -> Vec<u8> {\n        vec![]\n    }\n\n    fn decode(&self, data: &[u8]) {\n        // decode\n    }\n}\n",
     [_ob("    fn decode(&self, data: &[u8]) {")]),
    ("collision",
     "impl Client {\n    fn encode(&self) {}\n}\n",
     "impl Client {\n    fn encode(&self) -> Vec<u8> { vec![] }\n}\n",
     [_ob("    fn encode(&self) -> Vec<u8> {")]),
    ("idempotent",
     "impl Foo {\n    fn a(&self) {}\n    fn b(&self) {}\n}\n",
     "impl Foo {\n    fn a(&self) {}\n    fn b(&self) {}\n}\n",
     [_ob("    fn b(&self) {")]),
    ("macro_refused",
     "fn main(){}\n",
     "macro_rules! foo {\n    () => {};\n}\n",
     [_ob("macro_rules! foo {")]),
    ("no_destination",
     "fn main(){}\n",
     "impl Foo {\n    fn bar(&self) {}\n}\n",
     [_ob("    fn bar(&self) {")]),
    ("file_level_after_impl",
     "impl Client {\n    fn encode(&self) -> Vec<u8> {\n        vec![]\n    }\n}\n",
     "impl Client {\n    fn encode(&self) -> Vec<u8> {\n        vec![]\n    }\n}\n\nfn helper() {\n    // free helper\n}\n",
     [_ob("fn helper() {")]),
    ("no_other_side",
     "impl Foo { }", "", [_ob("    fn bar(&self) {}")]),
]


@pytest.mark.parametrize("name,resolved,other,missing", SHADOW_CASES)
def test_shadow_item_agrees(name, resolved, other, missing):
    old = propose_keyed_item_union(resolved, missing, other_side_text=other)
    new = merge_keyed_collection(
        RustItemCodec(), resolved, missing, other_side_text=other,
        mechanism_id="rust.item_engine/v0")
    old_status = str(old.status).lower()
    new_status = new.status.value
    assert old_status == new_status, (
        f"{name}: old={old_status} new={new_status} "
        f"reason={new.certificate.get('reason', '')[:80]}")
    if old_status == "applied":
        assert old.text == new.candidate, (
            f"{name}: texts differ:\n  old: {old.text[:120]}\n"
            f"  new: {(new.candidate or '')[:120]}")


class TestFileLevelFallback:
    """EXTEND-83: file-level items (the file IS the module — schema.rs's
    free fns) have no impl/mod/trait container to anchor on; the codec
    now falls back to end-of-file insertion with the item's own
    indentation, guarded by the same collision check."""

    def test_file_level_fn_inserted_at_eof(self):
        from capybase.keyed_item_union import propose_keyed_item_union
        from capybase.change_accounting import BranchObligation, classify_channel
        ob = BranchObligation(
            line="pub async fn extra(store: &Store) -> Result<Outcome, StoreError> {",
            channel=classify_channel(
                "pub async fn extra(store: &Store) -> Result<Outcome, StoreError> {"),
            status="MISSING", side="replayed", operation="added",
            exclusive=False)
        resolved = "use warehouse::Store;\n\npub async fn existing() {}\n"
        other = (
            "use warehouse::Store;\n\npub async fn existing() {}\n\n"
            "pub async fn extra(store: &Store) -> Result<Outcome, StoreError> {\n"
            "    Ok(Outcome {\n"
            "        touched: 0,\n"
            "        last_key: None,\n"
            "    })\n"
            "}\n")
        r = propose_keyed_item_union(resolved, [ob], other_side_text=other)
        assert str(r.status) == "APPLIED"
        assert "pub async fn extra" in r.text
        assert r.text.rstrip().endswith("}")

    def test_file_level_collision_still_declines(self):
        from capybase.keyed_item_union import propose_keyed_item_union
        from capybase.change_accounting import BranchObligation, classify_channel
        ob = BranchObligation(
            line="pub async fn existing() {}",
            channel=classify_channel("pub async fn existing() {}"),
            status="MISSING", side="replayed", operation="added",
            exclusive=False)
        resolved = "pub async fn existing() {}\n"
        other = "pub async fn existing() {}\npub async fn existing() {}\n"
        r = propose_keyed_item_union(resolved, [ob], other_side_text=other)
        assert str(r.status) != "APPLIED"

    def test_item_inside_impl_uses_container_not_eof(self):
        # The fallback must NOT hijack container-anchored items.
        from capybase.keyed_item_union import _find_destination_container
        other = (
            "struct S;\n\nimpl S {\n"
            "    fn a(&self) {}\n"
            "    fn b(&self) {}\n"
            "}\n")
        r = _find_destination_container("impl S {\n    fn a(&self) {}\n}",
                                        "    fn b(&self) {}", other)
        assert r is not None and r[1] == "    "
