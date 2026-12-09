"""The union family's other-side walks share the "\n" line axis.

The keyed-item codec's law (stated in named_field_union's own comment
and in keyed_item_union): line lists split on ``"\n"`` ONLY —
``str.splitlines()`` also breaks on ``\x0b/\x0c/\x85/\u2028/...``, so
a wide-boundary byte inside a line comment tears the comment in two
and resurrects the tail as a LIVE line. A container header or an
attribute that exists only inside a comment then binds the union
(commented-out code is dead code; the masker blanks it, and the plain
grid must agree with the masked one). These pins hold that law at the
named-field codec's struct walk and at the attribute codec's anchor
walk: the phantom half-line must never anchor.
"""

from __future__ import annotations

from capybase.attribute_meta_union import propose_attribute_meta_union
from capybase.change_accounting import BranchObligation
from capybase.import_union import (
    STATUS_APPLIED,
    STATUS_NOT_APPLICABLE,
)
from capybase.named_field_union import propose_named_field_union


def _ob(line: str, channel: str) -> BranchObligation:
    return BranchObligation(
        line=line, channel=channel, status="MISSING",
        side="replayed", operation="added", exclusive=False,
    )


def test_named_field_walk_never_binds_a_commented_struct():
    """A struct header living only in the tail of a line comment (one
    \x0c away from the comment's head) must not anchor the field."""
    resolved = "struct Beta {\n    c: u32,\n}\n"
    other = ("struct Alpha {\n"
             "    a: u32,\n"
             "}\n"
             "// gone\x0cstruct Beta {\n"
             "    pub b: u32,\n"
             "}\n")
    r = propose_named_field_union(
        resolved, [_ob("pub b: u32,", "executable")],
        other_side_text=other)
    assert r.status == STATUS_NOT_APPLICABLE
    assert "b: u32" not in r.text


def test_attribute_anchor_walk_never_binds_a_commented_derive():
    """A derive line living only in the tail of a line comment must
    not anchor the container (pre-fix the phantom half-line rose as a
    live context line and the union APPLIED onto it)."""
    resolved = "#[derive(Debug)]\npub struct Config {\n    a: u32,\n}\n"
    other = ("// stale\x0c#[derive(Debug, PartialEq)]\n"
             "pub struct Config {\n    a: u32,\n}\n")
    r = propose_attribute_meta_union(
        resolved, [_ob("#[derive(Debug, PartialEq)]", "directive")],
        other_side_text=other)
    assert r.status == STATUS_NOT_APPLICABLE
    assert r.text == resolved


def test_the_live_anchors_still_apply():
    """Control: the same shapes with the anchor OUTSIDE the comment
    still union (the decline is the phantom's, not the law's)."""
    resolved = "#[derive(Debug)]\npub struct Config {\n    a: u32,\n}\n"
    other = ("#[derive(Debug, PartialEq)]\n"
             "pub struct Config {\n    a: u32,\n}\n")
    r = propose_attribute_meta_union(
        resolved, [_ob("#[derive(Debug, PartialEq)]", "directive")],
        other_side_text=other)
    assert r.status == STATUS_APPLIED
    assert "PartialEq" in r.text
