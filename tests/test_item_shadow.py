"""Keyed-item shadow harness (reuse-design stage 2, item 6a — RR51-11).

Stage 3 SWITCHED: the engine (`merge_keyed_collection` + the
production `_item_codec()`) runs the lifecycle and
`propose_keyed_item_union` is a thin adapter over it — the engine is
authoritative (the old docstring claimed the reverse). The A/B below
compares the ADAPTER against the raw engine + production codec;
agreement pins the adapter's wire mapping. The stage-2 LOCAL replica
is DELETED (drift risk); the universal contract is pinned by
test_codec_conformance.py.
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
    from capybase.keyed_item_union import _item_codec  # RR51-11: the production codec
    old = propose_keyed_item_union(resolved, missing, other_side_text=other)
    new = merge_keyed_collection(
        _item_codec(), resolved, missing, other_side_text=other,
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
