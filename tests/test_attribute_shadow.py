"""Attribute-meta shadow harness (reuse-design stage 2, item 7a — RR51-11).

Stage 3 SWITCHED: the engine (`merge_keyed_collection` + the
production `_attribute_codec()`) runs the lifecycle and
`propose_attribute_meta_union` is a thin adapter over it — the engine
is authoritative (the old docstring claimed the reverse). The A/B
below compares the ADAPTER against the raw engine + production codec;
agreement pins the adapter's wire mapping. The stage-2 LOCAL replica
is DELETED (drift risk); the universal contract is pinned by
test_codec_conformance.py.
"""

from __future__ import annotations

import re

import pytest

from capybase.change_accounting import BranchObligation
from capybase.keyed_collection import merge_keyed_collection
from capybase.attribute_meta_union import propose_attribute_meta_union


def _ob(line: str) -> BranchObligation:
    return BranchObligation(
        line=line, channel="directive", status="MISSING",
        side="replayed", operation="added", exclusive=False,
    )


#: The lint/attribute kinds that UNION (both sides' items merge).
_UNIONABLE = {"derive", "allow", "warn"}
#: Never unioned — opaque or safety-critical.
_NEVER = {"deny", "forbid", "cfg", "repr", "cfg_attr"}

_BUILTIN_DERIVES = frozenset({
    "Debug", "Clone", "Copy", "PartialEq", "Eq", "Hash",
    "Default", "PartialOrd", "Ord",
})

_ATTR_RE = re.compile(r"#\[(\w+)\(([^)]*)\)\]")


SHADOW_CASES = [
    ("builtin_derive", "#[derive(Debug, Clone)]\nstruct S { x: u32 }",
     [_ob("#[derive(Debug, PartialEq)]")]),
    ("external_derive", "#[derive(Debug)]\nstruct S {}",
     [_ob("#[derive(Serialize)]")]),
    ("allow_lint", "#[allow(dead_code)]\nfn main(){}",
     [_ob("#[allow(unused_variables)]")]),
    ("warn_lint", "#[warn(unused_imports)]\nfn main(){}",
     [_ob("#[warn(deprecated)]")]),
    ("deny_refused", "#[deny(unsafe_code)]\nfn main(){}",
     [_ob("#[deny(unused_variables)]")]),
    ("forbid_refused", "#[forbid(unsafe_code)]\nfn main(){}",
     [_ob("#[forbid(unused_variables)]")]),
    ("cfg_refused", '#[cfg(feature = "x")]\nfn main(){}',
     [_ob('#[cfg(feature = "y")]')]),
    ("repr_refused", "#[repr(C)]\nstruct S {}",
     [_ob("#[repr(packed)]")]),
    ("lint_mismatch", "#[allow(dead_code)]\nfn main(){}",
     [_ob("#[deny(dead_code)]")]),
    ("idempotent", "#[derive(Debug, Clone)]\nstruct S {}",
     [_ob("#[derive(Clone)]")]),
    ("all_present", "#[derive(Debug, Clone, Serialize)]\nstruct S {}",
     [_ob("#[derive(Clone, Serialize)]")]),
    # RR-N-48: multi-site ambiguity declines (the site is undecidable
    # without the other side's text — the old first-match corrupted the
    # wrong struct)
    ("multi_site_ambiguous",
     "#[derive(Debug, Clone)]\npub struct Config {\n    pub name: String,\n}\n\n#[derive(Debug)]\npub struct Metrics {\n    pub count: u64,\n}\n",
     [_ob("#[derive(Debug, Default)]")]),
]


@pytest.mark.parametrize("name,resolved,missing", SHADOW_CASES)
def test_shadow_attr_agrees(name, resolved, missing):
    from capybase.attribute_meta_union import _attribute_codec  # RR51-11: the production codec
    old = propose_attribute_meta_union(resolved, missing)
    new = merge_keyed_collection(
        _attribute_codec(), resolved, missing,
        mechanism_id="rust.attr_engine/v0")
    old_status = str(old.status).lower()
    new_status = new.status.value
    assert old_status == new_status, (
        f"{name}: old={old_status} new={new_status} "
        f"reason={new.certificate.get('reason', '')[:80]}")
    if old_status == "applied":
        # Content agreement (both contain the unioned traits).
        old_traits = set(re.findall(r"\w+", old.text))
        new_traits = set(re.findall(r"\w+", new.candidate or ""))
        assert old_traits == new_traits, (
            f"{name}: trait sets differ:\n  old only: {old_traits - new_traits}"
            f"\n  new only: {new_traits - old_traits}")
