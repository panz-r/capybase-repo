"""REVIEW-REPORT-23 Round 35 — Phase 1 pins (the corruption class):
RR35-01 (the declaration-keyword table, RF-709), RR35-06 (the
docstring mask over real text indices), RR35-18 (support counts
records, RF-716), RR35-22 (the shadow-compare normalizer, RF-718),
RR35-38 (atomic_write_json, RF-721)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest


# ---------------------------------------------------------------- 01

def test_rr35_01_multilanguage_declarations_anchor_on_the_name():
    """RR35-01 (fails pre-fix): the keyword-anchors were a Python/
    Rust vocabulary — ``func``/``function``/``export`` anchored
    THEMSELVES, so two different top-level functions in a .go/.js
    file collided into one exclusive family and a one-side copy that
    dropped the other branch's entire addition laundered into
    GENERIC_EXCLUSIVE."""
    from capybase.change_accounting import (
        _anchor_of, derive_missing_obligations,
    )
    assert _anchor_of("func alpha() {") == "alpha"
    assert _anchor_of("function foo() {") == "foo"
    assert _anchor_of("export const retries = 3;") == "retries"
    assert _anchor_of("type Query struct {") == "Query"
    assert _anchor_of("interface Bar {") == "Bar"
    assert _anchor_of("public static void main(String[] a) {") == "main"
    assert _anchor_of("fun onCreate() {") == "onCreate"
    assert _anchor_of("export function baz() {") == "baz"
    # controls: the original vocabulary unchanged; the keyword
    # suppression keeps the colon-followed FIELD shape (``type:``)
    assert _anchor_of("let mut count = 1;") == "count"
    assert _anchor_of("pub const CAP: usize = 3;") == "CAP"
    assert _anchor_of("fn replicate() {") == "replicate"
    assert _anchor_of("impl Foo {") == "Foo"
    assert _anchor_of("trait Clone {") == "Clone"
    assert _anchor_of("if ok {") == ""
    assert _anchor_of("let (a, b) = t;") == ""
    assert _anchor_of("type: String,") == "type"   # a field so named


def test_rr35_01_dropped_go_function_is_not_an_exclusive_choice():
    """RR35-01 (fails pre-fix): the one-side-copy probe — the dropped
    ``func beta()`` addition must come back NON-exclusive (a MISSING
    integration obligation), never laundered as a defensible choice;
    the classic same-field-different-value shape stays exclusive."""
    from capybase.change_accounting import derive_missing_obligations
    merged = "package main\n\nfunc alpha() {\n\tfmt.Println(1)\n}\n"
    obs = derive_missing_obligations(
        "", merged,
        "package main\n\nfunc beta() {\n\tfmt.Println(2)\n}\n",
        merged)
    head = [o for o in obs if o.line.strip().startswith("func")]
    assert head and all(not o.exclusive for o in head)
    # control: two values for the same field remain an exclusive choice
    obs2 = derive_missing_obligations(
        "struct S {\n}\n",
        "struct S {\n    count: u32,\n}\n",
        "struct S {\n    count: u64,\n}\n",
        "struct S {\n    count: u32,\n}\n")
    assert any(o.exclusive for o in obs2)


# ---------------------------------------------------------------- 06

def test_rr35_06_docstring_body_edit_defers_not_executes():
    """RR35-06 (fails pre-fix): a docstring BODY edit whose opener is
    unchanged on both sides — the n=0 diff never presents the opener
    to the sequence-walking mask — classified EXECUTABLE (a phantom
    code obligation) and never reached the deferred ledger."""
    from capybase.change_accounting import (
        derive_deferred_comments, derive_missing_obligations,
    )
    base = ('def handler(x):\n    """Does the thing.\n\n'
            '    Careful.\n    """\n    return x\n')
    replayed = ('def handler(x):\n    """Does the thing.\n\n'
                '    Does the thing with retries=3, using backoff.\n'
                '    """\n    return x\n')
    obs = derive_missing_obligations(base, base, replayed, base)
    assert obs == []          # no phantom executable obligation
    dcs = derive_deferred_comments(base, base, replayed, base)
    assert any("retries=3" in d.line for d in dcs)
    # controls: the opener-in-diff shape still defers WHOLE; a real
    # code addition still lands executable
    obs2 = derive_missing_obligations(
        "def f(x):\n    return x\n",
        "def f(x):\n    return x\n",
        'def f(x):\n    """New docstring\n    with retries=3 body.\n'
        '    """\n    return x\n',
        "def f(x):\n    return x\n")
    assert obs2 == []
    dcs2 = derive_deferred_comments(
        "def f(x):\n    return x\n",
        "def f(x):\n    return x\n",
        'def f(x):\n    """New docstring\n    with retries=3 body.\n'
        '    """\n    return x\n',
        "def f(x):\n    return x\n")
    assert len(dcs2) == 3     # opener + body + closer, whole
    obs3 = derive_missing_obligations(
        "int a(void);\n", "int a(void);\n",
        "int a(void);\nint b(void);\n", "int a(void);\n")
    assert [(o.line, o.channel) for o in obs3] == \
        [("int b(void);", "executable")]
    # control: a dropped DELETION (removed line still present in the
    # candidate) remains an obligation — the rewrite kept the branch
    obs4 = derive_missing_obligations(
        "fn a() { 1 }\nfn b() { 2 }",
        "fn a() { 1 }\nfn b() { 2 }",
        "fn a() { 1 }",
        "fn a() { 1 }\nfn b() { 2 }")
    assert [o.status for o in obs4] == ["DROPPED_DELETION"]


# ---------------------------------------------------------------- 18

def _rec(mech, pairs):
    from capybase.experience import (
        PROVENANCE_DETERMINISTIC_PROVEN, RepairExperience,
    )
    return RepairExperience(
        provenance=PROVENANCE_DETERMINISTIC_PROVEN,
        problem_keys=("D0:a.py:x",), problem_evidence=(),
        plan_id="p", plan_origin="deterministic",
        mechanisms=(mech,) * len(pairs),
        files=("a.py",) * len(pairs), rewrites=tuple(pairs), rounds=1)


def test_rr35_18_support_counts_records_not_sites():
    """RR35-18 (fails pre-fix): ONE record with three DISTINCT
    same-head sites (the multi-site migration plan) dedup-survived
    the pair-key seat and landed as three units — support 3 from one
    session, promoted into the durable registry on inflated
    evidence."""
    from capybase.mining import mine_patterns
    one = _rec("typed_REPLACE_REGION", [
        ("migrate('a')", "migrate2('a')"),
        ("migrate('b')", "migrate2('b')"),
        ("migrate('c')", "migrate2('c')"),
    ])
    assert mine_patterns([one]) == []      # support 1 < 3 — no rule
    three = [_rec("typed_REPLACE_REGION",
                  [(f"migrate('{c}')", f"migrate2('{c}')")])
             for c in "abc"]
    rules = mine_patterns(three)
    assert len(rules) == 1
    assert rules[0].support == 3          # three RECORDS
    assert rules[0].consistency == 1.0


# ---------------------------------------------------------------- 22

def test_rr35_22_shadow_compare_normalizes_the_wire_status():
    """RR35-22 (fails pre-fix): the legacy wire status ("APPLIED")
    compared verbatim against the engine value ("applied") — every
    agreeing case recorded a spurious divergence and the text leg
    (the wrong-splice class the shadow exists to record) was
    unreachable with real wire inputs."""
    from enum import Enum
    from types import SimpleNamespace as NS
    from capybase.keyed_collection import shadow_compare

    class _St(Enum):
        APPLIED = "applied"

    d = shadow_compare(
        "import", NS(status="APPLIED", text="a\nb\n"),
        NS(status=_St.APPLIED, candidate="a\nb\n"))
    assert d == []                         # agreeing — no noise
    d2 = shadow_compare(
        "import", NS(status="APPLIED", text="a\nX\n"),
        NS(status=_St.APPLIED, candidate="a\nb\n"))
    assert [x.item for x in d2] == ["(text)"]   # the live leg
    d3 = shadow_compare(
        "import", NS(status="NOT_APPLICABLE", text=""),
        NS(status=_St.APPLIED, candidate="x\n"))
    assert [x.item for x in d3] == ["(status)"]


# ---------------------------------------------------------------- 38

def test_rr35_38_atomic_write_json_cleans_and_refuses_nan(tmp_path):
    """RR35-38 (the adjudicated residue, fails pre-fix): none of the
    three bare writers cleaned a partial tmp on a failed write, and
    none refused non-finite output — a NaN persisted as a bare
    ``NaN`` token the round-trip then kept (RR35-39's serializer
    leg). The helper carries the three legs: pid-tagged tmp,
    finally-cleanup, allow_nan=False."""
    from capybase.atomic_io import atomic_write_json
    p = tmp_path / "rec.json"
    atomic_write_json(p, {"a": 1}, indent=2, newline=True)
    assert p.read_text() == '{\n  "a": 1\n}\n'
    assert not list(tmp_path.glob("*.tmp*"))   # no litter on success
    # a failing write leaves the ORIGINAL intact and NO tmp litter
    import capybase.atomic_io as aio
    real_dumps = aio.json.dumps
    aio.json.dumps = lambda *a, **k: (_ for _ in ()).throw(
        ValueError("boom"))
    try:
        with pytest.raises(ValueError):
            atomic_write_json(p, {"a": 2})
    finally:
        aio.json.dumps = real_dumps
    assert json.loads(p.read_text()) == {"a": 1}
    assert not list(tmp_path.glob("*.tmp*"))
    # non-finite output is a save-time error, never a bare token
    with pytest.raises(ValueError):
        atomic_write_json(tmp_path / "nan.json", {"x": float("nan")})
    assert not (tmp_path / "nan.json").exists()
