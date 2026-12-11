"""The arity repair's later model legs must not open past the wall.

The rung's entry door refuses to open past the file's wall deadline
("the rung's prompt/reply legs must not open past the file's wall").
The deadline does not stop at the door: the truncated-reply re-ask and
the post-verify compiler-feedback re-ask are prompt/reply legs too,
each followed by a build — each must gate its opening on the same
deadline, and journal the wall decline under the rung's own event.
"""
from types import SimpleNamespace as NS

import capybase.orchestrator as om

from capybase.arity_repair import DECLINED
from tests.test_arity_repair import (
    BUFFER,
    FAILURES,
    PATH,
    _Engine,
    _Journal,
    _events,
    _reply,
    _unit,
)


def _wall_orch(engine, *, enter_at: float, deadline: float, spend: float):
    """An orchestrator whose active clock is UNDER the deadline at the
    entry door and crosses it when the first model leg spends (the
    leg + its build) — the card's corner: entered under the wall, the
    later legs open past it."""
    clock = {"now": enter_at}
    orch = NS(step=1, journal=_Journal(),
              _wall_active_now=lambda: clock["now"])
    orch.resolution_engine = engine
    orig = engine.raw_complete

    def _spending_complete(prompt, **kw):
        clock["now"] += spend
        return orig(prompt, **kw)

    engine.raw_complete = _spending_complete
    return orch


def _run(orch, tmp_path, verify=None):
    orch.git = NS(repo=str(tmp_path))
    target = tmp_path / PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(BUFFER)
    if verify is None:
        verify = lambda *a, **k: NS(  # noqa: E731 — the passing gate
            passed=True, resolved_text=None, hard_failures=[])
    orch.verification = NS(verify_file=verify)
    return om.Orchestrator._try_arity_repair(
        orch, PATH, "c", "int x;\n", [_unit()], [], BUFFER,
        NS(hard_failures=FAILURES), [], wall_deadline=50.0)


def test_the_reask_never_opens_past_the_wall(tmp_path):
    fixed = _reply(
        "const struct prop *p = resolve_prop(ref->prop, ref->name,\n"
        "\t\t\tce, object);")
    engine = _Engine([fixed], finishes=["length"])
    orch = _wall_orch(engine, enter_at=10.0, deadline=50.0, spend=60.0)
    out = _run(orch, tmp_path)
    assert out is None
    # one ask — the entry-cleared first leg; the re-ask gate stays shut
    assert len(engine.asks) == 1, (
        "the truncated-reply re-ask opened past the file's wall "
        f"({len(engine.asks)} asks)")
    ev, = _events(orch, DECLINED)
    assert ev["stage"] == "reply"
    assert ev["reason"] == "wall_deadline_exhausted"


def test_the_verify_retry_never_opens_past_the_wall(tmp_path):
    attempt1 = _reply(
        "const struct prop *p = resolve_prop(ref->prop, ref->name,\n"
        "\t\t\tbad1, Z_OBJ_P(object));")
    engine = _Engine([attempt1])
    orch = _wall_orch(engine, enter_at=10.0, deadline=50.0, spend=60.0)
    checks = iter([
        NS(passed=False, resolved_text=None, hard_failures=[
            NS(message="ext/f.c:31: error: still bad")]),
        NS(passed=True, resolved_text=None, hard_failures=[]),
    ])
    out = _run(orch, tmp_path, verify=lambda *a, **k: next(checks))
    assert out is None
    assert len(engine.asks) == 1, (
        "the post-verify retry ask opened past the file's wall "
        f"({len(engine.asks)} asks)")
    ev, = _events(orch, DECLINED)
    assert ev["stage"] == "verify"
    assert ev["reason"] == "wall_deadline_exhausted"


def test_a_live_wall_still_lets_the_rungs_reask(tmp_path):
    """A live deadline gates, it does not disable: with the clock still
    under the deadline after the first leg's spend, the re-ask opens
    and the rung lands as it always did."""
    fixed2 = _reply(
        "const struct prop *p = resolve_prop(ref->prop, ref->name,\n"
        "\t\t\tce, object);")
    engine = _Engine(["", fixed2], finishes=["length", "stop"])
    orch = _wall_orch(engine, enter_at=10.0, deadline=50.0, spend=20.0)
    out = _run(orch, tmp_path)
    assert out is not None
    assert len(engine.asks) == 2
    assert _events(orch, DECLINED) == []
