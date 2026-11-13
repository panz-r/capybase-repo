"""Import-union shadow harness (reuse-design stage 2, item 8 — RR51-11).

Stage 3 SWITCHED: the engine (`merge_keyed_collection` + the
production `_import_codec()`) runs the lifecycle and
`propose_import_union` is a thin adapter over it — the engine is
authoritative (the old docstring claimed the reverse). The A/B below
compares the ADAPTER against the raw engine + production codec;
agreement pins the adapter's wire mapping. The stage-2 LOCAL codec
(even a delegating one) is DELETED — production carries its own
adapter codec, and a test-local copy only drifts; the universal
contract is pinned by test_codec_conformance.py.
"""

from __future__ import annotations

import pytest

from capybase.change_accounting import BranchObligation, classify_channel
from capybase.import_union import propose_import_union
from capybase.keyed_collection import merge_keyed_collection


def _ob(line: str, exclusive=False, operation="added") -> BranchObligation:
    return BranchObligation(
        line=line, channel=classify_channel(line), status="MISSING",
        side="replayed", operation=operation, exclusive=exclusive,
    )


SHADOW_CASES = [
    ("grouped_add",
     "use std::collections::{HashMap, BTreeMap};\nfn main(){}",
     [_ob("use std::collections::HashSet;")]),
    ("separate_import",
     "use std::fmt;\nfn main(){}",
     [_ob("use std::io;")]),
    ("rename",
     "use std::fmt::Debug;\nfn main(){}",
     [_ob("use std::fmt::Display as Disp;")]),
    ("exclusive_ignored",
     "use a::Client;\nfn main(){}",
     [_ob("use b::Client;", exclusive=True)]),
    ("non_additive_ignored",
     "use a::Client;\nfn main(){}",
     [_ob("use a::Client;", operation="removed")]),
    ("no_destination",
     "fn main(){}",
     [_ob("use util::X;")]),
    ("idempotent",
     "use std::collections::{HashMap, HashSet};\nfn main(){}",
     [_ob("use std::collections::HashSet;")]),
    ("not_a_use",
     "let x = 1;\nfn main(){}",
     [_ob("let y = 2;")]),
]


@pytest.mark.parametrize("name,resolved,missing", SHADOW_CASES)
def test_shadow_import_agrees(name, resolved, missing):
    from capybase.import_union import _import_codec  # RR51-11
    old = propose_import_union(resolved, missing)
    new = merge_keyed_collection(
        _import_codec(), resolved, missing,
        mechanism_id="rust.import_engine/v0")
    old_status = str(old.status).lower()
    new_status = new.status.value
    assert old_status == new_status, (
        f"{name}: old={old_status} new={new_status} "
        f"reason={new.certificate.get('reason', '')[:80]}")
    if old_status == "applied":
        assert old.text == new.candidate, (
            f"{name}: texts differ:\n  old: {old.text[:120]}\n"
            f"  new: {(new.candidate or '')[:120]}")
