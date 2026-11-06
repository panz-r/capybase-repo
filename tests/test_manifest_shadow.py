"""Manifest-array shadow-mode port (reuse-design stage 2, item 4).

The existing `propose_manifest_union` stays authoritative; the engine
(`merge_keyed_collection` + a manifest codec) runs alongside on the
SAME inputs. `shadow_compare` records divergences; the test asserts
they agree on every shape from the existing test suite.
"""

from __future__ import annotations

import re

import pytest

from capybase.change_accounting import classify_channel
from capybase.deterministic_model import PrimitiveStatus
from capybase.import_union import (
    STATUS_APPLIED,
    STATUS_NOT_APPLICABLE,
)
from capybase.keyed_collection import merge_keyed_collection, shadow_compare
from capybase.manifest_union import (
    _manifest_codec, propose_manifest_union)
from capybase.manifest_union import (
    _FEATURES_IN_TABLE_RE,
    _TOML_ARRAY_RE,
    _parse_toml_array_items,
    _toml_array_item_norm,
)


class _ob:
    """Mirrors the manifest test suite's obligation factory."""
    def __init__(self, line, exclusive=False):
        self.line = line
        self.channel = classify_channel(line)
        self.status = "MISSING"
        self.side = "replayed"
        self.operation = "added"
        self.exclusive = exclusive


class ManifestArrayCodec:
    """The manifest-array codec for the keyed-collection engine.

    Implements the SAME edit shapes as the existing primitive's
    `_try_array_or_feature_union` + `_try_line_transplant`, but through
    the CollectionCodec protocol (span+replacement, not text-in-text-out).
    """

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
            ch = classify_channel(line)
            if ch in ("comment", "formatting"):
                continue
            out.append(line)
        return out

    def _item_vals(self, item):
        """RR-N-45 mirror: the item's additive values scoped to its
        additive array (bare array first, then features-in-table); the
        old whole-line quoted-string extraction injected versions and
        paths into the features array."""
        m_arr = _TOML_ARRAY_RE.match(item.strip())
        if m_arr:
            return _parse_toml_array_items(m_arr.group(3)), "array"
        m_feat = _FEATURES_IN_TABLE_RE.search(item)
        if m_feat:
            return _parse_toml_array_items(m_feat.group(1)), "features"
        return [], None

    def _item_key(self, item):
        m = re.match(r"\s*(\w+)", item.strip())
        return m.group(1) if m else ""

    def _text_array_vals(self, text, item_key, kind):
        if kind == "array":
            for raw_line in text.splitlines(keepends=True):
                line = raw_line.rstrip("\r\n")
                m_old = re.match(rf"^\s*{item_key}\s*=\s*\[(.*)\]\s*$", line)
                if m_old:
                    return _parse_toml_array_items(m_old.group(1))
            return None
        m_feat = re.search(
            rf"{item_key}\s*=\s*\{{[^}}]*?features\s*=\s*\[([^\]]*)\]",
            text)
        if m_feat:
            return _parse_toml_array_items(m_feat.group(1))
        return None

    def _merge_raw(self, old_vals, item_vals):
        seen = {}
        for raw in list(old_vals) + list(item_vals):
            norm = _toml_array_item_norm(raw)
            if norm and norm not in seen:
                seen[norm] = raw
        return [seen[n] for n in sorted(seen)]

    def already_present(self, text, item, context=""):
        """Idempotency: the item's CONTENT is already in the text — in
        the TABLE the addition targets (RR37-16: the same scoped law the
        primitive's codec now applies; the old first-match read a
        prod-table feature as satisfying a dev-dependencies addition)."""
        item_vals, kind = self._item_vals(item)
        if kind is None:
            return item.strip() in text
        if kind == "features":
            m = _manifest_codec().already_present(text, item, context)
            return m
        text_vals = self._text_array_vals(text, self._item_key(item), kind)
        if text_vals is None:
            return False
        have = {_toml_array_item_norm(v) for v in text_vals}
        return all(_toml_array_item_norm(v) in have for v in item_vals)

    def try_edit(self, text, item, context):
        """The same array-union edit the existing primitive does."""
        item_vals, kind = self._item_vals(item)
        if kind is None or not item_vals:
            return None
        item_key = self._item_key(item)

        if kind == "array":
            off = 0
            for raw_line in text.splitlines(keepends=True):
                line = raw_line.rstrip("\r\n")
                m_old = re.match(rf"^\s*{item_key}\s*=\s*\[(.*)\]\s*$", line)
                if m_old:
                    old_items = m_old.group(1)
                    merged = self._merge_raw(
                        _parse_toml_array_items(old_items), item_vals)
                    arr_start = off + line.index("[")
                    arr_end = arr_start + len(old_items) + 2
                    return (arr_start, arr_end, f'[{", ".join(merged)}]')
                off += len(raw_line)
            return None

        m_feat = re.search(
            rf"{item_key}\s*=\s*\{{[^}}]*?features\s*=\s*\[([^\]]*)\]",
            text)
        if m_feat:
            old_items = m_feat.group(1)
            merged = self._merge_raw(
                _parse_toml_array_items(old_items), item_vals)
            return (m_feat.start(1), m_feat.end(1), ", ".join(merged))
        return None

    def local_validity(self, text):
        return text.count("[") == text.count("]")


# The shapes from the existing test suite — the shadow must agree on all.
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
        ManifestArrayCodec(), resolved, missing, other_side_text=other,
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
