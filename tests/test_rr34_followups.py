"""R34 FOLLOW-UPS — the RF extractions the ledger registered.

RF-701 (one line-grid helper: union_text.line_cells), RF-702 (the
OutcomeLatch with arm-on-outcome semantics — carrying a LIVE FIX:
the add_add consult's wire-error arm never released its latch,
RR34-16's disease at the second consult), RF-703 (the declarative
strictness table at repair_task's parse), RF-706's texts_from_text
(named, next to _apply_operations, consumed by the simulator, the
oracle, and the landing), RF-708 (the record_id constructor).

RF-708's leg-1 (the candidate leg's typed failure) is already fully
expressed by RR34-31's landed c_ok law; its leg-3 (same-file
resolution for bare symbols) stays REJECTED — RR16-06's pinned law
admits 'main' in main.go (a bare identifier names no file); the
masked-code search is the calibrated form.
"""

from __future__ import annotations

import pathlib

import pytest

SRC = pathlib.Path(__file__).parent.parent / "src" / "capybase"


class NS:
    def __init__(self, **kw):
        self.__dict__.update(kw)


def test_fu702_add_add_wire_error_releases_the_latch():
    """FU-702 (fails pre-fix): the add_add consult armed its TRIED
    latch at the door and its wire-error arm never released it —
    RR34-16's disease at the second consult: an error is not an
    answer, the still-due consult must ASK AGAIN (pre-fix: the
    next call returned a bare None at the door, journaled nowhere)."""
    from capybase.composition_guard import add_add_consult
    import capybase.decisions as dec

    orch = NS(
        config=NS(features=NS(add_add_consult=True),
                  model=NS(model="m"), systemone=None),
        _step_file_sides={"f.py": {
            "current": "a\n" * 30, "replayed": "b\n" * 40,
            "base": ""}},
        _add_add_consult_client=object())
    unit = NS(original_worktree_text="x\n" * 50)
    accepted = [(unit, NS(model_name="other", provenance="p"))]
    state = {"calls": 0}

    def _flaky_ask(client, question, **k):
        state["calls"] += 1
        if state["calls"] == 1:
            raise RuntimeError("wire down")
        # second call: a confident CURRENT take
        return NS(ok=True, answer=NS(choice="take_current_file",
                                     probabilities=None))

    real_ask = dec.ask_question
    dec.ask_question = _flaky_ask
    try:
        r1 = add_add_consult(orch, "f.py", accepted, "z\n" * 50)
        assert r1 is not None
        assert r1[1] == "add_add_consult_declined"
        assert r1[2].get("asked") is False
        # the still-due consult ASKS AGAIN (pre-fix: bare None here)
        r2 = add_add_consult(orch, "f.py", accepted, "z\n" * 50)
        assert r2 is not None
        assert r2[1] == "add_add_file_taken"
        assert r2[2].get("choice") == "take_current_file"
        # control: an ANSWERED consult consumed the latch — the
        # next call declines at the door (bare None)
        r3 = add_add_consult(orch, "f.py", accepted, "z\n" * 50)
        assert r3 is None
        assert state["calls"] == 2
    finally:
        dec.ask_question = real_ask


def test_fu702_outcome_latch_law():
    """FU-702: the latch's own law — register arms at the door and
    release un-arms (the consult idiom); due/consume arm AFTER the
    outcome (the mechanism idiom); the constructor COPIES its initial
    set (RR26-03: never alias the caller's state)."""
    from capybase.outcome_latch import OutcomeLatch
    external = {"k"}
    lat = OutcomeLatch(external)
    external.add("other")            # the copy must not see this
    assert lat.due("k") is False     # initial consumed
    assert lat.due("new") is True
    # register idiom: check-and-arm at the door
    assert lat.register("door") is True
    assert lat.register("door") is False   # second attempt blocked
    lat.release("door")              # an error is not an answer
    assert lat.register("door") is True
    # due/consume idiom: arm AFTER the outcome
    assert lat.due("mech") is True
    lat.due("mech")                  # a decline is not an attempt
    assert lat.due("mech") is True
    lat.consume("mech")
    assert lat.due("mech") is False


def test_fu706_texts_from_text():
    """FU-706: the one line space every plan judge and the landing
    ride — split + conditional phantom pop (RR20-50); a path absent
    from the source stays ABSENT (the created-file law: an absent
    file is never ['']); the eol map feeds the write-back mirror."""
    from capybase.plan_simulate import texts_from_text
    src = {"a.txt": "1\n2\n3\n", "b.txt": "no-eol", "c.txt": ""}
    eol, texts = texts_from_text(src.get, ["a.txt", "b.txt",
                                           "c.txt", "new.txt"])
    assert texts["a.txt"] == ["1", "2", "3"]   # phantom popped
    assert eol["a.txt"] is True
    assert texts["b.txt"] == ["no-eol"]        # NOEOL: no phantom
    assert eol["b.txt"] is False
    # RR43-11 (RF-894) SUPERSEDES the old `== [""]` cell: the
    # empty-present file maps to [] — one phantom line let a (1,1)
    # replace "fit" and inject content into a file with nothing to
    # replace (the created-file law applied symmetrically)
    assert texts["c.txt"] == []               # empty file: no lines
    assert eol["c.txt"] is False
    assert "new.txt" not in texts              # absent stays absent
    assert "new.txt" not in eol


def test_fu701_line_cells_is_the_splice_grid():
    """FU-701: union_text.line_cells — the splice/reassembly
    coordinate space under one name: cells keep their own \\r (a
    CRLF file's cells end \\r; mixed endings survive per-cell), the
    trailing terminator is the phantom cell, and the three repair-
    chain sites (the relocation's pop/rejoin in the orchestrator,
    both injectors) speak it (source-form — the behavior pins are
    RR34-01/RR34-01b/R34RP-3's)."""
    from capybase.union_text import line_cells, join_cells
    assert line_cells("a\r\nb\n") == ["a\r", "b", ""]
    assert join_cells(["a\r", "b", ""]) == "a\r\nb\n"
    assert line_cells("") == [""]
    for mod, needle in (
            ("orchestrator.py", "_line_cells_sc("),
            ("verification.py", "line_cells("),
    ):
        text = (SRC / mod).read_text(encoding="utf-8")
        assert needle in text, mod


def test_fu703_strictness_table_governs_the_parse():
    """FU-703: the declarative strictness table — both numeric/
    scoping fields' malformed-value laws in ONE table consumed by
    the shared validator (adding a field forces choosing its law);
    behavior unchanged from RR34-03's pins (strict decline on
    garbage, absent/null takes the declared default)."""
    import capybase.repair_task as rt
    table = getattr(rt, "_FIELD_LAWS", None)
    assert table is not None
    assert set(table) == {"lines", "occurrence"}
    parse = rt._parse_transform_object
    # malformed lines / occurrence decline (RR34-03's law, through
    # the table now)
    assert parse({"kind": "REPLACE_SYMBOL", "symbol": "a",
                  "lines": [3.0]}, rt.TYPED_KINDS) is None
    assert parse({"kind": "REPLACE_SYMBOL", "symbol": "a",
                  "occurrence": -1}, rt.TYPED_KINDS) is None
    # absent/null take the declared defaults
    tt = parse({"kind": "REPLACE_SYMBOL", "symbol": "a"},
               rt.TYPED_KINDS)
    assert tt.lines == () and tt.occurrence == 0
    # healthy values ride through
    tt2 = parse({"kind": "REPLACE_SYMBOL", "symbol": "a",
                 "lines": [2, 3], "occurrence": 1},
                rt.TYPED_KINDS)
    assert tt2.lines == (2, 3) and tt2.occurrence == 1


def test_fu708_record_id_is_the_one_constructor():
    """FU-708: the evidence-identity law under one constructor —
    every replay-plan record id rides record_id (the pass identity
    inside: the same stopped commit rescued under two candidates is
    two witnesses, never one); source-form over the adapter."""
    from capybase.plan_fabric_adapter import record_id
    assert record_id("plan", "oid1:stable9", "ob1") == \
        "plan:oid1:stable9:ob1"
    text = (SRC / "plan_fabric_adapter.py").read_text(
        encoding="utf-8")
    assert text.count("record_id(") >= 3   # the three id seats
