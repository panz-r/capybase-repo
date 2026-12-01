"""TRIAL-R63 follow-ups — the registered-not-fixed backlog, landed:

IC-RESCUE-LOOP (TRIAL-R59's registration, redis-0032): the R59 anatomy
— a 65,189-event journal ending in an UNBOUNDED
file_validated -> mechanism_effect -> gate_pass_cache_rescued ->
build_probe cycle: TWO cached shas rescued 5,424/5,423 times in one
A<->B oscillation (the just-failed-sha skip alternates the pick; the
gate flapped pass/fail on identical bytes) until the 2300s wall killed
the run. THE FIX: the rescue is a bounded second chance per CONTENT —
`_gate_pass_cache_lookup` counts rescues per (path, sha); past 3 the
entry declines (reason rescue_repeat_cap) and the caller falls through
to the repair path — the honest escalation — instead of spinning.

IC-RUN-REPAIR (TRIAL-R59's registration, zenodo-0070's PASS row): a
3-line CONSECUTIVE lost docstring run shipped unrepaired — v1's
both-neighbors matcher cannot fire when adjacent lines are lost (each
lost line's next neighbor is itself lost). THE FIX: maximal-run
anchoring in `_repair_lost_both_sides_lines` — the run's OUTER
neighbors (prev-of-first, next-of-last) do stand; when that pair is
adjacent exactly once, the whole side run goes back verbatim.

Plus the LIVE PROOF companion fact: TRIAL-R62's IC-ASYM-NO-LLM seat,
re-run on guzzle-history-0047 itself -> PASS sim 1.0 marker-free (the
asym_era_take_offered event carrying the flight's exact 257:0 vote)."""

from __future__ import annotations

from types import SimpleNamespace

from capybase.conflict_model import ConflictSide, ConflictUnit
from capybase.orchestrator import Orchestrator
from capybase.whole_file_sides import _repair_lost_both_sides_lines


# ------------------------------------------------------------------
# IC-RESCUE-LOOP
# ------------------------------------------------------------------

class _RecJ:
    def __init__(self):
        self.events = []

    def emit(self, et, payload=None, **kw):
        self.events.append((et, payload or {}))


class _AlwaysPassVer:
    def verify_file(self, *a, **kw):
        return SimpleNamespace(passed=True)


def _unit() -> ConflictUnit:
    return ConflictUnit(
        session_id="s", step_index=1, path="src/config.c",
        language="c", conflict_type="UU", unit_id="src/config.c:1:0",
        unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text="b\n"),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text="c\n"),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text="r\n"),
        original_worktree_text="b\n", marker_span=(0, 0),
    )


def _rescue_orch(entries):
    o = Orchestrator.__new__(Orchestrator)
    o.journal = _RecJ()
    o.step = 1
    o.git = SimpleNamespace(repo="/tmp/rescue-pin")  # repo_root kwarg
    o.verification = _AlwaysPassVer()
    o._gate_pass_cache = {"src/config.c": entries}
    return o


def _lookup(o, buffer):
    return o._gate_pass_cache_lookup(
        "src/config.c", "c", "b\n", [_unit()], buffer,
        pristine_side_texts=None)


def test_the_r59_oscillation_is_bounded():
    """THE R59 ANATOMY in miniature: two cached buffers alternating as
    the just-failed content rescues each other — after THREE rescues
    apiece both decline and the lookup returns None (the caller falls
    through to the repair path; at the parent this loop is unbounded —
    10,847 rescues at redis-0032)."""
    buf_a, buf_b = "int a() { return 1; }\n", "int b() { return 2; }\n"
    o = _rescue_orch([("158748f1c3dd2f04", buf_a),
                      ("f3eb98a0d35945cf", buf_b)])
    rescued = 0
    for i in range(10):  # at the parent this would rescue all 10
        # alternate the just-failed buffer — the oscillation's driver
        hit = _lookup(o, buf_a if i % 2 == 0 else buf_b)
        if hit is None:
            break
        rescued += 1
        assert hit[1] in (buf_a, buf_b)
    assert rescued == 6  # 3 per content, then the cap declines both
    declines = [p for et, p in o.journal.events
                if et == "gate_pass_cache_declined"
                and p.get("reason") == "rescue_repeat_cap"]
    assert declines, "the cap decline names itself"
    assert {d["rescues"] for d in declines} == {3}
    assert {d["sha"] for d in declines} == {
        "158748f1c3dd2f04", "f3eb98a0d35945cf"}


def test_first_time_rescues_still_work():
    """The cap bounds REPEATS, not rescues: a fresh content rescues
    normally (the S28-358 behavior unchanged), the same content up to
    3 times, the 4th declines."""
    buf_a = "int a() { return 1; }\n"
    o = _rescue_orch([("158748f1c3dd2f04", buf_a)])
    hits = [_lookup(o, "something-else-entirely\n") for _ in range(4)]
    assert hits[0] is not None and hits[0][1] == buf_a
    assert hits[1] is not None and hits[2] is not None
    assert hits[3] is None  # the 4th is past the cap
    rescued = [p for et, p in o.journal.events
               if et == "gate_pass_cache_rescued"]
    assert len(rescued) == 3


# ------------------------------------------------------------------
# IC-RUN-REPAIR
# ------------------------------------------------------------------

def test_the_zenodo_0070_run():
    """0070's shape: a 3-line CONSECUTIVE run (''' closer, opener,
    body) lost whole — v1's neighbors are each other, so nothing fires
    per-line; the run pass anchors on the OUTER pair (top, bottom) and
    restores all three verbatim."""
    side = b"top\n'''\nopener line\nbody line\nbottom\n"
    fixed, records = _repair_lost_both_sides_lines(side, side,
                                                   b"top\nbottom\n")
    assert fixed == side  # the run back, byte-for-byte
    assert len(records) == 3
    assert all(r["via"] == "replayed" for r in records)
    assert all(r["run"] == 3 for r in records)
    assert all(r["prev"] == "top" and r["next"] == "bottom"
               for r in records)


def test_mixed_isolated_line_plus_run():
    """The two arms compose: v1 repairs the isolated loss (neighbors
    present), the run pass repairs the consecutive pair v1 cannot
    reach."""
    side = b"p\nL1\ns\nq\nR1\nR2\nr\n"
    fixed, records = _repair_lost_both_sides_lines(
        side, side, b"p\ns\nq\nr\n")
    assert fixed == side
    singles = [r for r in records if "run" not in r]
    runs = [r for r in records if "run" in r]
    assert len(singles) == 1 and singles[0]["line"] == "L1"
    assert len(runs) == 2 and all(r["run"] == 2 for r in runs)
    assert {r["line"] for r in runs} == {"R1", "R2"}


def test_run_ambiguity_fails_open():
    """The outer pair standing TWICE declines the run — the fail-open
    law (ambiguous context stays lost and rides the residual event)."""
    side = b"top\n'''\nopener\nbottom\n"
    buf = b"top\nbottom\ntop\nbottom\n"
    fixed, records = _repair_lost_both_sides_lines(side, side, buf)
    assert fixed == buf  # unchanged — no unique site
    assert records == []


def test_repair_does_not_resurrect_line_deleted_by_other_parent():
    """Cross-function multiset coincidence (php-history-0009 shape): current
    refactored cleanup() to void (deleting 'return OK;' between 'state = 0;'
    and '}'), while replayed removed 'return OK;' from a different function.
    Neither the per-line pass nor the consecutive-run pass may reinsert
    'return OK;' at a site where the other parent explicitly omits it."""
    cur = (
        b"void cleanup(void) {\n"
        b"    state = 0;\n"
        b"}\n"
        b"int other(void) {\n"
        b"    work();\n"
        b"    return OK;\n"
        b"}\n"
    )
    rep = (
        b"int cleanup(void) {\n"
        b"    state = 0;\n"
        b"    return OK;\n"
        b"}\n"
        b"void other(void) {\n"
        b"    work();\n"
        b"}\n"
    )
    merged = (
        b"void cleanup(void) {\n"
        b"    state = 0;\n"
        b"}\n"
        b"void other(void) {\n"
        b"    work();\n"
        b"}\n"
    )
    fixed, records = _repair_lost_both_sides_lines(cur, rep, merged)
    assert fixed == merged
    assert records == []


def test_run_repair_does_not_resurrect_run_deleted_by_other_parent():
    """Same guard on the consecutive-run pass: a 2-line run explicitly deleted
    by current at (a, b) must not be reinserted even if replayed deleted an
    identical 2-line run elsewhere."""
    cur = (
        b"void f1(void) {\n"
        b"    a();\n"
        b"    b();\n"
        b"}\n"
        b"void f2(void) {\n"
        b"    c();\n"
        b"    step1();\n"
        b"    step2();\n"
        b"    d();\n"
        b"}\n"
    )
    rep = (
        b"void f1(void) {\n"
        b"    a();\n"
        b"    step1();\n"
        b"    step2();\n"
        b"    b();\n"
        b"}\n"
        b"void f2(void) {\n"
        b"    c();\n"
        b"    d();\n"
        b"}\n"
    )
    merged = (
        b"void f1(void) {\n"
        b"    a();\n"
        b"    b();\n"
        b"}\n"
        b"void f2(void) {\n"
        b"    c();\n"
        b"    d();\n"
        b"}\n"
    )
    fixed, records = _repair_lost_both_sides_lines(cur, rep, merged)
    assert fixed == merged
    assert records == []

