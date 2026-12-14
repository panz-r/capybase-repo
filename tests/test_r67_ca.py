"""Pins worked in the r67-ca round (synthetic shapes, no corpus text).

This file carries the round's behavioural pins whose home test file
is not in the round's edit list.
"""

from __future__ import annotations

from capybase.change_accounting import BranchObligation
from capybase.deterministic_model import PrimitiveStatus
from capybase.import_union import (
    STATUS_APPLIED, _import_codec, propose_import_union,
)
from capybase.keyed_collection import merge_keyed_collection


def _missing_add(line: str) -> BranchObligation:
    return BranchObligation(
        line=line, status="MISSING", side="replayed",
        operation="added", exclusive=False,
    )


def test_group_import_closure_records_the_obligation_line():
    """(fails pre-fix) a brace-group import is applied as its rendered
    leaves, and the closure was recorded under the LEAF line — the
    engine's closed list is the item handed to try_edit. The claim
    filter compares a certificate against obligations' OWN normalized
    lines, so a group obligation was never claimed: the applied
    certificate listed closed "obligations" that are not obligations,
    and the fulfilled group line stayed in every later remaining
    count. The closure now records the original obligation line; the
    leaves keep riding their forensic keys."""
    text = "use std::fmt;\nfn main() {}\n"
    res = merge_keyed_collection(
        _import_codec(), text,
        [_missing_add('use std::io::{Read, Write};')],
        other_side_text="",
    )
    assert res.status == PrimitiveStatus.APPLIED
    # the union itself is untouched: both leaves landed ...
    assert "use std::io::Read;" in res.candidate
    assert "use std::io::Write;" in res.candidate
    # ... and the closure names the obligation the codec fulfilled
    closed = res.certificate.get("closed_obligations", [])
    assert "use std::io::{Read, Write};" in closed

    # the wire mapping — the claim filter's actual diet — says the same
    wire = propose_import_union(
        text, [_missing_add('use std::io::{Read, Write};')])
    assert wire.status == STATUS_APPLIED
    assert ("use std::io::{Read, Write};"
            in (wire.certificate or {}).get("closed_obligations", []))


def test_plain_import_closure_records_the_obligation_line():
    """Control (green on both spellings): a single-leaf import's
    closure names its own line — the shape the claim filter always
    matched."""
    text = "use std::fmt;\nfn main() {}\n"
    res = merge_keyed_collection(
        _import_codec(), text,
        [_missing_add("use std::io::Read;")],
        other_side_text="",
    )
    assert res.status == PrimitiveStatus.APPLIED
    assert "use std::io::Read;" in res.candidate
    assert "use std::io::Read;" in res.certificate.get(
        "closed_obligations", [])
