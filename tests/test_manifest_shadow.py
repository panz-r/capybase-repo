"""Manifest-array shadow harness (reuse-design stage 2, item 4 — RR51-11).

Stage 3 SWITCHED: the engine (`merge_keyed_collection` + the
production `_manifest_codec()`) runs the lifecycle and
`propose_manifest_union` is a thin adapter over it — the engine is
authoritative (the old docstring claimed the reverse). The A/B below
compares the ADAPTER against the raw engine + production codec;
agreement pins the adapter's wire mapping. The stage-2 LOCAL replica
is DELETED (drift risk — it validated itself, not any production
path); the universal contract is pinned by test_codec_conformance.py.
"""

from __future__ import annotations

import re

import pytest

from capybase.change_accounting import classify_channel
from capybase.import_union import STATUS_APPLIED
from capybase.keyed_collection import merge_keyed_collection, shadow_compare
from capybase.manifest_union import (
    _manifest_codec, propose_manifest_union)

class _ob:
    """Mirrors the manifest test suite's obligation factory."""
    def __init__(self, line, exclusive=False):
        self.line = line
        self.channel = classify_channel(line)
        self.status = "MISSING"
        self.side = "replayed"
        self.operation = "added"
        self.exclusive = exclusive


SHADOW_CASES = [
    ("feature_list", 'tokio = { version = "1.0", features = ["rt"] }\n',
     [_ob('tokio = { version = "1.0", features = ["macros"] }')], ""),
    ("members", 'members = ["crate-a", "crate-b"]\n',
     [_ob('members = ["crate-c"]')], ""),
    ("idempotent", 'tokio = { version = "1.0", features = ["rt", "macros"] }\n',
     [_ob('tokio = { version = "1.0", features = ["macros"] }')], ""),
    ("version_bump", 'tokio = { version = "1.52.2" }\n',
     [_ob('tokio = { version = "1.51.3" }', exclusive=True)], ""),
    ("multi_features", 'tokio = { version = "1.0", features = ["rt"] }\n',
     [_ob('tokio = { version = "1.0", features = ["macros", "net"] }')], ""),
    ("simple_array", 'keywords = ["rust", "async"]\n',
     [_ob('keywords = ["runtime"]')], ""),
]


@pytest.mark.parametrize("name,resolved,missing,other", SHADOW_CASES)
def test_shadow_manifest_agrees(name, resolved, missing, other):
    """Old (authoritative) and new (engine) must agree on every shape."""
    old = propose_manifest_union(resolved, missing, other_side_text=other)
    new = merge_keyed_collection(
        _manifest_codec(), resolved, missing, other_side_text=other,
        mechanism_id="toml.manifest_engine/v0")

    divergences = shadow_compare("manifest_union", old, new)
    # Status agreement is the minimum bar for the port.
    old_status = str(old.status).lower()
    new_status = new.status.value
    assert old_status == new_status, (
        f"{name}: old={old_status} new={new_status} "
        f"divergences={[(d.item, d.old_status, d.new_status) for d in divergences]}")
    # Text agreement when both applied.
    if old_status == STATUS_APPLIED:
        assert old.text == new.candidate, (
            f"{name}: applied texts differ:\n"
            f"  old: {old.text[:120]}\n  new: {new.candidate[:120]}")


def test_rr6_32_hyphenated_and_dotted_crate_keys():
    """RR6-32 (fails pre-fix): \\w+ truncated crate names at the first
    hyphen/dot — tokio-util's key became "tokio", and its features
    spliced INTO tokio's array (the prefix-parent corruption) or the
    edit was silently lost. Crate names legally carry '-' and '.';
    the interpolated keys are re.escape'd (a raw '.' would be a
    wildcard — a hazard the wider key class itself introduces)."""
    from capybase.manifest_union import _manifest_codec
    codec = _manifest_codec()
    both = '[dependencies]\ntokio = ["fs"]\ntokio-util = ["codec"]\n'
    # VICTIM: the hyphenated crate edits ITS OWN array, never tokio's
    out = codec.try_edit(both, 'tokio-util = ["net"]', "")
    assert out is not None and out[0] > both.index("tokio-util"), (
        f"tokio-util must edit its own array; got {out!r}")
    assert '"codec", "net"' in out[2]
    # the plain crate is untouched by the neighbor's edit
    out2 = codec.try_edit(both, 'tokio = ["io"]', "")
    assert out2 == (23, 29, '["fs", "io"]')
    # hyphen-only manifests splice (pre-fix the edit was LOST: no prefix
    # crate to mis-splice into)
    only = '[dependencies]\ntokio-util = ["codec"]\n'
    out3 = codec.try_edit(only, 'tokio-util = ["net"]', "")
    assert out3 is not None and "net" in out3[2]
    # dotted crates splice exactly (a raw '.' would wildcard)
    out4 = codec.try_edit(
        '[dependencies]\nfoo.bar = ["a"]\n', 'foo.bar = ["b"]', "")
    assert out4 is not None and out4[2] == '["a", "b"]'
